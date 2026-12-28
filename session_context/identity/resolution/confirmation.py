import json
from collections.abc import Callable, Collection
from dataclasses import dataclass

from rdflib import URIRef

from ontology.reader import OntologySource
from ontology_population.state import PopulationState
from reasoning.cache import ReasoningCache
from reasoning.identity import IdentityGraphCheck
from session_context.graph import snapshot_session_context
from session_context.models import SessionContext

from ..graph import (
    Triple,
    active_decisions,
    decision_occurrences,
    object_for_occurrence,
    record_identity_decision,
    tracked_object_id,
)
from ..clip_matching.grouping import MatchGroup
from ..models import IdentityDecision, TrackedObject
from .reasoning import (
    ClipMatchProposals,
    ClipMatchSnapshot,
    clip_match_snapshot,
    verify_selected_match_groups,
)


@dataclass(frozen=True)
class PreparedClipMatchConfirmation:
    snapshot: ClipMatchSnapshot
    check: IdentityGraphCheck
    additions: frozenset[Triple] = frozenset()
    decision_iris: tuple[URIRef, ...] = ()
    pair_count: int = 0
    separation_count: int = 0

@dataclass(frozen=True)
class StagedDecisions:
    """Deciziile pregătite pe o copie a contextului."""

    additions: frozenset[Triple]
    pair_iris: tuple[URIRef, ...]
    separation_iris: tuple[URIRef, ...]


# Autor și motiv pentru deciziile pregătite doar ca să fie verificate.
CHECK_ONLY_TEXT = "Verificare fără înregistrare"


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
            raise ValueError("Selecția ar uni două grupuri deja confirmate.")

        if tracked_iris:
            tracked_iri = next(iter(tracked_iris))
            object_id = tracked_object_id(staged, tracked_iri)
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

def _recorded_separations(context: SessionContext) -> set[frozenset[URIRef]]:
    """Perechile respinse prin decizii active, în orice sens au fost scrise."""
    recorded = set()
    for decision_iri in active_decisions(context, "different_objects"):
        pair = frozenset(decision_occurrences(context, decision_iri))
        recorded.add(pair)
    return recorded


def _stage_separations(
    staged: SessionContext,
    separations: tuple[tuple[URIRef, URIRef], ...],
    actor: str,
    text: str,
) -> tuple[frozenset[Triple], tuple[URIRef, ...]]:
    """Pregătește deciziile "different_objects", fără perechile deja scrise."""
    graph = staged.identities
    before = set(graph)
    recorded = _recorded_separations(staged)
    justification = json.dumps({
        "method": "clip-match-review-v1",
        "text": text,
    }, ensure_ascii=False)

    decision_iris = []
    for left, right in separations:
        pair = frozenset((left, right))
        if pair in recorded:
            continue

        decision = IdentityDecision(
            session_id=staged.session_id,
            left_occurrence_iri=str(left),
            right_occurrence_iri=str(right),
            outcome="different_objects",
            decided_by=actor,
            justification=justification,
        )
        decision_iris.append(record_identity_decision(staged, decision))
        recorded.add(pair)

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


def _stage_selected_decisions(
    proposals: ClipMatchProposals,
    selected: tuple[MatchGroup, ...],
    context: SessionContext,
    actor: str,
    text: str,
) -> StagedDecisions:
    """Aplică regulile de identitate pe o copie, fără să schimbe contextul.

    Ridică ValueError dacă o decizie contrazice regulile.
    """
    staged = snapshot_session_context(context)

    links = {}
    for group in selected:
        for link in group.links:
            left = link.candidate.left.occurrence_iri
            right = link.candidate.right.occurrence_iri
            links[left, right] = link

    def justification_for(left: URIRef, right: URIRef) -> str:
        link = links[left, right]
        return json.dumps({
            "method": "clip-match-review-v1",
            "text": text,
            "score": link.score,
            "coverage": link.coverage,
        }, ensure_ascii=False)

    # Separările se scriu primele, ca o asociere care le contrazice să fie refuzată.
    separation_additions, separation_iris = _stage_separations(
        staged, proposals.separations, actor, text,
    )
    pair_additions, pair_iris = _stage_identity_pairs(
        staged, tuple(links), actor, justification_for,
    )
    return StagedDecisions(
        additions=separation_additions | pair_additions,
        pair_iris=pair_iris,
        separation_iris=separation_iris,
    )


def check_selected_match_groups(
    proposals: ClipMatchProposals,
    selected_groups: Collection[MatchGroup],
    *,
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
    cache: ReasoningCache,
) -> IdentityGraphCheck:
    """Verifică selecția ca la confirmare, fără să pregătească înregistrarea."""
    selected = tuple(selected_groups)
    _stage_selected_decisions(
        proposals, selected, context, CHECK_ONLY_TEXT, CHECK_ONLY_TEXT,
    )
    return verify_selected_match_groups(
        proposals,
        selected,
        context=context,
        population=population,
        ontology_source=ontology_source,
        cache=cache,
    )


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

    # Regulile sunt citiri din graf, deci se verifică înaintea lui HermiT.
    decisions = _stage_selected_decisions(
        proposals, selected, context, actor, text,
    )
    check = verify_selected_match_groups(
        proposals,
        selected,
        context=context,
        population=population,
        ontology_source=ontology_source,
        cache=cache,
    )
    if check.status != "compatible":
        return PreparedClipMatchConfirmation(proposals.snapshot, check)

    return PreparedClipMatchConfirmation(
        proposals.snapshot,
        check,
        decisions.additions,
        decisions.separation_iris + decisions.pair_iris,
        pair_count=len(decisions.pair_iris),
        separation_count=len(decisions.separation_iris),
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
