"""Încărcarea ontologiei și a importurilor prin Owlready2."""

from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from owlready2 import World
from rdflib import Graph, OWL, RDF, URIRef
from rdflib.compare import to_canonical_graph
from rdflib.util import guess_format

from ontology.reader import OntologySource, read_ontology_source


class OntologyLoadError(ValueError):
    """Ontologia sau unul dintre importuri nu poate fi încărcat."""


@dataclass(frozen=True)
class LoadedDocument:
    iri: str
    triples: int
    graph_sha256: str
    imports: tuple[str, ...]


@dataclass(frozen=True)
class LoadedOntology:
    source: OntologySource
    graph: Graph
    documents: tuple[LoadedDocument, ...]
    closure_sha256: str
    cache_path: Path
    cache_used: bool


def graph_sha256(graph: Graph) -> str:
    """Calculează amprenta grafului independent de blank node IDs."""
    lines = sorted(
        " ".join(term.n3() for term in triple) + " ."
        for triple in to_canonical_graph(graph)
    )
    return sha256("\n".join(lines).encode("utf-8")).hexdigest()


def load_ontology(
    path: str | Path,
    *,
    rdf_format: str | None = None,
    cache_dir: str | Path = ".cache/ontologies",
    refresh_imports: bool = False,
) -> LoadedOntology:
    """Încarcă sursa și importurile fără executarea unui reasoner.

    Cache-ul păstrează baza Owlready2 după o încărcare completă.
    refresh_imports=True pornește dintr-o bază goală.
    """
    source_path = Path(path).expanduser().resolve()
    selected_format = rdf_format or guess_format(source_path.name)

    if selected_format is None:
        raise OntologyLoadError(
            "Format RDF necunoscut. Specifică rdf_format."
        )

    source = read_ontology_source(
        source_path,
        rdf_format=selected_format,
    )

    ontology_iris = sorted({
        str(iri)
        for iri in source.graph.subjects(RDF.type, OWL.Ontology)
        if isinstance(iri, URIRef)
    })

    if len(ontology_iris) > 1:
        raise OntologyLoadError(
            "Documentul principal declară mai multe ontologii; "
            "selectează un document cu o singură ontologie."
        )

    root_iri = (
        ontology_iris[0]
        if ontology_iris
        else source.path.as_uri()
    )

    cache_root = Path(cache_dir).expanduser().resolve()
    cache_root.mkdir(parents=True, exist_ok=True)

    cache_key = sha256(
        (
            f"ontology-loader-v1\n{version('owlready2')}\n"
            f"{source.path}\n{source.source_sha256}"
        ).encode("utf-8")
    ).hexdigest()

    cache_path = cache_root / f"{cache_key}.sqlite3"
    cache_used = cache_path.is_file() and not refresh_imports

    # RDFLib rezolvă IRI-urile relative față de sursa originală.
    # Conversia permite și încărcarea surselor Turtle în Owlready2.
    payload = source.graph.serialize(
        format="xml",
        encoding="utf-8",
    )

    try:
        # Lucrăm pe o copie. Dacă încărcarea eșuează,
        # cache-ul anterior rămâne disponibil.
        with TemporaryDirectory(
            prefix="ontology_load_",
            dir=cache_root,
        ) as temporary:
            working_path = Path(temporary) / "world.sqlite3"

            if cache_used:
                copyfile(cache_path, working_path)

            world = World(filename=str(working_path))

            try:
                # Owlready2 încarcă recursiv importurile declarate.
                root = world.get_ontology(root_iri).load(
                    fileobj=BytesIO(payload),
                    reload=True,
                )

                documents = []
                merged = Graph()

                for onto in sorted(
                    root.indirectly_imported_ontologies(),
                    key=lambda item: item.base_iri,
                ):
                    buffer = BytesIO()
                    onto.save(file=buffer, format="rdfxml")

                    document = Graph().parse(
                        data=buffer.getvalue(),
                        format="xml",
                        publicID=onto.base_iri,
                    )

                    # Parsarea separată păstrează blank nodes distincte
                    # între documente.
                    for triple in document:
                        merged.add(triple)

                    for prefix, namespace in document.namespaces():
                        merged.bind(prefix, namespace)

                    documents.append(LoadedDocument(
                        iri=onto.base_iri,
                        triples=len(document),
                        graph_sha256=graph_sha256(document),
                        imports=tuple(sorted({
                            str(iri)
                            for iri in document.objects(
                                None, OWL.imports
                            )
                        })),
                    ))

                closure_hash = graph_sha256(merged)
                world.save()

            finally:
                world.close()

            # Înlocuim cache-ul numai după încărcarea completă.
            working_path.replace(cache_path)

        # Grafurile RDFLib returnate sunt independente de World-ul închis.
        return LoadedOntology(
            source=source,
            graph=merged,
            documents=tuple(documents),
            closure_sha256=closure_hash,
            cache_path=cache_path,
            cache_used=cache_used,
        )

    except Exception as exc:
        raise OntologyLoadError(
            "Încărcarea ontologiei sau a importurilor "
            f"a eșuat: {exc}"
        ) from exc


def load_ontology_source(
    path: str | Path,
    *,
    rdf_format: str | None = None,
    cached_source: OntologySource | None = None,
    cache_dir: str | Path = ".cache/ontologies",
    refresh_imports: bool = False,
) -> OntologySource:
    """Întoarce sursa originală împreună cu importurile rezolvate."""
    source_path = Path(path).expanduser().resolve()
    selected_format = rdf_format or guess_format(source_path.name)

    if selected_format is None:
        raise OntologyLoadError("Format RDF necunoscut.")

    source = read_ontology_source(
        source_path,
        rdf_format=selected_format,
        cached_source=cached_source,
    )

    if (
        source is cached_source
        and source.resolved_graph is not None
        and not refresh_imports
    ):
        return source

    loaded = load_ontology(
        source_path,
        rdf_format=selected_format,
        cache_dir=cache_dir,
        refresh_imports=refresh_imports,
    )

    return replace(
        loaded.source,
        resolved_graph=loaded.graph,
        closure_sha256=loaded.closure_sha256,
        imports_manifest=tuple(
            asdict(document)
            for document in loaded.documents
        ),
    )