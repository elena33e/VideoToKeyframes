"""Ștergerea unui individ din minigraf respectă deciziile de identitate.

Fereastra Tk nu este creată: metodele sunt apelate pe un obiect simulat,
iar contextul de sesiune este înlocuit prin funcția care citește asocierea.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from rdflib import Graph, RDF, URIRef

from gui.ontology.review import OntologyReview
from gui.ontology.window import OntologyWindow
from ontology_population.revision import GraphRevision

ITEM = URIRef("https://example.test/population#Item")
INDIVIDUAL = URIRef("urn:test:individual")
OTHER = URIRef("urn:test:other")
RELATION = URIRef("urn:test:related")
OCCURRENCE = URIRef("urn:test:occurrence")


class RemoveSelectedIndividualTest(unittest.TestCase):
    def make_review(self, get_identity_block, occurrence):
        graph = Graph(identifier=URIRef("urn:test:graph"))
        graph.add((INDIVIDUAL, RDF.type, ITEM))
        graph.add((INDIVIDUAL, RELATION, OTHER))
        revision = GraphRevision(graph)

        frame = SimpleNamespace(
            occurrence_for_individual=Mock(return_value=occurrence)
        )
        review = SimpleNamespace(
            frames=[frame],
            selector=SimpleNamespace(current=lambda: 0),
            _current_revision=lambda: revision,
            _selected_individual=lambda: INDIVIDUAL,
            _get_identity_block=get_identity_block,
            _render_tree=Mock(),
        )
        return review, revision

    def remove(self, review):
        with patch("gui.ontology.review.messagebox") as box:
            OntologyReview._remove_selected_individual(review)
        return box

    def individual_exists(self, revision):
        triples = list(revision.graph.triples((INDIVIDUAL, None, None)))
        return len(triples) > 0

    def test_individual_without_source_occurrence_is_removed(self):
        block = Mock(return_value="blocat")
        review, revision = self.make_review(block, None)

        box = self.remove(review)

        self.assertFalse(self.individual_exists(revision))
        block.assert_not_called()
        box.showinfo.assert_not_called()
        review._render_tree.assert_called_once()

    def test_occurrence_without_association_is_removed(self):
        block = Mock(return_value=None)
        review, revision = self.make_review(block, OCCURRENCE)

        self.remove(review)

        self.assertFalse(self.individual_exists(revision))
        block.assert_called_once_with(OCCURRENCE)

    def test_occurrence_with_association_is_kept_and_reason_shown(self):
        block = Mock(return_value="motiv")
        review, revision = self.make_review(block, OCCURRENCE)

        box = self.remove(review)

        self.assertTrue(self.individual_exists(revision))
        self.assertFalse(revision.can_undo)
        self.assertEqual("motiv", box.showinfo.call_args.args[1])
        review._render_tree.assert_not_called()

    def test_unreadable_identity_state_blocks_the_removal(self):
        block = Mock(side_effect=ValueError("stare ilizibilă"))
        review, revision = self.make_review(block, OCCURRENCE)

        box = self.remove(review)

        self.assertTrue(self.individual_exists(revision))
        self.assertEqual("stare ilizibilă", box.showinfo.call_args.args[1])

    def test_without_callback_the_individual_is_removed(self):
        review, revision = self.make_review(None, OCCURRENCE)

        self.remove(review)

        self.assertFalse(self.individual_exists(revision))


class IdentityBlockTest(unittest.TestCase):
    def make_window(self, context):
        return SimpleNamespace(
            get_session_context=None,
            session_context=context,
        )

    def test_no_context_means_no_block(self):
        window = self.make_window(None)

        self.assertIsNone(
            OntologyWindow._identity_block(window, OCCURRENCE)
        )

    def test_occurrence_without_tracked_object_is_not_blocked(self):
        window = self.make_window(object())

        with patch(
            "gui.ontology.window.object_for_occurrence",
            return_value=None,
        ):
            self.assertIsNone(
                OntologyWindow._identity_block(window, OCCURRENCE)
            )

    def test_occurrence_with_tracked_object_is_blocked(self):
        context = object()
        window = self.make_window(context)

        with patch(
            "gui.ontology.window.object_for_occurrence",
            return_value=URIRef("urn:test:tracked"),
        ) as reader:
            reason = OntologyWindow._identity_block(window, OCCURRENCE)

        reader.assert_called_once_with(context, OCCURRENCE)
        self.assertIn("asociere de identitate", reason)

    def test_current_context_is_read_from_the_callback_when_present(self):
        current = object()
        window = SimpleNamespace(
            get_session_context=lambda: current,
            session_context=object(),
        )

        with patch(
            "gui.ontology.window.object_for_occurrence",
            return_value=None,
        ) as reader:
            OntologyWindow._identity_block(window, OCCURRENCE)

        reader.assert_called_once_with(current, OCCURRENCE)


if __name__ == "__main__":
    unittest.main()
