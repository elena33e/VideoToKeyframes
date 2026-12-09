"""Grafurile populate ale unei sesiuni, citite din contextul salvat (TriG)."""

import json
from dataclasses import dataclass

from rdflib import Graph, Namespace, OWL, RDF, RDFS, URIRef

from interpretation.config import OBSERVATION_NAMESPACE

from ontology_population.bindings import source_id_from_occurrence
from ontology_population.population_graphs import populations_graph_iri
from session_context.characteristics.graph import CTX
from session_context.graph import entities_for_frame
from session_context.models import SessionContext


IGNORED_TYPES = {OWL.NamedIndividual, OWL.Thing, OWL.Nothing}
OBS = Namespace(OBSERVATION_NAMESPACE)


@dataclass(frozen=True)
class FramePopulation:
    frame_id: str
    analysis_id: str
    original: Graph
    revised: Graph
    reserved: dict[str, URIRef]


@dataclass(frozen=True)
class PredictedEntity:
    frame_id: str
    # None pentru indivizii creați de LLM fără o apariție observată
    # (de exemplu un eveniment sau o trăsătură dedusă).
    occurrence_iri: URIRef | None
    individual_iri: URIRef
    label: str
    classes: tuple[URIRef, ...]
    # Indivizi predefiniți ai ontologiei legați de acest individ
    # (de exemplu valori de culoare); completat de predicted_individuals.
    values: tuple[URIRef, ...] = ()


def frame_ids_by_image(context: SessionContext) -> dict[str, str]:
    """Amprenta SHA-256 a imaginii -> frame_id, din observațiile sesiunii."""
    graph = context.observations
    result = {}

    for observation, digest in graph.subject_objects(OBS.imageSha256):
        frame_id = graph.value(observation, OBS.frameId)
        if frame_id is None:
            continue

        key = str(digest)
        value = str(frame_id)
        if key in result and result[key] != value:
            raise ValueError(
                "Aceeași imagine apare în mai multe cadre ale sesiunii; "
                "legarea foii după imagine nu este sigură."
            )
        result[key] = value

    return result


def _copy(context: SessionContext, graph_iri: URIRef) -> Graph:
    result = Graph(identifier=graph_iri)
    for triple in context.dataset.graph(graph_iri):
        result.add(triple)
    return result


def _required(index: Graph, node: URIRef, predicate: URIRef):
    value = index.value(node, predicate)
    if value is None:
        raise ValueError(f"Înregistrarea {node} nu are {predicate}.")
    return value


def population_records(
    context: SessionContext,
) -> tuple[FramePopulation, ...]:
    """Originalul și graful revizuit (original + diferența netă) pe cadru."""
    index = context.dataset.graph(populations_graph_iri(context.session_id))
    nodes = sorted(index.subjects(RDF.type, CTX.PopulationRecord), key=str)

    records = []
    analysis_by_frame = {}

    for node in nodes:
        frame_id = str(_required(index, node, CTX.frameId))
        analysis_id = str(_required(index, node, CTX.analysisId))
        graph_iri = _required(index, node, CTX.populationGraph)

        if frame_id in analysis_by_frame:
            raise ValueError(
                f"Cadrul {frame_id} are mai multe populări "
                f"({analysis_by_frame[frame_id]}, {analysis_id}). "
                "Evaluarea cere o singură populare pe cadru."
            )
        analysis_by_frame[frame_id] = analysis_id

        original = _copy(context, graph_iri)
        revised = _copy(context, graph_iri)

        removed_iri = index.value(node, CTX.removedGraph)
        if removed_iri is not None:
            for triple in context.dataset.graph(removed_iri):
                revised.remove(triple)

        added_iri = index.value(node, CTX.addedGraph)
        if added_iri is not None:
            for triple in context.dataset.graph(added_iri):
                revised.add(triple)

        reserved = {}
        bindings_text = index.value(node, CTX.entityBindings)
        if bindings_text is not None:
            bindings = json.loads(str(bindings_text))
            for source_id in bindings:
                reserved[source_id] = URIRef(bindings[source_id])

        records.append(
            FramePopulation(
                frame_id=frame_id,
                analysis_id=analysis_id,
                original=original,
                revised=revised,
                reserved=reserved,
            )
        )

    return tuple(records)


