"""Afișarea grupurilor de clip nu necesită fereastră Tkinter."""

import unittest
from types import SimpleNamespace

from rdflib import Graph, Literal, RDF, RDFS, URIRef

from gui.ontology.clip_match_result import (
    cancel_separation_text,
    clip_group_rows,
    clip_member_rows,
    clip_ungrouped_rows,
    confirmation_text,
    entity_for_occurrence,
    find_review_frame,
    format_clip_group,
    group_minimums,
    is_ungrouped_row,
    leave_group_text,
    ordered_members,
    separated_group_text,
    ungrouped_text,
)
from session_context.identity.clip_matching.grouping import MatchGroup
from session_context.identity.clip_matching.matcher import (
    MatchCandidate,
    MatchOccurrence,
)
from session_context.identity.clip_matching.scoring import (
    CandidateScore,
    PropertyComparison,
)
from session_context.identity.resolution.reasoning import ClipMatchProposals


EX = "https://example.test/clip-result#"
EGG = URIRef(EX + "Ou_incondeiat")
LUSTROUS = URIRef(EX + "Lucios")
HAS_DIMENSION = URIRef(EX + "P43_has_dimension")


def occurrence(name, frame_id):
    return MatchOccurrence(
        occurrence_iri=URIRef(EX + "occ-" + name),
        individual_iri=URIRef(EX + "ind-" + name),
        frame_id=frame_id,
        classes=(EGG,),
    )


def make_context(occurrences):
    observations = Graph()
    for item in occurrences:
        observations.add((
            item.occurrence_iri, RDFS.label, Literal("Ou_" + item.frame_id),
        ))
    return SimpleNamespace(
        observations=observations,
        frame_iris=("frame-1", "frame-2"),
    )


def make_group():
    left = occurrence("a", "frame-1")
    right = occurrence("b", "frame-2")
    comparisons = (
        PropertyComparison(
            predicate=RDF.type,
            left_values=frozenset({EGG}),
            right_values=frozenset({EGG}),
            similarity=1.0,
            weight=1.0,
            matched=True,
        ),
        PropertyComparison(
            predicate=HAS_DIMENSION,
            left_values=frozenset(),
            right_values=frozenset({LUSTROUS}),
            similarity=None,
            weight=0.5,
            matched=False,
        ),
    )
    link = CandidateScore(
        candidate=MatchCandidate(left, right),
        comparisons=comparisons,
        score=1.0,
        coverage=2.0 / 3.0,
    )
    return MatchGroup(members=(left, right), links=(link,)), left, right


def make_manual_link(left, right):
    return CandidateScore(
        candidate=MatchCandidate(left, right),
        comparisons=(),
        score=None,
        coverage=0.0,
    )


