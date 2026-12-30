"""Citirea populărilor originale și revizuite din context."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from rdflib import Graph, Literal, RDF, RDFS, URIRef

from evaluation.population_load import (
    OBS,
    _label_of,
    frame_ids_by_image,
    population_records,
    predicted_entities,
    predicted_individuals,

)
from ontology_population.population_graphs import (
    population_node_iri,
    populations_graph_iri,
    record_population_frames,
)
from ontology_population.review import build_review_frames
from session_context.persistence import CTX
from session_context.persistence import (
    load_session_context,
    save_session_context,
)
import tests.ontology_population.test_population_context as context_fixtures


EGG = URIRef("urn:test:Ou")
VESSEL = URIRef("urn:test:Vas")


class PopulationLoadTest(unittest.TestCase):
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
        self.frame = self.frames[0]

        source_ids = sorted(self.frame.entity_iris_by_source_id)
        self.assertTrue(source_ids, "Fixture-ul trebuie să aibă apariții.")
        self.individual = URIRef(
            self.frame.entity_iris_by_source_id[source_ids[0]]
        )
        self.frame.graph.add((self.individual, RDF.type, EGG))
        self.frame.graph.add((self.individual, RDFS.label, Literal("Ou_01")))

        record_population_frames(self.context, self.frames)

    def index(self, context=None):
        if context is None:
            context = self.context
        return context.dataset.graph(populations_graph_iri(context.session_id))

    def record_for(self, records):
        for record in records:
            if record.frame_id == self.frame.frame_id:
                return record
        self.fail("Cadrul nu a fost găsit.")

    def revise(self, removed, added):
        node = population_node_iri(
            self.context.session_id, self.frame.analysis_id,
        )
        added_iri = URIRef(str(node) + "/added")
        removed_iri = URIRef(str(node) + "/removed")
        self.context.dataset.graph(added_iri).add(added)
        self.context.dataset.graph(removed_iri).add(removed)
        self.index().set((node, CTX.addedGraph, added_iri))
        self.index().set((node, CTX.removedGraph, removed_iri))

    def test_without_edits_revised_equals_original(self):
        records = population_records(self.context)
        record = self.record_for(records)

        self.assertEqual(len(records), len(self.frames))
        self.assertEqual(set(record.original), set(record.revised))

        entities = predicted_entities(self.context, record, record.original)

        self.assertEqual(len(entities), 1)
        self.assertEqual(entities[0].individual_iri, self.individual)
        self.assertEqual(entities[0].classes, (EGG,))
        self.assertEqual(entities[0].label, "Ou_01")

    def test_revision_changes_only_the_revised_graph(self):
        self.revise(
            removed=(self.individual, RDF.type, EGG),
            added=(self.individual, RDF.type, VESSEL),
        )
        record = self.record_for(population_records(self.context))

        original = predicted_entities(self.context, record, record.original)
        revised = predicted_entities(self.context, record, record.revised)

        self.assertEqual(original[0].classes, (EGG,))
        self.assertEqual(revised[0].classes, (VESSEL,))
        self.assertIn(
            (self.individual, RDF.type, EGG),
            self.context.dataset.graph(self.frame.graph.identifier),
        )

    def test_records_survive_save_and_reload(self):
        self.revise(
            removed=(self.individual, RDF.type, EGG),
            added=(self.individual, RDF.type, VESSEL),
        )

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "context.trig"
            save_session_context(self.context, path)
            loaded = load_session_context(path)

        record = self.record_for(population_records(loaded))
        revised = predicted_entities(loaded, record, record.revised)

        self.assertEqual(revised[0].classes, (VESSEL,))

    def test_frame_populated_twice_is_rejected(self):
        node = URIRef("urn:test:second-population")
        index = self.index()
        index.add((node, RDF.type, CTX.PopulationRecord))
        index.add((node, CTX.frameId, Literal(self.frame.frame_id)))
        index.add((node, CTX.analysisId, Literal("alta-analiza")))
        index.add((node, CTX.populationGraph, self.frame.graph.identifier))

        with self.assertRaises(ValueError):
            population_records(self.context)

    def test_individuals_include_unbound_events_and_their_values(self):
        graph_iri = self.frame.graph.identifier
        event = URIRef(str(graph_iri) + ":instance:scufundare-01")
        ontology_value = URIRef("urn:test:Galben")
        graph = self.context.dataset.graph(graph_iri)
        graph.add((event, RDF.type, URIRef("urn:test:Scufundare")))
        graph.add((event, URIRef("urn:test:foloseste"), self.individual))
        graph.add((self.individual, URIRef("urn:test:are"), ontology_value))
        graph.add((ontology_value, RDF.type, URIRef("urn:test:Culoare")))

        record = self.record_for(population_records(self.context))
        ontology_classes = {ontology_value: (URIRef("urn:test:Culoare"),)}
        found = predicted_individuals(
            self.context, record, record.original, ontology_classes.get,
        )

        by_iri = {}
        for item in found:
            by_iri[item.individual_iri] = item
        self.assertIn(event, by_iri)
        self.assertIsNone(by_iri[event].occurrence_iri)
        self.assertIsNotNone(by_iri[self.individual].occurrence_iri)
        self.assertEqual(by_iri[self.individual].values, (ontology_value,))
        # Un tip repetat de model nu este o descriere a valorii.
        self.assertNotIn(ontology_value, by_iri)

    def test_described_ontology_individual_is_a_prediction(self):
        symbol = URIRef("urn:test:Simbol_lant")
        symbol_class = URIRef("urn:test:Simbol")
        graph = self.context.dataset.graph(self.frame.graph.identifier)
        graph.add((symbol, RDFS.comment, Literal("Apare în antet.")))

        record = self.record_for(population_records(self.context))
        found = predicted_individuals(
            self.context, record, record.original,
            {symbol: (symbol_class,)}.get,
        )

        by_iri = {}
        for item in found:
            by_iri[item.individual_iri] = item
        self.assertEqual(by_iri[symbol].classes, (symbol_class,))
        self.assertEqual(by_iri[symbol].values, (symbol,))
        self.assertIsNone(by_iri[symbol].occurrence_iri)

    def test_label_uses_rdfs_label_or_falls_back_to_local_name(self):
        graph = Graph()
        individual = URIRef("https://example.test/o#Ou_02")

        self.assertEqual(_label_of(graph, individual), "Ou_02")

        graph.add((individual, RDFS.label, Literal("Oul A")))
        self.assertEqual(_label_of(graph, individual), "Oul A")


def observations_with(pairs):
    """Context minim: doar graful de observații, cu (frame_id, amprentă)."""
    graph = Graph()
    for index in range(len(pairs)):
        frame_id, digest = pairs[index]
        node = URIRef(f"urn:test:observation-{index}")
        graph.add((node, OBS.frameId, Literal(frame_id)))
        graph.add((node, OBS.imageSha256, Literal(digest)))
    return SimpleNamespace(observations=graph)


class FrameImageIndexTest(unittest.TestCase):
    def test_frames_are_indexed_by_image_digest(self):
        context = observations_with((("image_a", "sha-a"), ("image_b", "sha-b")))

        mapping = frame_ids_by_image(context)

        self.assertEqual(mapping, {"sha-a": "image_a", "sha-b": "image_b"})

    def test_redescribed_frame_keeps_one_entry(self):
        context = observations_with((("image_a", "sha-a"), ("image_a", "sha-a")))

        self.assertEqual(frame_ids_by_image(context), {"sha-a": "image_a"})

    def test_same_image_in_two_frames_is_rejected(self):
        context = observations_with((("image_a", "sha-a"), ("image_b", "sha-a")))

        with self.assertRaises(ValueError):
            frame_ids_by_image(context)


if __name__ == "__main__":
    unittest.main()
