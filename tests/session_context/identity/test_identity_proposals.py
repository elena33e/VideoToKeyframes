"""Contractul propunerilor de identitate, fără API sau reasoner."""

import unittest
from copy import deepcopy

from pydantic import ValidationError
from rdflib import RDF, URIRef

import tests.session_context.identity.test_session_identity as fixtures

from session_context.characteristics.comparison import (
    characteristics_for_occurrence,
)
from session_context.graph import OBS
from session_context.identity.llm.proposals import (
    IdentityProposals,
    check_identity_proposals,
)


class IdentityProposalsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.SessionIdentityTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

        self.context = self.fixture.context
        self.a, self.b, self.c = (
            self.fixture.a,
            self.fixture.b,
            self.fixture.c,
        )

        self.characteristics = {
            occurrence: characteristics_for_occurrence(
                self.context,
                occurrence,
            )[0].iri
            for occurrence in (self.a, self.b, self.c)
        }

        self.available = (
            {self.a, self.b, self.c}
            | set(self.characteristics.values())
        )

    def candidate(self, reference=None, **changes):
        reference = self.a if reference is None else reference

        data = {
            "reference_occurrence_iri": str(reference),
            "justification": (
                "Ipoteză bazată pe observațiile indicate."
            ),
            "evidence_iris": [
                str(self.characteristics[reference]),
                str(self.characteristics[self.b]),
            ],
            "differences": [
                "Valorile observate diferă."
            ],
            "unresolved_questions": [
                "Diferența este o schimbare de aspect sau de entitate?"
            ],
        }
        data.update(changes)
        return data

    def appearance(self, candidates=None, **changes):
        data = {
            "occurrence_iri": str(self.b),
            "candidates": (
                [self.candidate()]
                if candidates is None
                else candidates
            ),
            "unresolved_reason": None,
        }
        data.update(changes)
        return data

    def proposal(self, *appearances):
        return IdentityProposals.model_validate({
            "appearances": (
                list(appearances) or [self.appearance()]
            ),
        })

    def check(self, proposal=None, **changes):
        arguments = {
            "context": self.context,
            "target_occurrences": (self.b,),
            "candidate_occurrences": (self.a, self.c),
            "available_evidence_iris": self.available,
        }
        arguments.update(changes)

        return check_identity_proposals(
            self.proposal() if proposal is None else proposal,
            **arguments,
        )

    def quads(self):
        return set(self.context.dataset.quads(
            (None, None, None, None)
        ))

    def test_valid_proposal_does_not_modify_context(self):
        before = self.quads()
        result = self.check()

        self.assertEqual("proposal", result.status)
        self.assertEqual(
            1,
            len(result.appearances[0].candidates),
        )
        self.assertEqual(before, self.quads())

    def test_multiple_candidates_are_preserved(self):
        proposal = self.proposal(self.appearance(candidates=[
            self.candidate(),
            self.candidate(self.c),
        ]))
        result = self.check(proposal)

        self.assertEqual(
            2,
            len(result.appearances[0].candidates),
        )
        self.assertIs(
            True,
            self.context.observations.value(
                self.characteristics[self.c],
                OBS.uncertain,
                any=False,
            ).toPython(),
        )

    def test_no_candidate_requires_an_explicit_unresolved_result(self):
        proposal = self.proposal(self.appearance(
            candidates=[],
            unresolved_reason=(
                "Contextul furnizat nu susține o asociere."
            ),
        ))
        result = self.check(proposal)

        self.assertEqual(
            (),
            result.appearances[0].candidates,
        )
        self.assertEqual("proposal", result.status)

    def test_invalid_shapes_are_rejected(self):
        original = self.proposal().model_dump(mode="json")
        cases = {}

        data = deepcopy(original)
        data["status"] = "accepted"
        cases["accepted_status"] = data

        data = deepcopy(original)
        data["object_id"] = "not-a-decision"
        cases["decision_field"] = data

        data = deepcopy(original)
        data["appearances"].append(
            deepcopy(data["appearances"][0])
        )
        cases["duplicate_appearance"] = data

        data = deepcopy(original)
        candidates = data["appearances"][0]["candidates"]
        candidates.append(deepcopy(candidates[0]))
        cases["duplicate_candidate"] = data

        data = deepcopy(original)
        data["appearances"][0]["candidates"] = []
        cases["unexplained_empty_candidates"] = data

        for name, data in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(ValidationError):
                    IdentityProposals.model_validate(data)

    def test_candidate_must_have_been_supplied_in_request(self):
        proposal = self.proposal(self.appearance(candidates=[
            self.candidate(self.c),
        ]))

        with self.assertRaises(ValueError):
            self.check(
                proposal,
                candidate_occurrences=(self.a,),
            )

    def test_existing_evidence_not_supplied_in_request_is_rejected(self):
        with self.assertRaises(ValueError):
            self.check(
                available_evidence_iris=(
                    self.available
                    - {self.characteristics[self.b]}
                )
            )

    def test_sources_must_cover_both_participants(self):
        proposal = self.proposal(self.appearance(candidates=[
            self.candidate(evidence_iris=[
                str(self.characteristics[self.a]),
                str(self.characteristics[self.c]),
            ]),
        ]))

        with self.assertRaises(ValueError):
            self.check(proposal)

    def test_frame_identifiers_alone_are_not_pair_evidence(self):
        frames = set(self.context.frame_iris.values())
        proposal = self.proposal(self.appearance(candidates=[
            self.candidate(evidence_iris=[
                str(self.context.frame_iris["frame-1"]),
                str(self.context.frame_iris["frame-2"]),
            ]),
        ]))

        with self.assertRaises(ValueError):
            self.check(
                proposal,
                available_evidence_iris=self.available | frames,
            )

    def test_response_must_cover_all_requested_occurrences(self):
        with self.assertRaises(ValueError):
            self.check(
                target_occurrences=(self.b, self.c),
            )

    def test_candidate_from_same_frame_is_rejected(self):
        graph = self.context.observations
        extra = URIRef("urn:test:another-occurrence")
        graph.add((
            extra,
            RDF.type,
            OBS.EntityObservation,
        ))

        for image in list(
            graph.subjects(OBS.entities, self.b)
        ):
            graph.add((image, OBS.entities, extra))

        proposal = self.proposal(self.appearance(candidates=[
            self.candidate(
                reference_occurrence_iri=str(extra),
            ),
        ]))

        with self.assertRaises(ValueError):
            self.check(
                proposal,
                candidate_occurrences=(extra,),
            )