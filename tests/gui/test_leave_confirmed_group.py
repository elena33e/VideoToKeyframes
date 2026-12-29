"""Dialogul care scoate o apariție dintr-un grup confirmat.

Pregătirea retragerii este simulată; regulile ei sunt testate separat.
"""

import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from rdflib import URIRef

from gui.ontology.window import (
    BUSY_MESSAGE,
    STATUS_COLORS,
    STATUS_ERROR,
    STATUS_SUCCESS,
    OntologyWindow,
)

OCCURRENCE = URIRef("urn:test:occurrence")


class RetractionDialogCase(unittest.TestCase):
    """Fereastra și callback-ul folosite de dialogurile de retragere."""

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

        self.context = object()
        self.on_retraction = Mock(return_value=None)
        self.window = OntologyWindow(
            self.root,
            get_session_context=lambda: self.context,
            on_occurrence_retraction=self.on_retraction,
        )
        self.window.pack()
        self.addCleanup(self.window.destroy)

        self.proposals = SimpleNamespace(groups=())
        self.window.clip_proposals = self.proposals

        tracked_patch = patch(
            "gui.ontology.window.object_for_occurrence",
            return_value=URIRef("urn:test:tracked"),
        )
        self.tracked = tracked_patch.start()
        self.addCleanup(tracked_patch.stop)

    def assert_status_level(self, level):
        for label in self.window.status_labels:
            self.assertEqual(
                STATUS_COLORS[level][0], str(label.cget("background")),
            )


class LeaveConfirmedGroupTest(RetractionDialogCase):
    def setUp(self):
        super().setUp()
        self.prepared = SimpleNamespace(
            remaining=("a", "b"), reconnections=("legătură",),
        )
        self.separated = SimpleNamespace(separations=("a", "b"))

    def prepared_for(self, *_args, separate=False, **_options):
        if separate:
            return self.separated
        return self.prepared

    def leave(
        self,
        texts=("Elena", "Greșeală"),
        accepted=True,
        intro="",
        separate=False,
    ):
        """Rulează dialogurile cu răspunsurile date.

        accepted răspunde la ștergerea unui individ (cu intro), iar separate
        la ieșirea obișnuită: True, False sau None pentru renunțare.
        """
        with patch(
            "gui.ontology.window.simpledialog.askstring",
            side_effect=list(texts),
        ) as self.ask_text, patch(
            "gui.ontology.window.messagebox.askyesno",
            return_value=accepted,
        ) as self.ask_summary, patch(
            "gui.ontology.window.messagebox.askyesnocancel",
            return_value=separate,
        ) as self.ask_separation, patch(
            "gui.ontology.window.prepare_occurrence_retraction",
            side_effect=self.prepared_for,
        ) as self.prepare:
            return self.window._leave_confirmed_group(
                OCCURRENCE, "Ou_02", intro,
            )

    def test_accepted_change_is_written_and_clears_the_proposals(self):
        left = self.leave(intro="Trebuie scoasă întâi din grup.")

        self.assertTrue(left)
        self.prepare.assert_called_once_with(
            self.context,
            OCCURRENCE,
            decided_by="Elena",
            justification="Greșeală",
        )
        self.on_retraction.assert_called_once_with(self.prepared)
        # Individul urmează să fie șters, deci separarea nu se oferă.
        self.ask_separation.assert_not_called()

        first_prompt = self.ask_text.call_args_list[0].args[1]
        self.assertIn("Trebuie scoasă întâi din grup.", first_prompt)
        self.assertIn("Autorul modificării", first_prompt)
        summary = self.ask_summary.call_args.args[1]
        self.assertIn("rămân în grup: 2", summary)
        self.assertIn("Legături noi între ele: 1", summary)

        self.assertIsNone(self.window.clip_proposals)
        self.assertEqual(
            "normal",
            str(self.window.tabs.tab(self.window.clip_tab, "state")),
        )
        self.assertIn("a ieșit din grupul confirmat", self.window.status.get())
        self.assert_status_level(STATUS_SUCCESS)

    def test_the_answer_decides_whether_the_occurrence_is_separated(self):
        for separate, written in (
            (True, self.separated),
            (False, self.prepared),
        ):
            with self.subTest(separate=separate):
                self.on_retraction.reset_mock()

                self.assertIs(True, self.leave(separate=separate))

                self.on_retraction.assert_called_once_with(written)
                self.ask_summary.assert_not_called()
                question = self.ask_separation.call_args.args[1]
                self.assertIn("O separi și de aparițiile rămase?", question)

    def test_giving_up_at_any_dialog_writes_nothing(self):
        cases = (
            ("fără autor", {"texts": (None,)}),
            ("fără motiv", {"texts": ("Elena", None)}),
            ("motiv gol", {"texts": ("Elena", "   ")}),
            ("rezumat refuzat", {"separate": None}),
            ("ștergere refuzată", {"intro": "Se șterge.", "accepted": False}),
        )

        for label, answers in cases:
            with self.subTest(label=label):
                self.assertIs(False, self.leave(**answers))
                self.on_retraction.assert_not_called()
                self.assertIs(self.proposals, self.window.clip_proposals)

    def test_occurrence_outside_a_confirmed_group_asks_nothing(self):
        self.tracked.return_value = None
        # Fără grup, răspunsul nu depinde de o procesare în curs.
        self.window.generating = True
        try:
            self.assertIsNone(self.leave())
            self.ask_text.assert_not_called()

            self.context = None
            self.assertIsNone(self.leave())
            self.ask_text.assert_not_called()
        finally:
            self.window.generating = False

        self.on_retraction.assert_not_called()

    def test_unreadable_group_refuses_the_change(self):
        self.tracked.side_effect = ValueError("stare ilizibilă")

        self.assertIs(False, self.leave())

        self.ask_text.assert_not_called()
        self.on_retraction.assert_not_called()
        self.assertIn("stare ilizibilă", self.window.status.get())
        self.assert_status_level(STATUS_ERROR)

    def test_running_work_refuses_the_change_without_dialogs(self):
        for attribute in ("generating", "checking_ontology"):
            with self.subTest(attribute=attribute):
                setattr(self.window, attribute, True)
                try:
                    self.assertIs(False, self.leave())
                finally:
                    setattr(self.window, attribute, False)

                self.ask_text.assert_not_called()
                self.on_retraction.assert_not_called()
                self.assertEqual(BUSY_MESSAGE, self.window.status.get())

    def test_failed_write_is_reported_and_keeps_the_proposals(self):
        self.on_retraction.side_effect = ValueError("Observațiile s-au schimbat.")

        self.assertIs(False, self.leave())

        self.assertIn("nu a fost scoasă din grup", self.window.status.get())
        self.assertIn("Observațiile s-au schimbat.", self.window.status.get())
        self.assert_status_level(STATUS_ERROR)
        self.assertIs(self.proposals, self.window.clip_proposals)


if __name__ == "__main__":
    unittest.main()
