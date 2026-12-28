"""Editarea propunerilor de grupuri nu atinge contextul sesiunii."""

import unittest

from rdflib import URIRef

from session_context.identity.clip_matching.grouping import MatchGroup
from session_context.identity.clip_matching.matcher import (
    MatchCandidate,
    MatchOccurrence,
)
from session_context.identity.clip_matching.scoring import CandidateScore
from session_context.identity.resolution.editing import (
    add_member,
    create_group,
    group_index_of,
    merge_groups,
    move_member,
    remove_member,
)
from session_context.identity.resolution.reasoning import ClipMatchProposals


EX = "https://example.test/editing#"
EGG = URIRef(EX + "Ou_incondeiat")


def occurrence(name, frame_id):
    return MatchOccurrence(
        occurrence_iri=URIRef(EX + "occ-" + name),
        individual_iri=URIRef(EX + "ind-" + name),
        frame_id=frame_id,
        classes=(EGG,),
    )


def scored_link(left, right):
    return CandidateScore(
        candidate=MatchCandidate(left=left, right=right),
        comparisons=(),
        score=1.0,
        coverage=1.0,
    )


def make_proposals(
    groups, separations=(), occurrences=(), confirmed_groups=(),
):
    return ClipMatchProposals(
        groups=tuple(groups),
        snapshot="snapshot",
        separations=separations,
        occurrences=tuple(occurrences),
        confirmed_groups=tuple(confirmed_groups),
    )


def confirmed(*members):
    """Un grup confirmat, dat prin aparițiile lui."""
    iris = set()
    for member in members:
        iris.add(member.occurrence_iri)
    return frozenset(iris)


class UngroupedTest(unittest.TestCase):
    def setUp(self):
        self.a = occurrence("a", "frame-1")
        self.b = occurrence("b", "frame-2")
        self.c = occurrence("c", "frame-3")
        self.d = occurrence("d", "frame-4")
        self.group = MatchGroup(
            members=(self.a, self.b),
            links=(scored_link(self.a, self.b),),
        )
        self.listed = (self.a, self.b, self.c, self.d)
        self.proposals = make_proposals([self.group], occurrences=self.listed)

    def test_ungrouped_are_the_occurrences_outside_every_group(self):
        self.assertEqual(self.proposals.ungrouped, (self.c, self.d))

    def test_without_listed_occurrences_nothing_is_ungrouped(self):
        proposals = make_proposals([self.group])

        self.assertEqual(proposals.ungrouped, ())

    def test_removing_from_a_pair_leaves_both_members_ungrouped(self):
        result = remove_member(self.proposals, 0, 0)

        self.assertEqual(result.groups, ())
        self.assertEqual(result.ungrouped, self.listed)

    def test_editing_never_changes_the_listed_occurrences(self):
        fifth = occurrence("e", "frame-5")
        other = MatchGroup(
            members=(self.c, self.d),
            links=(scored_link(self.c, self.d),),
        )
        listed = self.listed + (fifth,)
        proposals = make_proposals([self.group, other], occurrences=listed)

        merged = merge_groups(proposals, 0, 1)
        removed = remove_member(proposals, 0, 0)

        self.assertEqual(merged.occurrences, listed)
        self.assertEqual(merged.ungrouped, (fifth,))
        self.assertEqual(removed.occurrences, listed)
        self.assertEqual(removed.ungrouped, (self.a, self.b, fifth))