class ClipMatchResultTest(unittest.TestCase):
    def test_minimums_come_from_links(self):
        group, _, _ = make_group()

        score, coverage = group_minimums(group)

        self.assertEqual(score, 1.0)
        self.assertAlmostEqual(coverage, 2.0 / 3.0)

    def test_rows_use_position_as_identifier(self):
        group, left, right = make_group()
        context = make_context([left, right])
        proposals = SimpleNamespace(groups=(group,))

        rows = clip_group_rows(proposals, context)

        self.assertEqual(len(rows), 1)
        identifier, values = rows[0]
        self.assertEqual(identifier, "0")
        self.assertEqual(
            values[0],
            "Grup 1 · Ou_incondeiat · 2 apariții · cadrele 1, 2",
        )
        self.assertEqual(values[1], "1.00")
        self.assertEqual(values[2], "0.67")

    def test_group_title_omits_frames_that_the_session_does_not_know(self):
        group, left, right = make_group()
        context = make_context([left, right])
        context.frame_iris = ()
        proposals = SimpleNamespace(groups=(group,))

        rows = clip_group_rows(proposals, context)

        _, values = rows[0]
        self.assertEqual(values[0], "Grup 1 · Ou_incondeiat · 2 apariții")

    def test_detail_names_every_slot_and_its_state(self):
        group, left, right = make_group()
        context = make_context([left, right])

        text = format_clip_group(group, context)

        self.assertIn("tip: Ou_incondeiat | Ou_incondeiat · se potrivește", text)
        self.assertIn("P43_has_dimension: — | Lucios · lipsă la una", text)
        self.assertIn("nu este o decizie", text)

    def test_minimums_ignore_links_made_by_the_expert(self):
        group, left, right = make_group()
        extra = occurrence("c", "frame-3")
        group = MatchGroup(
            members=(left, right, extra),
            links=(group.links[0], make_manual_link(right, extra)),
        )

        score, coverage = group_minimums(group)

        self.assertEqual(score, 1.0)
        self.assertAlmostEqual(coverage, 2.0 / 3.0)

    def test_group_with_only_manual_links_has_no_minimums(self):
        left = occurrence("a", "frame-1")
        right = occurrence("c", "frame-3")
        group = MatchGroup(
            members=(left, right),
            links=(make_manual_link(left, right),),
        )

        self.assertEqual(group_minimums(group), (None, None))

    def test_rows_show_a_dash_for_a_group_without_scored_links(self):
        left = occurrence("a", "frame-1")
        right = occurrence("c", "frame-3")
        group = MatchGroup(
            members=(left, right),
            links=(make_manual_link(left, right),),
        )
        context = make_context([left, right])
        proposals = SimpleNamespace(groups=(group,))

        rows = clip_group_rows(proposals, context)

        _, values = rows[0]
        self.assertEqual(values[1], "—")
        self.assertEqual(values[2], "—")

    def test_detail_marks_links_made_by_the_expert(self):
        left = occurrence("a", "frame-1")
        right = occurrence("c", "frame-3")
        group = MatchGroup(
            members=(left, right),
            links=(make_manual_link(left, right),),
        )
        context = make_context([left, right])

        text = format_clip_group(group, context)

        self.assertIn("fără legături evaluate automat", text)
        self.assertIn("legătură făcută de expert", text)
        self.assertNotIn("None", text)
        self.assertNotIn("scor minim", text)
        self.assertNotIn("doar legăturile evaluate automat", text)

    def test_detail_keeps_scores_for_the_scored_links_of_an_edited_group(self):
        group, left, right = make_group()
        extra = occurrence("c", "frame-3")
        group = MatchGroup(
            members=(left, right, extra),
            links=(group.links[0], make_manual_link(right, extra)),
        )
        context = make_context([left, right, extra])

        text = format_clip_group(group, context)

        self.assertIn("scor minim 1.00 · acoperire minimă 0.67", text)
        self.assertIn("scor 1.00 · acoperire 0.67", text)
        self.assertIn("legătură făcută de expert", text)
        self.assertIn(
            "(doar legăturile evaluate automat; 1 făcută de expert)", text,
        )

    def test_detail_counts_several_links_made_by_the_expert(self):
        group, left, right = make_group()
        second = occurrence("c", "frame-3")
        third = occurrence("d", "frame-4")
        group = MatchGroup(
            members=(left, right, second, third),
            links=(
                group.links[0],
                make_manual_link(right, second),
                make_manual_link(right, third),
            ),
        )
        context = make_context([left, right, second, third])

        text = format_clip_group(group, context)

        self.assertIn(
            "(doar legăturile evaluate automat; 2 făcute de expert)", text,
        )

    def test_detail_adds_no_note_when_every_link_has_a_score(self):
        group, left, right = make_group()
        context = make_context([left, right])

        text = format_clip_group(group, context)

        self.assertIn("scor minim", text)
        self.assertNotIn("doar legăturile evaluate automat", text)


def make_review_frame(frame_id, entities):
    return SimpleNamespace(
        frame_id=frame_id,
        image_path=None,
        observation={"entities": entities},
    )


