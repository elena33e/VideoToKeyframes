"""Afișarea grupurilor de apariții propuse pentru un clip."""

from collections.abc import Iterable, Mapping
from rdflib import Literal, RDF, RDFS, URIRef
from rdflib.term import Node

from session_context.identity.clip_matching.grouping import MatchGroup
from session_context.identity.clip_matching.matcher import MatchOccurrence
from session_context.identity.clip_matching.scoring import PropertyComparison
from session_context.identity.resolution.reasoning import ClipMatchProposals
from session_context.models import SessionContext
from reasoning.identity import IdentityGraphCheck
from ontology_population.review import ReviewFrame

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


def frame_number(
    context: SessionContext,
    frame_id: str,
) -> int | None:
    """Numărul cadrului în sesiune, începând de la 1."""
    frame_ids = []
    for known_id in context.frame_iris:
        frame_ids.append(str(known_id))

    if str(frame_id) in frame_ids:
        return frame_ids.index(str(frame_id)) + 1
    return None


def _source_label(
    context: SessionContext,
    occurrence_iri: URIRef,
    frame_id: str,
) -> str:
    """Numele apariției în observații, cu numărul cadrului."""
    label = context.observations.value(occurrence_iri, RDFS.label)
    if label is None:
        label = local_name(occurrence_iri)

    number = frame_number(context, frame_id)
    if number is None:
        return str(label)
    return f"{label} [cadrul {number}]"


def occurrence_label(
    context: SessionContext,
    occurrence: MatchOccurrence,
) -> str:
    return _source_label(
        context, occurrence.occurrence_iri, occurrence.frame_id,
    )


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


def group_minimums(group: MatchGroup) -> tuple[float | None, float | None]:
    """Cel mai mic scor și cea mai mică acoperire dintre legăturile cu scor.

    Legăturile făcute de expert nu au scor, iar acoperirea lor nu este o
    măsurătoare, deci nu intră în minim. Un grup fără nicio legătură cu scor
    întoarce (None, None).
    """
    minimum_score = None
    minimum_coverage = None
    for link in group.links:
        if link.score is None:
            continue
        if minimum_score is None or link.score < minimum_score:
            minimum_score = link.score
        if minimum_coverage is None or link.coverage < minimum_coverage:
            minimum_coverage = link.coverage
    return minimum_score, minimum_coverage


def _number_text(value: float | None) -> str:
    """Valoarea cu două zecimale, sau o liniuță când nu există."""
    if value is None:
        return "—"
    return f"{value:.2f}"

def _group_title(
    index: int,
    group: MatchGroup,
    context: SessionContext,
) -> str:
    """Titlul rândului de grup: număr, clase, câte apariții, din ce cadre."""
    class_names = set()
    numbers = set()
    for member in group.members:
        for class_iri in member.classes:
            class_names.add(local_name(class_iri))

        number = frame_number(context, member.frame_id)
        if number is not None:
            numbers.add(number)

    frame_texts = []
    for number in sorted(numbers):
        frame_texts.append(str(number))

    parts = [f"Grup {index + 1}"]
    if class_names:
        parts.append(", ".join(sorted(class_names)))
    parts.append(f"{len(group.members)} apariții")
    if frame_texts:
        parts.append("cadrele " + ", ".join(frame_texts))
    return " · ".join(parts)

def clip_group_rows(
    proposals: ClipMatchProposals,
    context: SessionContext,
) -> list[tuple[str, tuple[str, str, str]]]:
    """Rânduri pentru listă: identificatorul este poziția grupului."""
    rows = []
    for index, group in enumerate(proposals.groups):
        minimum_score, minimum_coverage = group_minimums(group)
        rows.append((
            str(index),
            (
                _group_title(index, group, context),
                _number_text(minimum_score),
                _number_text(minimum_coverage),
            ),
        ))
    return rows

def ordered_members(
    group: MatchGroup,
    context: SessionContext,
) -> list[tuple[int, MatchOccurrence]]:
    """Aparițiile grupului în ordinea cadrelor.

    Fiecare element este (poziția reală în group.members, apariția).
    """
    return _members_by_frame(group.members, context)


