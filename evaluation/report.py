"""Raportul evaluării: dicționar pentru JSON și pagină HTML pentru citit."""

import html
from pathlib import Path, PureWindowsPath

from ontology.names import local_name

from .frame_gold import FrameGold, GoldObject
from .identity_metrics import (
    AlignedAppearance,
    GroupEvaluation,
    PairEvaluation,
)
from .matcher_diagnosis import STAGES, PairDiagnosis, stage_counts
from .population_load import PredictedEntity
from .population_metrics import HierarchicalScores, PopulationEvaluation, Scores


POPULATION_VARIANTS = (
    ("original_strict", "Model · clasă identică"),
    ("original_hierarchical", "Model · clasă înrudită"),
    ("revised_strict", "Revizie (control) · clasă identică"),
    ("revised_hierarchical", "Revizie (control) · clasă înrudită"),
)

IDENTITY_VARIANTS = (
    ("matcher_all", "Matcher · toate aparițiile aliniate"),
    ("matcher_unambiguous", "Matcher · doar alinieri neambigue"),
    ("same_class_all", "Bază: aceeași clasă · toate"),
    ("same_class_unambiguous", "Bază: aceeași clasă · neambigue"),
)
GROUP_VARIANTS = (
    ("groups_all", "Grupuri · toate aparițiile aliniate"),
    ("groups_unambiguous", "Grupuri · doar alinieri neambigue"),
)

MAX_PAIR_ERRORS = 300


def _class_names(classes) -> list[str]:
    names = []
    for class_iri in classes:
        names.append(local_name(class_iri))
    return names


def scores_dict(scores: Scores) -> dict:
    return {
        "tp": scores.true_positives,
        "fp": scores.false_positives,
        "fn": scores.false_negatives,
        "precision": scores.precision,
        "recall": scores.recall,
        "f1": scores.f1,
    }


def hierarchical_dict(scores: HierarchicalScores) -> dict:
    return {
        "shared": scores.shared,
        "predicted": scores.predicted,
        "gold": scores.gold,
        "precision": scores.precision,
        "recall": scores.recall,
        "f1": scores.f1,
    }


def _gold_dict(gold: GoldObject) -> dict:
    return {
        "object_id": gold.object_id,
        "class": gold.class_name,
        "optional": gold.optional,
        "line": gold.line,
        "values": list(gold.values),
    }


def _entity_dict(entity: PredictedEntity) -> dict:
    occurrence = None
    if entity.occurrence_iri is not None:
        occurrence = str(entity.occurrence_iri)
    return {
        "label": entity.label,
        "classes": _class_names(entity.classes),
        "values": _class_names(entity.values),
        "occurrence": occurrence,
    }


def _increment(counter: dict, key: str, field: str) -> None:
    if key not in counter:
        counter[key] = {"found": 0, "missed": 0}
    counter[key][field] = counter[key][field] + 1


def population_section(
    evaluation: PopulationEvaluation,
    gold: FrameGold,
) -> dict:
    by_gold_class = {}
    spurious_by_class = {}
    frames = []

    for frame in evaluation.frames:
        matched = []
        for gold_object, entity in frame.matched:
            _increment(by_gold_class, gold_object.class_name, "found")
            matched.append({
                "gold": _gold_dict(gold_object),
                "predicted": _entity_dict(entity),
            })

        missed = []
        for gold_object in frame.missed:
            _increment(by_gold_class, gold_object.class_name, "missed")
            missed.append(_gold_dict(gold_object))

        spurious = []
        for entity in frame.spurious:
            key = ", ".join(_class_names(entity.classes))
            if key == "":
                key = "(fără clasă)"
            spurious_by_class[key] = spurious_by_class.get(key, 0) + 1
            spurious.append(_entity_dict(entity))

        ignored = []
        for entity in frame.ignored:
            ignored.append(_entity_dict(entity))

        frames.append({
            "frame_id": frame.frame_id,
            "frame": gold.frame_names.get(frame.frame_id, frame.frame_id),
            "image_path": gold.image_paths.get(frame.frame_id),
            "tp": len(frame.matched),
            "fp": len(frame.spurious),
            "fn": len(frame.missed),
            "matched": matched,
            "missed": missed,
            "spurious": spurious,
            "ignored": ignored,
        })

    by_group = {}
    for group in evaluation.by_group:
        by_group[group] = scores_dict(evaluation.by_group[group])

    hierarchical = None
    if evaluation.hierarchical is not None:
        hierarchical = hierarchical_dict(evaluation.hierarchical)

    values = None
    if evaluation.values is not None:
        values = scores_dict(evaluation.values)

    return {
        "scores": scores_dict(evaluation.scores),
        "by_group": by_group,
        "hierarchical": hierarchical,
        "values": values,
        "frames_evaluated": len(evaluation.frames),
        "annotated_without_population": list(
            evaluation.annotated_without_population
        ),
        "by_gold_class": by_gold_class,
        "spurious_by_predicted_class": spurious_by_class,
        "frames": frames,
    }