class ClipMemberLookupTest(unittest.TestCase):
    def test_member_rows_are_children_of_the_group_position(self):
        group, left, right = make_group()
        context = make_context([left, right])

        rows = clip_member_rows(group, 3, context)

        identifiers = []
        for identifier, _ in rows:
            identifiers.append(identifier)
        self.assertEqual(identifiers, ["3:0", "3:1"])

        _, first_values = rows[0]
        _, second_values = rows[1]
        self.assertEqual(
            first_values, ("Ou_frame-1 [cadrul 1] · Ou_incondeiat", "", ""),
        )
        self.assertEqual(
            second_values, ("Ou_frame-2 [cadrul 2] · Ou_incondeiat", "", ""),
        )

    def test_member_rows_follow_frame_order_but_keep_real_positions(self):
        group, left, right = make_group()
        context = make_context([left, right])
        reversed_group = MatchGroup(members=(right, left), links=group.links)

        rows = clip_member_rows(reversed_group, 0, context)

        identifiers = []
        for identifier, _ in rows:
            identifiers.append(identifier)
        self.assertEqual(identifiers, ["0:1", "0:0"])
        _, first_values = rows[0]
        self.assertIn("Ou_frame-1 [cadrul 1]", first_values[0])

    def test_member_from_an_unknown_frame_goes_last(self):
        group, left, right = make_group()
        context = make_context([left, right])
        context.frame_iris = ("frame-2",)

        rows = clip_member_rows(group, 0, context)

        identifiers = []
        for identifier, _ in rows:
            identifiers.append(identifier)
        self.assertEqual(identifiers, ["0:1", "0:0"])

    def test_ordered_members_pairs_real_positions_with_members(self):
        group, left, right = make_group()
        context = make_context([left, right])
        reversed_group = MatchGroup(members=(right, left), links=group.links)

        ordered = ordered_members(reversed_group, context)

        self.assertEqual(ordered, [(1, left), (0, right)])

    def test_ordered_members_put_unknown_frames_last(self):
        group, left, right = make_group()
        context = make_context([left, right])
        context.frame_iris = ("frame-2",)

        ordered = ordered_members(group, context)

        self.assertEqual(ordered, [(1, right), (0, left)])

    def test_ordered_members_keep_group_order_when_no_frame_is_known(self):
        group, left, right = make_group()
        context = make_context([left, right])
        context.frame_iris = ()

        ordered = ordered_members(group, context)

        self.assertEqual(ordered, [(0, left), (1, right)])

    def test_review_frame_is_found_by_frame_id(self):
        first = make_review_frame("frame-1", [])
        second = make_review_frame("frame-2", [])

        self.assertIs(find_review_frame([first, second], "frame-2"), second)
        self.assertIsNone(find_review_frame([first, second], "frame-9"))
        self.assertIsNone(find_review_frame([], "frame-1"))

    def test_entity_is_found_by_occurrence_iri(self):
        _, left, right = make_group()
        left_entity = {"id": str(left.occurrence_iri), "name": "Ou"}
        other_entity = {"id": EX + "occ-other", "name": "Vas"}
        frame = make_review_frame("frame-1", [other_entity, left_entity])

        self.assertIs(entity_for_occurrence(frame, left), left_entity)
        self.assertIsNone(entity_for_occurrence(frame, right))


if __name__ == "__main__":
    unittest.main()


