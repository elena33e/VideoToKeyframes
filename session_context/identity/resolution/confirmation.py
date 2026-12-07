import json
from collections.abc import Callable, Collection
from dataclasses import dataclass

from rdflib import Literal, URIRef

from ontology.reader import OntologySource
from ontology_population.state import PopulationState
from reasoning.cache import ReasoningCache
from reasoning.identity import IdentityGraphCheck
from session_context.graph import snapshot_session_context
from session_context.models import SessionContext

from ..graph import CTX, Triple, object_for_occurrence, record_identity_decision
from ..clip_matching.grouping import MatchGroup
from ..models import IdentityDecision, TrackedObject
from .reasoning import (
    ClipMatchProposals,
    ClipMatchSnapshot,
    IdentityReasoningResult,
    clip_match_snapshot,
    verify_identity_selection,
    verify_selected_match_groups,
)
from ..llm.service import validate_identity_proposal_snapshot


@dataclass(frozen=True)
class PreparedIdentityConfirmation:
    result: IdentityReasoningResult
    check: IdentityGraphCheck
    additions: frozenset[Triple] = frozenset()
    decision_iris: tuple[URIRef, ...] = ()


@dataclass(frozen=True)
class PreparedClipMatchConfirmation:
    snapshot: ClipMatchSnapshot
    check: IdentityGraphCheck
    additions: frozenset[Triple] = frozenset()
    decision_iris: tuple[URIRef, ...] = ()


def _stage_identity_pairs(
    staged: SessionContext,
    pairs: tuple[tuple[URIRef, URIRef], ...],
    actor: str,
    justification_for: Callable[[URIRef, URIRef], str],
) -> tuple[frozenset[Triple], tuple[URIRef, ...]]:
    """Pregătește deciziile pe copia sesiunii."""
    groups = {}
    for left, right in pairs:
        members = groups.get(left, {left}) | groups.get(right, {right})
        groups.update(dict.fromkeys(members, members))

    existing = {node: object_for_occurrence(staged, node) for node in groups}
    object_ids = {}
    new_objects = {}
    graph = staged.identities
    before = set(graph)

    for node, members in groups.items():
        if node in object_ids:
            continue

        tracked_iris = {existing[member] for member in members} - {None}
        if len(tracked_iris) > 1:
            raise ValueError("Selecția ar uni două obiecte deja urmărite.")

        if tracked_iris:
            tracked_iri = next(iter(tracked_iris))
            identifier = graph.value(tracked_iri, CTX.objectId, any=False)
            if not isinstance(identifier, Literal):
                raise ValueError("Identificator de obiect invalid.")
            object_id = str(identifier)
        else:
            tracked = TrackedObject(session_id=staged.session_id)
            object_id = tracked.object_id
            new_objects[object_id] = tracked

        object_ids.update(dict.fromkeys(members, object_id))

    decision_iris = []
    for left, right in pairs:
        if existing[left] is not None and existing[left] == existing[right]:
            continue

        object_id = object_ids[left]
        decision = IdentityDecision(
            session_id=staged.session_id,
            left_occurrence_iri=str(left),
            right_occurrence_iri=str(right),
            outcome="same_object",
            object_id=object_id,
            decided_by=actor,
            justification=justification_for(left, right),
        )
        decision_iris.append(record_identity_decision(
            staged, decision, new_object=new_objects.pop(object_id, None),
        ))

    return frozenset(set(graph) - before), tuple(decision_iris)


def _revision_fingerprints(
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
) -> dict[str, str]:
    return {
        entry.source.analysis_id: entry.revision.sha256
        for entry in population.frames_for(context, ontology_source)
    }


def _apply_identity_additions(
    context: SessionContext,
    additions: frozenset[Triple],
) -> None:
    graph = context.identities
    graph.addN(
        (subject, predicate, object_, graph)
        for subject, predicate, object_ in additions
    )


