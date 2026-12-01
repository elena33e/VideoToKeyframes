"""Verificarea izolată a ontologiei și a grafurilor candidate."""

from datetime import datetime, timezone
from importlib import import_module
from importlib.metadata import version
from io import BytesIO
from time import perf_counter
from uuid import uuid4
import subprocess

from rdflib import BNode, Graph, OWL, RDF

from ontology.reader import OntologySource
from ontology.loader import graph_sha256


ENGINES = ("hermit", "pellet")


def _append_graph(destination: Graph, source: Graph) -> None:
    # Blank nodes din documente diferite trebuie să rămână distincte.
    blank_nodes = {}

    for triple in source:
        destination.add(tuple(
            blank_nodes.setdefault(term, BNode())
            if isinstance(term, BNode)
            else term
            for term in triple
        ))


def _prepare_input(
    source: OntologySource,
    candidate: Graph | None,
) -> Graph:
    if (
        source.resolved_graph is None
        and any(source.graph.triples((None, OWL.imports, None)))
    ):
        raise ValueError(
            "Încarcă ontologia cu load_ontology_source() "
            "înainte de reasoning, pentru rezolvarea importurilor."
        )

    graph = Graph()
    _append_graph(graph, source.effective_graph)

    if candidate is not None:
        if any(candidate.triples((None, OWL.imports, None))):
            raise ValueError(
                "Mini-graful nu poate introduce importuri suplimentare."
            )
        _append_graph(graph, candidate)

    # Importurile sunt deja încărcate. Copia de execuție nu face
    # alte descărcări, iar graful original rămâne nemodificat.
    graph.remove((None, OWL.imports, None))
    return graph


def _world_graph(world) -> Graph:
    """Citește triplele stocate, fără relațiile inverse virtuale ale view-ului."""
    buffer = BytesIO()
    world.save(file=buffer, format="ntriples")
    return Graph().parse(data=buffer.getvalue(), format="nt")


def _triple_record(triple) -> dict:
    subject, predicate, object_ = triple
    return {
        "subject": subject.n3(),
        "predicate": predicate.n3(),
        "object": object_.n3(),
    }