class UngroupedRowsTest(unittest.TestCase):
    def setUp(self):
        self.left = occurrence("a", "frame-1")
        self.right = occurrence("b", "frame-2")
        self.late = occurrence("c", "frame-2")
        self.early = occurrence("d", "frame-1")
        link = CandidateScore(
            candidate=MatchCandidate(self.left, self.right),
            comparisons=(),
            score=1.0,
            coverage=1.0,
        )
        group = MatchGroup(members=(self.left, self.right), links=(link,))
        listed = (self.left, self.right, self.late, self.early)
        self.proposals = ClipMatchProposals(
            groups=(group,), snapshot=None, occurrences=listed,
        )
        self.context = make_context(listed)

    def test_section_row_comes_first_and_counts_the_occurrences(self):
        rows = clip_ungrouped_rows(self.proposals, self.context)

        self.assertEqual(
            rows[0], ("u", ("Apariții negrupate · 2", "", "")),
        )
        self.assertEqual(len(rows), 3)

    def test_children_follow_frame_order_but_keep_real_positions(self):
        rows = clip_ungrouped_rows(self.proposals, self.context)

        # Ordinea în proposals.ungrouped este (late, early).
        self.assertEqual(
            rows[1:],
            [
                ("u:1", ("Ou_frame-1 [cadrul 1] · Ou_incondeiat", "", "")),
                ("u:0", ("Ou_frame-2 [cadrul 2] · Ou_incondeiat", "", "")),
            ],
        )

    def test_there_are_no_rows_without_ungrouped_occurrences(self):
        proposals = ClipMatchProposals(
            groups=self.proposals.groups, snapshot=None,
        )

        self.assertEqual(clip_ungrouped_rows(proposals, self.context), [])

    def test_group_rows_do_not_include_the_ungrouped(self):
        rows = clip_group_rows(self.proposals, self.context)

        self.assertEqual([row for row, _ in rows], ["0"])

    def test_ungrouped_identifiers_are_told_apart_from_group_ones(self):
        self.assertTrue(is_ungrouped_row("u"))
        self.assertTrue(is_ungrouped_row("u:3"))
        for identifier in ("0", "0:1", "10:2", ""):
            self.assertFalse(is_ungrouped_row(identifier))

    def test_section_text_says_they_stay_separate_individuals(self):
        text = ungrouped_text(2)

        self.assertIn("Apariții negrupate · 2", text)
        self.assertIn("indivizi separați", text)

    def test_confirmation_text_gives_every_count(self):
        text = confirmation_text(4, 2, 1, 3)

        self.assertIn("Legături confirmate în grupuri: 4", text)
        self.assertIn("Separări: 2", text)
        self.assertIn("neselectate (nu se înregistrează): 1", text)
        self.assertIn("Apariții negrupate: 3", text)
        self.assertTrue(text.endswith("Înregistrezi deciziile?"))

    def test_leave_group_text_gives_what_remains_in_the_group(self):
        with_links = leave_group_text("Ou_02", 3, 1, False)
        without_links = leave_group_text("Ou_02", 3, 0, False)

        self.assertIn("„Ou_02” iese din grupul confirmat", with_links)
        self.assertIn("rămân în grup: 3", with_links)
        self.assertIn("Legături noi între ele: 1", with_links)
        self.assertNotIn("Legături noi", without_links)
        for text in (with_links, without_links):
            self.assertIn("nu o va pune înapoi", text)
            self.assertNotIn("se desface", text)
            self.assertTrue(text.endswith("Continui?"))

    def test_leave_group_text_says_when_the_group_dissolves(self):
        text = leave_group_text("Ou_02", 1, 0, False)

        self.assertIn("se desface", text)
        self.assertNotIn("rămân în grup", text)

    def test_leave_group_text_explains_both_answers(self):
        text = leave_group_text("Ou_02", 3, 0, True)

        self.assertIn("O separi și de aparițiile rămase?", text)
        self.assertIn("Da: iese și nu mai este propusă", text)
        self.assertIn("Nu: doar iese", text)
        self.assertNotIn("Continui?", text)

    def test_separated_group_text_follows_the_order_of_the_frames(self):
        context = make_context([self.left, self.right])
        # frame-2 este primul cadru al sesiunii.
        context.frame_iris = ("frame-2", "frame-1")
        frames = {
            self.left.occurrence_iri: "frame-1",
            self.right.occurrence_iri: "frame-2",
        }

        group = separated_group_text(context, frozenset(frames), frames)
        single = separated_group_text(
            context, frozenset((self.left.occurrence_iri,)), frames,
        )

        self.assertEqual(
            "Grup confirmat: Ou_frame-2 [cadrul 1], Ou_frame-1 [cadrul 2]",
            group,
        )
        self.assertEqual("Ou_frame-1 [cadrul 2]", single)

    def test_cancel_separation_text_says_nothing_is_united(self):
        alone = cancel_separation_text("Ou_02", "Ou_05", 3, False)
        grouped = cancel_separation_text("Ou_02", "Ou_05", 3, True)

        for text in (alone, grouped):
            self.assertIn("„Ou_02” nu mai este separată de:\nOu_05", text)
            self.assertIn("Separări anulate: 3", text)
            self.assertIn("nu se unesc automat", text)
            self.assertTrue(text.endswith("Continui?"))
        self.assertNotIn("tot grupul ei confirmat", alone)
        self.assertIn("tot grupul ei confirmat", grouped)

    def test_confirmation_text_explains_the_scope_of_separations(self):
        with_separations = confirmation_text(1, 2, 0, 0)
        without_separations = confirmation_text(1, 0, 0, 0)

        self.assertIn("toate separările din propunere", with_separations)
        self.assertNotIn("toate separările", without_separations)
