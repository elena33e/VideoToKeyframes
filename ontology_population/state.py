"""Grafurile populate disponibile în memoria sesiunii."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from rdflib import URIRef

from ontology.reader import OntologySource
from session_context.models import SessionContext

from .review import ReviewFrame
from .revision import GraphRevision


def _scope_key(
    context: SessionContext,
    ontology_source: OntologySource,
) -> tuple[object, ...]:
    return (
        context.session_id,
        context.source_sha256,
        ontology_source.path,
        ontology_source.rdf_format,
        ontology_source.source_sha256,
        ontology_source.closure_sha256,
    )


@dataclass
class PopulatedFrame:
    """Un cadru populat: graful generat, revizia și ultima verificare.

    Sesiunea și fereastra de revizie folosesc același obiect, deci o
    editare sau o verificare se vede în ambele, fără copii.
    """

    source: ReviewFrame
    revision: GraphRevision

    @classmethod
    def from_candidate(
        cls,
        frame: ReviewFrame,
        ontology_source: OntologySource | None,
    ) -> "PopulatedFrame":
        """Pornește revizia unui graf candidat."""
        classes = frozenset(
            URIRef(concept.iri) for concept in frame.ontology_classes
        )
        schema = None
        if ontology_source is not None:
            schema = ontology_source.effective_graph

        revision = GraphRevision(
            frame.graph,
            allowed_classes=classes,
            ontology_graph=schema,
        )
        return cls(source=frame, revision=revision)

    def record_reasoning(self, check: dict[str, Any]) -> None:
        """Păstrează ultimul rezultat al verificării logice."""
        self.source = replace(self.source, reasoning=check)


@dataclass(frozen=True)
class PopulationState:
    _scope: tuple[object, ...]
    _frames: Mapping[str, PopulatedFrame]

    def matches(
        self,
        context: SessionContext,
        ontology_source: OntologySource,
    ) -> bool:
        return self._scope == _scope_key(context, ontology_source)

    def frames_for(
        self,
        context: SessionContext,
        ontology_source: OntologySource,
    ) -> tuple[PopulatedFrame, ...]:
        if not self.matches(context, ontology_source):
            raise ValueError(
                "Grafurile populate provin din alte observații "
                "sau din altă versiune a ontologiei."
            )

        return tuple(self._frames.values())


def prepare_population_state(
    entries: Sequence[PopulatedFrame],
    *,
    context: SessionContext,
    ontology_source: OntologySource,
    previous: PopulationState | None = None,
) -> PopulationState:
    """Pregătește noua stare fără modificarea celei active.

    Nu copiază grafurile și nu modifică reviziile sau contextul.
    Apelantul activează rezultatul după înregistrarea raportului.
    """
    updated = (
        dict(previous._frames)
        if previous is not None
        and previous.matches(context, ontology_source)
        else {}
    )
    prepared = {}
    seen_frames = set()

    for entry in entries:
        frame = entry.source
        if (
            frame.analysis_id in prepared
            or frame.frame_id in seen_frames
        ):
            raise ValueError(
                "Grupul conține cadre sau analize duplicate."
            )
        seen_frames.add(frame.frame_id)

        provenance = frame.population_provenance
        context_provenance = provenance.get("context_provenance", {})

        if (
            frame.session_id != context.session_id
            or frame.frame_id not in context.frame_iris
            or frame.ontology_source_sha256
            != ontology_source.source_sha256
            or provenance.get("ontology_closure_sha256")
            != ontology_source.closure_sha256
            or context_provenance.get("observations_sha256")
            != context.source_sha256
        ):
            raise ValueError(
                "Graful populat nu corespunde sesiunii "
                "și ontologiei curente."
            )

        if entry.revision.graph.identifier != frame.graph.identifier:
            raise ValueError(
                "Revizia nu corespunde grafului populat."
            )

        prepared[frame.analysis_id] = entry

    updated.update(prepared)

    return PopulationState(
        _scope=_scope_key(context, ontology_source),
        _frames=MappingProxyType(updated),
    )