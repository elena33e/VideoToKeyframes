"""Gruparea cere ca fiecare pereche dintre membri să treacă pragurile."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from rdflib import URIRef

from session_context.identity.clip_matching.grouping import build_match_groups
from session_context.identity.clip_matching.matcher import (
    MatchCandidate,
    MatchOccurrence,
)
from session_context.identity.clip_matching.scoring import CandidateScore


EX = "https://example.test/grouping#"
ITEM = URIRef(EX + "Item")


def occurrence(name, frame_id):
    return MatchOccurrence(
        occurrence_iri=URIRef(EX + "occ-" + name),
        individual_iri=URIRef(EX + "ind-" + name),
        frame_id=frame_id,
        classes=(ITEM,),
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


class ClipGroupingTest(unittest.TestCase):
    def setUp(self):
        patcher = patch(
            "session_context.identity.clip_matching.grouping."
            "ClassRelationIndex",
            FakeClassRelationIndex,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.a = occurrence("a", "frame-1")
        self.b = occurrence("b", "frame-2")
        self.c = occurrence("c", "frame-3")

    def group(self, scores):
        return build_match_groups(
            scores,
            ontology_source=None,
            minimum_score=0.70,
            minimum_coverage=0.50,
        )

    def member_iris(self, groups):
        result = []
        for group in groups:
            iris = []
            for member in group.members:
                iris.append(member.occurrence_iri)
            result.append(tuple(iris))
        return result

    def test_chain_through_weak_pair_is_not_merged(self):
        scores = [
            link(self.a, self.b, 0.80),
            link(self.b, self.c, 0.75),
            link(self.a, self.c, 0.50),
        ]

        groups = self.group(scores)

        self.assertEqual(
            [(self.a.occurrence_iri, self.b.occurrence_iri)],
            self.member_iris(groups),
        )

    def test_pair_that_was_never_scored_blocks_the_merge(self):
        scores = [
            link(self.a, self.b, 0.80),
            link(self.b, self.c, 0.75),
        ]

        groups = self.group(scores)

        self.assertEqual(
            [(self.a.occurrence_iri, self.b.occurrence_iri)],
            self.member_iris(groups),
        )

    def test_pair_without_a_score_blocks_the_merge(self):
        scores = [
            link(self.a, self.b, 0.80),
            link(self.b, self.c, 0.75),
            link(self.a, self.c, None),
        ]

        groups = self.group(scores)

        self.assertEqual(
            [(self.a.occurrence_iri, self.b.occurrence_iri)],
            self.member_iris(groups),
        )

    def test_pair_with_low_coverage_blocks_the_merge(self):
        scores = [
            link(self.a, self.b, 0.80),
            link(self.b, self.c, 0.75),
            link(self.a, self.c, 0.90, coverage=0.20),
        ]

        groups = self.group(scores)

        self.assertEqual(
            [(self.a.occurrence_iri, self.b.occurrence_iri)],
            self.member_iris(groups),
        )

    def test_group_forms_when_every_pair_passes(self):
        scores = [
            link(self.a, self.b, 0.80),
            link(self.b, self.c, 0.75),
            link(self.a, self.c, 0.72),
        ]

        groups = self.group(scores)

        self.assertEqual(
            [(
                self.a.occurrence_iri,
                self.b.occurrence_iri,
                self.c.occurrence_iri,
            )],
            self.member_iris(groups),
        )
        self.assertEqual(2, len(groups[0].links))


if __name__ == "__main__":
    unittest.main()