def _used_individuals(graph: Graph) -> set[URIRef]:
    """Aceeași regulă ca în ontology_population.bindings.source_bindings."""
    used = set()

    for subject, predicate, object_ in graph:
        if isinstance(subject, URIRef):
            used.add(subject)

        # Apariția doar ca obiect al rdf:type indică un tip, nu un individ.
        if predicate != RDF.type and isinstance(object_, URIRef):
            used.add(object_)

    return used


def _classes_of(graph: Graph, individual: URIRef) -> tuple[URIRef, ...]:
    classes = []
    for value in graph.objects(individual, RDF.type):
        if isinstance(value, URIRef) and value not in IGNORED_TYPES:
            classes.append(value)
    classes.sort(key=str)
    return tuple(classes)


def predicted_individuals(
    context: SessionContext,
    record: FramePopulation,
    graph: Graph,
    is_ontology_individual,
) -> tuple[PredictedEntity, ...]:
    """Toți indivizii creați de model în minigraful cadrului.

    Un individ e creat de model dacă IRI-ul lui începe cu identificatorul
    grafului (IRI-urile rezervate și cele cu instance_iri_prefix).
    Indivizii predefiniți ai ontologiei nu sunt predicții, ci valori.
    """
    prefix = str(graph.identifier)

    occurrence_by_individual = {}
    for entity in predicted_entities(context, record, graph):
        occurrence_by_individual[entity.individual_iri] = entity.occurrence_iri

    candidates = set()
    for subject in graph.subjects(RDF.type, None):
        if isinstance(subject, URIRef) and str(subject).startswith(prefix):
            candidates.add(subject)

    individuals = []
    for individual in sorted(candidates, key=str):
        classes = _classes_of(graph, individual)
        if not classes and individual not in occurrence_by_individual:
            continue

        values = set()
        for predicate, value in graph.predicate_objects(individual):
            if predicate == RDF.type or not isinstance(value, URIRef):
                continue
            if is_ontology_individual(value):
                values.add(value)

        label_value = graph.value(individual, RDFS.label)
        if label_value is None:
            label = _local_name(individual)
        else:
            label = str(label_value)

        individuals.append(
            PredictedEntity(
                frame_id=record.frame_id,
                occurrence_iri=occurrence_by_individual.get(individual),
                individual_iri=individual,
                label=label,
                classes=classes,
                values=tuple(sorted(values, key=str)),
            )
        )

    return tuple(individuals)


def _local_name(iri: URIRef) -> str:
    text = str(iri)
    after_hash = text.rsplit("#", 1)[-1]
    return after_hash.rsplit("/", 1)[-1]


def predicted_entities(
    context: SessionContext,
    record: FramePopulation,
    graph: Graph,
) -> tuple[PredictedEntity, ...]:
    """Entitățile observate ale cadrului care apar populate în graf."""
    used = _used_individuals(graph)
    entities = []

    for occurrence in entities_for_frame(context, record.frame_id):
        source_id = source_id_from_occurrence(str(occurrence))
        individual = record.reserved.get(source_id)

        if individual is None or individual not in used:
            continue

        classes = list(_classes_of(graph, individual))

        label_value = graph.value(individual, RDFS.label)
        if label_value is None:
            label = _local_name(individual)
        else:
            label = str(label_value)

        entities.append(
            PredictedEntity(
                frame_id=record.frame_id,
                occurrence_iri=occurrence,
                individual_iri=individual,
                label=label,
                classes=tuple(classes),
            )
        )

    return tuple(entities)
