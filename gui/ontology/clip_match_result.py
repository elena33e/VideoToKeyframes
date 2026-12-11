"""Afișarea grupurilor de apariții propuse pentru un clip."""

from rdflib import Literal, RDF, RDFS, URIRef
from rdflib.term import Node

from session_context.identity.clip_matching.grouping import MatchGroup
from session_context.identity.clip_matching.matcher import MatchOccurrence
from session_context.identity.clip_matching.scoring import PropertyComparison
from session_context.identity.resolution.reasoning import ClipMatchProposals
from session_context.models import SessionContext
from reasoning.identity import IdentityGraphCheck

CHECK_LABELS = {
    "consistent": "Consistent",
    "baseline_inconsistent": "Graful comun este inconsistent",
    "compatible": "Compatibilă logic",
    "incompatible": "Incompatibilă logic",
    "error": "Eroare tehnică la verificare",
}

def local_name(term: Node) -> str:
    text = str(term)
    text = text.rsplit("#", 1)[-1]
    text = text.rsplit("/", 1)[-1]
    return text.rsplit(":", 1)[-1]


def occurrence_label(
    context: SessionContext,
    occurrence: MatchOccurrence,
) -> str:
    label = context.observations.value(occurrence.occurrence_iri, RDFS.label)
    if label is None:
        label = local_name(occurrence.occurrence_iri)

    frame_ids = []
    for frame_id in context.frame_iris:
        frame_ids.append(str(frame_id))

    if str(occurrence.frame_id) in frame_ids:
        number = frame_ids.index(str(occurrence.frame_id)) + 1
        return f"{label} [cadrul {number}]"
    return str(label)


def _values_text(values: frozenset[Node]) -> str:
    if not values:
        return "—"

    items = []
    for value in values:
        if isinstance(value, Literal):
            items.append(str(value))
        else:
            items.append(local_name(value))
    return ", ".join(sorted(items))


def _slot_name(comparison: PropertyComparison) -> str:
    if comparison.predicate == RDF.type:
        return "tip"
    return local_name(comparison.predicate)


def _comparison_line(comparison: PropertyComparison) -> str:
    left = _values_text(comparison.left_values)
    right = _values_text(comparison.right_values)
    name = _slot_name(comparison)

    if comparison.similarity is None:
        return f"      {name}: {left} | {right} · lipsă la una, nu intră în scor"
    if comparison.weight == 0.0:
        return (
            f"      {name}: {left} | {right} · nu identifică "
            "(clasă generală sau alt obiect asemănător în cadru)"
        )

    verdict = "se potrivește" if comparison.matched else "nu se potrivește"
    return (
        f"      {name}: {left} | {right} · {verdict} "
        f"(similaritate {comparison.similarity:.2f}, pondere {comparison.weight:.2f})"
    )


def group_minimums(group: MatchGroup) -> tuple[float, float]:
    """Cel mai mic scor și cea mai mică acoperire dintre legăturile grupului."""
    minimum_score = None
    minimum_coverage = None
    for link in group.links:
        if link.score is not None:
            if minimum_score is None or link.score < minimum_score:
                minimum_score = link.score
        if minimum_coverage is None or link.coverage < minimum_coverage:
            minimum_coverage = link.coverage

    if minimum_score is None or minimum_coverage is None:
        raise ValueError("Grupul nu are legături evaluate.")
    return minimum_score, minimum_coverage


def clip_group_rows(
    proposals: ClipMatchProposals,
    context: SessionContext,
) -> list[tuple[str, tuple[str, str, str]]]:
    """Rânduri pentru listă: identificatorul este poziția grupului."""
    rows = []
    for index, group in enumerate(proposals.groups):
        members = []
        for member in group.members:
            members.append(occurrence_label(context, member))

        minimum_score, minimum_coverage = group_minimums(group)
        rows.append((
            str(index),
            (
                "; ".join(members),
                f"{minimum_score:.2f}",
                f"{minimum_coverage:.2f}",
            ),
        ))
    return rows

MAX_CHECK_LINES = 20


def _limited(lines: list[str], items: list[str]) -> None:
    """Adaugă cel mult MAX_CHECK_LINES rânduri și spune câte au rămas."""
    count = 0
    for item in items:
        if count >= MAX_CHECK_LINES:
            break
        lines.append(item)
        count += 1

    if len(items) > MAX_CHECK_LINES:
        lines.append(f"    … încă {len(items) - MAX_CHECK_LINES}")


