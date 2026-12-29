"""Rezultatul verificării ontologiei se păstrează între porniri."""

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rdflib import Graph

from ontology.reader import OntologySource
from reasoning.cache import ReasoningCache
from reasoning.store import OntologyCheckStore


class OntologyCheckStoreTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name) / "checks"
        self.source = OntologySource(
            path=Path(__file__).resolve(),
            graph=Graph(),
            rdf_format="turtle",
            source_sha256="0" * 64,
            resolved_graph=Graph(),
            closure_sha256="1" * 64,
        )
        self.status = "consistent"
        reasoner = patch(
            "reasoning.service.run_reasoner", side_effect=self.fake_reasoner,
        )
        self.reasoner = reasoner.start()
        self.addCleanup(reasoner.stop)

    def fake_reasoner(self, source, candidate=None, *, engine, **_options):
        kind = "ontology_only"
        if candidate is not None:
            kind = "ontology_and_candidate"
        return {
            "run_id": f"test-{self.reasoner.call_count}",
            "engine": engine,
            "input_kind": kind,
            "ontology_source_sha256": source.source_sha256,
            "ontology_closure_sha256": source.closure_sha256,
            "status": self.status,
            "unsatisfiable_classes": ["urn:test:Imposibilă"],
            "inferred_triples": [],
        }

    def restarted_cache(self):
        """Un cache nou peste același folder, ca după repornire."""
        return ReasoningCache(store=OntologyCheckStore(directory=self.folder))

    def check(self, source=None, **options):
        """Verifică după o repornire; întoarce și numărul de rulări."""
        before = self.reasoner.call_count
        result = self.restarted_cache().verify_ontology(
            source or self.source, **options,
        )
        return result, self.reasoner.call_count - before

    def test_result_is_reused_after_a_restart(self):
        first, first_runs = self.check()
        second, second_runs = self.check()

        self.assertEqual((1, 0), (first_runs, second_runs))
        self.assertFalse(first.pop("reused"))
        self.assertTrue(second.pop("reused"))
        self.assertEqual(first, second)

    def test_candidate_uses_the_stored_ontology_result(self):
        self.check()
        self.reasoner.reset_mock()

        check = self.restarted_cache().verify(self.source, Graph())

        # Rulează doar candidatul, nu și ontologia.
        self.assertEqual("consistent", check["status"])
        self.reasoner.assert_called_once()
        self.assertEqual("ontology_only", check["reference"]["input_kind"])

    def test_moved_file_keeps_its_result(self):
        self.check()

        moved = replace(self.source, path=Path("alt-folder/ontologie.ttl"))
        _, runs = self.check(moved)

        self.assertEqual(0, runs)

    def test_anything_that_can_change_the_answer_runs_again(self):
        self.check()
        cases = (
            ("fișierul", replace(self.source, source_sha256="2" * 64), {}),
            ("un import", replace(self.source, closure_sha256="3" * 64), {}),
            ("motorul", self.source, {"engine": "pellet"}),
            ("reîncărcarea", self.source, {"force": True}),
        )
        for name, source, options in cases:
            with self.subTest(changed=name):
                result, runs = self.check(source, **options)
                self.assertEqual(1, runs)
                self.assertFalse(result["reused"])

        with patch(
            "reasoning.cache._engine_versions", return_value=("altă versiune",),
        ):
            _, runs = self.check()
        self.assertEqual(1, runs)

    def test_technical_error_is_never_stored(self):
        self.status = "error"
        self.check()
        self.status = "inconsistent"

        result, runs = self.check()

        self.assertEqual(1, runs)
        self.assertEqual("inconsistent", result["status"])
        self.assertEqual(0, self.check()[1])

    def test_failed_reload_does_not_bring_back_the_old_result(self):
        self.check()
        self.status = "error"
        self.check(force=True)

        result, runs = self.check()

        self.assertEqual(1, runs)
        self.assertEqual("error", result["status"])

    def test_damaged_file_is_ignored(self):
        self.check()
        stored = list(self.folder.glob("*.json"))
        self.assertEqual(1, len(stored))

        for content in ("{ incomplet", "[]", '{"status": "error"}'):
            with self.subTest(content=content):
                stored[0].write_text(content, encoding="utf-8")
                result, runs = self.check()
                self.assertEqual(1, runs)
                self.assertEqual("consistent", result["status"])

    def test_unwritable_folder_does_not_lose_the_answer(self):
        # Un fișier ocupă locul folderului, deci nu se poate salva nimic.
        self.folder.write_text("ocupat", encoding="utf-8")

        result, runs = self.check()

        self.assertEqual(1, runs)
        self.assertEqual("consistent", result["status"])

    def test_cache_without_a_store_writes_nothing(self):
        ReasoningCache().verify_ontology(self.source)

        self.assertFalse(self.folder.exists())


if __name__ == "__main__":
    unittest.main()
