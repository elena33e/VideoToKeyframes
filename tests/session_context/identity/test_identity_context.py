"""Teste pentru contextul de identitate și generarea propunerilor."""

import json
import unittest
from dataclasses import replace
from unittest.mock import Mock

from rdflib import (
    Graph,
    Literal,
    RDF,
    RDFS,
    URIRef,
)

import tests.ontology_population.test_population_context as fixtures

from ontology_population.strategies.base import GenerationError, GenerationResponse
from session_context.graph import OBS, snapshot_session_context
from session_context.identity.llm.context import (
    IdentityContextTooLarge,
    build_identity_proposal_context,
)
from session_context.identity.graph import record_identity_decision
from session_context.identity.models import (
    IdentityDecision,
    TrackedObject,
)
from session_context.identity.llm.prompting import PROMPT_VERSION, SYSTEM_PROMPT
from session_context.identity.llm.proposals import (
    IdentityProposals,
    check_identity_proposals,
)
from session_context.identity.llm.service import (
    IdentityProposalError,
    generate_identity_proposals,
)


TEST_PROVIDER = "test"
REQUESTED_MODEL = "test-requested-model"
REPORTED_MODEL = "test-model"


class IdentityContextTest(unittest.TestCase):
    def setUp(self):
        self.base = fixtures.PopulationContextTest()
        self.addCleanup(self.base.doCleanups)
        self.base.setUp()

        self.context = self.base.context
        self.source = self.base.ontology
        self.population, self.frames, self.revisions = (
            self.base.prepared_population()
        )

        self.a, self.b = (
            URIRef(frame.observation["entities"][0]["id"])
            for frame in self.frames
        )

    def build(self, **changes):
        arguments = {
            "population": self.population,
            "ontology_source": self.source,
            "target_occurrences": (self.b,),
            "candidate_occurrences": (self.a,),
            "max_characters": 100_000,
        }
        arguments.update(changes)

        return build_identity_proposal_context(
            self.context,
            **arguments,
        )

    def test_selected_evidence_is_compatible_with_proposal_validation(self):
        before = self.base.quads()
        request = self.build()
        data = json.loads(request.payload_json)

        proposal = IdentityProposals.model_validate({
            "appearances": [{
                "occurrence_iri": str(self.b),
                "candidates": [{
                    "reference_occurrence_iri": str(self.a),
                    "justification": (
                        "Ipoteză de test bazată pe sursele indicate."
                    ),
                    "evidence_iris": [
                        str(self.a),
                        str(self.b),
                    ],
                    "differences": [],
                    "unresolved_questions": [
                        "Identitatea rămâne de verificat."
                    ],
                }],
                "unresolved_reason": None,
            }],
        })

        result = check_identity_proposals(
            proposal,
            context=self.context,
            target_occurrences=request.target_occurrences,
            candidate_occurrences=request.candidate_occurrences,
            available_evidence_iris=(
                request.available_evidence_iris
            ),
        )

        observations = Graph().parse(
            data=data["observations_turtle"],
            format="turtle",
        )

        self.assertEqual("proposal", result.status)
        self.assertEqual(before, self.base.quads())
        self.assertIn(self.a, request.available_evidence_iris)
        self.assertIn(self.b, request.available_evidence_iris)

        self.assertFalse(any(observations.triples((
            None, OBS.parameters, None
        ))))
        self.assertFalse(any(observations.triples((
            None, OBS.usage, None
        ))))
        self.assertEqual(
            1,
            self.base.base.client.generate.call_count,
        )

    def test_unselected_frame_is_not_retrieved(self):
        request = self.build(candidate_occurrences=())
        data = json.loads(request.payload_json)
        graph = Graph().parse(
            data=data["observations_turtle"],
            format="turtle",
        )

        self.assertNotIn(
            self.a,
            request.available_evidence_iris,
        )
        self.assertFalse(any(graph.triples((
            self.a, None, None
        ))))
        self.assertEqual(
            [self.frames[1].frame_id],
            [
                item["frame_id"]
                for item in data["mini_graphs"]
            ],
        )

    def test_relations_retrieve_related_entities_without_making_them_candidates(self):
        graph = self.context.observations
        related = URIRef("urn:test:related-occurrence")
        relation = URIRef("urn:test:relation")

        graph.add((
            related,
            RDF.type,
            OBS.EntityObservation,
        ))
        graph.add((
            related,
            RDFS.label,
            Literal("context suplimentar"),
        ))

        for image in list(
            graph.subjects(OBS.entities, self.b)
        ):
            graph.add((image, OBS.entities, related))
            graph.add((image, OBS.relations, relation))

        graph.add((
            relation,
            RDF.type,
            OBS.RelationObservation,
        ))
        graph.add((relation, OBS.subject, self.b))
        graph.add((relation, OBS.object, related))
        graph.add((
            relation,
            OBS.relationLabel,
            Literal("asociat cu"),
        ))

        request = self.build()

        self.assertIn(
            related,
            request.available_evidence_iris,
        )
        self.assertIn(
            relation,
            request.available_evidence_iris,
        )
        self.assertNotIn(
            related,
            request.candidate_occurrences,
        )

    def test_relevant_existing_decision_is_included(self):
        tracked = TrackedObject(
            session_id=self.context.session_id
        )
        decision = record_identity_decision(
            self.context,
            IdentityDecision(
                session_id=self.context.session_id,
                left_occurrence_iri=str(self.a),
                right_occurrence_iri=str(self.b),
                outcome="same_object",
                object_id=tracked.object_id,
                decided_by="test-user",
                justification=(
                    "Decizie existentă pentru test."
                ),
            ),
            new_object=tracked,
        )

        request = self.build()
        data = json.loads(request.payload_json)
        identities = Graph().parse(
            data=data["identities_turtle"],
            format="turtle",
        )

        self.assertIn(
            (decision, RDF.type, OBS.IdentityDecision),
            identities,
        )
        self.assertNotIn(
            decision,
            request.available_evidence_iris,
        )

    def test_size_limit_does_not_silently_truncate_context(self):
        before = self.base.quads()

        with self.assertRaises(
            IdentityContextTooLarge
        ) as error:
            self.build(max_characters=1)

        self.assertGreater(
            error.exception.required_characters,
            1,
        )
        self.assertEqual(
            1,
            error.exception.max_characters,
        )
        self.assertEqual(before, self.base.quads())

    def test_payload_captures_current_revision_and_is_independent_of_later_edits(self):
        request = self.build()
        old_payload = request.payload_json
        frame = self.frames[1]
        individual = URIRef(
            next(iter(frame.entity_iris_by_source_id.values()))
        )

        self.revisions[frame.analysis_id].graph.add((
            individual,
            RDFS.label,
            Literal("revizie curentă"),
        ))

        updated = self.build()

        self.assertEqual(
            old_payload,
            request.payload_json,
        )
        self.assertNotEqual(
            request.payload_sha256,
            updated.payload_sha256,
        )
        self.assertNotEqual(
            request.graph_fingerprints[frame.analysis_id],
            updated.graph_fingerprints[frame.analysis_id],
        )
        self.assertEqual(0, len(frame.graph))

    def test_stale_population_is_rejected(self):
        with self.assertRaises(ValueError):
            self.build(
                ontology_source=replace(
                    self.source,
                    source_sha256="f" * 64,
                )
            )

    def test_generation_returns_valid_proposal_with_provenance(self):
        before = self.base.quads()
        request = self.build()
        snapshot = snapshot_session_context(self.context)
        client = Mock()
        client.generate.return_value = GenerationResponse(
            text=json.dumps({
                "status": "proposal",
                "appearances": [{
                    "occurrence_iri": str(self.b),
                    "candidates": [],
                    "unresolved_reason": "Dovezile sunt insuficiente.",
                }],
            }),
            message_id="response-1",
            model=REPORTED_MODEL,
            usage={"input_tokens": 30},
        )

        result = generate_identity_proposals(
            request,
            snapshot=snapshot,
            client=client,
            provider=TEST_PROVIDER,
            requested_model=REQUESTED_MODEL,
        )

        self.assertEqual(
            result.proposals.appearances[0].occurrence_iri,
            str(self.b),
        )
        self.assertIs(result.request, request)
        self.assertEqual(result.provider, TEST_PROVIDER)
        self.assertEqual(result.requested_model, REQUESTED_MODEL)
        self.assertEqual(result.prompt_version, PROMPT_VERSION)
        self.assertEqual(result.message_id, "response-1")
        self.assertEqual(result.model, REPORTED_MODEL)
        self.assertEqual(result.usage, {"input_tokens": 30})
        client.generate.assert_called_once_with(
            system_prompt=SYSTEM_PROMPT,
            ontology_turtle=None,
            user_prompt=request.payload_json,
        )
        self.assertEqual(before, self.base.quads())
        self.assertEqual(
            before,
            set(snapshot.dataset.quads((None, None, None, None))),
        )

    def test_generation_errors_keep_usage_and_provenance(self):
        request = self.build()
        snapshot = snapshot_session_context(self.context)
        duplicate_json = '{"appearances":[],"appearances":[]}'
        wrong_target = json.dumps({
            "appearances": [{
                "occurrence_iri": str(self.a),
                "candidates": [],
                "unresolved_reason": "Dovezile sunt insuficiente.",
            }],
        })
        cases = (
            ("cheie duplicată", duplicate_json, None, True),
            ("țintă greșită", wrong_target, None, True),
            ("răspuns trunchiat", None, True, True),
            ("eroare HTTP", None, False, False),
        )

        for label, text, provider_flag, invalid_response in cases:
            with self.subTest(case=label):
                client = Mock()
                usage = {"output_tokens": 12}

                if provider_flag is None:
                    client.generate.return_value = GenerationResponse(
                        text=text,
                        message_id="response-2",
                        model=REPORTED_MODEL,
                        usage=usage,
                    )
                else:
                    client.generate.side_effect = GenerationError(
                        label,
                        message_id="response-2",
                        model=REPORTED_MODEL,
                        usage=usage,
                        invalid_response=provider_flag,
                    )

                with self.assertRaises(IdentityProposalError) as caught:
                    generate_identity_proposals(
                        request,
                        snapshot=snapshot,
                        client=client,
                        provider=TEST_PROVIDER,
                        requested_model=REQUESTED_MODEL,
                    )

                error = caught.exception
                self.assertIs(error.request, request)
                self.assertEqual(error.provider, TEST_PROVIDER)
                self.assertEqual(error.requested_model, REQUESTED_MODEL)
                self.assertEqual(error.prompt_version, PROMPT_VERSION)
                self.assertEqual(error.invalid_response, invalid_response)
                self.assertEqual(error.usage, usage)
                self.assertEqual(error.message_id, "response-2")
                self.assertEqual(error.model, REPORTED_MODEL)

    def test_changed_observation_graph_is_rejected_before_generation(self):
        request = self.build()
        snapshot = snapshot_session_context(self.context)
        snapshot.observations.add((self.b, RDFS.label, Literal("modificat")))
        client = Mock()

        with self.assertRaisesRegex(ValueError, "snapshotul sesiunii"):
            generate_identity_proposals(
                request,
                snapshot=snapshot,
                client=client,
                provider=TEST_PROVIDER,
                requested_model=REQUESTED_MODEL,
            )

        client.generate.assert_not_called()
