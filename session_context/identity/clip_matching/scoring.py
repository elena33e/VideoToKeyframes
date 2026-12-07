"""Scor și acoperire pentru perechile dintr-un clip."""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache

from rdflib import BNode, Literal, OWL, RDF, RDFS, URIRef
from rdflib.term import Node

from ontology.reader import OntologySource
from session_context.models import SessionContext

from ..abox import ClipABox
from .matcher import MatchCandidate, clip_occurrences, iter_clip_candidates


@dataclass(frozen=True)
class PropertyComparison:
    predicate: URIRef
    left_values: frozenset[Node]
    right_values: frozenset[Node]
    similarity: float | None


@dataclass(frozen=True)
class CandidateScore:
    candidate: MatchCandidate
    comparisons: tuple[PropertyComparison, ...]
    score: float | None
    coverage: float


def iter_clip_scores(
    context: SessionContext,
    abox: ClipABox,
    ontology_source: OntologySource,
) -> Iterator[CandidateScore]:
    """Evaluează perechile cu aceeași pondere pentru fiecare proprietate."""
    appearances = clip_occurrences(context, abox)
    schema = ontology_source.effective_graph
    excluded = set(schema.subjects(RDF.type, OWL.AnnotationProperty)) | {
        RDF.type, RDFS.label, RDFS.comment, OWL.sameAs, OWL.differentFrom,
    }
    known_individuals = {
        term for term in schema.subjects(RDF.type, OWL.NamedIndividual)
        if isinstance(term, URIRef)
    }

    @cache
    def read_properties(individual: Node) -> dict[URIRef, set[Node]]:
        properties: dict[URIRef, set[Node]] = defaultdict(set)
        for predicate, value in abox.graph.predicate_objects(individual):
            if predicate not in excluded:
                properties[predicate].add(value)
        return properties

    @cache
    def comparison_key(
        value: Node,
    ) -> Node | frozenset[tuple[URIRef, Node]] | None:
        if isinstance(value, Literal):
            return value
        if isinstance(value, URIRef) and value in known_individuals:
            return value
        if isinstance(value, (URIRef, BNode)):
            description = frozenset(
                (predicate, term)
                for predicate, values in read_properties(value).items()
                for term in values
                if isinstance(term, Literal) or term in known_individuals
            )
            if description:
                return description
        return None

    properties_by_class: dict[URIRef, set[URIRef]] = defaultdict(set)
    for appearance in appearances:
        properties = read_properties(appearance.individual_iri)
        for class_iri in appearance.classes:
            properties_by_class[class_iri].update(properties)

    for candidate in iter_clip_candidates(appearances, ontology_source):
        profile = {
            predicate
            for class_iri in (*candidate.left.classes, *candidate.right.classes)
            for predicate in properties_by_class[class_iri]
        }
        left = read_properties(candidate.left.individual_iri)
        right = read_properties(candidate.right.individual_iri)
        comparisons = []

        for predicate in sorted(profile, key=str):
            left_values = frozenset(left.get(predicate, ()))
            right_values = frozenset(right.get(predicate, ()))
            left_keys = {comparison_key(value) for value in left_values}
            right_keys = {comparison_key(value) for value in right_values}

            all_keys = left_keys | right_keys
            similarity = None
            if left_keys and right_keys and None not in all_keys:
                similarity = len(left_keys & right_keys) / len(all_keys)

            comparisons.append(PropertyComparison(
                predicate, left_values, right_values, similarity,
            ))

        measured = [
            item.similarity for item in comparisons if item.similarity is not None
        ]
        yield CandidateScore(
            candidate=candidate,
            comparisons=tuple(comparisons),
            score=sum(measured) / len(measured) if measured else None,
            coverage=len(measured) / len(profile) if profile else 0.0,
        )
