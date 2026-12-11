"""Identitatea pe clip, evaluată pe perechi de apariții aliniate cu foaia."""

from collections.abc import Callable
from dataclasses import dataclass
from itertools import combinations

from rdflib import URIRef

from ontology.reader import OntologySource
from reasoning.identity import combine_identity_graphs
from session_context.identity.abox import ClipABox
from session_context.identity.clip_matching.grouping import (
    MatchGroup,
    build_match_groups,
)
from session_context.identity.clip_matching.scoring import iter_clip_scores
from session_context.models import SessionContext

from .population_load import FramePopulation, PredictedEntity
from .population_metrics import (
    ClassCompatibility,
    FrameResult,
    Scores,
    entity_fits,
    scores_from_counts,
)


@dataclass(frozen=True)
class AlignedAppearance:
    """O apariție a modelului, legată de un obiect din foaie."""

    occurrence_iri: URIRef
    frame_id: str
    frame: str
    object_id: str
    label: str
    classes: tuple[URIRef, ...]
    ambiguous: bool


@dataclass(frozen=True)
class PairError:
    kind: str
    left: AlignedAppearance
    right: AlignedAppearance


@dataclass(frozen=True)
class PairEvaluation:
    appearances: int
    scores: Scores
    errors: tuple[PairError, ...]


@dataclass(frozen=True)
class GroupEvaluation:
    """Vederile pe grupuri din Castano et al. 2009, §7.3."""

    appearances: int
    entities: int
    groups: int
    recognized: int
    uniform: int
    recognized_scores: Scores
    uniform_precision: float | None
    mixed_groups: tuple[tuple[AlignedAppearance, ...], ...]


PairPredicate = Callable[[AlignedAppearance, AlignedAppearance], bool]


def align_appearances(
    frames: tuple[FrameResult, ...],
    compatible: ClassCompatibility,
) -> tuple[AlignedAppearance, ...]:
    """Aparițiile potrivite cu obiecte obligatorii din foaie.

    O aliniere e ambiguă când, în același cadru, entitatea se potrivește
    cu mai multe obiecte din foaie sau obiectul cu mai multe entități
    (de exemplu două mâini). Atunci legătura cu object_id e arbitrară.
    """
    aligned = []

    for frame in frames:
        required = []
        entities = []
        for gold, entity in frame.matched:
            required.append(gold)
            entities.append(entity)
        for gold in frame.missed:
            required.append(gold)
        for entity in frame.spurious:
            entities.append(entity)
        for entity in frame.ignored:
            entities.append(entity)

        for gold, entity in frame.matched:
            golds_for_entity = 0
            for other_gold in required:
                if entity_fits(other_gold, entity, compatible):
                    golds_for_entity = golds_for_entity + 1

            entities_for_gold = 0
            for other_entity in entities:
                if entity_fits(gold, other_entity, compatible):
                    entities_for_gold = entities_for_gold + 1

            aligned.append(
                AlignedAppearance(
                    occurrence_iri=entity.occurrence_iri,
                    frame_id=frame.frame_id,
                    frame=gold.frame,
                    object_id=gold.object_id,
                    label=entity.label,
                    classes=entity.classes,
                    ambiguous=golds_for_entity > 1 or entities_for_gold > 1,
                )
            )

    return tuple(aligned)


def unambiguous(
    appearances: tuple[AlignedAppearance, ...],
) -> tuple[AlignedAppearance, ...]:
    result = []
    for appearance in appearances:
        if not appearance.ambiguous:
            result.append(appearance)
    return tuple(result)


def pair_scores(
    appearances: tuple[AlignedAppearance, ...],
    predicted_same: PairPredicate,
) -> PairEvaluation:
    """Perechi din cadre diferite: aceeași valoare object_id = același obiect.

    object_id dă direct închiderea tranzitivă a adnotării.
    """
    true_positives = 0
    false_positives = 0
    false_negatives = 0
    errors = []

    for left, right in combinations(appearances, 2):
        if left.frame_id == right.frame_id:
            continue

        same = left.object_id == right.object_id
        predicted = predicted_same(left, right)

        if same and predicted:
            true_positives = true_positives + 1
        elif predicted:
            false_positives = false_positives + 1
            errors.append(PairError("fp", left, right))
        elif same:
            false_negatives = false_negatives + 1
            errors.append(PairError("fn", left, right))

    return PairEvaluation(
        appearances=len(appearances),
        scores=scores_from_counts(
            true_positives, false_positives, false_negatives,
        ),
        errors=tuple(errors),
    )


