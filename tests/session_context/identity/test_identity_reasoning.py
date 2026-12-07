"""Verificarea propunerilor peste populări și decizii existente."""

import unittest
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

from rdflib import Graph, Literal, OWL, RDF, RDFS, URIRef

from ontology.reader import OntologySource
from ontology_population.review import build_review_frames
from ontology_population.revision import GraphRevision
from ontology_population.state import prepare_population_state
from reasoning.cache import ReasoningCache
from session_context.graph import build_session_context
from session_context.identity.llm.context import build_identity_proposal_context
from session_context.identity.graph import record_identity_decision
from session_context.identity.models import IdentityDecision, TrackedObject
from session_context.identity.llm.prompting import PROMPT_VERSION
from session_context.identity.llm.proposals import IdentityProposals
from session_context.identity.resolution.reasoning import (
    verify_identity_proposals,
    verify_identity_selection,
)
from session_context.identity.llm.service import IdentityProposalResult

import tests.ontology_population.test_population_sources as fixtures


ITEM = URIRef("https://example.test/population#Item")


class IdentityProposalReasoningTest(unittest.TestCase):
    def setUp(self):
        population_fixture = fixtures.PopulationSourcesTest()
        population_fixture.setUp()
        observations = [
            population_fixture.observation(f"frame-{index}") for index in range(3)
        ]
        populated = population_fixture.populate(observations)
        session = population_fixture.session_document()
        self.context = build_session_context(session)
        self.source = OntologySource(
            path=Path(__file__).resolve(),
            graph=Graph().parse(data=fixtures.ONTOLOGY, format="turtle"),
            rdf_format="turtle",
            source_sha256=sha256(fixtures.ONTOLOGY.encode()).hexdigest(),
        )
        report = {
            "ontology_source_sha256": self.source.source_sha256,
            "sources": {
                analysis_id: {
                    "frame_id": saved["frame_id"],
                    "image_path": None,
                    "image_sha256": saved["image_sha256"],
                }
                for analysis_id, saved in population_fixture.saved.items()
            },
            **asdict(populated),
        }
        frames = build_review_frames(session, report)
        revisions = {
            frame.analysis_id: GraphRevision(frame.graph) for frame in frames
        }
        self.a, self.b, self.c = (
            URIRef(frame.observation["entities"][0]["id"]) for frame in frames
        )
        self.graphs = {}
        self.individuals = {}
        for occurrence, frame in zip((self.a, self.b, self.c), frames, strict=True):
            individual = URIRef(frame.entity_iris_by_source_id["e1"])
            graph = revisions[frame.analysis_id].graph
            graph.add((individual, RDF.type, ITEM))
            self.graphs[occurrence] = graph
            self.individuals[occurrence] = individual

        self.population = prepare_population_state(
            frames, revisions, context=self.context, ontology_source=self.source,
        )
        self.cache = Mock(spec=ReasoningCache)
        self.cache.verify.return_value = {"status": "consistent"}

    def generation(self, *references):
        request = build_identity_proposal_context(
            self.context,
            population=self.population,
            ontology_source=self.source,
            target_occurrences=(self.b,),
            candidate_occurrences=references,
            max_characters=100_000,
        )
        proposals = IdentityProposals.model_validate({
            "appearances": [{
                "occurrence_iri": str(self.b),
                "candidates": [
                    {
                        "reference_occurrence_iri": str(reference),
                        "justification": "Ipoteză de test.",
                        "evidence_iris": [str(self.b), str(reference)],
                        "differences": [],
                        "unresolved_questions": [],
                    }
                    for reference in references
                ],
                "unresolved_reason": None,
            }],
        })
        return IdentityProposalResult(
            proposals=proposals,
            request=request,
            provider="test",
            requested_model="test",
            prompt_version=PROMPT_VERSION,
            message_id="test-response",
            model="test",
            usage={},
        )

    def record_decision(self, left, right, outcome, tracked=None):
        record_identity_decision(
            self.context,
            IdentityDecision(
                session_id=self.context.session_id,
                left_occurrence_iri=str(left),
                right_occurrence_iri=str(right),
                outcome=outcome,
                object_id=tracked.object_id if tracked else None,
                decided_by="operator",
                justification="Decizie de test.",
            ),
            new_object=tracked,
        )

    def verify(self, generation):
        return verify_identity_proposals(
            generation,
            context=self.context,
            population=self.population,
            ontology_source=self.source,
            cache=self.cache,
        )

    def verify_selection(self, result, *pairs):
        return verify_identity_selection(
            result,
            pairs,
            context=self.context,
            population=self.population,
            ontology_source=self.source,
            cache=self.cache,
        )

    def test_existing_decisions_and_isolated_candidates(self):
        tracked = TrackedObject(session_id=self.context.session_id)
        self.record_decision(self.a, self.c, "same_object", tracked)
        self.record_decision(self.a, self.b, "unresolved")
        before = set(self.context.dataset.quads((None, None, None, None)))
        result = self.verify(self.generation(self.a, self.c))

        baseline, first, second = (
            call.args[1] for call in self.cache.verify.call_args_list
        )
        self.assertEqual("consistent", result.baseline.status)
        self.assertEqual(
            ["compatible", "compatible"],
            [candidate.check.status for candidate in result.candidates],
        )
        self.assertEqual(1, len(list(baseline.triples((None, OWL.sameAs, None)))))
        self.assertFalse(any(baseline.triples((None, OWL.differentFrom, None))))
        self.assertEqual(1, len(set(first) - set(baseline)))
        self.assertEqual(1, len(set(second) - set(baseline)))
        self.assertNotEqual(set(first), set(second))
        self.assertEqual(before, set(self.context.dataset.quads((None, None, None, None))))
        self.assertTrue(all(len(graph) == 1 for graph in self.graphs.values()))

    def test_baseline_failure_and_engine_failure_have_distinct_statuses(self):
        generation = self.generation(self.a)
        for status, expected in (
            ("inconsistent", "baseline_inconsistent"),
            ("error", "error"),
        ):
            with self.subTest(status=status):
                self.cache.reset_mock()
                self.cache.verify.return_value = {"status": status}
                result = self.verify(generation)
                self.assertEqual(expected, result.baseline.status)
                self.assertIsNone(result.candidates[0].check)
                self.cache.verify.assert_called_once()

        self.cache.verify.side_effect = [
            {"status": "consistent"}, {"status": "error"},
        ]
        result = self.verify(generation)
        self.assertEqual("error", result.candidates[0].check.status)

    def test_missing_binding_does_not_create_an_owl_hypothesis(self):
        self.graphs[self.a].remove((self.individuals[self.a], RDF.type, ITEM))
        result = self.verify(self.generation(self.a))
        candidate = result.candidates[0]
        self.assertEqual((self.a,), candidate.missing_bindings)
        self.assertIsNone(candidate.check)
        self.cache.verify.assert_called_once()

    def test_rejects_stale_request_and_stale_selection(self):
        generation = self.generation(self.a)
        result = self.verify(generation)
        # A third graph is part of the baseline even though it was not in the prompt.
        self.graphs[self.c].add((self.individuals[self.c], RDFS.label, Literal("editat")))
        with self.assertRaisesRegex(ValueError, "Graful comun s-a schimbat"):
            self.verify_selection(result, (self.b, self.a))

        self.graphs[self.a].add((self.individuals[self.a], RDFS.label, Literal("editat")))
        with self.assertRaisesRegex(ValueError, "Grafurile cererii s-au schimbat"):
            self.verify(generation)

    def test_hermit_rejects_jointly_incompatible_compatible_candidates(self):
        self.record_decision(self.a, self.c, "different_objects")
        self.cache = ReasoningCache()
        result = self.verify(self.generation(self.a, self.c))
        self.assertEqual("consistent", result.baseline.status, result.baseline.report)
        for candidate in result.candidates:
            self.assertEqual("compatible", candidate.check.status, candidate.check.report)

        joint = self.verify_selection(result, (self.b, self.a), (self.b, self.c))
        self.assertEqual("incompatible", joint.status, joint.report)
        self.assertFalse(any(self.context.identities.triples((None, OWL.sameAs, None))))
