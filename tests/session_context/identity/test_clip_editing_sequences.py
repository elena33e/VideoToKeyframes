"""Secvențe aleatoare de editări: regulile grupurilor rămân adevărate.

Fiecare secvență pornește de la grupuri fără aparții din același cadru și
aplică operații alese la întâmplare (scoate, mută, unește, adaugă, grupează).
După fiecare operație reușită se verifică regulile de mai jos; un refuz nu
trebuie să schimbe propunerea. Valorile pentru seed sunt fixe, deci rularea
este repetabilă.
"""

import random
import unittest

from rdflib import URIRef

from session_context.identity.clip_matching.grouping import MatchGroup
from session_context.identity.clip_matching.matcher import (
    MatchCandidate,
    MatchOccurrence,
)
from session_context.identity.clip_matching.scoring import CandidateScore
from session_context.identity.resolution.editing import (
    add_member,
    create_group,
    merge_groups,
    move_member,
    remove_member,
)
from session_context.identity.resolution.reasoning import ClipMatchProposals


EX = "https://example.test/sequences#"
KIND = URIRef(EX + "Clasa")
OPERATIONS = ("remove", "move", "merge", "add", "create")


def occurrence(index, frame_number):
    name = "o%02d" % index
    return MatchOccurrence(
        occurrence_iri=URIRef(EX + "occ-" + name),
        individual_iri=URIRef(EX + "ind-" + name),
        frame_id="frame-%d" % frame_number,
        classes=(KIND,),
    )


def scored_link(left, right):
    return CandidateScore(
        candidate=MatchCandidate(left=left, right=right),
        comparisons=(),
        score=0.9,
        coverage=1.0,
    )


def start_proposals(rng):
    """Propunere cu grupuri valide și apariții negrupate, din cadre date."""
    frame_count = rng.randint(6, 12)
    occurrence_count = rng.randint(6, 12)

    occurrences = []
    for index in range(occurrence_count):
        frame_number = rng.randint(1, frame_count)
        occurrences.append(occurrence(index, frame_number))

    pool = list(occurrences)
    rng.shuffle(pool)

    groups = []
    while len(pool) >= 2 and rng.random() < 0.7:
        size = rng.randint(2, 4)
        members = []
        used_frames = []
        rest = []
        for item in pool:
            if len(members) < size and item.frame_id not in used_frames:
                members.append(item)
                used_frames.append(item.frame_id)
            else:
                rest.append(item)
        pool = rest
        if len(members) < 2:
            break

        members.sort(key=lambda member: str(member.occurrence_iri))
        links = []
        for position in range(1, len(members)):
            links.append(scored_link(members[0], members[position]))
        groups.append(MatchGroup(members=tuple(members), links=tuple(links)))

    return ClipMatchProposals(
        groups=tuple(groups),
        snapshot="snapshot",
        separations=(),
        occurrences=tuple(occurrences),
    )


def link_problems(label, group, iris):
    """Legăturile unui grup nu ies din grup și îi leagă pe toți membrii."""
    problems = []
    parent = {}
    for iri in iris:
        parent[iri] = iri

    def find(iri):
        while parent[iri] != iri:
            parent[iri] = parent[parent[iri]]
            iri = parent[iri]
        return iri

    for link in group.links:
        left = link.candidate.left.occurrence_iri
        right = link.candidate.right.occurrence_iri
        if left not in parent or right not in parent:
            problems.append(label + " are o legătură cu capăt în afara grupului")
            continue
        parent[find(left)] = find(right)

    roots = set()
    for iri in iris:
        roots.add(find(iri))
    if len(roots) != 1:
        problems.append(label + " are legături care nu leagă toți membrii")
    return problems


