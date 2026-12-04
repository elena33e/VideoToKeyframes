"""Verificarea logică a propunerilor de identitate dintr-o sesiune."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from rdflib import Graph, Literal, OWL, URIRef

from ontology.loader import graph_sha256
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

from .context import IdentityProposalContext
from .graph import object_for_occurrence
from .service import IdentityProposalResult, validate_identity_proposal_snapshot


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
        raise ValueError("Ontologia s-a schimbat după generarea propunerilor.")

    entries = population.frames_for(context, ontology_source)
    snapshots = []
    fingerprints = {}
    for entry in entries:
        current = entry.revision.graph
        snapshot = Graph(identifier=current.identifier)
        snapshot += current
        snapshots.append((entry.source, snapshot))
        fingerprints[entry.source.analysis_id] = graph_sha256(snapshot)

    request_frames = set(request.frame_ids)
    if {
        frame.analysis_id: fingerprints[frame.analysis_id]
        for frame, _ in snapshots
        if frame.frame_id in request_frames
    } != request.graph_fingerprints:
        raise ValueError("Grafurile cererii s-au schimbat după generarea propunerilor.")

    bindings = {}
    for frame, snapshot in snapshots:
        bindings.update(frame.source_bindings(snapshot))

    baseline = combine_identity_graphs(snapshot for _, snapshot in snapshots)
    _include_existing_decisions(baseline, context, bindings)
    return baseline, bindings, fingerprints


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
