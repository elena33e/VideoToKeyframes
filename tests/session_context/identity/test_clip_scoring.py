"""Scorul de clip: IA cu strategie optimistă, tip comparat și gardă de tip."""

import unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from rdflib import Graph, Literal, RDF, RDFS, URIRef

from ontology.reader import OntologySource
from session_context.identity.clip_matching.matcher import MatchOccurrence
from session_context.identity.clip_matching.scoring import (
    ScoringSettings,
    iter_appearance_scores,
)


EX = "https://example.test/scoring#"

EGG = URIRef(EX + "Egg")
VESSEL = URIRef(EX + "Vessel")
PHYSICAL = URIRef(EX + "PhysicalObject")
DIMENSION = URIRef(EX + "Lustrous")
FEATURE = URIRef(EX + "Feature")

HAS_DIMENSION = URIRef(EX + "hasDimension")
BEARS_FEATURE = URIRef(EX + "bearsFeature")
HAS_COLOUR = URIRef(EX + "hasColour")


def iri(name):
    return URIRef(EX + name)


def occurrence(name, frame_id, class_iri):
    return MatchOccurrence(
        occurrence_iri=iri("occ-" + name),
        individual_iri=iri("ind-" + name),
        frame_id=frame_id,
        classes=(class_iri,),
    )


class FakeClassRelationIndex:
    """Cunoaște doar relațiile și specificitățile din ontology_source."""

    def __init__(self, ontology_source):
        self.relations = ontology_source.relations
        self.specificity = ontology_source.specificity

    def information_content(self, class_iri):
        return self.specificity.get(class_iri, 1.0)

    def inspect(self, left_class, right_class):
        left_to_right = None
        right_to_left = None

        if left_class == right_class:
            left_to_right = ()
        elif (left_class, right_class) in self.relations:
            left_to_right = self.relations[(left_class, right_class)]
        elif (right_class, left_class) in self.relations:
            right_to_left = self.relations[(right_class, left_class)]

        return SimpleNamespace(
            declared_disjoint=(),
            left_to_right=left_to_right,
            right_to_left=right_to_left,
        )


def make_source(subclass_pairs=(), specificity=None):
    """Ontologie minimă: subclass_pairs sunt (subclasă, superclasă).

    O clasă absentă din specificity este considerată cea mai specifică.
    """
    schema = Graph()
    relations = {}
    for subclass, superclass in subclass_pairs:
        schema.add((subclass, RDFS.subClassOf, superclass))
        relations[(str(subclass), str(superclass))] = ("step",)
    return SimpleNamespace(
        effective_graph=schema,
        relations=relations,
        specificity=specificity or {},
    )


