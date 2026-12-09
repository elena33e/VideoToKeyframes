"""Ascultătorii unei revizii sunt anunțați după fiecare schimbare reală."""

import unittest

from rdflib import Graph, RDF, URIRef

from ontology_population.revision import GraphRevision


CLASS_A = URIRef("urn:test:A")
CLASS_B = URIRef("urn:test:B")
ITEM = URIRef("urn:test:item")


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


if __name__ == "__main__":
    unittest.main()