"""Dialogul de alegere a unui grup nu cere o fereastră modală în teste."""

import tkinter as tk
import unittest

from gui.ontology.group_choice import GroupChoiceDialog


CHOICES = [
    ("0", "Grup 1 · Ou · 2 apariții · cadrele 1, 2"),
    ("2", "Grup 3 · Ou · 3 apariții · cadrele 1, 3, 4"),
]


class GroupChoiceDialogTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def make_dialog(self):
        dialog = GroupChoiceDialog(
            self.root, "Mută în alt grup", "Alege grupul.", CHOICES, "Mută",
        )
        self.addCleanup(self._close, dialog)
        return dialog

    def _close(self, dialog):
        if dialog.winfo_exists():
            dialog.destroy()

    def test_lists_the_choices_and_selects_the_first(self):
        dialog = self.make_dialog()

        self.assertEqual(dialog.listbox.size(), 2)
        self.assertEqual(dialog.listbox.get(1), CHOICES[1][1])
        self.assertEqual(dialog.listbox.curselection(), (0,))
        self.assertEqual(str(dialog.ok_button.cget("text")), "Mută")

    def test_the_result_is_the_identifier_not_the_position(self):
        dialog = self.make_dialog()
        dialog.listbox.selection_clear(0, "end")
        dialog.listbox.selection_set(1)

        dialog.ok_button.invoke()

        self.assertEqual(dialog.result, "2")
        self.assertFalse(dialog.winfo_exists())

    def test_cancel_leaves_no_result(self):
        dialog = self.make_dialog()

        dialog.cancel_button.invoke()

        self.assertIsNone(dialog.result)
        self.assertFalse(dialog.winfo_exists())

    def test_nothing_selected_keeps_the_dialog_open(self):
        dialog = self.make_dialog()
        dialog.listbox.selection_clear(0, "end")

        dialog.ok_button.invoke()

        self.assertIsNone(dialog.result)
        self.assertTrue(dialog.winfo_exists())


if __name__ == "__main__":
    unittest.main()
