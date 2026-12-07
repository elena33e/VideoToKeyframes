"""Context selectat din sesiune pentru propunerile de identitate."""

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from hashlib import sha256
from types import MappingProxyType

from rdflib import DCTERMS, Graph, RDF, RDFS, URIRef

from ontology.loader import graph_sha256
from ontology.reader import OntologySource
from ontology_population.state import PopulationState
from session_context.graph import (
    OBS,
    occurrence_frames,
    observation_sources_for_occurrence,
)
from session_context.models import SessionContext

from ..graph import object_for_occurrence
from .proposals import checked_iri_set


class IdentityContextTooLarge(ValueError):
    def __init__(
        self,
        required_characters: int,
        max_characters: int,
    ):
        self.required_characters = required_characters
        self.max_characters = max_characters

        super().__init__(
            f"Contextul are {required_characters} caractere; "
            f"limita este {max_characters}. "
            "Datele nu au fost trunchiate."
        )


@dataclass(frozen=True)
class IdentityProposalContext:
    session_id: str
    observations_sha256: str
    identities_sha256: str
    ontology_source_sha256: str
    ontology_closure_sha256: str | None

    target_occurrences: tuple[URIRef, ...]
    candidate_occurrences: tuple[URIRef, ...]
    available_evidence_iris: frozenset[URIRef]
    frame_ids: tuple[str, ...]
    graph_fingerprints: Mapping[str, str]

    payload_json: str
    payload_sha256: str
    observations_graph_sha256: str


def _copy_subject(
    source,
    destination,
    node,
    predicates=None,
):
    if node is None:
        raise ValueError(
            "Lipsește un nod al contextului observațional."
        )

    for triple in source.triples((node, None, None)):
        if predicates is None or triple[1] in predicates:
            destination.add(triple)


def _identity_fragment(context, selected):
    source = context.identities
    fragment = Graph()
    fragment.bind("obs", OBS)

    objects = {
        object_iri
        for occurrence in selected
        if (
            object_iri := object_for_occurrence(context, occurrence)
        ) is not None
    }
    members = set(selected)

    for object_iri in objects:
        _copy_subject(source, fragment, object_iri)

        for triple in source.triples((
            None,
            OBS.associatedObject,
            object_iri,
        )):
            fragment.add(triple)
            members.add(triple[0])

    for decision in set(
        source.subjects(RDF.type, OBS.IdentityDecision)
    ):
        left = source.value(
            decision, OBS.leftOccurrence, any=False
        )
        right = source.value(
            decision, OBS.rightOccurrence, any=False
        )

        if left in members and right in members:
            _copy_subject(source, fragment, decision)

    return fragment


def _selected_analysis(document, selected):
    if document is None:
        return None

    appearances = [
        item
        for item in document["appearances"]
        if URIRef(item["occurrence_iri"]) in selected
    ]

    if not appearances:
        return None

    return {
        "status": document["status"],
        "appearances": appearances,
    }


