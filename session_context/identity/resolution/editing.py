"""Editarea propunerilor de grupuri, înainte de confirmare.

Funcțiile sunt pure: întorc o propunere nouă, cu același snapshot, și nu
ating contextul sesiunii. Separările sunt perechi de apariții pe care
expertul le-a despărțit; la confirmare devin decizii "different_objects".
"""

from dataclasses import replace

from rdflib import URIRef

from ..clip_matching.grouping import MatchGroup
from ..clip_matching.matcher import MatchCandidate, MatchOccurrence
from ..clip_matching.scoring import CandidateScore
from .reasoning import ClipMatchProposals
from ..connectivity import missing_links
from ..graph import SAME_FRAME_MESSAGE


class ConfirmedGroupError(ValueError):
    """Editarea ar despărți două apariții din același grup confirmat."""
def group_index_of(
    proposals: ClipMatchProposals,
    occurrence: MatchOccurrence,
) -> int | None:
    """Poziția grupului care conține apariția dată, sau None."""
    for index, group in enumerate(proposals.groups):
        for member in group.members:
            if member.occurrence_iri == occurrence.occurrence_iri:
                return index
    return None

def _group_at(proposals: ClipMatchProposals, group_index: int) -> MatchGroup:
    if not 0 <= group_index < len(proposals.groups):
        raise ValueError("Grupul nu există în propunere.")
    return proposals.groups[group_index]


def _manual_link(
    left: MatchOccurrence,
    right: MatchOccurrence,
) -> CandidateScore:
    """Legătură făcută de expert: nu are comparații, scor sau acoperire."""
    first, second = sorted(
        (left, right), key=lambda member: str(member.occurrence_iri),
    )
    return CandidateScore(
        candidate=MatchCandidate(left=first, right=second),
        comparisons=(),
        score=None,
        coverage=0.0,
    )


def _connected_links(
    members: tuple[MatchOccurrence, ...],
    links: tuple[CandidateScore, ...],
) -> tuple[CandidateScore, ...]:
    """Legăturile date, plus legături manuale până când membrii sunt conecși.

    Confirmarea înregistrează perechile din legături, deci un grup ale
    cărui legături nu leagă toți membrii ar fi confirmat ca mai multe
    grupuri. Capetele fiecărei legături trebuie să fie în members.
    """
    occurrences = {}
    for member in members:
        occurrences[member.occurrence_iri] = member

    pairs = []
    for link in links:
        pairs.append((
            link.candidate.left.occurrence_iri,
            link.candidate.right.occurrence_iri,
        ))

    result = list(links)
    for left, right in missing_links(tuple(occurrences), pairs):
        result.append(_manual_link(occurrences[left], occurrences[right]))
    return tuple(result)


def _separation_pair(
    left: MatchOccurrence,
    right: MatchOccurrence,
) -> tuple[URIRef, URIRef]:
    """Perechea de apariții în ordine canonică, ca să nu apară în ambele sensuri."""
    first, second = sorted(
        (left.occurrence_iri, right.occurrence_iri), key=str,
    )
    return (first, second)


def _add_separations(
    existing: tuple[tuple[URIRef, URIRef], ...],
    member: MatchOccurrence,
    others: list[MatchOccurrence],
) -> tuple[tuple[URIRef, URIRef], ...]:
    """Adaugă perechile (member, fiecare alta), fără dubluri, în ordine canonică."""
    result = list(existing)
    for other in others:
        pair = _separation_pair(member, other)
        if pair not in result:
            result.append(pair)
    return tuple(result)

def _require_separable(
    proposals: ClipMatchProposals,
    removed: MatchOccurrence,
    remaining: list[MatchOccurrence],
) -> None:
    """Refuză despărțirea a două apariții din același grup confirmat."""
    for confirmed in proposals.confirmed_groups:
        if removed.occurrence_iri not in confirmed:
            continue

        for member in remaining:
            if member.occurrence_iri in confirmed:
                raise ConfirmedGroupError(
                    "Apariția face parte dintr-un grup confirmat. "
                    "Folosește «Scoate din grupul confirmat…» din Revizie."
                )

def remove_member(
    proposals: ClipMatchProposals,
    group_index: int,
    position: int,
) -> ClipMatchProposals:
    """Scoate o apariție dintr-un grup și o desparte de membrii rămași.

    Apariția scoasă rămâne negrupată. Dacă grupul rămâne cu mai puțin de
    doi membri, dispare, iar separarea se păstrează. Dacă legăturile
    rămase nu mai leagă toți membrii, se adaugă legături manuale.
    Se refuză dacă apariția este în același grup confirmat cu un membru rămas.
    """
    group = _group_at(proposals, group_index)
    if not 0 <= position < len(group.members):
        raise ValueError("Apariția nu există în grup.")

    removed = group.members[position]

    remaining = []
    for index, member in enumerate(group.members):
        if index != position:
            remaining.append(member)

    _require_separable(proposals, removed, remaining)

    kept_links = []
    for link in group.links:
        touches_removed = (
            link.candidate.left.occurrence_iri == removed.occurrence_iri
            or link.candidate.right.occurrence_iri == removed.occurrence_iri
        )
        if not touches_removed:
            kept_links.append(link)

    separations = _add_separations(proposals.separations, removed, remaining)

    groups = list(proposals.groups)
    if len(remaining) < 2:
        del groups[group_index]
    else:
        members = tuple(remaining)
        links = _connected_links(members, tuple(kept_links))
        groups[group_index] = MatchGroup(members=members, links=links)

    return replace(proposals, groups=tuple(groups), separations=separations)

