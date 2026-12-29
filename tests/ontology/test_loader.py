"""Regresii pentru importuri, cicluri și cache; fără Java sau API-uri."""

import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rdflib import BNode, Graph, Literal, OWL, RDF, RDFS, URIRef, XSD

from ontology.loader import (
    OntologyLoadError,
    graph_sha256,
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

    def write_catalog(self, **files):
        entries = ""
        for name, iri in files.items():
            entries += f'<uri name="{iri}" uri="{name}.owl"/>'
        (self.folder / "catalog-v001.xml").write_text(
            '<catalog xmlns="urn:oasis:names:tc:entity:xmlns:xml:catalog">'
            f'{entries}</catalog>',
            encoding="utf-8",
        )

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

        fetch.assert_called_once()
        self.assertEqual(alternate_url, fetch.call_args.args[0].full_url)
        self.assertIn((entity, RDF.type, OWL.Class), loaded.graph)
        self.assertIn(original_iri, {item.iri.rstrip("#") for item in loaded.documents})

    def test_documents_sharing_a_base_iri_survive_the_cache(self):
        """Ca ExtendedDnS, care declară și ontologia DOLCE-Lite."""
        base_iri = "https://example.invalid/base.owl"
        extended_iri = "https://example.invalid/extended.owl"
        _, base_entity = self.write_ontology("base.owl", iri=base_iri)
        extended, extended_entity = self.write_ontology(
            "extended.owl", iri=extended_iri, imports=(base_iri,),
        )
        graph = Graph().parse(extended, format="xml")
        graph.add((URIRef(base_iri), RDF.type, OWL.Ontology))
        extended.write_bytes(graph.serialize(format="xml", encoding="utf-8"))

        root, _ = self.write_ontology(
            "root.owl", imports=(base_iri, extended_iri),
        )
        self.write_catalog(base=base_iri, extended=extended_iri)

        first = load_ontology(root, cache_dir=self.cache)
        second = load_ontology(root, cache_dir=self.cache)

        self.assertFalse(first.cache_used)
        self.assertTrue(second.cache_used)
        for loaded in (first, second):
            with self.subTest(cache_used=loaded.cache_used):
                for entity in (base_entity, extended_entity):
                    self.assertIn(
                        (entity, RDF.type, OWL.Class), loaded.graph,
                    )
        self.assertEqual(first.closure_sha256, second.closure_sha256)
        self.assertEqual(first.documents, second.documents)

    def test_cached_graph_is_identical_to_the_loaded_one(self):
        root, entity = self.write_ontology(
            "root.owl", iri="urn:loader-test:root#",
        )
        restriction = BNode()
        graph = Graph().parse(root, format="xml")
        graph.bind("proba", "urn:loader-test:prefix#")
        graph.add((entity, RDFS.subClassOf, restriction))
        graph.add((restriction, RDF.type, OWL.Restriction))
        graph.add((restriction, OWL.onProperty, URIRef("urn:loader-test:p")))
        graph.add((
            restriction, OWL.maxCardinality,
            Literal("1", datatype=XSD.nonNegativeInteger),
        ))
        graph.add((entity, RDFS.label, Literal("Ou încondeiat", lang="ro")))
        graph.add((entity, RDFS.comment, Literal('Text "citat"\npe două linii')))
        root.write_bytes(graph.serialize(format="xml", encoding="utf-8"))

        first = load_ontology(root, cache_dir=self.cache)
        second = load_ontology(root, cache_dir=self.cache)

        self.assertTrue(second.cache_used)
        self.assertEqual(first.closure_sha256, second.closure_sha256)
        self.assertEqual(
            graph_sha256(first.graph), graph_sha256(second.graph),
        )
        self.assertEqual(
            set(first.graph.namespaces()), set(second.graph.namespaces()),
        )

    def test_refresh_downloads_the_imports_again(self):
        remote_iri = "https://example.invalid/remote.owl"
        remote, _ = self.write_ontology("remote.owl", iri=remote_iri)
        root, _ = self.write_ontology("root.owl", imports=(remote_iri,))
        new_class = (URIRef("urn:loader-test:new"), RDF.type, OWL.Class)

        def answer(_request, timeout):
            return BytesIO(remote.read_bytes())

        with patch("ontology.loader.urlopen", side_effect=answer) as fetch:
            load_ontology(root, cache_dir=self.cache)
            updated = Graph().parse(remote, format="xml")
            updated.add(new_class)
            remote.write_bytes(
                updated.serialize(format="xml", encoding="utf-8")
            )

            cached = load_ontology(root, cache_dir=self.cache)
            self.assertEqual(1, fetch.call_count)
            refreshed = load_ontology(
                root, cache_dir=self.cache, refresh_imports=True,
            )
            reopened = load_ontology(root, cache_dir=self.cache)
            self.assertEqual(2, fetch.call_count)

        self.assertNotIn(new_class, cached.graph)
        self.assertIn(new_class, refreshed.graph)
        self.assertTrue(reopened.cache_used)
        self.assertIn(new_class, reopened.graph)

    def test_changed_local_import_invalidates_the_cache(self):
        child, _ = self.write_ontology("child.owl")
        root, _ = self.write_ontology("root.owl", imports=(child.as_uri(),))
        first = load_ontology(root, cache_dir=self.cache)

        new_class = (URIRef("urn:loader-test:new"), RDF.type, OWL.Class)
        updated = Graph().parse(child, format="xml")
        updated.add(new_class)
        child.write_bytes(updated.serialize(format="xml", encoding="utf-8"))
        second = load_ontology(root, cache_dir=self.cache)

        self.assertFalse(second.cache_used)
        self.assertIn(new_class, second.graph)
        self.assertNotEqual(first.closure_sha256, second.closure_sha256)

    def test_unreadable_cache_is_rebuilt(self):
        root, entity = self.write_ontology("root.owl")
        first = load_ontology(root, cache_dir=self.cache)
        first.cache_path.write_text("{ incomplet", encoding="utf-8")

        second = load_ontology(root, cache_dir=self.cache)

        self.assertFalse(second.cache_used)
        self.assertIn((entity, RDF.type, OWL.Class), second.graph)

    def test_same_document_at_two_addresses_is_added_once(self):
        first_iri = "https://example.invalid/original.owl"
        second_iri = "https://example.invalid/copie.owl"
        document, entity = self.write_ontology("original.owl", iri=first_iri)
        graph = Graph().parse(document, format="xml")
        graph.add((entity, RDFS.subClassOf, BNode()))
        content = graph.serialize(format="xml", encoding="utf-8")
        document.write_bytes(content)
        (self.folder / "copie.owl").write_bytes(content)
        root, _ = self.write_ontology(
            "root.owl", imports=(first_iri, second_iri),
        )
        self.write_catalog(original=first_iri, copie=second_iri)

        loaded = load_ontology(root, cache_dir=self.cache)

        self.assertEqual(3, len(loaded.documents))
        parents = list(loaded.graph.objects(entity, RDFS.subClassOf))
        self.assertEqual(1, len(parents))

    def test_same_blank_node_label_stays_distinct_between_documents(self):
        iris = {}
        for name in ("unu", "doi"):
            iris[name] = f"https://example.invalid/{name}.owl"
            (self.folder / f"{name}.owl").write_text(
                f"<urn:loader-test:{name}> <urn:loader-test:p> _:a .\n",
                encoding="utf-8",
            )
        root, _ = self.write_ontology(
            "root.owl", imports=tuple(iris.values()),
        )
        self.write_catalog(**iris)

        graph = load_ontology(root, cache_dir=self.cache).graph

        nodes = set(graph.objects(None, URIRef("urn:loader-test:p")))
        self.assertEqual(2, len(nodes))

    def test_documents_that_are_not_rdf_are_refused(self):
        iri = "https://example.invalid/child.owl"
        root, _ = self.write_ontology("root.owl", imports=(iri,))
        self.write_catalog(child=iri)
        documents = (
            ("html", "<html><body>Pagina nu există</body></html>"),
            ("owl/xml", '<Ontology xmlns="http://www.w3.org/2002/07/owl#"/>'),
            ("gol", ""),
        )
        for name, content in documents:
            with self.subTest(document=name):
                (self.folder / "child.owl").write_text(
                    content, encoding="utf-8",
                )
                with self.assertRaisesRegex(OntologyLoadError, "document RDF"):
                    load_ontology(root, cache_dir=self.cache)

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
