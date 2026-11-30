"""Compară HermiT și Pellet fără pornirea interfeței grafice."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from rdflib import Dataset, Graph, URIRef
from rdflib.util import guess_format

from ontology.loader import load_ontology_source
from reasoning import compare_reasoners


def read_source(path: Path, rdf_format: str | None = None):
    selected_format = rdf_format or guess_format(path.name)
    if selected_format is None:
        raise ValueError(f"Format RDF necunoscut: {path}")

    return load_ontology_source(path, rdf_format=selected_format)


def read_graph(path: Path) -> Graph:
    rdf_format = guess_format(path.name)
    if rdf_format is None:
        raise ValueError(f"Format RDF necunoscut: {path}")

    if rdf_format in {"json-ld", "trig", "nquads"}:
        dataset = Dataset().parse(
            path.resolve().as_uri(),
            format=rdf_format,
        )
        graphs = [
            graph for graph in dataset.graphs()
            if len(graph)
        ]
        if len(graphs) != 1:
            raise ValueError(
                "Fișierul candidat trebuie să conțină "
                "exact un graf nevid."
            )
        return graphs[0]

    return Graph().parse(
        path.resolve().as_uri(),
        format=rdf_format,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ontology", required=True, type=Path)
    parser.add_argument("--ontology-format")
    parser.add_argument("--java", type=Path)

    candidates = parser.add_mutually_exclusive_group(required=True)
    candidates.add_argument("--population-report", type=Path)
    candidates.add_argument("--candidate", type=Path)

    parser.add_argument("--analysis-id")
    parser.add_argument("--allow-ontology-mismatch", action="store_true")
    parser.add_argument("--expected", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    if args.output.exists():
        parser.error(f"Fișierul există deja: {args.output}")

    try:
        if args.java is not None:
            import owlready2
            owlready2.JAVA_EXE = str(args.java.resolve(strict=True))

        print("Se încarcă ontologia și importurile…", flush=True)
        source = read_source(
            args.ontology, args.ontology_format
        )
        provenance = {}

        if args.population_report is not None:
            if not args.analysis_id:
                raise ValueError(
                    "--population-report necesită --analysis-id."
                )

            raw = args.population_report.read_bytes()
            report = json.loads(raw.decode("utf-8-sig"))

            original_hash = report["ontology_source_sha256"]
            matches = original_hash == source.source_sha256

            original_closure = report.get("ontology_closure_sha256")
            closure_matches = (
                None
                if original_closure is None
                else original_closure == source.closure_sha256
            )

            if (
                not matches or closure_matches is False
            ) and not args.allow_ontology_mismatch:
                raise ValueError(
                    "Ontologia sau importurile diferă de cele folosite la populare. "
                    "Folosește sursa originală sau acceptă explicit "
                    "experimentul cu --allow-ontology-mismatch."
                )

            document = report["graphs"][args.analysis_id]["jsonld"]
            dataset = Dataset().parse(
                data=json.dumps(document),
                format="json-ld",
            )
            candidate = dataset.graph(URIRef(document["@id"]))

            provenance = {
                "population_report": str(
                    args.population_report.resolve()
                ),
                "report_sha256": sha256(raw).hexdigest(),
                "analysis_id": args.analysis_id,
                "source": report["sources"][args.analysis_id],
                "population_ontology_sha256": original_hash,
                "ontology_matches_population": matches,
                "population_ontology_closure_sha256": original_closure,
                "imports_match_population": closure_matches,
            }

        else:
            if args.analysis_id:
                raise ValueError(
                    "--analysis-id se folosește cu --population-report."
                )

            candidate = read_graph(args.candidate)
            provenance = {
                "candidate_file": str(args.candidate.resolve()),
                "candidate_file_sha256": sha256(
                    args.candidate.read_bytes()
                ).hexdigest(),
            }

        if not len(candidate):
            raise ValueError("Mini-graful candidat este gol.")

        expected = (
            read_graph(args.expected)
            if args.expected is not None
            else None
        )

        result = {
            "report_version": 1,
            "ontology": str(source.path),
            "ontology_source_sha256": source.source_sha256,
            "ontology_closure_sha256": source.closure_sha256,
            "ontology_imports": list(source.imports_manifest),
            "candidate_provenance": provenance,
            "interpretation": {
                "candidate_facts_are_proposals": True,
                "inferences_depend_on_loaded_premises": True,
                "missing_inference_does_not_prove_difference": True,
                "expected_status_scope": (
                    "Triple expuse prin Owlready2; "
                    "nu o verificare completă a tuturor consecințelor."
                ),
            },
            "runs": compare_reasoners(
                source,
                candidate,
                expected=expected,
            ),
        }

        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2)
            handle.write("\n")

        for engine, runs in result["runs"].items():
            for input_kind, run in runs.items():
                print(
                    f"{engine:6} {input_kind:9} "
                    f"{run['status']:12} "
                    f"{run['elapsed_seconds']} s"
                )
                if run["error"]:
                    print(
                        f"  {run['error']['stage']}: "
                        f"{run['error']['message']}"
                    )

        print(f"Raport: {args.output.resolve()}")

    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
