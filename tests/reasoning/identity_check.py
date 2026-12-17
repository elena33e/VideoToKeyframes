"""Ipoteza de identitate între doi indivizi, verificată prin funcțiile de producție."""

from collections.abc import Iterable

from rdflib import Graph, URIRef

from ontology.reader import OntologySource
from reasoning.cache import ReasoningCache
from reasoning.identity import (
    combine_identity_graphs,
    verify_identity_baseline,
    verify_identity_pairs,
)


def check_identity_hypothesis(
    source: OntologySource,
    graphs: Iterable[Graph],
    left_individual: URIRef,
    right_individual: URIRef,
    *,
    cache: ReasoningCache,
    engine: str = "hermit",
) -> dict:
    """Verifică baza comună și o singură ipoteză de identitate."""
    baseline = combine_identity_graphs(graphs)
    baseline_check = verify_identity_baseline(
        source, baseline, cache=cache, engine=engine,
    )

    hypothesis_check = None
    if baseline_check.status == "consistent":
        hypothesis_check = verify_identity_pairs(
            source,
            baseline,
            ((left_individual, right_individual),),
            cache=cache,
            engine=engine,
        )

    if hypothesis_check is not None:
        check = hypothesis_check
    else:
        check = baseline_check

    if hypothesis_check is not None:
        hypothesis_report = hypothesis_check.report
    else:
        hypothesis_report = None

    return {
        "identity_check_version": 1,
        "hypothesis": "same_object",
        "left_individual_iri": str(left_individual),
        "right_individual_iri": str(right_individual),
        "engine": engine,
        "status": check.status,
        "baseline_check": baseline_check.report,
        "hypothesis_check": hypothesis_report,
        "error": check.error,
    }