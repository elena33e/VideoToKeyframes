import json

from rdflib import DCTERMS, Graph, RDFS, URIRef

from session_context.graph import OBS
from session_context.identity.resolution.reasoning import IdentityReasoningResult


CHECK_LABELS = {
    "consistent": "Consistent",
    "baseline_inconsistent": "Graful comun este inconsistent",
    "compatible": "Compatibilă logic",
    "incompatible": "Incompatibilă logic",
    "error": "Eroare tehnică la verificare",
}

def _read_observations(result: IdentityReasoningResult) -> Graph:
    payload = json.loads(result.generation.request.payload_json)
    return Graph().parse(data=payload["observations_turtle"], format="turtle")


def _occurrence_label(observations: Graph, iri) -> str:
    node = URIRef(iri)
    label = observations.value(node, RDFS.label)
    frame_path = OBS.observation / OBS.observation / OBS.entities
    frame = next(observations.subjects(frame_path, node), None)
    frame_id = observations.value(frame, OBS.frameId) if frame is not None else None
    local_id = str(node).rsplit("/", 1)[-1]
    return f"{label or local_id} [{frame_id or '?'} / {local_id}]"


def identity_candidate_rows(result: IdentityReasoningResult):
    observations = _read_observations(result)
    for index, candidate in enumerate(result.candidates):
        if candidate.check is not None and candidate.check.status == "compatible":
            left, right = candidate.occurrences
            yield str(index), (
                _occurrence_label(observations, left),
                _occurrence_label(observations, right),
            )


def format_identity_result(result: IdentityReasoningResult) -> str:
    observations = _read_observations(result)

    def occurrence_label(iri):
        return _occurrence_label(observations, iri)

    def evidence_label(iri):
        node = URIRef(iri)
        label = (
            observations.value(node, RDFS.label)
            or observations.value(node, OBS.relationLabel)
            or observations.value(node, DCTERMS.description)
        )
        value = observations.value(node, OBS.characteristicValue)
        if label is None:
            return str(iri)
        detail = f"{label} = {value}" if value is not None else str(label)
        return f"{detail} ({iri})"

    checks = {
        tuple(map(str, item.occurrences)): item
        for item in result.candidates
    }
    lines = [
        f"Graful comun · {CHECK_LABELS[result.baseline.status]}",
        f"Motor de verificare · {result.engine}",
        "Rezultatele descriu versiunile grafurilor din momentul analizei.",
    ]

    for appearance in result.generation.proposals.appearances:
        target = occurrence_label(appearance.occurrence_iri)
        lines.extend(["", f"Apariție analizată · {target}"])
        if appearance.unresolved_reason:
            lines.append(f"  Motiv de incertitudine · {appearance.unresolved_reason}")

        for candidate in appearance.candidates:
            pair = (appearance.occurrence_iri, candidate.reference_occurrence_iri)
            item = checks[pair]

            if item.check is not None:
                verdict = CHECK_LABELS[item.check.status]
            elif item.missing_bindings:
                missing = ", ".join(map(occurrence_label, item.missing_bindings))
                verdict = f"Neverificată · lipsește individul populat pentru {missing}"
            else:
                verdict = "Neverificată · verificarea grafului comun a blocat analiza"

            reference = occurrence_label(candidate.reference_occurrence_iri)
            lines.extend([
                f"  Candidat · {reference}",
                f"  Verdict · {verdict}",
                f"  Justificare · {candidate.justification}",
                "  Dovezi",
            ])
            lines.extend(f"    • {evidence_label(iri)}" for iri in candidate.evidence_iris)

            if candidate.differences:
                lines.append("  Diferențe")
                lines.extend(f"    • {text}" for text in candidate.differences)

            if candidate.unresolved_questions:
                lines.append("  Întrebări deschise")
                lines.extend(f"    • {text}" for text in candidate.unresolved_questions)

    return "\n".join(lines)