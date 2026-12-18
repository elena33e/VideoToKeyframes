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


class RemoveWithIsolatedNeighborsTest(unittest.TestCase):
    """Întrebarea despre vecinii rămași fără nicio relație."""

    NEIGHBOR = URIRef("urn:test:isolated_neighbor")
    THIRD = URIRef("urn:test:third")

    def make_review(self, neighbor_occurrence=None, neighbor_has_other_link=False):
        graph = Graph(identifier=URIRef("urn:test:graph"))
        graph.add((INDIVIDUAL, RDF.type, ITEM))
        graph.add((self.NEIGHBOR, RDF.type, ITEM))
        graph.add((INDIVIDUAL, RELATION, self.NEIGHBOR))
        if neighbor_has_other_link:
            graph.add((self.THIRD, RDF.type, ITEM))
            graph.add((self.NEIGHBOR, RELATION, self.THIRD))
        revision = GraphRevision(graph)

        def occurrence_for(individual, _graph):
            if individual == self.NEIGHBOR:
                return neighbor_occurrence
            return None

        frame = SimpleNamespace(
            occurrence_for_individual=Mock(side_effect=occurrence_for)
        )
        review = SimpleNamespace(
            frames=[frame],
            selector=SimpleNamespace(current=lambda: 0),
            _current_revision=lambda: revision,
            _selected_individual=lambda: INDIVIDUAL,
            _get_identity_block=Mock(return_value=None),
            _render_tree=Mock(),
        )
        return review, revision

    def remove(self, review, answer):
        with patch("gui.ontology.review.messagebox") as box:
            box.askyesnocancel.return_value = answer
            OntologyReview._remove_selected_individual(review)
        return box

    def has_triples(self, revision, node):
        return len(list(revision.graph.triples((node, None, None)))) > 0

    def test_yes_removes_the_neighbor_in_one_undo(self):
        review, revision = self.make_review()

        box = self.remove(review, True)

        self.assertIn("isolated_neighbor", box.askyesnocancel.call_args.args[1])
        self.assertFalse(self.has_triples(revision, INDIVIDUAL))
        self.assertFalse(self.has_triples(revision, self.NEIGHBOR))
        self.assertTrue(revision.undo())
        self.assertTrue(self.has_triples(revision, INDIVIDUAL))
        self.assertTrue(self.has_triples(revision, self.NEIGHBOR))
        self.assertFalse(revision.can_undo)

    def test_no_removes_only_the_selected_individual(self):
        review, revision = self.make_review()

        self.remove(review, False)

        self.assertFalse(self.has_triples(revision, INDIVIDUAL))
        self.assertTrue(self.has_triples(revision, self.NEIGHBOR))
        review._render_tree.assert_called_once()

    def test_cancel_removes_nothing(self):
        review, revision = self.make_review()

        self.remove(review, None)

        self.assertTrue(self.has_triples(revision, INDIVIDUAL))
        self.assertTrue(self.has_triples(revision, self.NEIGHBOR))
        self.assertFalse(revision.can_undo)
        review._render_tree.assert_not_called()

    def test_no_question_when_the_neighbor_keeps_another_relation(self):
        review, revision = self.make_review(neighbor_has_other_link=True)

        box = self.remove(review, True)

        box.askyesnocancel.assert_not_called()
        self.assertFalse(self.has_triples(revision, INDIVIDUAL))
        self.assertTrue(self.has_triples(revision, self.NEIGHBOR))

    def test_neighbor_with_occurrence_is_not_offered(self):
        review, revision = self.make_review(neighbor_occurrence=OCCURRENCE)

        box = self.remove(review, True)

        box.askyesnocancel.assert_not_called()
        self.assertFalse(self.has_triples(revision, INDIVIDUAL))
        self.assertTrue(self.has_triples(revision, self.NEIGHBOR))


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
