"""Selecția este produsă și verificată în același apel cu mini-grafurile."""

import json
import tempfile
import unittest
from dataclasses import replace, asdict
from pathlib import Path

import tests.ontology_population.test_population_sources as fixtures
from ontology_population.review import build_review_frames
from ontology_population.revision import GraphRevision
from ontology_population.service import PopulationError
from ontology_population.storage import save_review_report


class PopulationSelectionTest(unittest.TestCase):
    def setUp(self):
        self.base = fixtures.PopulationSourcesTest()
        self.base.setUp()

    def alter_response(self, change):
        def respond(**request):
            response = self.base.respond(**request)
            document = json.loads(response.text)
            change(document)
            return replace(
                response,
                text=json.dumps(document),
            )

        self.base.client.generate.side_effect = respond

    def test_context_is_used_in_one_request(self):
        observation = self.base.observation("frame-1")

        result = self.base.populate([observation])

        self.assertEqual(
            1,
            self.base.client.generate.call_count,
        )
        self.assertIn(
            "session_context",
            self.base.requests[0],
        )
        self.assertEqual(
            "population-sources-test",
            result.context_provenance["session_id"],
        )

    def test_response_with_identity_analysis_is_rejected(self):
        observation = self.base.observation("frame-1")

        def add_identity_analysis(document):
            document["identity_analysis"] = {
                "status": "proposal",
                "appearances": [],
            }

        self.alter_response(add_identity_analysis)

        with self.assertRaises(PopulationError):
            self.base.populate([observation])

        self.assertEqual(
            1, self.base.client.generate.call_count
        )

    def test_response_without_characteristic_selection_is_accepted(self):
        observation = self.base.observation("frame-1")

        def drop_selection(document):
            document.pop("characteristic_selection")

        self.alter_response(drop_selection)

        result = self.base.populate([observation])

        self.assertIn(observation.analysis_id, result.graphs)

    def test_foreign_characteristic_reference_is_rejected_before_request(self):
        first = self.base.observation("frame-1")
        second = self.base.observation("frame-2")

        invalid = replace(
            first,
            characteristic_iris_by_source_id={
                "e1": (
                    second.characteristic_iris_by_source_id["e1"][0],
                    first.characteristic_iris_by_source_id["e1"][1],
                ),
            },
        )

        with self.assertRaises(PopulationError):
            self.base.populate([invalid])

        self.base.client.generate.assert_not_called()

    def test_legacy_selection_in_report_is_ignored_and_not_saved(self):
        observation = self.base.observation("frame-1")
        result = self.base.populate([observation])
        session = self.base.session_document()
        saved = self.base.saved[observation.analysis_id]

        report = {
            "ontology_source_sha256": "0" * 64,
            "provider": "test",
            "requested_model": "test-model",
            "sources": {
                observation.analysis_id: {
                    "frame_id": saved["frame_id"],
                    "image_path": None,
                    "image_sha256": saved["image_sha256"],
                },
            },
            **asdict(result),
        }
        report["graphs"][observation.analysis_id][
            "characteristic_selection"
        ] = {"status": "proposal", "appearances": []}

        frames = build_review_frames(session, report)
        self.assertEqual(1, len(frames))

        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "review.json"

            save_review_report(
                destination,
                frames,
                {
                    frame.analysis_id: GraphRevision(frame.graph)
                    for frame in frames
                },
            )

            restored = json.loads(
                destination.read_text(encoding="utf-8")
            )

        candidate = restored["graphs"][observation.analysis_id]
        self.assertNotIn("characteristic_selection", candidate)
        self.assertNotIn("identity_analysis", candidate)


if __name__ == "__main__":
    unittest.main()