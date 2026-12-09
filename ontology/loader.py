"""Încărcarea ontologiei și a importurilor prin Owlready2."""

from contextlib import ExitStack
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from urllib.parse import urljoin, urlsplit
from urllib.request import url2pathname, urlopen
from xml.etree import ElementTree

from owlready2 import Ontology, World
from rdflib import Graph, OWL, RDF, URIRef
from rdflib.compare import to_canonical_graph
from rdflib.util import guess_format

from ontology.reader import OntologySource, read_ontology_source

_LOADER_VERSION = "ontology-loader-v3"
_CATALOG_NS = "{urn:oasis:names:tc:entity:xmlns:xml:catalog}"
_XML_BASE = "{http://www.w3.org/XML/1998/namespace}base"


class OntologyLoadError(ValueError):
    """Ontologia sau unul dintre importuri nu poate fi încărcat."""


@dataclass(frozen=True)
class _ImportCatalog:
    locations: dict[str, Path | str]
    fingerprint: str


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


class _FileOntology(Ontology):
    """Încarcă documente locale sau mapate, folosind IRI-ul importului."""

    def __init__(self, world, base_iri, name=None):
        location = world.import_locations.get(base_iri.removesuffix("#"))
        if location is None and urlsplit(base_iri).scheme == "file":
            location = _path_from_file_uri(base_iri)

        self._document_location = location
        super().__init__(world, base_iri, name)

    def load(
        self,
        only_local=False,
        fileobj=None,
        reload=False,
        reload_if_newer=False,
        url=None,
        **args,
    ):
        location = self._document_location
        with ExitStack() as files:
            if (
                location is not None
                and fileobj is None
                and url is None
                and (not self.loaded or reload)
            ):
                last_update = self.graph.get_last_update_time()

                try:
                    if isinstance(location, Path) and reload_if_newer:
                        reload = reload or location.stat().st_mtime > last_update
                        reload_if_newer = False

                    if reload or last_update == 0.0:
                        if isinstance(location, Path):
                            fileobj = files.enter_context(location.open("rb"))
                        elif only_local:
                            raise OntologyLoadError(
                                f"Importul {self.base_iri} necesită acces la {location}."
                            )
                        else:
                            fileobj = files.enter_context(urlopen(location, timeout=20))
                except OSError as exc:
                    raise OntologyLoadError(
                        f"Importul {self.base_iri} nu a putut fi citit "
                        f"din {location}: {exc}"
                    ) from exc

            return super().load(
                only_local=only_local,
                fileobj=fileobj,
                reload=reload,
                reload_if_newer=reload_if_newer,
                url=url,
                **args,
            )


class _OntologyWorld(World):
    """Aplică același încărcător tuturor importurilor acestui World."""

    def __init__(self, *, filename: str, import_catalog: _ImportCatalog):
        self.import_locations = import_catalog.locations
        super().__init__(filename=filename)

    def get_ontology(self, base_iri, OntologyClass=None):
        return super().get_ontology(
            base_iri,
            OntologyClass=OntologyClass or _FileOntology,
        )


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


def _collect_documents(
    world: World,
    root,
    root_graph: Graph,
) -> tuple[Graph, tuple[LoadedDocument, ...]]:
    """Încarcă fiecare import declarat și colectează fiecare document o dată."""
    pending = [(root, _import_iris(root_graph))]
    visited: set[int] = set()
    merged = Graph()
    documents = []

    while pending:
        onto, required_imports = pending.pop()
        identity = id(onto)

        if identity in visited:
            continue
        visited.add(identity)

        buffer = BytesIO()
        onto.save(file=buffer, format="rdfxml")
        document = Graph().parse(
            data=buffer.getvalue(),
            format="xml",
            publicID=onto.base_iri,
        )

        imports = tuple(sorted(
            set(required_imports) | set(_import_iris(document))
        ))

        for imported_iri in imports:
            # load() reutilizează documentele deja încărcate în acest World.
            imported = world.get_ontology(imported_iri).load()
            pending.append((imported, ()))

        # Parsarea separată păstrează blank nodes distincte între documente.
        for triple in document:
            merged.add(triple)

        for prefix, namespace in document.namespaces():
            merged.bind(prefix, namespace)

        documents.append(LoadedDocument(
            iri=onto.base_iri,
            triples=len(document),
            graph_sha256=graph_sha256(document),
            imports=imports,
        ))

    return merged, tuple(sorted(documents, key=lambda item: item.iri))


def _load_source(
    source: OntologySource,
    *,
    cache_dir: str | Path,
    refresh_imports: bool,
    import_catalog: _ImportCatalog,
) -> LoadedOntology:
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
            f"{_LOADER_VERSION}\n{version('owlready2')}\n"
            f"{source.path}\n{source.rdf_format}\n"
            f"{source.source_sha256}\n{import_catalog.fingerprint}"
        ).encode("utf-8")
    ).hexdigest()

    cache_path = cache_root / f"{cache_key}.sqlite3"
    cache_used = cache_path.is_file() and not refresh_imports
    payload = source.graph.serialize(format="xml", encoding="utf-8")

    try:
        with TemporaryDirectory(
            prefix="ontology_load_",
            dir=cache_root,
        ) as temporary:
            working_path = Path(temporary) / "world.sqlite3"

            if cache_used:
                copyfile(cache_path, working_path)

            world = _OntologyWorld(
                filename=str(working_path), import_catalog=import_catalog
            )

            try:
                root = world.get_ontology(root_iri).load(
                    fileobj=BytesIO(payload),
                    reload=True,
                )
                merged, documents = _collect_documents(
                    world,
                    root,
                    source.graph,
                )
                closure_hash = graph_sha256(merged)
                world.save()
            finally:
                world.close()

            # Publicăm cache-ul numai după încărcarea întregii închideri.
            working_path.replace(cache_path)

        return LoadedOntology(
            source=source,
            graph=merged,
            documents=documents,
            closure_sha256=closure_hash,
            cache_path=cache_path,
            cache_used=cache_used,
        )

    except Exception as exc:
        raise OntologyLoadError(
            "Încărcarea ontologiei sau a importurilor "
            f"a eșuat: {exc}"
        ) from exc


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
