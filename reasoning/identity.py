"""Verificarea izolată a ipotezelor de identitate între indivizi."""

from collections.abc import Iterable

from rdflib import Graph, OWL, URIRef

from ontology.reader import OntologySource
from .cache import ReasoningCache
from .service import append_graph


_CHECK_GRAPH_IRI = URIRef("urn:video-to-keyframes:identity:check")


def verify_identity_hypothesis(
    source: OntologySource,
    graphs: Iterable[Graph],
    left_individual: URIRef,
    right_individual: URIRef,
    *,
    cache: ReasoningCache,
    engine: str = "hermit",
) -> dict:
    """Verifică baza comună și apoi ipoteza de identitate.

    Nu modifică intrările sau deciziile utilizatorului.
    Compatibilitatea ipotezei nu demonstrează identitatea.
    """
    if not isinstance(left_individual, URIRef) or not isinstance(
        right_individual, URIRef
    ):
        raise TypeError("Indivizii trebuie indicați prin URIRef.")

    if left_individual == right_individual:
        raise ValueError(
            "Ipoteza necesită doi identificatori distincți."
        )

    baseline = Graph(identifier=_CHECK_GRAPH_IRI)

    for graph in graphs:
        if not isinstance(graph, Graph):
            raise TypeError("Intrările trebuie să fie grafuri RDF.")

        append_graph(baseline, graph)

    if not {left_individual, right_individual}.issubset(
        baseline.all_nodes()
    ):
        raise ValueError(
            "Ambii indivizi trebuie să apară în grafurile comparate."
        )

    result = {
        "identity_check_version": 1,
        "hypothesis": "same_object",
        "left_individual_iri": str(left_individual),
        "right_individual_iri": str(right_individual),
        "engine": engine,
        "status": "error",
        "baseline_check": None,
        "hypothesis_check": None,
        "error": None,
    }
    stage = "baseline"

    try:
        baseline_check = cache.verify(
            source,
            baseline,
            engine=engine,
        )
        result["baseline_check"] = baseline_check

        if baseline_check["status"] in {
            "inconsistent",
            "reference_inconsistent",
        }:
            result["status"] = "baseline_inconsistent"
            return result

        if baseline_check["status"] != "consistent":
            return result

        hypothesis = Graph(identifier=_CHECK_GRAPH_IRI)
        append_graph(hypothesis, baseline)

        first, second = sorted(
            (left_individual, right_individual),
            key=str,
        )

        if (second, OWL.sameAs, first) not in hypothesis:
            hypothesis.add((first, OWL.sameAs, second))

        stage = "hypothesis"
        hypothesis_check = cache.verify(
            source,
            hypothesis,
            engine=engine,
        )
        result["hypothesis_check"] = hypothesis_check
        result["status"] = {
            "consistent": "compatible",
            "inconsistent": "incompatible",
            "reference_inconsistent": "baseline_inconsistent",
        }.get(hypothesis_check["status"], "error")

    except Exception as exc:
        result["error"] = {
            "stage": stage,
            "type": type(exc).__name__,
            "message": str(exc),
        }

    return result