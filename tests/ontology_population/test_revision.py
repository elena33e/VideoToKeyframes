"""Ascultătorii unei revizii sunt anunțați după fiecare schimbare reală."""

import unittest

from rdflib import Graph, Literal, OWL, RDF, RDFS, URIRef

from ontology_population.revision import GraphRevision


CLASS_A = URIRef("urn:test:A")
CLASS_B = URIRef("urn:test:B")
ITEM = URIRef("urn:test:item")
OTHER = URIRef("urn:test:other")
RELATION = URIRef("urn:test:relatedTo")


class GraphRevisionListenerTest(unittest.TestCase):
    def setUp(self):
        graph = Graph(identifier=URIRef("urn:test:graph"))
        graph.add((ITEM, RDF.type, CLASS_A))
        self.revision = GraphRevision(
            graph,
            allowed_classes=frozenset({CLASS_A, CLASS_B}),
        )
        self.calls = []
        self.revision.add_listener(self.calls.append)

    def test_edit_and_undo_notify_with_the_revision(self):
        self.assertTrue(
            self.revision.replace_type(ITEM, CLASS_A, CLASS_B)
        )
        self.assertEqual([self.revision], self.calls)

        self.assertTrue(self.revision.undo())
        self.assertEqual([self.revision, self.revision], self.calls)

    def test_rejected_edit_and_empty_undo_do_not_notify(self):
        self.assertFalse(
            self.revision.replace_type(
                ITEM, CLASS_A, URIRef("urn:test:unknown")
            )
        )
        self.assertFalse(self.revision.undo())
        self.assertEqual([], self.calls)

    def test_same_listener_is_added_once(self):
        self.revision.add_listener(self.calls.append)
        self.revision.add_type(ITEM, CLASS_B)

        self.assertEqual(1, len(self.calls))


class GraphRevisionRemoveIndividualTest(unittest.TestCase):
    def setUp(self):
        graph = Graph(identifier=URIRef("urn:test:graph"))
        graph.add((ITEM, RDF.type, CLASS_A))
        graph.add((ITEM, RDFS.label, Literal("item")))
        graph.add((ITEM, RELATION, OTHER))
        graph.add((OTHER, RDF.type, CLASS_B))
        graph.add((OTHER, RDFS.label, Literal("other")))
        graph.add((OTHER, RELATION, ITEM))
        self.original = set(graph)
        self.revision = GraphRevision(
            graph,
            allowed_classes=frozenset({CLASS_A, CLASS_B}),
        )
        self.calls = []
        self.revision.add_listener(self.calls.append)

    def test_removes_triples_with_the_individual_as_subject_or_object(self):
        self.assertTrue(self.revision.remove_individual(ITEM))

        self.assertEqual(
            {
                (OTHER, RDF.type, CLASS_B),
                (OTHER, RDFS.label, Literal("other")),
            },
            set(self.revision.graph),
        )

    def test_one_undo_restores_the_whole_removal(self):
        self.revision.remove_individual(ITEM)
        self.assertEqual([self.revision], self.calls)

        self.assertTrue(self.revision.undo())

        self.assertEqual(self.original, set(self.revision.graph))
        self.assertFalse(self.revision.can_undo)
        self.assertEqual([self.revision, self.revision], self.calls)

    def test_self_relation_is_removed_and_restored(self):
        self.revision.graph.add((ITEM, RELATION, ITEM))
        before = set(self.revision.graph)

        self.assertTrue(self.revision.remove_individual(ITEM))
        self.assertNotIn((ITEM, RELATION, ITEM), self.revision.graph)

        self.assertTrue(self.revision.undo())
        self.assertEqual(before, set(self.revision.graph))

    def test_node_without_a_type_is_not_removed(self):
        for node in (CLASS_A, URIRef("urn:test:missing")):
            with self.subTest(node=node):
                self.assertFalse(self.revision.remove_individual(node))

        self.assertEqual(self.original, set(self.revision.graph))
        self.assertFalse(self.revision.can_undo)
        self.assertEqual([], self.calls)


class GraphRevisionUndoLossTest(unittest.TestCase):
    def setUp(self):
        graph = Graph(identifier=URIRef("urn:test:graph"))
        graph.add((OTHER, RDF.type, CLASS_B))
        self.revision = GraphRevision(
            graph,
            allowed_classes=frozenset({CLASS_A, CLASS_B}),
        )

    def test_nothing_is_lost_without_history(self):
        self.assertEqual((), self.revision.individuals_lost_by_undo())

    def test_undoing_the_first_type_loses_the_individual(self):
        self.assertTrue(self.revision.add_type(ITEM, CLASS_A))

        self.assertEqual((ITEM,), self.revision.individuals_lost_by_undo())

    def test_undoing_a_type_replacement_keeps_the_individual(self):
        self.assertTrue(self.revision.add_type(ITEM, CLASS_A))
        self.assertTrue(self.revision.replace_type(ITEM, CLASS_A, CLASS_B))

        self.assertEqual((), self.revision.individuals_lost_by_undo())

    def test_undoing_a_removal_loses_nothing(self):
        self.assertTrue(self.revision.add_type(ITEM, CLASS_A))
        self.assertTrue(self.revision.remove_individual(ITEM))

        self.assertEqual((), self.revision.individuals_lost_by_undo())

    def test_named_individual_type_does_not_count_as_a_class(self):
        graph = Graph(identifier=URIRef("urn:test:graph"))
        graph.add((ITEM, RDF.type, OWL.NamedIndividual))
        revision = GraphRevision(graph, allowed_classes=frozenset({CLASS_A}))
        self.assertTrue(revision.add_type(ITEM, CLASS_A))

        self.assertEqual((ITEM,), revision.individuals_lost_by_undo())


if __name__ == "__main__":
    unittest.main()