"""Redarea unei rulări salvate, fără apeluri LLM.

Răspunsurile vin dintr-un context .trig: descrierile după amprenta imaginii,
grafurile populate după conținutul observației. O intrare care nu există în
context oprește operația cu un mesaj; nu se face niciodată un apel real.
"""

import hashlib
import json
from pathlib import Path

from rdflib import Graph, Namespace, RDFS, URIRef
from rdflib.namespace import DCTERMS

from evaluation.population_load import population_records
from interpretation.config import OBSERVATION_NAMESPACE
from interpretation.contracts import VLMError, VLMRequest, VLMResponse
from interpretation.observations import ImageObservation
from interpretation.strategies.base import VLMStrategy
from ontology_population.bindings import source_id_from_occurrence
from ontology_population.strategies.base import (
    GenerationError,
    GenerationResponse,
)
from session_context.models import SessionContext
from session_context.persistence import load_session_context

OBS = Namespace(OBSERVATION_NAMESPACE)
REPLAY_PROVIDER = "redare"


def _numbered(graph: Graph, subject, predicate) -> list[URIRef]:
    """Nodurile legate, în ordinea numărului cu care se termină IRI-ul."""
    nodes = list(graph.objects(subject, predicate))
    nodes.sort(key=lambda node: int(str(node).rsplit("/", 1)[1]))
    return nodes


def _texts(graph: Graph, subject, predicate) -> list[str]:
    values = []
    for value in graph.objects(subject, predicate):
        values.append(str(value))
    values.sort()
    return values


def _value(graph: Graph, subject, predicate):
    value = graph.value(subject, predicate)
    return None if value is None else value.toPython()


def _source_id(graph: Graph, subject, predicate) -> str:
    return source_id_from_occurrence(str(graph.value(subject, predicate)))


def _entity(graph: Graph, node: URIRef) -> dict:
    characteristics = []
    for item in _numbered(graph, node, OBS.characteristics):
        characteristics.append({
            "name": _value(graph, item, RDFS.label),
            "value": _value(graph, item, OBS.characteristicValue),
            "uncertain": _value(graph, item, OBS.uncertain),
        })

    entity = {
        "id": source_id_from_occurrence(str(node)),
        "name": _value(graph, node, RDFS.label),
        "characteristics": characteristics,
        "location": _value(graph, node, OBS.location),
        "visibility": _value(graph, node, OBS.visibility),
        "uncertain": _value(graph, node, OBS.uncertain),
    }

    features = _texts(graph, node, OBS.features)
    if features:
        entity["features"] = features
    return entity


def _read_observation(graph: Graph, analysis: URIRef) -> dict:
    """Inversul lui FrameObservation.to_jsonld, pentru conținutul imaginii."""
    image = graph.value(analysis, OBS.observation)

    entities = []
    for node in graph.objects(image, OBS.entities):
        entities.append(_entity(graph, node))

    relations = []
    for node in _numbered(graph, image, OBS.relations):
        relations.append({
            "subject_id": _source_id(graph, node, OBS.subject),
            "predicate": _value(graph, node, OBS.relationLabel),
            "object_id": _source_id(graph, node, OBS.object),
            "uncertain": _value(graph, node, OBS.uncertain),
        })

    actions = []
    for node in _numbered(graph, image, OBS.actions):
        entity_ids = []
        for participant in graph.objects(node, OBS.participants):
            entity_ids.append(source_id_from_occurrence(str(participant)))
        actions.append({
            "description": _value(graph, node, DCTERMS.description),
            "entity_ids": entity_ids,
            "uncertain": _value(graph, node, OBS.uncertain),
        })

    return _normalized({
        "description": _value(graph, image, DCTERMS.description),
        "entities": entities,
        "relations": relations,
        "actions": actions,
        "visible_text": _texts(graph, image, OBS.visibleText),
        "uncertainties": _texts(graph, image, OBS.uncertainties),
    })