def _members_by_frame(
    members: tuple[MatchOccurrence, ...],
    context: SessionContext,
) -> list[tuple[int, MatchOccurrence]]:
    """Aparițiile în ordinea cadrelor, fiecare cu poziția ei reală în tuplu.

    Un cadru necunoscut sesiunii merge la coadă.
    """
    entries = []
    for position, member in enumerate(members):
        number = frame_number(context, member.frame_id)
        if number is None:
            number = len(context.frame_iris) + 1
        entries.append((number, position, member))

    # Poziția este unică, deci apariția nu ajunge niciodată comparată.
    entries.sort(key=lambda entry: (entry[0], entry[1]))

    result = []
    for _, position, member in entries:
        result.append((position, member))
    return result


def clip_member_rows(
    group: MatchGroup,
    group_index: int,
    context: SessionContext,
) -> list[tuple[str, tuple[str, str, str]]]:
    """Rândurile-copil ale unui grup, în ordinea cadrelor.

    Identificatorul este "<poziția grupului>:<poziția apariției în grup>".
    Poziția rămâne cea reală chiar dacă rândurile sunt afișate sortat,
    ca identificatorul să regăsească apariția corectă.
    """
    rows = []
    for position, member in ordered_members(group, context):
        identifier = f"{group_index}:{position}"
        rows.append((identifier, (_member_row_text(member, context), "", "")))
    return rows


def _member_row_text(member: MatchOccurrence, context: SessionContext) -> str:
    classes = []
    for class_iri in member.classes:
        classes.append(local_name(class_iri))

    label = occurrence_label(context, member)
    return f"{label} · {', '.join(classes)}"


UNGROUPED_ROW = "u"


def is_ungrouped_row(identifier: str) -> bool:
    """Rândul secțiunii „Apariții negrupate" sau un copil al ei."""
    return identifier == UNGROUPED_ROW or identifier.startswith(UNGROUPED_ROW + ":")


def clip_ungrouped_rows(
    proposals: ClipMatchProposals,
    context: SessionContext,
) -> list[tuple[str, tuple[str, str, str]]]:
    """Rândul secțiunii urmat de câte un rând pentru fiecare apariție negrupată.

    Identificatorul unei apariții este "u:<poziția în proposals.ungrouped>".
    Fără apariții negrupate lista este goală.
    """
    ungrouped = proposals.ungrouped
    if not ungrouped:
        return []

    title = f"Apariții negrupate · {len(ungrouped)}"
    rows = [(UNGROUPED_ROW, (title, "", ""))]
    for position, member in _members_by_frame(ungrouped, context):
        identifier = f"{UNGROUPED_ROW}:{position}"
        rows.append((identifier, (_member_row_text(member, context), "", "")))
    return rows


def ungrouped_text(count: int) -> str:
    """Explicația afișată când este aleasă secțiunea „Apariții negrupate"."""
    return (
        f"Apariții negrupate · {count}\n\n"
        "Aceste apariții nu fac parte din niciun grup și rămân indivizi "
        "separați. Alege una pentru a vedea cadrul și datele ei."
    )

def confirmation_text(
    pair_count: int,
    separation_count: int,
    unselected_group_count: int,
    ungrouped_count: int,
) -> str:
    """Ce se înregistrează la confirmare, arătat înainte de scriere."""
    lines = [
        "Se vor înregistra în contextul sesiunii:",
        "",
        f"Legături confirmate în grupuri: {pair_count}",
        f"Separări: {separation_count}",
    ]
    if separation_count > 0:
        lines.append(
            "Se scriu toate separările din propunere, nu doar cele ale "
            "grupurilor selectate."
        )
    lines.append(
        f"Grupuri propuse, neselectate (nu se înregistrează): "
        f"{unselected_group_count}"
    )
    lines.append(
        f"Apariții negrupate: {ungrouped_count}"
    )
    lines.append("")
    lines.append("Înregistrezi deciziile?")
    return "\n".join(lines)

