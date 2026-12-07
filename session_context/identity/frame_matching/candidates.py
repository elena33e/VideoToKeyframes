"""Evaluarea dovezilor pentru perechi de apariții și cadre."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial

from rdflib import URIRef

from session_context.characteristics.comparison import compare_occurrences
from session_context.graph import entities_for_frame
from session_context.models import SessionContext
from session_context.type_alignment import (
    OccurrenceTypeComparison,
    OccurrenceTypeProposal,
    SessionTypeMapper,
)
from .criteria import (
    CharacteristicAssessment,
    IdentityCriteria,
    assess_identity_characteristics,
)


@dataclass(frozen=True)
class IdentityCandidateAssessment:
    """Dovezile despre o pereche, fără decizie de identitate."""

    type_comparison: OccurrenceTypeComparison
    characteristics: CharacteristicAssessment


def _assess_candidate(
    context: SessionContext,
    reference_occurrence_iri: str | URIRef,
    current_occurrence_iri: str | URIRef,
    *,
    mapper: SessionTypeMapper,
    criteria: IdentityCriteria,
    propose: Callable[[str | URIRef], OccurrenceTypeProposal],
) -> IdentityCandidateAssessment:
    comparison = compare_occurrences(
        context,
        reference_occurrence_iri,
        current_occurrence_iri,
        identity_names=criteria.characteristics,
    )

    type_comparison = mapper.compare(
        propose(reference_occurrence_iri),
        propose(current_occurrence_iri),
    )

    characteristics = assess_identity_characteristics(
        comparison,
        criteria=criteria,
    )

    return IdentityCandidateAssessment(
        type_comparison=type_comparison,
        characteristics=characteristics,
    )


def assess_identity_candidate(
    context: SessionContext,
    reference_occurrence_iri: str | URIRef,
    current_occurrence_iri: str | URIRef,
    *,
    mapper: SessionTypeMapper,
    criteria: IdentityCriteria,
    language: str | None = None,
) -> IdentityCandidateAssessment:
    """Examinează perechea păstrând toate alternativele și dovezile.

    Propunerile lexicale nu autorizează singure asocierea automată.
    """
    return _assess_candidate(
        context,
        reference_occurrence_iri,
        current_occurrence_iri,
        mapper=mapper,
        criteria=criteria,
        propose=partial(
            mapper.propose,
            context,
            language=language,
        ),
    )


def assess_frame_candidates(
    context: SessionContext,
    reference_frame_id: str,
    current_frame_id: str,
    *,
    mapper: SessionTypeMapper,
    criteria_by_occurrence: Mapping[URIRef, IdentityCriteria],
    language: str | None = None,
) -> dict[URIRef, tuple[IdentityCandidateAssessment, ...]]:
    """Compară toate perechile selectate, reutilizând propunerile de tip.

    Dicționarul de propuneri există numai pe durata acestui apel.
    """
    if (
        reference_frame_id == current_frame_id
        or reference_frame_id not in context.frame_iris
        or current_frame_id not in context.frame_iris
    ):
        raise ValueError(
            "Alege două cadre distincte existente în context."
        )

    references = entities_for_frame(context, reference_frame_id)
    current = entities_for_frame(context, current_frame_id)
    selected_criteria = dict(criteria_by_occurrence)

    if not set(selected_criteria).issubset(set(current)):
        raise ValueError(
            "Criteriile indică apariții care nu aparțin "
            "cadrului comparat."
        )

    if any(
        not isinstance(criteria, IdentityCriteria)
        for criteria in selected_criteria.values()
    ):
        raise ValueError(
            "Criteriile trebuie să fie instanțe IdentityCriteria."
        )

    proposals: dict[URIRef, OccurrenceTypeProposal] = {}

    def propose(occurrence: str | URIRef) -> OccurrenceTypeProposal:
        key = URIRef(occurrence)

        if key not in proposals:
            proposals[key] = mapper.propose(
                context,
                occurrence,
                language=language,
            )

        return proposals[key]

    return {
        occurrence: tuple(
            _assess_candidate(
                context,
                reference,
                occurrence,
                mapper=mapper,
                criteria=selected_criteria[occurrence],
                propose=propose,
            )
            for reference in references
        )
        for occurrence in current
        if occurrence in selected_criteria
    }
