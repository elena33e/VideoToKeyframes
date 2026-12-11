"""Potrivirea obiectelor din foaie cu entitățile prezise."""

import unittest

from rdflib import URIRef

from evaluation.frame_gold import FrameGold, GoldObject
from evaluation.population_load import PredictedEntity
from evaluation.population_metrics import (
    evaluate_frame,
    evaluate_population,
    same_class,
)


EX = "https://example.test/o#"


def gold(object_id, class_name, frame_id="f1", optional=False):
    return GoldObject(
        frame_id=frame_id,
        frame=frame_id + ".jpeg",
        class_name=class_name,
        class_iri=EX + class_name,
        object_id=object_id,
        optional=optional,
        line=0,
    )


def entity(name, class_names, frame_id="f1"):
    classes = []
    for class_name in class_names:
        classes.append(URIRef(EX + class_name))
    return PredictedEntity(
        frame_id=frame_id,
        occurrence_iri=URIRef("urn:occ:" + name),
        individual_iri=URIRef("urn:ind:" + name),
        label=name,
        classes=tuple(classes),
    )


def related_with(pairs):
    """Regulă de test: clase egale sau perechi declarate înrudite."""
    def related(left, right):
        if left == right:
            return True
        return (left, right) in pairs or (right, left) in pairs
    return related


