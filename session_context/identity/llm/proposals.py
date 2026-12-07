"""Propuneri de identitate între apariții, distincte de decizii."""

from collections.abc import Collection
from typing import Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    TypeAdapter,
    model_validator,
)
from rdflib import URIRef

from session_context.graph import (
    occurrence_frames,
    observation_sources_for_occurrence,
)
from session_context.models import SessionContext

from .analysis import Text
from ..models import AbsoluteIRI


_IRI = TypeAdapter(AbsoluteIRI)


class IdentityCandidateProposal(BaseModel):
    """Ipoteza că apariția de referință reprezintă aceeași entitate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reference_occurrence_iri: AbsoluteIRI
    justification: Text
    evidence_iris: tuple[AbsoluteIRI, ...]
    differences: tuple[Text, ...]
    unresolved_questions: tuple[Text, ...]

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        if not self.evidence_iris:
            raise ValueError(
                "Propunerea trebuie să citeze dovezi."
            )

        if len(self.evidence_iris) != len(set(self.evidence_iris)):
            raise ValueError(
                "Referințele dovezilor conțin duplicate."
            )

        return self


class AppearanceIdentityProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    occurrence_iri: AbsoluteIRI
    candidates: tuple[IdentityCandidateProposal, ...]
    unresolved_reason: Text | None

    @model_validator(mode="after")
    def validate_candidates(self) -> Self:
        references = tuple(
            item.reference_occurrence_iri
            for item in self.candidates
        )

        if self.occurrence_iri in references:
            raise ValueError(
                "O apariție nu poate fi propriul candidat."
            )

        if len(references) != len(set(references)):
            raise ValueError(
                "Lista candidaților conține duplicate."
            )

        if not self.candidates and self.unresolved_reason is None:
            raise ValueError(
                "Lipsa candidaților trebuie explicată, fără a declara "
                "automat existența unei entități noi."
            )

        return self


class IdentityProposals(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["proposal"] = "proposal"
    appearances: tuple[AppearanceIdentityProposal, ...]

    @model_validator(mode="after")
    def validate_appearances(self) -> Self:
        occurrences = tuple(
            item.occurrence_iri
            for item in self.appearances
        )

        if not occurrences or len(occurrences) != len(set(occurrences)):
            raise ValueError(
                "Răspunsul trebuie să conțină apariții fără duplicate."
            )

        return self


def checked_iri_set(values, label, *, required=False):
    if isinstance(values, (str, bytes)):
        raise ValueError(
            f"{label}: se așteaptă o colecție de IRI-uri."
        )

    items = tuple(
        URIRef(_IRI.validate_python(value))
        for value in values
    )

    if required and not items:
        raise ValueError(
            f"{label}: lista nu poate fi goală."
        )

    if len(items) != len(set(items)):
        raise ValueError(
            f"{label}: lista conține duplicate."
        )

    return set(items)


def check_identity_proposals(
    proposal: IdentityProposals,
    *,
    context: SessionContext,
    target_occurrences: Collection[str | URIRef],
    candidate_occurrences: Collection[str | URIRef],
    available_evidence_iris: Collection[str | URIRef],
) -> IdentityProposals:
    """Verifică acoperirea și referințele din contextul furnizat cererii.

    Nu dovedește identitatea sau relevanța semantică a justificărilor.
    Nu modifică observațiile, propunerile înregistrate ori deciziile.
    """
    proposal = IdentityProposals.model_validate(
        proposal.model_dump(mode="json")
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
    available = checked_iri_set(
        available_evidence_iris,
        "Dovezile disponibile",
    )

    graph = context.observations
    owners = occurrence_frames(context)

    if not (targets | candidates).issubset(owners):
        raise ValueError(
            "Unele apariții nu există în context."
        )

    known_sources = {
        node
        for node in graph.subjects()
        if isinstance(node, URIRef)
    }

    if not available.issubset(known_sources):
        raise ValueError(
            "Lista dovezilor conține surse necunoscute."
        )

    actual = {
        URIRef(item.occurrence_iri)
        for item in proposal.appearances
    }

    if actual != targets:
        raise ValueError(
            "Răspunsul trebuie să acopere exact aparițiile cerute."
        )

    scopes = {}

    def evidence_scope(occurrence):
        if occurrence not in scopes:
            scopes[occurrence] = observation_sources_for_occurrence(
                context,
                occurrence,
            )
        return scopes[occurrence]

    for appearance in proposal.appearances:
        occurrence = URIRef(appearance.occurrence_iri)

        for candidate in appearance.candidates:
            reference = URIRef(candidate.reference_occurrence_iri)

            if reference not in candidates:
                raise ValueError(
                    "Candidatul nu a fost inclus în contextul cererii."
                )

            if owners[reference] == owners[occurrence]:
                raise ValueError(
                    "Candidații trebuie să provină din alte cadre."
                )

            cited = {
                URIRef(iri)
                for iri in candidate.evidence_iris
            }

            if not cited.issubset(available):
                raise ValueError(
                    "Propunerea citează dovezi nefurnizate în cerere."
                )

            if (
                not cited.intersection(evidence_scope(occurrence))
                or not cited.intersection(evidence_scope(reference))
            ):
                raise ValueError(
                    "Propunerea trebuie să citeze observații "
                    "ale ambelor apariții."
                )

    return proposal
