"""Secvențe aleatoare de editări în fila de grupuri: lista și butoanele se potrivesc.

Fiecare secvență alege la întâmplare selecția din listă și o acțiune, cu
dialogul de alegere al grupului țintă ales sau anulat la întâmplare. După
fiecare acțiune se verifică regulile propunerii, rândurile din listă,
starea butoanelor și istoricul pentru anulare. Valorile pentru seed sunt
fixe, deci rularea este repetabilă.
"""

import random
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from rdflib import Graph, Literal, RDFS

from gui.ontology.window import OntologyWindow
from tests.session_context.identity.test_clip_editing_sequences import (
    proposal_problems,
    start_proposals,
)


ACTIONS = ("remove", "move", "merge", "add", "group", "undo")


def make_context(proposals):
    observations = Graph()
    frames = []
    for item in proposals.occurrences:
        observations.add((item.occurrence_iri, RDFS.label, Literal("Obiect")))
        if item.frame_id not in frames:
            frames.append(item.frame_id)

    frames.sort(key=lambda frame: int(frame.split("-")[1]))
    return SimpleNamespace(
        observations=observations, frame_iris=tuple(frames),
    )


def selectable_rows(proposals):
    rows = []
    for index, group in enumerate(proposals.groups):
        rows.append(str(index))
        for position in range(len(group.members)):
            rows.append("%d:%d" % (index, position))

    ungrouped = proposals.ungrouped
    if ungrouped:
        rows.append("u")
        for position in range(len(ungrouped)):
            rows.append("u:%d" % position)
    return rows


def state_of(button):
    return str(button.cget("state"))


class ClipGroupsSequencesTest(unittest.TestCase):
    SEEDS = 200
    STEPS = 30

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

        self.callback_errors = []

        def collect(exc_type, value, trace):
            self.callback_errors.append(repr(value))

        self.root.report_callback_exception = collect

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
        self.window.pack()
        self.addCleanup(self.window.destroy)
        self.window.review = SimpleNamespace(
            ontology_source=object(), reasoning_busy=False, frames=[],
        )

    def select_at_random(self, rng):
        tree = self.window.clip_groups
        rows = selectable_rows(self.window.clip_proposals)
        if not rows:
            tree.selection_set(())
            self.window.update()
            return

        mode = rng.random()
        if mode < 0.15:
            tree.selection_set(())
        elif mode < 0.65:
            tree.selection_set((rng.choice(rows),))
        else:
            count = rng.randint(2, min(4, len(rows)))
            tree.selection_set(tuple(rng.sample(rows, count)))
        self.window.update()

    def list_problems(self):
        problems = []
        tree = self.window.clip_groups
        proposals = self.window.clip_proposals

        expected = []
        for index in range(len(proposals.groups)):
            expected.append(str(index))
        ungrouped = proposals.ungrouped
        if ungrouped:
            expected.append("u")

        top_rows = list(tree.get_children())
        if top_rows != expected:
            problems.append("rânduri de sus %s, așteptate %s" % (top_rows, expected))
            return problems

        for index, group in enumerate(proposals.groups):
            children = tree.get_children(str(index))
            if len(children) != len(group.members):
                problems.append("grupul %d are rânduri copil greșite" % index)

        if ungrouped:
            children = tree.get_children("u")
            if len(children) != len(ungrouped):
                problems.append("secțiunea negrupată are rânduri copil greșite")
        return problems

    def expect_state(self, problems, name, button, wanted):
        shown = state_of(button) == "normal"
        if shown != wanted:
            problems.append("butonul %s: activ=%s, așteptat %s" % (name, shown, wanted))

    def button_problems(self):
        problems = []
        window = self.window

        member = window._selected_member()
        group_index = window._selected_group_index()
        one_ungrouped = window._selected_ungrouped_member()
        several = window._selected_ungrouped_members()

        self.expect_state(
            problems, "Scoate", window.remove_member_button, member is not None,
        )
        self.expect_state(
            problems, "Mută", window.move_member_button, member is not None,
        )
        self.expect_state(
            problems, "Unește", window.merge_groups_button, group_index is not None,
        )
        self.expect_state(
            problems, "Adaugă", window.add_to_group_button, one_ungrouped is not None,
        )
        self.expect_state(
            problems, "Grupează", window.group_ungrouped_button, len(several) >= 2,
        )
        self.expect_state(
            problems, "Anulează", window.undo_edit_button, len(window.clip_history) > 0,
        )
        return problems

    def run_sequence(self, seed, counts):
        """Întoarce lista de probleme; goală dacă totul e în regulă."""
        rng = random.Random(seed)
        proposals = start_proposals(rng)
        listed = proposals.occurrences
        window = self.window
        window._show_clip_groups(proposals, make_context(proposals))

        cancelled = {"flag": False}

        def choose(parent, title, prompt, choices, action_text):
            if not choices:
                raise AssertionError("dialog deschis fără nicio alegere")
            if rng.random() < 0.15:
                cancelled["flag"] = True
                return None
            picked = rng.choice(choices)
            return picked[0]

        actions = {
            "remove": (window.remove_member_button, window._remove_selected_member),
            "move": (window.move_member_button, window._move_selected_member),
            "merge": (window.merge_groups_button, window._merge_selected_group),
            "add": (window.add_to_group_button, window._add_selected_ungrouped),
            "group": (window.group_ungrouped_button, window._group_selected_ungrouped),
            "undo": (window.undo_edit_button, window._undo_clip_edit),
        }

        with patch("gui.ontology.window.ask_target_group", side_effect=choose):
            for _ in range(self.STEPS):
                self.select_at_random(rng)
                action = rng.choice(ACTIONS)
                button, method = actions[action]
                if state_of(button) != "normal":
                    continue

                before = window.clip_proposals
                history_before = len(window.clip_history)
                window.status.set("")
                cancelled["flag"] = False

                method()
                window.update()

                after = window.clip_proposals
                if after is before:
                    if action != "undo" and not cancelled["flag"]:
                        if not window.status.get():
                            return ["%s: refuz fără niciun mesaj" % action]
                    problems = self.list_problems() + self.button_problems()
                    if problems:
                        return problems
                    continue

                counts[action] = counts.get(action, 0) + 1
                if action == "undo":
                    if len(window.clip_history) != history_before - 1:
                        return ["anularea nu a scos o versiune din istoric"]
                else:
                    if len(window.clip_history) != history_before + 1:
                        return ["%s: editarea nu a adăugat o versiune" % action]
                    if window.clip_history[-1] is not before:
                        return ["%s: istoricul nu ține versiunea anterioară" % action]

                problems = proposal_problems(after, listed)
                problems = problems + self.list_problems() + self.button_problems()
                if problems:
                    return problems
        return []

    def test_random_sequences_keep_list_and_buttons_in_step(self):
        counts = {}
        for seed in range(self.SEEDS):
            problems = self.run_sequence(seed, counts)
            if problems:
                self.fail("seed %d: %s" % (seed, problems))

        self.assertEqual(self.callback_errors, [])
        for action in ACTIONS:
            self.assertGreater(counts.get(action, 0), 5, "acțiunea " + action)


if __name__ == "__main__":
    unittest.main()
