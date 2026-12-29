"""Verificarea izolată a ipotezelor de identitate între indivizi."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from rdflib import Graph, OWL, URIRef

from ontology.reader import OntologySource
from ontology.loader import append_graph
from .cache import ReasoningCache


_CHECK_GRAPH_IRI = URIRef("urn:video-to-keyframes:identity:check")
IndividualPair = tuple[URIRef, URIRef]
IdentityGraphStatus = Literal[
    "consistent", "baseline_inconsistent", "compatible", "incompatible", "error"
]


@dataclass(frozen=True)
class IdentityGraphCheck:
    status: IdentityGraphStatus
    report: dict | None = None
    error: dict | None = None


def combine_identity_graphs(graphs: Iterable[Graph]) -> Graph:
    combined = Graph(identifier=_CHECK_GRAPH_IRI)
    for graph in graphs:
        if not isinstance(graph, Graph):
            raise TypeError("Intrările trebuie să fie grafuri RDF.")
        append_graph(combined, graph)
    return combined


def _validate_pair(left: URIRef, right: URIRef) -> None:
    if not isinstance(left, URIRef) or not isinstance(right, URIRef):
        raise TypeError("Indivizii trebuie indicați prin URIRef.")
    if left == right:
        raise ValueError("Ipoteza necesită doi identificatori distincți.")


def _verify_graph(source, graph, *, cache, engine, stage, statuses):
    try:
        report = cache.verify(source, graph, engine=engine)
        return IdentityGraphCheck(statuses.get(report["status"], "error"), report)
    except Exception as exc:
        return IdentityGraphCheck(
            "error",
            error={
                "stage": stage,
                "type": type(exc).__name__,
                "message": str(exc),
            },
        )


def verify_identity_baseline(
    source: OntologySource,
    baseline: Graph,
    *,
    cache: ReasoningCache,
    engine: str = "hermit",
) -> IdentityGraphCheck:
    return _verify_graph(
        source, baseline, cache=cache, engine=engine, stage="baseline",
        statuses={
            "consistent": "consistent",
            "inconsistent": "baseline_inconsistent",
            "reference_inconsistent": "baseline_inconsistent",
        },
    )


def verify_identity_pairs(
    source: OntologySource,
    baseline: Graph,
    pairs: Iterable[IndividualPair],
    *,
    cache: ReasoningCache,
    engine: str = "hermit",
) -> IdentityGraphCheck:
    """Verifică ipotezele împreună; baza se verifică doar la o contradicție."""
    pairs = tuple(pairs)
    if not pairs:
        raise ValueError("Selectează cel puțin o ipoteză.")

    nodes = baseline.all_nodes()
    hypothesis = combine_identity_graphs((baseline,))
    for left, right in pairs:
        _validate_pair(left, right)
        if left not in nodes or right not in nodes:
            raise ValueError(
                "Ambii indivizi trebuie să apară în grafurile comparate."
            )

        first, second = sorted((left, right), key=str)
        if (second, OWL.sameAs, first) not in hypothesis:
            hypothesis.add((first, OWL.sameAs, second))

    check = _verify_graph(
        source, hypothesis, cache=cache, engine=engine, stage="hypothesis",
        statuses={
            "consistent": "compatible",
            "inconsistent": "incompatible",
            "reference_inconsistent": "baseline_inconsistent",
        },
    )
    if check.status != "incompatible":
        return check

    # Contradicția poate veni din ipoteze sau poate exista deja în bază.
    baseline_check = verify_identity_baseline(
        source, baseline, cache=cache, engine=engine,
    )
    if baseline_check.status != "consistent":
        return baseline_check
    return check
