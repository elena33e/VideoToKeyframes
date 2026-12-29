"""Ștergerea unui individ din minigraf ține cont de grupurile confirmate.

Fereastra Tk nu este creată: metodele sunt apelate pe un obiect simulat,
iar dialogul de ieșire din grup este înlocuit prin răspunsul lui.
"""

import unittest
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

from rdflib import Graph, RDF, URIRef

from gui.ontology.review import LEAVE_GROUP_INTRO, OntologyReview
from ontology_population.revision import GraphRevision

ITEM = URIRef("https://example.test/population#Item")
INDIVIDUAL = URIRef("urn:test:individual")
OTHER = URIRef("urn:test:other")
RELATION = URIRef("urn:test:related")
OCCURRENCE = URIRef("urn:test:occurrence")


def fake_review(revision, occurrence_for, leave_confirmed_group):
    """O revizie cu un singur cadru și individul INDIVIDUAL selectat."""
    frame = SimpleNamespace(
        occurrence_for_individual=Mock(side_effect=occurrence_for)
    )
    review = SimpleNamespace(
        frames=[frame],
        selector=SimpleNamespace(current=lambda: 0),
        _current_revision=lambda: revision,
        _selected_individual=lambda: INDIVIDUAL,
        _leave_confirmed_group=leave_confirmed_group,
        _render_tree=Mock(),
    )
    review._leave_group = MethodType(OntologyReview._leave_group, review)
    return review


class SelectedIndividualTest(unittest.TestCase):
    """Răspunsul dialogului: None în afara unui grup, True dacă a ieșit."""

    def make_review(self, leave_confirmed_group, occurrence=OCCURRENCE):
        graph = Graph(identifier=URIRef("urn:test:graph"))
        graph.add((INDIVIDUAL, RDF.type, ITEM))
        graph.add((INDIVIDUAL, RELATION, OTHER))
        revision = GraphRevision(graph)
        review = fake_review(
            revision,
            lambda _individual, _graph: occurrence,
            leave_confirmed_group,
        )
        return review, revision

    def remove(self, review):
        with patch("gui.ontology.review.messagebox"):
            OntologyReview._remove_selected_individual(review)

    def individual_exists(self, revision):
        triples = list(revision.graph.triples((INDIVIDUAL, None, None)))
        return len(triples) > 0

    def test_individual_without_source_occurrence_is_removed(self):
        leave = Mock(return_value=False)
        review, revision = self.make_review(leave, occurrence=None)

        self.remove(review)

        self.assertFalse(self.individual_exists(revision))
        leave.assert_not_called()
        review._render_tree.assert_called_once()

    def test_occurrence_outside_a_confirmed_group_is_removed(self):
        leave = Mock(return_value=None)
        review, revision = self.make_review(leave)

        self.remove(review)

        self.assertFalse(self.individual_exists(revision))
        leave.assert_called_once_with(
            OCCURRENCE, "individual [cadrul 1]", LEAVE_GROUP_INTRO,
        )

    def test_occurrence_that_left_its_group_is_removed(self):
        review, revision = self.make_review(Mock(return_value=True))

        self.remove(review)

        self.assertFalse(self.individual_exists(revision))
        review._render_tree.assert_called_once()

    def test_occurrence_that_stays_in_its_group_is_kept(self):
        review, revision = self.make_review(Mock(return_value=False))

        self.remove(review)

        self.assertTrue(self.individual_exists(revision))
        self.assertFalse(revision.can_undo)
        review._render_tree.assert_not_called()

    def test_without_callback_the_individual_is_removed(self):
        review, revision = self.make_review(None)

        self.remove(review)

        self.assertFalse(self.individual_exists(revision))

    def test_leaving_the_group_keeps_the_individual(self):
        leave = Mock(return_value=True)
        review, revision = self.make_review(leave)

        with patch("gui.ontology.review.messagebox") as box:
            OntologyReview._leave_selected_group(review)

        leave.assert_called_once_with(
            OCCURRENCE, "individual [cadrul 1]", "",
        )
        box.showinfo.assert_not_called()
        self.assertTrue(self.individual_exists(revision))
        self.assertFalse(revision.can_undo)

    def test_leaving_outside_a_group_only_explains_why(self):
        for label, answer, occurrence in (
            ("negrupată", None, OCCURRENCE),
            ("fără apariție", True, None),
        ):
            with self.subTest(label=label):
                review, _ = self.make_review(
                    Mock(return_value=answer), occurrence,
                )

                with patch("gui.ontology.review.messagebox") as box:
                    OntologyReview._leave_selected_group(review)

                self.assertIn(
                    "„individual [cadrul 1]” nu face parte dintr-un grup",
                    box.showinfo.call_args.args[1],
                )

    def cancel_separation(self, answer, occurrence=OCCURRENCE):
        """Apasă „Anulează o separare…”; întoarce callback-ul și mesajele."""
        review, revision = self.make_review(None, occurrence)
        review._cancel_separation = Mock(return_value=answer)
        with patch("gui.ontology.review.messagebox") as box:
            OntologyReview._cancel_selected_separation(review)

        self.assertTrue(self.individual_exists(revision))
        self.assertFalse(revision.can_undo)
        return review._cancel_separation, box

    def test_cancelling_a_separation_needs_no_extra_message(self):
        # False înseamnă că expertul a renunțat sau că bara arată motivul.
        for answer in (True, False):
            with self.subTest(answer=answer):
                cancel, box = self.cancel_separation(answer)

                cancel.assert_called_once_with(
                    OCCURRENCE, "individual [cadrul 1]",
                )
                box.showinfo.assert_not_called()

    def test_an_individual_without_separations_is_explained(self):
        for label, occurrence in (
            ("fără separări", OCCURRENCE),
            ("fără apariție", None),
        ):
            with self.subTest(label=label):
                cancel, box = self.cancel_separation(None, occurrence)

                self.assertEqual(
                    occurrence is not None, cancel.called,
                )
                self.assertIn(
                    "„individual [cadrul 1]” nu este separat",
                    box.showinfo.call_args.args[1],
                )


class RemoveWithIsolatedNeighborsTest(unittest.TestCase):
    """Întrebarea despre vecinii rămași fără nicio relație."""

    NEIGHBOR = URIRef("urn:test:isolated_neighbor")
    THIRD = URIRef("urn:test:third")

    def make_review(
        self,
        neighbor_occurrence=None,
        neighbor_has_other_link=False,
        occurrence=None,
        leave_confirmed_group=None,
    ):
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
            return occurrence

        review = fake_review(revision, occurrence_for, leave_confirmed_group)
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

    def test_cancelled_question_does_not_reach_the_confirmed_group(self):
        leave = Mock(return_value=True)
        review, revision = self.make_review(
            occurrence=OCCURRENCE, leave_confirmed_group=leave,
        )

        self.remove(review, None)

        leave.assert_not_called()
        self.assertTrue(self.has_triples(revision, INDIVIDUAL))

    def test_staying_in_the_group_keeps_the_neighbor_too(self):
        review, revision = self.make_review(
            occurrence=OCCURRENCE,
            leave_confirmed_group=Mock(return_value=False),
        )

        self.remove(review, True)

        self.assertTrue(self.has_triples(revision, INDIVIDUAL))
        self.assertTrue(self.has_triples(revision, self.NEIGHBOR))
        self.assertFalse(revision.can_undo)


if __name__ == "__main__":
    unittest.main()
