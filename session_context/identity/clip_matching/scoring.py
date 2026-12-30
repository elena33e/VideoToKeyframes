"""Scor și acoperire pentru perechile dintr-un clip.

Scorul adaptează afinitatea de instanță din HMatch(I) (Castano et al., 2008):

    IA(i1, i2) = 2 * sum(FS * W) / (sum(W la i1) + sum(W la i2))

Diferențe față de articol, impuse de graful produs din cadre:

- slotul unei valori este predicatul ultimei muchii care duce la ea,
  nu calea întreagă; aceeași informație găsită pe căi diferite în două
  cadre ajunge în același slot;
- tipul direct al apariției este un slot comparat, ca în HMatch 2.0;
  el nu identifică (pondere 0) când clasa este prea generală, după
  conținutul ei informațional (Seco et al., 2004), sau când alt obiect
  din cadru i se potrivește la fel de bine;
- strategia este cea optimistă: un slot valorizat la o singură apariție
  nu intră în calcul, iar o valoare în plus nu este o diferență;
- indivizii deduși, fără apariție observată, nu sunt dovezi;
- ponderile și pragul t nu sunt calibrate: sunt valori implicite;
- acoperirea nu vine din articol.
"""

from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cache

from rdflib import BNode, Graph, Literal, OWL, RDF, RDFS, URIRef
from rdflib.term import Node

from ontology.reader import OntologySource
from ontology.type_relations import ClassRelationIndex, TypeRelationReport
from session_context.models import SessionContext

from ..abox import ClipABox
from .matcher import (
    MatchCandidate,
    MatchOccurrence,
    clip_occurrences,
    iter_clip_candidates,
)


@dataclass(frozen=True)
class ScoringSettings:
    """Valorile implicite nu sunt calibrate pe date adnotate."""

    threshold: float = 0.75
    type_weight: float = 1.0
    slot_weight: float = 0.5
    # Conținutul informațional de la care clasa spune ceva despre obiect
    minimum_type_specificity: float = 0.65
    weights_by_predicate: Mapping[URIRef, float] = field(default_factory=dict)
    max_depth: int = 2

    def weight_of(self, predicate: URIRef) -> float:
        return self.weights_by_predicate.get(predicate, self.slot_weight)


@dataclass(frozen=True)
class PropertyComparison:
    """Un slot comparat. Pentru tip, predicate este rdf:type."""

    predicate: URIRef
    left_values: frozenset[Node]
    right_values: frozenset[Node]
    similarity: float | None
    weight: float = 0.0
    matched: bool = False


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
    settings: ScoringSettings | None = None,
) -> Iterator[CandidateScore]:
    """Evaluează perechile unui clip, pornind de la ABox-ul comun."""
    appearances = clip_occurrences(context, abox)
    yield from iter_appearance_scores(
        appearances, abox.graph, ontology_source, settings,
    )


def type_similarity(
    left_classes: tuple[URIRef, ...],
    right_classes: tuple[URIRef, ...],
    inspect_classes: Callable[[str, str], TypeRelationReport],
) -> float:
    """1.0 pentru aceeași clasă; altfel 1 / (1 + lungimea căii subClassOf)."""
    best = 0.0
    for left_class in left_classes:
        for right_class in right_classes:
            if left_class == right_class:
                return 1.0

            report = inspect_classes(str(left_class), str(right_class))
            distance = None
            for path in (report.left_to_right, report.right_to_left):
                if path is None:
                    continue
                if distance is None or len(path) < distance:
                    distance = len(path)
            if distance is None:
                continue

            value = 1.0 / (1.0 + distance)
            if value > best:
                best = value
    return best


def read_slots(
    graph: Graph,
    individual: Node,
    excluded: set[URIRef],
    known_individuals: set[URIRef],
    observed_individuals: set[URIRef],
    max_depth: int,
) -> dict[URIRef, set[Node]]:
    """Adună valorile apariției, indiferent pe ce cale ajung la ea.

    Un literal sau un individ al ontologiei intră ca atare, iar un obiect
    observat intră prin clasele lui. Un individ dedus nu este dovadă, fiindcă
    modelul îl scrie la un cadru și îl omite la altul; prin el se ajunge
    numai la literali și la indivizii ontologiei.
    Cheia este predicatul ultimei muchii.
    """
    slots: dict[URIRef, set[Node]] = defaultdict(set)
    visited = {individual}
    frontier = [individual]
    depth = 0

    while frontier and depth < max_depth:
        next_frontier = []
        for node in frontier:
            node_is_observed = node in observed_individuals

            for predicate, value in graph.predicate_objects(node):
                if predicate in excluded:
                    continue

                if isinstance(value, Literal):
                    slots[predicate].add(value)
                    continue

                if isinstance(value, URIRef) and value in known_individuals:
                    slots[predicate].add(value)
                    continue

                if not isinstance(value, (URIRef, BNode)):
                    continue

                if value in observed_individuals:
                    if not node_is_observed:
                        continue

                    for class_iri in graph.objects(value, RDF.type):
                        if not isinstance(class_iri, URIRef):
                            continue
                        if class_iri in (OWL.NamedIndividual, OWL.Thing):
                            continue
                        slots[predicate].add(class_iri)

                if value not in visited:
                    visited.add(value)
                    next_frontier.append(value)

        frontier = next_frontier
        depth += 1

    return slots