class AddMemberTest(unittest.TestCase):
    def setUp(self):
        self.a = occurrence("a", "frame-1")
        self.b = occurrence("b", "frame-2")
        self.c = occurrence("c", "frame-3")
        self.d = occurrence("d", "frame-4")
        self.twin = occurrence("t", "frame-1")
        self.first = MatchGroup(
            members=(self.a, self.b), links=(scored_link(self.a, self.b),),
        )
        self.second = MatchGroup(
            members=(self.d,), links=(),
        )
        self.listed = (self.a, self.b, self.c, self.d, self.twin)
        self.proposals = make_proposals(
            [self.first, self.second], occurrences=self.listed,
        )

    def test_an_ungrouped_occurrence_joins_the_group(self):
        result = add_member(self.proposals, self.c, 0)

        group = result.groups[0]
        self.assertEqual(group.members, (self.a, self.b, self.c))
        self.assertEqual(len(group.links), 2)
        self.assertEqual(group.links[0], self.first.links[0])
        manual = group.links[1]
        self.assertIsNone(manual.score)
        self.assertEqual(manual.coverage, 0.0)
        self.assertEqual(manual.comparisons, ())
        self.assertNotIn(self.c, result.ungrouped)

    def test_the_other_groups_and_the_separations_stay_the_same(self):
        result = add_member(self.proposals, self.c, 0)

        self.assertIs(result.groups[1], self.second)
        self.assertEqual(result.separations, self.proposals.separations)
        self.assertEqual(result.occurrences, self.listed)

    def test_the_original_proposals_are_not_changed(self):
        add_member(self.proposals, self.c, 0)

        self.assertEqual(self.proposals.groups[0].members, (self.a, self.b))
        self.assertIn(self.c, self.proposals.ungrouped)

    def test_an_occurrence_from_the_same_frame_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            add_member(self.proposals, self.twin, 0)

        self.assertIn("același cadru", str(caught.exception))

    def test_an_occurrence_separated_from_a_member_is_refused(self):
        proposals = make_proposals(
            [self.first],
            separations=((self.a.occurrence_iri, self.c.occurrence_iri),),
            occurrences=self.listed,
        )

        with self.assertRaises(ValueError) as caught:
            add_member(proposals, self.c, 0)

        self.assertIn("despărțită", str(caught.exception))

    def test_an_occurrence_already_in_a_group_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            add_member(self.proposals, self.a, 1)

        self.assertIn("deja într-un grup", str(caught.exception))

    def test_an_unknown_group_is_refused(self):
        with self.assertRaises(ValueError):
            add_member(self.proposals, self.c, 5)

    def test_a_removed_member_cannot_be_added_back_to_the_same_group(self):
        group = MatchGroup(
            members=(self.a, self.b, self.c),
            links=(scored_link(self.a, self.b), scored_link(self.b, self.c)),
        )
        proposals = make_proposals([group], occurrences=self.listed)
        removed = remove_member(proposals, 0, 2)

        with self.assertRaises(ValueError):
            add_member(removed, self.c, 0)


