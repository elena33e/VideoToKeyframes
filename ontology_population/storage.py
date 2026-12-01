"""Persistența locală a grafurilor revizuite."""

import json
from os import link
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from reasoning import reasoning_state
from ontology.reader import OntologySource

from .review import REVIEW_REPORT_VERSION, ReviewFrame
from .revision import GraphRevision
from hashlib import sha256

def _pack_reasoning(
    check: dict,
    *,
    references: dict[str, dict],
    reference_ids: dict[int, str],
) -> dict:
    """Extrage referința comună fără modificarea rezultatului original."""
    document = dict(check)
    reference = document.pop("reference", None)
    document["reference_id"] = None

    if reference is None:
        return document
    if not isinstance(reference, dict):
        raise ValueError(
            "Referința de reasoning trebuie să fie un obiect JSON."
        )

    identity = id(reference)
    reference_id = reference_ids.get(identity)

    if reference_id is None:
        payload = json.dumps(
            reference,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")

        reference_id = "ref-" + sha256(payload).hexdigest()
        reference_ids[identity] = reference_id
        references.setdefault(reference_id, reference)

    document["reference_id"] = reference_id
    return document

def save_review_report(
    destination: Path,
    frames: list[ReviewFrame],
    revisions: dict[str, GraphRevision],
    *,
    ontology_source: OntologySource | None = None,
) -> str:
    if not frames:
        raise ValueError("Nu există grafuri de revizie de salvat.")

    session_id = frames[0].session_id
    ontology_hash = frames[0].ontology_source_sha256
    sources = {}
    graphs = {}
    reasoning_references = {}
    reference_ids = {}

    for frame in frames:
        if (
            frame.session_id != session_id
            or frame.ontology_source_sha256 != ontology_hash
        ):
            raise ValueError(
                "Revizia trebuie să provină din aceeași sesiune și ontologie."
            )

        analysis_id = frame.analysis_id
        revision = revisions[analysis_id]
        graph = revision.graph

        sources[analysis_id] = {
            "frame_id": frame.frame_id,
            "image_path": str(frame.image_path) if frame.image_path else None,
            "image_sha256": frame.image_sha256,
        }
        graphs[analysis_id] = {
            "jsonld": {
                "@id": str(graph.identifier),
                "@graph": json.loads(graph.serialize(format="json-ld")),
            },
            "entity_iris_by_source_id": frame.entity_iris_by_source_id,
            "population_provenance": frame.population_provenance,
            "characteristic_selection": frame.characteristic_selection,
            "identity_analysis": frame.identity_analysis,
            "reasoning": (
                {
                    **frame.reasoning,
                    "state_at_save": (
                        reasoning_state(
                            frame.reasoning,
                            graph,
                            source=ontology_source,
                            candidate_sha256=revision.sha256,
                        )
                        if frame.reasoning.get("ontology_source_sha256")
                        == frame.ontology_source_sha256
                        else "stale"
                    ),
                }
                if isinstance(frame.reasoning, dict)
                else None
            ),
        }

        reasoning = graphs[analysis_id]["reasoning"]
        if reasoning is not None:
            graphs[analysis_id]["reasoning"] = _pack_reasoning(
                reasoning,
                references=reasoning_references,
                reference_ids=reference_ids,
            )



    revision_id = uuid4().hex
    report = {
        "review_version": REVIEW_REPORT_VERSION,
        "revision_id": revision_id,
        "session_id": session_id,
        "ontology_source_sha256": ontology_hash,
        "sources": sources,
        "graphs": graphs,
        "reasoning_references": reasoning_references,
    }

    for key in ("ontology_closure_sha256", "ontology_imports"):
        values = [
            frame.population_provenance.get(key)
            for frame in frames
        ]

        if any(value != values[0] for value in values):
            raise ValueError(
                "Grafurile folosesc versiuni diferite ale importurilor."
            )

        if values[0] is not None:
            report[key] = values[0]

    content = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"

    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination.parent,
            prefix=".review_",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(content)

        link(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

    return revision_id
