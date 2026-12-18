"""Raportul: secțiunile JSON și pagina HTML."""

import unittest

from evaluation.frame_gold import FrameGold
from evaluation.identity_metrics import group_scores, pair_scores, shares_class
from evaluation.matcher_diagnosis import (
    NOT_CANDIDATE,
    RECOGNIZED,
    STAGES,
    PairDiagnosis,
)
from evaluation.population_metrics import evaluate_population, same_class
from evaluation.report import (
    build_report,
    diagnosis_section,
    identity_section,
    population_section,
    render_report_html,
)
import tests.evaluation.test_identity_metrics as identity_fixtures
import tests.evaluation.test_population_metrics as metric_fixtures


def sample_gold():
    gold = metric_fixtures.gold
    return FrameGold(
        annotated_frame_ids=("f1", "f2"),
        objects=(
            gold("ou", "Ou", "f1"),
            gold("vas", "Vas", "f1"),
            gold("ou", "Ou", "f2"),
        ),
        frame_names={"f1": "perfect.jpeg", "f2": "cu_erori.jpeg"},
        image_paths={"f1": "C:\\cadre\\perfect.jpeg"},
    )


def sample_predictions():
    entity = metric_fixtures.entity
    return {
        "f1": (entity("ou", ["Ou"], "f1"), entity("vas", ["Vas"], "f1")),
        "f2": (entity("<b>x</b>", ["Ac"], "f2"),),
    }


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.gold = sample_gold()
        self.evaluation = evaluate_population(
            self.gold, sample_predictions(), same_class,
        )

    def report(self):
        a = identity_fixtures.appearance("a", "f1", "ou1")
        b = identity_fixtures.appearance("b", "f2", "ou1")
        identity = identity_section(
            {"matcher_all": pair_scores((a, b), shares_class)},
            (a, b),
            1,
            {"minimum_score": 0.7},
        )
        return build_report(
            session_id="s1",
            created_at="2026-12-09T12:00:00+00:00",
            git_commit=None,
            inputs={"sheet": {"path": "adnotare.csv", "sha256": "abc"}},
            gold=self.gold,
            population={"original_strict": self.evaluation},
            identity=identity,
        )

    def test_population_section_counts_by_class(self):
        section = population_section(self.evaluation, self.gold)

        self.assertEqual(section["scores"]["tp"], 2)
        self.assertEqual(section["scores"]["fp"], 1)
        self.assertEqual(section["scores"]["fn"], 1)
        self.assertEqual(section["by_gold_class"]["Ou"], {"found": 1, "missed": 1})
        self.assertEqual(section["spurious_by_predicted_class"], {"Ac": 1})
        self.assertEqual(section["frames"][0]["frame"], "perfect.jpeg")

    def test_html_escapes_text_and_puts_frames_with_errors_first(self):
        page = render_report_html(self.report())

        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", page)
        self.assertNotIn("<b>x</b>", page)
        self.assertIn("0.667", page)
        self.assertLess(page.index("cu_erori.jpeg"), page.index("perfect.jpeg"))
        self.assertIn("file:///C:/cadre/perfect.jpeg", page)

    def group_views(self):
        a1 = identity_fixtures.appearance("a1", "f1", "ou1")
        a2 = identity_fixtures.appearance("a2", "f2", "ou1")
        b1 = identity_fixtures.appearance("b1", "f1", "ou2")
        b2 = identity_fixtures.appearance("b2", "f2", "ou3")
        groups = identity_fixtures.groups_of(("a1", "a2"), ("b1", "b2"))
        aligned = (a1, a2, b1, b2)
        return aligned, {"groups_all": group_scores(aligned, groups)}

    def test_identity_section_has_group_views(self):
        aligned, views = self.group_views()

        identity = identity_section({}, aligned, 2, {}, views)

        section = identity["groups"]["groups_all"]
        self.assertEqual(section["entities"], 1)
        self.assertEqual(section["groups"], 2)
        self.assertEqual(section["recognized"], 1)
        self.assertEqual(section["uniform"], 1)
        self.assertEqual(section["uniform_precision"], 0.5)
        self.assertEqual(section["recognized_scores"]["precision"], 0.5)
        self.assertEqual(section["recognized_scores"]["recall"], 1.0)
        self.assertEqual(len(section["mixed_groups"]), 1)
        self.assertEqual(len(section["mixed_groups"][0]), 2)

    def test_identity_section_without_group_views_has_empty_groups(self):
        a = identity_fixtures.appearance("a", "f1", "ou1")

        identity = identity_section({}, (a,), 0, {})

        self.assertEqual(identity["groups"], {})

    def test_html_shows_group_views(self):
        aligned, views = self.group_views()
        identity = identity_section({}, aligned, 2, {}, views)
        report = build_report(
            session_id="s1",
            created_at="2026-12-10T12:00:00+00:00",
            git_commit=None,
            inputs={},
            gold=self.gold,
            population={"original_strict": self.evaluation},
            identity=identity,
        )

        page = render_report_html(report)

        self.assertIn("Vederea pe grupuri", page)
        self.assertIn("Grupuri amestecate", page)

    def test_report_is_json_serializable(self):
        import json

        text = json.dumps(self.report(), ensure_ascii=False)

        self.assertIn("\"session_id\": \"s1\"", text)


