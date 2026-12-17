"""Teste ale fluxului de verificare; reasonerul este simulat."""

import unittest
from pathlib import Path
from unittest.mock import patch

from rdflib import BNode, Graph, Namespace, OWL, RDF

from ontology.reader import OntologySource
from reasoning.cache import ReasoningCache
from tests.reasoning.identity_check import check_identity_hypothesis
from reasoning.service import append_graph


EX = Namespace("urn:identity-test:")


class IdentityReasoningTest(unittest.TestCase):
    def setUp(self):
        self.source = OntologySource(
            path=Path(__file__).resolve(),
            graph=Graph(),
            rdf_format="turtle",
            source_sha256="0" * 64,
            resolved_graph=Graph(),
            closure_sha256="1" * 64,
        )
        self.left = Graph(identifier=EX.left_graph)
        self.right = Graph(identifier=EX.right_graph)

        self.left.add((EX.a, RDF.type, EX.Item))
        self.right.add((EX.b, RDF.type, EX.Item))

        self.cache = ReasoningCache()
        self.reference_status = "consistent"
        self.baseline_status = "consistent"
        self.hypothesis_status = "consistent"

        reasoner = patch(
            "reasoning.service.run_reasoner",
            side_effect=self.fake_reasoner,
        )
        self.reasoner = reasoner.start()
        self.addCleanup(reasoner.stop)

    def fake_reasoner(
        self,
        source,
        candidate=None,
        *,
        engine,
        expected=None,
        candidate_sha256=None,
    ):
        if candidate is None:
            status = self.reference_status
        elif (EX.a, OWL.sameAs, EX.b) in candidate:
            status = self.hypothesis_status
        else:
            status = self.baseline_status

        return {
            "run_id": f"test-{self.reasoner.call_count}",
            "engine": engine,
            "input_kind": (
                "ontology_only"
                if candidate is None
                else "ontology_and_candidate"
            ),
            "ontology_source_sha256": source.source_sha256,
            "ontology_closure_sha256": source.closure_sha256,
            "candidate_sha256": candidate_sha256,
            "status": status,
            "consistent": (
                True if status == "consistent"
                else False if status == "inconsistent"
                else None
            ),
            "unsatisfiable_classes": [],
            "inferred_triples": [],
            "error": (
                {"message": "Eroare simulată"}
                if status == "error"
                else None
            ),
        }

    def check_hypothesis(self):
        return check_identity_hypothesis(
            self.source,
            (self.left, self.right),
            EX.a,
            EX.b,
            cache=self.cache,
        )

    def test_compatible_hypothesis_preserves_input_graphs(self):
        previous = (set(self.left), set(self.right))

        result = self.check_hypothesis()

        self.assertEqual("compatible", result["status"])
        self.assertEqual("same_object", result["hypothesis"])
        self.assertEqual(
            previous,
            (set(self.left), set(self.right)),
        )

        candidates = [
            call.args[1]
            for call in self.reasoner.call_args_list
            if len(call.args) > 1
        ]

        self.assertEqual(2, len(candidates))
        self.assertNotIn(
            (EX.a, OWL.sameAs, EX.b),
            candidates[0],
        )
        self.assertIn(
            (EX.a, OWL.sameAs, EX.b),
            candidates[1],
        )

    def test_inconsistent_hypothesis_is_reported(self):
        self.hypothesis_status = "inconsistent"

        result = self.check_hypothesis()

        self.assertEqual("incompatible", result["status"])
        self.assertEqual(
            "consistent",
            result["baseline_check"]["status"],
        )
        self.assertEqual(
            "inconsistent",
            result["hypothesis_check"]["status"],
        )

    def test_inconsistent_baseline_stops_before_hypothesis(self):
        self.baseline_status = "inconsistent"

        result = self.check_hypothesis()

        self.assertEqual(
            "baseline_inconsistent",
            result["status"],
        )
        self.assertIsNone(result["hypothesis_check"])
        self.assertEqual(2, self.reasoner.call_count)

    def test_technical_error_is_not_an_identity_conflict(self):
        self.baseline_status = "error"

        result = self.check_hypothesis()

        self.assertEqual("error", result["status"])
        self.assertIsNone(result["hypothesis_check"])

    def test_repeated_check_reuses_existing_cache(self):
        first = self.check_hypothesis()
        calls = self.reasoner.call_count

        second = self.check_hypothesis()

        self.assertEqual(3, calls)
        self.assertEqual(calls, self.reasoner.call_count)
        self.assertEqual(first["status"], second["status"])
        self.assertTrue(
            second["baseline_check"]["reused"]
        )
        self.assertTrue(
            second["hypothesis_check"]["reused"]
        )

    def test_unexpected_error_retains_its_stage(self):
        self.reasoner.side_effect = RuntimeError("Simulare")

        result = self.check_hypothesis()

        self.assertEqual("error", result["status"])
        self.assertEqual(
            "baseline",
            result["error"]["stage"],
        )
        self.assertEqual(
            "RuntimeError",
            result["error"]["type"],
        )

    def test_blank_nodes_from_different_graphs_remain_distinct(self):
        left = Graph()
        right = Graph()
        shared_identifier = BNode("same-local-id")

        left.add((EX.a, EX.detail, shared_identifier))
        right.add((EX.b, EX.detail, shared_identifier))

        combined = Graph()
        append_graph(combined, left)
        append_graph(combined, right)

        self.assertNotEqual(
            combined.value(EX.a, EX.detail),
            combined.value(EX.b, EX.detail),
        )
        self.assertEqual(
            shared_identifier,
            left.value(EX.a, EX.detail),
        )
        self.assertEqual(
            shared_identifier,
            right.value(EX.b, EX.detail),
        )