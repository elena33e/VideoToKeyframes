"""Evaluează popularea și identitatea unei sesiuni față de foaia de adnotare.

Citește contextul salvat (TriG), foaia completată și lista de clase.
Nu apelează modele și nu modifică contextul. Scrie un raport JSON
(arhivă) și unul HTML (pentru citit) în folderul sesiunii, implicit
output/adnotari/<session_id>/.
"""

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from evaluation.class_hierarchy import ClassHierarchy
from evaluation.frame_gold import read_class_list, read_frame_sheet
from evaluation.frame_sheet import (
    ANNOTATION_FOLDER,
    CLASS_LIST_NAME,
    session_directory,
)
from evaluation.identity_metrics import (
    align_appearances,
group_scores,
    pair_scores,
    same_group,
    shares_class,
    unambiguous,
)
from evaluation.matcher_diagnosis import STAGES, diagnose_pairs, positive_pairs
from evaluation.matcher_run import run_matcher
from evaluation.population_load import (
    frame_ids_by_image,
    population_records,
    predicted_entities,
    predicted_individuals,
)
from evaluation.population_metrics import evaluate_population, same_class
from evaluation.report import (
    build_report,
    diagnosis_section,
    identity_section,
    render_report_html,
)
from ontology.catalog import load_ontology_with_source
from ontology.names import local_name
from session_context.persistence import load_session_context
from session_context.identity.clip_matching.scoring import ScoringSettings


# Aceleași valori ca CLIP_MINIMUM_SCORE și CLIP_MINIMUM_COVERAGE
# din gui/ontology/window.py. Se raportează în JSON.
DEFAULT_MINIMUM_SCORE = 0.70
DEFAULT_MINIMUM_COVERAGE = 0.50


def file_info(path: Path) -> dict:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"path": str(path), "sha256": digest}