def _appearance_dict(appearance: AlignedAppearance) -> dict:
    return {
        "frame": appearance.frame,
        "label": appearance.label,
        "object_id": appearance.object_id,
        "classes": _class_names(appearance.classes),
        "ambiguous": appearance.ambiguous,
    }


def group_section(evaluation: GroupEvaluation) -> dict:
    mixed = []
    for members in evaluation.mixed_groups:
        described = []
        for member in members:
            described.append(_appearance_dict(member))
        mixed.append(described)

    return {
        "appearances": evaluation.appearances,
        "entities": evaluation.entities,
        "groups": evaluation.groups,
        "recognized": evaluation.recognized,
        "uniform": evaluation.uniform,
        "recognized_scores": scores_dict(evaluation.recognized_scores),
        "uniform_precision": evaluation.uniform_precision,
        "mixed_groups": mixed,
    }


def identity_section(
    evaluations: dict[str, PairEvaluation],
    aligned: tuple[AlignedAppearance, ...],
    group_count: int,
    settings: dict,
    group_views: dict[str, GroupEvaluation] | None = None,
) -> dict:
    ambiguous = 0
    for appearance in aligned:
        if appearance.ambiguous:
            ambiguous = ambiguous + 1

    results = {}
    for name in evaluations:
        evaluation = evaluations[name]
        errors = []
        for error in evaluation.errors[:MAX_PAIR_ERRORS]:
            errors.append({
                "kind": error.kind,
                "left": _appearance_dict(error.left),
                "right": _appearance_dict(error.right),
            })
        results[name] = {
            "appearances": evaluation.appearances,
            "scores": scores_dict(evaluation.scores),
            "errors_total": len(evaluation.errors),
            "errors": errors,
        }

    groups = {}
    if group_views is not None:
        for name in group_views:
            groups[name] = group_section(group_views[name])

    return {
        "aligned_appearances": len(aligned),
        "ambiguous_appearances": ambiguous,
        "matcher_groups": group_count,
        "settings": settings,
        "results": results,
        "groups": groups,
    }

def _class_pair_label(left: AlignedAppearance, right: AlignedAppearance) -> str:
    left_name = "+".join(sorted(_class_names(left.classes)))
    right_name = "+".join(sorted(_class_names(right.classes)))
    names = sorted((left_name, right_name))
    return names[0] + " | " + names[1]


def _diagnosis_order(entry: dict) -> tuple:
    return (
        STAGES.index(entry["stage"]),
        entry["classes"],
        entry["left"]["frame"],
        entry["left"]["label"],
        entry["right"]["frame"],
        entry["right"]["label"],
    )


def diagnosis_section(
    diagnoses: tuple[PairDiagnosis, ...],
    excluded_pairs: int,
) -> dict:
    by_class_pair = {}
    pairs = []

    for diagnosis in diagnoses:
        label = _class_pair_label(diagnosis.left, diagnosis.right)
        if label not in by_class_pair:
            counts = {}
            for stage in STAGES:
                counts[stage] = 0
            by_class_pair[label] = counts
        by_class_pair[label][diagnosis.stage] = (
            by_class_pair[label][diagnosis.stage] + 1
        )
        pairs.append({
            "stage": diagnosis.stage,
            "detail": diagnosis.detail,
            "score": diagnosis.score,
            "coverage": diagnosis.coverage,
            "classes": label,
            "left": _appearance_dict(diagnosis.left),
            "right": _appearance_dict(diagnosis.right),
        })
    pairs.sort(key=_diagnosis_order)

    return {
        "note": (
            "Perechi pozitive între aparițiile aliniate neambigue (cadre "
            "diferite, același object_id). Fiecare pereche primește prima "
            "etapă a fluxului la care nu mai înaintează. Perechile cu o "
            "apariție ambiguă sunt doar numărate."
        ),
        "pairs_total": len(diagnoses),
        "excluded_pairs": excluded_pairs,
        "stages": stage_counts(diagnoses),
        "by_class_pair": by_class_pair,
        "pairs": pairs,
    }


