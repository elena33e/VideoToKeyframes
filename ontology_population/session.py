"""Popularea observațiilor selectate dintr-un export de sesiune."""

from collections.abc import Collection, Iterator
from dataclasses import asdict
from typing import Any

from ontology.reader import OntologySource

from .config import MAX_BATCH_SIZE
from .strategies.base import GenerationStrategy
from .service import PopulationObservation, populate_batch
from interpretation.observations import (
    CharacteristicObservation,
    ImageObservation,
)
from session_context.graph import (
    build_session_context,
    context_source_sha256,
)
from session_context.models import SessionContext
from .bindings import source_id_from_occurrence
from .population_graphs import populated_analysis_ids

def _population_observation(saved: dict) -> PopulationObservation:
    source = saved["observation"]
    data = {field: source[field] for field in ImageObservation.model_fields}

    ids = {
        entity["id"]: source_id_from_occurrence(entity["id"])
        for entity in data["entities"]
    }
    data["entities"] = [
        {
            **{
                key: value
                for key, value in entity.items()
                if key not in {"type", "characteristics"}
            },
            "id": ids[entity["id"]],
            "characteristics": [
                {
                    field: characteristic[field]
                    for field in CharacteristicObservation.model_fields
                }
                for characteristic in entity.get("characteristics", [])
            ],
        }
        for entity in data["entities"]
    ]
    data["relations"] = [
        {
            "subject_id": ids[relation["subject_id"]],
            "predicate": relation["predicate"],
            "object_id": ids[relation["object_id"]],
            "uncertain": relation.get("uncertain"),
        }
        for relation in data["relations"]
    ]
    data["actions"] = [
        {
            "description": action["description"],
            "entity_ids": [ids[entity_id] for entity_id in action["entity_ids"]],
            "uncertain": action["uncertain"],
        }
        for action in data["actions"]
    ]

    observation = ImageObservation.model_validate(data)
    return PopulationObservation(
        analysis_id=saved["analysis_id"],
        observation=observation.model_dump(mode="json"),
        occurrence_iris_by_source_id={
            ids[entity["id"]]: entity["id"]
            for entity in source["entities"]
        },
        characteristic_iris_by_source_id={
            ids[entity["id"]]: tuple(
                characteristic["id"]
                for characteristic in entity.get(
                    "characteristics", []
                )
            )
            for entity in source["entities"]
        },
    )

def described_frames(session: dict[str, Any]) -> list[dict[str, Any]]:
    """Cadrele cu observații finalizate, în ordinea din sesiune."""
    described = []
    for frame in session["frames"]:
        if frame["description_status"] != "completed":
            continue
        if frame["observation"] is None:
            continue
        described.append(frame)
    return described

def iter_population_reports(
    session: dict[str, Any],
    *,
    ontology_source: OntologySource,
    client: GenerationStrategy,
    provider: str,
    requested_model: str,
    batch_size: int = MAX_BATCH_SIZE,
    offset: int = 0,
    context: SessionContext | None = None,
    analysis_ids: Collection[str] | None = None,
) -> Iterator[dict[str, Any]]:
    """Populează cadrele descrise și încă nepopulate, pe loturi.

    analysis_ids restrânge popularea la analizele alese; fără el se iau
    toate cadrele rămase.
    """
    if not 1 <= batch_size <= MAX_BATCH_SIZE:
        raise ValueError(f"Grupul trebuie să aibă între 1 și {MAX_BATCH_SIZE} cadre.")
    if offset < 0:
        raise ValueError("Offsetul trebuie să fie nenegativ.")

    working_context = (
        context
        if context is not None
        else build_session_context(session)
    )

    if (
        working_context.session_id != session["session_id"]
        or working_context.source_sha256
        != context_source_sha256(session)
    ):
        raise ValueError(
            "Contextul nu corespunde observațiilor sesiunii."
        )

    populated = populated_analysis_ids(working_context)
    pending = []
    for frame in described_frames(session):
        analysis_id = frame["observation"]["analysis_id"]
        if analysis_id in populated:
            continue
        if analysis_ids is not None and analysis_id not in analysis_ids:
            continue
        pending.append(frame)

    selected = pending[offset:]
    if not selected:
        raise ValueError(
            "Nu există cadre alese, descrise și încă nepopulate."
        )

    ontology_turtle = ontology_source.graph.serialize(format="turtle")
    paths = {
        frame["frame_id"]: frame["image_path"]
        for frame in session.get("imported_frames", [])
    }

    for start in range(0, len(selected), batch_size):
        batch = selected[start:start + batch_size]
        observations = [_population_observation(frame["observation"]) for frame in batch]
        result = populate_batch(
            observations,
            ontology_turtle=ontology_turtle,
            context=working_context,
            client=client,
        )
        report: dict[str, Any] = {
            "ontology_source_sha256": ontology_source.source_sha256,
            "ontology_closure_sha256": ontology_source.closure_sha256,
            "ontology_imports": list(ontology_source.imports_manifest),
            "provider": provider,
            "requested_model": requested_model,
            "sources": {
                observation.analysis_id: {
                    "frame_id": frame["frame_id"],
                    "image_path": paths.get(frame["frame_id"]),
                    "image_sha256": frame["observation"]["image_sha256"],
                }
                for observation, frame in zip(
                    observations, batch, strict=True
                )
            },
            **asdict(result),
        }

        yield report

