"""Grafurile populate disponibile în memoria sesiunii."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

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


@dataclass(frozen=True)
class PopulatedFrame:
    """Metadatele generării și revizia curentă folosită de interfață."""

    source: ReviewFrame
    revision: GraphRevision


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
    frames: Sequence[ReviewFrame],
    revisions: Mapping[str, GraphRevision],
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

    for frame in frames:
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

        revision = revisions.get(frame.analysis_id)
        if (
            not isinstance(revision, GraphRevision)
            or revision.graph.identifier != frame.graph.identifier
        ):
            raise ValueError(
                "Revizia nu corespunde grafului populat."
            )

        prepared[frame.analysis_id] = PopulatedFrame(
            source=frame,
            revision=revision,
        )

    updated.update(prepared)

    return PopulationState(
        _scope=_scope_key(context, ontology_source),
        _frames=MappingProxyType(updated),
    )