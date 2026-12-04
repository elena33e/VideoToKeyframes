"""Legături tehnice între aparițiile observate și nodurile populate."""

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, unquote

from pydantic import TypeAdapter
from rdflib import Graph, OWL, RDF, URIRef

from session_context.identity.models import AbsoluteIRI


_IRI = TypeAdapter(AbsoluteIRI)


def source_id_from_occurrence(occurrence_iri: str) -> str:
    """Recuperează ID-ul local folosit în cererea de populare."""
    return unquote(occurrence_iri.rsplit("/", 1)[-1])


def source_individual_iri(graph_iri: str, source_id: str) -> str:
    """Rezervă un IRI în spațiul grafului curent."""
    return (
        f"{graph_iri}:instance:source:"
        f"{quote(source_id, safe='')}"
    )


def source_bindings(
    graph: Graph,
    observation: Mapping[str, Any],
    reserved_individuals: Mapping[str, str],
) -> dict[URIRef, URIRef]:
    """Returnează legăturile susținute de folosirea IRI-urilor rezervate.

    Absența unei legături nu înseamnă absența entității.
    Funcția nu stabilește identitatea între cadre.
    """
    if not isinstance(reserved_individuals, Mapping):
        raise ValueError(
            "Identificatorii rezervați trebuie să fie un dicționar."
        )

    occurrences = {}

    for entity in observation["entities"]:
        occurrence = _IRI.validate_python(entity["id"])
        source_id = source_id_from_occurrence(occurrence)

        if source_id in occurrences:
            raise ValueError(
                "Observația conține identificatori locali repetați."
            )

        occurrences[source_id] = URIRef(occurrence)

    checked_individuals = {}

    for source_id, individual_iri in reserved_individuals.items():
        if source_id not in occurrences:
            raise ValueError(
                "Un identificator rezervat indică o apariție necunoscută."
            )

        individual_iri = _IRI.validate_python(individual_iri)
        expected = source_individual_iri(
            str(graph.identifier),
            source_id,
        )

        if individual_iri != expected:
            raise ValueError(
                "Identificatorul rezervat nu corespunde "
                "apariției și grafului curent."
            )

        checked_individuals[source_id] = URIRef(individual_iri)

    used_individuals = set()

    for subject, predicate, object_ in graph:
        if predicate == OWL.sameAs:
            raise ValueError(
                "Popularea nu poate introduce owl:sameAs. "
                "Ipotezele de identitate se evaluează separat."
            )

        if isinstance(subject, URIRef):
            used_individuals.add(subject)

        # Apariția exclusiv ca obiect al rdf:type indică un tip,
        # nu folosirea identificatorului ca individ.
        if predicate != RDF.type and isinstance(object_, URIRef):
            used_individuals.add(object_)

    return {
        occurrences[source_id]: individual
        for source_id, individual in checked_individuals.items()
        if individual in used_individuals
    }