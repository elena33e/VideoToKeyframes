"""Starea populării se pregătește din cadre, revizii și contextul sesiunii."""

import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

import tests.ontology_population.test_population_sources as fixtures

from ontology.reader import read_ontology_source
from ontology_population.review import build_review_frames
from ontology_population.revision import GraphRevision
from ontology_population.session import iter_population_reports
from session_context.graph import build_session_context
from ontology_population.state import prepare_population_state

class PopulationContextTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

        ontology_path = self.folder / "ontology.ttl"
        ontology_path.write_text(fixtures.ONTOLOGY, encoding="utf-8")
        self.ontology = read_ontology_source(
            ontology_path, rdf_format="turtle"
        )

        self.base = fixtures.PopulationSourcesTest()
        self.base.setUp()
        observations = [
            self.base.observation("frame-1"),
            self.base.observation("frame-2", color="roșu"),
        ]
        result = self.base.populate(observations)

        self.session = self.base.session_document()
        self.context = build_session_context(self.session)
        self.report = {
            "ontology_source_sha256": self.ontology.source_sha256,
            "provider": "test",
            "requested_model": "test-model",
            "sources": {
                analysis_id: {
                    "frame_id": saved["frame_id"],
                    "image_path": None,
                    "image_sha256": saved["image_sha256"],
                }
                for analysis_id, saved in self.base.saved.items()
            },
            **asdict(result),
        }

    def quads(self):
        return set(self.context.dataset.quads(
            (None, None, None, None)
        ))

    def test_population_iterator_keeps_observations(self):
        self.base.client.generate.reset_mock()
        observations = set(self.context.observations)

        reports = list(iter_population_reports(
            self.session,
            ontology_source=self.ontology,
            client=self.base.client,
            provider="test",
            requested_model="test-model",
            batch_size=2,
            context=self.context,
        ))

        self.assertEqual(1, len(reports))
        self.assertEqual(1, self.base.client.generate.call_count)
        self.assertEqual(observations, set(self.context.observations))

    def prepared_population(self):
        frames = build_review_frames(self.session, self.report)
        revisions = {
            frame.analysis_id: GraphRevision(frame.graph)
            for frame in frames
        }
        state = prepare_population_state(
            frames,
            revisions,
            context=self.context,
            ontology_source=self.ontology,
        )
        return state, frames, revisions

    def test_population_state_keeps_existing_revisions(self):
        state, frames, revisions = self.prepared_population()
        entries = state.frames_for(self.context, self.ontology)

        self.assertEqual(len(frames), len(entries))

        for entry, frame in zip(entries, frames, strict=True):
            self.assertIs(frame, entry.source)
            self.assertIs(
                revisions[frame.analysis_id],
                entry.revision,
            )

    def test_population_state_rejects_stale_inputs(self):
        state, _, _ = self.prepared_population()

        cases = (
            (
                replace(self.context, source_sha256="f" * 64),
                self.ontology,
            ),
            (
                self.context,
                replace(self.ontology, closure_sha256="f" * 64),
            ),
        )

        for context, ontology in cases:
            with self.subTest(context=context, ontology=ontology):
                with self.assertRaises(ValueError):
                    state.frames_for(context, ontology)

    def test_invalid_group_preserves_previous_population_state(self):
        state, frames, revisions = self.prepared_population()
        before = state.frames_for(self.context, self.ontology)
        quads = self.quads()

        with self.assertRaises(ValueError):
            prepare_population_state(
                [
                    frames[0],
                    replace(frames[1], session_id="another-session"),
                ],
                revisions,
                context=self.context,
                ontology_source=self.ontology,
                previous=state,
            )

        self.assertEqual(
            before,
            state.frames_for(self.context, self.ontology),
        )
        self.assertEqual(quads, self.quads())


if __name__ == "__main__":
    unittest.main()