def run_reasoner(
    source: OntologySource,
    candidate: Graph | None = None,
    *,
    engine: str,
    expected: Graph | None = None,
    candidate_sha256: str | None = None,
) -> dict:
    """Rulează un motor într-un World nou, fără modificarea intrărilor."""
    if engine not in ENGINES:
        raise ValueError(f"Motor necunoscut: {engine}")

    started = perf_counter()
    world = None
    stage = "prepare_input"

    result = {
        "run_id": uuid4().hex,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "engine": engine,
        "input_kind": (
            "ontology_only"
            if candidate is None
            else "ontology_and_candidate"
        ),
        "ontology_source_sha256": source.source_sha256,
        "ontology_closure_sha256": source.closure_sha256,
        "candidate_graph_id": (
            str(candidate.identifier)
            if candidate is not None
            else None
        ),
        "candidate_sha256": None,
        "input_sha256": None,
        "imports": list(source.imports_manifest),
        "environment": None,
        "status": "error",
        "consistent": None,
        "unsatisfiable_classes": None,
        "inferred_triples": None,
        "expected_conclusions": None,
        "error": None,
        "inconsistency_message": None,
    }

    try:
        if candidate is not None:
            result["candidate_sha256"] = (
                candidate_sha256
                if candidate_sha256 is not None
                else graph_sha256(candidate)
            )

        graph = _prepare_input(source, candidate)
        result["input_sha256"] = graph_sha256(graph)

        stage = "environment"
        owlready = import_module("owlready2")
        java = subprocess.run(
            [owlready.JAVA_EXE, "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=True,
        )
        result["environment"] = {
            "owlready2_version": version("owlready2"),
            "java_executable": owlready.JAVA_EXE,
            "java_version": (java.stdout + java.stderr).strip(),
        }

        stage = "load"
        world = owlready.World()
        payload = graph.serialize(format="xml", encoding="utf-8")
        world.get_ontology(
            f"urn:video-to-keyframes:reasoning:{result['run_id']}:input"
        ).load(fileobj=BytesIO(payload))

        inference_ontology = world.get_ontology(
            f"urn:video-to-keyframes:reasoning:"
            f"{result['run_id']}:inferences"
        )
        before = set(_world_graph(world))

        stage = "reasoning"
        try:
            with inference_ontology:
                if engine == "hermit":
                    owlready.sync_reasoner(
                        world,
                        infer_property_values=True,
                        debug=0,
                    )
                else:
                    owlready.sync_reasoner_pellet(
                        world,
                        infer_property_values=True,
                        infer_data_property_values=True,
                        debug=0,
                    )

        except owlready.OwlReadyInconsistentOntologyError as exc:
            result["inconsistency_message"] = str(exc)
            result["status"] = "inconsistent"
            result["consistent"] = False
            return result

        stage = "collect_results"
        after = set(_world_graph(world))

        result["unsatisfiable_classes"] = sorted({
            entity.iri
            for entity in world.inconsistent_classes()
            if entity.iri != str(OWL.Nothing)
        })

        # Raportăm triple cu termeni numiți, ușor de revizuit.
        # Axiomele anonime nu sunt inventariate în acest câmp.
        exposed = [
            triple
            for triple in after - before
            if not any(isinstance(term, BNode) for term in triple)
        ]
        result["inferred_triples"] = [
            _triple_record(triple)
            for triple in sorted(
                exposed,
                key=lambda triple: tuple(term.n3() for term in triple),
            )
        ]

        checks = []
        if expected is not None:
            for triple in sorted(
                expected,
                key=lambda triple: tuple(term.n3() for term in triple),
            ):
                if triple in graph:
                    status = "asserted"
                elif triple in before:
                    status = "present_after_load"
                elif triple in after:
                    status = "inferred_and_exposed"
                else:
                    status = "not_exposed"

                checks.append({
                    **_triple_record(triple),
                    "status": status,
                })

        result["expected_conclusions"] = checks
        result["consistent"] = True
        result["status"] = "consistent"

    except Exception as exc:
        result["error"] = {
            "stage": stage,
            "type": type(exc).__name__,
            "message": str(exc),
        }

    finally:
        result["elapsed_seconds"] = round(
            perf_counter() - started, 3
        )
        if world is not None:
            world.close()

    return result


def compare_reasoners(
    source: OntologySource,
    candidate: Graph,
    *,
    expected: Graph | None = None,
) -> dict:
    """Patru rulări secvențiale, cu intrări independente."""
    results = {}

    for engine in ENGINES:
        results[engine] = {
            "reference": run_reasoner(
                source,
                engine=engine,
                expected=expected,
            ),
            "candidate": run_reasoner(
                source,
                candidate,
                engine=engine,
                expected=expected,
            ),
        }

    return results


def verify_candidate(
    source: OntologySource,
    candidate: Graph,
    *,
    engine: str = "hermit",
    reference: dict | None = None,
    candidate_sha256: str | None = None,
) -> dict:
    """Verifică o propunere față de o referință a aceleiași ontologii."""
    if engine not in ENGINES:
        raise ValueError(f"Motor necunoscut: {engine}")
    fingerprint = (
        candidate_sha256
        if candidate_sha256 is not None
        else graph_sha256(candidate)
    )
    if (
        reference is None
        or reference.get("engine") != engine
        or reference.get("ontology_source_sha256") != source.source_sha256
        or reference.get("ontology_closure_sha256") != source.closure_sha256
        or reference.get("input_kind") != "ontology_only"
    ):
        reference = run_reasoner(source, engine=engine)

    unsatisfiable = set(reference.get("unsatisfiable_classes") or [])
    check = {
        "check_version": 1,
        "engine": engine,
        "ontology_source_sha256": source.source_sha256,
        "ontology_closure_sha256": source.closure_sha256,
        "candidate_sha256": fingerprint,
        "reference": reference,
        "candidate": None,
        "status": "error",
        "asserted_unsatisfiable_types": [
            {"individual_iri": str(individual), "class_iri": str(class_iri)}
            for individual, class_iri in sorted(candidate.subject_objects(RDF.type))
            if str(class_iri) in unsatisfiable
        ],
        "additional_inferences": [],
    }
    if reference["status"] == "inconsistent":
        check["status"] = "reference_inconsistent"
        return check
    if reference["status"] != "consistent":
        return check

    result = run_reasoner(
        source,
        candidate,
        engine=engine,
        candidate_sha256=fingerprint,
    )
    check["candidate"] = result
    check["status"] = result["status"]
    baseline = {
        (item["subject"], item["predicate"], item["object"])
        for item in reference.get("inferred_triples") or []
    }
    check["additional_inferences"] = [
        item for item in result.get("inferred_triples") or []
        if (item["subject"], item["predicate"], item["object"]) not in baseline
    ]
    return check


def reasoning_state(
    check: dict | None,
    graph: Graph,
    *,
    source: OntologySource | None = None,
    candidate_sha256: str | None = None,
) -> str:
    """Folosește opțional amprenta curentă furnizată de GraphRevision."""
    if not isinstance(check, dict) or check.get("check_version") != 1:
        return "not_checked"

    current_sha256 = (
        candidate_sha256
        if candidate_sha256 is not None
        else graph_sha256(graph)
    )
    if check.get("candidate_sha256") != current_sha256:
        return "stale"

    if source is not None and (
        check.get("ontology_source_sha256") != source.source_sha256
        or check.get("ontology_closure_sha256") != source.closure_sha256
    ):
        return "stale"

    status = check.get("status")
    if status in {
        "consistent",
        "inconsistent",
        "reference_inconsistent",
        "error",
    }:
        return status

    return "not_checked"
