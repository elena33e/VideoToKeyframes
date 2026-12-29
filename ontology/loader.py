"""Încărcarea unei ontologii împreună cu toate importurile ei.

Un document este identificat prin adresa din owl:imports, nu prin ontologiile
pe care le declară în interior: două documente pot declara același IRI.
"""

import json
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, url2pathname, urlopen
from xml.etree import ElementTree

from rdflib import BNode, Graph, Literal, OWL, RDF, URIRef
from rdflib.compare import to_canonical_graph
from rdflib.util import guess_format

from ontology.reader import OntologySource, read_ontology_source

_LOADER_VERSION = "ontology-loader-v5"
_CATALOG_NS = "{urn:oasis:names:tc:entity:xmlns:xml:catalog}"
_XML_BASE = "{http://www.w3.org/XML/1998/namespace}base"
_RDF_ROOT = f"{{{RDF}}}RDF"
_DOWNLOAD_TIMEOUT = 20
_ACCEPT = (
    "application/rdf+xml, text/turtle;q=0.9, "
    "application/n-triples;q=0.8, */*;q=0.1"
)
_FORMATS_BY_CONTENT_TYPE = {
    "application/rdf+xml": "xml",
    "text/turtle": "turtle",
    "application/x-turtle": "turtle",
    "application/n-triples": "nt",
    "application/ld+json": "json-ld",
}


class OntologyLoadError(ValueError):
    """Ontologia sau unul dintre importuri nu poate fi încărcat."""


@dataclass(frozen=True)
class _ImportCatalog:
    locations: dict[str, Path | str]
    fingerprint: str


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


@dataclass(frozen=True)
class _Closure:
    """Ontologia cu toate importurile, așa cum se păstrează în cache."""

    graph: Graph
    documents: tuple[LoadedDocument, ...]
    sha256: str
    # Fișierele locale importate și amprenta conținutului lor.
    local_files: dict[str, str]


def _path_from_file_uri(iri: str) -> Path:
    parsed = urlsplit(iri)
    location = parsed.path
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        location = f"//{parsed.netloc}{location}"
    return Path(url2pathname(location))


def _read_import_catalog(ontology_path: Path) -> _ImportCatalog:
    """Citește mapările URI explicite din catalogul de lângă ontologie."""
    catalog_path = ontology_path.with_name("catalog-v001.xml")
    try:
        root = ElementTree.parse(catalog_path).getroot()
    except FileNotFoundError:
        return _ImportCatalog({}, "")
    except (OSError, ElementTree.ParseError) as exc:
        raise OntologyLoadError(f"Nu pot citi {catalog_path}: {exc}") from exc

    if root.tag != f"{_CATALOG_NS}catalog":
        raise OntologyLoadError(f"Catalog XML nerecunoscut: {catalog_path}")

    locations: dict[str, Path | str] = {}

    def visit(element: ElementTree.Element, base: str) -> None:
        base = urljoin(base, element.get(_XML_BASE, ""))

        if element.tag == f"{_CATALOG_NS}uri":
            iri = element.get("name")
            target = element.get("uri")
            if not iri or not target:
                raise OntologyLoadError(f"Intrare uri incompletă în {catalog_path}")

            resolved = urljoin(base, target)
            scheme = urlsplit(resolved).scheme
            if scheme == "file":
                location = _path_from_file_uri(resolved)
            elif scheme in {"http", "https"}:
                location = resolved
            else:
                raise OntologyLoadError(f"Locație necunoscută pentru {iri}: {resolved}")

            locations.setdefault(iri.removesuffix("#"), location)
        elif element.tag in {f"{_CATALOG_NS}catalog", f"{_CATALOG_NS}group"}:
            for child in element:
                visit(child, base)

    visit(root, catalog_path.as_uri())

    signature = []
    for iri, location in sorted(locations.items()):
        file_version = None
        if isinstance(location, Path):
            try:
                stat = location.stat()
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise OntologyLoadError(f"Nu pot verifica {location}: {exc}") from exc
            else:
                file_version = (stat.st_size, stat.st_mtime_ns)

        signature.append((iri, str(location), file_version))

    fingerprint = sha256(repr(signature).encode("utf-8")).hexdigest()
    return _ImportCatalog(locations, fingerprint)


