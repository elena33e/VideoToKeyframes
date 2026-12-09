"""Regresii pentru importuri, cicluri și cache; fără Java sau API-uri."""

import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rdflib import Graph, OWL, RDF, URIRef

from ontology.loader import (
    OntologyLoadError,
    load_ontology,
    load_ontology_source,
)
from ontology.reader import read_ontology_source


class OntologyLoaderTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.cache = self.folder / "cache"

    def write_ontology(self, name, *, imports=(), iri=None):
        path = self.folder / name
        ontology_iri = URIRef(iri or (path.as_uri() + "#"))
        entity = URIRef(path.as_uri() + "#Entity")

        graph = Graph()
        graph.add((ontology_iri, RDF.type, OWL.Ontology))
        graph.add((entity, RDF.type, OWL.Class))

        for imported in imports:
            graph.add((ontology_iri, OWL.imports, URIRef(imported)))

        path.write_bytes(
            graph.serialize(format="xml", encoding="utf-8")
        )
        return path, entity

    def test_hash_ontology_header_does_not_hide_imports(self):
        child, entity = self.write_ontology("child.owl")
        root, _ = self.write_ontology(
            "root.owl",
            iri="urn:loader-test:root#",
            imports=(child.as_uri(),),
        )
        original = root.read_bytes()

        loaded = load_ontology(root, cache_dir=self.cache)

        self.assertIn((entity, RDF.type, OWL.Class), loaded.graph)
        self.assertEqual(2, len(loaded.documents))
        self.assertEqual(original, root.read_bytes())

    def test_nested_imports_and_cycle_are_collected_once(self):
        root_iri = "urn:loader-test:root#"

        grandchild, entity = self.write_ontology(
            "grandchild.owl", imports=(root_iri,)
        )
        child, _ = self.write_ontology(
            "child.owl", imports=(grandchild.as_uri(),)
        )
        root, _ = self.write_ontology(
            "root.owl",
            iri=root_iri,
            imports=(child.as_uri(),),
        )

        loaded = load_ontology(root, cache_dir=self.cache)

        self.assertIn((entity, RDF.type, OWL.Class), loaded.graph)
        self.assertEqual(3, len(loaded.documents))
        self.assertEqual(3, len({d.iri for d in loaded.documents}))

    def test_catalog_resolves_nested_import_and_invalidates_cached_source(self):
        imported_dir = self.folder / "imports"
        imported_dir.mkdir()
        parent_iri = "https://example.invalid/parent.owl"
        child_iri = "https://example.invalid/child.owl"
        child, entity = self.write_ontology("imports/child file.owl", iri=child_iri)
        self.write_ontology("imports/parent.owl", iri=parent_iri, imports=(child_iri,))
        root, _ = self.write_ontology("root.owl", imports=(parent_iri,))
        (self.folder / "catalog-v001.xml").write_text(
            f'<catalog xmlns="urn:oasis:names:tc:entity:xmlns:xml:catalog">'
            '<group xml:base="imports/">'
            f'<uri name="{parent_iri}" uri="parent.owl"/>'
            f'<uri name="{child_iri}" uri="child%20file.owl"/>'
            '</group></catalog>',
            encoding="utf-8",
        )

        with patch("urllib.request.urlopen", side_effect=AssertionError("apel de rețea")):
            first = load_ontology_source(root, cache_dir=self.cache)
            self.assertIn((entity, RDF.type, OWL.Class), first.effective_graph)
            self.assertEqual(len(first.imports_manifest), 3)
            self.assertIs(
                first,
                load_ontology_source(root, cache_dir=self.cache, cached_source=first),
            )

            new_class = (URIRef(f"{child_iri}#NewClass"), RDF.type, OWL.Class)
            updated = Graph().parse(child, format="xml")
            updated.add(new_class)
            child.write_bytes(updated.serialize(format="xml", encoding="utf-8"))
            second = load_ontology_source(root, cache_dir=self.cache, cached_source=first)

        self.assertIn(new_class, second.effective_graph)
        self.assertNotEqual(first.closure_sha256, second.closure_sha256)

    def test_catalog_resolves_import_from_an_alternate_url(self):
        original_iri = "http://example.invalid/dependency.owl"
        alternate_url = "https://example.invalid/mirror/dependency.owl"
        dependency, entity = self.write_ontology("dependency.owl", iri=original_iri)
        root, _ = self.write_ontology("root.owl", imports=(original_iri,))
        (self.folder / "catalog-v001.xml").write_text(
            f'<catalog xmlns="urn:oasis:names:tc:entity:xmlns:xml:catalog">'
            f'<uri name="{original_iri}" uri="{alternate_url}"/>'
            '</catalog>',
            encoding="utf-8",
        )

        with patch("ontology.loader.urlopen", return_value=BytesIO(dependency.read_bytes())) as fetch:
            loaded = load_ontology(root, cache_dir=self.cache)

        fetch.assert_called_once_with(alternate_url, timeout=20)
        self.assertIn((entity, RDF.type, OWL.Class), loaded.graph)
        self.assertIn(original_iri, {item.iri.rstrip("#") for item in loaded.documents})

    def test_disk_cache_keeps_complete_import_closure(self):
        child, entity = self.write_ontology("child.owl")
        root, _ = self.write_ontology(
            "root.owl", imports=(child.as_uri(),)
        )

        first = load_ontology(root, cache_dir=self.cache)
        second = load_ontology(root, cache_dir=self.cache)

        self.assertFalse(first.cache_used)
        self.assertTrue(second.cache_used)
        self.assertEqual(
            first.closure_sha256, second.closure_sha256
        )
        self.assertEqual(2, len(second.documents))
        self.assertIn((entity, RDF.type, OWL.Class), second.graph)

    def test_failed_refresh_does_not_replace_valid_cache(self):
        child, _ = self.write_ontology("child.owl")
        root, _ = self.write_ontology(
            "root.owl", imports=(child.as_uri(),)
        )

        loaded = load_ontology(root, cache_dir=self.cache)
        previous = loaded.cache_path.read_bytes()
        child.unlink()

        with self.assertRaises(OntologyLoadError):
            load_ontology(
                root,
                cache_dir=self.cache,
                refresh_imports=True,
            )

        self.assertEqual(
            previous, loaded.cache_path.read_bytes()
        )

    def test_source_is_read_once_and_memory_cache_is_reused(self):
        root, _ = self.write_ontology("root.owl")

        with patch(
            "ontology.loader.read_ontology_source",
            wraps=read_ontology_source,
        ) as read:
            first = load_ontology_source(
                root, cache_dir=self.cache
            )
            self.assertEqual(1, read.call_count)

            second = load_ontology_source(
                root,
                cache_dir=self.cache,
                cached_source=first,
            )

        self.assertIs(first, second)
        self.assertEqual(2, read.call_count)


    def test_native_import_traversal_handles_local_file_uris(self):
        child, entity = self.write_ontology("child.owl")
        root, _ = self.write_ontology(
            "root.owl",
            iri="urn:loader-test:root",
            imports=(child.as_uri(),),
        )

        loaded = load_ontology(root, cache_dir=self.cache)

        self.assertIn(
            (entity, RDF.type, OWL.Class),
            loaded.graph,
        )
        self.assertEqual(2, len(loaded.documents))

    def test_local_import_uri_handles_spaces_and_unicode(self):
        child, entity = self.write_ontology("copil cu spațiu.owl")
        root, _ = self.write_ontology(
            "root.owl",
            imports=(child.as_uri(),),
        )

        loaded = load_ontology(root, cache_dir=self.cache)

        self.assertIn(
            (entity, RDF.type, OWL.Class),
            loaded.graph,
        )
        self.assertEqual(2, len(loaded.documents))
