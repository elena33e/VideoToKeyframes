"""Sesiunea și ontologia sunt blocate cât este deschisă fereastra de populare."""

import unittest
from unittest.mock import patch

import tests.gui.test_population_context as population_fixtures


class PopulationLockTest(unittest.TestCase):
    def setUp(self):
        self.fixture = population_fixtures.PopulationContextGUITest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.app = self.fixture.app
        self.window = self.fixture.window

    def close_from_the_title_bar(self):
        """Execută comanda legată de butonul de închidere al ferestrei."""
        dialog = self.window.winfo_toplevel()
        command = dialog.protocol("WM_DELETE_WINDOW")
        self.app.root.tk.call(command)

    def state(self, widget):
        return str(widget.cget("state"))

    def test_the_session_and_the_ontology_cannot_change(self):
        actions = {
            "descriere": self.app._describe,
            "import": self.app._choose_images,
            "extragere": self.app._extract,
            "context": self.app._generate_context,
            "reîncărcare": self.app._reload_ontology,
            "selecție": lambda: self.app._select(False),
        }
        session = self.app.session
        check = self.app.ontology_check
        context = self.app.ontology_context

        for name, action in actions.items():
            with (
                self.subTest(action=name),
                patch.object(self.app, "_launch") as launch,
                patch("gui.workflow_app.messagebox.showerror"),
                patch(
                    "gui.workflow_app.filedialog.askopenfilenames",
                    return_value=(),
                ) as choose,
            ):
                action()

                launch.assert_not_called()
                choose.assert_not_called()
                self.assertIs(session, self.app.session)
                self.assertIs(check, self.app.ontology_check)
                self.assertIs(context, self.app.ontology_context)

    def test_closing_the_window_unlocks_the_controls(self):
        self.assertEqual("disabled", self.state(self.app.describe_button))
        self.assertEqual("disabled", self.state(self.app.continue_button))
        self.assertEqual(
            "disabled", self.state(self.app.ontology_engine_combo),
        )
        self.assertFalse(self.app.gallery.enabled)
        self.assertIn(
            "Închide fereastra de populare",
            self.app.continue_button.cget("text"),
        )

        self.close_from_the_title_bar()

        self.assertFalse(self.window.winfo_exists())
        self.assertEqual("normal", self.state(self.app.describe_button))
        self.assertEqual("normal", self.state(self.app.continue_button))
        self.assertEqual(
            "readonly", self.state(self.app.ontology_engine_combo),
        )
        self.assertTrue(self.app.gallery.enabled)

    def test_a_refused_closing_keeps_the_lock(self):
        self.window.generating = True

        self.close_from_the_title_bar()

        self.assertTrue(self.window.winfo_exists())
        self.assertEqual("disabled", self.state(self.app.describe_button))
        self.assertFalse(self.app.gallery.enabled)


if __name__ == "__main__":
    unittest.main()
