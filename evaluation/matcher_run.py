"""Rularea matcher-ului pe grafurile revizuite, cu rezultatele intermediare."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache

from ontology.reader import OntologySource
from ontology.type_relations import ClassRelationIndex
from reasoning.identity import combine_identity_graphs
from session_context.identity.abox import ClipABox
from session_context.identity.clip_matching.grouping import (
    MatchGroup,
    build_match_groups,
)
from session_context.identity.clip_matching.matcher import (
    MatchOccurrence,
    clip_occurrences,
    occurrence_type_status,
)
from session_context.identity.clip_matching.scoring import (
    CandidateScore,
    iter_clip_scores,
)
from session_context.models import SessionContext

from .population_load import FramePopulation, PredictedEntity


@dataclass(frozen=True)
class MatcherRun:
    """Ce a produs matcher-ul pe un clip, etapă cu etapă."""

    occurrences: tuple[MatchOccurrence, ...]
    scores: tuple[CandidateScore, ...]
    groups: tuple[MatchGroup, ...]
    type_status: Callable[[MatchOccurrence, MatchOccurrence], str]


def run_matcher(
    context: SessionContext,
    records: tuple[FramePopulation, ...],
    entities_by_frame: dict[str, tuple[PredictedEntity, ...]],
    ontology_source: OntologySource,
    *,
    minimum_score: float,
    minimum_coverage: float,
) -> MatcherRun:
    """Aceleași apeluri ca în aplicație, pe grafurile revizuite.

    Nu include decizii de identitate existente: evaluăm matcher-ul singur.
    Păstrează aparițiile, comparațiile și grupurile, nu doar grupurile.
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

    occurrences = clip_occurrences(context, abox)
    scores = tuple(iter_clip_scores(context, abox, ontology_source))
    groups = build_match_groups(
        scores,
        ontology_source,
        minimum_score=minimum_score,
        minimum_coverage=minimum_coverage,
    )

    class_relations = ClassRelationIndex(ontology_source)
    inspect_classes = cache(class_relations.inspect)

    def type_status(left: MatchOccurrence, right: MatchOccurrence) -> str:
        return occurrence_type_status(left, right, inspect_classes)

    return MatcherRun(
        occurrences=occurrences,
        scores=scores,
        groups=groups,
        type_status=type_status,
    )