"""Grupează aparițiile pe baza comparațiilor din același clip."""

from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache

from rdflib import URIRef

from ontology.reader import OntologySource
from ontology.type_relations import ClassRelationIndex

from .matcher import MatchOccurrence, occurrence_type_status
from .scoring import CandidateScore


@dataclass(frozen=True)
class MatchGroup:
    members: tuple[MatchOccurrence, ...]
    links: tuple[CandidateScore, ...]

def qualification_failure(
    item: CandidateScore,
    *,
    minimum_score: float,
    minimum_coverage: float,
) -> str | None:
    """Motivul pentru care o comparație nu poate lega două apariții.

    None înseamnă că perechea se califică pentru grupare.
    """
    if item.score is None:
        return "no_information"
    if item.score < minimum_score:
        return "below_score"
    if item.coverage < minimum_coverage:
        return "below_coverage"
    return None

def build_match_groups(
    scores: Iterable[CandidateScore],
    ontology_source: OntologySource,
    *,
    minimum_score: float,
    minimum_coverage: float,
    incompatible_pairs: Iterable[tuple[URIRef, URIRef]] = (),
) -> tuple[MatchGroup, ...]:
    """Propune grupuri verificând incompatibilitățile la fiecare reunire."""
    if not (0 < minimum_score <= 1 and 0 <= minimum_coverage <= 1):
        raise ValueError("Pragurile de scor și acoperire trebuie să fie valide.")

    blocked = {frozenset(pair) for pair in incompatible_pairs}
    inspect_classes = cache(ClassRelationIndex(ontology_source).inspect)

    def has_conflict(left: MatchOccurrence, right: MatchOccurrence) -> bool:
        return (
            left.frame_id == right.frame_id
            or frozenset((left.occurrence_iri, right.occurrence_iri)) in blocked
            or occurrence_type_status(left, right, inspect_classes) == "disjoint"
        )


    qualified: list[CandidateScore] = []
    link_by_pair: dict[frozenset[URIRef], CandidateScore] = {}

    for item in scores:
        failure = qualification_failure(
            item,
            minimum_score=minimum_score,
            minimum_coverage=minimum_coverage,
        )
        if failure is not None:
            continue

        qualified.append(item)
        pair = frozenset((
            item.candidate.left.occurrence_iri,
            item.candidate.right.occurrence_iri,
        ))
        link_by_pair[pair] = item

    def all_pairs_qualify(
            left_members: tuple[MatchOccurrence, ...],
            right_members: tuple[MatchOccurrence, ...],
    ) -> bool:
        for left_member in left_members:
            for right_member in right_members:
                pair = frozenset((
                    left_member.occurrence_iri,
                    right_member.occurrence_iri,
                ))
                if pair not in link_by_pair:
                    return False
        return True

    ranked = sorted(
        qualified,
        key=lambda item: (
            -(item.score or 0.0),
            -item.coverage,
            str(item.candidate.left.occurrence_iri),
            str(item.candidate.right.occurrence_iri),
        ),
    )

    by_member: dict[URIRef, MatchGroup] = {}

    for link in ranked:
        left, right = link.candidate.left, link.candidate.right
        left_group = by_member.get(left.occurrence_iri)
        right_group = by_member.get(right.occurrence_iri)
        if left_group is not None and left_group is right_group:
            continue

        left_members = left_group.members if left_group else (left,)
        right_members = right_group.members if right_group else (right,)
        if any(has_conflict(a, b) for a in left_members for b in right_members):
            continue

        if not all_pairs_qualify(left_members, right_members):
            continue

        members = tuple(sorted(
            (*left_members, *right_members),
            key=lambda member: str(member.occurrence_iri),
        ))
        left_links = left_group.links if left_group else ()
        right_links = right_group.links if right_group else ()
        group = MatchGroup(members, (*left_links, *right_links, link))

        for member in members:
            by_member[member.occurrence_iri] = group

    return tuple(
        by_member[iri] for iri in sorted(by_member, key=str)
        if by_member[iri].members[0].occurrence_iri == iri
    )
