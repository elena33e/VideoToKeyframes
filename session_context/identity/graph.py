"""Înregistrarea deciziilor manuale în graful de identitate."""

from rdflib import (
    DCTERMS,
    RDF,
    XSD,
    Graph,
    Literal,
    Namespace,
    URIRef,
)
from rdflib.term import Node

from interpretation.config import OBSERVATION_NAMESPACE

from .models import (
    IdentityDecision,
    IdentityOutcome,
    IdentityRetraction,
    TrackedObject,
)
from ..models import SessionContext


CTX = Namespace(OBSERVATION_NAMESPACE)
Triple = tuple[URIRef, URIRef, Node]
SAME_FRAME_MESSAGE = "Două apariții din același cadru nu pot fi în același grup."


def _node(
    context: SessionContext,
    kind: str,
    identifier: str,
) -> URIRef:
    return URIRef(
        f"{context.identities_iri}/{kind}/{identifier}"
    )


def _require_occurrence(
    context: SessionContext,
    occurrence: URIRef,
) -> URIRef:
    """Verifică apariția și întoarce cadrul ei."""
    graph = context.observations

    if (occurrence, RDF.type, CTX.EntityObservation) not in graph:
        raise ValueError(
            "Apariția nu există în observațiile sesiunii."
        )

    frames = {
        frame
        for image in graph.subjects(CTX.entities, occurrence)
        for analysis in graph.subjects(CTX.observation, image)
        for frame in graph.subjects(CTX.observation, analysis)
        if frame in context.frame_iris.values()
    }

    if len(frames) != 1:
        raise ValueError(
            "Apariția trebuie să aparțină unui singur cadru al sesiunii."
        )

    return next(iter(frames))


def _check_distinct_frames(
    context: SessionContext,
    members: set[URIRef],
) -> None:
    """Refuză două apariții din același cadru pentru un obiect."""
    frames = set()
    for member in members:
        frame = _require_occurrence(context, member)
        if frame in frames:
            raise ValueError(SAME_FRAME_MESSAGE)
        frames.add(frame)


def _check_subject(
    graph: Graph,
    node: URIRef,
    triples: set[Triple],
) -> None:
    existing = set(graph.triples((node, None, None)))

    if existing and existing != triples:
        raise ValueError(
            "Identificatorul este folosit pentru altă înregistrare."
        )


def _assigned_object(
    context: SessionContext,
    occurrence: URIRef,
) -> URIRef | None:
    graph = context.identities
    targets = set(
        graph.objects(occurrence, CTX.associatedObject)
    )

    if not targets:
        return None

    if len(targets) != 1:
        raise ValueError(
            "Apariția are mai multe identități active."
        )

    target = next(iter(targets))

    if (
        not isinstance(target, URIRef)
        or (target, RDF.type, CTX.TrackedObject) not in graph
        or (
            target,
            CTX.sessionId,
            Literal(context.session_id),
        ) not in graph
    ):
        raise ValueError(
            "Asocierea indică un obiect urmărit invalid."
        )

    return target


def object_for_occurrence(
    context: SessionContext,
    occurrence_iri: str | URIRef,
) -> URIRef | None:
    occurrence = URIRef(occurrence_iri)
    _require_occurrence(context, occurrence)

    return _assigned_object(context, occurrence)

def confirmed_groups(
    context: SessionContext,
) -> tuple[frozenset[URIRef], ...]:
    """Aparițiile fiecărui grup confirmat, în ordine stabilă."""
    members_by_object = {}
    for occurrence, tracked_iri in context.identities.subject_objects(
        CTX.associatedObject
    ):
        members = members_by_object.setdefault(tracked_iri, set())
        members.add(occurrence)

    groups = []
    for tracked_iri in sorted(members_by_object, key=str):
        members = members_by_object[tracked_iri]
        groups.append(frozenset(members))

    return tuple(groups)

def tracked_object_id(
    context: SessionContext,
    tracked_iri: URIRef,
) -> str:
    """Identificatorul unui obiect urmărit."""
    identifier = context.identities.value(
        tracked_iri, CTX.objectId, any=False
    )
    if not isinstance(identifier, Literal):
        raise ValueError("Identificator de obiect invalid.")

    return str(identifier)


def _record_triples(
    node: URIRef,
    properties: dict[URIRef, Node],
) -> set[Triple]:
    """Tripletele unui nod, câte una pentru fiecare proprietate."""
    triples: set[Triple] = set()
    for predicate, value in properties.items():
        triples.add((node, predicate, value))

    return triples