def has_competitor(
    candidate: MatchCandidate,
    partners: dict[URIRef, set[URIRef]],
    frame_by_occurrence: dict[URIRef, str],
) -> bool:
    """Tipul nu identifică dacă alt obiect din același cadru i se potrivește.

    partners conține doar perechile cu similaritate de tip peste prag.
    Dacă în cadrul stâng mai este o apariție care se potrivește la fel
    de bine cu cea dreaptă (sau invers), clasa singură nu spune care dintre
    ele este obiectul.
    """
    left = candidate.left
    right = candidate.right

    for other in partners[right.occurrence_iri]:
        if other == left.occurrence_iri:
            continue
        if frame_by_occurrence[other] == left.frame_id:
            return True

    for other in partners[left.occurrence_iri]:
        if other == right.occurrence_iri:
            continue
        if frame_by_occurrence[other] == right.frame_id:
            return True

    return False


def value_overlap(left: frozenset[Node], right: frozenset[Node]) -> float:
    """Cât din mulțimea mai mică se regăsește în cealaltă.

    O valoare în plus la o apariție poate fi omisă la cealaltă, deci nu
    este o diferență.
    """
    smaller = min(len(left), len(right))
    if smaller == 0:
        return 0.0
    return len(left & right) / smaller


def iter_appearance_scores(
    appearances: tuple[MatchOccurrence, ...],
    graph: Graph,
    ontology_source: OntologySource,
    settings: ScoringSettings | None = None,
) -> Iterator[CandidateScore]:
    """Evaluează perechile după afinitatea de instanță (vezi modulul)."""
    if settings is None:
        settings = ScoringSettings()

    schema = ontology_source.effective_graph
    excluded = set(schema.subjects(RDF.type, OWL.AnnotationProperty))
    excluded.update((
        RDF.type, RDFS.label, RDFS.comment, OWL.sameAs, OWL.differentFrom,
    ))

    known_individuals = set()
    for term in schema.subjects(RDF.type, OWL.NamedIndividual):
        if isinstance(term, URIRef):
            known_individuals.add(term)

    observed_individuals = set()
    for appearance in appearances:
        observed_individuals.add(appearance.individual_iri)

    class_relations = ClassRelationIndex(ontology_source)
    inspect_classes = cache(class_relations.inspect)

    @cache
    def is_specific(class_iri: URIRef) -> bool:
        """O clasă prea generală denumește o categorie, nu un obiect."""
        specificity = class_relations.information_content(str(class_iri))
        return specificity >= settings.minimum_type_specificity

    def has_specific_type(occurrence: MatchOccurrence) -> bool:
        for class_iri in occurrence.classes:
            if is_specific(class_iri):
                return True
        return False

    slots_cache: dict[Node, dict[URIRef, set[Node]]] = {}

    def slots_of(individual: Node) -> dict[URIRef, set[Node]]:
        if individual not in slots_cache:
            slots_cache[individual] = read_slots(
                graph, individual, excluded, known_individuals,
                observed_individuals, settings.max_depth,
            )
        return slots_cache[individual]

    candidates = list(
        iter_clip_candidates(appearances, ontology_source, inspect_classes)
    )

    frame_by_occurrence: dict[URIRef, str] = {}
    for appearance in appearances:
        frame_by_occurrence[appearance.occurrence_iri] = appearance.frame_id

    type_values: list[float] = []
    partners: dict[URIRef, set[URIRef]] = defaultdict(set)
    for candidate in candidates:
        value = type_similarity(
            candidate.left.classes, candidate.right.classes, inspect_classes,
        )
        type_values.append(value)
        if value < settings.threshold:
            continue
        partners[candidate.left.occurrence_iri].add(
            candidate.right.occurrence_iri
        )
        partners[candidate.right.occurrence_iri].add(
            candidate.left.occurrence_iri
        )

    for candidate, type_value in zip(candidates, type_values):
        left_slots = slots_of(candidate.left.individual_iri)
        right_slots = slots_of(candidate.right.individual_iri)
        comparisons: list[PropertyComparison] = []

        type_weight = settings.type_weight
        if not has_specific_type(candidate.left):
            type_weight = 0.0
        elif not has_specific_type(candidate.right):
            type_weight = 0.0
        elif has_competitor(candidate, partners, frame_by_occurrence):
            type_weight = 0.0

        comparisons.append(PropertyComparison(
            predicate=RDF.type,
            left_values=frozenset(candidate.left.classes),
            right_values=frozenset(candidate.right.classes),
            similarity=type_value,
            weight=type_weight,
            matched=type_value >= settings.threshold,
        ))

        predicates = set(left_slots) | set(right_slots)
        for predicate in sorted(predicates, key=str):
            left_values = frozenset(left_slots.get(predicate, ()))
            right_values = frozenset(right_slots.get(predicate, ()))

            similarity = None
            matched = False
            if left_values and right_values:
                similarity = value_overlap(left_values, right_values)
                matched = similarity >= settings.threshold

            comparisons.append(PropertyComparison(
                predicate=predicate,
                left_values=left_values,
                right_values=right_values,
                similarity=similarity,
                weight=settings.weight_of(predicate),
                matched=matched,
            ))

        compared_weight = 0.0
        matched_weight = 0.0
        available_weight = 0.0
        for item in comparisons:
            available_weight += item.weight
            if item.similarity is None:
                continue
            compared_weight += item.weight
            if item.matched:
                matched_weight += item.weight

        # Același slot are aceeași pondere la ambele apariții, deci
        # numitorul din articol devine suma ponderilor slotului, de două ori.
        score = None
        if compared_weight > 0.0:
            score = 2.0 * matched_weight / (compared_weight + compared_weight)

        coverage = 0.0
        if available_weight > 0.0:
            coverage = compared_weight / available_weight

        yield CandidateScore(
            candidate=candidate,
            comparisons=tuple(comparisons),
            score=score,
            coverage=coverage,
        )