def build_report(
    *,
    session_id: str,
    created_at: str,
    git_commit: str | None,
    inputs: dict,
    gold: FrameGold,
    population: dict[str, PopulationEvaluation],
    identity: dict | None,
) -> dict:
    sections = {}
    for name in population:
        sections[name] = population_section(population[name], gold)

    return {
        "report_version": 1,
        "session_id": session_id,
        "created_at": created_at,
        "git_commit": git_commit,
        "inputs": inputs,
        "rules": {
            "population": (
                "Lanțul VLM + LLM pe cadru, față de foaie: toți indivizii "
                "creați de model. Potrivire unu la unu, maximă; în varianta "
                "ierarhică întâi potrivirile exacte, apoi clasele înrudite, "
                "cu hP/hR (Kiritchenko et al.) pe mulțimile de strămoși. "
                "Obiectele marcate '?' nu sunt nici ratări, nici predicții "
                "în plus. Grupurile sunt superclasele directe din ontologie. "
                "Valorile se compară doar pe perechile potrivite. "
                "Micro-medie pe cadrele adnotate și populate."
            ),
            "identity": (
                "Perechi de apariții din cadre diferite, aliniate cu foaia "
                "pe graful revizuit, cu regula de clasă înrudită. Același "
                                "object_id înseamnă același obiect. Vederea pe grupuri "
                "(Castano et al. 2009, §7.3): entitate = aparițiile cu "
                "același object_id, doar cu cel puțin două apariții; grup "
                "recunoscut = coincide exact cu o entitate; grup uniform = "
                "toți membrii au același object_id."
            ),
        },
        "frames_annotated": len(gold.annotated_frame_ids),
        "population": sections,
        "identity": identity,
    }


# ---------------------------------------------------------------- HTML


def _escape(value) -> str:
    if value is None:
        return ""
    return html.escape(str(value))


def _number(value) -> str:
    if value is None:
        return "—"
    return f"{value:.3f}"


def _image_uri(text: str | None) -> str | None:
    if not text:
        return None
    windows = PureWindowsPath(text)
    try:
        if windows.drive:
            return windows.as_uri()
        local = Path(text)
        if local.is_absolute():
            return local.as_uri()
    except ValueError:
        return None
    return None


STYLE = """
body { font-family: Segoe UI, Arial, sans-serif; margin: 24px; color: #222; }
h1 { font-size: 22px; } h2 { font-size: 18px; margin-top: 32px; }
h3 { font-size: 15px; margin: 0 0 8px 0; }
table { border-collapse: collapse; margin: 8px 0 16px 0; }
th, td { border: 1px solid #ccc; padding: 4px 8px; text-align: left;
         font-size: 13px; vertical-align: top; }
th { background: #f2f2f2; }
td.num { text-align: right; font-variant-numeric: tabular-nums; }
.frame { display: flex; gap: 16px; border-top: 1px solid #ddd;
         padding: 12px 0; }
.frame img { max-width: 180px; max-height: 240px; border: 1px solid #ccc; }
.ok { background: #eaf3de; } .fn { background: #fcebeb; }
.fp { background: #faeeda; } .ign { background: #f1efe8; color: #555; }
.muted { color: #666; font-size: 12px; }
"""


def _scores_row(label: str, scores: dict) -> str:
    return (
        "<tr><td>" + _escape(label) + "</td>"
        + "<td class='num'>" + _escape(scores["tp"]) + "</td>"
        + "<td class='num'>" + _escape(scores["fp"]) + "</td>"
        + "<td class='num'>" + _escape(scores["fn"]) + "</td>"
        + "<td class='num'>" + _number(scores["precision"]) + "</td>"
        + "<td class='num'>" + _number(scores["recall"]) + "</td>"
        + "<td class='num'>" + _number(scores["f1"]) + "</td></tr>"
    )


SCORES_HEADER = (
    "<tr><th>Variantă</th><th>TP</th><th>FP</th><th>FN</th>"
    "<th>Precizie</th><th>Recall</th><th>F1</th></tr>"
)