def graph_sha256(graph: Graph) -> str:
    """Calculează amprenta grafului independent de blank node IDs."""
    lines = sorted(
        " ".join(term.n3() for term in triple) + " ."
        for triple in to_canonical_graph(graph)
    )
    return sha256("\n".join(lines).encode("utf-8")).hexdigest()


def append_graph(destination: Graph, source: Graph) -> None:
    """Adaugă un graf, păstrând distincte nodurile lui anonime."""
    blank_nodes = {}

    for triple in source:
        terms = []
        for term in triple:
            if isinstance(term, BNode):
                term = blank_nodes.setdefault(term, BNode())
            terms.append(term)
        destination.add(tuple(terms))


def _read_source(
    path: str | Path,
    rdf_format: str | None,
    cached_source: OntologySource | None = None,
) -> OntologySource:
    source_path = Path(path).expanduser().resolve()
    selected_format = rdf_format or guess_format(source_path.name)

    if selected_format is None:
        raise OntologyLoadError(
            "Format RDF necunoscut. Specifică rdf_format."
        )

    return read_ontology_source(
        source_path,
        rdf_format=selected_format,
        cached_source=cached_source,
    )


def _import_iris(graph: Graph) -> tuple[str, ...]:
    values = set(graph.objects(None, OWL.imports))

    if any(not isinstance(value, URIRef) for value in values):
        raise OntologyLoadError(
            "Fiecare owl:imports trebuie să indice un IRI."
        )

    return tuple(sorted(str(value) for value in values))


def _document_iri(iri: str) -> str:
    """Adresa unui document; „#” final nu face parte din ea."""
    return iri.removesuffix("#")


def _document_location(iri: str, catalog: _ImportCatalog) -> Path | str:
    location = catalog.locations.get(iri)
    if location is not None:
        return location

    scheme = urlsplit(iri).scheme
    if scheme == "file":
        return _path_from_file_uri(iri)
    if scheme in {"http", "https"}:
        return iri
    raise OntologyLoadError(
        f"Importul {iri} nu este o adresă care poate fi citită. "
        "Indică fișierul lui în catalog-v001.xml."
    )


def _read_bytes(iri: str, location: Path | str) -> tuple[bytes, str | None]:
    """Conținutul unui import și tipul declarat de server, dacă există."""
    try:
        if isinstance(location, Path):
            return location.read_bytes(), None

        request = Request(location, headers={"Accept": _ACCEPT})
        with urlopen(request, timeout=_DOWNLOAD_TIMEOUT) as response:
            headers = getattr(response, "headers", None)
            content_type = None
            if headers is not None:
                content_type = headers.get_content_type()
            return response.read(), content_type
    except OSError as exc:
        raise OntologyLoadError(
            f"Importul {iri} nu a putut fi citit din {location}: {exc}"
        ) from exc


def _candidate_formats(
    location: Path | str,
    content_type: str | None,
) -> tuple[str, ...]:
    """Formatele de încercat, de la cel mai probabil."""
    if isinstance(location, Path):
        name = location.name
    else:
        name = urlsplit(location).path

    formats = []
    for rdf_format in (
        _FORMATS_BY_CONTENT_TYPE.get(content_type),
        guess_format(name),
        "xml",
        "turtle",
    ):
        if rdf_format is not None and rdf_format not in formats:
            formats.append(rdf_format)
    return tuple(formats)


def _parse_document(
    iri: str,
    raw: bytes,
    formats: tuple[str, ...],
) -> Graph:
    problems = []
    for rdf_format in formats:
        graph = Graph()
        try:
            if rdf_format == "xml":
                # Altfel o pagină HTML sau un fișier OWL/XML ar produce
                # triple fără sens, nu o eroare.
                root_tag = ElementTree.fromstring(raw).tag
                if root_tag != _RDF_ROOT:
                    raise ValueError(f"elementul principal este {root_tag}")
            graph.parse(data=raw, format=rdf_format, publicID=iri)
            if len(graph) == 0:
                raise ValueError("documentul nu conține triple")
        except Exception as exc:
            problems.append(f"{rdf_format}: {exc}")
            continue
        return graph

    details = "; ".join(problems)
    raise OntologyLoadError(
        f"Importul {iri} nu este un document RDF recunoscut. "
        f"Fișierele OWL/XML trebuie convertite în RDF/XML. Detalii: {details}"
    )


