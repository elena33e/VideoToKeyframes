"""Mesajul de stare apare în fiecare filă, cu loc rezervat, nu în josul ferestrei."""

import random
import tkinter as tk
import tkinter.font as tkfont
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from gui.ontology.window import OntologyWindow
from tests.gui.test_clip_groups_sequences import make_context
from tests.session_context.identity.test_clip_editing_sequences import (
    start_proposals,
)


LONGEST_REFUSAL = (
    "Apariția Vas_c [cadrul 3] nu poate fi adăugată în niciun grup. "
    "Două apariții din același cadru nu pot fi în același grup. "
    "Apariția a fost despărțită anterior de un membru al grupului."
)
MINIMUM_WIDTH = 700


def status_labels_in(widget, status_name):
    """Etichetele din widget (și din copiii lui) legate de variabila de stare."""
    found = []
    for child in widget.winfo_children():
        if isinstance(child, tk.Label):
            if str(child.cget("textvariable")) == status_name:
                found.append(child)
        found.extend(status_labels_in(child, status_name))
    return found


def lines_needed(text, font, wrap_width):
    """Câte rânduri ocupă textul când este împărțit la lățimea dată."""
    lines = 1
    current = ""
    for word in text.split():
        trial = (current + " " + word).strip()
        if font.measure(trial) > wrap_width and current:
            lines += 1
            current = word
        else:
            current = trial
    return lines


class StatusLabelsTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        # Geometria reală cere o fereastră mapată; transparentă, ca să nu
        # clipească pe ecran (unde -alpha nu există, fereastra se vede scurt).
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.root.geometry("1000x650")

        snapshot_patch = patch(
            "gui.ontology.window.snapshot_session_context",
            lambda context: context,
        )
        snapshot_patch.start()
        self.addCleanup(snapshot_patch.stop)

        self.window = OntologyWindow(
            self.root,
            get_session_context=lambda: None,
            get_population_state=lambda: object(),
        )
        self.window.pack(fill="both", expand=True)
        self.addCleanup(self.window.destroy)

        self.window.review = SimpleNamespace(
            ontology_source=object(), reasoning_busy=False, frames=[],
        )
        proposals = start_proposals(random.Random(3))
        self.window._show_clip_groups(proposals, make_context(proposals))
        self.window.tabs.tab(self.window.review_tab, state="normal")

        self.status_name = str(self.window.status)

    def resize(self, width, height):
        self.root.geometry("%dx%d" % (width, height))
        self.root.update()

    def tab_label(self, tab):
        labels = status_labels_in(tab, self.status_name)
        self.assertEqual(len(labels), 1)
        return labels[0]

    def all_tabs(self):
        return (
            ("Verificare ontologie", self.window.ontology_tab),
            ("Revizie", self.window.review_tab),
            ("Grupuri pe clip", self.window.clip_tab),
        )

    def test_the_window_holds_only_the_tabs(self):
        slaves = self.window.pack_slaves()

        self.assertEqual(slaves, [self.window.tabs])

    def test_every_tab_shows_the_same_status_variable(self):
        for name, tab in self.all_tabs():
            label = self.tab_label(tab)
            self.assertEqual(
                str(label.cget("textvariable")), self.status_name, name,
            )

        form = self.root.nametowidget(self.window.tabs.tabs()[1])
        self.assertEqual(self.window.tabs.tab(form, "text"), "Populare")
        self.assertEqual(len(status_labels_in(form, self.status_name)), 1)

    def test_the_clip_label_sits_between_the_buttons_and_the_list(self):
        self.resize(1000, 650)
        self.window.tabs.select(self.window.clip_tab)
        self.root.update()
        label = self.tab_label(self.window.clip_tab)

        buttons = self.window.undo_edit_button
        buttons_bottom = buttons.winfo_rooty() + buttons.winfo_height()
        list_top = self.window.clip_groups.winfo_rooty()

        self.assertGreaterEqual(label.winfo_rooty(), buttons_bottom)
        self.assertLessEqual(
            label.winfo_rooty() + label.winfo_height(), list_top,
        )

    def test_the_label_keeps_its_space_when_the_message_changes(self):
        self.resize(1000, 650)
        for name, tab in self.all_tabs():
            label = self.tab_label(tab)

            self.window.status.set("")
            self.root.update()
            empty_height = label.winfo_reqheight()

            self.window.status.set(LONGEST_REFUSAL)
            self.root.update()

            self.assertEqual(label.winfo_reqheight(), empty_height, name)

    def test_every_label_gets_the_space_it_asks_for_at_the_default_size(self):
        self.resize(1000, 650)
        self.window.status.set(LONGEST_REFUSAL)
        for name, tab in self.all_tabs():
            self.window.tabs.select(tab)
            self.root.update()
            label = self.tab_label(tab)

            self.assertEqual(label.winfo_height(), label.winfo_reqheight(), name)

    def test_the_longest_refusal_fits_the_reserved_lines_at_minimum_width(self):
        self.resize(MINIMUM_WIDTH, 420)
        self.window.tabs.select(self.window.clip_tab)
        self.window.status.set(LONGEST_REFUSAL)
        self.root.update()
        label = self.tab_label(self.window.clip_tab)

        font = tkfont.Font(font=label.cget("font"))
        wrap = int(label.cget("wraplength"))
        needed = lines_needed(LONGEST_REFUSAL, font, wrap)

        self.assertLessEqual(needed, int(label.cget("height")))

    def test_the_text_wraps_at_the_width_of_the_window(self):
        self.window.tabs.select(self.window.clip_tab)
        label = self.tab_label(self.window.clip_tab)

        self.resize(MINIMUM_WIDTH, 650)
        narrow = int(label.cget("wraplength"))
        self.resize(1200, 650)
        wide = int(label.cget("wraplength"))

        self.assertGreater(wide, narrow)

    def test_the_ontology_tab_keeps_its_results_below_the_status(self):
        label = self.tab_label(self.window.ontology_tab)
        summary = self.window.ontology_check_status
        details = self.window.ontology_check_details

        label_row = int(label.grid_info()["row"])
        summary_row = int(summary.grid_info()["row"])
        details_row = int(details.grid_info()["row"])

        self.assertLess(label_row, summary_row)
        self.assertLess(summary_row, details_row)
        panel = self.window.ontology_tab
        self.assertGreater(panel.grid_rowconfigure(details_row)["weight"], 0)


if __name__ == "__main__":
    unittest.main()