def leave_group_text(
    label: str,
    remaining_count: int,
    link_count: int,
    offer_separation: bool,
) -> str:
    """Ce se schimbă când o apariție iese dintr-un grup confirmat."""
    lines = [f"„{label}” iese din grupul confirmat.", ""]

    if remaining_count < 2:
        lines.append("Grupul avea doar două apariții, deci se desface.")
    else:
        lines.append(f"Apariții care rămân în grup: {remaining_count}")
        if link_count > 0:
            lines.append(f"Legături noi între ele: {link_count}")

    lines.extend([
        "",
        "„Anulează ultima modificare” nu o va pune înapoi în grup.",
        "",
    ])

    if offer_separation:
        lines.extend([
            "O separi și de aparițiile rămase?",
            "",
            "Da: iese și nu mai este propusă lângă ele.",
            "Nu: doar iese și poate fi propusă din nou.",
        ])
    else:
        lines.append("Continui?")
    return "\n".join(lines)

def separated_group_text(
    context: SessionContext,
    members: Iterable[URIRef],
    frames: Mapping[URIRef, str],
) -> str:
    """Un grup separat, descris prin aparițiile lui, în ordinea cadrelor."""
    numbered = []
    for occurrence_iri in members:
        frame_id = frames[occurrence_iri]
        number = frame_number(context, frame_id) or 0
        label = _source_label(context, occurrence_iri, frame_id)
        numbered.append((number, label))
    numbered.sort()

    labels = []
    for _number, label in numbered:
        labels.append(label)

    text = ", ".join(labels)
    if len(labels) > 1:
        return f"Grup confirmat: {text}"
    return text


def cancel_separation_text(
    label: str,
    group_text: str,
    decision_count: int,
    in_confirmed_group: bool,
) -> str:
    """Ce se schimbă când se anulează o separare."""
    lines = [
        f"„{label}” nu mai este separată de:",
        group_text,
        "",
        f"Separări anulate: {decision_count}",
    ]
    if in_confirmed_group:
        lines.append("Anularea este valabilă pentru tot grupul ei confirmat.")

    lines.extend([
        "",
        "Aparițiile nu se unesc automat, dar pot fi grupate din nou.",
        "",
        "Continui?",
    ])
    return "\n".join(lines)

def find_review_frame(
    frames: Iterable[ReviewFrame],
    frame_id: str,
) -> ReviewFrame | None:
    """Cadrul de revizie cu identificatorul dat, dacă există."""
    for frame in frames:
        if frame.frame_id == frame_id:
            return frame
    return None


def entity_for_occurrence(
    frame: ReviewFrame,
    occurrence: MatchOccurrence,
) -> dict | None:
    """Intrarea din observația cadrului care descrie apariția dată."""
    occurrence_id = str(occurrence.occurrence_iri)
    for entity in frame.observation["entities"]:
        if entity["id"] == occurrence_id:
            return entity
    return None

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


def _manual_link_count(group: MatchGroup) -> int:
    """Câte legături din grup sunt făcute de expert, adică fără scor."""
    count = 0
    for link in group.links:
        if link.score is None:
            count += 1
    return count


def format_clip_group(group: MatchGroup, context: SessionContext) -> str:
    minimum_score, minimum_coverage = group_minimums(group)
    if minimum_score is None or minimum_coverage is None:
        summary = (
            f"Grup de {len(group.members)} apariții · "
            "fără legături evaluate automat"
        )
    else:
        summary = (
            f"Grup de {len(group.members)} apariții · "
            f"scor minim {minimum_score:.2f} · "
            f"acoperire minimă {minimum_coverage:.2f}"
        )
        # Minimul se calculează doar pe legăturile cu scor; spunem asta când
        # grupul are și legături făcute de expert.
        manual_count = _manual_link_count(group)
        if manual_count == 1:
            summary += " (doar legăturile evaluate automat; 1 făcută de expert)"
        elif manual_count > 1:
            summary += (
                " (doar legăturile evaluate automat; "
                f"{manual_count} făcute de expert)"
            )

    lines = [
        summary,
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

    lines.extend(["", "Legături"])
    for link in group.links:
        left = occurrence_label(context, link.candidate.left)
        right = occurrence_label(context, link.candidate.right)
        if link.score is None:
            lines.append(f"  {left} ↔ {right} · legătură făcută de expert")
            continue

        lines.append(
            f"  {left} ↔ {right} · scor {link.score:.2f} · "
            f"acoperire {link.coverage:.2f}"
        )
        for comparison in link.comparisons:
            lines.append(_comparison_line(comparison))

    return "\n".join(lines)