class CreateGroupTest(unittest.TestCase):
    def setUp(self):
        self.a = occurrence("a", "frame-1")
        self.b = occurrence("b", "frame-2")
        self.c = occurrence("c", "frame-3")
        self.d = occurrence("d", "frame-4")
        self.e = occurrence("e", "frame-5")
        self.twin = occurrence("t", "frame-3")
        self.first = MatchGroup(
            members=(self.a, self.b), links=(scored_link(self.a, self.b),),
        )
        self.listed = (self.a, self.b, self.c, self.d, self.e, self.twin)
        self.proposals = make_proposals([self.first], occurrences=self.listed)

    def test_a_new_group_is_added_at_the_end(self):
        result = create_group(self.proposals, (self.c, self.d))

        self.assertEqual(len(result.groups), 2)
        self.assertIs(result.groups[0], self.first)
        self.assertEqual(result.groups[1].members, (self.c, self.d))

    def test_members_are_sorted_by_iri(self):
        result = create_group(self.proposals, (self.e, self.c, self.d))

        self.assertEqual(result.groups[1].members, (self.c, self.d, self.e))

    def test_the_occurrences_are_linked_by_manual_links(self):
        result = create_group(self.proposals, (self.c, self.d, self.e))

        links = result.groups[1].links
        self.assertEqual(len(links), 2)
        for link in links:
            self.assertIsNone(link.score)
            self.assertEqual(link.coverage, 0.0)
            self.assertEqual(link.comparisons, ())

    def test_the_created_group_leaves_the_ungrouped_list(self):
        result = create_group(self.proposals, (self.c, self.d))

        self.assertEqual(result.ungrouped, (self.e, self.twin))

    def test_separations_and_occurrences_stay_the_same(self):
        result = create_group(self.proposals, (self.c, self.d))

        self.assertEqual(result.separations, self.proposals.separations)
        self.assertEqual(result.occurrences, self.listed)

    def test_the_original_proposals_are_not_changed(self):
        create_group(self.proposals, (self.c, self.d))

        self.assertEqual(len(self.proposals.groups), 1)
        self.assertIn(self.c, self.proposals.ungrouped)

    def test_fewer_than_two_occurrences_are_refused(self):
        with self.assertRaises(ValueError):
            create_group(self.proposals, ())
        with self.assertRaises(ValueError):
            create_group(self.proposals, (self.c,))

    def test_an_occurrence_already_grouped_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            create_group(self.proposals, (self.a, self.c))

        self.assertIn("deja într-un grup", str(caught.exception))

    def test_the_same_occurrence_twice_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            create_group(self.proposals, (self.c, self.c))

        self.assertIn("de două ori", str(caught.exception))

    def test_two_occurrences_from_the_same_frame_are_refused(self):
        with self.assertRaises(ValueError) as caught:
            create_group(self.proposals, (self.c, self.d, self.twin))

        self.assertIn("același cadru", str(caught.exception))

    def test_two_separated_occurrences_are_refused(self):
        proposals = make_proposals(
            [self.first],
            separations=((self.c.occurrence_iri, self.d.occurrence_iri),),
            occurrences=self.listed,
        )

        with self.assertRaises(ValueError) as caught:
            create_group(proposals, (self.d, self.e, self.c))

        self.assertIn("despărțite", str(caught.exception))

    def test_separated_occurrences_from_a_removed_member_cannot_regroup(self):
        group = MatchGroup(
            members=(self.a, self.b, self.c),
            links=(scored_link(self.a, self.b), scored_link(self.b, self.c)),
        )
        proposals = make_proposals([group], occurrences=self.listed)
        removed = remove_member(proposals, 0, 2)

        with self.assertRaises(ValueError):
            create_group(removed, (self.c, self.a))


class GroupIndexOfTest(unittest.TestCase):
    def setUp(self):
        self.a = occurrence("a", "frame-1")
        self.b = occurrence("b", "frame-2")
        self.c = occurrence("c", "frame-3")
        self.d = occurrence("d", "frame-4")
        first = MatchGroup(
            members=(self.a, self.b), links=(scored_link(self.a, self.b),),
        )
        second = MatchGroup(
            members=(self.c, self.d), links=(scored_link(self.c, self.d),),
        )
        self.proposals = make_proposals([first, second])

    def test_finds_the_group_holding_the_occurrence(self):
        self.assertEqual(group_index_of(self.proposals, self.a), 0)
        self.assertEqual(group_index_of(self.proposals, self.d), 1)

    def test_an_occurrence_outside_every_group_has_no_index(self):
        stranger = occurrence("e", "frame-5")

        self.assertIsNone(group_index_of(self.proposals, stranger))

    def test_the_index_follows_the_merged_group(self):
        merged = merge_groups(self.proposals, 0, 1)

        self.assertEqual(group_index_of(merged, self.d), 0)


