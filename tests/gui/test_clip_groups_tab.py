"""Fila de grupuri pe clip: propunerea rulează în fundal și umple lista."""

import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from rdflib import Graph, Literal, RDF, RDFS, URIRef

from gui.ontology.window import OntologyWindow
from session_context.identity.clip_matching.grouping import MatchGroup
from session_context.identity.clip_matching.matcher import (
    MatchCandidate,
    MatchOccurrence,
)
from session_context.identity.clip_matching.scoring import (
    CandidateScore,
    PropertyComparison,
)
from session_context.identity.resolution.reasoning import (
    ClipMatchProposals,
)


EX = "https://example.test/clip-tab#"
VESSEL = URIRef(EX + "Vas")


def occurrence(name, frame_id):
    return MatchOccurrence(
        occurrence_iri=URIRef(EX + "occ-" + name),
        individual_iri=URIRef(EX + "ind-" + name),
        frame_id=frame_id,
        classes=(VESSEL,),
    )


def make_proposals(groups, occurrences=()):
    return ClipMatchProposals(
        groups=tuple(groups), snapshot=None, occurrences=tuple(occurrences),
    )


def make_group():
    left = occurrence("a", "frame-1")
    right = occurrence("b", "frame-2")
    type_comparison = PropertyComparison(
        predicate=RDF.type,
        left_values=frozenset({VESSEL}),
        right_values=frozenset({VESSEL}),
        similarity=1.0,
        weight=1.0,
        matched=True,
    )
    link = CandidateScore(
        candidate=MatchCandidate(left, right),
        comparisons=(type_comparison,),
        score=1.0,
        coverage=1.0,
    )
    return MatchGroup(members=(left, right), links=(link,))


def make_chain(*names):
    """Grup cu apariții din cadre diferite, legate în lanț (a-b, b-c, ...)."""
    members = []
    for name in names:
        frame = "frame-" + str(ord(name) - ord("a") + 1)
        members.append(occurrence(name, frame))

    links = []
    for index in range(len(members) - 1):
        links.append(CandidateScore(
            candidate=MatchCandidate(members[index], members[index + 1]),
            comparisons=(),
            score=1.0,
            coverage=1.0,
        ))
    return MatchGroup(members=tuple(members), links=tuple(links))


def make_context_for(*names):
    observations = Graph()
    frame_iris = []
    for index, name in enumerate(names):
        observations.add((
            URIRef(EX + "occ-" + name), RDFS.label, Literal("Vas_" + name),
        ))
        frame_iris.append("frame-" + str(index + 1))
    return SimpleNamespace(
        observations=observations, frame_iris=tuple(frame_iris),
    )


def occurrence_iri(name):
    return URIRef(EX + "occ-" + name)


class ClipGroupsTabTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

        observations = Graph()
        for name, frame in (("a", "frame-1"), ("b", "frame-2")):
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

        self.window = OntologyWindow(
            self.root,
            get_session_context=lambda: self.context,
            get_population_state=lambda: object(),
        )
        self.window.pack()
        self.addCleanup(self.window.destroy)

    def prepare_review(self):
        self.window.review = SimpleNamespace(
            ontology_source=object(), reasoning_busy=False, frames=[],
        )
        self.window._refresh_action_buttons()

    def wait_until_idle(self):
        deadline = time.monotonic() + 5.0
        while self.window.generating and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.root.update()
        self.assertFalse(self.window.generating)

    def test_no_proposals_exist_before_the_first_run(self):
        self.assertIsNone(self.window.clip_proposals)
        self.assertIsNone(self.window.clip_context)

    def test_check_and_confirm_buttons_follow_the_groups(self):
        def states():
            return (
                str(self.window.check_clip_selection_button.cget("state")),
                str(self.window.confirm_clip_selection_button.cget("state")),
            )

        self.window._show_clip_groups(make_proposals([]), self.context)
        self.assertEqual(states(), ("disabled", "disabled"))

        # Fără funcția de confirmare se poate verifica, dar nu confirma.
        self.window._show_clip_groups(
            make_proposals([make_group()]), self.context,
        )
        self.assertEqual(states(), ("normal", "disabled"))

        self.window.on_clip_match_confirmation = lambda prepared: ()
        self.window._show_clip_groups(
            make_proposals([make_group()]), self.context,
        )
        self.assertEqual(states(), ("normal", "normal"))

        self.window._clear_clip_groups()
        self.assertEqual(states(), ("disabled", "disabled"))

    # --- Scoate din grup -----------------------------------------------

    def show_chains(self, *chains):
        names = []
        for chain in chains:
            for member in chain.members:
                names.append(str(member.occurrence_iri).rsplit("-", 1)[-1])
        context = make_context_for(*sorted(set(names)))
        self.window._show_clip_groups(make_proposals(chains), context)

    def select(self, *rows):
        self.window.clip_groups.selection_set(rows)
        self.root.update()

    def member_iris(self, group):
        iris = []
        for member in group.members:
            iris.append(member.occurrence_iri)
        return iris

    def test_remove_button_needs_a_selected_member(self):
        button = self.window.remove_member_button
        self.assertEqual(str(button.cget("state")), "disabled")
        self.show_chains(make_chain("a", "b"))
        self.assertEqual(str(button.cget("state")), "disabled")

        self.select("0")
        self.assertEqual(str(button.cget("state")), "disabled")

        self.select("0:1")
        self.assertEqual(str(button.cget("state")), "normal")

        self.select("0:0", "0:1")
        self.assertEqual(str(button.cget("state")), "disabled")

    def test_removing_a_member_keeps_the_group_and_remembers_the_separation(self):
        self.show_chains(make_chain("a", "b", "c"))
        self.select("0:2")

        self.window.remove_member_button.invoke()
        self.root.update()

        proposals = self.window.clip_proposals
        self.assertEqual(len(proposals.groups), 1)
        self.assertEqual(
            self.member_iris(proposals.groups[0]),
            [occurrence_iri("a"), occurrence_iri("b")],
        )
        self.assertEqual(
            proposals.separations,
            (
                (occurrence_iri("a"), occurrence_iri("c")),
                (occurrence_iri("b"), occurrence_iri("c")),
            ),
        )

        tree = self.window.clip_groups
        self.assertEqual(tree.get_children(), ("0",))
        self.assertEqual(tree.get_children("0"), ("0:0", "0:1"))
        self.assertEqual(tree.selection(), ("0",))
        self.assertIn("Grup de 2 apariții", self.window.clip_text.get("1.0", "end"))
        self.assertEqual(
            str(self.window.remove_member_button.cget("state")), "disabled",
        )
        status = self.window.status.get()
        self.assertIn("a fost scoasă din grup", status)
        self.assertIn("Vas_c [cadrul 3]", status)
        self.assertIn("Separări în așteptare: 2", status)
        self.assertNotIn("dispărut", status)

    def test_removing_from_a_group_of_two_removes_the_group(self):
        self.show_chains(make_chain("a", "b"), make_chain("c", "d"))
        self.select("0:0")

        self.window.remove_member_button.invoke()
        self.root.update()

        proposals = self.window.clip_proposals
        self.assertEqual(len(proposals.groups), 1)
        self.assertEqual(
            self.member_iris(proposals.groups[0]),
            [occurrence_iri("c"), occurrence_iri("d")],
        )
        self.assertEqual(
            proposals.separations,
            ((occurrence_iri("a"), occurrence_iri("b")),),
        )
        self.assertEqual(self.window.clip_groups.get_children(), ("0",))
        self.assertEqual(self.window.clip_groups.selection(), ())
        self.assertIn("Grupul a dispărut", self.window.status.get())

    def test_removing_the_only_group_leaves_nothing_to_confirm(self):
        self.window.on_clip_match_confirmation = lambda prepared: ()
        self.show_chains(make_chain("a", "b"))
        self.select("0:0")

        self.window.remove_member_button.invoke()
        self.root.update()

        self.assertEqual(self.window.clip_groups.get_children(), ())
        self.assertEqual(
            str(self.window.check_clip_selection_button.cget("state")),
            "disabled",
        )
        self.assertEqual(
            str(self.window.confirm_clip_selection_button.cget("state")),
            "disabled",
        )
        self.assertIn("Nu mai există grupuri", self.window.status.get())

    def test_a_busy_window_does_not_edit_the_groups(self):
        self.show_chains(make_chain("a", "b"))
        self.select("0:0")
        before = self.window.clip_proposals

        self.window.generating = True
        self.window._refresh_action_buttons()
        self.assertEqual(
            str(self.window.remove_member_button.cget("state")), "disabled",
        )
        self.window._remove_selected_member()

        self.assertIs(self.window.clip_proposals, before)

    def test_removal_asks_for_a_single_member(self):
        self.show_chains(make_chain("a", "b"))
        self.select("0")
        before = self.window.clip_proposals

        self.window._remove_selected_member()

        self.assertIs(self.window.clip_proposals, before)
        self.assertIn("o singură apariție", self.window.status.get())

    # --- Mută în alt grup ----------------------------------------------

    def move_with(self, answer, *, press=False):
        """Pornește mutarea cu un dialog care răspunde cu identificatorul dat.

        Metoda se apelează direct, pentru că Tkinter înghite excepțiile din
        comenzile butoanelor; butonul se apasă doar cu press=True.
        """
        with patch(
            "gui.ontology.window.ask_target_group", return_value=answer,
        ) as ask:
            if press:
                self.window.move_member_button.invoke()
            else:
                self.window._move_selected_member()
            self.root.update()
        return ask

    def test_move_button_follows_the_selected_member(self):
        button = self.window.move_member_button
        self.assertEqual(str(button.cget("state")), "disabled")
        self.show_chains(make_chain("a", "b"), make_chain("c", "d"))

        self.select("0")
        self.assertEqual(str(button.cget("state")), "disabled")

        self.select("0:1")
        self.assertEqual(str(button.cget("state")), "normal")

    def test_dialog_offers_the_other_groups_only(self):
        self.show_chains(
            make_chain("a", "b"), make_chain("c", "d"), make_chain("e", "f"),
        )
        self.select("1:0")

        ask = self.move_with(None)

        self.assertEqual(ask.call_count, 1)
        choices = ask.call_args.args[3]
        self.assertEqual([choice[0] for choice in choices], ["0", "2"])
        self.assertTrue(choices[0][1].startswith("Grup 1 · "))
        self.assertTrue(choices[1][1].startswith("Grup 3 · "))
        self.assertIn("Vas_c [cadrul 3]", ask.call_args.args[2])

    def test_moving_a_member_to_another_group(self):
        self.show_chains(make_chain("a", "b", "c"), make_chain("d", "e"))
        self.select("0:2")

        self.move_with("1", press=True)

        proposals = self.window.clip_proposals
        self.assertEqual(len(proposals.groups), 2)
        self.assertEqual(
            self.member_iris(proposals.groups[0]),
            [occurrence_iri("a"), occurrence_iri("b")],
        )
        self.assertEqual(
            self.member_iris(proposals.groups[1]),
            [occurrence_iri("c"), occurrence_iri("d"), occurrence_iri("e")],
        )
        self.assertEqual(
            proposals.separations,
            (
                (occurrence_iri("a"), occurrence_iri("c")),
                (occurrence_iri("b"), occurrence_iri("c")),
            ),
        )
        self.assertEqual(self.window.clip_groups.selection(), ("1",))
        self.assertIn("Grup de 3 apariții", self.window.clip_text.get("1.0", "end"))
        status = self.window.status.get()
        self.assertIn("a fost mutată în grupul 2", status)
        self.assertIn("Separări în așteptare: 2", status)
        self.assertNotIn("dispărut", status)

    def test_moving_the_last_pair_member_makes_the_old_group_disappear(self):
        self.show_chains(make_chain("a", "b"), make_chain("c", "d"))
        self.select("0:0")

        self.move_with("1")

        proposals = self.window.clip_proposals
        self.assertEqual(len(proposals.groups), 1)
        self.assertEqual(
            self.member_iris(proposals.groups[0]),
            [occurrence_iri("a"), occurrence_iri("c"), occurrence_iri("d")],
        )
        self.assertEqual(self.window.clip_groups.selection(), ("0",))
        status = self.window.status.get()
        self.assertIn("a fost mutată în grupul 1", status)
        self.assertIn("a dispărut", status)

    def test_cancelling_the_dialog_changes_nothing(self):
        self.show_chains(make_chain("a", "b"), make_chain("c", "d"))
        self.select("0:0")
        before = self.window.clip_proposals
        status_before = self.window.status.get()

        self.move_with(None)

        self.assertIs(self.window.clip_proposals, before)
        self.assertEqual(self.window.status.get(), status_before)

    def test_refused_move_is_reported_and_changes_nothing(self):
        context = make_context_for("a", "b", "c", "e")
        twin = occurrence("e", "frame-1")
        other = occurrence("c", "frame-3")
        second = MatchGroup(
            members=(other, twin),
            links=(CandidateScore(
                candidate=MatchCandidate(other, twin),
                comparisons=(),
                score=1.0,
                coverage=1.0,
            ),),
        )
        self.window._show_clip_groups(
            make_proposals([make_chain("a", "b"), second]), context,
        )
        self.select("0:0")
        before = self.window.clip_proposals

        self.move_with("1")

        self.assertIs(self.window.clip_proposals, before)
        self.assertIn("același cadru", self.window.status.get())

    def test_without_another_group_the_dialog_is_not_shown(self):
        self.show_chains(make_chain("a", "b"))
        self.select("0:0")

        ask = self.move_with("0")

        self.assertEqual(ask.call_count, 0)
        self.assertIn("Nu există alt grup", self.window.status.get())

    def test_a_busy_window_does_not_move(self):
        self.show_chains(make_chain("a", "b"), make_chain("c", "d"))
        self.select("0:0")
        before = self.window.clip_proposals
        self.window.generating = True
        self.window._refresh_action_buttons()

        self.assertEqual(
            str(self.window.move_member_button.cget("state")), "disabled",
        )
        with patch("gui.ontology.window.ask_target_group") as ask:
            self.window._move_selected_member()

        self.assertEqual(ask.call_count, 0)
        self.assertIs(self.window.clip_proposals, before)

    # --- Apariții negrupate --------------------------------------------

    def show_with_ungrouped(self, extra_names, *chains):
        """Grupurile date, plus apariții negrupate cu numele cerute."""
        names = set(extra_names)
        listed = []
        for chain in chains:
            for member in chain.members:
                listed.append(member)
                names.add(str(member.occurrence_iri).rsplit("-", 1)[-1])
        for name in extra_names:
            frame = "frame-" + str(ord(name) - ord("a") + 1)
            listed.append(occurrence(name, frame))

        context = make_context_for(*sorted(names))
        proposals = make_proposals(chains, occurrences=listed)
        self.window._show_clip_groups(proposals, context)

    def test_ungrouped_occurrences_come_after_the_groups(self):
        self.show_with_ungrouped("cd", make_chain("a", "b"))

        tree = self.window.clip_groups
        self.assertEqual(tree.get_children(), ("0", "u"))
        self.assertEqual(tree.get_children("u"), ("u:0", "u:1"))
        self.assertEqual(
            tree.item("u", "values")[0], "Apariții negrupate · 2",
        )

    def test_a_removed_member_shows_up_among_the_ungrouped(self):
        self.show_with_ungrouped("c", make_chain("a", "b"))
        self.select("0:0")

        self.window.remove_member_button.invoke()
        self.root.update()

        tree = self.window.clip_groups
        self.assertEqual(tree.get_children(), ("u",))
        self.assertEqual(len(tree.get_children("u")), 3)
        status = self.window.status.get()
        self.assertIn("Grupul a dispărut", status)
        self.assertIn("apare acum la", status)

    def test_selecting_an_ungrouped_occurrence_shows_its_data(self):
        self.show_with_ungrouped("c", make_chain("a", "b"))

        self.select("u:0")

        text = self.window.clip_text.get("1.0", "end")
        self.assertIn("Apariția selectată · Vas_c [cadrul 3]", text)
        for button in (
                self.window.remove_member_button,
                self.window.move_member_button,
        ):
            self.assertEqual(str(button.cget("state")), "disabled")

    def test_selecting_the_section_explains_it(self):
        self.show_with_ungrouped("cd", make_chain("a", "b"))

        self.select("u")

        text = self.window.clip_text.get("1.0", "end")
        self.assertIn("Apariții negrupate · 2", text)
        self.assertIn("indivizi separați", text)
        self.assertEqual(
            str(self.window.remove_member_button.cget("state")), "disabled",
        )

    def test_ungrouped_rows_are_not_groups_for_the_check(self):
        self.prepare_review()
        self.show_with_ungrouped("c", make_chain("a", "b"))

        self.select("u:0")
        self.assertEqual(self.window._selected_group_rows(), ())
        self.window._verify_selected_clip_groups()
        self.assertIn("cel puțin un grup", self.window.status.get())

        self.select("0:0", "u:0", "u")
        self.assertEqual(self.window._selected_group_rows(), ("0",))

    def test_editing_ignores_an_ungrouped_selection(self):
        self.show_with_ungrouped("c", make_chain("a", "b"))
        self.select("u:0")
        before = self.window.clip_proposals

        self.assertIsNone(self.window._selected_member())
        self.window._remove_selected_member()
        self.assertIn("o singură apariție", self.window.status.get())
        self.window._move_selected_member()

        self.assertIs(self.window.clip_proposals, before)

    def test_button_needs_a_review(self):
        self.assertEqual(
            str(self.window.propose_clip_button.cget("state")), "disabled",
        )

        self.prepare_review()

        self.assertEqual(
            str(self.window.propose_clip_button.cget("state")), "normal",
        )

    def test_proposed_groups_fill_the_list_and_detail(self):
        self.prepare_review()
        proposals = make_proposals([make_group()])

        with patch(
            "gui.ontology.window.propose_clip_match_groups",
            return_value=proposals,
        ) as propose:
            self.window._propose_clip_groups()
            self.wait_until_idle()

        self.assertEqual(propose.call_count, 1)
        self.assertEqual(propose.call_args.kwargs["minimum_score"], 0.70)
        self.assertEqual(propose.call_args.kwargs["minimum_coverage"], 0.50)

        rows = self.window.clip_groups.get_children()
        self.assertEqual(rows, ("0",))
        self.assertIn("Grupuri propuse", self.window.status.get())

        self.window.clip_groups.selection_set("0")
        self.root.update()
        detail = self.window.clip_text.get("1.0", "end")
        self.assertIn("Vas_01 [cadrul 1]", detail)
        self.assertIn("Vas_01 [cadrul 2]", detail)

    def test_members_are_children_of_their_group(self):
        proposals = make_proposals([make_group()])

        self.window._show_clip_groups(proposals, self.context)

        self.assertEqual(self.window.clip_groups.get_children(), ("0",))
        self.assertEqual(
            self.window.clip_groups.get_children("0"), ("0:0", "0:1"),
        )
        first_values = self.window.clip_groups.item("0:0", "values")
        self.assertIn("Vas_01 [cadrul 1]", first_values[0])

    def test_selecting_a_member_selects_its_group(self):
        proposals = make_proposals([make_group()])
        self.window._show_clip_groups(proposals, self.context)

        self.window.clip_groups.selection_set("0:1")
        self.root.update()

        self.assertEqual(self.window._selected_group_rows(), ("0",))
        detail = self.window.clip_text.get("1.0", "end")
        self.assertIn("Grup de 2 apariții", detail)

    def test_group_and_its_members_count_once(self):
        proposals = make_proposals([make_group()])
        self.window._show_clip_groups(proposals, self.context)

        self.window.clip_groups.selection_set("0", "0:0", "0:1")
        self.root.update()

        self.assertEqual(self.window._selected_group_rows(), ("0",))

    def test_selected_groups_are_sorted_by_position(self):
        proposals = make_proposals([make_group(), make_group()])
        self.window._show_clip_groups(proposals, self.context)

        self.window.clip_groups.selection_set("1:0", "0")
        self.root.update()

        self.assertEqual(self.window._selected_group_rows(), ("0", "1"))

    def review_with_frame(self, frame_id, entities):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "cadru.png"
        Image.new("RGB", (800, 600), "blue").save(path)

        frame = SimpleNamespace(
            frame_id=frame_id,
            image_path=path,
            observation={"entities": entities},
        )
        self.window.review = SimpleNamespace(
            ontology_source=object(), reasoning_busy=False, frames=[frame],
        )

    def test_selecting_a_member_shows_its_frame_and_data(self):
        entity = {
            "id": EX + "occ-a",
            "name": "Vas mare",
            "characteristics": [],
            "location": "centru",
            "visibility": "clear",
        }
        self.review_with_frame("frame-1", [entity])
        proposals = make_proposals([make_group()])
        self.window._show_clip_groups(proposals, self.context)

        self.window.clip_groups.selection_set("0:0")
        self.root.update()

        self.assertIsNotNone(self.window.clip_photo)
        detail = self.window.clip_text.get("1.0", "end")
        self.assertIn("Apariția selectată · Vas_01 [cadrul 1]", detail)
        self.assertIn("Vas mare", detail)
        self.assertIn("Poziție: centru · Vizibilitate: clear", detail)
        self.assertIn("Grup de 2 apariții", detail)

    def test_member_without_a_frame_in_review_says_so(self):
        self.window.review = SimpleNamespace(
            ontology_source=object(), reasoning_busy=False, frames=[],
        )
        proposals = make_proposals([make_group()])
        self.window._show_clip_groups(proposals, self.context)

        self.window.clip_groups.selection_set("0:1")
        self.root.update()

        self.assertIsNone(self.window.clip_photo)
        self.assertEqual(
            self.window.clip_picture.cget("text"), "Imagine indisponibilă.",
        )
        detail = self.window.clip_text.get("1.0", "end")
        self.assertIn("Cadrul nu este disponibil în revizie.", detail)

    def test_selecting_a_group_shows_the_strip_of_its_frames(self):
        self.review_with_frame("frame-1", [])
        proposals = make_proposals([make_group()])
        self.window._show_clip_groups(proposals, self.context)
        self.window.clip_groups.selection_set("0:0")
        self.root.update()
        self.assertEqual(self.window.clip_photo.width(), 400)

        self.window.clip_groups.selection_set("0")
        self.root.update()

        self.assertEqual(self.window.clip_photo.width(), 420)
        self.assertEqual(self.window.clip_photo.height(), 300)
        self.assertEqual(self.window.clip_picture.cget("text"), "")

    def test_group_without_available_images_says_so(self):
        proposals = make_proposals([make_group()])
        self.window._show_clip_groups(proposals, self.context)

        self.window.clip_groups.selection_set("0")
        self.root.update()

        self.assertIsNone(self.window.clip_photo)
        self.assertIn(
            "nu sunt disponibile", self.window.clip_picture.cget("text"),
        )

    def test_member_rows_keep_the_real_position_after_sorting(self):
        group = make_group()
        left, right = group.members
        reversed_group = MatchGroup(members=(right, left), links=group.links)
        self.review_with_frame("frame-1", [])
        proposals = make_proposals([reversed_group])
        self.window._show_clip_groups(proposals, self.context)
        self.assertEqual(
            self.window.clip_groups.get_children("0"), ("0:1", "0:0"),
        )

        self.window.clip_groups.selection_set("0:1")
        self.root.update()

        detail = self.window.clip_text.get("1.0", "end")
        self.assertIn("Apariția selectată · Vas_01 [cadrul 1]", detail)
        self.assertIsNotNone(self.window.clip_photo)

    def test_no_group_is_reported(self):
        self.prepare_review()

        with patch(
            "gui.ontology.window.propose_clip_match_groups",
            return_value=make_proposals([]),
        ):
            self.window._propose_clip_groups()
            self.wait_until_idle()

        self.assertEqual(self.window.clip_groups.get_children(), ())
        self.assertIn("Niciun grup", self.window.status.get())

    def test_backend_error_is_shown_and_unblocks_the_window(self):
        self.prepare_review()

        with patch(
            "gui.ontology.window.propose_clip_match_groups",
            side_effect=ValueError("ABox invalid"),
        ):
            self.window._propose_clip_groups()
            self.wait_until_idle()

        self.assertIn("ABox invalid", self.window.status.get())
        self.assertEqual(
            str(self.window.propose_clip_button.cget("state")), "normal",
        )


if __name__ == "__main__":
    unittest.main()
