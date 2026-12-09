"""Ierarhia de clase citită din ontologie, fără nume de clase în cod."""

import unittest

from rdflib import Graph, OWL, RDF, RDFS, URIRef

from evaluation.class_hierarchy import NO_PARENT_GROUP, ClassHierarchy


EX = "https://example.test/o#"


def iri(name):
    return URIRef(EX + name)


def sample():
    graph = Graph()
    graph.add((iri("Ou"), RDFS.subClassOf, iri("Biologic")))
    graph.add((iri("Biologic"), RDFS.subClassOf, iri("Fizic")))
    graph.add((iri("Fizic"), RDFS.subClassOf, OWL.Thing))
    graph.add((iri("Vas"), RDFS.subClassOf, iri("Unealta")))
    graph.add((iri("Vas"), RDFS.subClassOf, iri("Recipient")))
    graph.add((iri("Galben"), RDF.type, OWL.NamedIndividual))
    return ClassHierarchy(graph)


class ClassHierarchyTest(unittest.TestCase):
    def test_ancestors_include_the_class_and_skip_thing(self):
        hierarchy = sample()

        self.assertEqual(
            hierarchy.ancestors(str(iri("Ou"))),
            frozenset({str(iri("Ou")), str(iri("Biologic")), str(iri("Fizic"))}),
        )

    def test_related_in_both_directions_only(self):
        hierarchy = sample()

        self.assertTrue(hierarchy.related(str(iri("Ou")), str(iri("Fizic"))))
        self.assertTrue(hierarchy.related(str(iri("Fizic")), str(iri("Ou"))))
        self.assertFalse(hierarchy.related(str(iri("Ou")), str(iri("Vas"))))

    def test_group_is_the_declared_direct_superclass(self):
        hierarchy = sample()

        self.assertEqual(hierarchy.group_of(str(iri("Ou"))), "Biologic")
        self.assertEqual(hierarchy.group_of(str(iri("Vas"))), "Recipient + Unealta")
        self.assertEqual(hierarchy.group_of(str(iri("Fizic"))), NO_PARENT_GROUP)

    def test_named_individuals_are_recognized(self):
        hierarchy = sample()

        self.assertTrue(hierarchy.is_individual(iri("Galben")))
        self.assertFalse(hierarchy.is_individual(iri("Ou")))


if __name__ == "__main__":
    unittest.main()
