"""Anularea nu lasă într-un grup confirmat o apariție scoasă din minigraf.

Fereastra Tk nu este creată: metoda este apelată pe un obiect simulat.
"""

import unittest
from types import MethodType, SimpleNamespace
from unittest.mock import Mock

from rdflib import Graph, RDF, URIRef

from gui.ontology.review import LEAVE_GROUP_INTRO, OntologyReview
from ontology_population.revision import GraphRevision

CLASS_A = URIRef("urn:test:A")
CLASS_B = URIRef("urn:test:B")
INDIVIDUAL = URIRef("urn:test:graph:instance:source:o1")
OCCURRENCE = URIRef("urn:test:occurrence")


class UndoEditTest(unittest.TestCase):
    def make_review(self, leave_confirmed_group):
        graph = Graph(identifier=URIRef("urn:test:graph"))
        revision = GraphRevision(
            graph,
            allowed_classes=frozenset({CLASS_A, CLASS_B}),
        )
        self.assertTrue(revision.add_type(INDIVIDUAL, CLASS_A))

        frame = SimpleNamespace(
            occurrence_for_individual=Mock(return_value=OCCURRENCE)
        )
        review = SimpleNamespace(
            frames=[frame],
            selector=SimpleNamespace(current=lambda: 0),
            _current_revision=lambda: revision,
            _selected_type=lambda: None,
            _leave_confirmed_group=leave_confirmed_group,
            _render_tree=Mock(),
        )
        review._leave_group = MethodType(OntologyReview._leave_group, review)
        return review, revision

    def individual_exists(self, revision):
        triples = list(revision.graph.triples((INDIVIDUAL, None, None)))
        return len(triples) > 0

    def test_undo_stops_when_the_occurrence_stays_in_its_group(self):
        leave = Mock(return_value=False)
        review, revision = self.make_review(leave)

        OntologyReview._undo_edit(review)

        leave.assert_called_once_with(
            OCCURRENCE, "o1 [cadrul 1]", LEAVE_GROUP_INTRO,
        )
        self.assertTrue(self.individual_exists(revision))
        self.assertTrue(revision.can_undo)
        review._render_tree.assert_not_called()

    def test_undo_continues_after_the_occurrence_left_its_group(self):
        review, revision = self.make_review(Mock(return_value=True))

        OntologyReview._undo_edit(review)

        self.assertFalse(self.individual_exists(revision))
        review._render_tree.assert_called_once_with(None)

    def test_undo_works_outside_a_confirmed_group(self):
        review, revision = self.make_review(Mock(return_value=None))

        OntologyReview._undo_edit(review)

        self.assertFalse(self.individual_exists(revision))
        review._render_tree.assert_called_once_with(None)

    def test_undo_that_keeps_the_individual_does_not_touch_the_group(self):
        leave = Mock(return_value=False)
        review, revision = self.make_review(leave)
        self.assertTrue(revision.replace_type(INDIVIDUAL, CLASS_A, CLASS_B))

        OntologyReview._undo_edit(review)

        self.assertIn((INDIVIDUAL, RDF.type, CLASS_A), revision.graph)
        leave.assert_not_called()
        review._render_tree.assert_called_once_with(None)


if __name__ == "__main__":
    unittest.main()
