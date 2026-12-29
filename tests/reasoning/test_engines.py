"""Interfața comună a motoarelor; Java este înlocuită prin răspunsul ei."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from rdflib import Graph, OWL, RDF, URIRef

from ontology.reader import OntologySource
from reasoning.engines import REASONERS, ConsistencyAnswer
from reasoning.service import ENGINES, run_reasoner

ITEM = URIRef("urn:test:Șal")
INDIVIDUAL = URIRef("urn:test:individual")
OWLREADY = SimpleNamespace(JAVA_EXE="java-test")


def make_graph():
    graph = Graph(identifier=URIRef("urn:test:graph"))
    graph.add((ITEM, RDF.type, OWL.Class))
    graph.add((INDIVIDUAL, RDF.type, ITEM))
    return graph


class EngineAnswerTest(unittest.TestCase):
    def ask(self, engine, output):
        """Răspunsul motorului când Java scrie textul dat."""
        self.received = None

        def run(command, **_options):
            self.command = command
            text = command[-1]
            if text.startswith("file:"):
                name = text.rsplit("/", 1)[-1]
                self.assertEqual("input.nt", name)
            else:
                self.received = Path(text).read_text(encoding="utf-8")
            return SimpleNamespace(stdout=output, returncode=0)

        with patch("reasoning.engines.subprocess.run", side_effect=run):
            return REASONERS[engine].check_consistency(OWLREADY, make_graph())

    def test_every_engine_is_registered_under_its_name(self):
        self.assertEqual(ENGINES, tuple(REASONERS))
        for name, engine in REASONERS.items():
            self.assertEqual(name, engine.name)

    def test_answers_are_read_the_same_way(self):
        thing = "http://www.w3.org/2002/07/owl#Thing"
        cases = (
            ("hermit", f"{thing} is satisfiable.\n", True, None),
            (
                "hermit",
                "Exception in thread main InconsistentOntologyException: "
                "Inconsistent ontology\n",
                False,
                None,
            ),
            ("pellet", "Consistent: Yes\n", True, None),
            (
                "pellet",
                "WARN\nConsistent: No\nReason: individul se contrazice\n",
                False,
                "individul se contrazice",
            ),
            ("pellet", "Consistent: No\n", False, None),
        )

        for engine, output, consistent, reason in cases:
            with self.subTest(engine=engine, output=output):
                self.assertEqual(
                    ConsistencyAnswer(consistent, reason),
                    self.ask(engine, output),
                )
                self.assertEqual("java-test", self.command[0])

    def test_an_unknown_answer_is_never_read_as_consistent(self):
        thing = "http://www.w3.org/2002/07/owl#Thing"
        outputs = (
            "Usage: hermit [OPTION]... IRI...",
            f"{thing} is not satisfiable.",
            "UnsupportedClassVersionError",
        )
        for engine in REASONERS:
            for output in outputs:
                with self.subTest(engine=engine, output=output):
                    with self.assertRaises(RuntimeError) as caught:
                        self.ask(engine, output)
                    self.assertIn(output, str(caught.exception))

            with self.subTest(engine=engine, output="gol"):
                with self.assertRaisesRegex(RuntimeError, engine):
                    self.ask(engine, "")

    def test_the_engine_receives_the_whole_graph(self):
        self.ask("pellet", "Consistent: Yes\n")

        received = Graph().parse(data=self.received, format="nt")
        self.assertEqual(set(make_graph()), set(received))


class ConsistencyRunTest(unittest.TestCase):
    """run_reasoner folosește orice motor înregistrat."""

    def run_with(self, engine):
        source = OntologySource(
            path=Path(__file__).resolve(),
            graph=Graph(),
            rdf_format="turtle",
            source_sha256="0" * 64,
            resolved_graph=Graph(),
            closure_sha256="1" * 64,
        )
        java = SimpleNamespace(stdout="", stderr="java de test", returncode=0)
        with patch.dict(REASONERS, {"hermit": engine}), patch(
            "reasoning.service.subprocess.run", return_value=java,
        ):
            return run_reasoner(
                source, make_graph(), engine="hermit", consistency_only=True,
            )

    def test_the_answer_becomes_the_status_without_inferences(self):
        for consistent, status, reason in (
            (True, "consistent", None),
            (False, "inconsistent", "motivul motorului"),
        ):
            with self.subTest(status=status):
                engine = Mock()
                engine.check_consistency.return_value = ConsistencyAnswer(
                    consistent, reason,
                )

                result = self.run_with(engine)

                self.assertEqual(status, result["status"], result["error"])
                self.assertIs(consistent, result["consistent"])
                self.assertEqual(reason, result["inconsistency_message"])
                self.assertIsNone(result["inferred_triples"])
                engine.classify.assert_not_called()

    def test_a_failed_engine_is_an_error_not_an_inconsistency(self):
        engine = Mock()
        engine.check_consistency.side_effect = RuntimeError("Java a eșuat")

        result = self.run_with(engine)

        self.assertEqual("error", result["status"])
        self.assertIsNone(result["consistent"])
        self.assertIn("Java a eșuat", result["error"]["message"])


if __name__ == "__main__":
    unittest.main()