def build_identity_proposal_context(
    context: SessionContext,
    *,
    population: PopulationState,
    ontology_source: OntologySource,
    target_occurrences: Collection[str | URIRef],
    candidate_occurrences: Collection[str | URIRef],
    max_characters: int,
) -> IdentityProposalContext:
    """Extrage contextul în firul interfeței, fără apeluri LLM.

    Selecția candidaților este explicită. Nu elimină candidați după
    denumire sau diferențe între caracteristici și nu trunchiază date.

    max_characters este o limită în caractere, nu în tokeni.
    """
    if type(max_characters) is not int or max_characters <= 0:
        raise ValueError(
            "Limita contextului trebuie să fie un întreg pozitiv."
        )

    targets = checked_iri_set(
        target_occurrences,
        "Aparițiile vizate",
        required=True,
    )
    candidates = checked_iri_set(
        candidate_occurrences,
        "Candidații disponibili",
    )
    selected = targets | candidates
    owners = occurrence_frames(context)

    if not selected.issubset(owners):
        raise ValueError(
            "Unele apariții nu există în context."
        )

    entries = population.frames_for(context, ontology_source)
    by_frame = {}

    for entry in entries:
        frame_id = entry.source.frame_id

        if frame_id in by_frame:
            raise ValueError(
                "Există mai multe grafuri pentru același cadru."
            )

        by_frame[frame_id] = entry

    source = context.observations
    sources = set()

    for occurrence in selected:
        sources.update(
            observation_sources_for_occurrence(
                context,
                occurrence,
            )
        )

    related = {
        value
        for node in sources
        for predicate in (
            OBS.subject,
            OBS.object,
            OBS.participants,
        )
        for value in source.objects(node, predicate)
        if value in owners
    } - selected

    included_entities = selected | related
    included_nodes = sources | related

    observations = Graph()
    observations.bind("obs", OBS)
    observations.bind("rdfs", RDFS)
    observations.bind("dcterms", DCTERMS)

    for node in sources:
        _copy_subject(source, observations, node)

    for node in related:
        _copy_subject(
            source,
            observations,
            node,
            {RDF.type, RDFS.label, OBS.uncertain},
        )

    frame_ids = sorted({
        owners[node]
        for node in included_entities
    })

    for frame_id in frame_ids:
        frame = context.frame_iris[frame_id]
        _copy_subject(
            source,
            observations,
            frame,
            {RDF.type, OBS.frameId},
        )

        analysis = source.value(
            frame, OBS.observation, any=False
        )
        _copy_subject(
            source,
            observations,
            analysis,
            {RDF.type, OBS.analysisId, OBS.sceneIndex},
        )

        image = source.value(
            analysis, OBS.observation, any=False
        )
        _copy_subject(
            source,
            observations,
            image,
            {
                RDF.type,
                DCTERMS.description,
                OBS.visibleText,
                OBS.uncertainties,
            },
        )

        observations.add((
            frame, OBS.observation, analysis
        ))
        observations.add((
            analysis, OBS.observation, image
        ))

        for predicate in (
            OBS.entities,
            OBS.relations,
            OBS.actions,
        ):
            for value in source.objects(image, predicate):
                if value in included_nodes:
                    observations.add((
                        image, predicate, value
                    ))

    identities = _identity_fragment(context, selected)
    mini_graphs = []
    fingerprints = {}

    for frame_id in frame_ids:
        entry = by_frame.get(frame_id)

        if entry is None:
            continue

        revision = entry.revision
        bindings = entry.source.source_bindings(
            revision.graph
        )

        item = {
            "frame_id": frame_id,
            "graph_iri": str(revision.graph.identifier),
            "turtle": revision.graph.serialize(
                format="turtle"
            ),
            "source_bindings": {
                str(occurrence): str(individual)
                for occurrence, individual in bindings.items()
                if occurrence in included_entities
            },
        }

        for field in (
            "characteristic_selection",
            "identity_analysis",
        ):
            document = _selected_analysis(
                getattr(entry.source, field),
                included_entities,
            )

            if document is not None:
                item[field] = document

        mini_graphs.append(item)
        fingerprints[
            entry.source.analysis_id
        ] = revision.sha256

    targets = tuple(sorted(targets, key=str))
    candidates = tuple(sorted(candidates, key=str))
    available = frozenset(
        node
        for node in observations.subjects()
        if isinstance(node, URIRef)
    )

    payload = json.dumps(
        {
            "session_id": context.session_id,
            "target_occurrences": [
                str(node) for node in targets
            ],
            "candidate_occurrences": [
                str(node) for node in candidates
            ],
            "available_evidence_iris": sorted(
                map(str, available)
            ),
            "observations_turtle": observations.serialize(
                format="turtle"
            ),
            "identities_turtle": identities.serialize(
                format="turtle"
            ),
            "mini_graphs": mini_graphs,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )

    if len(payload) > max_characters:
        raise IdentityContextTooLarge(
            len(payload),
            max_characters,
        )

    return IdentityProposalContext(
        session_id=context.session_id,
        observations_sha256=context.source_sha256,
        observations_graph_sha256=graph_sha256(context.observations),
        identities_sha256=graph_sha256(
            context.identities
        ),
        ontology_source_sha256=(
            ontology_source.source_sha256
        ),
        ontology_closure_sha256=(
            ontology_source.closure_sha256
        ),
        target_occurrences=targets,
        candidate_occurrences=candidates,
        available_evidence_iris=available,
        frame_ids=tuple(frame_ids),
        graph_fingerprints=MappingProxyType(
            fingerprints
        ),
        payload_json=payload,
        payload_sha256=sha256(
            payload.encode("utf-8")
        ).hexdigest(),
    )
