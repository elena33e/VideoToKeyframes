"""Raport de perechi pentru un clip, pornind de la un raport de revizie.

Scriptul nu apelează modele și nu modifică fișiere existente. Citește graful
revizuit al fiecărui cadru, compară aparițiile din cadre diferite cu matcherul
din session_context.identity.clip_matching și scrie un raport JSON.
"""

import argparse
import json
from pathlib import Path

from rdflib import BNode, Graph, Literal, OWL, RDF, RDFS, URIRef
from rdflib.util import guess_format

from ontology.loader import load_ontology_source
from ontology.reader import read_ontology_source
from ontology_population.review import individuals_by_class
from reasoning.identity import combine_identity_graphs
from session_context.identity.clip_matching.grouping import build_match_groups
from session_context.identity.clip_matching.matcher import MatchOccurrence
from session_context.identity.clip_matching.scoring import (
    ScoringSettings,
    iter_appearance_scores,
)


def local_name(iri):
    text = str(iri)
    text = text.rsplit("#", 1)[-1]
    text = text.rsplit("/", 1)[-1]
    text = text.rsplit(":", 1)[-1]
    return text


def label_of(graph, node):
    label = graph.value(node, RDFS.label)
    if label is not None:
        return str(label)
    return local_name(node)


def read_frames(report):
    """Reface graful și legăturile fiecărui cadru din raportul de revizie."""
    frames = []
    graphs = report["graphs"]
    sources = report["sources"]

    for analysis_id in graphs:
        entry = graphs[analysis_id]
        frame_id = sources[analysis_id]["frame_id"]
        document = {"@graph": entry["jsonld"]["@graph"]}

        graph = Graph()
        graph.parse(data=json.dumps(document), format="json-ld")

        frames.append({
            "analysis_id": analysis_id,
            "frame_id": frame_id,
            "image_path": sources[analysis_id].get("image_path"),
            "graph": graph,
            "bindings": entry["entity_iris_by_source_id"],
        })

    return frames


def build_appearances(frames):
    """Construiește aparițiile tipizate, ca în clip_occurrences."""
    appearances = []

    for frame in frames:
        graph = frame["graph"]
        classes_by_individual = {}
        by_class = individuals_by_class(graph)

        for class_iri in by_class:
            if class_iri in (OWL.Thing, OWL.Nothing):
                continue
            for individual in by_class[class_iri]:
                if individual not in classes_by_individual:
                    classes_by_individual[individual] = set()
                classes_by_individual[individual].add(class_iri)

        source_ids = sorted(frame["bindings"])
        for source_id in source_ids:
            individual = URIRef(frame["bindings"][source_id])
            if individual not in classes_by_individual:
                continue

            classes = sorted(classes_by_individual[individual], key=str)
            appearances.append(MatchOccurrence(
                occurrence_iri=individual,
                individual_iri=individual,
                frame_id=frame["frame_id"],
                classes=tuple(classes),
            ))

    return appearances


def describe_value(graph, ontology_graph, value):
    if isinstance(value, Literal):
        return str(value)
    if isinstance(value, BNode):
        return "(nod anonim)"
    if isinstance(value, URIRef):
        label = graph.value(value, RDFS.label)
        if label is None:
            label = ontology_graph.value(value, RDFS.label)
        if label is not None:
            return str(label)
        return local_name(value)
    return str(value)


def describe_values(graph, ontology_graph, values):
    items = []
    for value in values:
        items.append(describe_value(graph, ontology_graph, value))
    items.sort()
    return items


def comparison_status(comparison):
    has_left = len(comparison.left_values) > 0
    has_right = len(comparison.right_values) > 0

    if not has_left and not has_right:
        return "lipsă la ambele"
    if not has_left or not has_right:
        return "lipsă la una"
    if comparison.similarity is None:
        return "valori necomparabile"
    if comparison.predicate == RDF.type and comparison.weight == 0.0:
        return "tip neidentificator (clasă generală sau alt obiect asemănător în cadru)"
    return "măsurată"