def proposal_problems(proposals, listed):
    """Regulile pe care le respectă orice propunere; listă goală dacă e în regulă."""
    problems = []
    grouped = set()

    for number, group in enumerate(proposals.groups):
        label = "grupul %d" % number
        iris = []
        frames = []
        for member in group.members:
            iris.append(member.occurrence_iri)
            frames.append(member.frame_id)

        if len(iris) < 2:
            problems.append(label + " are sub două apariții")
        if len(set(iris)) != len(iris):
            problems.append(label + " are apariții repetate")
        for iri in iris:
            if iri in grouped:
                problems.append("o apariție este în două grupuri")
            grouped.add(iri)
        if len(set(frames)) != len(frames):
            problems.append(label + " are apariții din același cadru")
        if sorted(iris, key=str) != iris:
            problems.append(label + " are membrii nesortați")

        for left in iris:
            for right in iris:
                if str(left) < str(right) and (left, right) in proposals.separations:
                    problems.append(label + " conține o pereche despărțită")

        problems.extend(link_problems(label, group, iris))

    everything = set()
    for item in listed:
        everything.add(item.occurrence_iri)
    ungrouped = set()
    for item in proposals.ungrouped:
        ungrouped.add(item.occurrence_iri)
    if grouped | ungrouped != everything or grouped & ungrouped:
        problems.append("aparițiile nu se conservă")

    seen_pairs = set()
    for pair in proposals.separations:
        if str(pair[0]) >= str(pair[1]):
            problems.append("o separare nu este în ordine canonică")
        if pair in seen_pairs:
            problems.append("o separare apare de două ori")
        seen_pairs.add(pair)
        if pair[0] not in everything or pair[1] not in everything:
            problems.append("o separare conține o apariție străină")

    if proposals.snapshot != "snapshot":
        problems.append("snapshot-ul s-a schimbat")
    return problems


def short_name(item):
    return str(item.occurrence_iri)[-3:]


def apply_random_operation(rng, proposals, operation):
    """Încearcă operația cu argumente alese la întâmplare.

    Întoarce (propunerea nouă, descrierea) sau (None, None) dacă operația nu
    are pe ce să se aplice în starea curentă. ValueError înseamnă refuz.
    """
    groups = proposals.groups
    ungrouped = proposals.ungrouped

    if operation == "remove" and groups:
        group_index = rng.randrange(len(groups))
        position = rng.randrange(len(groups[group_index].members))
        result = remove_member(proposals, group_index, position)
        return result, ("remove", group_index, position)

    if operation == "move" and groups:
        group_index = rng.randrange(len(groups))
        position = rng.randrange(len(groups[group_index].members))
        target = rng.randrange(len(groups))
        result = move_member(proposals, group_index, position, target)
        return result, ("move", group_index, position, target)

    if operation == "merge" and groups:
        first = rng.randrange(len(groups))
        second = rng.randrange(len(groups))
        result = merge_groups(proposals, first, second)
        return result, ("merge", first, second)

    if operation == "add" and groups and ungrouped:
        chosen = rng.choice(ungrouped)
        target = rng.randrange(len(groups))
        result = add_member(proposals, chosen, target)
        return result, ("add", short_name(chosen), target)

    if operation == "create" and ungrouped:
        size = rng.randint(1, min(4, len(ungrouped)))
        chosen = tuple(rng.sample(list(ungrouped), size))
        result = create_group(proposals, chosen)
        names = []
        for item in chosen:
            names.append(short_name(item))
        return result, ("create", names)

    return None, None


def run_sequence(seed, steps, counts):
    """Întoarce (probleme, jurnal); counts numără operațiile reușite pe fel."""
    rng = random.Random(seed)
    proposals = start_proposals(rng)
    listed = proposals.occurrences
    log = []

    for _ in range(steps):
        operation = rng.choice(OPERATIONS)
        before = proposals
        try:
            result, description = apply_random_operation(
                rng, proposals, operation,
            )
        except ValueError:
            if proposals != before:
                return ["un refuz a schimbat propunerea"], log
            continue

        if result is None:
            continue

        proposals = result
        log.append(description)
        counts[operation] = counts.get(operation, 0) + 1

        problems = proposal_problems(proposals, listed)
        if problems:
            return problems, log
    return [], log


