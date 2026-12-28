"""Dialogul care anulează o separare a unei apariții.

Citirea și pregătirea sunt simulate; regulile lor sunt testate separat.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from rdflib import Graph, Literal, RDFS, URIRef

from gui.ontology.window import (
    BUSY_MESSAGE,
    STATUS_ERROR,
    STATUS_SUCCESS,
)
from session_context.identity.resolution.retraction import (
    OccurrenceSeparation,
)
from tests.gui.test_leave_confirmed_group import (
    OCCURRENCE,
    RetractionDialogCase,
)

FIRST = URIRef("urn:test:first")
SECOND = URIRef("urn:test:second")
SINGLE = URIRef("urn:test:single")


class CancelSeparationTest(RetractionDialogCase):
    def setUp(self):
        super().setUp()
        observations = Graph()
        observations.add((FIRST, RDFS.label, Literal("Ou_a")))
        observations.add((SECOND, RDFS.label, Literal("Ou_b")))
        observations.add((SINGLE, RDFS.label, Literal("Ou_c")))
        self.context = SimpleNamespace(
            observations=observations,
            frame_iris=("frame-1", "frame-2", "frame-3"),
        )

        self.separations = (
            OccurrenceSeparation(
                others=frozenset((FIRST, SECOND)),
                decision_iris=(URIRef("urn:test:d1"), URIRef("urn:test:d2")),
            ),
            OccurrenceSeparation(
                others=frozenset((SINGLE,)),
                decision_iris=(URIRef("urn:test:d3"),),
            ),
        )
        self.prepared = SimpleNamespace(retractions=("prima", "a doua"))

        separations_patch = patch(
            "gui.ontology.window.occurrence_separations",
            return_value=self.separations,
        )
        self.read_separations = separations_patch.start()
        self.addCleanup(separations_patch.stop)

        frames_patch = patch(
            "gui.ontology.window.occurrence_frames",
            return_value={
                FIRST: "frame-1", SECOND: "frame-2", SINGLE: "frame-3",
            },
        )
        frames_patch.start()
        self.addCleanup(frames_patch.stop)

    def cancel(self, row="0", texts=("Elena", "Greșeală"), accepted=True):
        """Rulează dialogurile cu răspunsurile date."""
        with patch(
            "gui.ontology.window.ask_target_group", return_value=row,
        ) as self.ask_row, patch(
            "gui.ontology.window.simpledialog.askstring",
            side_effect=list(texts),
        ) as self.ask_text, patch(
            "gui.ontology.window.messagebox.askyesno",
            return_value=accepted,
        ) as self.ask_summary, patch(
            "gui.ontology.window.prepare_separation_retraction",
            return_value=self.prepared,
        ) as self.prepare:
            return self.window._cancel_separation(OCCURRENCE, "Ou_02")

    def test_the_chosen_separation_is_cancelled(self):
        cases = (
            ("0", "Grup confirmat: Ou_a [cadrul 1], Ou_b [cadrul 2]"),
            ("1", "Ou_c [cadrul 3]"),
        )

        for row, group_text in cases:
            with self.subTest(row=row):
                self.on_retraction.reset_mock()
                self.window.clip_proposals = self.proposals

                self.assertIs(True, self.cancel(row))

                choices = self.ask_row.call_args.args[3]
                self.assertIn((row, group_text), choices)
                self.assertEqual(2, len(choices))
                self.prepare.assert_called_once_with(
                    self.context,
                    self.separations[int(row)],
                    decided_by="Elena",
                    justification="Greșeală",
                )
                self.assertIn(group_text, self.ask_summary.call_args.args[1])
                self.on_retraction.assert_called_once_with(self.prepared)

                self.assertIsNone(self.window.clip_proposals)
                self.assertIn("a fost anulată", self.window.status.get())
                self.assert_status_level(STATUS_SUCCESS)

    def test_the_summary_mentions_the_confirmed_group_only_if_there_is_one(self):
        self.cancel()
        self.assertIn(
            "tot grupul ei confirmat", self.ask_summary.call_args.args[1],
        )

        self.tracked.return_value = None
        self.cancel()
        self.assertNotIn(
            "tot grupul ei confirmat", self.ask_summary.call_args.args[1],
        )

    def test_giving_up_at_any_dialog_writes_nothing(self):
        cases = (
            ("fără alegere", None, (), True),
            ("fără autor", "0", (None,), True),
            ("fără motiv", "0", ("Elena", None), True),
            ("motiv gol", "0", ("Elena", "   "), True),
            ("rezumat refuzat", "0", ("Elena", "Greșeală"), False),
        )

        for label, row, texts, accepted in cases:
            with self.subTest(label=label):
                self.assertIs(False, self.cancel(row, texts, accepted))
                self.on_retraction.assert_not_called()
                self.assertIs(self.proposals, self.window.clip_proposals)

    def test_an_occurrence_without_separations_asks_nothing(self):
        self.read_separations.return_value = ()
        self.assertIsNone(self.cancel())
        self.ask_row.assert_not_called()

        self.context = None
        self.assertIsNone(self.cancel())
        self.ask_row.assert_not_called()
        self.on_retraction.assert_not_called()

    def test_unreadable_separations_and_running_work_refuse_the_change(self):
        for attribute in ("generating", "checking_ontology"):
            with self.subTest(attribute=attribute):
                setattr(self.window, attribute, True)
                try:
                    self.assertIs(False, self.cancel())
                finally:
                    setattr(self.window, attribute, False)
                self.ask_row.assert_not_called()
                self.assertEqual(BUSY_MESSAGE, self.window.status.get())

        self.read_separations.side_effect = ValueError("stare ilizibilă")
        self.assertIs(False, self.cancel())
        self.ask_row.assert_not_called()
        self.assertIn("stare ilizibilă", self.window.status.get())
        self.assert_status_level(STATUS_ERROR)
        self.on_retraction.assert_not_called()

    def test_failed_write_is_reported_and_keeps_the_proposals(self):
        self.on_retraction.side_effect = ValueError("Observațiile s-au schimbat.")

        self.assertIs(False, self.cancel())

        self.assertIn("nu a fost anulată", self.window.status.get())
        self.assertIn("Observațiile s-au schimbat.", self.window.status.get())
        self.assert_status_level(STATUS_ERROR)
        self.assertIs(self.proposals, self.window.clip_proposals)


if __name__ == "__main__":
    unittest.main()
