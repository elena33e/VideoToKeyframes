"""Verificarea și confirmarea grupurilor de clip din fereastra de ontologie."""

import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from rdflib import Graph, Literal, RDFS, URIRef

from gui.ontology.window import OntologyWindow
from tests.gui.test_clip_groups_tab import EX, make_group, make_proposals


class ClipConfirmationTabTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

        observations = Graph()
        for name in ("a", "b"):
            observations.add((
                URIRef(EX + "occ-" + name), RDFS.label, Literal("Vas_01"),
            ))
        self.context = SimpleNamespace(
            observations=observations,
            frame_iris=("frame-1", "frame-2"),
        )

        snapshot_patch = patch(
            "gui.ontology.window.snapshot_session_context",
            lambda context: context,
        )
        snapshot_patch.start()
        self.addCleanup(snapshot_patch.stop)

        self.decisions = (URIRef(EX + "decision-1"),)
        self.on_confirmation = Mock(return_value=self.decisions)

        self.window = OntologyWindow(
            self.root,
            get_session_context=lambda: self.context,
            get_population_state=lambda: object(),
            on_clip_match_confirmation=self.on_confirmation,
        )
        self.window.pack()
        self.addCleanup(self.window.destroy)

        self.window.review = SimpleNamespace(
            ontology_source=object(), reasoning_busy=False, frames=[],
        )
        self.proposals = make_proposals([make_group()])
        self.window._show_clip_groups(self.proposals, self.context)
        self.window.clip_groups.selection_set("0")
        self.root.update()

    def wait_until_idle(self):
        deadline = time.monotonic() + 5.0
        while self.window.generating and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.root.update()
        self.assertFalse(self.window.generating)

    def test_selection_is_verified_without_recording_anything(self):
        check = SimpleNamespace(status="compatible")

        with patch(
            "gui.ontology.window.verify_selected_match_groups",
            return_value=check,
        ) as verify:
            self.window._verify_selected_clip_groups()
            self.wait_until_idle()

        self.assertEqual(verify.call_count, 1)
        self.assertIs(verify.call_args.args[0], self.proposals)
        self.assertEqual(
            verify.call_args.args[1], (self.proposals.groups[0],),
        )
        self.assertIn("Compatibilă logic", self.window.status.get())
        self.on_confirmation.assert_not_called()
        self.assertEqual(self.window.clip_groups.get_children(), ("0",))

    def test_selected_member_verifies_its_whole_group(self):
        self.window.clip_groups.selection_set("0:1")
        self.root.update()
        check = SimpleNamespace(status="compatible")

        with patch(
            "gui.ontology.window.verify_selected_match_groups",
            return_value=check,
        ) as verify:
            self.window._verify_selected_clip_groups()
            self.wait_until_idle()

        self.assertEqual(
            verify.call_args.args[1], (self.proposals.groups[0],),
        )

    def test_incompatible_selection_is_reported(self):
        check = SimpleNamespace(status="incompatible")

        with patch(
            "gui.ontology.window.verify_selected_match_groups",
            return_value=check,
        ):
            self.window._verify_selected_clip_groups()
            self.wait_until_idle()

        self.assertIn("Incompatibilă logic", self.window.status.get())

    def test_compatible_confirmation_is_recorded_and_clears_the_proposals(self):
        prepared = SimpleNamespace(check=SimpleNamespace(status="compatible"))

        with patch(
            "gui.ontology.window.simpledialog.askstring",
            side_effect=["Elena", "Același vas în toate cadrele"],
        ), patch(
            "gui.ontology.window.prepare_clip_match_confirmation",
            return_value=prepared,
        ) as prepare:
            self.window._verify_selected_clip_groups(confirm=True)
            self.wait_until_idle()

        self.assertEqual(prepare.call_args.kwargs["decided_by"], "Elena")
        self.assertEqual(
            prepare.call_args.kwargs["justification"],
            "Același vas în toate cadrele",
        )
        self.on_confirmation.assert_called_once_with(prepared)
        self.assertIn("Decizii înregistrate", self.window.status.get())
        self.assertEqual(self.window.clip_groups.get_children(), ())
        self.assertEqual(
            str(self.window.confirm_clip_selection_button.cget("state")),
            "disabled",
        )

    def test_blocked_confirmation_records_nothing_and_keeps_the_list(self):
        prepared = SimpleNamespace(check=SimpleNamespace(status="incompatible"))

        with patch(
            "gui.ontology.window.simpledialog.askstring",
            side_effect=["Elena", "Test"],
        ), patch(
            "gui.ontology.window.prepare_clip_match_confirmation",
            return_value=prepared,
        ):
            self.window._verify_selected_clip_groups(confirm=True)
            self.wait_until_idle()

        self.on_confirmation.assert_not_called()
        self.assertIn("Confirmare blocată", self.window.status.get())
        self.assertEqual(self.window.clip_groups.get_children(), ("0",))

    def test_cancelled_dialog_starts_nothing(self):
        with patch(
            "gui.ontology.window.simpledialog.askstring",
            return_value=None,
        ), patch(
            "gui.ontology.window.prepare_clip_match_confirmation",
        ) as prepare:
            self.window._verify_selected_clip_groups(confirm=True)

        prepare.assert_not_called()
        self.assertFalse(self.window.generating)

    def test_empty_selection_asks_for_a_group(self):
        self.window.clip_groups.selection_remove("0")
        self.root.update()

        with patch(
            "gui.ontology.window.verify_selected_match_groups",
        ) as verify:
            self.window._verify_selected_clip_groups()

        verify.assert_not_called()
        self.assertIn("Alege cel puțin un grup", self.window.status.get())


if __name__ == "__main__":
    unittest.main()
