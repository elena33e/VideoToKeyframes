"""În ce etapă a potrivirii se pierde fiecare pereche pozitivă din foaie.

O pereche pozitivă are două apariții din cadre diferite cu același
object_id. Fiecare primește prima etapă a fluxului la care nu mai
înaintează: candidați, scor, acoperire, grupare. Nu schimbă scorul,
pragurile sau gruparea.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import combinations

from session_context.identity.clip_matching.grouping import (
    MatchGroup,
    qualification_failure,
)
from session_context.identity.clip_matching.matcher import MatchOccurrence
from session_context.identity.clip_matching.scoring import CandidateScore

from .identity_metrics import AlignedAppearance


NOT_IN_ABOX = "not_in_abox"
NOT_CANDIDATE = "not_candidate"
NO_INFORMATION = "no_information"
BELOW_SCORE = "below_score"
BELOW_COVERAGE = "below_coverage"
QUALIFIED_NOT_GROUPED = "qualified_not_grouped"
RECOGNIZED = "recognized"

# Ordinea fluxului: o pereche primește prima etapă la care nu înaintează.
STAGES = (
    NOT_IN_ABOX,
    NOT_CANDIDATE,
    NO_INFORMATION,
    BELOW_SCORE,
    BELOW_COVERAGE,
    QUALIFIED_NOT_GROUPED,
    RECOGNIZED,
)

TypeStatus = Callable[[MatchOccurrence, MatchOccurrence], str]


@dataclass(frozen=True)
class PairDiagnosis:
    left: AlignedAppearance
    right: AlignedAppearance
    stage: str
    # Pentru NOT_CANDIDATE: "unknown", "disjoint" sau "same_individual".
    detail: str | None
    score: float | None
    coverage: float | None


def positive_pairs(
    appearances: tuple[AlignedAppearance, ...],
) -> tuple[tuple[AlignedAppearance, AlignedAppearance], ...]:
    """Perechile din cadre diferite cu același object_id."""
    pairs = []
    for left, right in combinations(appearances, 2):
        if left.frame_id == right.frame_id:
            continue
        if left.object_id != right.object_id:
            continue
        pairs.append((left, right))
    return tuple(pairs)


def diagnose_pairs(
    appearances: tuple[AlignedAppearance, ...],
    abox_occurrences: Iterable[MatchOccurrence],
    scores: Iterable[CandidateScore],
    groups: tuple[MatchGroup, ...],
    *,
    minimum_score: float,
    minimum_coverage: float,
    type_status: TypeStatus,
) -> tuple[PairDiagnosis, ...]:
    """Clasifică perechile pozitive dintre aparițiile primite.

    scores trebuie să conțină câte o comparație pentru fiecare pereche
    candidată; o pereche fără comparație nu a trecut de selecția candidaților.
    type_status primește două apariții din ABox și întoarce "related",
    "disjoint" sau "unknown", ca occurrence_type_status.
    """
    occurrence_by_iri = {}
    for occurrence in abox_occurrences:
        occurrence_by_iri[occurrence.occurrence_iri] = occurrence

    score_by_pair = {}
    for item in scores:
        key = frozenset((
            item.candidate.left.occurrence_iri,
            item.candidate.right.occurrence_iri,
        ))
        score_by_pair[key] = item

    group_by_occurrence = {}
    for index in range(len(groups)):
        for member in groups[index].members:
            group_by_occurrence[member.occurrence_iri] = index

    diagnoses = []
    for left, right in positive_pairs(appearances):
        left_occurrence = occurrence_by_iri.get(left.occurrence_iri)
        right_occurrence = occurrence_by_iri.get(right.occurrence_iri)

        if left_occurrence is None or right_occurrence is None:
            diagnoses.append(
                PairDiagnosis(left, right, NOT_IN_ABOX, None, None, None)
            )
            continue

        item = score_by_pair.get(
            frozenset((left.occurrence_iri, right.occurrence_iri))
        )
        if item is None:
            if left_occurrence.individual_iri == right_occurrence.individual_iri:
                detail = "same_individual"
            else:
                detail = type_status(left_occurrence, right_occurrence)
            diagnoses.append(
                PairDiagnosis(left, right, NOT_CANDIDATE, detail, None, None)
            )
            continue

        failure = qualification_failure(
            item,
            minimum_score=minimum_score,
            minimum_coverage=minimum_coverage,
        )
        if failure is not None:
            diagnoses.append(
                PairDiagnosis(
                    left, right, failure, None, item.score, item.coverage,
                )
            )
            continue

        left_group = group_by_occurrence.get(left.occurrence_iri)
        right_group = group_by_occurrence.get(right.occurrence_iri)
        if left_group is not None and left_group == right_group:
            stage = RECOGNIZED
        else:
            stage = QUALIFIED_NOT_GROUPED
        diagnoses.append(
            PairDiagnosis(left, right, stage, None, item.score, item.coverage)
        )

    return tuple(diagnoses)


def stage_counts(diagnoses: Iterable[PairDiagnosis]) -> dict[str, int]:
    """Numărul de perechi pe etapă, cu zero pentru etapele fără perechi."""
    counts = {}
    for stage in STAGES:
        counts[stage] = 0
    for diagnosis in diagnoses:
        counts[diagnosis.stage] = counts[diagnosis.stage] + 1
    return counts