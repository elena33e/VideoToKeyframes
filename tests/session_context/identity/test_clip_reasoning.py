"""Verificarea și confirmarea grupurilor propuse pentru un clip."""

import json
import unittest
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock, patch

from rdflib import Graph, Literal, OWL, RDF, RDFS, URIRef

from ontology.reader import OntologySource
from ontology_population.review import build_review_frames
from ontology_population.state import (
    PopulatedFrame,
    prepare_population_state,
)
from reasoning.cache import ReasoningCache
from session_context.graph import build_session_context, occurrence_frames
from session_context.identity.abox import prepare_clip_abox
from session_context.identity.clip_matching.grouping import MatchGroup
from session_context.identity.clip_matching.matcher import (
    MatchCandidate,
    MatchOccurrence,
    clip_occurrences,
)
from session_context.identity.clip_matching.scoring import CandidateScore
from session_context.identity.graph import (
    CTX,
    active_decisions,
    object_for_occurrence,
    record_identity_decision,
    retract_decision,
)
from session_context.identity.models import (
    IdentityDecision,
    IdentityRetraction,
    TrackedObject,
)
from session_context.identity.resolution.confirmation import (
    apply_clip_match_confirmation,
    check_selected_match_groups,
    prepare_clip_match_confirmation,
)
from session_context.identity.resolution.editing import remove_member
from session_context.identity.resolution.reasoning import (
    ClipMatchProposals,
    clip_match_snapshot,
    propose_clip_match_groups,
    verify_selected_match_groups,
)

import tests.ontology_population.test_population_sources as fixtures


ITEM = URIRef("https://example.test/population#Item")
FRAME_COUNT = 4
SCORES_TARGET = "session_context.identity.resolution.reasoning.iter_clip_scores"