def _inputs_table(inputs: dict) -> str:
    rows = ["<table><tr><th>Intrare</th><th>Fișier</th><th>SHA-256</th></tr>"]
    for name in inputs:
        item = inputs[name]
        digest = item.get("sha256") or ""
        rows.append(
            "<tr><td>" + _escape(name) + "</td><td>"
            + _escape(item.get("path")) + "</td><td class='muted'>"
            + _escape(digest[:16]) + "</td></tr>"
        )
    rows.append("</table>")
    return "\n".join(rows)


def _class_row_order(row: tuple) -> tuple:
    missed, found, class_name = row
    return (-missed, -found, class_name)


def _spurious_row_order(row: tuple) -> tuple:
    count, class_names = row
    return (-count, class_names)


def _class_table(section: dict) -> str:
    rows = []
    for class_name in section["by_gold_class"]:
        counts = section["by_gold_class"][class_name]
        rows.append((counts["missed"], counts["found"], class_name))
    rows.sort(key=_class_row_order)

    parts = [
        "<table><tr><th>Clasă în foaie</th><th>Găsite</th>"
        "<th>Ratate</th></tr>"
    ]
    for missed, found, class_name in rows:
        parts.append(
            "<tr><td>" + _escape(class_name) + "</td><td class='num'>"
            + _escape(found) + "</td><td class='num'>"
            + _escape(missed) + "</td></tr>"
        )
    parts.append("</table>")

    spurious = []
    for class_names in section["spurious_by_predicted_class"]:
        count = section["spurious_by_predicted_class"][class_names]
        spurious.append((count, class_names))
    spurious.sort(key=_spurious_row_order)

    parts.append(
        "<table><tr><th>Clasă prezisă fără corespondent</th>"
        "<th>Predicții în plus</th></tr>"
    )
    for count, class_names in spurious:
        parts.append(
            "<tr><td>" + _escape(class_names) + "</td><td class='num'>"
            + _escape(count) + "</td></tr>"
        )
    parts.append("</table>")
    return "\n".join(parts)


def _hierarchical_row(label: str, section: dict) -> str:
    scores = section["scores"]
    hierarchical = section["hierarchical"]
    return (
        "<tr><td>" + _escape(label) + "</td>"
        + "<td class='num'>" + _escape(scores["tp"]) + "</td>"
        + "<td class='num'>" + _escape(scores["fp"]) + "</td>"
        + "<td class='num'>" + _escape(scores["fn"]) + "</td>"
        + "<td class='num'>hP " + _number(hierarchical["precision"]) + "</td>"
        + "<td class='num'>hR " + _number(hierarchical["recall"]) + "</td>"
        + "<td class='num'>hF " + _number(hierarchical["f1"]) + "</td></tr>"
    )


def _group_table(section: dict) -> str:
    parts = [
        "<table><tr><th>Grup</th><th>TP</th><th>FP</th><th>FN</th>"
        "<th>Precizie</th><th>Recall</th><th>F1</th></tr>"
    ]
    for group in section["by_group"]:
        scores = section["by_group"][group]
        parts.append(_scores_row(group, scores))
    parts.append("</table>")
    return "\n".join(parts)


def _frame_order(frame: dict) -> tuple:
    return (-(frame["fp"] + frame["fn"]), frame["frame"])