def git_commit(directory: Path) -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=directory,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def check_values(gold, ontology_graph, hierarchy: ClassHierarchy) -> None:
    """Valorile din foaie trebuie să fie indivizi existenți ai ontologiei."""
    known = set()
    for subject in ontology_graph.subjects():
        if hierarchy.is_individual(subject):
            known.add(local_name(subject))

    errors = []
    for gold_object in gold.objects:
        for value in gold_object.values:
            if value not in known:
                errors.append(
                    f"Linia {gold_object.line}: valoarea „{value}” nu este "
                    "un individ al ontologiei."
                )
    if errors:
        raise SystemExit("\n".join(errors))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--context", required=True, help="context_*.trig")
    parser.add_argument("--sheet", required=True, help="adnotare_*.csv")
    parser.add_argument("--ontology", required=True)
    parser.add_argument(
        "--annotation-root",
        help="Implicit: output/adnotari din proiect.",
    )
    parser.add_argument(
        "--classes",
        help="Implicit: clase_ontologie.csv din folderul adnotărilor.",
    )
    parser.add_argument(
        "--out-dir",
        help="Implicit: folderul sesiunii, <adnotari>/<session_id>.",
    )
    parser.add_argument(
        "--min-score", type=float, default=DEFAULT_MINIMUM_SCORE,
    )
    parser.add_argument(
        "--min-coverage", type=float, default=DEFAULT_MINIMUM_COVERAGE,
    )
    arguments = parser.parse_args()

    context_path = Path(arguments.context).resolve()
    sheet_path = Path(arguments.sheet).resolve()
    ontology_path = Path(arguments.ontology).resolve()
    if arguments.annotation_root:
        annotation_root = Path(arguments.annotation_root).resolve()
    else:
        project_root = Path(__file__).resolve().parent
        annotation_root = project_root / "output" / ANNOTATION_FOLDER
    if arguments.classes:
        classes_path = Path(arguments.classes).resolve()
    else:
        classes_path = annotation_root / CLASS_LIST_NAME

    context = load_session_context(context_path)
    records = population_records(context)
    if not records:
        raise SystemExit("Contextul nu conține populări înregistrate.")

    classes = read_class_list(classes_path)
    known_frame_ids = tuple(context.frame_iris)
    # Rândurile foii se leagă de cadre după conținutul imaginii, nu după
    # frame_id: aceeași foaie servește oricărei sesiuni cu aceleași imagini.
    gold = read_frame_sheet(
        sheet_path,
        known_frame_ids,
        classes,
        frame_id_by_image=frame_ids_by_image(context),
    )

    print("Se încarcă ontologia…")
    ontology_source, _catalog = load_ontology_with_source(
        ontology_path, include_individuals=False,
    )
    hierarchy = ClassHierarchy(ontology_source.effective_graph)
    check_values(gold, ontology_source.effective_graph, hierarchy)

    # Popularea: toți indivizii creați de model în fiecare cadru.
    # Identitatea: doar aparițiile observate, ca în aplicație.
    individuals_original = {}
    individuals_revised = {}
    entities_revised = {}
    for record in records:
        individuals_original[record.frame_id] = predicted_individuals(
            context, record, record.original, hierarchy.individual_classes,
        )
        individuals_revised[record.frame_id] = predicted_individuals(
            context, record, record.revised, hierarchy.individual_classes,
        )
        entities_revised[record.frame_id] = predicted_entities(
            context, record, record.revised,
        )

    strict = (same_class,)
    # Întâi potrivirile exacte, apoi clasele înrudite pe ce a rămas.
    phased = (same_class, hierarchy.related)

    population = {}
    for name, predictions in (
        ("original", individuals_original),
        ("revised", individuals_revised),
    ):
        population[name + "_strict"] = evaluate_population(
            gold, predictions, strict, group_of=hierarchy.group_of,
        )
        population[name + "_hierarchical"] = evaluate_population(
            gold,
            predictions,
            phased,
            group_of=hierarchy.group_of,
            ancestors=hierarchy.ancestors,
        )

    print("Se calculează grupurile matcher-ului…")
    identity_population = evaluate_population(gold, entities_revised, phased)
    aligned = align_appearances(identity_population.frames, hierarchy.related)
    clear = unambiguous(aligned)
    matcher = run_matcher(
        context,
        records,
        entities_revised,
        ontology_source,
        minimum_score=arguments.min_score,
        minimum_coverage=arguments.min_coverage,
    )
    groups = matcher.groups
    grouped = same_group(groups)
    group_views = {
        "groups_all": group_scores(aligned, groups),
        "groups_unambiguous": group_scores(clear, groups),
    }

    identity = identity_section(
        {
            "matcher_all": pair_scores(aligned, grouped),
            "matcher_unambiguous": pair_scores(clear, grouped),
            "same_class_all": pair_scores(aligned, shares_class),
            "same_class_unambiguous": pair_scores(clear, shares_class),
        },
        aligned,
        len(groups),
        {
            "minimum_score": arguments.min_score,
            "minimum_coverage": arguments.min_coverage,
            "scoring": "ScoringSettings implicite (necalibrate)",
            "minimum_type_specificity": (
                ScoringSettings().minimum_type_specificity
            ),
            "existing_decisions": "neincluse",
        },
        group_views,
    )

    diagnoses = diagnose_pairs(
        clear,
        matcher.occurrences,
        matcher.scores,
        matcher.groups,
        minimum_score=arguments.min_score,
        minimum_coverage=arguments.min_coverage,
        type_status=matcher.type_status,
    )
    excluded_pairs = len(positive_pairs(aligned)) - len(diagnoses)
    identity["matcher_diagnosis"] = diagnosis_section(diagnoses, excluded_pairs)

    report = build_report(
        session_id=context.session_id,
        created_at=datetime.now(timezone.utc).isoformat(),
        git_commit=git_commit(Path(__file__).resolve().parent),
        inputs={
            "context": file_info(context_path),
            "sheet": file_info(sheet_path),
            "classes": file_info(classes_path),
            "ontology": file_info(ontology_path),
        },
        gold=gold,
        population=population,
        identity=identity,
    )

    # Rezultatul e derivat și reproductibil: o nouă rulare îl înlocuiește.
    if arguments.out_dir:
        out_dir = Path(arguments.out_dir).resolve()
    else:
        out_dir = session_directory(annotation_root, context.session_id)
    out_dir.mkdir(parents=True, exist_ok=True)

    stem = "eval_" + context.session_id
    json_path = out_dir / (stem + ".json")
    html_path = out_dir / (stem + ".html")
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    html_path.write_text(render_report_html(report), encoding="utf-8")

    main_scores = report["population"]["original_strict"]["scores"]
    hierarchical = report["population"]["original_hierarchical"]["hierarchical"]
    values = report["population"]["original_hierarchical"]["values"]
    matcher_scores = identity["results"]["matcher_all"]["scores"]
    print(
        "Populare (model, clasă identică): "
        f"P={main_scores['precision']} R={main_scores['recall']}"
    )
    print(
        "Populare (model, ierarhic): "
        f"hP={hierarchical['precision']} hR={hierarchical['recall']}"
    )
    print(f"Valori: P={values['precision']} R={values['recall']}")
    print(
        "Identitate (matcher): "
        f"P={matcher_scores['precision']} R={matcher_scores['recall']}"
    )

    recognized = identity["groups"]["groups_all"]
    print(
        "Grupuri (recunoscute): "
        f"{recognized['recognized']}/{recognized['groups']} grupuri, "
        f"{recognized['entities']} entități; "
        f"uniforme {recognized['uniform']}/{recognized['groups']}"
    )

    diagnosis = identity["matcher_diagnosis"]
    print(
        f"Diagnostic matcher ({diagnosis['pairs_total']} perechi neambigue, "
        f"{diagnosis['excluded_pairs']} excluse):"
    )
    for stage in STAGES:
        print(f"  {stage}: {diagnosis['stages'][stage]}")

    print(f"JSON: {json_path}")
    print(f"HTML: {html_path}")


if __name__ == "__main__":
    main()