def _object_triples(
    context: SessionContext,
    tracked: TrackedObject,
) -> set[Triple]:
    """Tripletele nodului unui obiect urmărit."""
    node = _node(context, "objects", tracked.object_id)

    properties: dict[URIRef, Node] = {
        RDF.type: CTX.TrackedObject,
        CTX.sessionId: Literal(tracked.session_id),
        CTX.objectId: Literal(tracked.object_id),
        DCTERMS.created: Literal(
            tracked.created_at,
            datatype=XSD.dateTime,
        ),
    }

    return _record_triples(node, properties)


def _decision_triples(
    context: SessionContext,
    decision: IdentityDecision,
    assigned_object: URIRef | None,
) -> set[Triple]:
    """Tripletele nodului deciziei."""
    node = _node(context, "decisions", decision.decision_id)

    properties: dict[URIRef, Node] = {
        RDF.type: CTX.IdentityDecision,
        CTX.sessionId: Literal(decision.session_id),
        CTX.decisionId: Literal(decision.decision_id),
        CTX.leftOccurrence: URIRef(decision.left_occurrence_iri),
        CTX.rightOccurrence: URIRef(decision.right_occurrence_iri),
        CTX.identityOutcome: Literal(decision.outcome),
        CTX.decidedBy: Literal(decision.decided_by),
        CTX.justification: Literal(decision.justification),
        DCTERMS.created: Literal(
            decision.created_at,
            datatype=XSD.dateTime,
        ),
    }

    if assigned_object is not None:
        properties[CTX.assignedObject] = assigned_object

    return _record_triples(node, properties)


def _retraction_triples(
    context: SessionContext,
    retraction: IdentityRetraction,
) -> set[Triple]:
    """Tripletele nodului unei retrageri."""
    node = _node(context, "retractions", retraction.retraction_id)
    decision_iri = _node(context, "decisions", retraction.decision_id)

    properties: dict[URIRef, Node] = {
        RDF.type: CTX.IdentityRetraction,
        CTX.sessionId: Literal(retraction.session_id),
        CTX.retractionId: Literal(retraction.retraction_id),
        CTX.retractedDecision: decision_iri,
        CTX.decidedBy: Literal(retraction.decided_by),
        CTX.justification: Literal(retraction.justification),
        DCTERMS.created: Literal(
            retraction.created_at,
            datatype=XSD.dateTime,
        ),
    }

    return _record_triples(node, properties)


def _is_retracted(
    context: SessionContext,
    decision_iri: URIRef,
) -> bool:
    """Adevărat dacă o retragere indică decizia dată."""
    retraction = context.identities.value(
        predicate=CTX.retractedDecision,
        object=decision_iri,
    )
    return retraction is not None


def active_decisions(
    context: SessionContext,
    outcome: IdentityOutcome,
) -> list[URIRef]:
    """Deciziile cu rezultatul dat care nu au fost retrase."""
    graph = context.identities

    active = []
    for decision_iri in graph.subjects(
        CTX.identityOutcome, Literal(outcome)
    ):
        if not _is_retracted(context, decision_iri):
            active.append(decision_iri)

    return active

def active_identity_graph(context: SessionContext) -> Graph:
    """Copia grafului de identitate, fără decizii retrase și retrageri."""
    source = context.identities

    excluded = set()
    for retraction_iri, decision_iri in source.subject_objects(
        CTX.retractedDecision
    ):
        excluded.add(retraction_iri)
        excluded.add(decision_iri)

    active = Graph()
    for prefix, namespace in source.namespaces():
        active.bind(prefix, namespace)

    for triple in source:
        if triple[0] not in excluded:
            active.add(triple)

    return active


def decision_occurrences(
    context: SessionContext,
    decision_iri: URIRef,
) -> tuple[URIRef, URIRef]:
    """Cele două apariții numite de o decizie."""
    graph = context.identities
    left = graph.value(decision_iri, CTX.leftOccurrence, any=False)
    right = graph.value(decision_iri, CTX.rightOccurrence, any=False)

    if not isinstance(left, URIRef) or not isinstance(right, URIRef):
        raise ValueError(
            "Decizia de identitate conține apariții invalide."
        )

    return left, right


def _supported_associations(
    context: SessionContext,
    decisions: list[URIRef],
) -> set[Triple]:
    """Asocierile care rezultă din deciziile same_object date."""
    graph = context.identities

    associations: set[Triple] = set()
    for decision_iri in decisions:
        target = graph.value(decision_iri, CTX.assignedObject, any=False)
        left, right = decision_occurrences(context, decision_iri)

        associations.add((left, CTX.associatedObject, target))
        associations.add((right, CTX.associatedObject, target))

    return associations


