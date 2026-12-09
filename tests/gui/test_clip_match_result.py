"""Afișarea grupurilor de clip nu necesită fereastră Tkinter."""

import unittest
from types import SimpleNamespace

from rdflib import Graph, Literal, RDF, RDFS, URIRef

from gui.ontology.clip_match_result import (
    clip_group_rows,
    format_clip_group,
    group_minimums,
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
        self.assertIn("[cadrul 1]", values[0])
        self.assertIn("[cadrul 2]", values[0])
        self.assertEqual(values[1], "1.00")
        self.assertEqual(values[2], "0.67")

    def test_detail_names_every_slot_and_its_state(self):
        group, left, right = make_group()
        context = make_context([left, right])

        text = format_clip_group(group, context)

        self.assertIn("tip: Ou_incondeiat | Ou_incondeiat · se potrivește", text)
        self.assertIn("P43_has_dimension: — | Lucios · lipsă la una", text)
        self.assertIn("nu este o decizie", text)


if __name__ == "__main__":
    unittest.main()