class RemoveMemberTest(unittest.TestCase):
    def setUp(self):
        self.a = occurrence("a", "frame-1")
        self.b = occurrence("b", "frame-2")
        self.c = occurrence("c", "frame-3")
        self.ab = scored_link(self.a, self.b)
        self.bc = scored_link(self.b, self.c)
        # B este centrul arborelui: legăturile sunt a-b și b-c.
        self.group = MatchGroup(
            members=(self.a, self.b, self.c),
            links=(self.ab, self.bc),
        )
        self.proposals = make_proposals([self.group])

    def test_removing_a_leaf_keeps_the_remaining_link(self):
        result = remove_member(self.proposals, 0, 0)

        group = result.groups[0]
        self.assertEqual(group.members, (self.b, self.c))
        self.assertEqual(group.links, (self.bc,))
        self.assertEqual(
            result.separations,
            (
                (self.a.occurrence_iri, self.b.occurrence_iri),
                (self.a.occurrence_iri, self.c.occurrence_iri),
            ),
        )

    def test_removing_the_center_connects_the_rest_with_a_manual_link(self):
        result = remove_member(self.proposals, 0, 1)

        group = result.groups[0]
        self.assertEqual(group.members, (self.a, self.c))
        self.assertEqual(len(group.links), 1)
        link = group.links[0]
        self.assertEqual(link.candidate.left, self.a)
        self.assertEqual(link.candidate.right, self.c)
        self.assertIsNone(link.score)
        self.assertEqual(link.coverage, 0.0)
        self.assertEqual(link.comparisons, ())
        self.assertEqual(
            result.separations,
            (
                (self.a.occurrence_iri, self.b.occurrence_iri),
                (self.b.occurrence_iri, self.c.occurrence_iri),
            ),
        )

    def test_group_of_two_disappears_but_keeps_the_separation(self):
        pair = MatchGroup(members=(self.a, self.b), links=(self.ab,))

        result = remove_member(make_proposals([pair]), 0, 1)

        self.assertEqual(result.groups, ())
        self.assertEqual(
            result.separations,
            ((self.a.occurrence_iri, self.b.occurrence_iri),),
        )

    def test_other_groups_keep_their_position(self):
        d = occurrence("d", "frame-1")
        e = occurrence("e", "frame-2")
        other = MatchGroup(members=(d, e), links=(scored_link(d, e),))
        proposals = make_proposals([other, self.group])

        result = remove_member(proposals, 1, 0)

        self.assertEqual(result.groups[0], other)
        self.assertEqual(result.groups[1].members, (self.b, self.c))

    def test_original_proposals_are_not_changed(self):
        result = remove_member(self.proposals, 0, 0)

        self.assertEqual(self.proposals.groups, (self.group,))
        self.assertEqual(self.proposals.separations, ())
        self.assertIs(result.snapshot, self.proposals.snapshot)

    def test_a_separation_that_already_exists_is_not_repeated(self):
        known = ((self.a.occurrence_iri, self.b.occurrence_iri),)
        proposals = make_proposals([self.group], separations=known)

        result = remove_member(proposals, 0, 0)

        self.assertEqual(
            result.separations,
            (
                (self.a.occurrence_iri, self.b.occurrence_iri),
                (self.a.occurrence_iri, self.c.occurrence_iri),
            ),
        )

    def test_wrong_indexes_are_refused(self):
        with self.assertRaises(ValueError):
            remove_member(self.proposals, 1, 0)
        with self.assertRaises(ValueError):
            remove_member(self.proposals, -1, 0)
        with self.assertRaises(ValueError):
            remove_member(self.proposals, 0, 3)
        with self.assertRaises(ValueError):
            remove_member(self.proposals, 0, -1)

    def test_two_members_of_a_confirmed_group_are_not_separated(self):
        proposals = make_proposals(
            [self.group], confirmed_groups=[confirmed(self.a, self.b)],
        )

        for position in (0, 1):
            with self.subTest(position=position):
                with self.assertRaisesRegex(ValueError, "grup confirmat"):
                    remove_member(proposals, 0, position)

    def test_an_unconfirmed_member_leaves_the_confirmed_ones(self):
        proposals = make_proposals(
            [self.group], confirmed_groups=[confirmed(self.a, self.b)],
        )

        result = remove_member(proposals, 0, 2)

        self.assertEqual(result.groups[0].members, (self.a, self.b))
        self.assertEqual(len(result.separations), 2)
        self.assertEqual(result.confirmed_groups, proposals.confirmed_groups)

    def test_a_member_confirmed_with_others_can_leave_the_group(self):
        # C este confirmat cu D, care nu apare în grupul propus.
        d = occurrence("d", "frame-4")
        proposals = make_proposals(
            [self.group],
            confirmed_groups=[confirmed(self.a, self.b), confirmed(self.c, d)],
        )

        result = remove_member(proposals, 0, 2)

        self.assertEqual(result.groups[0].members, (self.a, self.b))