class ProposalProblemsTest(unittest.TestCase):
    """Verificarea însăși trebuie să prindă încălcările pe care le caută."""

    def setUp(self):
        self.a = occurrence(0, 1)
        self.b = occurrence(1, 2)
        self.c = occurrence(2, 3)
        self.d = occurrence(3, 2)
        self.listed = (self.a, self.b, self.c, self.d)

    def proposals_with(self, groups, separations=(), listed=None):
        if listed is None:
            listed = self.listed
        return ClipMatchProposals(
            groups=tuple(groups),
            snapshot="snapshot",
            separations=separations,
            occurrences=tuple(listed),
        )

    def pair(self, first, second):
        return MatchGroup(
            members=(first, second), links=(scored_link(first, second),),
        )

    def joined_text(self, problems):
        return " | ".join(problems)

    def test_a_valid_proposal_has_no_problems(self):
        proposals = self.proposals_with([self.pair(self.a, self.b)])

        self.assertEqual(proposal_problems(proposals, self.listed), [])

    def test_members_from_the_same_frame_are_reported(self):
        proposals = self.proposals_with([self.pair(self.b, self.d)])

        problems = proposal_problems(proposals, self.listed)

        self.assertIn("același cadru", self.joined_text(problems))

    def test_links_that_leave_a_member_out_are_reported(self):
        group = MatchGroup(
            members=(self.a, self.b, self.c),
            links=(scored_link(self.a, self.b),),
        )
        proposals = self.proposals_with([group])

        problems = proposal_problems(proposals, self.listed)

        self.assertIn("nu leagă toți membrii", self.joined_text(problems))

    def test_a_group_with_one_member_is_reported(self):
        group = MatchGroup(members=(self.a,), links=())
        proposals = self.proposals_with([group])

        problems = proposal_problems(proposals, self.listed)

        self.assertIn("sub două apariții", self.joined_text(problems))

    def test_a_separated_pair_inside_a_group_is_reported(self):
        proposals = self.proposals_with(
            [self.pair(self.a, self.b)],
            separations=((self.a.occurrence_iri, self.b.occurrence_iri),),
        )

        problems = proposal_problems(proposals, self.listed)

        self.assertIn("pereche despărțită", self.joined_text(problems))

    def test_an_occurrence_in_two_groups_is_reported(self):
        proposals = self.proposals_with([
            self.pair(self.a, self.b),
            self.pair(self.a, self.c),
        ])

        problems = proposal_problems(proposals, self.listed)

        self.assertIn("în două grupuri", self.joined_text(problems))

    def test_an_occurrence_missing_from_the_list_is_reported(self):
        proposals = self.proposals_with(
            [self.pair(self.a, self.b)], listed=(self.a, self.b),
        )

        problems = proposal_problems(proposals, self.listed)

        self.assertIn("nu se conservă", self.joined_text(problems))

    def test_a_separation_out_of_order_is_reported(self):
        proposals = self.proposals_with(
            [],
            separations=((self.b.occurrence_iri, self.a.occurrence_iri),),
        )

        problems = proposal_problems(proposals, self.listed)

        self.assertIn("ordine canonică", self.joined_text(problems))


class EditingSequencesTest(unittest.TestCase):
    SEEDS = 2000
    STEPS = 40

    def test_random_sequences_keep_the_rules(self):
        counts = {}
        for seed in range(self.SEEDS):
            problems, log = run_sequence(seed, self.STEPS, counts)
            if problems:
                self.fail(
                    "seed %d: %s; ultimele operații: %s"
                    % (seed, problems, log[-6:])
                )

        # Fără asta, un cod care refuză orice ar trece verificarea degeaba.
        for operation in OPERATIONS:
            self.assertGreater(
                counts.get(operation, 0), 20, "operația " + operation,
            )


if __name__ == "__main__":
    unittest.main()