class ClipScoringTest(unittest.TestCase):
    def setUp(self):
        patcher = patch(
            "session_context.identity.clip_matching.scoring."
            "ClassRelationIndex",
            FakeClassRelationIndex,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def score(self, appearances, graph, source=None, settings=None):
        if source is None:
            source = make_source()
        return list(iter_appearance_scores(
            tuple(appearances), graph, source, settings,
        ))

    def test_same_class_alone_gives_full_score_and_coverage(self):
        left = occurrence("a", "frame-1", VESSEL)
        right = occurrence("b", "frame-2", VESSEL)

        items = self.score([left, right], Graph())

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].score, 1.0)
        self.assertEqual(items[0].coverage, 1.0)

    def test_generic_class_does_not_identify(self):
        left = occurrence("a", "frame-1", PHYSICAL)
        right = occurrence("b", "frame-2", PHYSICAL)
        source = make_source(
            [(EGG, PHYSICAL)], specificity={str(PHYSICAL): 0.3},
        )

        items = self.score([left, right], Graph(), source)

        self.assertEqual(len(items), 1)
        self.assertIsNone(items[0].score)
        self.assertEqual(items[0].coverage, 0.0)

    def test_the_specificity_limit_decides_if_the_type_counts(self):
        left = occurrence("a", "frame-1", VESSEL)
        right = occurrence("b", "frame-2", VESSEL)
        source = make_source(specificity={str(VESSEL): 0.7})

        at_limit = self.score(
            [left, right], Graph(), source,
            ScoringSettings(minimum_type_specificity=0.7),
        )
        above = self.score(
            [left, right], Graph(), source,
            ScoringSettings(minimum_type_specificity=0.8),
        )

        self.assertEqual(at_limit[0].score, 1.0)
        self.assertIsNone(above[0].score)

    def test_two_look_alikes_in_one_frame_do_not_identify(self):
        left_one = occurrence("a1", "frame-1", VESSEL)
        left_two = occurrence("a2", "frame-1", VESSEL)
        right = occurrence("b", "frame-2", VESSEL)

        items = self.score([left_one, left_two, right], Graph())

        self.assertEqual(len(items), 2)
        for item in items:
            self.assertIsNone(item.score)

    def test_slot_found_on_different_paths_is_compared(self):
        graph = Graph()
        left = occurrence("a", "frame-1", EGG)
        right = occurrence("b", "frame-2", EGG)

        # Stânga: oul are direct dimensiunea.
        graph.add((iri("lustre-a"), RDF.type, DIMENSION))
        graph.add((left.individual_iri, HAS_DIMENSION, iri("lustre-a")))

        # Dreapta: oul poartă o trăsătură care are dimensiunea.
        graph.add((iri("feature-b"), RDF.type, FEATURE))
        graph.add((iri("lustre-b"), RDF.type, DIMENSION))
        graph.add((right.individual_iri, BEARS_FEATURE, iri("feature-b")))
        graph.add((iri("feature-b"), HAS_DIMENSION, iri("lustre-b")))

        items = self.score([left, right], graph)

        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item.score, 1.0)

        slots = {}
        for comparison in item.comparisons:
            slots[comparison.predicate] = comparison
        self.assertTrue(slots[HAS_DIMENSION].matched)
        self.assertIsNone(slots[BEARS_FEATURE].similarity)

    def test_value_missing_on_one_side_is_ignored_not_penalised(self):
        graph = Graph()
        left = occurrence("a", "frame-1", EGG)
        right = occurrence("b", "frame-2", EGG)
        graph.add((iri("lustre-b"), RDF.type, DIMENSION))
        graph.add((right.individual_iri, HAS_DIMENSION, iri("lustre-b")))

        items = self.score([left, right], graph)

        self.assertEqual(items[0].score, 1.0)
        self.assertAlmostEqual(items[0].coverage, 1.0 / 1.5)

    def test_different_literals_lower_the_score(self):
        graph = Graph()
        left = occurrence("a", "frame-1", EGG)
        right = occurrence("b", "frame-2", EGG)
        graph.add((left.individual_iri, HAS_COLOUR, Literal("roșu")))
        graph.add((right.individual_iri, HAS_COLOUR, Literal("negru")))

        items = self.score([left, right], graph)

        # Tip potrivit (1.0) și culoare diferită (0.5): 2 * 1.0 / (2 * 1.5).
        self.assertAlmostEqual(items[0].score, 2.0 / 3.0)
        self.assertEqual(items[0].coverage, 1.0)

    def test_labels_are_not_evidence(self):
        graph = Graph()
        left = occurrence("a", "frame-1", EGG)
        right = occurrence("b", "frame-2", EGG)
        graph.add((left.individual_iri, RDFS.label, Literal("Ou_01")))
        graph.add((right.individual_iri, RDFS.label, Literal("Ou_02")))

        items = self.score([left, right], graph)

        self.assertEqual(items[0].score, 1.0)
        self.assertEqual(len(items[0].comparisons), 1)

    def test_threshold_decides_which_slots_match(self):
        graph = Graph()
        left = occurrence("a", "frame-1", EGG)
        right = occurrence("b", "frame-2", EGG)
        graph.add((left.individual_iri, HAS_COLOUR, Literal("roșu")))
        graph.add((left.individual_iri, HAS_COLOUR, Literal("negru")))
        graph.add((right.individual_iri, HAS_COLOUR, Literal("roșu")))

        strict = self.score(
            [left, right], graph, settings=ScoringSettings(threshold=0.75),
        )
        loose = self.score(
            [left, right], graph, settings=ScoringSettings(threshold=0.50),
        )

        # Jaccard = 0.5: sub pragul 0.75, la pragul 0.50 se potrivește.
        self.assertAlmostEqual(strict[0].score, 2.0 / 3.0)
        self.assertEqual(loose[0].score, 1.0)


CRAFT_ONTOLOGY = """
@prefix ex: <https://example.test/scoring#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

ex:Artifact a owl:Class .
ex:Yarn a owl:Class ; rdfs:subClassOf ex:Artifact .
ex:YarnSegment a owl:Class ; rdfs:subClassOf ex:Yarn .
ex:Hook a owl:Class ; rdfs:subClassOf ex:Artifact .
ex:Needle a owl:Class ; rdfs:subClassOf ex:Artifact .
ex:Scissors a owl:Class ; rdfs:subClassOf ex:Artifact .
ex:Marker a owl:Class ; rdfs:subClassOf ex:Artifact .
ex:Person a owl:Class .
ex:Activity a owl:Class .
ex:Role a owl:Class .
"""


class ClassSpecificityTest(unittest.TestCase):
    """Specificitatea calculată din ierarhie, fără index simulat."""

    def setUp(self):
        self.source = OntologySource(
            path=Path("craft.ttl").resolve(),
            graph=Graph().parse(data=CRAFT_ONTOLOGY, format="turtle"),
            rdf_format="turtle",
            source_sha256=sha256(CRAFT_ONTOLOGY.encode("utf-8")).hexdigest(),
        )

    def score_of(self, class_iri):
        left = occurrence("a", "frame-1", class_iri)
        right = occurrence("b", "frame-2", class_iri)
        items = list(iter_appearance_scores(
            (left, right), Graph(), self.source,
        ))
        self.assertEqual(len(items), 1)
        return items[0].score

    def test_one_subclass_does_not_make_a_class_too_general(self):
        # La croșetat, Yarn are numai subclasa Yarn_Segment.
        self.assertEqual(self.score_of(iri("Yarn")), 1.0)

    def test_a_class_with_many_descendants_does_not_identify(self):
        self.assertIsNone(self.score_of(iri("Artifact")))


if __name__ == "__main__":
    unittest.main()
