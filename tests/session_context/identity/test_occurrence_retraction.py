"""Ieșirea unei apariții din grupul confirmat și anularea separărilor ei."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from session_context.graph import build_session_context, entities_for_frame
from session_context.identity.graph import (
    active_decisions,
    confirmed_groups,
    decision_occurrences,
    object_for_occurrence,
    record_identity_decision,
    tracked_object_id,
)
from session_context.identity.models import IdentityDecision, TrackedObject
from session_context.identity.resolution.retraction import (
    apply_occurrence_retraction,
    occurrence_separations,
    prepare_occurrence_retraction,
    prepare_separation_retraction,
)
from session_context.persistence import (
    load_session_context,
    save_session_context,
)

import tests.ontology_population.test_population_sources as fixtures


FRAME_COUNT = 6


class OccurrenceRetractionTest(unittest.TestCase):
    def setUp(self):
        self.start_session()

    def start_session(self):
        """O sesiune nouă, cu câte o apariție în fiecare cadru."""
        frames = []
        for index in range(FRAME_COUNT):
            frame_id = f"frame-{index}"
            frames.append({
                "frame_id": frame_id,
                "description_status": "completed",
                "observation": fixtures.make_saved(frame_id),
            })

        self.context = build_session_context({
            "session_id": "occurrence-retraction-test",
            "frames": frames,
        })

        self.occurrences = []
        for index in range(FRAME_COUNT):
            entities = entities_for_frame(self.context, f"frame-{index}")
            self.occurrences.append(entities[0])

    def record(self, left, right, outcome, object_id=None, new_object=None):
        """Înregistrează o decizie între aparițiile cu indicii dați."""
        decision = IdentityDecision(
            session_id=self.context.session_id,
            left_occurrence_iri=str(self.occurrences[left]),
            right_occurrence_iri=str(self.occurrences[right]),
            outcome=outcome,
            object_id=object_id,
            decided_by="operator",
            justification="Decizie de test.",
        )
        return record_identity_decision(
            self.context, decision, new_object=new_object
        )

    def confirm(self, *pairs):
        """Confirmă perechile pe același obiect urmărit, nou."""
        tracked = TrackedObject(session_id=self.context.session_id)
        for left, right in pairs:
            self.record(
                left,
                right,
                "same_object",
                object_id=tracked.object_id,
                new_object=tracked,
            )
        return object_for_occurrence(
            self.context, self.occurrences[pairs[0][0]]
        )

    def prepare(
        self, index, justification="Apariție greșită.", separate=False,
    ):
        return prepare_occurrence_retraction(
            self.context,
            self.occurrences[index],
            decided_by="operator",
            justification=justification,
            separate=separate,
        )

    def members_of(self, tracked_iri, context=None):
        """Indicii aparițiilor asociate obiectului."""
        if context is None:
            context = self.context

        members = []
        for index, occurrence in enumerate(self.occurrences):
            if object_for_occurrence(context, occurrence) == tracked_iri:
                members.append(index)
        return members

    def test_only_the_chosen_occurrence_leaves_a_chain(self):
        tracked_iri = self.confirm((0, 1), (1, 2), (2, 3))

        prepared = self.prepare(1)
        apply_occurrence_retraction(self.context, prepared)

        self.assertEqual([0, 2, 3], self.members_of(tracked_iri))
        self.assertIsNone(
            object_for_occurrence(self.context, self.occurrences[1])
        )
        self.assertEqual(2, len(prepared.retractions))
        self.assertEqual(1, len(prepared.reconnections))
        self.assertCountEqual(
            [self.occurrences[0], self.occurrences[2], self.occurrences[3]],
            prepared.remaining,
        )

        reconnection = prepared.reconnections[0]
        self.assertEqual("operator", reconnection.decided_by)
        self.assertEqual(
            {
                "method": "occurrence-retraction-v1",
                "text": "Apariție greșită.",
                "retracted_occurrence": str(self.occurrences[1]),
            },
            json.loads(reconnection.justification),
        )

    def confirmed_indexes(self):
        """Grupurile confirmate, ca mulțimi de indici."""
        groups = []
        for members in confirmed_groups(self.context):
            indexes = set()
            for member in members:
                indexes.add(self.occurrences.index(member))
            groups.append(indexes)
        return groups

    def test_confirmed_groups_follow_the_retractions(self):
        self.assertEqual([], self.confirmed_indexes())

        self.confirm((0, 1), (1, 2))
        self.confirm((3, 4))
        self.assertCountEqual([{0, 1, 2}, {3, 4}], self.confirmed_indexes())

        apply_occurrence_retraction(self.context, self.prepare(1))
        self.assertCountEqual([{0, 2}, {3, 4}], self.confirmed_indexes())

        # Un grup de două apariții dispare când iese una dintre ele.
        apply_occurrence_retraction(self.context, self.prepare(3))
        self.assertEqual([{0, 2}], self.confirmed_indexes())

    def test_result_does_not_depend_on_how_members_were_linked(self):
        cases = (
            ("lanț", ((0, 1), (1, 2), (2, 3), (3, 4)), 1),
            ("stea în jurul altui membru", ((0, 1), (0, 2), (0, 3), (0, 4)), 0),
            ("stea în jurul apariției", ((1, 0), (1, 2), (1, 3), (1, 4)), 3),
            ("două părți", ((0, 2), (2, 1), (1, 3), (3, 4)), 1),
        )

        for label, pairs, reconnection_count in cases:
            with self.subTest(label=label):
                self.start_session()
                tracked_iri = self.confirm(*pairs)

                prepared = self.prepare(1)
                apply_occurrence_retraction(self.context, prepared)

                self.assertEqual([0, 2, 3, 4], self.members_of(tracked_iri))
                self.assertEqual(
                    reconnection_count, len(prepared.reconnections)
                )

                # Orice altă apariție poate ieși apoi la fel.
                apply_occurrence_retraction(self.context, self.prepare(3))
                self.assertEqual([0, 2, 4], self.members_of(tracked_iri))

    def test_object_with_two_occurrences_is_left_without_members(self):
        tracked_iri = self.confirm((0, 1))

        prepared = self.prepare(1)
        apply_occurrence_retraction(self.context, prepared)

        self.assertEqual((), prepared.reconnections)
        self.assertEqual([], self.members_of(tracked_iri))
        self.assertEqual([], active_decisions(self.context, "same_object"))

    def test_separations_and_other_objects_are_untouched(self):
        tracked_iri = self.confirm((0, 1), (1, 2))
        other_iri = self.confirm((3, 4))
        separation_iri = self.record(1, 5, "different_objects")

        prepared = self.prepare(1)
        apply_occurrence_retraction(self.context, prepared)

        self.assertEqual([0, 2], self.members_of(tracked_iri))
        self.assertEqual([3, 4], self.members_of(other_iri))
        self.assertEqual(
            [separation_iri],
            active_decisions(self.context, "different_objects"),
        )
        for decision_iri in active_decisions(self.context, "same_object"):
            self.assertNotIn(
                self.occurrences[1],
                decision_occurrences(self.context, decision_iri),
            )

    def test_preparation_writes_nothing_and_refuses_invalid_data(self):
        self.confirm((0, 1), (1, 2))
        before = set(self.context.identities)

        self.prepare(1)
        self.assertEqual(before, set(self.context.identities))

        with self.assertRaisesRegex(ValueError, "nu face parte dintr-un grup"):
            self.prepare(5)
        with self.assertRaises(ValueError):
            self.prepare(1, justification="   ")
        self.assertEqual(before, set(self.context.identities))

    def test_context_is_saved_and_restored_after_retraction(self):
        tracked_iri = self.confirm((0, 1), (1, 2), (2, 3))
        apply_occurrence_retraction(self.context, self.prepare(1))

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.trig"
            save_session_context(self.context, path)
            restored = load_session_context(path)

        self.assertEqual(
            set(self.context.identities), set(restored.identities)
        )
        self.assertEqual(
            [0, 2, 3], self.members_of(tracked_iri, restored)
        )

    # --- anularea separărilor -------------------------------------------

    def separated_from(self, index, context=None):
        """Grupurile separate de apariție: (indicii lor, număr de decizii)."""
        if context is None:
            context = self.context

        result = []
        occurrence = self.occurrences[index]
        for separation in occurrence_separations(context, occurrence):
            indexes = set()
            for member in separation.others:
                indexes.add(self.occurrences.index(member))
            result.append((indexes, len(separation.decision_iris)))
        return result

    def separation_between(self, index, other):
        """Separarea dintre grupurile celor două apariții."""
        occurrence = self.occurrences[index]
        for separation in occurrence_separations(self.context, occurrence):
            if self.occurrences[other] in separation.others:
                return separation
        raise AssertionError("Aparițiile nu sunt separate.")

    def prepare_cancel(self, separation, justification="Separare greșită."):
        return prepare_separation_retraction(
            self.context,
            separation,
            decided_by="operator",
            justification=justification,
        )

    def join(self, left, right, tracked_iri):
        """Leagă două apariții pe un obiect care există deja."""
        self.record(
            left,
            right,
            "same_object",
            object_id=tracked_object_id(self.context, tracked_iri),
        )

    def separate_from_a_confirmed_group(self):
        """0, 1 și 2 sunt confirmate; 3 e separat de fiecare și de 5."""
        tracked_iri = self.confirm((0, 1), (1, 2))
        self.record(3, 0, "different_objects")
        self.record(1, 3, "different_objects")
        self.record(3, 2, "different_objects")
        self.record(3, 5, "different_objects")
        return tracked_iri

    def test_a_separated_group_is_listed_once(self):
        self.separate_from_a_confirmed_group()

        self.assertCountEqual(
            [({0, 1, 2}, 3), ({5}, 1)], self.separated_from(3),
        )
        self.assertEqual([({3}, 3)], self.separated_from(0))
        self.assertEqual([], self.separated_from(4))

    def test_cancelling_a_separation_lets_the_occurrence_return(self):
        tracked_iri = self.separate_from_a_confirmed_group()
        before = set(self.context.identities)

        prepared = self.prepare_cancel(self.separation_between(3, 0))

        self.assertEqual(before, set(self.context.identities))
        self.assertEqual(3, len(prepared.retractions))
        self.assertEqual((), prepared.reconnections)
        self.assertEqual((), prepared.remaining)

        apply_occurrence_retraction(self.context, prepared)

        # Anularea nu unește nimic, iar separarea de 5 rămâne.
        self.assertEqual([0, 1, 2], self.members_of(tracked_iri))
        self.assertEqual([({5}, 1)], self.separated_from(3))

        self.join(2, 3, tracked_iri)
        self.assertEqual([0, 1, 2, 3], self.members_of(tracked_iri))

    def test_one_separation_left_still_blocks_the_return(self):
        # De aceea separarea se anulează față de tot grupul, nu pe perechi.
        tracked_iri = self.separate_from_a_confirmed_group()
        separation = self.separation_between(3, 0)
        partial = replace(
            separation, decision_iris=separation.decision_iris[:2],
        )

        apply_occurrence_retraction(
            self.context, self.prepare_cancel(partial),
        )

        self.assertCountEqual(
            [({0, 1, 2}, 1), ({5}, 1)], self.separated_from(3),
        )
        for member in (0, 1, 2):
            with self.subTest(member=member):
                with self.assertRaisesRegex(ValueError, "separat anterior"):
                    self.join(member, 3, tracked_iri)

    def test_separations_of_the_whole_confirmed_group_are_cancelled(self):
        self.confirm((0, 1))
        self.confirm((3, 4))
        self.record(3, 0, "different_objects")
        self.record(1, 4, "different_objects")
        self.record(3, 5, "different_objects")

        # Separarea 1-4 apare și când este aleasă apariția 3.
        self.assertCountEqual(
            [({0, 1}, 2), ({5}, 1)], self.separated_from(3),
        )

        apply_occurrence_retraction(
            self.context, self.prepare_cancel(self.separation_between(3, 0)),
        )

        self.assertEqual([({5}, 1)], self.separated_from(4))
        self.assertEqual([], self.separated_from(0))
        self.assertCountEqual([{0, 1}, {3, 4}], self.confirmed_indexes())

    def test_invalid_or_repeated_cancellation_writes_nothing(self):
        self.record(0, 1, "different_objects")
        separation = self.separation_between(0, 1)
        with self.assertRaises(ValueError):
            self.prepare_cancel(separation, justification="   ")

        apply_occurrence_retraction(
            self.context, self.prepare_cancel(separation),
        )
        after = set(self.context.identities)

        with self.assertRaisesRegex(ValueError, "deja retrasă"):
            apply_occurrence_retraction(
                self.context, self.prepare_cancel(separation),
            )
        self.assertEqual(after, set(self.context.identities))

    def test_leaving_can_separate_the_occurrence_from_the_others(self):
        tracked_iri = self.confirm((0, 1), (1, 2), (2, 3))

        self.assertEqual((), self.prepare(1).separations)
        apply_occurrence_retraction(
            self.context, self.prepare(1, separate=True),
        )

        self.assertEqual([0, 2, 3], self.members_of(tracked_iri))
        self.assertEqual([({0, 2, 3}, 3)], self.separated_from(1))
        with self.assertRaisesRegex(ValueError, "separat anterior"):
            self.join(0, 1, tracked_iri)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.trig"
            save_session_context(self.context, path)
            restored = load_session_context(path)
        self.assertEqual([({0, 2, 3}, 3)], self.separated_from(1, restored))

        # O separare greșită se anulează la fel ca oricare alta.
        apply_occurrence_retraction(
            self.context, self.prepare_cancel(self.separation_between(1, 0)),
        )
        self.join(0, 1, tracked_iri)
        self.assertEqual([0, 1, 2, 3], self.members_of(tracked_iri))

    def test_leaving_a_pair_with_separation_keeps_one_separation(self):
        self.confirm((0, 1))

        apply_occurrence_retraction(
            self.context, self.prepare(1, separate=True),
        )

        self.assertEqual([], self.confirmed_indexes())
        self.assertEqual([({0}, 1)], self.separated_from(1))

    def test_context_is_saved_and_restored_after_a_cancelled_separation(self):
        self.separate_from_a_confirmed_group()
        apply_occurrence_retraction(
            self.context, self.prepare_cancel(self.separation_between(3, 0)),
        )
        # Aceeași pereche poate fi separată din nou.
        self.record(3, 1, "different_objects")

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.trig"
            save_session_context(self.context, path)
            restored = load_session_context(path)

        self.assertEqual(
            set(self.context.identities), set(restored.identities)
        )
        self.assertCountEqual(
            [({0, 1, 2}, 1), ({5}, 1)], self.separated_from(3, restored),
        )


if __name__ == "__main__":
    unittest.main()
