"""Selectează perechi de apariții din ABox-ul comun al unui clip."""

from collections import defaultdict
from collections.abc import Iterator, Callable
from dataclasses import dataclass
from functools import cache
from itertools import combinations

from rdflib import OWL, URIRef
from typing import Literal

from ontology.reader import OntologySource
from ontology.type_relations import ClassRelationIndex, TypeRelationReport
from ontology_population.review import individuals_by_class
from session_context.graph import occurrence_frames
from session_context.models import SessionContext

from ..abox import ClipABox


@dataclass(frozen=True)
class MatchOccurrence:
    occurrence_iri: URIRef
    individual_iri: URIRef
    frame_id: str
    classes: tuple[URIRef, ...]


@dataclass(frozen=True)
class MatchCandidate:
    left: MatchOccurrence
    right: MatchOccurrence


def clip_occurrences(
    context: SessionContext,
    abox: ClipABox,
) -> tuple[MatchOccurrence, ...]:
    """Recuperează aparițiile tipizate și cadrele lor din ABox."""
    frame_by_occurrence = occurrence_frames(context)
    if not abox.bindings.keys() <= frame_by_occurrence.keys():
        raise ValueError("ABox-ul conține apariții din afara sesiunii.")

    classes_by_individual: dict[URIRef, set[URIRef]] = defaultdict(set)
    for class_iri, individuals in individuals_by_class(abox.graph).items():
        if class_iri in {OWL.Thing, OWL.Nothing}:
            continue
        for individual in individuals:
            classes_by_individual[individual].add(class_iri)

    return tuple(
        MatchOccurrence(
            occurrence_iri=occurrence,
            individual_iri=individual,
            frame_id=frame_by_occurrence[occurrence],
            classes=tuple(sorted(classes_by_individual[individual], key=str)),
        )
        for occurrence, individual in sorted(abox.bindings.items())
        if individual in classes_by_individual
    )

def occurrence_type_status(
    left: MatchOccurrence,
    right: MatchOccurrence,
    inspect_classes: Callable[[str, str], TypeRelationReport],
) -> Literal["related", "disjoint", "unknown"]:
    """Rezumă relațiile dintre clasele a două apariții."""
    reports = [
        inspect_classes(str(left_class), str(right_class))
        for left_class in left.classes
        for right_class in right.classes
    ]
    if any(report.declared_disjoint for report in reports):
        return "disjoint"
    if any(
        report.left_to_right is not None or report.right_to_left is not None
        for report in reports
    ):
        return "related"
    return "unknown"


def iter_clip_candidates(
    appearances: tuple[MatchOccurrence, ...],
    ontology_source: OntologySource,
    inspect_classes: Callable[[str, str], TypeRelationReport] | None = None,
) -> Iterator[MatchCandidate]:
    """Produce o singură dată fiecare pereche eligibilă pentru comparație."""

    if inspect_classes is None:
        class_relations = ClassRelationIndex(ontology_source)
        inspect_classes = cache(class_relations.inspect)

    for left, right in combinations(appearances, 2):
        if left.frame_id == right.frame_id or left.individual_iri == right.individual_iri:
            continue

        if occurrence_type_status(left, right, inspect_classes) == "related":
            yield MatchCandidate(left, right)