def describe_pair(item, graph, ontology_graph):
    left = item.candidate.left
    right = item.candidate.right

    comparisons = []
    for comparison in item.comparisons:
        comparisons.append({
            "proprietate": local_name(comparison.predicate),
            "stare": comparison_status(comparison),
            "stânga": describe_values(
                graph, ontology_graph, comparison.left_values,
            ),
            "dreapta": describe_values(
                graph, ontology_graph, comparison.right_values,
            ),
            "similaritate": comparison.similarity,
            "pondere": comparison.weight,
            "potrivire": comparison.matched,
        })

    left_classes = []
    for class_iri in left.classes:
        left_classes.append(local_name(class_iri))
    right_classes = []
    for class_iri in right.classes:
        right_classes.append(local_name(class_iri))

    return {
        "stânga": {
            "apariție": label_of(graph, left.individual_iri),
            "cadru": left.frame_id,
            "clase": left_classes,
        },
        "dreapta": {
            "apariție": label_of(graph, right.individual_iri),
            "cadru": right.frame_id,
            "clase": right_classes,
        },
        "scor": item.score,
        "acoperire": item.coverage,
        "comparații": comparisons,
    }


def summarize(pairs, minimum_score, minimum_coverage):
    scored = 0
    passing = 0
    unmeasured_properties = {}

    for pair in pairs:
        if pair["scor"] is not None:
            scored += 1
            if (
                pair["scor"] >= minimum_score
                and pair["acoperire"] >= minimum_coverage
            ):
                passing += 1

        for comparison in pair["comparații"]:
            if comparison["stare"] == "măsurată":
                continue
            key = comparison["stare"]
            unmeasured_properties[key] = unmeasured_properties.get(key, 0) + 1

    return {
        "perechi_candidate": len(pairs),
        "perechi_cu_scor": scored,
        "perechi_peste_praguri": passing,
        "comparații_nemăsurate_pe_stare": unmeasured_properties,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--ontology", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--minimum-score", type=float, default=0.70)
    parser.add_argument("--minimum-coverage", type=float, default=0.50)
    parser.add_argument(
        "--threshold",
        type=float,
        default=0.75,
        help="Pragul t din FS: sloturile cu similaritate sub t nu se potrivesc.",
    )
    parser.add_argument(
        "--without-imports",
        action="store_true",
        help="Citește doar fișierul ontologiei, fără importuri.",
    )
    args = parser.parse_args()

    if args.output.exists():
        parser.error(f"Fișierul există deja: {args.output}")

    report = json.loads(args.report.read_text(encoding="utf-8-sig"))

    rdf_format = guess_format(args.ontology.name)
    if rdf_format is None:
        parser.error("Formatul ontologiei nu poate fi dedus din extensie.")

    if args.without_imports:
        source = read_ontology_source(args.ontology, rdf_format=rdf_format)
    else:
        print("Se încarcă ontologia și importurile…", flush=True)
        source = load_ontology_source(args.ontology, rdf_format=rdf_format)

    if source.source_sha256 != report["ontology_source_sha256"]:
        print(
            "Atenție: ontologia nu are aceeași amprentă ca cea din raport.",
            flush=True,
        )

    frames = read_frames(report)
    appearances = build_appearances(frames)

    graphs = []
    for frame in frames:
        graphs.append(frame["graph"])
    clip_graph = combine_identity_graphs(graphs)

    ontology_graph = source.effective_graph
    settings = ScoringSettings(threshold=args.threshold)
    items = list(iter_appearance_scores(
        tuple(appearances), clip_graph, source, settings,
    ))

    pairs = []
    for item in items:
        pairs.append(describe_pair(item, clip_graph, ontology_graph))

    groups = build_match_groups(
        items,
        source,
        minimum_score=args.minimum_score,
        minimum_coverage=args.minimum_coverage,
    )
    group_report = []
    for group in groups:
        members = []
        for member in group.members:
            members.append({
                "apariție": label_of(clip_graph, member.individual_iri),
                "cadru": member.frame_id,
            })
        group_report.append(members)

    summary = summarize(pairs, args.minimum_score, args.minimum_coverage)
    summary["cadre"] = len(frames)
    summary["apariții_tipizate"] = len(appearances)
    summary["grupuri"] = len(group_report)

    document = {
        "raport": str(args.report),
        "ontologie": str(args.ontology),
        "importuri_încărcate": not args.without_imports,
        "praguri": {
            "scor": args.minimum_score,
            "acoperire": args.minimum_coverage,
            "t": args.threshold,
        },
        "rezumat": summary,
        "grupuri": group_report,
        "perechi": pairs,
    }
    args.output.write_text(
        json.dumps(document, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"Raport salvat în {args.output}")


if __name__ == "__main__":
    main()
