"""Verificări RDF pentru grafurile candidate."""

from rdflib import Graph, OWL, RDF, RDFS, URIRef, Node


def validate_candidate(
    candidate: Graph,
    *,
    ontology_iris: frozenset[URIRef],
    known_individuals: frozenset[Node],
) -> list[str]:
    issues: list[str] = []

    prefix = f"{candidate.identifier}:instance:"
    subjects = set(candidate.subjects())
    generated = {
        iri for iri in subjects
        if isinstance(iri, URIRef) and str(iri).startswith(prefix)
    }

    # rdfs:comment poartă nivelul de dovadă cerut de prompt (v13).
    predicates = set(candidate.predicates()) - {RDF.type, RDFS.label, RDFS.comment}
    for iri in sorted(predicates - ontology_iris):
        issues.append(f"Proprietate absentă din ontologie: {iri}")

    types = set(candidate.objects(None, RDF.type)) - {OWL.NamedIndividual}
    for term in sorted(types - ontology_iris):
        issues.append(f"Tip absent din ontologie: {term}")

    targets = {
        target for _, predicate, target in candidate
        if predicate != RDF.type and isinstance(target, URIRef)
    }
    for term in sorted((subjects | targets) - generated - known_individuals):
        issues.append(f"Individ fără IRI recunoscut în acest graf: {term}")

    return issues