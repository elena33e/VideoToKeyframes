"""Textul verificării logice spune ce s-a verificat și ce nu."""

import unittest

from rdflib import Graph, RDF, URIRef

from gui.ontology.review import _reasoning_description
from ontology.loader import graph_sha256


class ReasoningTextTest(unittest.TestCase):
    def describe(self, inferred_triples, inferences=()):
        graph = Graph(identifier=URIRef("urn:test:graph"))
        graph.add((
            URIRef("urn:test:individual"), RDF.type, URIRef("urn:test:Item"),
        ))
        check = {
            "check_version": 1,
            "engine": "hermit",
            "candidate_sha256": graph_sha256(graph),
            "status": "consistent",
            "reference": {"status": "consistent"},
            "candidate": {
                "status": "consistent",
                "inferred_triples": inferred_triples,
            },
            "additional_inferences": list(inferences),
        }
        return _reasoning_description(check, graph)[1]

    def test_a_consistency_check_does_not_report_zero_inferences(self):
        text = self.describe(None)

        self.assertIn("S-a verificat doar consistența", text)
        self.assertNotIn("Concluzii suplimentare", text)

    def test_calculated_inferences_are_still_listed(self):
        inference = {"subject": "a", "predicate": "p", "object": "b"}
        text = self.describe([inference], [inference])

        self.assertIn("Concluzii suplimentare față de referință: 1", text)
        self.assertNotIn("S-a verificat doar consistența", text)


if __name__ == "__main__":
    unittest.main()
