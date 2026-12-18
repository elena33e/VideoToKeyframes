"""Etapa la care se pierde fiecare pereche pozitivă din foaie."""

import random
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from rdflib import URIRef

from evaluation.identity_metrics import AlignedAppearance
from evaluation.matcher_diagnosis import (
    BELOW_COVERAGE,
    BELOW_SCORE,
    NO_INFORMATION,
    NOT_CANDIDATE,
    NOT_IN_ABOX,
    QUALIFIED_NOT_GROUPED,
    RECOGNIZED,
    STAGES,
    diagnose_pairs,
    positive_pairs,
    stage_counts,
)
from session_context.identity.clip_matching.grouping import (
    build_match_groups,
    qualification_failure,
)
from session_context.identity.clip_matching.matcher import (
    MatchCandidate,
    MatchOccurrence,
)
from session_context.identity.clip_matching.scoring import CandidateScore


EX = "https://example.test/diagnosis#"
ITEM = URIRef(EX + "Item")
MINIMUM_SCORE = 0.70
MINIMUM_COVERAGE = 0.50


def occurrence(name, frame_id, individual=None):
    return MatchOccurrence(
        occurrence_iri=URIRef(EX + "occ-" + name),
        individual_iri=URIRef(EX + "ind-" + (individual or name)),
        frame_id=frame_id,
        classes=(ITEM,),
    )


def aligned(item, object_id):
    return AlignedAppearance(
        occurrence_iri=item.occurrence_iri,
        frame_id=item.frame_id,
        frame=item.frame_id + ".jpeg",
        object_id=object_id,
        label=str(item.occurrence_iri).rsplit("-", 1)[-1],
        classes=item.classes,
        ambiguous=False,
    )


def link(left, right, score, coverage=1.0):
    return CandidateScore(
        candidate=MatchCandidate(left, right),
        comparisons=(),
        score=score,
        coverage=coverage,
    )


class FakeClassRelationIndex:
    """Nu declară nicio disjuncție și nicio relație între clase."""

    def __init__(self, ontology_source):
        self.ontology_source = ontology_source

    def inspect(self, left_class, right_class):
        return SimpleNamespace(
            declared_disjoint=False,
            left_to_right=None,
            right_to_left=None,
        )


