"""Fila de grupuri pe clip: propunerea rulează în fundal și umple lista."""

import time
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import patch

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


EX = "https://example.test/clip-tab#"
VESSEL = URIRef(EX + "Vas")


def occurrence(name, frame_id):
    return MatchOccurrence(
        occurrence_iri=URIRef(EX + "occ-" + name),
        individual_iri=URIRef(EX + "ind-" + name),
        frame_id=frame_id,
        classes=(VESSEL,),
    )


def make_proposals(groups):
    return SimpleNamespace(groups=tuple(groups), snapshot=None)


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
            ontology_source=object(), reasoning_busy=False,
        )
        self.window._refresh_action_buttons()

    def wait_until_idle(self):
        deadline = time.monotonic() + 5.0
        while self.window.generating and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.root.update()
        self.assertFalse(self.window.generating)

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
