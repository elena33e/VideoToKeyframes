"""Anularea nu poate scoate din minigraf o apariție cu asociere de identitate.

Fereastra Tk nu este creată: metoda este apelată pe un obiect simulat.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from rdflib import Graph, RDF, URIRef

from gui.ontology.review import OntologyReview
from ontology_population.revision import GraphRevision

CLASS_A = URIRef("urn:test:A")
CLASS_B = URIRef("urn:test:B")
INDIVIDUAL = URIRef("urn:test:graph:instance:source:o1")
OCCURRENCE = URIRef("urn:test:occurrence")


class UndoEditTest(unittest.TestCase):
    def make_review(self, get_identity_block):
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
            _get_identity_block=get_identity_block,
            _render_tree=Mock(),
        )
        return review, revision

    def undo(self, review):
        with patch("gui.ontology.review.messagebox") as box:
            OntologyReview._undo_edit(review)
        return box

    def individual_exists(self, revision):
        triples = list(revision.graph.triples((INDIVIDUAL, None, None)))
        return len(triples) > 0

    def test_undo_that_removes_an_associated_occurrence_is_blocked(self):
        block = Mock(return_value="blocat")
        review, revision = self.make_review(block)

        box = self.undo(review)

        self.assertTrue(self.individual_exists(revision))
        self.assertTrue(revision.can_undo)
        block.assert_called_once_with(OCCURRENCE)
        self.assertEqual("blocat", box.showinfo.call_args.args[1])
        review._render_tree.assert_not_called()

    def test_undo_works_when_the_occurrence_has_no_association(self):
        block = Mock(return_value=None)
        review, revision = self.make_review(block)

        box = self.undo(review)

        self.assertFalse(self.individual_exists(revision))
        box.showinfo.assert_not_called()
        review._render_tree.assert_called_once_with(None)

    def test_undo_that_keeps_the_individual_is_not_blocked(self):
        block = Mock(return_value="blocat")
        review, revision = self.make_review(block)
        self.assertTrue(revision.replace_type(INDIVIDUAL, CLASS_A, CLASS_B))

        box = self.undo(review)

        self.assertIn((INDIVIDUAL, RDF.type, CLASS_A), revision.graph)
        block.assert_not_called()
        box.showinfo.assert_not_called()
        review._render_tree.assert_called_once_with(None)


if __name__ == "__main__":
    unittest.main()
