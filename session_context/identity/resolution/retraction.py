"""Retragerea deciziilor de identitate ale unei apariții."""

import json
from dataclasses import dataclass

from rdflib import URIRef

from session_context.models import SessionContext

from ..connectivity import missing_links
from ..graph import (
    CTX,
    active_decisions,
    confirmed_groups,
    decision_occurrences,
    object_for_occurrence,
    record_identity_decision,
    retract_decision,
    tracked_object_id,
)
from ..models import IdentityDecision, IdentityRetraction


@dataclass(frozen=True)
class PreparedOccurrenceRetraction:
    """Ce se scrie la retragerea unor decizii ale unei apariții.

    La ieșirea dintr-un grup confirmat, remaining conține ceilalți membri.
    Dacă este unul singur, iese și el, fiindcă nu mai are cu cine să fie
    legat. La anularea unei separări există doar retrageri.
    """

    retractions: tuple[IdentityRetraction, ...]
    reconnections: tuple[IdentityDecision, ...] = ()
    remaining: tuple[URIRef, ...] = ()
    separations: tuple[IdentityDecision, ...] = ()

@dataclass(frozen=True)
class OccurrenceSeparation:
    """Separarea dintre grupul unei apariții și alt grup.

    O apariție care nu este confirmată cu altele formează singură un grup.
    """

    others: frozenset[URIRef]
    decision_iris: tuple[URIRef, ...]


def _group_of(
    groups: tuple[frozenset[URIRef], ...],
    occurrence: URIRef,
) -> frozenset[URIRef]:
    """Grupul confirmat al apariției sau doar ea, dacă nu are unul."""
    for members in groups:
        if occurrence in members:
            return members

    return frozenset((occurrence,))


def _first_member(members: frozenset[URIRef]) -> str:
    """Cheia de ordonare a unui grup."""
    return str(min(members, key=str))


def occurrence_separations(
    context: SessionContext,
    occurrence_iri: str | URIRef,
) -> tuple[OccurrenceSeparation, ...]:
    """Grupurile de care este separat grupul apariției, în ordine stabilă."""
    groups = confirmed_groups(context)
    own_group = _group_of(groups, URIRef(occurrence_iri))

    decisions_by_group = {}
    for decision_iri in active_decisions(context, "different_objects"):
        left, right = decision_occurrences(context, decision_iri)
        if left in own_group:
            other = right
        elif right in own_group:
            other = left
        else:
            continue

        others = _group_of(groups, other)
        decisions = decisions_by_group.setdefault(others, [])
        decisions.append(decision_iri)

    separations = []
    for others in sorted(decisions_by_group, key=_first_member):
        decision_iris = sorted(decisions_by_group[others], key=str)
        separations.append(OccurrenceSeparation(
            others=others,
            decision_iris=tuple(decision_iris),
        ))

    return tuple(separations)


def _retraction_of(
    context: SessionContext,
    decision_iri: URIRef,
    decided_by: str,
    justification: str,
) -> IdentityRetraction:
    """Retragerea unei decizii, pregătită fără să fie scrisă."""
    decision_id = context.identities.value(
        decision_iri, CTX.decisionId, any=False
    )
    return IdentityRetraction(
        session_id=context.session_id,
        decision_id=str(decision_id),
        decided_by=decided_by,
        justification=justification,
    )


def prepare_separation_retraction(
    context: SessionContext,
    separation: OccurrenceSeparation,
    *,
    decided_by: str,
    justification: str,
) -> PreparedOccurrenceRetraction:
    """Pregătește anularea unei separări, fără să modifice contextul."""
    retractions = []
    for decision_iri in separation.decision_iris:
        retractions.append(_retraction_of(
            context, decision_iri, decided_by, justification,
        ))

    return PreparedOccurrenceRetraction(retractions=tuple(retractions))

def _remaining_members(
    context: SessionContext,
    tracked_iri: URIRef,
    occurrence: URIRef,
) -> list[URIRef]:
    """Membrii obiectului, fără apariția dată, în ordine stabilă."""
    remaining = []
    for member in context.identities.subjects(
        CTX.associatedObject, tracked_iri
    ):
        if member != occurrence:
            remaining.append(member)

    remaining.sort(key=str)
    return remaining


def prepare_occurrence_retraction(
    context: SessionContext,
    occurrence_iri: str | URIRef,
    *,
    decided_by: str,
    justification: str,
    separate: bool = False,
) -> PreparedOccurrenceRetraction:
    """Pregătește retragerea, fără să modifice contextul.

    Se retrag deciziile same_object active care numesc apariția. Dacă
    membrii rămași nu mai sunt legați între ei, legăturile lipsă devin
    decizii noi, pe același obiect.
    Cu separate=True, apariția este și separată de fiecare membru rămas.
    """
    occurrence = URIRef(occurrence_iri)
    tracked_iri = object_for_occurrence(context, occurrence)
    if tracked_iri is None:
        raise ValueError("Apariția nu face parte dintr-un grup confirmat.")

    graph = context.identities
    retractions = []
    kept_pairs = []

    for decision_iri in active_decisions(context, "same_object"):
        target = graph.value(decision_iri, CTX.assignedObject, any=False)
        if target != tracked_iri:
            continue

        pair = decision_occurrences(context, decision_iri)
        if occurrence not in pair:
            kept_pairs.append(pair)
            continue

        retractions.append(_retraction_of(
            context, decision_iri, decided_by, justification,
        ))

    object_id = tracked_object_id(context, tracked_iri)
    remaining = _remaining_members(context, tracked_iri, occurrence)
    decision_justification = json.dumps({
        "method": "occurrence-retraction-v1",
        "text": justification,
        "retracted_occurrence": str(occurrence),
    }, ensure_ascii=False)

    reconnections = []
    for left, right in missing_links(remaining, kept_pairs):
        reconnections.append(IdentityDecision(
            session_id=context.session_id,
            left_occurrence_iri=str(left),
            right_occurrence_iri=str(right),
            outcome="same_object",
            object_id=object_id,
            decided_by=decided_by,
            justification=decision_justification,
        ))

    separations = []
    if separate:
        for member in remaining:
            separations.append(IdentityDecision(
                session_id=context.session_id,
                left_occurrence_iri=str(occurrence),
                right_occurrence_iri=str(member),
                outcome="different_objects",
                decided_by=decided_by,
                justification=decision_justification,
            ))

    return PreparedOccurrenceRetraction(
        retractions=tuple(retractions),
        reconnections=tuple(reconnections),
        remaining=tuple(remaining),
        separations=tuple(separations),
    )


def apply_occurrence_retraction(
    context: SessionContext,
    prepared: PreparedOccurrenceRetraction,
) -> None:
    """Scrie retragerile, apoi legăturile și separările noi."""
    for retraction in prepared.retractions:
        retract_decision(context, retraction)

    for decision in prepared.reconnections + prepared.separations:
        record_identity_decision(context, decision)