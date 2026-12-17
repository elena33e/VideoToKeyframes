"""Citirea caracteristicilor unei apariții din observațiile sesiunii."""

from dataclasses import dataclass
from unicodedata import normalize

from rdflib import (
    RDF,
    RDFS,
    XSD,
    Literal,
    Namespace,
    URIRef,
)

from interpretation.config import OBSERVATION_NAMESPACE

from ..graph import entities_for_frame
from ..models import SessionContext


CTX = Namespace(OBSERVATION_NAMESPACE)


def _text(value: str) -> str:
    return " ".join(normalize("NFC", value).split())


@dataclass(frozen=True)
class CharacteristicEvidence:
    iri: URIRef
    name: str
    value: str
    uncertain: bool | None

def characteristics_for_occurrence(
    context: SessionContext,
    occurrence: URIRef,
) -> tuple[CharacteristicEvidence, ...]:
    graph = context.observations

    frames = [
        frame_id
        for frame_id in context.frame_iris
        if occurrence in entities_for_frame(context, frame_id)
    ]

    if (
        len(frames) != 1
        or (occurrence, RDF.type, CTX.EntityObservation) not in graph
    ):
        raise ValueError(
            "Apariția nu aparține unui singur cadru al sesiunii."
        )

    result = []

    for node in sorted(
        set(graph.objects(occurrence, CTX.characteristics)),
        key=str,
    ):
        if (
            not isinstance(node, URIRef)
            or (
                node,
                RDF.type,
                CTX.CharacteristicObservation,
            ) not in graph
        ):
            raise ValueError("Caracteristică RDF invalidă.")

        fields = []

        for predicate in (RDFS.label, CTX.characteristicValue):
            values = set(graph.objects(node, predicate))

            if len(values) != 1:
                raise ValueError(
                    "Caracteristica trebuie să aibă un nume și o valoare."
                )

            value = next(iter(values))

            if (
                not isinstance(value, Literal)
                or not isinstance(value.toPython(), str)
                or not _text(str(value))
            ):
                raise ValueError(
                    "Numele și valoarea trebuie să fie texte nevide."
                )

            fields.append(str(value))

        markers = set(graph.objects(node, CTX.uncertain))
        uncertain: bool | None = None

        if markers:
            marker = next(iter(markers))

            if (
                len(markers) != 1
                or not isinstance(marker, Literal)
                or marker.datatype != XSD.boolean
                or type(marker.toPython()) is not bool
            ):
                raise ValueError("Marcaj de incertitudine invalid.")

            uncertain = marker.toPython()

        result.append(CharacteristicEvidence(
            iri=node,
            name=fields[0],
            value=fields[1],
            uncertain=uncertain,
        ))

    return tuple(result)