class DiagnosisSectionTest(unittest.TestCase):
    def diagnoses(self):
        make = identity_fixtures.appearance
        recognized = PairDiagnosis(
            make("a", "f1", "ou1", "Ou_incondeiat"),
            make("b", "f2", "ou1", "Ou"),
            RECOGNIZED, None, 0.9, 1.0,
        )
        lost = PairDiagnosis(
            make("c", "f1", "ou2", "Ou"),
            make("d", "f2", "ou2", "Ou_incondeiat"),
            NOT_CANDIDATE, "unknown", None, None,
        )
        return (recognized, lost)

    def test_counts_every_stage_and_the_excluded_pairs(self):
        section = diagnosis_section(self.diagnoses(), 3)

        self.assertEqual(section["pairs_total"], 2)
        self.assertEqual(section["excluded_pairs"], 3)
        self.assertEqual(set(section["stages"]), set(STAGES))
        self.assertEqual(section["stages"][RECOGNIZED], 1)
        self.assertEqual(section["stages"][NOT_CANDIDATE], 1)

    def test_class_pair_does_not_depend_on_the_order_of_the_appearances(self):
        section = diagnosis_section(self.diagnoses(), 0)

        self.assertEqual(list(section["by_class_pair"]), ["Ou | Ou_incondeiat"])
        counts = section["by_class_pair"]["Ou | Ou_incondeiat"]
        self.assertEqual(counts[RECOGNIZED], 1)
        self.assertEqual(counts[NOT_CANDIDATE], 1)

    def test_pairs_follow_the_order_of_the_stages(self):
        section = diagnosis_section(self.diagnoses(), 0)

        stages = []
        for entry in section["pairs"]:
            stages.append(entry["stage"])
        self.assertEqual(stages, [NOT_CANDIDATE, RECOGNIZED])
        self.assertEqual(section["pairs"][0]["detail"], "unknown")
        self.assertIsNone(section["pairs"][0]["score"])
        self.assertEqual(section["pairs"][1]["score"], 0.9)

    def test_empty_diagnosis_is_valid_and_serializable(self):
        import json

        section = diagnosis_section((), 0)

        self.assertEqual(section["pairs"], [])
        self.assertEqual(section["by_class_pair"], {})
        self.assertEqual(section["stages"][RECOGNIZED], 0)
        json.dumps(section, ensure_ascii=False)

    def test_section_fits_in_the_report_as_json(self):
        import json

        section = diagnosis_section(self.diagnoses(), 0)

        text = json.dumps(section, ensure_ascii=False)

        self.assertIn("\"stage\": \"recognized\"", text)


if __name__ == "__main__":
    unittest.main()
