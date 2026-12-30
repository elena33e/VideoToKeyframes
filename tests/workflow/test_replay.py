"""Redarea unei rulări salvate reface descrierile și grafurile, fără LLM."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from rdflib import URIRef

from interpretation.contracts import VLMError, VLMImage, VLMRequest
from interpretation.observations import BatchResponse, FrameObservation
from ontology.reader import read_ontology_source
from ontology_population.population_graphs import record_population_frames
from ontology_population.review import build_review_frames
from ontology_population.session import iter_population_reports
from ontology_population.strategies.base import (
    GenerationError,
    GenerationResponse,
)
from session_context.graph import build_session_context
from workflow.replay import (
    RecordedRun,
    ReplayDescriptionStrategy,
    ReplayPopulationClient,
)


ONTOLOGY = """
@prefix ex: <https://example.test/replay#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .

ex:Item a owl:Class .
ex:touches a owl:ObjectProperty .
"""
ITEM = "https://example.test/replay#Item"
TOUCHES = "https://example.test/replay#touches"

FIRST_IMAGE = b"prima imagine"
SECOND_IMAGE = b"a doua imagine"


def entity(source_id, colors):
    characteristics = []
    for color in colors:
        characteristics.append(
            {"name": "culoare", "value": color, "uncertain": False}
        )
    return {
        "id": source_id,
        "name": "obiect " + source_id,
        "characteristics": characteristics,
        "location": "centru",
        "visibility": "clear",
        "uncertain": False,
    }


def make_observation(description):
    """Conține tot ce poate pierde ordinea la trecerea prin RDF."""
    return {
        "description": description,
        "entities": [
            entity("e2", ["roșu"]),
            entity("e10", []),
            entity("e1", ["verde", "alb"]),
        ],
        "relations": [
            {
                "subject_id": "e2",
                "predicate": "atinge",
                "object_id": "e1",
                "uncertain": True,
            },
            {
                "subject_id": "e1",
                "predicate": "susține",
                "object_id": "e10",
                "uncertain": False,
            },
        ],
        "actions": [
            {
                "description": "Obiectele se ating.",
                "entity_ids": ["e2", "e1"],
                "uncertain": False,
            },
        ],
        "visible_text": ["Zet", "Alfa"],
        "uncertainties": [],
    }


def make_session(images):
    """Sesiune descrisă; analysis_id este nou la fiecare apel."""
    frames = []
    for index, image in enumerate(images, start=1):
        saved = FrameObservation.model_validate({
            "schema_version": "1.2",
            "frame_id": f"frame-{index}",
            "scene_index": None,
            "image_sha256": hashlib.sha256(image).hexdigest(),
            "created_at": "2026-01-01T00:00:00+00:00",
            "prompt_version": "test",
            "requested_model": "test",
            "resolved_model": "test",
            "provider": "test",
            "api_request_id": None,
            "elapsed_seconds": 0.0,
            "parameters": {},
            "usage": {},
            "observation": make_observation(image.decode("utf-8")),
        })
        frames.append({
            "frame_id": saved.frame_id,
            "selected": True,
            "description_status": "completed",
            "observation": saved.to_jsonld(),
        })
    return {
        "session_id": "replay-test",
        "imported_frames": [],
        "frames": frames,
    }


class FakePopulationClient:
    """Creează câte un individ pe obiect și o relație între primele două."""

    def generate(self, *, system_prompt, ontology_turtle, user_prompt):
        graphs = []
        for entry in json.loads(user_prompt)["observations"]:
            individuals = entry["entity_iris_by_source_id"]
            nodes = []
            for source_id in individuals:
                nodes.append({"@id": individuals[source_id], "@type": ITEM})
            nodes.append({
                "@id": individuals["e2"],
                TOUCHES: {"@id": individuals["e1"]},
            })
            graphs.append({"@id": entry["graph_iri"], "@graph": nodes})

        return GenerationResponse(
            text=json.dumps({"graphs": {"@graph": graphs}}),
            message_id="test",
            model="test",
            usage={},
        )


def triples_without_graph_iri(graph):
    """Tripletele, cu IRI-ul grafului (nou la fiecare rulare) înlocuit."""
    prefix = str(graph.identifier)
    result = set()
    for triple in graph:
        terms = []
        for term in triple:
            if isinstance(term, URIRef):
                term = str(term).replace(prefix, "graf")
            terms.append(term)
        result.add(tuple(terms))
    return result


class ReplayTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        ontology_path = Path(temporary.name) / "ontology.ttl"
        ontology_path.write_text(ONTOLOGY, encoding="utf-8")
        self.ontology = read_ontology_source(
            ontology_path, rdf_format="turtle",
        )

    def populate(self, session, client):
        frames = []
        for report in iter_population_reports(
            session,
            ontology_source=self.ontology,
            client=client,
            provider="test",
            requested_model="test",
        ):
            frames.extend(build_review_frames(session, report))
        return frames

    def request(self, image):
        return VLMRequest(
            system_prompt="sistem",
            user_prompt="cerere",
            images=(VLMImage("cadru-nou", "image/png", image),),
            response_schema={"type": "object"},
            max_output_tokens=100,
        )

    def test_descriptions_are_replayed_by_image(self):
        context = build_session_context(
            make_session([FIRST_IMAGE, SECOND_IMAGE])
        )
        strategy = ReplayDescriptionStrategy(RecordedRun(context))

        response = strategy.generate(self.request(SECOND_IMAGE))

        batch = BatchResponse.model_validate_json(response.content)
        self.assertEqual(batch.frames[0].frame_id, "cadru-nou")
        self.assertEqual(response.provider, "redare")

        actual = batch.frames[0].observation.model_dump()
        expected = make_observation("a doua imagine")
        # RDF nu păstrează ordinea acestor liste; restul trebuie să fie egal.
        expected["entities"].sort(key=lambda item: int(item["id"][1:]))
        expected["actions"][0]["entity_ids"].sort()
        expected["visible_text"].sort()
        self.assertEqual(actual, expected)

        with self.assertRaises(VLMError):
            strategy.generate(self.request(b"imagine necunoscuta"))

    def test_populated_graphs_are_replayed_by_observation(self):
        recorded_session = make_session([FIRST_IMAGE])
        recorded_frames = self.populate(
            recorded_session, FakePopulationClient(),
        )
        context = build_session_context(recorded_session)
        record_population_frames(context, recorded_frames)
        client = ReplayPopulationClient(RecordedRun(context))

        replayed_frames = self.populate(make_session([FIRST_IMAGE]), client)

        self.assertEqual(len(replayed_frames), 1)
        recorded = recorded_frames[0].graph
        replayed = replayed_frames[0].graph
        self.assertNotEqual(recorded.identifier, replayed.identifier)
        self.assertGreater(len(recorded), 0)
        self.assertEqual(
            triples_without_graph_iri(recorded),
            triples_without_graph_iri(replayed),
        )

        with self.assertRaises(GenerationError):
            self.populate(make_session([SECOND_IMAGE]), client)


if __name__ == "__main__":
    unittest.main()