def format_clip_check(
    check: IdentityGraphCheck,
    proposals: ClipMatchProposals,
    context: SessionContext,
    selected_rows: tuple[str, ...],
    status_label: str,
) -> str:
    """Rezultatul verificării HermiT pentru grupurile selectate."""
    names = {}
    for group in proposals.groups:
        for member in group.members:
            names[str(member.individual_iri)] = occurrence_label(context, member)

    report = getattr(check, "report", None) or {}
    error = getattr(check, "error", None)
    reference = report.get("reference") or {}
    candidate = report.get("candidate") or {}

    lines = [f"Verificare HermiT · {status_label}", ""]
    lines.append(f"Grupuri verificate împreună: {len(selected_rows)}")
    for row in selected_rows:
        group = proposals.groups[int(row)]
        members = []
        for member in group.members:
            members.append(occurrence_label(context, member))
        lines.append("  • " + "; ".join(members))

    if check.status == "baseline_inconsistent":
        lines.extend([
            "",
            "Verificarea s-a oprit la graful comun, înaintea ipotezelor. "
            "Grupurile selectate nu au fost testate.",
        ])

    lines.extend(["", "Ontologia"])
    lines.append(f"  ontologia singură: {reference.get('status', '—')}")
    unsatisfiable = reference.get("unsatisfiable_classes") or []
    lines.append(f"  clase nesatisfiabile: {len(unsatisfiable)}")
    class_names = []
    for class_iri in unsatisfiable:
        class_names.append("    " + local_name(class_iri))
    _limited(lines, sorted(class_names))

    asserted = report.get("asserted_unsatisfiable_types") or []
    lines.extend(["", f"Apariții instanțiate în clase nesatisfiabile: {len(asserted)}"])
    asserted_lines = []
    for item in asserted:
        individual = str(item["individual_iri"])
        name = names.get(individual, local_name(individual))
        asserted_lines.append(f"    {name} : {local_name(item['class_iri'])}")
    _limited(lines, sorted(asserted_lines))

    messages = (
        ("ontologia singură", reference.get("inconsistency_message")),
        ("graful comun", candidate.get("inconsistency_message")),
    )
    for name, message in messages:
        if message:
            lines.extend(["", f"Mesaj HermiT ({name}):", f"  {message}"])

    if error:
        lines.extend([
            "",
            "Eroare tehnică: "
            f"{error.get('stage')} · {error.get('type')} · "
            f"{error.get('message')}",
        ])

    inferences = report.get("additional_inferences") or []
    if inferences:
        lines.extend(["", f"Inferențe noi după ipoteze: {len(inferences)}"])
        inference_lines = []
        for item in inferences:
            inference_lines.append(
                "    "
                f"{local_name(item['subject'])} "
                f"{local_name(item['predicate'])} "
                f"{local_name(item['object'])}"
            )
        _limited(lines, inference_lines)

    return "\n".join(lines)


def format_clip_group(group: MatchGroup, context: SessionContext) -> str:
    minimum_score, minimum_coverage = group_minimums(group)
    lines = [
        f"Grup de {len(group.members)} apariții · "
        f"scor minim {minimum_score:.2f} · acoperire minimă {minimum_coverage:.2f}",
        "Propunerea este generată din ABox-ul comun al clipului și nu este "
        "o decizie. Identitatea se înregistrează numai la confirmare.",
        "",
        "Apariții",
    ]
    for member in group.members:
        classes = []
        for class_iri in member.classes:
            classes.append(local_name(class_iri))
        lines.append(
            f"  • {occurrence_label(context, member)} · {', '.join(classes)}"
        )

    lines.extend(["", "Legături evaluate"])
    for link in group.links:
        left = occurrence_label(context, link.candidate.left)
        right = occurrence_label(context, link.candidate.right)
        lines.append(
            f"  {left} ↔ {right} · scor {link.score:.2f} · "
            f"acoperire {link.coverage:.2f}"
        )
        for comparison in link.comparisons:
            lines.append(_comparison_line(comparison))

    return "\n".join(lines)