class PopulationMetricsTest(unittest.TestCase):
    def test_one_to_one_counts(self):
        result = evaluate_frame(
            "f1",
            (gold("m1", "Mana"), gold("m2", "Mana")),
            (entity("mana", ["Mana"]), entity("vas", ["Vas"])),
            same_class,
        )

        self.assertEqual(len(result.matched), 1)
        self.assertEqual(len(result.missed), 1)
        self.assertEqual(len(result.spurious), 1)

    def test_matching_is_maximum_not_greedy(self):
        result = evaluate_frame(
            "f1",
            (gold("a", "X"), gold("b", "Y")),
            (entity("p1", ["X", "Y"]), entity("p2", ["X"])),
            same_class,
        )

        self.assertEqual(len(result.matched), 2)
        self.assertEqual(result.missed, ())

    def test_optional_objects_neither_reward_nor_penalize(self):
        result = evaluate_frame(
            "f1",
            (
                gold("ou", "Ou"),
                gold("plita", "Plita", optional=True),
                gold("servet", "Servet", optional=True),
            ),
            (entity("ou", ["Ou"]), entity("plita", ["Plita"])),
            same_class,
        )

        self.assertEqual(len(result.matched), 1)
        self.assertEqual(result.missed, ())
        self.assertEqual(result.spurious, ())
        self.assertEqual(len(result.ignored), 1)

    def test_untyped_prediction_is_spurious(self):
        result = evaluate_frame(
            "f1", (gold("ou", "Ou"),), (entity("x", []),), same_class,
        )

        self.assertEqual(len(result.missed), 1)
        self.assertEqual(len(result.spurious), 1)

    def test_hierarchical_rule_accepts_related_classes(self):
        compatible = related_with({(EX + "Ou", EX + "Obiect")})
        golds = (gold("ou", "Ou"),)
        entities = (entity("obiect", ["Obiect"]),)

        strict = evaluate_frame("f1", golds, entities, same_class)
        lenient = evaluate_frame("f1", golds, entities, compatible)

        self.assertEqual(len(strict.matched), 0)
        self.assertEqual(len(lenient.matched), 1)

    def test_scores_use_only_annotated_and_populated_frames(self):
        sheet = FrameGold(
            annotated_frame_ids=("f1", "f2", "f3"),
            objects=(
                gold("ou", "Ou", "f1"),
                gold("vas", "Vas", "f1"),
                gold("ou", "Ou", "f3"),
            ),
        )
        predictions = {
            "f1": (entity("ou", ["Ou"], "f1"), entity("x", ["Ac"], "f1")),
            "f2": (entity("y", ["Ac"], "f2"),),
            "f4": (entity("z", ["Ou"], "f4"),),
        }

        evaluation = evaluate_population(sheet, predictions, same_class)

        self.assertEqual(evaluation.annotated_without_population, ("f3",))
        self.assertEqual(evaluation.scores.true_positives, 1)
        self.assertEqual(evaluation.scores.false_positives, 2)
        self.assertEqual(evaluation.scores.false_negatives, 1)
        self.assertAlmostEqual(evaluation.scores.precision, 1 / 3)
        self.assertAlmostEqual(evaluation.scores.recall, 1 / 2)


    def test_exact_matches_are_settled_before_related_ones(self):
        related = related_with({(EX + "Ou", EX + "Biologic")})
        golds = (gold("ou", "Ou"),)
        # Mâna prezisă ca „Biologic” vine prima: fără faze ar putea lua oul.
        entities = (entity("mana", ["Biologic"]), entity("ou", ["Ou"]))

        result = evaluate_frame("f1", golds, entities, (same_class, related))

        self.assertEqual(result.matched[0][1].label, "ou")
        self.assertEqual(result.spurious[0].label, "mana")

    def test_hierarchical_scores_by_hand(self):
        sets = {
            EX + "Ou": frozenset({"Ou", "Biologic", "Fizic"}),
            EX + "Biologic": frozenset({"Biologic", "Fizic"}),
            EX + "Vas": frozenset({"Vas", "Fizic"}),
        }
        related = related_with({(EX + "Ou", EX + "Biologic")})
        sheet = FrameGold(
            annotated_frame_ids=("f1",),
            objects=(gold("ou", "Ou"), gold("vas", "Vas")),
        )
        predictions = {"f1": (entity("x", ["Biologic"]), entity("y", ["Ac"]))}
        sets[EX + "Ac"] = frozenset({"Ac"})

        evaluation = evaluate_population(
            sheet, predictions, (same_class, related), ancestors=sets.get,
        )
        hierarchical = evaluation.hierarchical

        # Ou~Biologic: comune 2; prezis 2 (+1 pentru Ac); foaie 3 (+2 pentru Vas).
        self.assertEqual(hierarchical.shared, 2)
        self.assertEqual(hierarchical.predicted, 3)
        self.assertEqual(hierarchical.gold, 5)
        self.assertAlmostEqual(hierarchical.precision, 2 / 3)
        self.assertAlmostEqual(hierarchical.recall, 2 / 5)

    def test_scores_by_group_use_gold_class_for_hits_and_misses(self):
        groups = {EX + "Ou": "Obiecte", EX + "Vas": "Obiecte", EX + "Ac": "Unelte"}
        sheet = FrameGold(
            annotated_frame_ids=("f1",),
            objects=(gold("ou", "Ou"), gold("vas", "Vas")),
        )
        predictions = {"f1": (entity("ou", ["Ou"]), entity("ac", ["Ac"]))}

        evaluation = evaluate_population(
            sheet, predictions, same_class, group_of=groups.get,
        )

        self.assertEqual(evaluation.by_group["Obiecte"].true_positives, 1)
        self.assertEqual(evaluation.by_group["Obiecte"].false_negatives, 1)
        self.assertEqual(evaluation.by_group["Unelte"].false_positives, 1)

    def test_values_are_compared_on_matched_pairs_only(self):
        vopsea = GoldObject(
            frame_id="f1", frame="f1.jpeg", class_name="Vopsea",
            class_iri=EX + "Vopsea", object_id="v", optional=False, line=0,
            values=("Rosu_R", "Rosu_G"),
        )
        predicted = PredictedEntity(
            frame_id="f1",
            occurrence_iri=None,
            individual_iri=URIRef("urn:ind:v"),
            label="v",
            classes=(URIRef(EX + "Vopsea"),),
            values=(URIRef(EX + "Rosu_R"), URIRef(EX + "Galben_G")),
        )
        sheet = FrameGold(annotated_frame_ids=("f1",), objects=(vopsea,))

        evaluation = evaluate_population(sheet, {"f1": (predicted,)}, same_class)

        self.assertEqual(evaluation.values.true_positives, 1)
        self.assertEqual(evaluation.values.false_positives, 1)
        self.assertEqual(evaluation.values.false_negatives, 1)


    def test_unknown_values_are_not_scored(self):
        motif = GoldObject(
            frame_id="f1", frame="f1.jpeg", class_name="Motiv",
            class_iri=EX + "Motiv", object_id="m", optional=False, line=0,
            values=(), values_unknown=True,
        )
        predicted = PredictedEntity(
            frame_id="f1",
            occurrence_iri=None,
            individual_iri=URIRef("urn:ind:m"),
            label="m",
            classes=(URIRef(EX + "Motiv"),),
            values=(URIRef(EX + "calea_vietii"),),
        )
        sheet = FrameGold(annotated_frame_ids=("f1",), objects=(motif,))

        evaluation = evaluate_population(sheet, {"f1": (predicted,)}, same_class)

        self.assertEqual(evaluation.values.false_positives, 0)
        self.assertEqual(evaluation.values.true_positives, 0)


if __name__ == "__main__":
    unittest.main()