def prepare_identity_confirmation(
    result: IdentityReasoningResult,
    selected: Collection[tuple[URIRef, URIRef]],
    *,
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
    cache: ReasoningCache,
    decided_by: str,
    justification: str,
) -> PreparedIdentityConfirmation:
    actor, text = decided_by.strip(), justification.strip()
    if not actor or not text:
        raise ValueError("Completează autorul și justificarea deciziei.")

    pairs = tuple(selected)
    staged = snapshot_session_context(context)
    check = verify_identity_selection(
        result,
        pairs,
        context=staged,
        population=population,
        ontology_source=ontology_source,
        cache=cache,
    )
    if check.status != "compatible":
        return PreparedIdentityConfirmation(result, check)

    generation = result.generation
    proposals = {
        (URIRef(appearance.occurrence_iri), URIRef(candidate.reference_occurrence_iri)):
            candidate
        for appearance in generation.proposals.appearances
        for candidate in appearance.candidates
    }

    def justification_for(left: URIRef, right: URIRef) -> str:
        return json.dumps({
            "method": "identity-proposal-review-v1",
            "text": text,
            "payload_sha256": generation.request.payload_sha256,
            "model": generation.model,
            "evidence_iris": proposals[left, right].evidence_iris,
        }, ensure_ascii=False)

    additions, decision_iris = _stage_identity_pairs(
        staged, pairs, actor, justification_for,
    )
    return PreparedIdentityConfirmation(result, check, additions, decision_iris)


def apply_identity_confirmation(
    prepared: PreparedIdentityConfirmation,
    *,
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
) -> tuple[URIRef, ...]:
    if prepared.check.status != "compatible":
        raise ValueError("Înregistrarea necesită o selecție compatibilă.")

    request = prepared.result.generation.request
    validate_identity_proposal_snapshot(request, context)
    if (
        request.ontology_source_sha256 != ontology_source.source_sha256
        or request.ontology_closure_sha256 != ontology_source.closure_sha256
    ):
        raise ValueError("Ontologia s-a schimbat după verificare.")

    fingerprints = _revision_fingerprints(context, population, ontology_source)
    if fingerprints != prepared.result.graph_fingerprints:
        raise ValueError("Grafurile populate s-au schimbat după verificare.")

    _apply_identity_additions(context, prepared.additions)
    return prepared.decision_iris


def prepare_clip_match_confirmation(
    proposals: ClipMatchProposals,
    selected_groups: Collection[MatchGroup],
    *,
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
    cache: ReasoningCache,
    decided_by: str,
    justification: str,
) -> PreparedClipMatchConfirmation:
    actor, text = decided_by.strip(), justification.strip()
    if not actor or not text:
        raise ValueError("Completează autorul și justificarea deciziei.")

    selected = tuple(selected_groups)
    staged = snapshot_session_context(context)
    check = verify_selected_match_groups(
        proposals,
        selected,
        context=staged,
        population=population,
        ontology_source=ontology_source,
        cache=cache,
    )
    if check.status != "compatible":
        return PreparedClipMatchConfirmation(proposals.snapshot, check)

    links = {
        (link.candidate.left.occurrence_iri, link.candidate.right.occurrence_iri): link
        for group in selected
        for link in group.links
    }

    def justification_for(left: URIRef, right: URIRef) -> str:
        link = links[left, right]
        return json.dumps({
            "method": "clip-match-review-v1",
            "text": text,
            "score": link.score,
            "coverage": link.coverage,
        }, ensure_ascii=False)

    additions, decision_iris = _stage_identity_pairs(
        staged, tuple(links), actor, justification_for,
    )
    return PreparedClipMatchConfirmation(
        proposals.snapshot, check, additions, decision_iris,
    )


def apply_clip_match_confirmation(
    prepared: PreparedClipMatchConfirmation,
    *,
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
) -> tuple[URIRef, ...]:
    if prepared.check.status != "compatible":
        raise ValueError("Înregistrarea necesită o selecție compatibilă.")

    fingerprints = _revision_fingerprints(context, population, ontology_source)
    if clip_match_snapshot(context, fingerprints, ontology_source) != prepared.snapshot:
        raise ValueError("Datele sesiunii s-au schimbat după verificare.")

    _apply_identity_additions(context, prepared.additions)
    return prepared.decision_iris
