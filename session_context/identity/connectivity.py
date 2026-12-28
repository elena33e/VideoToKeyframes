"""Legăturile necesare ca un grup de apariții să fie conectat."""

from collections.abc import Iterable, Sequence

from rdflib import URIRef


def missing_links(
    members: Sequence[URIRef],
    links: Iterable[tuple[URIRef, URIRef]],
) -> list[tuple[URIRef, URIRef]]:
    """Perechile care lipsesc ca toți membrii să fie conectați.

    Fiecare pereche pornește de la primul membru. Capetele legăturilor
    date trebuie să fie în members.
    """
    parent = {}
    for member in members:
        parent[member] = member

    def find(iri: URIRef) -> URIRef:
        while parent[iri] != iri:
            parent[iri] = parent[parent[iri]]
            iri = parent[iri]
        return iri

    for left, right in links:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    missing = []
    first_member = members[0]
    for member in members[1:]:
        member_root = find(member)
        first_root = find(first_member)
        if member_root != first_root:
            missing.append((first_member, member))
            parent[member_root] = first_root

    return missing