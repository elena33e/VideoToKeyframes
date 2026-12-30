"""Teste pentru căi între clase, fără raționator OWL sau apeluri AI."""

import math
import unittest
from hashlib import sha256
from pathlib import Path

from rdflib import Graph
from rdflib.namespace import (
    OWL,
    RDFS,
)

from ontology.reader import OntologySource
from ontology.type_relations import (
    ClassRelationIndex,
    RELATIONS_VERSION,
)


NS = "https://example.test/a#"


def make_source(body, namespace=NS):
    content = (
        f"@prefix ex: <{namespace}> .\n"
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
        "@prefix skos: <http://www.w3.org/2004/02/skos/core#> .\n"
        "@prefix obo: <http://www.geneontology.org/formats/oboInOwl#> .\n"
        + body
    )

    return OntologySource(
        path=Path("synthetic.ttl").resolve(),
        graph=Graph().parse(data=content, format="turtle"),
        rdf_format="turtle",
        source_sha256=sha256(
            content.encode("utf-8")
        ).hexdigest(),
    )

DECLARATIONS = """
ex:A a owl:Class .
ex:B a owl:Class .
ex:C a owl:Class .
"""


def make_index(body=""):
    return ClassRelationIndex(
        make_source(DECLARATIONS + body)
    )


class InformationContentTest(unittest.TestCase):
    """Formula: 1 - log(descendenți + 1) / log(numărul claselor)."""

    def contents(self, body):
        index = make_index(body)
        values = []
        for name in ("A", "B", "C"):
            values.append(index.information_content(NS + name))
        return values

    def test_specificity_decreases_towards_the_root(self):
        leaf, middle, root = self.contents(
            "ex:A rdfs:subClassOf ex:B . ex:B rdfs:subClassOf ex:C ."
        )

        self.assertEqual(1.0, leaf)
        self.assertAlmostEqual(1.0 - math.log(2) / math.log(3), middle)
        self.assertAlmostEqual(0.0, root)

    def test_a_descendant_is_counted_once_on_several_paths(self):
        _, _, root = self.contents(
            "ex:A rdfs:subClassOf ex:B, ex:C . ex:B rdfs:subClassOf ex:C ."
        )

        self.assertAlmostEqual(0.0, root)

    def test_equivalent_classes_are_not_descendants(self):
        first, second, parent = self.contents(
            "ex:A owl:equivalentClass ex:B . ex:B rdfs:subClassOf ex:C ."
        )

        self.assertEqual(1.0, first)
        self.assertEqual(1.0, second)
        self.assertAlmostEqual(0.0, parent)

    def test_an_unknown_class_says_nothing(self):
        index = make_index()

        self.assertEqual(0.0, index.information_content(NS + "Missing"))

    def test_the_only_class_of_an_ontology_is_specific(self):
        index = ClassRelationIndex(make_source("ex:A a owl:Class ."))

        self.assertEqual(1.0, index.information_content(NS + "A"))