class ClipReasoningTest(unittest.TestCase):
    def setUp(self):
        population_fixture = fixtures.PopulationSourcesTest()
        population_fixture.setUp()

        observations = []
        for index in range(FRAME_COUNT):
            observations.append(population_fixture.observation(f"frame-{index}"))

        populated = population_fixture.populate(observations)
        session = population_fixture.session_document()
        self.context = build_session_context(session)
        self.source = OntologySource(
            path=Path(__file__).resolve(),
            graph=Graph().parse(data=fixtures.ONTOLOGY, format="turtle"),
            rdf_format="turtle",
            source_sha256=sha256(fixtures.ONTOLOGY.encode()).hexdigest(),
        )

        sources = {}
        for analysis_id, saved in population_fixture.saved.items():
            sources[analysis_id] = {
                "frame_id": saved["frame_id"],
                "image_path": None,
                "image_sha256": saved["image_sha256"],
            }
        report = {
            "ontology_source_sha256": self.source.source_sha256,
            "sources": sources,
            **asdict(populated),
        }

        populated_frames = []
        for frame in build_review_frames(session, report):
            populated_frames.append(
                PopulatedFrame.from_candidate(frame, self.source)
            )

        frame_by_occurrence = occurrence_frames(self.context)
        self.graphs = {}
        self.revisions_by_occurrence = {}
        self.individuals = {}
        self.frame_ids = {}
        occurrences = []
        for entry in populated_frames:
            frame = entry.source
            occurrence = URIRef(frame.observation["entities"][0]["id"])
            individual = URIRef(frame.entity_iris_by_source_id["e1"])
            graph = entry.revision.graph
            graph.add((individual, RDF.type, ITEM))

            self.graphs[occurrence] = graph
            self.revisions_by_occurrence[occurrence] = entry.revision
            self.individuals[occurrence] = individual
            self.frame_ids[occurrence] = frame_by_occurrence[occurrence]
            occurrences.append(occurrence)

        self.a, self.b, self.c, self.d = occurrences
        self.population = prepare_population_state(
            populated_frames,
            context=self.context,
            ontology_source=self.source,
        )
        self.cache = Mock(spec=ReasoningCache)
        self.cache.verify.return_value = {"status": "consistent"}

    def match_occurrence(self, occurrence):
        return MatchOccurrence(
            occurrence_iri=occurrence,
            individual_iri=self.individuals[occurrence],
            frame_id=self.frame_ids[occurrence],
            classes=(ITEM,),
        )

    def link(self, left, right, score):
        candidate = MatchCandidate(
            self.match_occurrence(left),
            self.match_occurrence(right),
        )
        return CandidateScore(
            candidate=candidate,
            comparisons=(),
            score=score,
            coverage=1.0,
        )

    def group_of(self, *links):
        occurrences = set()
        for link in links:
            occurrences.add(link.candidate.left.occurrence_iri)
            occurrences.add(link.candidate.right.occurrence_iri)

        members = []
        for occurrence in sorted(occurrences, key=str):
            members.append(self.match_occurrence(occurrence))
        return MatchGroup(tuple(members), tuple(links))

    def proposals_for(self, *groups):
        abox = prepare_clip_abox(
            self.context, self.population, self.source, use_revisions=True,
        )
        snapshot = clip_match_snapshot(
            self.context, abox.graph_fingerprints, self.source,
        )
        return ClipMatchProposals(groups=tuple(groups), snapshot=snapshot)

    def record_decision(self, left, right, outcome, tracked=None):
        object_id = tracked.object_id if tracked is not None else None
        decision = IdentityDecision(
            session_id=self.context.session_id,
            left_occurrence_iri=str(left),
            right_occurrence_iri=str(right),
            outcome=outcome,
            object_id=object_id,
            decided_by="operator",
            justification="Decizie de test.",
        )
        record_identity_decision(self.context, decision, new_object=tracked)
        return decision

    def retract(self, decision):
        retract_decision(
            self.context,
            IdentityRetraction(
                session_id=self.context.session_id,
                decision_id=decision.decision_id,
                decided_by="operator",
                justification="Retragere de test.",
            ),
        )

    def verify(self, proposals, *groups):
        return verify_selected_match_groups(
            proposals,
            groups,
            context=self.context,
            population=self.population,
            ontology_source=self.source,
            cache=self.cache,
        )

    def check_selection(self, proposals, *groups):
        return check_selected_match_groups(
            proposals,
            groups,
            context=self.context,
            population=self.population,
            ontology_source=self.source,
            cache=self.cache,
        )

    def prepare(self, proposals, *groups):
        return prepare_clip_match_confirmation(
            proposals,
            groups,
            context=self.context,
            population=self.population,
            ontology_source=self.source,
            cache=self.cache,
            decided_by="operator",
            justification="Verificat manual.",
        )

    def apply(self, prepared):
        return apply_clip_match_confirmation(
            prepared,
            context=self.context,
            population=self.population,
            ontology_source=self.source,
        )

    def stored_quads(self):
        return set(self.context.dataset.quads((None, None, None, None)))

    def member_iris(self, group):
        iris = set()
        for member in group.members:
            iris.add(member.occurrence_iri)
        return iris

    # --- propunere -----------------------------------------------------

    def propose(self):
        scores = (
            self.link(self.a, self.b, 0.95),
            self.link(self.b, self.c, 0.90),
            self.link(self.a, self.c, 0.85),
        )

        def fake_scores(*args, **kwargs):
            return iter(scores)

        with patch(SCORES_TARGET, fake_scores):
            return propose_clip_match_groups(
                context=self.context,
                population=self.population,
                ontology_source=self.source,
                minimum_score=0.70,
                minimum_coverage=0.50,
            )

    def test_proposals_list_every_occurrence_of_the_clip(self):
        proposals = self.propose()

        listed = set()
        for item in proposals.occurrences:
            listed.add(item.occurrence_iri)
        self.assertEqual({self.a, self.b, self.c, self.d}, listed)

    def test_an_occurrence_outside_every_group_is_ungrouped(self):
        proposals = self.propose()

        ungrouped = []
        for item in proposals.ungrouped:
            ungrouped.append(item.occurrence_iri)
        self.assertEqual([self.d], ungrouped)

    def test_groups_are_proposed_when_no_decision_blocks_a_pair(self):
        proposals = self.propose()

        self.assertEqual(1, len(proposals.groups))
        self.assertEqual(
            {self.a, self.b, self.c},
            self.member_iris(proposals.groups[0]),
        )

    def test_proposals_carry_the_confirmed_groups(self):
        tracked = TrackedObject(session_id=self.context.session_id)
        self.record_decision(self.a, self.b, "same_object", tracked)

        proposals = self.propose()

        self.assertEqual(
            (frozenset((self.a, self.b)),), proposals.confirmed_groups,
        )

    def test_different_objects_decision_blocks_the_merge(self):
        self.record_decision(self.a, self.c, "different_objects")

        proposals = self.propose()

        self.assertEqual(1, len(proposals.groups))
        self.assertEqual(
            {self.a, self.b},
            self.member_iris(proposals.groups[0]),
        )

    def test_retracted_separation_no_longer_blocks_the_merge(self):
        separation = self.record_decision(
            self.a, self.c, "different_objects",
        )
        self.retract(separation)

        proposals = self.propose()

        self.assertEqual(1, len(proposals.groups))
        self.assertEqual(
            {self.a, self.b, self.c},
            self.member_iris(proposals.groups[0]),
        )

    # --- verificare ----------------------------------------------------

    def test_existing_decisions_enter_both_graphs(self):
        self.make_selection_incompatible()
        tracked = TrackedObject(session_id=self.context.session_id)
        self.record_decision(self.a, self.c, "same_object", tracked)
        self.record_decision(self.a, self.b, "unresolved")
        group = self.group_of(self.link(self.b, self.d, 0.9))
        proposals = self.proposals_for(group)
        before = self.stored_quads()

        check = self.verify(proposals, group)

        checked = self.cache.verify.call_args_list[0].args[1]
        baseline = self.cache.verify.call_args_list[1].args[1]
        self.assertEqual("incompatible", check.status)
        self.assertEqual(
            1, len(list(baseline.triples((None, OWL.sameAs, None)))),
        )
        self.assertFalse(any(baseline.triples((None, OWL.differentFrom, None))))
        self.assertEqual(1, len(set(checked) - set(baseline)))
        self.assertEqual(before, self.stored_quads())

    def test_common_graph_is_checked_only_after_a_contradiction(self):
        group = self.group_of(self.link(self.a, self.b, 0.9))
        proposals = self.proposals_for(group)

        # Răspunsurile reasonerului: întâi cu grupul, apoi graful comun.
        cases = (
            (("consistent",), "compatible"),
            (("inconsistent", "consistent"), "incompatible"),
            (("inconsistent", "inconsistent"), "baseline_inconsistent"),
            (("reference_inconsistent",), "baseline_inconsistent"),
            (("error",), "error"),
            (("inconsistent", "error"), "error"),
        )
        for answers, expected in cases:
            with self.subTest(answers=answers):
                reports = []
                for answer in answers:
                    reports.append({"status": answer})
                self.cache.reset_mock()
                self.cache.verify.side_effect = reports

                check = self.verify(proposals, group)

                self.assertEqual(expected, check.status)
                self.assertEqual(
                    len(answers), self.cache.verify.call_count,
                )

    def test_selection_must_come_from_the_current_proposals(self):
        group = self.group_of(self.link(self.a, self.b, 0.9))
        other = self.group_of(self.link(self.c, self.d, 0.9))
        proposals = self.proposals_for(group)

        with self.assertRaisesRegex(ValueError, "din afara propunerii"):
            self.verify(proposals, other)
        with self.assertRaisesRegex(ValueError, "fără duplicate"):
            self.verify(proposals, group, group)
        with self.assertRaisesRegex(ValueError, "cel puțin un grup"):
            self.verify(proposals)

    def test_changed_session_data_invalidates_the_proposals(self):
        group = self.group_of(self.link(self.a, self.b, 0.9))
        proposals = self.proposals_for(group)

        individual = self.individuals[self.a]
        self.graphs[self.a].add((individual, RDFS.label, Literal("editat")))
        with self.assertRaisesRegex(ValueError, "Datele sesiunii s-au schimbat"):
            self.verify(proposals, group)

    def test_new_decision_invalidates_the_proposals(self):
        group = self.group_of(self.link(self.a, self.b, 0.9))
        proposals = self.proposals_for(group)

        self.record_decision(self.c, self.d, "unresolved")
        with self.assertRaisesRegex(ValueError, "Datele sesiunii s-au schimbat"):
            self.verify(proposals, group)

    def test_hermit_rejects_a_group_that_contradicts_a_decision(self):
        self.record_decision(self.a, self.c, "different_objects")
        self.cache = ReasoningCache()
        pair_group = self.group_of(self.link(self.a, self.b, 0.9))
        chain_group = self.group_of(
            self.link(self.a, self.b, 0.9),
            self.link(self.b, self.c, 0.8),
        )
        proposals = self.proposals_for(pair_group, chain_group)

        pair_check = self.verify(proposals, pair_group)
        chain_check = self.verify(proposals, chain_group)

        self.assertEqual("compatible", pair_check.status, pair_check.report)
        self.assertEqual("incompatible", chain_check.status, chain_check.report)
        self.assertFalse(
            any(self.context.identities.triples((None, OWL.sameAs, None)))
        )

    # --- regulile de identitate, înainte de HermiT ----------------------

    def assert_refused_before_hermit(self, message, proposals, group):
        """„Verifică” și „Confirmă” refuză la fel, fără să pornească HermiT."""
        before = self.stored_quads()
        operations = (
            ("verifică", self.check_selection),
            ("confirmă", self.prepare),
        )
        for label, operation in operations:
            with self.subTest(operation=label):
                with self.assertRaisesRegex(ValueError, message):
                    operation(proposals, group)
                self.cache.verify.assert_not_called()
                self.assertEqual(before, self.stored_quads())

    def test_recorded_separation_is_refused_before_hermit(self):
        self.record_decision(self.a, self.c, "different_objects")
        group = self.group_of(
            self.link(self.a, self.b, 0.9),
            self.link(self.b, self.c, 0.8),
        )

        self.assert_refused_before_hermit(
            "separat anterior", self.proposals_for(group), group,
        )

    def test_pending_separation_from_a_confirmed_group_is_refused(self):
        # D este despărțit de A, dar grupat cu B, din același grup confirmat.
        tracked = TrackedObject(session_id=self.context.session_id)
        self.record_decision(self.a, self.b, "same_object", tracked)
        group = self.group_of(self.link(self.b, self.d, 0.9))
        proposals = replace(
            self.proposals_for(group), separations=((self.a, self.d),),
        )

        self.assert_refused_before_hermit(
            "separat anterior", proposals, group,
        )

    def test_uniting_two_confirmed_groups_is_refused_before_hermit(self):
        first = TrackedObject(session_id=self.context.session_id)
        second = TrackedObject(session_id=self.context.session_id)
        self.record_decision(self.a, self.b, "same_object", first)
        self.record_decision(self.c, self.d, "same_object", second)
        group = self.group_of(self.link(self.b, self.c, 0.9))

        self.assert_refused_before_hermit(
            "Selecția ar uni", self.proposals_for(group), group,
        )

    def test_a_valid_selection_is_checked_without_changing_the_context(self):
        group = self.group_of(self.link(self.a, self.b, 0.9))
        proposals = replace(
            self.proposals_for(group), separations=((self.a, self.c),),
        )
        before = self.stored_quads()

        check = self.check_selection(proposals, group)

        self.assertEqual("compatible", check.status)
        self.assertEqual(before, self.stored_quads())

    # --- confirmare ----------------------------------------------------

    def test_confirmation_is_staged_first_and_applied_afterwards(self):
        group = self.group_of(
            self.link(self.a, self.b, 0.9),
            self.link(self.b, self.c, 0.8),
        )
        proposals = self.proposals_for(group)
        before = self.stored_quads()

        prepared = self.prepare(proposals, group)

        self.assertEqual("compatible", prepared.check.status)
        self.assertEqual(2, len(prepared.decision_iris))
        self.assertEqual(2, prepared.pair_count)
        self.assertEqual(0, prepared.separation_count)
        self.assertEqual(before, self.stored_quads())

        decisions = self.apply(prepared)

        self.assertEqual(prepared.decision_iris, decisions)
        first = object_for_occurrence(self.context, self.a)
        self.assertIsNotNone(first)
        self.assertEqual(first, object_for_occurrence(self.context, self.b))
        self.assertEqual(first, object_for_occurrence(self.context, self.c))
        self.assertIsNone(object_for_occurrence(self.context, self.d))

    def test_author_and_justification_are_required(self):
        group = self.group_of(self.link(self.a, self.b, 0.9))
        proposals = self.proposals_for(group)

        with self.assertRaisesRegex(ValueError, "autorul și justificarea"):
            prepare_clip_match_confirmation(
                proposals,
                (group,),
                context=self.context,
                population=self.population,
                ontology_source=self.source,
                cache=self.cache,
                decided_by=" ",
                justification="Verificat manual.",
            )

    def make_selection_incompatible(self):
        """HermiT respinge grupurile selectate și acceptă graful comun."""
        self.cache.verify.side_effect = [
            {"status": "inconsistent"},
            {"status": "consistent"},
        ]

    def test_incompatible_selection_stages_nothing(self):
        self.make_selection_incompatible()
        group = self.group_of(
            self.link(self.a, self.b, 0.9),
            self.link(self.b, self.c, 0.8),
        )
        proposals = self.proposals_for(group)

        prepared = self.prepare(proposals, group)

        self.assertEqual("incompatible", prepared.check.status)
        self.assertEqual(frozenset(), prepared.additions)
        self.assertEqual((), prepared.decision_iris)
        self.assertEqual(0, prepared.pair_count)
        self.assertEqual(0, prepared.separation_count)
        with self.assertRaisesRegex(ValueError, "selecție compatibilă"):
            self.apply(prepared)

    def test_group_extends_an_object_that_is_already_tracked(self):
        tracked = TrackedObject(session_id=self.context.session_id)
        self.record_decision(self.a, self.b, "same_object", tracked)
        group = self.group_of(
            self.link(self.a, self.b, 0.9),
            self.link(self.b, self.c, 0.8),
        )
        proposals = self.proposals_for(group)

        prepared = self.prepare(proposals, group)
        self.apply(prepared)

        # Perechea a-b exista deja, deci se înregistrează doar b-c.
        self.assertEqual(1, len(prepared.decision_iris))
        first = object_for_occurrence(self.context, self.a)
        self.assertEqual(first, object_for_occurrence(self.context, self.c))

    def test_pair_already_recorded_produces_no_decision(self):
        tracked = TrackedObject(session_id=self.context.session_id)
        self.record_decision(self.a, self.b, "same_object", tracked)
        group = self.group_of(self.link(self.a, self.b, 0.9))
        proposals = self.proposals_for(group)

        prepared = self.prepare(proposals, group)

        self.assertEqual((), prepared.decision_iris)
        self.assertEqual(0, prepared.pair_count)
        self.assertEqual(0, prepared.separation_count)
        self.assertEqual((), self.apply(prepared))

    def test_group_cannot_unite_two_tracked_objects(self):
        first = TrackedObject(session_id=self.context.session_id)
        second = TrackedObject(session_id=self.context.session_id)
        self.record_decision(self.a, self.b, "same_object", first)
        self.record_decision(self.c, self.d, "same_object", second)
        group = self.group_of(self.link(self.b, self.c, 0.9))
        proposals = self.proposals_for(group)

        with self.assertRaisesRegex(ValueError, "două grupuri deja confirmate"):
            self.prepare(proposals, group)

    def test_apply_rejects_a_session_changed_after_verification(self):
        group = self.group_of(self.link(self.a, self.b, 0.9))
        proposals = self.proposals_for(group)
        prepared = self.prepare(proposals, group)

        self.record_decision(self.c, self.d, "unresolved")

        with self.assertRaisesRegex(ValueError, "s-au schimbat după verificare"):
            self.apply(prepared)

    def test_apply_rejects_a_retraction_made_after_verification(self):
        separation = self.record_decision(
            self.c, self.d, "different_objects",
        )
        group = self.group_of(self.link(self.a, self.b, 0.9))
        proposals = self.proposals_for(group)
        prepared = self.prepare(proposals, group)

        self.retract(separation)

        with self.assertRaisesRegex(ValueError, "s-au schimbat după verificare"):
            self.apply(prepared)

    # --- ștergerea unui individ din revizie ----------------------------

    def remove_individual_of(self, occurrence):
        revision = self.revisions_by_occurrence[occurrence]
        removed = revision.remove_individual(self.individuals[occurrence])
        self.assertTrue(removed)
        return revision

    def test_deleted_individual_leaves_the_clip_abox(self):
        revision = self.remove_individual_of(self.a)

        abox = prepare_clip_abox(
            self.context, self.population, self.source, use_revisions=True,
        )
        listed = set()
        for item in clip_occurrences(self.context, abox):
            listed.add(item.occurrence_iri)

        self.assertNotIn(self.a, abox.bindings)
        self.assertEqual({self.b, self.c, self.d}, listed)
        remaining = list(abox.graph.triples((self.individuals[self.a], None, None)))
        self.assertEqual([], remaining)

        self.assertTrue(revision.undo())
        restored = prepare_clip_abox(
            self.context, self.population, self.source, use_revisions=True,
        )
        self.assertIn(self.a, restored.bindings)

    def test_deleting_an_individual_invalidates_the_proposals(self):
        group = self.group_of(self.link(self.a, self.b, 0.9))
        proposals = self.proposals_for(group)

        self.remove_individual_of(self.a)

        with self.assertRaisesRegex(ValueError, "Datele sesiunii s-au schimbat"):
            self.verify(proposals, group)

    def test_apply_rejects_an_individual_deleted_after_verification(self):
        group = self.group_of(self.link(self.a, self.b, 0.9))
        proposals = self.proposals_for(group)
        prepared = self.prepare(proposals, group)

        self.remove_individual_of(self.a)

        with self.assertRaisesRegex(ValueError, "s-au schimbat după verificare"):
            self.apply(prepared)


    # --- separări la confirmare ----------------------------------------

    def recorded_pairs(self, outcome):
        graph = self.context.identities
        pairs = []
        for decision in graph.subjects(CTX.identityOutcome, Literal(outcome)):
            left = graph.value(decision, CTX.leftOccurrence, any=False)
            right = graph.value(decision, CTX.rightOccurrence, any=False)
            pairs.append(frozenset((left, right)))
        return pairs

    def position_of(self, group, occurrence):
        for position, member in enumerate(group.members):
            if member.occurrence_iri == occurrence:
                return position
        raise AssertionError("Apariția nu este în grup.")

    def test_removed_member_is_confirmed_as_a_separation(self):
        group = self.group_of(
            self.link(self.a, self.b, 0.9),
            self.link(self.b, self.c, 0.8),
        )
        proposals = self.proposals_for(group)
        edited = remove_member(
            proposals, 0, self.position_of(group, self.c),
        )
        before = self.stored_quads()

        prepared = self.prepare(edited, edited.groups[0])

        self.assertEqual("compatible", prepared.check.status)
        # O decizie same_object (a-b) și două different_objects (a-c, b-c).
        self.assertEqual(3, len(prepared.decision_iris))
        self.assertEqual(1, prepared.pair_count)
        self.assertEqual(2, prepared.separation_count)
        self.assertEqual(before, self.stored_quads())

        decisions = self.apply(prepared)

        self.assertEqual(prepared.decision_iris, decisions)
        first = object_for_occurrence(self.context, self.a)
        self.assertIsNotNone(first)
        self.assertEqual(first, object_for_occurrence(self.context, self.b))
        self.assertIsNone(object_for_occurrence(self.context, self.c))
        self.assertCountEqual(
            [frozenset((self.a, self.c)), frozenset((self.b, self.c))],
            self.recorded_pairs("different_objects"),
        )

        graph = self.context.identities
        for decision in decisions:
            if graph.value(decision, CTX.identityOutcome) != Literal(
                "different_objects"
            ):
                continue
            self.assertEqual(
                Literal("operator"), graph.value(decision, CTX.decidedBy),
            )
            justification = json.loads(
                str(graph.value(decision, CTX.justification))
            )
            self.assertEqual(
                {"method": "clip-match-review-v1", "text": "Verificat manual."},
                justification,
            )

    def test_separation_already_recorded_is_not_repeated(self):
        self.record_decision(self.a, self.c, "different_objects")
        group = self.group_of(self.link(self.a, self.b, 0.9))
        # Perechea apare în sens invers față de decizia existentă.
        proposals = replace(
            self.proposals_for(group), separations=((self.c, self.a),),
        )

        prepared = self.prepare(proposals, group)
        self.apply(prepared)

        # Doar decizia same_object a-b este nouă.
        self.assertEqual(1, len(prepared.decision_iris))
        self.assertEqual(1, prepared.pair_count)
        self.assertEqual(0, prepared.separation_count)
        self.assertEqual(
            [frozenset((self.a, self.c))],
            self.recorded_pairs("different_objects"),
        )

    def test_retracted_separation_can_be_recorded_again(self):
        retracted = self.record_decision(
            self.a, self.c, "different_objects",
        )
        self.retract(retracted)
        group = self.group_of(self.link(self.a, self.b, 0.9))
        proposals = replace(
            self.proposals_for(group), separations=((self.a, self.c),),
        )

        prepared = self.prepare(proposals, group)
        self.apply(prepared)

        self.assertEqual(1, prepared.separation_count)
        active = active_decisions(self.context, "different_objects")
        self.assertEqual(1, len(active))
        self.assertIn(active[0], prepared.decision_iris)

    def test_separation_contradicting_the_selected_group_is_refused(self):
        group = self.group_of(
            self.link(self.a, self.b, 0.9),
            self.link(self.b, self.c, 0.8),
        )
        proposals = replace(
            self.proposals_for(group), separations=((self.a, self.c),),
        )

        with self.assertRaisesRegex(
            ValueError, "separat anterior",
        ):
            self.prepare(proposals, group)

        self.assertEqual([], self.recorded_pairs("different_objects"))

    def test_occurrences_of_the_same_object_cannot_be_separated(self):
        tracked = TrackedObject(session_id=self.context.session_id)
        self.record_decision(self.a, self.b, "same_object", tracked)
        group = self.group_of(self.link(self.c, self.d, 0.9))
        proposals = replace(
            self.proposals_for(group), separations=((self.a, self.b),),
        )

        with self.assertRaisesRegex(ValueError, "deja în același grup confirmat"):
            self.prepare(proposals, group)

    def test_incompatible_selection_writes_no_separation(self):
        self.make_selection_incompatible()
        group = self.group_of(
            self.link(self.a, self.b, 0.9),
            self.link(self.b, self.c, 0.8),
        )
        proposals = replace(
            self.proposals_for(group), separations=((self.b, self.d),),
        )

        prepared = self.prepare(proposals, group)

        self.assertEqual("incompatible", prepared.check.status)
        self.assertEqual(frozenset(), prepared.additions)
        self.assertEqual((), prepared.decision_iris)

    def test_manual_link_is_recorded_without_a_score(self):
        group = self.group_of(
            self.link(self.a, self.b, 0.9),
            self.link(self.b, self.c, 0.8),
        )
        proposals = self.proposals_for(group)
        # Scos din mijloc, b lasă între a și c o legătură făcută de expert.
        edited = remove_member(
            proposals, 0, self.position_of(group, self.b),
        )

        prepared = self.prepare(edited, edited.groups[0])
        self.apply(prepared)

        graph = self.context.identities
        same_object = []
        for decision in prepared.decision_iris:
            if graph.value(decision, CTX.identityOutcome) == Literal("same_object"):
                same_object.append(decision)
        self.assertEqual(1, len(same_object))

        justification = json.loads(
            str(graph.value(same_object[0], CTX.justification))
        )
        self.assertIsNone(justification["score"])
        self.assertEqual(0.0, justification["coverage"])
        self.assertEqual(
            object_for_occurrence(self.context, self.a),
            object_for_occurrence(self.context, self.c),
        )
        self.assertIsNone(object_for_occurrence(self.context, self.b))


if __name__ == "__main__":
    unittest.main()