def _require_compatible(
    proposals: ClipMatchProposals,
    moved: MatchOccurrence,
    target: MatchGroup,
) -> None:
    """Refuză o apariție într-un grup cu membru din același cadru sau separat."""
    for member in target.members:
        if member.frame_id == moved.frame_id:
            raise ValueError(SAME_FRAME_MESSAGE)
        if _separation_pair(moved, member) in proposals.separations:
            raise ValueError(
                "Apariția a fost despărțită anterior de un membru al grupului."
            )


def _add_member(
    proposals: ClipMatchProposals,
    group_index: int,
    member: MatchOccurrence,
) -> ClipMatchProposals:
    """Adaugă o apariție unui grup, legată de el printr-o legătură manuală."""
    group = proposals.groups[group_index]

    ordered = list(group.members)
    ordered.append(member)
    ordered.sort(key=lambda item: str(item.occurrence_iri))
    members = tuple(ordered)

    links = _connected_links(members, group.links)

    groups = list(proposals.groups)
    groups[group_index] = MatchGroup(members=members, links=links)
    return replace(proposals, groups=tuple(groups))


def move_member(
    proposals: ClipMatchProposals,
    from_index: int,
    position: int,
    to_index: int,
) -> ClipMatchProposals:
    """Mută o apariție dintr-un grup în altul.

    Apariția este scoasă din grupul vechi, ca în remove_member (se desparte
    de membrii lui), și adăugată grupului nou printr-o legătură manuală.
    Se refuză mutarea într-un grup care are un membru din același cadru sau
    de care apariția a fost deja despărțită. Dacă grupul vechi dispare,
    indicii grupurilor de după el se mută cu o poziție.
    """
    source = _group_at(proposals, from_index)
    target = _group_at(proposals, to_index)
    if from_index == to_index:
        raise ValueError("Apariția este deja în acest grup.")
    if not 0 <= position < len(source.members):
        raise ValueError("Apariția nu există în grup.")

    moved = source.members[position]
    _require_compatible(proposals, moved, target)

    after_removal = remove_member(proposals, from_index, position)

    target_index = to_index
    source_disappeared = len(after_removal.groups) < len(proposals.groups)
    if source_disappeared and to_index > from_index:
        target_index = to_index - 1

    return _add_member(after_removal, target_index, moved)

def add_member(
    proposals: ClipMatchProposals,
    occurrence: MatchOccurrence,
    to_index: int,
) -> ClipMatchProposals:
    """Adaugă unui grup o apariție care nu este în niciun grup.

    Apariția se leagă de grup printr-o legătură manuală. Se refuză adăugarea
    într-un grup care are un membru din același cadru sau de care apariția
    a fost deja despărțită. Indicii grupurilor nu se schimbă.
    """
    if group_index_of(proposals, occurrence) is not None:
        raise ValueError("Apariția este deja într-un grup.")

    target = _group_at(proposals, to_index)
    _require_compatible(proposals, occurrence, target)
    return _add_member(proposals, to_index, occurrence)

def create_group(
    proposals: ClipMatchProposals,
    occurrences: tuple[MatchOccurrence, ...],
) -> ClipMatchProposals:
    """Face un grup nou din apariții care nu sunt în niciun grup.

    Grupul nou se adaugă la sfârșitul listei, deci indicii celorlalte
    grupuri nu se schimbă. Aparițiile se leagă între ele prin legături
    manuale. Se refuză dacă sunt mai puțin de două, dacă una este deja
    într-un grup, dacă două sunt din același cadru sau dacă două au fost
    despărțite anterior.
    """
    if len(occurrences) < 2:
        raise ValueError("Un grup are cel puțin două apariții.")

    seen = []
    for occurrence in occurrences:
        if occurrence.occurrence_iri in seen:
            raise ValueError("Aceeași apariție a fost aleasă de două ori.")
        seen.append(occurrence.occurrence_iri)
        if group_index_of(proposals, occurrence) is not None:
            raise ValueError("Apariția este deja într-un grup.")

    for position, left in enumerate(occurrences):
        for right in occurrences[position + 1:]:
            if left.frame_id == right.frame_id:
                raise ValueError(SAME_FRAME_MESSAGE)
            if _separation_pair(left, right) in proposals.separations:
                raise ValueError(
                    "Două dintre apariții au fost despărțite anterior."
                )

    ordered = list(occurrences)
    ordered.sort(key=lambda item: str(item.occurrence_iri))
    members = tuple(ordered)

    links = _connected_links(members, ())
    group = MatchGroup(members=members, links=links)
    return replace(proposals, groups=proposals.groups + (group,))

def merge_groups(
    proposals: ClipMatchProposals,
    first_index: int,
    second_index: int,
) -> ClipMatchProposals:
    """Unește două grupuri într-unul singur.

    Grupul rezultat ia locul celui cu indicele mai mic, iar celălalt dispare
    (indicii de după el se mută cu o poziție). Legăturile ambelor grupuri se
    păstrează și se adaugă o legătură manuală între ele. Se refuză unirea
    dacă grupurile au apariții din același cadru sau apariții despărțite.
    """
    if first_index == second_index:
        raise ValueError("Alege două grupuri diferite.")
    kept_index = min(first_index, second_index)
    removed_index = max(first_index, second_index)
    kept = _group_at(proposals, kept_index)
    removed = _group_at(proposals, removed_index)
    for member in kept.members:
        _require_compatible(proposals, member, removed)

    ordered = list(kept.members)
    for member in removed.members:
        ordered.append(member)
    ordered.sort(key=lambda item: str(item.occurrence_iri))
    members = tuple(ordered)

    links = _connected_links(members, kept.links + removed.links)

    groups = list(proposals.groups)
    groups[kept_index] = MatchGroup(members=members, links=links)
    del groups[removed_index]
    return replace(proposals, groups=tuple(groups))