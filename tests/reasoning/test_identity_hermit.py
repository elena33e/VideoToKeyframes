"""Teste de integrare cu HermiT real, pe ontologii sintetice."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from rdflib import Graph, Namespace, OWL, RDF

from ontology.reader import read_ontology_source
from reasoning.cache import ReasoningCache
from tests.reasoning.identity_check import check_identity_hypothesis


EX = Namespace("urn:identity-hermit-test:")

_BASE = """
@prefix ex: <urn:identity-hermit-test:> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:ontology a owl:Ontology .

ex:Entity a owl:Class .

ex:SpecializedEntity a owl:Class ;
    rdfs:subClassOf ex:Entity .

ex:TypeA a owl:Class ;
    owl:disjointWith ex:TypeB .

ex:TypeB a owl:Class .

ex:relation a owl:ObjectProperty .
"""

_MAX_ONE = """
ex:Entity rdfs:subClassOf [
    a owl:Restriction ;
    owl:onProperty ex:relation ;
    owl:maxQualifiedCardinality "1"^^xsd:nonNegativeInteger ;
    owl:onClass ex:TypeA
] .
"""


class IdentityHermiTTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.folder = Path(temporary.name)
        self.cache = ReasoningCache()

        self.left = Graph(identifier=EX.frame1)
        self.right = Graph(identifier=EX.frame2)

        self.left.add(
            (EX.a, RDF.type, EX.SpecializedEntity)
        )
        self.right.add(
            (EX.b, RDF.type, EX.SpecializedEntity)
        )

    def check_hypothesis(
        self,
        axioms,
        expected,
        *,
        graph_status="consistent",
    ):
        path = self.folder / "ontology.ttl"
        path.write_text(_BASE + axioms, encoding="utf-8")

        source = read_ontology_source(
            path,
            rdf_format="turtle",
        )
        before = (
            set(source.graph),
            set(self.left),
            set(self.right),
        )

        result = check_identity_hypothesis(
            source,
            (self.left, self.right),
            EX.a,
            EX.b,
            cache=self.cache,
            engine="hermit",
        )
        details = json.dumps(
            {"error": result.error, "report": result.report},
            ensure_ascii=False,
            indent=2,
        )

        self.assertEqual(expected, result.status, details)

        report = result.report
        self.assertIsNotNone(report, details)
        self.assertEqual(graph_status, report["status"], details)

        reference = report["reference"]
        self.assertEqual(
            "consistent",
            reference["status"],
            details,
        )
        self.assertEqual(
            [],
            reference["unsatisfiable_classes"],
            details,
        )

        # Inferențele se calculează doar pentru ontologie.
        self.assertIsNotNone(reference["inferred_triples"], details)
        candidate = report["candidate"]
        self.assertIsNone(candidate["inferred_triples"], details)

        self.assertEqual(
            before,
            (
                set(source.graph),
                set(self.left),
                set(self.right),
            ),
            details,
        )

        for run in (reference, candidate):
            self.assertEqual(
                "hermit",
                run["engine"],
                details,
            )

            for triple in run.get("inferred_triples") or []:
                self.assertFalse(
                    any(
                        "http://org.semanticweb.owlapi/error#"
                        in value
                        for value in triple.values()
                    ),
                    details,
                )

    def add_distinct_values(self):
        self.left.add(
            (EX.value1, RDF.type, EX.TypeA)
        )
        self.right.add(
            (EX.value2, RDF.type, EX.TypeA)
        )
        self.left.add(
            (EX.value1, OWL.differentFrom, EX.value2)
        )

    def test_compatible_with_unnamed_existential_values(self):
        axioms = """
ex:Entity rdfs:subClassOf
    [
        a owl:Restriction ;
        owl:onProperty ex:relation ;
        owl:someValuesFrom ex:TypeA
    ],
    [
        a owl:Restriction ;
        owl:onProperty ex:relation ;
        owl:allValuesFrom ex:TypeA
    ] .
"""
        self.check_hypothesis(
            axioms,
            "compatible",
        )

    def test_identity_conflicts_with_inherited_some_and_only(self):
        axioms = """
ex:LeftParent a owl:Class ;
    rdfs:subClassOf ex:Entity, [
        a owl:Restriction ;
        owl:onProperty ex:relation ;
        owl:someValuesFrom ex:TypeA
    ] .

ex:RightParent a owl:Class ;
    rdfs:subClassOf ex:Entity, [
        a owl:Restriction ;
        owl:onProperty ex:relation ;
        owl:allValuesFrom ex:TypeB
    ] .

ex:LeftChild a owl:Class ;
    rdfs:subClassOf ex:LeftParent .

ex:RightChild a owl:Class ;
    rdfs:subClassOf ex:RightParent .
"""
        self.left.add(
            (EX.a, RDF.type, EX.LeftChild)
        )
        self.right.add(
            (EX.b, RDF.type, EX.RightChild)
        )

        self.check_hypothesis(
            axioms,
            "incompatible",
            graph_status="inconsistent",
        )

    def test_identity_conflicts_with_inherited_max_cardinality(self):
        self.add_distinct_values()

        self.left.add(
            (EX.a, EX.relation, EX.value1)
        )
        self.right.add(
            (EX.b, EX.relation, EX.value2)
        )

        self.check_hypothesis(
            _MAX_ONE,
            "incompatible",
            graph_status="inconsistent",
        )

    def test_existing_contradiction_is_not_blamed_on_the_identity(self):
        self.add_distinct_values()

        self.left.add(
            (EX.a, EX.relation, EX.value1)
        )
        self.left.add(
            (EX.a, EX.relation, EX.value2)
        )

        self.check_hypothesis(
            _MAX_ONE,
            "baseline_inconsistent",
            graph_status="inconsistent",
        )