def group_scores(
    appearances: tuple[AlignedAppearance, ...],
    groups: tuple[MatchGroup, ...],
) -> GroupEvaluation:
    """Evaluarea pe grupuri, ca în Castano et al. 2009, §7.3.

    Entitate = mulțimea aparițiilor cu același object_id; contează doar
    entitățile cu cel puțin două apariții. Grupul prezis e restrâns la
    aparițiile primite și contează doar cu cel puțin două membri.

    - recunoscut: grupul coincide exact cu o entitate;
    - uniform: toți membrii au același object_id (grupul poate fi parțial).
    """
    by_occurrence = {}
    members_of_object = {}

    for appearance in appearances:
        by_occurrence[appearance.occurrence_iri] = appearance
        if appearance.object_id not in members_of_object:
            members_of_object[appearance.object_id] = set()
        members_of_object[appearance.object_id].add(appearance.occurrence_iri)

    entity_sets = set()
    for object_id in members_of_object:
        members = members_of_object[object_id]
        if len(members) >= 2:
            entity_sets.add(frozenset(members))

    predicted_sets = []
    for group in groups:
        kept = []
        for member in group.members:
            if member.occurrence_iri in by_occurrence:
                kept.append(member.occurrence_iri)
        if len(kept) >= 2:
            predicted_sets.append(frozenset(kept))

    recognized = 0
    uniform = 0
    mixed_groups = []

    for predicted in predicted_sets:
        if predicted in entity_sets:
            recognized = recognized + 1

        members = []
        object_ids = set()
        for appearance in appearances:
            if appearance.occurrence_iri in predicted:
                members.append(appearance)
                object_ids.add(appearance.object_id)

        if len(object_ids) == 1:
            uniform = uniform + 1
        else:
            mixed_groups.append(tuple(members))

    entities = len(entity_sets)
    group_count = len(predicted_sets)

    uniform_precision = None
    if group_count > 0:
        uniform_precision = uniform / group_count

    return GroupEvaluation(
        appearances=len(appearances),
        entities=entities,
        groups=group_count,
        recognized=recognized,
        uniform=uniform,
        recognized_scores=scores_from_counts(
            recognized,
            group_count - recognized,
            entities - recognized,
        ),
        uniform_precision=uniform_precision,
        mixed_groups=tuple(mixed_groups),
    )


def same_group(groups: tuple[MatchGroup, ...]) -> PairPredicate:
    group_of = {}
    for index in range(len(groups)):
        for member in groups[index].members:
            group_of[member.occurrence_iri] = index

    def predicted(left: AlignedAppearance, right: AlignedAppearance) -> bool:
        left_group = group_of.get(left.occurrence_iri)
        if left_group is None:
            return False
        return left_group == group_of.get(right.occurrence_iri)

    return predicted


def shares_class(left: AlignedAppearance, right: AlignedAppearance) -> bool:
    """Linia de bază: aceeași clasă înseamnă același obiect."""
    for class_iri in left.classes:
        if class_iri in right.classes:
            return True
    return False


def propose_groups(
    context: SessionContext,
    records: tuple[FramePopulation, ...],
    entities_by_frame: dict[str, tuple[PredictedEntity, ...]],
    ontology_source: OntologySource,
    *,
    minimum_score: float,
    minimum_coverage: float,
) -> tuple[MatchGroup, ...]:
    """Grupurile matcher-ului pe grafurile revizuite, ca în aplicație.

    Nu include decizii de identitate existente: evaluăm matcher-ul singur.
    """
    graphs = []
    bindings = {}

    for record in records:
        graphs.append(record.revised)
        for entity in entities_by_frame.get(record.frame_id, ()):
            bindings[entity.occurrence_iri] = entity.individual_iri

    abox = ClipABox(
        graph=combine_identity_graphs(graphs),
        bindings=bindings,
        graph_fingerprints={},
        frame_ids_by_analysis={},
    )
    scores = iter_clip_scores(context, abox, ontology_source)

    return build_match_groups(
        scores,
        ontology_source,
        minimum_score=minimum_score,
        minimum_coverage=minimum_coverage,
    )
