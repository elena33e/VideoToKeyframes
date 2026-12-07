"""Verificarea logică a propunerilor de identitate dintr-o sesiune."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from collections import defaultdict

from ontology.loader import graph_sha256
from rdflib import Graph, Literal, OWL, URIRef

from ontology.reader import OntologySource
from ontology_population.state import PopulationState
from reasoning.cache import ReasoningCache
from reasoning.identity import (
    IdentityGraphCheck,
    IndividualPair,
    combine_identity_graphs,
    verify_identity_baseline,
    verify_identity_pairs,
)
from session_context.graph import OBS
from session_context.models import SessionContext

from ..llm.context import IdentityProposalContext
from ..graph import object_for_occurrence
from ..llm.service import IdentityProposalResult, validate_identity_proposal_snapshot
from ..abox import prepare_clip_abox
from ..clip_matching.grouping import MatchGroup, build_match_groups
from ..clip_matching.scoring import iter_clip_scores

@dataclass(frozen=True)
class IdentityCandidateCheck:
    occurrences: tuple[URIRef, URIRef]
    individuals: IndividualPair | None
    missing_bindings: tuple[URIRef, ...]
    check: IdentityGraphCheck | None


@dataclass(frozen=True)
class IdentityReasoningResult:
    generation: IdentityProposalResult
    engine: str
    graph_fingerprints: Mapping[str, str]
    baseline: IdentityGraphCheck
    candidates: tuple[IdentityCandidateCheck, ...]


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


def _prepare_baseline(
    request: IdentityProposalContext,
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
) -> tuple[Graph, dict[URIRef, URIRef], dict[str, str]]:
    validate_identity_proposal_snapshot(request, context)
    if (
        request.ontology_source_sha256 != ontology_source.source_sha256
        or request.ontology_closure_sha256 != ontology_source.closure_sha256
    ):
        raise ValueError("Ontologia s-a schimbat dupa generarea propunerilor.")

    abox = prepare_clip_abox(
        context, population, ontology_source, use_revisions=True,
    )
    request_frames = set(request.frame_ids)
    request_fingerprints = {
        analysis_id: fingerprint
        for analysis_id, fingerprint in abox.graph_fingerprints.items()
        if abox.frame_ids_by_analysis[analysis_id] in request_frames
    }
    if request_fingerprints != request.graph_fingerprints:
        raise ValueError("Grafurile cererii s-au schimbat dupa generarea propunerilor.")

    _include_existing_decisions(abox.graph, context, abox.bindings)
    return abox.graph, abox.bindings, abox.graph_fingerprints


def verify_identity_proposals(
    generation: IdentityProposalResult,
    *,
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
    cache: ReasoningCache,
    engine: str = "hermit",
) -> IdentityReasoningResult:
    """Verifică baza o dată și fiecare ipoteză pe o copie separată."""
    baseline, bindings, fingerprints = _prepare_baseline(
        generation.request, context, population, ontology_source,
    )
    baseline_check = verify_identity_baseline(
        ontology_source, baseline, cache=cache, engine=engine,
    )

    candidates = []
    for appearance in generation.proposals.appearances:
        target = URIRef(appearance.occurrence_iri)
        for candidate in appearance.candidates:
            reference = URIRef(candidate.reference_occurrence_iri)
            pair = (target, reference)
            missing = tuple(node for node in pair if node not in bindings)
            individuals = None if missing else (bindings[target], bindings[reference])
            check = (
                verify_identity_pairs(
                    ontology_source,
                    baseline,
                    (individuals,),
                    cache=cache,
                    engine=engine,
                )
                if individuals is not None and baseline_check.status == "consistent"
                else None
            )
            candidates.append(IdentityCandidateCheck(pair, individuals, missing, check))

    return IdentityReasoningResult(
        generation=generation,
        engine=engine,
        graph_fingerprints=MappingProxyType(fingerprints),
        baseline=baseline_check,
        candidates=tuple(candidates),
    )


def verify_identity_selection(
    result: IdentityReasoningResult,
    selected: Collection[tuple[str | URIRef, str | URIRef]],
    *,
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
    cache: ReasoningCache,
) -> IdentityGraphCheck:
    """Verifică împreună propunerile selectate înainte de înregistrare."""
    pairs = tuple((URIRef(left), URIRef(right)) for left, right in selected)
    if not pairs or len(set(pairs)) != len(pairs):
        raise ValueError("Selectează cel puțin o ipoteză, fără duplicate.")

    compatible = {
        candidate.occurrences: candidate.individuals
        for candidate in result.candidates
        if candidate.individuals is not None
        and candidate.check is not None
        and candidate.check.status == "compatible"
    }
    if not set(pairs).issubset(compatible):
        raise ValueError("Selecția trebuie să conțină ipoteze verificate ca fiind compatibile.")

    baseline, bindings, fingerprints = _prepare_baseline(
        result.generation.request, context, population, ontology_source,
    )
    if fingerprints != result.graph_fingerprints or any(
        (bindings.get(left), bindings.get(right)) != compatible[left, right]
        for left, right in pairs
    ):
        raise ValueError("Graful comun s-a schimbat. Verifică din nou propunerile.")

    baseline_check = verify_identity_baseline(
        ontology_source, baseline, cache=cache, engine=result.engine,
    )
    if baseline_check.status != "consistent":
        return baseline_check

    return verify_identity_pairs(
        ontology_source,
        baseline,
        (compatible[pair] for pair in pairs),
        cache=cache,
        engine=result.engine,
    )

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
    return ClipMatchProposals(groups=groups, snapshot=snapshot)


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
