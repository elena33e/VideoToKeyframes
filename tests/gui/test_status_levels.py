"""Mesajul de stare are culoare după nivel: verde, galben, roșu sau neutru."""

import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gui.ontology.window import (
    BUSY_MESSAGE,
    OntologyWindow,
    STATUS_COLORS,
    STATUS_ERROR,
    STATUS_SUCCESS,
    STATUS_WARNING,
)
from tests.gui.test_clip_groups_tab import (
    make_chain,
    make_context_for,
    make_proposals,
)


class StatusLevelsTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

        self.context = make_context_for("a", "b", "c")
        snapshot_patch = patch(
            "gui.ontology.window.snapshot_session_context",
            lambda context: context,
        )
        snapshot_patch.start()
        self.addCleanup(snapshot_patch.stop)

        self.on_confirmation = Mock(return_value=("decizie",))
        self.window = OntologyWindow(
            self.root,
            get_session_context=lambda: self.context,
            get_population_state=lambda: object(),
            on_clip_match_confirmation=self.on_confirmation,
        )
        self.window.pack()
        self.addCleanup(self.window.destroy)

    def labels(self):
        return list(self.window.status_labels)

    def colors_of(self, label):
        return (str(label.cget("background")), str(label.cget("foreground")))

    def assert_level(self, level):
        """Toate etichetele de stare au culorile nivelului cerut."""
        labels = self.labels()
        self.assertEqual(len(labels), 4)
        for label in labels:
            if level is None:
                expected = self.window.status_labels[label]
            else:
                expected = STATUS_COLORS[level]
            self.assertEqual(self.colors_of(label), expected)

    def show_chains(self, *chains):
        self.window._show_clip_groups(make_proposals(chains), self.context)

    def select(self, *rows):
        self.window.clip_groups.selection_set(rows)
        self.root.update()

    def prepared(self, status="compatible"):
        return SimpleNamespace(
            check=SimpleNamespace(status=status),
            pair_count=1,
            separation_count=0,
        )

    def finish(self, prepared, answer=True):
        with patch(
            "gui.ontology.window.messagebox.askyesno", return_value=answer,
        ):
            return self.window._finish_clip_confirmation(prepared)

    # --- paleta ---------------------------------------------------------

    def test_the_three_levels_have_different_colors(self):
        levels = (STATUS_SUCCESS, STATUS_WARNING, STATUS_ERROR)
        seen = set()
        for level in levels:
            seen.add(STATUS_COLORS[level])
        self.assertEqual(len(seen), 3)
        self.assertEqual(set(STATUS_COLORS), set(levels))

    def test_every_tab_has_a_registered_label(self):
        self.assertEqual(len(self.labels()), 4)

    # --- operațiile de editare -----------------------------------------

    def test_a_successful_edit_is_green_on_every_label(self):
        self.show_chains(make_chain("a", "b", "c"))
        self.select("0:2")

        self.window._remove_selected_member()

        self.assertIn("a fost scoasă din grup", self.window.status.get())
        self.assert_level(STATUS_SUCCESS)

    def test_a_refused_edit_is_yellow(self):
        self.show_chains(make_chain("a", "b", "c"))
        self.select()

        self.window._remove_selected_member()

        self.assertIn("Alege o singură apariție", self.window.status.get())
        self.assert_level(STATUS_WARNING)

    def test_undo_is_green(self):
        self.show_chains(make_chain("a", "b", "c"))
        self.select("0:2")
        self.window._remove_selected_member()
        self.assert_level(STATUS_SUCCESS)

        self.window._set_status("altceva", None)
        self.window._undo_clip_edit()

        self.assert_level(STATUS_SUCCESS)

    def test_the_busy_message_is_yellow(self):
        self.show_chains(make_chain("a", "b"))
        self.window.generating = True

        self.window._propose_clip_groups()

        self.assertEqual(self.window.status.get(), BUSY_MESSAGE)
        self.assert_level(STATUS_WARNING)

    def test_the_next_message_replaces_the_color(self):
        self.show_chains(make_chain("a", "b", "c"))
        self.select()
        self.window._remove_selected_member()
        self.assert_level(STATUS_WARNING)

        self.select("0:2")
        self.window._remove_selected_member()

        self.assert_level(STATUS_SUCCESS)

    # --- fără nivel -----------------------------------------------------

    def test_a_message_without_level_has_the_default_colors(self):
        self.window._set_status("ceva", STATUS_ERROR)
        self.assert_level(STATUS_ERROR)

        self.window._set_status("altceva")

        self.assert_level(None)

    def test_a_direct_write_to_the_status_clears_the_color(self):
        self.window._set_status("ceva", STATUS_SUCCESS)
        self.assert_level(STATUS_SUCCESS)

        self.window.status.set("Se calculează…")

        self.assertEqual(self.window.status.get(), "Se calculează…")
        self.assert_level(None)

    def test_the_default_colors_are_not_one_of_the_levels(self):
        for label in self.labels():
            self.assertNotIn(
                self.window.status_labels[label], STATUS_COLORS.values(),
            )

    # --- evenimentele din fir ------------------------------------------

    def poll_event(self, kind, payload):
        self.window.events.put((kind, payload))
        self.window._poll()
        self.root.update()

    def test_a_failed_proposal_run_is_red(self):
        self.poll_event("clip_groups_error", "ceva nu merge")

        self.assertIn("nu au putut fi calculate", self.window.status.get())
        self.assert_level(STATUS_ERROR)

    def test_a_failed_selection_check_is_red(self):
        self.poll_event("clip_selection_error", "ceva nu merge")

        self.assertIn("nu a putut fi verificată", self.window.status.get())
        self.assert_level(STATUS_ERROR)

    def test_the_selection_result_is_neutral(self):
        self.show_chains(make_chain("a", "b"))
        self.window._set_status("ceva", STATUS_ERROR)
        check = SimpleNamespace(status="compatible")

        with patch.object(self.window, "_show_clip_check"):
            self.poll_event("clip_selection_done", check)

        self.assertIn("Selecție verificată", self.window.status.get())
        self.assert_level(None)

    # --- confirmarea ----------------------------------------------------

    def test_a_blocked_confirmation_is_yellow(self):
        message, level = self.finish(self.prepared("incompatible"))

        self.assertIn("Confirmare blocată", message)
        self.assertEqual(level, STATUS_WARNING)

    def test_a_refused_summary_is_yellow(self):
        self.show_chains(make_chain("a", "b"))
        self.select("0")

        message, level = self.finish(self.prepared(), answer=False)

        self.assertIn("Confirmare anulată", message)
        self.assertEqual(level, STATUS_WARNING)

    def test_recorded_decisions_are_green(self):
        self.show_chains(make_chain("a", "b"))

        message, level = self.finish(self.prepared())

        self.assertIn("Decizii înregistrate", message)
        self.assertEqual(level, STATUS_SUCCESS)

    def test_decisions_that_were_already_recorded_are_neutral(self):
        self.show_chains(make_chain("a", "b"))
        self.on_confirmation.return_value = ()

        message, level = self.finish(self.prepared())

        self.assertIn("erau deja înregistrate", message)
        self.assertIsNone(level)

    def test_a_failed_recording_is_red(self):
        self.show_chains(make_chain("a", "b"))
        self.on_confirmation.side_effect = ValueError("scrierea a eșuat")

        message, level = self.finish(self.prepared())

        self.assertIn("Deciziile nu au fost înregistrate", message)
        self.assertIn("scrierea a eșuat", message)
        self.assertEqual(level, STATUS_ERROR)

    def test_the_confirmation_event_colors_the_labels(self):
        self.show_chains(make_chain("a", "b"))

        with patch(
            "gui.ontology.window.messagebox.askyesno", return_value=True,
        ):
            self.poll_event("clip_confirmation_ready", self.prepared())

        self.assertIn("Decizii înregistrate", self.window.status.get())
        self.assert_level(STATUS_SUCCESS)

        self.show_chains(make_chain("a", "b"))
        self.poll_event("clip_confirmation_ready", self.prepared("incompatible"))

        self.assertIn("Confirmare blocată", self.window.status.get())
        self.assert_level(STATUS_WARNING)


if __name__ == "__main__":
    unittest.main()
