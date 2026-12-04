import json
from collections.abc import Collection
from dataclasses import dataclass

from rdflib import Literal, URIRef

from ontology.reader import OntologySource
from ontology_population.state import PopulationState
from reasoning.cache import ReasoningCache
from reasoning.identity import IdentityGraphCheck
from session_context.graph import snapshot_session_context
from session_context.models import SessionContext

from .graph import CTX, Triple, object_for_occurrence, record_identity_decision
from .models import IdentityDecision, TrackedObject
from .reasoning import IdentityReasoningResult, verify_identity_selection
from .service import validate_identity_proposal_snapshot


@dataclass(frozen=True)
class PreparedIdentityConfirmation:
    result: IdentityReasoningResult
    check: IdentityGraphCheck
    additions: frozenset[Triple] = frozenset()
    decision_iris: tuple[URIRef, ...] = ()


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

    # Perechile care au o apariție comună aparțin aceluiași grup.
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

    generation = result.generation
    proposals = {
        (URIRef(appearance.occurrence_iri), URIRef(candidate.reference_occurrence_iri)):
            candidate
        for appearance in generation.proposals.appearances
        for candidate in appearance.candidates
    }

    decision_iris = []
    for left, right in pairs:
        if existing[left] is not None and existing[left] == existing[right]:
            continue

        proposal = proposals[left, right]
        object_id = object_ids[left]
        decision = IdentityDecision(
            session_id=staged.session_id,
            left_occurrence_iri=str(left),
            right_occurrence_iri=str(right),
            outcome="same_object",
            object_id=object_id,
            decided_by=actor,
            justification=json.dumps({
                "method": "identity-proposal-review-v1",
                "text": text,
                "payload_sha256": generation.request.payload_sha256,
                "model": generation.model,
                "evidence_iris": proposal.evidence_iris,
            }, ensure_ascii=False),
        )
        decision_iris.append(record_identity_decision(
            staged, decision, new_object=new_objects.pop(object_id, None),
        ))

    return PreparedIdentityConfirmation(
        result, check, frozenset(set(graph) - before), tuple(decision_iris),
    )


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

    fingerprints = {
        entry.source.analysis_id: entry.revision.sha256
        for entry in population.frames_for(context, ontology_source)
    }
    if fingerprints != prepared.result.graph_fingerprints:
        raise ValueError("Grafurile populate s-au schimbat după verificare.")

    graph = context.identities
    graph.addN(
        (subject, predicate, object_, graph)
        for subject, predicate, object_ in prepared.additions
    )
    return prepared.decision_iris