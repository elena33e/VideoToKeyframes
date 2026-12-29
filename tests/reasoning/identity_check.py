"""Ipoteza de identitate între doi indivizi, verificată prin funcțiile de producție."""

from collections.abc import Iterable

from rdflib import Graph, URIRef

from ontology.reader import OntologySource
from reasoning.cache import ReasoningCache
from reasoning.identity import (
    IdentityGraphCheck,
    combine_identity_graphs,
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
) -> IdentityGraphCheck:
    """Verifică o singură ipoteză de identitate peste graful comun."""
    baseline = combine_identity_graphs(graphs)
    pair = (left_individual, right_individual)
    return verify_identity_pairs(
        source, baseline, (pair,), cache=cache, engine=engine,
    )
