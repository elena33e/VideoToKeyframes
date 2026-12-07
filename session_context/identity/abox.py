"""Pregătirea ABox-ului comun din minigrafurile unei sesiuni."""

from dataclasses import dataclass

from rdflib import Graph, URIRef

from ontology.loader import graph_sha256
from ontology.reader import OntologySource
from ontology_population.state import PopulationState
from reasoning.identity import combine_identity_graphs
from session_context.models import SessionContext


@dataclass(frozen=True)
class ClipABox:
    graph: Graph
    bindings: dict[URIRef, URIRef]
    graph_fingerprints: dict[str, str]
    frame_ids_by_analysis: dict[str, str]


def prepare_clip_abox(
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
    *,
    use_revisions: bool,
) -> ClipABox:
    """Reunește copii ale minigrafurilor și păstrează proveniența lor."""
    graphs = []
    bindings = {}
    graph_fingerprints = {}
    frame_ids_by_analysis = {}

    for entry in population.frames_for(context, ontology_source):
        frame = entry.source
        current = entry.revision.graph if use_revisions else frame.graph
        snapshot = Graph(identifier=current.identifier)
        snapshot += current

        graphs.append(snapshot)
        bindings.update(frame.source_bindings(snapshot))
        graph_fingerprints[frame.analysis_id] = graph_sha256(snapshot)
        frame_ids_by_analysis[frame.analysis_id] = frame.frame_id

    return ClipABox(
        graph=combine_identity_graphs(graphs),
        bindings=bindings,
        graph_fingerprints=graph_fingerprints,
        frame_ids_by_analysis=frame_ids_by_analysis,
    )