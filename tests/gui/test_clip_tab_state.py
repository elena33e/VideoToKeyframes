"""Fila „Grupuri pe clip” este inactivă cât timp rulează popularea.

Evenimentele din firul de lucru sunt simulate: _poll primește perechi
(tip, conținut), iar OntologyReview este înlocuit printr-un obiect Mock.
"""

import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gui.ontology.window import OntologyWindow
from tests.gui.test_clip_groups_tab import make_context_for


class ClipTabStateTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

        self.context = make_context_for("a", "b", "c")
        self.window = OntologyWindow(
            self.root,
            get_session_context=lambda: self.context,
            get_population_state=lambda: object(),
        )
        self.window.pack()
        self.addCleanup(self.window.destroy)

    def clip_tab_state(self):
        return str(self.window.tabs.tab(self.window.clip_tab, "state"))

    def review_tab_state(self):
        return str(self.window.tabs.tab(self.window.review_tab, "state"))

    def propose_button_state(self):
        return str(self.window.propose_clip_button.cget("state"))

    def cancel_poll(self):
        if self.window.poll_id is not None:
            self.window.after_cancel(self.window.poll_id)
            self.window.poll_id = None

    def poll_event(self, kind, payload):
        """Aplică exact un eveniment, fără pornirea buclei Tk."""
        self.cancel_poll()
        self.window.events.put((kind, payload))
        self.window._poll()
        self.cancel_poll()

    def fake_review(self):
        review = Mock()
        review.reasoning_busy = False
        return review

    def start_population(self):
        """Ce face _start înainte de pornirea firului de lucru."""
        self.window._clear_clip_groups()
        self.window.received = 0
        self.window.generating = True
        self.window._refresh_action_buttons()

    def send_batch(self, review):
        frames = [SimpleNamespace(analysis_id="f1")]
        payload = (frames, {"raport": 1}, object(), "hermit")
        review_class = Mock(return_value=review)
        with (
            patch("gui.ontology.window.OntologyReview", review_class),
            patch("gui.ontology.window.PopulatedFrame"),
        ):
            self.poll_event("batch", payload)

    def test_the_tab_is_disabled_in_a_new_window(self):
        self.assertEqual(self.clip_tab_state(), "disabled")

    def test_starting_the_population_disables_the_tab(self):
        self.start_population()

        self.assertEqual(self.clip_tab_state(), "disabled")

    def test_the_first_batch_does_not_enable_the_tab(self):
        self.start_population()
        review = self.fake_review()

        self.send_batch(review)

        self.assertIs(self.window.review, review)
        self.assertEqual(self.clip_tab_state(), "disabled")
        self.assertEqual(self.review_tab_state(), "normal")

    def test_a_later_batch_keeps_the_tab_disabled(self):
        self.start_population()
        review = self.fake_review()
        self.send_batch(review)
        self.window.received = 1

        self.send_batch(review)

        review.add_frames.assert_called_once()
        self.assertEqual(self.clip_tab_state(), "disabled")

    def test_done_enables_the_tab_after_the_batches(self):
        self.start_population()
        self.send_batch(self.fake_review())

        self.poll_event("done", None)

        self.assertFalse(self.window.generating)
        self.assertEqual(self.clip_tab_state(), "normal")
        self.assertEqual(self.propose_button_state(), "normal")

    def test_an_error_after_a_batch_enables_the_tab(self):
        self.start_population()
        self.send_batch(self.fake_review())

        self.poll_event("error", "ceva nu merge")

        self.assertFalse(self.window.generating)
        self.assertEqual(self.clip_tab_state(), "normal")
        self.assertEqual(self.propose_button_state(), "normal")

    def test_an_error_before_any_batch_keeps_the_tab_disabled(self):
        self.start_population()

        self.poll_event("error", "cheie API lipsă")

        self.assertIsNone(self.window.review)
        self.assertEqual(self.clip_tab_state(), "disabled")
        self.assertEqual(self.propose_button_state(), "disabled")

    def test_done_without_a_review_keeps_the_tab_disabled(self):
        self.start_population()

        self.poll_event("done", None)

        self.assertEqual(self.clip_tab_state(), "disabled")

    def test_an_error_in_a_second_run_follows_the_old_review(self):
        self.window.review = self.fake_review()
        self.start_population()
        self.assertEqual(self.clip_tab_state(), "disabled")

        self.poll_event("error", "cheie API lipsă")

        self.assertEqual(self.clip_tab_state(), "normal")
        self.assertEqual(self.propose_button_state(), "normal")

    def test_the_tab_and_the_propose_button_agree_at_the_end(self):
        for kind in ("done", "error"):
            for has_review in (False, True):
                if has_review:
                    self.window.review = self.fake_review()
                else:
                    self.window.review = None

                self.start_population()
                if kind == "error":
                    payload = "ceva nu merge"
                else:
                    payload = None
                self.poll_event(kind, payload)

                tab_is_open = self.clip_tab_state() == "normal"
                button_is_open = self.propose_button_state() == "normal"
                self.assertEqual(
                    tab_is_open,
                    button_is_open,
                    f"{kind}, cu review: {has_review}",
                )


if __name__ == "__main__":
    unittest.main()