def _frame_block(frame: dict) -> str:
    parts = ["<div class='frame'>"]
    uri = _image_uri(frame.get("image_path"))
    if uri is not None:
        parts.append("<img src='" + _escape(uri) + "' alt=''>")

    parts.append("<div>")
    parts.append(
        "<h3>" + _escape(frame["frame"]) + "  ·  TP " + _escape(frame["tp"])
        + " · FP " + _escape(frame["fp"]) + " · FN " + _escape(frame["fn"])
        + "</h3>"
    )
    parts.append(
        "<table><tr><th>Rezultat</th><th>Foaie</th><th>Model</th></tr>"
    )

    for item in frame["matched"]:
        gold = item["gold"]
        entity = item["predicted"]
        gold_text = _escape(gold["object_id"]) + " · " + _escape(gold["class"])
        if gold.get("values"):
            gold_text = gold_text + " · " + _escape(", ".join(gold["values"]))
        entity_text = (
            _escape(entity["label"]) + " · "
            + _escape(", ".join(entity["classes"]))
        )
        if entity.get("values"):
            entity_text = entity_text + " · " + _escape(", ".join(entity["values"]))
        parts.append(
            "<tr class='ok'><td>potrivit</td><td>" + gold_text
            + "</td><td>" + entity_text + "</td></tr>"
        )
    for gold in frame["missed"]:
        parts.append(
            "<tr class='fn'><td>ratat (FN)</td><td>"
            + _escape(gold["object_id"]) + " · " + _escape(gold["class"])
            + "</td><td></td></tr>"
        )
    for entity in frame["spurious"]:
        parts.append(
            "<tr class='fp'><td>în plus (FP)</td><td></td><td>"
            + _escape(entity["label"]) + " · "
            + _escape(", ".join(entity["classes"]) or "(fără clasă)")
            + "</td></tr>"
        )
    for entity in frame["ignored"]:
        parts.append(
            "<tr class='ign'><td>opțional</td><td></td><td>"
            + _escape(entity["label"]) + " · "
            + _escape(", ".join(entity["classes"])) + "</td></tr>"
        )

    parts.append("</table></div></div>")
    return "\n".join(parts)


GROUPS_HEADER = (
    "<tr><th>Variantă</th><th>Entități</th><th>Grupuri</th>"
    "<th>Recunoscute</th><th>Uniforme</th><th>Precizie recunoscute</th>"
    "<th>Recall recunoscute</th><th>F1</th>"
    "<th>Precizie uniformitate</th></tr>"
)


def _groups_row(label: str, result: dict) -> str:
    scores = result["recognized_scores"]
    return (
        "<tr><td>" + _escape(label) + "</td>"
        + "<td class='num'>" + _escape(result["entities"]) + "</td>"
        + "<td class='num'>" + _escape(result["groups"]) + "</td>"
        + "<td class='num'>" + _escape(result["recognized"]) + "</td>"
        + "<td class='num'>" + _escape(result["uniform"]) + "</td>"
        + "<td class='num'>" + _number(scores["precision"]) + "</td>"
        + "<td class='num'>" + _number(scores["recall"]) + "</td>"
        + "<td class='num'>" + _number(scores["f1"]) + "</td>"
        + "<td class='num'>" + _number(result["uniform_precision"]) + "</td></tr>"
    )


def _mixed_groups(result: dict) -> str:
    parts = ["<ul>"]
    for members in result["mixed_groups"]:
        cells = []
        for member in members:
            cells.append(
                _escape(member["frame"]) + " · " + _escape(member["label"])
                + " · " + _escape(member["object_id"])
            )
        parts.append("<li>" + " | ".join(cells) + "</li>")
    parts.append("</ul>")
    return "\n".join(parts)


def _identity_errors(result: dict) -> str:
    parts = []
    shown = len(result["errors"])
    if result["errors_total"] > shown:
        parts.append(
            "<p class='muted'>Se afișează primele " + _escape(shown)
            + " din " + _escape(result["errors_total"]) + " erori.</p>"
        )
    parts.append(
        "<table><tr><th>Tip</th><th>Stânga</th><th>Dreapta</th></tr>"
    )
    for error in result["errors"]:
        css = "fn" if error["kind"] == "fn" else "fp"
        text = (
            "același obiect, negrupat (FN)" if error["kind"] == "fn"
            else "obiecte diferite, grupate (FP)"
        )
        cells = []
        for side in (error["left"], error["right"]):
            cell = (
                _escape(side["frame"]) + " · " + _escape(side["label"])
                + " · " + _escape(side["object_id"])
            )
            if side["ambiguous"]:
                cell = cell + " <span class='muted'>(ambiguu)</span>"
            cells.append(cell)
        parts.append(
            "<tr class='" + css + "'><td>" + text + "</td><td>" + cells[0]
            + "</td><td>" + cells[1] + "</td></tr>"
        )
    parts.append("</table>")
    return "\n".join(parts)


