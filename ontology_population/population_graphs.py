"""Minigrafurile originale ale modelului, păstrate în contextul sesiunii."""

import json
from collections.abc import Sequence
from datetime import datetime, timezone
from urllib.parse import quote

from rdflib import BNode, DCTERMS, Literal, RDF, URIRef
from rdflib.compare import isomorphic

from interpretation.config import SESSION_BASE_IRI
from session_context.persistence import CTX
from session_context.models import SessionContext

from .review import ReviewFrame
from .revision import GraphRevision


def populations_graph_iri(session_id: str) -> URIRef:
    """Graful cu un nod de metadate pentru fiecare minigraf original."""
    base = SESSION_BASE_IRI + quote(session_id, safe="")
    return URIRef(base + "/context/populations")


def population_node_iri(session_id: str, analysis_id: str) -> URIRef:
    base = SESSION_BASE_IRI + quote(session_id, safe="")
    return URIRef(base + "/populations/" + quote(analysis_id, safe=""))


def _json_literal(value) -> Literal:
    text = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
    )
    return Literal(text)

def populated_analysis_ids(context: SessionContext) -> frozenset[str]:
    """Analizele care au deja un minigraf original în context."""
    index = context.dataset.graph(populations_graph_iri(context.session_id))
    found = set()
    for node in index.subjects(RDF.type, CTX.PopulationRecord):
        found.add(str(index.value(node, CTX.analysisId)))
    return frozenset(found)

def record_population_frames(
    context: SessionContext,
    frames: Sequence[ReviewFrame],
    *,
    recorded_at: datetime | None = None,
) -> int:
    """Păstrează minigraful original al fiecărui cadru și metadatele lui.

    Originalul rămâne imuabil: dacă graful există deja în context cu alt
    conținut, funcția ridică ValueError și nu scrie nimic. Reînregistrarea
    aceluiași graf nu modifică contextul. Returnează numărul de cadre noi.
    """
    moment = recorded_at
    if moment is None:
        moment = datetime.now(timezone.utc)

    index_iri = populations_graph_iri(context.session_id)
    index = context.dataset.graph(index_iri)
    pending = []
    seen_analyses = set()
    seen_graphs = set()

    for frame in frames:
        if frame.session_id != context.session_id:
            raise ValueError("Cadrul aparține altei sesiuni.")

        if frame.frame_id not in context.frame_iris:
            raise ValueError("Cadrul nu există în context.")

        graph_iri = frame.graph.identifier

        if not isinstance(graph_iri, URIRef):
            raise ValueError("Graful populat trebuie să aibă un IRI.")

        if (
            frame.analysis_id in seen_analyses
            or graph_iri in seen_graphs
        ):
            raise ValueError("Grupul conține analize sau grafuri duplicate.")

        seen_analyses.add(frame.analysis_id)
        seen_graphs.add(graph_iri)

        node = population_node_iri(context.session_id, frame.analysis_id)
        existing = context.dataset.graph(graph_iri)
        already_recorded = (node, RDF.type, CTX.PopulationRecord) in index

        if already_recorded:
            recorded_graph = index.value(node, CTX.populationGraph)

            if (
                recorded_graph != graph_iri
                or not isomorphic(existing, frame.graph)
            ):
                raise ValueError(
                    "Originalul înregistrat pentru analiză diferă de graful primit."
                )

            continue

        if len(existing) > 0:
            raise ValueError(
                "Graful există deja în context fără o înregistrare a analizei."
            )

        pending.append((node, graph_iri, frame))

    # Scriem numai după verificarea întregului grup.
    created = Literal(moment.isoformat())

    for node, graph_iri, frame in pending:
        original = context.dataset.graph(graph_iri)

        for triple in frame.graph:
            original.add(triple)

        index.add((node, RDF.type, CTX.PopulationRecord))
        index.add((node, CTX.sessionId, Literal(frame.session_id)))
        index.add((node, CTX.analysisId, Literal(frame.analysis_id)))
        index.add((node, CTX.frameId, Literal(frame.frame_id)))
        index.add((node, CTX.populationGraph, graph_iri))
        index.add((
            node,
            CTX.ontologySourceSha256,
            Literal(frame.ontology_source_sha256),
        ))
        index.add((
            node,
            CTX.entityBindings,
            _json_literal(frame.entity_iris_by_source_id),
        ))
        index.add((
            node,
            CTX.populationProvenance,
            _json_literal(frame.population_provenance),
        ))
        index.add((node, DCTERMS.created, created))

    return len(pending)

def record_population_revision(
    context: SessionContext,
    frame: ReviewFrame,
    revision: GraphRevision,
    *,
    edited_at: datetime | None = None,
) -> tuple[int, int]:
    """Păstrează starea netă a editărilor ca diferență față de original.

    Înlocuiește diferența anterioară: după anulări, graful revizuit poate
    reveni la original, caz în care diferența devine goală. Originalul
    trebuie să fie deja înregistrat. Returnează (adăugate, șterse).
    """
    moment = edited_at
    if moment is None:
        moment = datetime.now(timezone.utc)

    index = context.dataset.graph(populations_graph_iri(context.session_id))
    node = population_node_iri(context.session_id, frame.analysis_id)

    if (node, RDF.type, CTX.PopulationRecord) not in index:
        raise ValueError("Originalul analizei nu este înregistrat în context.")

    graph_iri = frame.graph.identifier
    original = context.dataset.graph(graph_iri)

    if (
        index.value(node, CTX.populationGraph) != graph_iri
        or revision.graph.identifier != graph_iri
        or not isomorphic(original, frame.graph)
    ):
        raise ValueError("Revizia nu corespunde originalului înregistrat.")

    added = []
    removed = []

    for triple in revision.graph:
        if triple not in original:
            added.append(triple)

    for triple in original:
        if triple not in revision.graph:
            removed.append(triple)

    for triple in added + removed:
        if isinstance(triple[0], BNode) or isinstance(triple[2], BNode):
            raise ValueError(
                "Diferența conține noduri blank și nu poate fi păstrată."
            )

    added_iri = URIRef(str(node) + "/added")
    removed_iri = URIRef(str(node) + "/removed")
    added_graph = context.dataset.graph(added_iri)
    removed_graph = context.dataset.graph(removed_iri)

    added_graph.remove((None, None, None))
    removed_graph.remove((None, None, None))

    for triple in added:
        added_graph.add(triple)

    for triple in removed:
        removed_graph.add(triple)

    index.set((node, CTX.addedGraph, added_iri))
    index.set((node, CTX.removedGraph, removed_iri))
    index.set((node, CTX.revisionSha256, Literal(revision.sha256)))
    index.set((node, CTX.revisedAt, Literal(moment.isoformat())))

    return len(added), len(removed)