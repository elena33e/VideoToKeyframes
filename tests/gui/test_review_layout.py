"""Butoanele din „Fișa individului” încap în fereastra inițială."""

import tkinter as tk
import unittest

from gui.ontology.review import OntologyReview


class ReviewLayoutTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        # Geometria reală cere o fereastră mapată; transparentă, ca să nu
        # clipească pe ecran.
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        # Fereastra aplicației are 650, din care filele ocupă o parte.
        self.root.geometry("1000x600")
        self.review = OntologyReview(self.root, [])
        self.review.pack(fill="both", expand=True)
        self.root.update()

    def test_every_action_is_visible(self):
        review = self.review
        panel = review.detail_panel
        panel_bottom = panel.winfo_rooty() + panel.winfo_height()
        panel_right = panel.winfo_rootx() + panel.winfo_width()

        for button in (
            review.change_type_button,
            review.add_occurrence_button,
            review.add_relation_button,
            review.remove_individual_button,
            review.leave_group_button,
            review.cancel_separation_button,
            review.remove_button,
            review.change_target_button,
            review.undo_button,
        ):
            with self.subTest(button=str(button.cget("text"))):
                self.assertTrue(button.winfo_viewable())
                bottom = button.winfo_rooty() + button.winfo_height()
                right = button.winfo_rootx() + button.winfo_width()
                self.assertGreaterEqual(
                    button.winfo_height(), button.winfo_reqheight(),
                )
                self.assertLessEqual(bottom, panel_bottom)
                self.assertLessEqual(right, panel_right)


if __name__ == "__main__":
    unittest.main()