def _normalized(observation: dict) -> dict:
    """Ordinea și repetările pe care RDF nu le păstrează devin fixe."""
    checked = ImageObservation.model_validate(observation)
    data = checked.model_dump(mode="json")

    data["entities"].sort(key=lambda entity: (len(entity["id"]), entity["id"]))
    for entity in data["entities"]:
        if "features" in entity:
            entity["features"] = sorted(set(entity["features"]))
    for action in data["actions"]:
        action["entity_ids"] = sorted(set(action["entity_ids"]))
    data["visible_text"] = sorted(set(data["visible_text"]))
    data["uncertainties"] = sorted(set(data["uncertainties"]))
    return data


def _content_key(observation: dict) -> str:
    return json.dumps(
        _normalized(observation), ensure_ascii=False, sort_keys=True
    )


def _renamed(graph: Graph, new_iri: str) -> list[dict]:
    """Nodurile JSON-LD ale grafului salvat, sub IRI-ul grafului cerut."""
    old_iri = str(graph.identifier)
    renamed = Graph()
    for triple in graph:
        terms = []
        for term in triple:
            if isinstance(term, URIRef) and str(term).startswith(old_iri):
                term = URIRef(new_iri + str(term)[len(old_iri):])
            terms.append(term)
        renamed.add(tuple(terms))
    return json.loads(renamed.serialize(format="json-ld"))


class RecordedRun:
    """Răspunsurile unei rulări salvate, gata de redat."""

    def __init__(self, context: SessionContext):
        graph = context.observations
        self.descriptions: dict[str, dict] = {}
        self.populations: dict[str, Graph] = {}
        self.model = REPLAY_PROVIDER

        observations = {}
        for analysis, digest in graph.subject_objects(OBS.imageSha256):
            observation = _read_observation(graph, analysis)
            self.descriptions[str(digest)] = observation
            observations[_value(graph, analysis, OBS.analysisId)] = observation

        for record in population_records(context):
            observation = observations[record.analysis_id]
            self.populations[_content_key(observation)] = record.original

    @classmethod
    def load(cls, source: str | Path) -> "RecordedRun":
        return cls(load_session_context(source))


class ReplayDescriptionStrategy(VLMStrategy):
    """Redă descrierile salvate, recunoscute după conținutul imaginii."""

    def __init__(self, run: RecordedRun):
        self._run = run

    @property
    def provider(self) -> str:
        return REPLAY_PROVIDER

    @property
    def model(self) -> str:
        return self._run.model

    def generate(self, request: VLMRequest) -> VLMResponse:
        frames = []
        for image in request.images:
            digest = hashlib.sha256(image.data).hexdigest()
            observation = self._run.descriptions.get(digest)
            if observation is None:
                raise VLMError(
                    "Redare: contextul salvat nu are o descriere pentru "
                    f"imaginea cadrului {image.frame_id}."
                )
            frames.append({
                "frame_id": image.frame_id,
                "observation": observation,
            })

        return VLMResponse(
            content=json.dumps({"frames": frames}, ensure_ascii=False),
            requested_model=self.model,
            resolved_model=self.model,
            provider=self.provider,
            api_request_id=None,
            finish_reason="stop",
            elapsed_seconds=0.0,
        )


class ReplayPopulationClient:
    """Redă grafurile originale salvate, recunoscute după observație."""

    def __init__(self, run: RecordedRun):
        self._run = run

    def generate(
        self,
        *,
        system_prompt: str,
        ontology_turtle: str | None,
        user_prompt: str,
    ) -> GenerationResponse:
        graphs = []
        for entry in json.loads(user_prompt)["observations"]:
            key = _content_key(entry["observation"])
            saved = self._run.populations.get(key)
            if saved is None:
                raise GenerationError(
                    "Redare: contextul salvat nu are un graf populat pentru "
                    f"analiza {entry['analysis_id']}."
                )
            graphs.append({
                "@id": entry["graph_iri"],
                "@graph": _renamed(saved, entry["graph_iri"]),
            })

        return GenerationResponse(
            text=json.dumps({"graphs": {"@graph": graphs}}, ensure_ascii=False),
            message_id=REPLAY_PROVIDER,
            model=self._run.model,
            usage={},
        )
