"""Verificarea și confirmarea grupurilor de clip din fereastra de ontologie."""

import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from rdflib import Graph, Literal, RDFS, URIRef

from gui.ontology.window import BUSY_MESSAGE, OntologyWindow
from tests.gui.test_clip_groups_tab import (
    EX,
    make_chain,
    make_group,
    make_proposals,
    occurrence,
)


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
            "gui.ontology.window.check_selected_match_groups",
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
            "gui.ontology.window.check_selected_match_groups",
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
            "gui.ontology.window.check_selected_match_groups",
            return_value=check,
        ):
            self.window._verify_selected_clip_groups()
            self.wait_until_idle()

        self.assertIn("Incompatibilă logic", self.window.status.get())

    def test_a_refused_selection_shows_the_reason_and_keeps_the_list(self):
        with patch(
            "gui.ontology.window.check_selected_match_groups",
            side_effect=ValueError("Regula refuză selecția."),
        ):
            self.window._verify_selected_clip_groups()
            self.wait_until_idle()

        self.assertIn("Regula refuză selecția.", self.window.status.get())
        self.on_confirmation.assert_not_called()
        self.assertEqual(self.window.clip_groups.get_children(), ("0",))

    def prepared_with(self, status="compatible", pairs=1, separations=0):
        return SimpleNamespace(
            check=SimpleNamespace(status=status),
            pair_count=pairs,
            separation_count=separations,
        )

    def confirm_flow(self, prepared, answer=True):
        """Rulează confirmarea; întoarce dialogul Da/Nu al rezumatului."""
        with patch(
            "gui.ontology.window.simpledialog.askstring",
            side_effect=["Elena", "Test"],
        ), patch(
            "gui.ontology.window.prepare_clip_match_confirmation",
            return_value=prepared,
        ), patch(
            "gui.ontology.window.messagebox.askyesno",
            return_value=answer,
        ) as ask:
            self.window._verify_selected_clip_groups(confirm=True)
            self.wait_until_idle()
        return ask

    def test_compatible_confirmation_is_recorded_and_clears_the_proposals(self):
        prepared = self.prepared_with()

        with patch(
            "gui.ontology.window.simpledialog.askstring",
            side_effect=["Elena", "Același vas în toate cadrele"],
        ), patch(
            "gui.ontology.window.prepare_clip_match_confirmation",
            return_value=prepared,
        ) as prepare, patch(
            "gui.ontology.window.messagebox.askyesno",
            return_value=True,
        ):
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

    def test_the_summary_is_asked_before_anything_is_recorded(self):
        prepared = self.prepared_with(pairs=3, separations=2)
        seen = []
        self.on_confirmation.side_effect = (
            lambda received: seen.append(ask.call_count) or self.decisions
        )

        with patch(
            "gui.ontology.window.messagebox.askyesno", return_value=True,
        ) as ask:
            with patch(
                "gui.ontology.window.simpledialog.askstring",
                side_effect=["Elena", "Test"],
            ), patch(
                "gui.ontology.window.prepare_clip_match_confirmation",
                return_value=prepared,
            ):
                self.window._verify_selected_clip_groups(confirm=True)
                self.wait_until_idle()

        self.assertEqual(ask.call_count, 1)
        self.assertEqual(seen, [1])
        title, summary = ask.call_args.args
        self.assertEqual(title, "Confirmă grupurile")
        self.assertIs(ask.call_args.kwargs["parent"], self.window)
        self.assertIn("same_object (apariții din același grup): 3", summary)
        self.assertIn("different_objects (separări): 2", summary)
        self.on_confirmation.assert_called_once_with(prepared)

    def test_refusing_the_summary_records_nothing_and_keeps_the_list(self):
        ask = self.confirm_flow(self.prepared_with(), answer=False)

        self.assertEqual(ask.call_count, 1)
        self.on_confirmation.assert_not_called()
        self.assertIn("Confirmare anulată", self.window.status.get())
        self.assertEqual(self.window.clip_groups.get_children(), ("0",))
        self.assertIs(self.window.clip_proposals, self.proposals)

    def test_the_summary_counts_unselected_groups_and_ungrouped(self):
        second = make_chain("c", "d")
        listed = (
            self.proposals.groups[0].members
            + second.members
            + (occurrence("e", "frame-5"), occurrence("f", "frame-6"))
        )
        proposals = make_proposals(
            [self.proposals.groups[0], second], occurrences=listed,
        )
        self.window._show_clip_groups(proposals, self.context)
        self.window.clip_groups.selection_set("0")
        self.root.update()

        ask = self.confirm_flow(self.prepared_with())

        summary = ask.call_args.args[1]
        self.assertIn("neselectate (nu se înregistrează): 1", summary)
        self.assertIn("negrupate (rămân obiecte separate): 2", summary)

    def test_the_summary_counts_a_selected_member_as_its_group(self):
        self.window.clip_groups.selection_set("0:1")
        self.root.update()

        ask = self.confirm_flow(self.prepared_with())

        summary = ask.call_args.args[1]
        self.assertIn("neselectate (nu se înregistrează): 0", summary)

    def test_no_new_decisions_skips_the_summary(self):
        self.on_confirmation.return_value = ()

        ask = self.confirm_flow(self.prepared_with(pairs=0, separations=0))

        ask.assert_not_called()
        self.on_confirmation.assert_called_once()
        self.assertIn("erau deja înregistrate", self.window.status.get())

    def test_blocked_confirmation_does_not_show_the_summary(self):
        prepared = self.prepared_with(status="incompatible", pairs=0)

        ask = self.confirm_flow(prepared)

        ask.assert_not_called()
        self.on_confirmation.assert_not_called()
        self.assertIn("Confirmare blocată", self.window.status.get())

    def test_proposing_while_busy_says_so_and_starts_nothing(self):
        self.window.generating = True
        before = self.window.clip_proposals

        with patch("gui.ontology.window.Thread") as thread:
            self.window._propose_clip_groups()

        thread.assert_not_called()
        self.assertEqual(self.window.status.get(), BUSY_MESSAGE)
        self.assertIs(self.window.clip_proposals, before)

    def test_verifying_while_busy_says_so_and_asks_nothing(self):
        self.window.generating = True

        with patch(
            "gui.ontology.window.simpledialog.askstring",
        ) as ask, patch("gui.ontology.window.Thread") as thread:
            self.window._verify_selected_clip_groups(confirm=True)

        ask.assert_not_called()
        thread.assert_not_called()
        self.assertEqual(self.window.status.get(), BUSY_MESSAGE)

    def test_a_busy_review_counts_as_busy_for_the_verification(self):
        self.window.review.reasoning_busy = True

        with patch("gui.ontology.window.Thread") as thread:
            self.window._verify_selected_clip_groups()

        thread.assert_not_called()
        self.assertEqual(self.window.status.get(), BUSY_MESSAGE)

    def test_without_a_review_the_proposal_stays_silent(self):
        self.window.review = None
        self.window.status.set("")

        with patch("gui.ontology.window.Thread") as thread:
            self.window._propose_clip_groups()

        thread.assert_not_called()
        self.assertEqual(self.window.status.get(), "")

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
            "gui.ontology.window.check_selected_match_groups",
        ) as verify:
            self.window._verify_selected_clip_groups()

        verify.assert_not_called()
        self.assertIn("Alege cel puțin un grup", self.window.status.get())


if __name__ == "__main__":
    unittest.main()
