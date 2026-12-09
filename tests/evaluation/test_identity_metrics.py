"""Alinierea aparițiilor cu foaia și scorurile pe perechi."""

import unittest
from types import SimpleNamespace

from rdflib import URIRef

from evaluation.identity_metrics import (
    AlignedAppearance,
    align_appearances,
    pair_scores,
    same_group,
    shares_class,
    unambiguous,
)
from evaluation.population_metrics import evaluate_frame, same_class
import tests.evaluation.test_population_metrics as metric_fixtures


EX = "https://example.test/o#"


def appearance(name, frame_id, object_id, class_name="Ou", ambiguous=False):
    return AlignedAppearance(
        occurrence_iri=URIRef("urn:occ:" + name),
        frame_id=frame_id,
        frame=frame_id + ".jpeg",
        object_id=object_id,
        label=name,
        classes=(URIRef(EX + class_name),),
        ambiguous=ambiguous,
    )


def groups_of(*names_per_group):
    groups = []
    for names in names_per_group:
        members = []
        for name in names:
            members.append(SimpleNamespace(occurrence_iri=URIRef("urn:occ:" + name)))
        groups.append(SimpleNamespace(members=tuple(members)))
    return tuple(groups)


class IdentityMetricsTest(unittest.TestCase):
    def test_two_hands_are_ambiguous_single_egg_is_not(self):
        gold = metric_fixtures.gold
        entity = metric_fixtures.entity
        frame = evaluate_frame(
            "f1",
            (gold("m1", "Mana"), gold("m2", "Mana"), gold("ou", "Ou")),
            (
                entity("mana_a", ["Mana"]),
                entity("mana_b", ["Mana"]),
                entity("ou", ["Ou"]),
            ),
            same_class,
        )

        aligned = align_appearances((frame,), same_class)

        ambiguous = {}
        for item in aligned:
            ambiguous[item.label] = item.ambiguous
        self.assertTrue(ambiguous["mana_a"])
        self.assertTrue(ambiguous["mana_b"])
        self.assertFalse(ambiguous["ou"])
        self.assertEqual(len(unambiguous(aligned)), 1)

    def test_one_gold_with_two_candidate_entities_is_ambiguous(self):
        gold = metric_fixtures.gold
        entity = metric_fixtures.entity
        frame = evaluate_frame(
            "f1",
            (gold("m1", "Mana"),),
            (entity("mana_a", ["Mana"]), entity("mana_b", ["Mana"])),
            same_class,
        )

        aligned = align_appearances((frame,), same_class)

        self.assertEqual(len(aligned), 1)
        self.assertTrue(aligned[0].ambiguous)

    def test_pairs_count_only_across_frames(self):
        a = appearance("a", "f1", "ou1")
        d = appearance("d", "f1", "ou2")
        b = appearance("b", "f2", "ou1")
        c = appearance("c", "f2", "ou2")
        predicted = same_group(groups_of(("a", "b", "c")))

        evaluation = pair_scores((a, d, b, c), predicted)

        # (a,b) TP; (a,c) FP; (d,c) FN; (d,b) corect negativ.
        self.assertEqual(evaluation.scores.true_positives, 1)
        self.assertEqual(evaluation.scores.false_positives, 1)
        self.assertEqual(evaluation.scores.false_negatives, 1)
        kinds = []
        for error in evaluation.errors:
            kinds.append(error.kind)
        self.assertEqual(sorted(kinds), ["fn", "fp"])

    def test_ungrouped_appearances_are_never_the_same(self):
        predicted = same_group(groups_of(("a", "b")))

        self.assertFalse(
            predicted(appearance("x", "f1", "o"), appearance("y", "f2", "o"))
        )

    def test_same_class_baseline(self):
        left = appearance("a", "f1", "ou1", "Ou")
        right = appearance("b", "f2", "ou2", "Ou")
        other = appearance("c", "f2", "vas", "Vas")

        self.assertTrue(shares_class(left, right))
        self.assertFalse(shares_class(left, other))


if __name__ == "__main__":
    unittest.main()