def record_identity_decision(
    context: SessionContext,
    decision: IdentityDecision,
    *,
    new_object: TrackedObject | None = None,
) -> URIRef:
    if decision.session_id != context.session_id:
        raise ValueError(
            "Decizia aparține altei sesiuni."
        )

    if new_object is not None and (
        decision.outcome != "same_object"
        or new_object.session_id != context.session_id
        or new_object.object_id != decision.object_id
    ):
        raise ValueError(
            "Obiectul nou este incompatibil cu decizia."
        )

    left = URIRef(decision.left_occurrence_iri)
    right = URIRef(decision.right_occurrence_iri)

    _require_occurrence(context, left)
    _require_occurrence(context, right)

    graph = context.identities
    decision_iri = _node(
        context, "decisions", decision.decision_id
    )

    if _is_retracted(context, decision_iri):
        raise ValueError(
            "Decizia a fost retrasă și nu mai poate fi înregistrată."
        )

    pending: set[Triple] = set()
    target: URIRef | None = None

    left_object = _assigned_object(context, left)
    right_object = _assigned_object(context, right)

    if decision.outcome == "same_object":
        if decision.object_id is None:
            raise ValueError(
                "Lipsește identificatorul obiectului urmărit."
            )

        target = _node(
            context, "objects", decision.object_id
        )

        if new_object is not None:
            object_triples = _object_triples(context, new_object)

            _check_subject(
                graph, target, object_triples
            )
            pending.update(object_triples)

        elif (
            (target, RDF.type, CTX.TrackedObject) not in graph
            or (
                target,
                CTX.sessionId,
                Literal(context.session_id),
            ) not in graph
            or (
                target,
                CTX.objectId,
                Literal(decision.object_id),
            ) not in graph
        ):
            raise ValueError(
                "Obiectul urmărit nu există în această sesiune."
            )

        if any(
            assigned is not None and assigned != target
            for assigned in (left_object, right_object)
        ):
            raise ValueError(
                "O apariție face deja parte din alt grup confirmat."
            )

        members = set(
            graph.subjects(CTX.associatedObject, target)
        ) | {left, right}

        _check_distinct_frames(context, members)

        for rejected in active_decisions(context, "different_objects"):
            pair = set(decision_occurrences(context, rejected))

            if pair <= members:
                raise ValueError(
                    "Grupul conține apariții pe care le-ai separat anterior."
                )

        pending.update({
            (left, CTX.associatedObject, target),
            (right, CTX.associatedObject, target),
        })

    elif (
        decision.outcome == "different_objects"
        and left_object is not None
        and left_object == right_object
    ):
        raise ValueError(
            "Aparițiile sunt deja în același grup confirmat."
        )

    decision_triples = _decision_triples(context, decision, target)

    _check_subject(
        graph, decision_iri, decision_triples
    )
    pending.update(decision_triples)

    # Adăugăm triplele după verificarea tuturor condițiilor.
    for triple in pending:
        graph.add(triple)

    return decision_iri



def retract_decision(
    context: SessionContext,
    retraction: IdentityRetraction,
) -> URIRef:
    """Retrage o decizie, fără să o șteargă din graf."""
    if retraction.session_id != context.session_id:
        raise ValueError(
            "Retragerea aparține altei sesiuni."
        )

    graph = context.identities
    decision_iri = _node(
        context, "decisions", retraction.decision_id
    )

    if (decision_iri, RDF.type, CTX.IdentityDecision) not in graph:
        raise ValueError(
            "Decizia nu există în această sesiune."
        )

    if _is_retracted(context, decision_iri):
        raise ValueError(
            "Decizia a fost deja retrasă."
        )

    retraction_iri = _node(
        context, "retractions", retraction.retraction_id
    )
    retraction_triples = _retraction_triples(context, retraction)

    _check_subject(
        graph, retraction_iri, retraction_triples
    )

    remaining = []
    for active in active_decisions(context, "same_object"):
        if active != decision_iri:
            remaining.append(active)

    supported = _supported_associations(context, remaining)

    unsupported = []
    for association in graph.triples(
        (None, CTX.associatedObject, None)
    ):
        if association not in supported:
            unsupported.append(association)

    # Modificăm graful după verificarea tuturor condițiilor.
    for triple in retraction_triples:
        graph.add(triple)

    for association in unsupported:
        graph.remove(association)

    return retraction_iri