def _load_closure(
    source: OntologySource,
    root_iri: str,
    catalog: _ImportCatalog,
) -> _Closure:
    """Citește ontologia și fiecare import, o singură dată pe adresă."""
    root_document = _document_iri(root_iri)
    visited = {root_document, source.path.as_uri()}
    for version_iri in source.graph.objects(URIRef(root_iri), OWL.versionIRI):
        visited.add(_document_iri(str(version_iri)))

    merged = Graph()
    documents = []
    document_hashes = set()
    local_files = {}
    pending = [(root_document, source.graph)]

    while pending:
        iri, graph = pending.pop(0)
        imports = _import_iris(graph)
        document_hash = graph_sha256(graph)

        for imported in imports:
            imported_iri = _document_iri(imported)
            if imported_iri in visited:
                continue
            visited.add(imported_iri)

            location = _document_location(imported_iri, catalog)
            raw, content_type = _read_bytes(imported_iri, location)
            if isinstance(location, Path):
                local_files[str(location)] = sha256(raw).hexdigest()
            formats = _candidate_formats(location, content_type)
            pending.append(
                (imported_iri, _parse_document(imported_iri, raw, formats))
            )

        documents.append(LoadedDocument(
            iri=iri,
            triples=len(graph),
            graph_sha256=document_hash,
            imports=imports,
        ))

        # Același document, găsit la două adrese, se adaugă o singură dată.
        if document_hash not in document_hashes:
            document_hashes.add(document_hash)
            append_graph(merged, graph)
            for prefix, namespace in graph.namespaces():
                merged.bind(prefix, namespace)

    # Documentele determină complet rezultatul, deci ajung amprentele lor.
    content = "\n".join(sorted(document_hashes))
    closure_sha256 = sha256(content.encode("utf-8")).hexdigest()
    documents.sort(key=lambda item: item.iri)
    return _Closure(merged, tuple(documents), closure_sha256, local_files)


def _term_record(term) -> list:
    """Un termen RDF ca listă JSON, fără interpretarea IRI-ului."""
    if isinstance(term, URIRef):
        return ["iri", str(term)]
    if isinstance(term, BNode):
        return ["bnode", str(term)]

    datatype = None
    if term.datatype is not None:
        datatype = str(term.datatype)
    return ["literal", str(term), term.language, datatype]


def _read_term(record: list):
    kind = record[0]
    value = record[1]
    if kind == "iri":
        return URIRef(value)
    if kind == "bnode":
        return BNode(value)

    language = record[2]
    datatype = None
    if record[3] is not None:
        datatype = URIRef(record[3])
    return Literal(value, lang=language, datatype=datatype, normalize=False)


def _save_cache(cache_path: Path, closure: _Closure) -> None:
    documents = []
    for document in closure.documents:
        documents.append(asdict(document))

    namespaces = {}
    for prefix, namespace in closure.graph.namespaces():
        namespaces[prefix] = str(namespace)

    triples = []
    for subject, predicate, object_ in closure.graph:
        triples.append([
            _term_record(subject),
            _term_record(predicate),
            _term_record(object_),
        ])

    content = json.dumps(
        {
            "closure_sha256": closure.sha256,
            "local_files": closure.local_files,
            "documents": documents,
            "namespaces": namespaces,
            "triples": triples,
        },
        ensure_ascii=False,
    )

    # Fișierul apare în cache numai după ce a fost scris complet.
    with TemporaryDirectory(
        prefix="ontology_load_",
        dir=cache_path.parent,
    ) as temporary:
        working_path = Path(temporary) / cache_path.name
        working_path.write_text(content, encoding="utf-8")
        working_path.replace(cache_path)


def _local_files_unchanged(local_files: dict[str, str]) -> bool:
    for name, expected in local_files.items():
        try:
            raw = Path(name).read_bytes()
        except OSError:
            return False
        if sha256(raw).hexdigest() != expected:
            return False
    return True