class MoveMemberTest(unittest.TestCase):
    def setUp(self):
        self.a = occurrence("a", "frame-1")
        self.b = occurrence("b", "frame-2")
        self.c = occurrence("c", "frame-3")
        self.d = occurrence("d", "frame-4")
        self.ab = scored_link(self.a, self.b)
        self.cd = scored_link(self.c, self.d)
        self.first = MatchGroup(members=(self.a, self.b), links=(self.ab,))
        self.second = MatchGroup(members=(self.c, self.d), links=(self.cd,))
        self.proposals = make_proposals([self.first, self.second])

    def pair(self, left, right):
        return (left.occurrence_iri, right.occurrence_iri)

    def test_move_into_another_group_connects_it_with_a_manual_link(self):
        result = move_member(self.proposals, 0, 0, 1)

        # Primul grup rămâne cu un singur membru și dispare.
        self.assertEqual(len(result.groups), 1)
        group = result.groups[0]
        self.assertEqual(group.members, (self.a, self.c, self.d))
        self.assertEqual(len(group.links), 2)
        self.assertEqual(group.links[0], self.cd)
        manual = group.links[1]
        self.assertEqual(manual.candidate.left, self.a)
        self.assertEqual(manual.candidate.right, self.c)
        self.assertIsNone(manual.score)
        self.assertEqual(result.separations, (self.pair(self.a, self.b),))

    def test_move_keeps_the_old_group_when_it_still_has_two_members(self):
        e = occurrence("e", "frame-5")
        big = MatchGroup(
            members=(self.a, self.b, e),
            links=(self.ab, scored_link(self.b, e)),
        )
        proposals = make_proposals([big, self.second])

        result = move_member(proposals, 0, 2, 1)

        self.assertEqual(result.groups[0].members, (self.a, self.b))
        self.assertEqual(result.groups[1].members, (self.c, self.d, e))
        self.assertEqual(
            result.separations,
            (self.pair(self.a, e), self.pair(self.b, e)),
        )

    def test_target_index_follows_a_group_that_disappears(self):
        result = move_member(self.proposals, 0, 1, 1)

        self.assertEqual(len(result.groups), 1)
        self.assertEqual(result.groups[0].members, (self.b, self.c, self.d))

    def test_target_index_is_kept_when_the_group_before_it_is_the_source(self):
        # Sursa este după țintă: indicii nu se mută.
        proposals = make_proposals([self.second, self.first])

        result = move_member(proposals, 1, 0, 0)

        self.assertEqual(len(result.groups), 1)
        self.assertEqual(result.groups[0].members, (self.a, self.c, self.d))

    def test_same_frame_is_refused(self):
        twin = occurrence("e", "frame-1")
        target = MatchGroup(
            members=(self.c, twin),
            links=(scored_link(self.c, twin),),
        )
        proposals = make_proposals([self.first, target])

        with self.assertRaises(ValueError):
            move_member(proposals, 0, 0, 1)

    def test_member_separated_from_the_target_is_refused(self):
        known = (self.pair(self.a, self.d),)
        proposals = make_proposals(
            [self.first, self.second], separations=known,
        )

        with self.assertRaises(ValueError):
            move_member(proposals, 0, 0, 1)

    def test_original_proposals_are_not_changed(self):
        move_member(self.proposals, 0, 0, 1)

        self.assertEqual(self.proposals.groups, (self.first, self.second))
        self.assertEqual(self.proposals.separations, ())

    def test_wrong_indexes_and_same_group_are_refused(self):
        with self.assertRaises(ValueError):
            move_member(self.proposals, 0, 0, 0)
        with self.assertRaises(ValueError):
            move_member(self.proposals, 0, 0, 2)
        with self.assertRaises(ValueError):
            move_member(self.proposals, 2, 0, 1)
        with self.assertRaises(ValueError):
            move_member(self.proposals, 0, 5, 1)

    def test_a_member_is_not_moved_away_from_its_confirmed_group(self):
        proposals = make_proposals(
            [self.first, self.second],
            confirmed_groups=[confirmed(self.a, self.b)],
        )

        with self.assertRaisesRegex(ValueError, "grup confirmat"):
            move_member(proposals, 0, 0, 1)


