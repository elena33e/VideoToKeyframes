"""Scoaterea unei apariții din obiectul urmărit căruia îi aparține."""

import json
from dataclasses import dataclass

from rdflib import URIRef

from session_context.models import SessionContext

from ..connectivity import missing_links
from ..graph import (
    CTX,
    active_decisions,
    decision_occurrences,
    object_for_occurrence,
    record_identity_decision,
    retract_decision,
    tracked_object_id,
)
from ..models import IdentityDecision, IdentityRetraction


@dataclass(frozen=True)
class PreparedOccurrenceRetraction:
    """Ce se scrie când o apariție iese din obiectul ei.

    remaining conține ceilalți membri. Dacă este unul singur, iese și el,
    fiindcă nu mai are cu cine să fie legat.
    """

    retractions: tuple[IdentityRetraction, ...]
    reconnections: tuple[IdentityDecision, ...]
    remaining: tuple[URIRef, ...]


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
) -> PreparedOccurrenceRetraction:
    """Pregătește retragerea, fără să modifice contextul.

    Se retrag deciziile same_object active care numesc apariția. Dacă
    membrii rămași nu mai sunt legați între ei, legăturile lipsă devin
    decizii noi, pe același obiect.
    """
    occurrence = URIRef(occurrence_iri)
    tracked_iri = object_for_occurrence(context, occurrence)
    if tracked_iri is None:
        raise ValueError("Apariția nu este asociată unui obiect.")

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

        decision_id = graph.value(decision_iri, CTX.decisionId, any=False)
        retractions.append(IdentityRetraction(
            session_id=context.session_id,
            decision_id=str(decision_id),
            decided_by=decided_by,
            justification=justification,
        ))

    object_id = tracked_object_id(context, tracked_iri)
    remaining = _remaining_members(context, tracked_iri, occurrence)
    reconnection_justification = json.dumps({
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
            justification=reconnection_justification,
        ))

    return PreparedOccurrenceRetraction(
        retractions=tuple(retractions),
        reconnections=tuple(reconnections),
        remaining=tuple(remaining),
    )


def apply_occurrence_retraction(
    context: SessionContext,
    prepared: PreparedOccurrenceRetraction,
) -> None:
    """Scrie retragerile, apoi legăturile dintre membrii rămași."""
    for retraction in prepared.retractions:
        retract_decision(context, retraction)

    for decision in prepared.reconnections:
        record_identity_decision(context, decision)