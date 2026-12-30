"""Popularea reluată și fereastra redeschisă în aceeași sesiune.

Fiecare cadru se populează o singură dată, iar la redeschidere revizia se
reface cu editările și verificările ei. LLM-ul și reasonerul sunt simulate.
"""

import unittest
from dataclasses import replace
from unittest.mock import patch

from rdflib import RDF, URIRef

import tests.gui.test_population_context as population_fixtures
import tests.gui.test_workflow_gui as workflow_fixtures


ENTITY = {
    "id": "e1",
    "name": "element",
    "characteristics": [{
        "name": "culoare",
        "value": "roșu",
        "uncertain": False,
    }],
    "location": "centru",
    "visibility": "partial",
    "uncertain": False,
}


class PopulationResumeTest(unittest.TestCase):
    def setUp(self):
        self.fixture = population_fixtures.PopulationContextGUITest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.app = self.fixture.app

        frame_ids = []
        for state in self.app.session.frames:
            frame_ids.append(state.frame_id)
        self.first, self.second = frame_ids

    @property
    def window(self):
        return self.fixture.window

    def select(self, *frame_ids):
        """Bifează exact cadrele date, ca în pasul de selectare."""
        self.app.gallery.set_selected(frame_ids)
        self.app._selection_changed()

    def reopen(self):
        self.window.close()
        self.assertFalse(self.window.winfo_exists())
        self.app._open_ontology()
        self.fixture.window = self.app.ontology_window
        self.assertTrue(self.window.winfo_exists())

    def populate(self):
        self.fixture.generate()
        self.fixture.finish_generation()
        self.assertEqual([], self.window.context_errors)

    def populate_only_the_first(self):
        self.select(self.first)
        self.reopen()
        self.populate()

    def button_state(self):
        return str(self.window.generate_button.cget("state"))

    def review_frame_ids(self):
        frame_ids = []
        for frame in self.window.review.frames:
            frame_ids.append(frame.frame_id)
        return frame_ids

    def check_labels(self):
        """Starea verificării, așa cum apare în lista „Cadru”."""
        values = self.window.review.selector.cget("values")
        labels = []
        for value in self.window.tk.splitlist(values):
            labels.append(value.rsplit(" — ", 1)[1])
        return labels

    def test_second_population_takes_only_the_remaining_frames(self):
        self.populate_only_the_first()
        self.assertEqual([self.first], self.review_frame_ids())

        self.select(self.first, self.second)
        self.reopen()
        self.assertEqual("normal", self.button_state())

        requests = self.fixture.fake.requests
        requests.clear()
        self.populate()

        self.assertEqual(1, len(requests))
        self.assertEqual(1, len(requests[0]["observations"]))
        self.assertEqual(
            [self.first, self.second], self.review_frame_ids(),
        )
        records = self.fixture.records(self.app.session_context)
        self.assertEqual(2, len(records))

    def test_the_button_is_disabled_when_every_frame_is_populated(self):
        self.assertEqual("normal", self.button_state())

        self.populate()
        self.assertEqual("disabled", self.button_state())

        self.reopen()
        self.assertEqual("disabled", self.button_state())

        with patch("gui.ontology.window.Thread") as thread:
            self.window._start()
        thread.assert_not_called()

    def test_new_frames_join_the_existing_review(self):
        self.populate_only_the_first()
        self.select(self.first, self.second)
        self.reopen()
        review = self.window.review
        self.fixture.select_source_individual(review)
        analysis_id = review.frames[0].analysis_id
        revision = review.revisions[analysis_id]

        self.populate()

        self.assertIs(review, self.window.review)
        self.assertIs(revision, review.revisions[analysis_id])
        self.assertTrue(revision.can_undo)
        self.assertEqual(2, len(review.frames))

    def test_reopening_restores_the_edits(self):
        self.populate()
        review = self.window.review
        self.fixture.select_source_individual(review)
        frame = review.frames[0]
        revision = review.revisions[frame.analysis_id]
        individual = URIRef(frame.entity_iris_by_source_id["e1"])

        self.reopen()

        restored = self.window.review
        self.assertIsNotNone(restored)
        self.assertIsNot(review, restored)
        self.assertIs(revision, restored.revisions[frame.analysis_id])
        self.assertIsNotNone(revision.graph.value(individual, RDF.type))
        self.assertEqual(
            "normal", str(self.window.tabs.tab(self.window.clip_tab, "state")),
        )

        # Editările făcute după redeschidere ajung tot în context.
        with patch(
            "gui.workflow_app.record_population_revision"
        ) as record:
            restored._undo_edit()
        record.assert_called_once()
        self.assertIsNone(revision.graph.value(individual, RDF.type))

    def test_reopening_keeps_the_logical_checks(self):
        self.populate()
        self.assertEqual(["consistent", "consistent"], self.check_labels())

        self.fixture.select_source_individual(self.window.review)
        self.assertEqual(
            ["de reverificat", "consistent"], self.check_labels(),
        )

        self.reopen()
        self.assertEqual(
            ["de reverificat", "consistent"], self.check_labels(),
        )

        # Rezultatul rămâne legat de graful pentru care a fost obținut.
        self.window.review._undo_edit()
        self.assertEqual(["consistent", "consistent"], self.check_labels())

    def test_new_descriptions_do_not_restore_the_old_review(self):
        self.populate()
        old_context = self.app.session_context
        self.window.close()

        # Numai al doilea cadru primește o analiză nouă.
        self.select(self.second)
        self.app.regenerate_var.set(True)
        with patch.dict(
            workflow_fixtures.OBSERVATION, {"entities": [ENTITY]},
        ):
            self.fixture.base.run_description()

        self.select(self.first, self.second)
        self.reopen()

        self.assertIsNone(self.window.review)
        self.assertIsNone(self.window.session_context)
        self.assertEqual("normal", self.button_state())

        new_context = self.app._get_identity_context()
        self.assertIsNot(old_context, new_context)
        self.populate()

        self.assertEqual(
            [self.first, self.second], self.review_frame_ids(),
        )
        self.assertEqual(2, len(self.fixture.records(new_context)))

    def test_another_ontology_blocks_the_population(self):
        self.populate_only_the_first()
        self.window.close()

        closure = "f" * 64
        self.app.ontology_source = replace(
            self.app.ontology_source, closure_sha256=closure,
        )
        self.app.ontology_check = {
            **self.app.ontology_check,
            "ontology_closure_sha256": closure,
        }

        # Al doilea cadru este nepopulat, dar ar amesteca două ontologii.
        self.select(self.first, self.second)
        self.reopen()

        self.assertIsNone(self.window.review)
        self.assertEqual("disabled", self.button_state())
        self.assertIn("altă ontologie", self.window.status.get())


if __name__ == "__main__":
    unittest.main()