class TypeRelationsTest(unittest.TestCase):
    def test_direct_subclass_keeps_direction_and_statement(self):
        result = make_index(
            "ex:A rdfs:subClassOf ex:B ."
        ).inspect(NS + "A", NS + "B")

        self.assertEqual(1, len(result.left_to_right))
        self.assertIsNone(result.right_to_left)

        step = result.left_to_right[0]

        self.assertEqual(
            (
                NS + "A",
                str(RDFS.subClassOf),
                NS + "B",
            ),
            step.statement,
        )
        self.assertFalse(step.reverse)

    def test_transitive_subclass_path_preserves_every_step(self):
        result = make_index(
            "ex:A rdfs:subClassOf ex:B . "
            "ex:B rdfs:subClassOf ex:C ."
        ).inspect(NS + "A", NS + "C")

        self.assertEqual(
            [
                (NS + "A", NS + "B"),
                (NS + "B", NS + "C"),
            ],
            [
                (step.start, step.end)
                for step in result.left_to_right
            ],
        )
        self.assertIsNone(result.right_to_left)

    def test_equivalence_can_be_traversed_in_reverse_without_rewriting_evidence(self):
        result = make_index(
            "ex:B owl:equivalentClass ex:A ."
        ).inspect(NS + "A", NS + "B")

        self.assertTrue(result.left_to_right[0].reverse)
        self.assertFalse(result.right_to_left[0].reverse)

        self.assertEqual(
            (
                NS + "B",
                str(OWL.equivalentClass),
                NS + "A",
            ),
            result.left_to_right[0].statement,
        )

    def test_equivalence_and_subclass_can_form_one_path(self):
        result = make_index(
            "ex:B owl:equivalentClass ex:A . "
            "ex:B rdfs:subClassOf ex:C ."
        ).inspect(NS + "A", NS + "C")

        self.assertEqual(2, len(result.left_to_right))
        self.assertTrue(result.left_to_right[0].reverse)
        self.assertEqual(
            str(RDFS.subClassOf),
            result.left_to_right[1].statement[1],
        )

    def test_cycles_terminate_and_keep_a_valid_path(self):
        result = make_index(
            "ex:A rdfs:subClassOf ex:B . "
            "ex:B rdfs:subClassOf ex:A, ex:C ."
        ).inspect(NS + "A", NS + "C")

        self.assertEqual(2, len(result.left_to_right))
        self.assertIsNone(result.right_to_left)

    def test_direct_disjointness_is_reported_in_both_query_orders(self):
        index = make_index(
            "ex:B owl:disjointWith ex:A ."
        )
        expected = (
            (
                NS + "B",
                str(OWL.disjointWith),
                NS + "A",
            ),
        )

        for left, right in (("A", "B"), ("B", "A")):
            with self.subTest(left=left):
                result = index.inspect(
                    NS + left,
                    NS + right,
                )

                self.assertEqual(
                    expected,
                    result.declared_disjoint,
                )
                self.assertIsNone(result.left_to_right)
                self.assertIsNone(result.right_to_left)

    def test_common_ancestor_does_not_create_an_inclusion_between_siblings(self):
        result = make_index(
            "ex:A rdfs:subClassOf ex:C . "
            "ex:B rdfs:subClassOf ex:C ."
        ).inspect(NS + "A", NS + "B")

        self.assertTrue(
            result.left_known and result.right_known
        )
        self.assertIsNone(result.left_to_right)
        self.assertIsNone(result.right_to_left)
        self.assertEqual((), result.declared_disjoint)

    def test_skos_links_are_not_used_as_class_inclusions(self):
        result = make_index(
            "ex:A skos:broader ex:B ; "
            "skos:exactMatch ex:B ."
        ).inspect(NS + "A", NS + "B")

        self.assertIsNone(result.left_to_right)
        self.assertIsNone(result.right_to_left)

    def test_inclusion_does_not_hide_a_disjointness_declaration(self):
        result = make_index(
            "ex:A rdfs:subClassOf ex:B ; "
            "owl:disjointWith ex:B ."
        ).inspect(NS + "A", NS + "B")

        self.assertEqual(1, len(result.left_to_right))
        self.assertEqual(1, len(result.declared_disjoint))

    def test_a_class_is_related_to_itself_only_if_it_is_known(self):
        index = make_index()

        known = index.inspect(NS + "A", NS + "A")

        self.assertTrue(known.left_known and known.right_known)
        self.assertEqual((), known.left_to_right)
        self.assertEqual((), known.right_to_left)

        missing = index.inspect(
            NS + "Missing",
            NS + "Missing",
        )

        self.assertFalse(
            missing.left_known or missing.right_known
        )
        self.assertIsNone(missing.left_to_right)

    def test_missing_imports_are_reported_without_inventing_paths(self):
        result = make_index(
            "ex:Ontology a owl:Ontology ; "
            "owl:imports <https://example.invalid/base> ."
        ).inspect(NS + "A", NS + "B")

        self.assertEqual(
            ("https://example.invalid/base",),
            result.imports_not_loaded,
        )
        self.assertIsNone(result.left_to_right)
        self.assertTrue(result.warnings)

    def test_anonymous_restriction_is_not_flattened_into_a_subclass_edge(self):
        result = make_index("""
            ex:A rdfs:subClassOf [
                a owl:Restriction ;
                owl:onProperty ex:p ;
                owl:someValuesFrom ex:B
            ] .
        """).inspect(NS + "A", NS + "B")

        self.assertIsNone(result.left_to_right)
        self.assertTrue(result.warnings)

    def test_iris_are_exact_and_invalid_inputs_are_rejected(self):
        index = make_index(
            "ex:A rdfs:subClassOf ex:B ."
        )

        result = index.inspect(NS + "a", NS + "B")

        self.assertFalse(result.left_known)
        self.assertIsNone(result.left_to_right)

        for invalid in ("A", "", " " + NS + "A"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    index.inspect(invalid, NS + "B")

    def test_vocabulary_renaming_and_provenance_without_graph_mutation(self):
        for namespace in (
            "https://example.test/first#",
            "urn:example:second:",
        ):
            with self.subTest(namespace=namespace):
                source = make_source(
                    DECLARATIONS
                    + "ex:A rdfs:subClassOf ex:B .",
                    namespace=namespace,
                )
                before = set(source.graph)

                result = ClassRelationIndex(source).inspect(
                    namespace + "A",
                    namespace + "B",
                )

                self.assertEqual(
                    1,
                    len(result.left_to_right),
                )
                self.assertEqual(before, set(source.graph))
                self.assertEqual(
                    source.source_sha256,
                    result.ontology_source_sha256,
                )
                self.assertEqual(
                    str(source.path),
                    result.ontology_source,
                )
                self.assertEqual(
                    RELATIONS_VERSION,
                    result.relations_version,
                )


if __name__ == "__main__":
    unittest.main()