def _read_cache(cache_path: Path) -> _Closure | None:
    """Rezultatul salvat; None dacă lipsește, e nevalid sau depășit."""
    try:
        content = json.loads(cache_path.read_text(encoding="utf-8"))
        if not _local_files_unchanged(content["local_files"]):
            return None

        graph = Graph()
        for subject, predicate, object_ in content["triples"]:
            graph.add((
                _read_term(subject),
                _read_term(predicate),
                _read_term(object_),
            ))
        for prefix, namespace in content["namespaces"].items():
            graph.bind(prefix, namespace)

        documents = []
        for saved in content["documents"]:
            documents.append(LoadedDocument(
                iri=saved["iri"],
                triples=saved["triples"],
                graph_sha256=saved["graph_sha256"],
                imports=tuple(saved["imports"]),
            ))
        return _Closure(
            graph,
            tuple(documents),
            content["closure_sha256"],
            content["local_files"],
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _root_iri(source: OntologySource) -> str:
    ontology_iris = set()
    for iri in source.graph.subjects(RDF.type, OWL.Ontology):
        if isinstance(iri, URIRef):
            ontology_iris.add(str(iri))

    if len(ontology_iris) > 1:
        raise OntologyLoadError(
            "Documentul principal declară mai multe ontologii; "
            "selectează un document cu o singură ontologie."
        )
    if ontology_iris:
        return ontology_iris.pop()
    return source.path.as_uri()


def _load_source(
    source: OntologySource,
    *,
    cache_dir: str | Path,
    refresh_imports: bool,
    import_catalog: _ImportCatalog,
) -> LoadedOntology:
    root_iri = _root_iri(source)
    cache_root = Path(cache_dir).expanduser().resolve()
    cache_root.mkdir(parents=True, exist_ok=True)

    cache_key = sha256(
        (
            f"{_LOADER_VERSION}\n"
            f"{source.path}\n{source.rdf_format}\n"
            f"{source.source_sha256}\n{import_catalog.fingerprint}"
        ).encode("utf-8")
    ).hexdigest()
    cache_path = cache_root / f"{cache_key}.json"

    closure = None
    if not refresh_imports:
        closure = _read_cache(cache_path)
    cache_used = closure is not None

    if closure is None:
        try:
            closure = _load_closure(source, root_iri, import_catalog)
            _save_cache(cache_path, closure)
        except Exception as exc:
            raise OntologyLoadError(
                "Încărcarea ontologiei sau a importurilor "
                f"a eșuat: {exc}"
            ) from exc

    return LoadedOntology(
        source=source,
        graph=closure.graph,
        documents=closure.documents,
        closure_sha256=closure.sha256,
        cache_path=cache_path,
        cache_used=cache_used,
    )


def load_ontology(
    path: str | Path,
    *,
    rdf_format: str | None = None,
    cache_dir: str | Path = ".cache/ontologies",
    refresh_imports: bool = False,
) -> LoadedOntology:
    """Încarcă sursa și importurile fără executarea unui reasoner."""
    source = _read_source(path, rdf_format)
    return _load_source(
        source,
        cache_dir=cache_dir,
        refresh_imports=refresh_imports,
        import_catalog=_read_import_catalog(source.path),
    )


def load_ontology_source(
    path: str | Path,
    *,
    rdf_format: str | None = None,
    cached_source: OntologySource | None = None,
    cache_dir: str | Path = ".cache/ontologies",
    refresh_imports: bool = False,
) -> OntologySource:
    """Întoarce sursa originală împreună cu importurile rezolvate."""
    source = _read_source(path, rdf_format, cached_source)
    import_catalog = _read_import_catalog(source.path)

    if (
        source is cached_source
        and source.resolved_graph is not None
        and source.import_catalog_sha256 == import_catalog.fingerprint
        and not refresh_imports
    ):
        return source

    loaded = _load_source(
        source,
        cache_dir=cache_dir,
        refresh_imports=refresh_imports,
        import_catalog=import_catalog,
    )

    return replace(
        loaded.source,
        resolved_graph=loaded.graph,
        closure_sha256=loaded.closure_sha256,
        imports_manifest=tuple(
            asdict(document)
            for document in loaded.documents
        ),
        import_catalog_sha256=import_catalog.fingerprint,
    )