def render_report_html(report: dict) -> str:
    parts = [
        "<!DOCTYPE html>",
        "<html lang='ro'><head><meta charset='utf-8'>",
        "<title>Evaluare " + _escape(report["session_id"]) + "</title>",
        "<style>" + STYLE + "</style></head><body>",
        "<h1>Evaluare: populare și identitate</h1>",
        "<p class='muted'>Sesiunea " + _escape(report["session_id"])
        + " · " + _escape(report["created_at"]) + " · commit "
        + _escape(report.get("git_commit") or "necunoscut") + "</p>",
        _inputs_table(report["inputs"]),
    ]

    population = report["population"]
    parts.append("<h2>Populare (VLM + LLM)</h2>")
    parts.append(
        "<p class='muted'>" + _escape(report["rules"]["population"]) + "</p>"
    )

    first = None
    for name, _label in POPULATION_VARIANTS:
        if name in population:
            first = population[name]
            break
    if first is not None:
        parts.append(
            "<p>Cadre adnotate: " + _escape(report["frames_annotated"])
            + " · evaluate: " + _escape(first["frames_evaluated"]) + "</p>"
        )
        if first["annotated_without_population"]:
            parts.append(
                "<p class='muted'>Adnotate, dar nepopulate (excluse): "
                + _escape(", ".join(first["annotated_without_population"]))
                + "</p>"
            )

    parts.append("<table>" + SCORES_HEADER)
    for name, label in POPULATION_VARIANTS:
        if name not in population:
            continue
        section = population[name]
        if section.get("hierarchical") is not None:
            parts.append(_hierarchical_row(label, section))
        else:
            parts.append(_scores_row(label, section["scores"]))
    parts.append("</table>")
    parts.append(
        "<p class='muted'>Rândurile „clasă înrudită” arată potrivirile "
        "(TP/FP/FN) și hP / hR / hF ierarhice în locul P / R / F1.</p>"
    )

    if "original_hierarchical" in population:
        values = population["original_hierarchical"].get("values")
        if values is not None:
            parts.append("<h2>Valori (indivizi predefiniți ai ontologiei)</h2>")
            parts.append(
                "<p class='muted'>Doar pe obiectele găsite; model · "
                "potrivire ierarhică.</p>"
            )
            parts.append("<table>" + SCORES_HEADER)
            parts.append(_scores_row("Valori", values))
            parts.append("</table>")

    if "original_strict" in population:
        main = population["original_strict"]
        parts.append("<h2>Pe grupuri (superclasa directă din ontologie)</h2>")
        parts.append(_group_table(main))
        parts.append("<h2>Pe clase (model · clasă identică)</h2>")
        parts.append(_class_table(main))

    identity = report.get("identity")
    if identity is not None:
        parts.append("<h2>Identitate pe clip</h2>")
        parts.append(
            "<p class='muted'>" + _escape(report["rules"]["identity"]) + "</p>"
        )
        parts.append(
            "<p>Apariții aliniate: " + _escape(identity["aligned_appearances"])
            + " · ambigue: " + _escape(identity["ambiguous_appearances"])
            + " · grupuri matcher: " + _escape(identity["matcher_groups"])
            + "</p>"
        )
        parts.append(
            "<p class='muted'>Setări: " + _escape(identity["settings"]) + "</p>"
        )
        parts.append("<table>" + SCORES_HEADER)
        for name, label in IDENTITY_VARIANTS:
            if name in identity["results"]:
                parts.append(
                    _scores_row(label, identity["results"][name]["scores"])
                )
        parts.append("</table>")

        if identity.get("groups"):
            parts.append("<h3>Vederea pe grupuri</h3>")
            parts.append("<table>" + GROUPS_HEADER)
            for name, label in GROUP_VARIANTS:
                if name in identity["groups"]:
                    parts.append(_groups_row(label, identity["groups"][name]))
            parts.append("</table>")
            if "groups_all" in identity["groups"]:
                mixed = identity["groups"]["groups_all"]
                if mixed["mixed_groups"]:
                    parts.append("<h3>Grupuri amestecate (toate aliniate)</h3>")
                    parts.append(_mixed_groups(mixed))

        if "matcher_all" in identity["results"]:
            parts.append("<h3>Erori de identitate ale matcher-ului</h3>")
            parts.append(_identity_errors(identity["results"]["matcher_all"]))

    if "original_strict" in population:
        parts.append("<h2>Pe cadre (model · clasă identică)</h2>")
        parts.append(
            "<p class='muted'>Cadrele cu erori apar primele.</p>"
        )
        frames = list(population["original_strict"]["frames"])
        frames.sort(key=_frame_order)
        for frame in frames:
            parts.append(_frame_block(frame))

    parts.append("</body></html>")
    return "\n".join(parts)
