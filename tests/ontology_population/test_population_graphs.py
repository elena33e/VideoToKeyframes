"""Minigrafurile originale ajung în context și rămân imuabile."""

import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from rdflib import Graph, Literal, RDF, URIRef
from rdflib.compare import isomorphic

from ontology_population.population_graphs import (
    population_node_iri,
    populations_graph_iri,
    record_population_frames,
    record_population_revision,
)
from ontology_population.review import build_review_frames
from ontology_population.revision import GraphRevision
from session_context.persistence import CTX
from session_context.persistence import (
    load_session_context,
    save_session_context,
)
import tests.ontology_population.test_population_context as context_fixtures


class PopulationGraphsTest(unittest.TestCase):
    def setUp(self):
        self.fixtures = context_fixtures.PopulationContextTest(
            "test_population_state_keeps_existing_revisions"
        )
        self.fixtures.setUp()
        self.addCleanup(self.fixtures.doCleanups)

        self.context = self.fixtures.context
        self.frames = build_review_frames(
            self.fixtures.session,
            self.fixtures.report,
        )

        # Graful simulat din fixture este gol; îi dăm conținut verificabil.
        for index, frame in enumerate(self.frames):
            individual = URIRef(f"urn:test:individual-{index}")
            frame.graph.add((individual, RDF.type, URIRef("urn:test:Class")))

    def test_records_original_graphs_with_metadata(self):
        created = record_population_frames(self.context, self.frames)

        self.assertEqual(len(self.frames), created)

        index = self.context.dataset.graph(
            populations_graph_iri(self.context.session_id)
        )

        for frame in self.frames:
            node = population_node_iri(
                self.context.session_id, frame.analysis_id
            )
            original = self.context.dataset.graph(frame.graph.identifier)

            self.assertEqual(set(frame.graph), set(original))
            self.assertIn((node, RDF.type, CTX.PopulationRecord), index)
            self.assertEqual(
                Literal(frame.frame_id),
                index.value(node, CTX.frameId),
            )
            self.assertEqual(
                frame.graph.identifier,
                index.value(node, CTX.populationGraph),
            )

    def test_recording_twice_changes_nothing(self):
        record_population_frames(self.context, self.frames)
        before = set(self.context.dataset.quads((None, None, None, None)))

        self.assertEqual(
            0, record_population_frames(self.context, self.frames)
        )
        self.assertEqual(
            before,
            set(self.context.dataset.quads((None, None, None, None))),
        )

    def test_changed_original_is_rejected_without_partial_write(self):
        record_population_frames(self.context, self.frames[:1])
        before = set(self.context.dataset.quads((None, None, None, None)))

        changed = Graph(identifier=self.frames[0].graph.identifier)
        for triple in self.frames[0].graph:
            changed.add(triple)
        changed.add((
            URIRef("urn:test:extra"), RDF.type, URIRef("urn:test:Class"),
        ))
        frames = [
            self.frames[1],
            replace(self.frames[0], graph=changed),
        ]

        with self.assertRaises(ValueError):
            record_population_frames(self.context, frames)

        self.assertEqual(
            before,
            set(self.context.dataset.quads((None, None, None, None))),
        )

    def test_foreign_frame_is_rejected_without_partial_write(self):
        before = set(self.context.dataset.quads((None, None, None, None)))
        frames = [
            self.frames[0],
            replace(self.frames[1], session_id="another-session"),
        ]

        with self.assertRaises(ValueError):
            record_population_frames(self.context, frames)

        self.assertEqual(
            before,
            set(self.context.dataset.quads((None, None, None, None))),
        )

    def test_records_survive_context_save_and_reload(self):
        record_population_frames(
            self.context,
            self.frames,
            recorded_at=datetime(2026, 12, 8, tzinfo=timezone.utc),
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.trig"
            save_session_context(self.context, path)
            restored = load_session_context(path)

        index_iri = populations_graph_iri(self.context.session_id)

        self.assertTrue(isomorphic(
            self.context.dataset.graph(index_iri),
            restored.dataset.graph(index_iri),
        ))

        for frame in self.frames:
            original = restored.dataset.graph(frame.graph.identifier)
            self.assertEqual(set(frame.graph), set(original))

    def make_revision(self, frame):
        return GraphRevision(
            frame.graph,
            allowed_classes=frozenset({URIRef("urn:test:Other")}),
        )

    def test_revision_is_stored_as_net_difference(self):
        record_population_frames(self.context, self.frames)
        frame = self.frames[0]
        revision = self.make_revision(frame)
        individual = URIRef("urn:test:individual-0")
        old_type = URIRef("urn:test:Class")
        new_type = URIRef("urn:test:Other")

        self.assertTrue(revision.replace_type(individual, old_type, new_type))

        counts = record_population_revision(self.context, frame, revision)

        node = population_node_iri(self.context.session_id, frame.analysis_id)
        index = self.context.dataset.graph(
            populations_graph_iri(self.context.session_id)
        )
        added = self.context.dataset.graph(index.value(node, CTX.addedGraph))
        removed = self.context.dataset.graph(
            index.value(node, CTX.removedGraph)
        )
        original = self.context.dataset.graph(frame.graph.identifier)

        self.assertEqual((1, 1), counts)
        self.assertEqual({(individual, RDF.type, new_type)}, set(added))
        self.assertEqual({(individual, RDF.type, old_type)}, set(removed))
        self.assertIn((individual, RDF.type, old_type), original)
        self.assertEqual(
            Literal(revision.sha256), index.value(node, CTX.revisionSha256)
        )

    def test_undo_leaves_an_empty_difference(self):
        record_population_frames(self.context, self.frames)
        frame = self.frames[0]
        revision = self.make_revision(frame)

        revision.replace_type(
            URIRef("urn:test:individual-0"),
            URIRef("urn:test:Class"),
            URIRef("urn:test:Other"),
        )
        record_population_revision(self.context, frame, revision)
        revision.undo()

        self.assertEqual(
            (0, 0),
            record_population_revision(self.context, frame, revision),
        )

    def connected_frame(self):
        """Primul cadru: un individ legat în ambele sensuri de altul."""
        frame = self.frames[0]
        individual = URIRef("urn:test:individual-0")
        other = URIRef("urn:test:individual-linked")
        relation = URIRef("urn:test:related")

        frame.graph.add((other, RDF.type, URIRef("urn:test:Class")))
        frame.graph.add((individual, relation, other))
        frame.graph.add((other, relation, individual))
        return frame, individual, other, relation

    def test_individual_removal_is_stored_as_net_difference(self):
        frame, individual, other, relation = self.connected_frame()
        record_population_frames(self.context, self.frames)
        revision = self.make_revision(frame)

        self.assertTrue(revision.remove_individual(individual))

        counts = record_population_revision(self.context, frame, revision)

        node = population_node_iri(self.context.session_id, frame.analysis_id)
        index = self.context.dataset.graph(
            populations_graph_iri(self.context.session_id)
        )
        added = self.context.dataset.graph(index.value(node, CTX.addedGraph))
        removed = self.context.dataset.graph(
            index.value(node, CTX.removedGraph)
        )
        original = self.context.dataset.graph(frame.graph.identifier)

        expected_removed = {
            (individual, RDF.type, URIRef("urn:test:Class")),
            (individual, relation, other),
            (other, relation, individual),
        }
        self.assertEqual((0, 3), counts)
        self.assertEqual(set(), set(added))
        self.assertEqual(expected_removed, set(removed))
        self.assertIn((other, RDF.type, URIRef("urn:test:Class")), revision.graph)
        for triple in expected_removed:
            self.assertIn(triple, original)

    def test_undo_after_individual_removal_leaves_an_empty_difference(self):
        frame, individual, _, _ = self.connected_frame()
        record_population_frames(self.context, self.frames)
        revision = self.make_revision(frame)

        revision.remove_individual(individual)
        record_population_revision(self.context, frame, revision)
        revision.undo()

        self.assertEqual(
            (0, 0),
            record_population_revision(self.context, frame, revision),
        )

    def test_revision_requires_a_recorded_original(self):
        frame = self.frames[0]

        with self.assertRaises(ValueError):
            record_population_revision(
                self.context, frame, self.make_revision(frame)
            )

    def test_revision_survives_context_save_and_reload(self):
        record_population_frames(self.context, self.frames)
        frame = self.frames[0]
        revision = self.make_revision(frame)

        revision.replace_type(
            URIRef("urn:test:individual-0"),
            URIRef("urn:test:Class"),
            URIRef("urn:test:Other"),
        )
        record_population_revision(
            self.context,
            frame,
            revision,
            edited_at=datetime(2026, 12, 8, tzinfo=timezone.utc),
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.trig"
            save_session_context(self.context, path)
            restored = load_session_context(path)

        node = population_node_iri(self.context.session_id, frame.analysis_id)
        index = restored.dataset.graph(
            populations_graph_iri(self.context.session_id)
        )
        added = restored.dataset.graph(index.value(node, CTX.addedGraph))
        removed = restored.dataset.graph(index.value(node, CTX.removedGraph))
        rebuilt = Graph()

        for triple in restored.dataset.graph(frame.graph.identifier):
            if triple not in removed:
                rebuilt.add(triple)

        for triple in added:
            rebuilt.add(triple)

        self.assertEqual(set(revision.graph), set(rebuilt))


if __name__ == "__main__":
    unittest.main()