class MergeGroupsTest(unittest.TestCase):
    def setUp(self):
        self.a = occurrence("a", "frame-1")
        self.b = occurrence("b", "frame-2")
        self.c = occurrence("c", "frame-3")
        self.d = occurrence("d", "frame-4")
        self.e = occurrence("e", "frame-5")
        self.f = occurrence("f", "frame-6")
        self.ab = scored_link(self.a, self.b)
        self.cd = scored_link(self.c, self.d)
        self.ef = scored_link(self.e, self.f)
        self.first = MatchGroup(members=(self.a, self.b), links=(self.ab,))
        self.second = MatchGroup(members=(self.c, self.d), links=(self.cd,))
        self.third = MatchGroup(members=(self.e, self.f), links=(self.ef,))
        self.proposals = make_proposals([self.first, self.second, self.third])

    def pair(self, left, right):
        return (left.occurrence_iri, right.occurrence_iri)

    def test_merge_keeps_both_sets_of_links_and_adds_one_manual_link(self):
        result = merge_groups(self.proposals, 0, 1)

        self.assertEqual(len(result.groups), 2)
        merged = result.groups[0]
        self.assertEqual(merged.members, (self.a, self.b, self.c, self.d))
        self.assertEqual(len(merged.links), 3)
        self.assertEqual(merged.links[0], self.ab)
        self.assertEqual(merged.links[1], self.cd)
        manual = merged.links[2]
        self.assertEqual(manual.candidate.left, self.a)
        self.assertEqual(manual.candidate.right, self.c)
        self.assertIsNone(manual.score)
        self.assertEqual(manual.coverage, 0.0)

    def test_merged_group_takes_the_lower_index_and_others_shift(self):
        result = merge_groups(self.proposals, 0, 2)

        self.assertEqual(len(result.groups), 2)
        self.assertEqual(
            result.groups[0].members, (self.a, self.b, self.e, self.f),
        )
        self.assertEqual(result.groups[1], self.second)

    def test_the_order_of_the_two_indexes_does_not_matter(self):
        forward = merge_groups(self.proposals, 0, 2)
        backward = merge_groups(self.proposals, 2, 0)

        self.assertEqual(forward, backward)

    def test_groups_with_a_member_from_the_same_frame_are_refused(self):
        twin = occurrence("g", "frame-1")
        other = MatchGroup(
            members=(self.c, twin),
            links=(scored_link(self.c, twin),),
        )
        proposals = make_proposals([self.first, other])

        with self.assertRaises(ValueError):
            merge_groups(proposals, 0, 1)

    def test_groups_with_a_separated_pair_are_refused(self):
        known = (self.pair(self.b, self.d),)
        proposals = make_proposals(
            [self.first, self.second], separations=known,
        )

        with self.assertRaises(ValueError):
            merge_groups(proposals, 0, 1)

    def test_separations_are_kept_and_the_original_is_not_changed(self):
        known = (self.pair(self.a, self.e),)
        proposals = make_proposals(
            [self.first, self.second], separations=known,
        )

        result = merge_groups(proposals, 0, 1)

        self.assertEqual(result.separations, known)
        self.assertEqual(proposals.groups, (self.first, self.second))

    def test_wrong_indexes_and_same_group_are_refused(self):
        with self.assertRaises(ValueError):
            merge_groups(self.proposals, 1, 1)
        with self.assertRaises(ValueError):
            merge_groups(self.proposals, 0, 3)
        with self.assertRaises(ValueError):
            merge_groups(self.proposals, -1, 0)


if __name__ == "__main__":
    unittest.main()
