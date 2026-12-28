"""Alinierea aparițiilor cu foaia și scorurile pe perechi."""

import unittest
from itertools import permutations, product
from types import SimpleNamespace

from rdflib import URIRef

from evaluation.identity_metrics import (
    AlignedAppearance,
    align_appearances,
    group_scores,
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

    def test_unambiguous_scores_do_not_depend_on_annotation_order(self):
        gold = metric_fixtures.gold
        entity = metric_fixtures.entity
        predicted = same_group(groups_of(
            ("ou_f1", "ou_f2"),
            ("mana1_f1", "mana1_f2"),
            ("mana2_f1", "mana2_f2"),
        ))

        def golds(frame_id):
            return (
                gold("mana_a", "Mana", frame_id=frame_id),
                gold("mana_b", "Mana", frame_id=frame_id),
                gold("ou", "Ou", frame_id=frame_id),
            )

        def entities(frame_id):
            return (
                entity("mana1_" + frame_id, ["Mana"], frame_id=frame_id),
                entity("mana2_" + frame_id, ["Mana"], frame_id=frame_id),
                entity("ou_" + frame_id, ["Ou"], frame_id=frame_id),
            )

        outcomes = set()
        for gold_f1, gold_f2, entities_f1, entities_f2 in product(
            permutations(golds("f1")),
            permutations(golds("f2")),
            permutations(entities("f1")),
            permutations(entities("f2")),
        ):
            frames = (
                evaluate_frame("f1", gold_f1, entities_f1, same_class),
                evaluate_frame("f2", gold_f2, entities_f2, same_class),
            )
            aligned = align_appearances(frames, same_class)
            clear = unambiguous(aligned)
            scores = pair_scores(clear, predicted).scores

            clear_labels = []
            ambiguous_labels = []
            for item in aligned:
                if item.ambiguous:
                    ambiguous_labels.append(item.label)
                else:
                    clear_labels.append(item.label)

            outcomes.add((
                scores.true_positives,
                scores.false_positives,
                scores.false_negatives,
                tuple(sorted(clear_labels)),
                tuple(sorted(ambiguous_labels)),
            ))

        # Același rezultat în toate cele 1296 de ordini: oul e singura
        # apariție neambiguă, iar cele patru mâini rămân ambigue.
        self.assertEqual(
            {(
                1, 0, 0,
                ("ou_f1", "ou_f2"),
                ("mana1_f1", "mana1_f2", "mana2_f1", "mana2_f2"),
            )},
            outcomes,
        )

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

    def test_group_views_recognized_and_mixed(self):
        a1 = appearance("a1", "f1", "o1")
        a2 = appearance("a2", "f2", "o1")
        b1 = appearance("b1", "f1", "o2")
        b2 = appearance("b2", "f2", "o2")
        c1 = appearance("c1", "f3", "o3")
        groups = groups_of(("a1", "a2"), ("b1", "b2", "c1"))

        evaluation = group_scores((a1, a2, b1, b2, c1), groups)

        # Entități cu cel puțin două apariții: o1, o2 (o3 are una singură).
        self.assertEqual(evaluation.entities, 2)
        self.assertEqual(evaluation.groups, 2)
        self.assertEqual(evaluation.recognized, 1)
        self.assertEqual(evaluation.uniform, 1)
        self.assertEqual(evaluation.recognized_scores.precision, 0.5)
        self.assertEqual(evaluation.recognized_scores.recall, 0.5)
        self.assertEqual(evaluation.uniform_precision, 0.5)
        self.assertEqual(len(evaluation.mixed_groups), 1)
        labels = []
        for member in evaluation.mixed_groups[0]:
            labels.append(member.label)
        self.assertEqual(labels, ["b1", "b2", "c1"])

    def test_partial_group_is_uniform_but_not_recognized(self):
        a1 = appearance("a1", "f1", "o1")
        a2 = appearance("a2", "f2", "o1")
        a3 = appearance("a3", "f3", "o1")

        evaluation = group_scores((a1, a2, a3), groups_of(("a1", "a2")))

        self.assertEqual(evaluation.entities, 1)
        self.assertEqual(evaluation.uniform, 1)
        self.assertEqual(evaluation.recognized, 0)
        self.assertEqual(evaluation.recognized_scores.false_negatives, 1)
        self.assertEqual(evaluation.uniform_precision, 1.0)

    def test_groups_are_restricted_to_the_given_appearances(self):
        a1 = appearance("a1", "f1", "o1")
        a2 = appearance("a2", "f2", "o1")
        groups = groups_of(("a1", "a2", "spurious"), ("a1x", "spurious2"))

        evaluation = group_scores((a1, a2), groups)

        # Prima grupă rămâne cu a1, a2 și e recunoscută; a doua nu mai are
        # două apariții primite și nu se numără.
        self.assertEqual(evaluation.groups, 1)
        self.assertEqual(evaluation.recognized, 1)

    def test_objects_with_one_appearance_are_not_entities(self):
        a1 = appearance("a1", "f1", "o1")
        c1 = appearance("c1", "f2", "o3")

        evaluation = group_scores((a1, c1), ())

        self.assertEqual(evaluation.entities, 0)
        self.assertEqual(evaluation.groups, 0)
        self.assertIsNone(evaluation.recognized_scores.precision)
        self.assertIsNone(evaluation.recognized_scores.recall)
        self.assertIsNone(evaluation.uniform_precision)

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