class MatcherDiagnosisTest(unittest.TestCase):
    def setUp(self):
        patcher = patch(
            "session_context.identity.clip_matching.grouping."
            "ClassRelationIndex",
            FakeClassRelationIndex,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def diagnose(
        self, occurrences, scores, object_ids, status="unknown", present=None,
    ):
        groups = build_match_groups(
            scores,
            ontology_source=None,
            minimum_score=MINIMUM_SCORE,
            minimum_coverage=MINIMUM_COVERAGE,
        )
        appearances = []
        for index in range(len(occurrences)):
            appearances.append(aligned(occurrences[index], object_ids[index]))

        in_abox = occurrences
        if present is not None:
            in_abox = present

        return diagnose_pairs(
            tuple(appearances),
            in_abox,
            scores,
            groups,
            minimum_score=MINIMUM_SCORE,
            minimum_coverage=MINIMUM_COVERAGE,
            type_status=lambda left, right: status,
        )

    def by_labels(self, diagnoses):
        result = {}
        for diagnosis in diagnoses:
            result[(diagnosis.left.label, diagnosis.right.label)] = diagnosis
        return result

    def test_each_stage_after_candidate_selection(self):
        a, b, c, d, e, f, g, h = [
            occurrence(name, "frame-" + name) for name in "abcdefgh"
        ]
        scores = [
            link(a, b, 0.90),
            link(c, d, 0.50),
            link(e, f, 0.90, coverage=0.20),
            link(g, h, None, coverage=0.0),
        ]

        pairs = self.by_labels(self.diagnose(
            [a, b, c, d, e, f, g, h],
            scores,
            ["o1", "o1", "o2", "o2", "o3", "o3", "o4", "o4"],
        ))

        self.assertEqual(RECOGNIZED, pairs[("a", "b")].stage)
        self.assertEqual(BELOW_SCORE, pairs[("c", "d")].stage)
        self.assertEqual(0.50, pairs[("c", "d")].score)
        self.assertEqual(BELOW_COVERAGE, pairs[("e", "f")].stage)
        self.assertEqual(0.20, pairs[("e", "f")].coverage)
        self.assertEqual(NO_INFORMATION, pairs[("g", "h")].stage)

    def test_pair_outside_abox_or_candidate_selection(self):
        a = occurrence("a", "frame-1")
        b = occurrence("b", "frame-2")
        z = occurrence("z", "frame-3")

        pairs = self.by_labels(self.diagnose(
            [a, b, z], [], ["o", "o", "o"], status="disjoint", present=[a, b],
        ))

        self.assertEqual(NOT_CANDIDATE, pairs[("a", "b")].stage)
        self.assertEqual("disjoint", pairs[("a", "b")].detail)
        self.assertEqual(NOT_IN_ABOX, pairs[("a", "z")].stage)
        self.assertEqual(NOT_IN_ABOX, pairs[("b", "z")].stage)

    def test_two_occurrences_of_one_individual_are_reported_as_such(self):
        a = occurrence("a", "frame-1", individual="x")
        b = occurrence("b", "frame-2", individual="x")

        pairs = self.by_labels(
            self.diagnose([a, b], [], ["o", "o"], status="related")
        )

        self.assertEqual(NOT_CANDIDATE, pairs[("a", "b")].stage)
        self.assertEqual("same_individual", pairs[("a", "b")].detail)

    def test_qualified_pair_blocked_by_a_missing_third_pair(self):
        a = occurrence("a", "frame-1")
        b = occurrence("b", "frame-2")
        k = occurrence("k", "frame-3")
        scores = [link(a, b, 0.90), link(b, k, 0.80)]

        pairs = self.by_labels(
            self.diagnose([a, b, k], scores, ["o", "o", "o"])
        )

        self.assertEqual(RECOGNIZED, pairs[("a", "b")].stage)
        self.assertEqual(QUALIFIED_NOT_GROUPED, pairs[("b", "k")].stage)
        self.assertEqual(NOT_CANDIDATE, pairs[("a", "k")].stage)

    def test_only_pairs_with_the_same_object_in_different_frames(self):
        a = occurrence("a", "frame-1")
        b = occurrence("b", "frame-2")
        c = occurrence("c", "frame-1")

        self.assertEqual(
            (), positive_pairs((aligned(a, "x"), aligned(b, "y"))),
        )
        self.assertEqual(
            (), positive_pairs((aligned(a, "x"), aligned(c, "x"))),
        )
        self.assertEqual(
            1, len(positive_pairs((aligned(a, "x"), aligned(b, "x")))),
        )

    def test_counts_list_every_stage(self):
        a = occurrence("a", "frame-1")
        b = occurrence("b", "frame-2")

        counts = stage_counts(
            self.diagnose([a, b], [link(a, b, 0.90)], ["o", "o"])
        )

        self.assertEqual(set(STAGES), set(counts))
        self.assertEqual(1, counts[RECOGNIZED])
        self.assertEqual(0, counts[BELOW_SCORE])

    def test_thresholds_are_inclusive(self):
        a = occurrence("a", "frame-1")
        b = occurrence("b", "frame-2")

        def failure(score, coverage):
            return qualification_failure(
                link(a, b, score, coverage),
                minimum_score=MINIMUM_SCORE,
                minimum_coverage=MINIMUM_COVERAGE,
            )

        self.assertIsNone(failure(0.70, 0.50))
        self.assertEqual("below_score", failure(0.69, 0.50))
        self.assertEqual("below_coverage", failure(0.70, 0.49))
        self.assertEqual("no_information", failure(None, 1.0))

    def test_recognized_matches_the_groups_built_by_the_matcher(self):
        generator = random.Random(7)
        names = "abcdef"

        for trial in range(300):
            occurrences = []
            for name in names:
                occurrences.append(occurrence(name, "frame-" + name))

            scores = []
            for left_index in range(len(names)):
                for right_index in range(left_index + 1, len(names)):
                    if generator.random() >= 0.7:
                        continue
                    scores.append(link(
                        occurrences[left_index],
                        occurrences[right_index],
                        generator.choice([None, 0.3, 0.7, 0.8, 0.95]),
                        generator.choice([0.2, 0.5, 1.0]),
                    ))

            groups = build_match_groups(
                scores,
                ontology_source=None,
                minimum_score=MINIMUM_SCORE,
                minimum_coverage=MINIMUM_COVERAGE,
            )
            group_of = {}
            for index in range(len(groups)):
                for member in groups[index].members:
                    group_of[member.occurrence_iri] = index

            diagnoses = self.diagnose(
                occurrences, scores, ["o"] * len(names),
            )

            self.assertEqual(15, len(diagnoses))
            for diagnosis in diagnoses:
                left_group = group_of.get(diagnosis.left.occurrence_iri)
                right_group = group_of.get(diagnosis.right.occurrence_iri)
                same_group = left_group is not None and left_group == right_group

                with self.subTest(trial=trial, pair=diagnosis.stage):
                    self.assertEqual(
                        same_group, diagnosis.stage == RECOGNIZED,
                    )
                    if diagnosis.stage == QUALIFIED_NOT_GROUPED:
                        self.assertFalse(same_group)


if __name__ == "__main__":
    unittest.main()
