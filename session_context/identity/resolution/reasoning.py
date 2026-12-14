"""Propunerea și verificarea logică a grupurilor de apariții dintr-un clip."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from collections import defaultdict

from ontology.loader import graph_sha256
from rdflib import Graph, Literal, OWL, URIRef

from ontology.reader import OntologySource
from ontology_population.state import PopulationState
from reasoning.cache import ReasoningCache
from reasoning.identity import (
    IdentityGraphCheck,
    combine_identity_graphs,
    verify_identity_baseline,
    verify_identity_pairs,
)
from session_context.graph import OBS
from session_context.models import SessionContext

from ..graph import object_for_occurrence
from ..abox import prepare_clip_abox
from ..clip_matching.grouping import MatchGroup, build_match_groups
from ..clip_matching.matcher import MatchOccurrence, clip_occurrences
from ..clip_matching.scoring import iter_clip_scores


def _include_existing_decisions(
    baseline: Graph,
    context: SessionContext,
    bindings: Mapping[URIRef, URIRef],
) -> None:
    representatives = {}
    for occurrence, individual in sorted(bindings.items()):
        tracked = object_for_occurrence(context, occurrence)
        if tracked is not None:
            representative = representatives.setdefault(tracked, individual)
            if representative != individual:
                baseline.add((representative, OWL.sameAs, individual))

    identities = context.identities
    for decision in identities.subjects(
        OBS.identityOutcome, Literal("different_objects")
    ):
        left = identities.value(decision, OBS.leftOccurrence, any=False)
        right = identities.value(decision, OBS.rightOccurrence, any=False)
        if not isinstance(left, URIRef) or not isinstance(right, URIRef):
            raise ValueError("Decizia de identitate conține apariții invalide.")

        # Un membru populat al aceluiași obiect poate păstra diferența
        # acceptată chiar dacă apariția originală nu a fost populată.
        first = bindings.get(left) or representatives.get(
            object_for_occurrence(context, left)
        )
        second = bindings.get(right) or representatives.get(
            object_for_occurrence(context, right)
        )
        if first is not None and second is not None:
            baseline.add((first, OWL.differentFrom, second))


@dataclass(frozen=True)
class ClipMatchSnapshot:
    session_id: str
    ontology_version: tuple[str, str | None]
    observations_sha256: str
    decisions_sha256: str
    graph_fingerprints: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class ClipMatchProposals:
    groups: tuple[MatchGroup, ...]
    snapshot: ClipMatchSnapshot
    separations: tuple[tuple[URIRef, URIRef], ...] = ()
    occurrences: tuple[MatchOccurrence, ...] = ()

    @property
    def ungrouped(self) -> tuple[MatchOccurrence, ...]:
        """Aparițiile clipului care nu sunt în niciun grup, în aceeași ordine."""
        grouped = set()
        for group in self.groups:
            for member in group.members:
                grouped.add(member.occurrence_iri)

        result = []
        for occurrence in self.occurrences:
            if occurrence.occurrence_iri not in grouped:
                result.append(occurrence)
        return tuple(result)


def clip_match_snapshot(
    context: SessionContext,
    graph_fingerprints: Mapping[str, str],
    ontology_source: OntologySource,
) -> ClipMatchSnapshot:
    return ClipMatchSnapshot(
        session_id=context.session_id,
        ontology_version=(
            ontology_source.source_sha256,
            ontology_source.closure_sha256,
        ),
        observations_sha256=graph_sha256(context.observations),
        decisions_sha256=graph_sha256(context.identities),
        graph_fingerprints=tuple(sorted(graph_fingerprints.items())),
    )


def propose_clip_match_groups(
    *,
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
    minimum_score: float,
    minimum_coverage: float,
) -> ClipMatchProposals:
    """Generează grupurile candidate pentru previzualizare."""
    abox = prepare_clip_abox(
        context, population, ontology_source, use_revisions=True,
    )
    snapshot = clip_match_snapshot(context, abox.graph_fingerprints, ontology_source)

    decisions = Graph()
    _include_existing_decisions(decisions, context, abox.bindings)

    occurrences_by_individual: dict[URIRef, list[URIRef]] = defaultdict(list)
    for occurrence, individual in abox.bindings.items():
        occurrences_by_individual[individual].append(occurrence)

    incompatible_pairs = (
        (left_occurrence, right_occurrence)
        for left, right in decisions.subject_objects(OWL.differentFrom)
        for left_occurrence in occurrences_by_individual.get(left, ())
        for right_occurrence in occurrences_by_individual.get(right, ())
    )
    groups = build_match_groups(
        iter_clip_scores(context, abox, ontology_source),
        ontology_source,
        minimum_score=minimum_score,
        minimum_coverage=minimum_coverage,
        incompatible_pairs=incompatible_pairs,
    )
    occurrences = clip_occurrences(context, abox)
    return ClipMatchProposals(
        groups=groups, snapshot=snapshot, occurrences=occurrences,
    )


def verify_selected_match_groups(
    proposals: ClipMatchProposals,
    selected_groups: Collection[MatchGroup],
    *,
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
    cache: ReasoningCache,
    engine: str = "hermit",
) -> IdentityGraphCheck:
    """Verifică împreună legăturile tuturor grupurilor selectate."""
    selected = tuple(selected_groups)
    selected_set = set(selected)
    if not selected or len(selected_set) != len(selected):
        raise ValueError("Selectează cel puțin un grup, fără duplicate.")
    if not selected_set.issubset(proposals.groups):
        raise ValueError("Selecția conține grupuri din afara propunerii curente.")

    abox = prepare_clip_abox(
        context, population, ontology_source, use_revisions=True,
    )
    if clip_match_snapshot(context, abox.graph_fingerprints, ontology_source) != proposals.snapshot:
        raise ValueError("Datele sesiunii s-au schimbat. Regenerează propunerile.")

    baseline = combine_identity_graphs((abox.graph,))
    _include_existing_decisions(baseline, context, abox.bindings)
    baseline_check = verify_identity_baseline(
        ontology_source, baseline, cache=cache, engine=engine,
    )
    if baseline_check.status != "consistent":
        return baseline_check

    pairs = (
        (link.candidate.left.individual_iri, link.candidate.right.individual_iri)
        for group in selected
        for link in group.links
    )
    return verify_identity_pairs(
        ontology_source, baseline, pairs, cache=cache, engine=engine,
    )
