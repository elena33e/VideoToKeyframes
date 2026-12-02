"""Reutilizarea rezultatelor de reasoning pe durata unei ferestre."""

import os
from collections import OrderedDict
from copy import deepcopy
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from shutil import which
from threading import Lock

from rdflib import Graph

from ontology.loader import graph_sha256
from ontology.reader import OntologySource
from .service import ENGINES, verify_candidate
from . import service

def _runtime_signature() -> tuple:
    owlready = import_module("owlready2")
    backend = import_module("owlready2.reasoning")
    executable = str(owlready.JAVA_EXE)
    resolved = which(executable) or executable

    try:
        path = Path(resolved).resolve()
        info = path.stat()
        java_identity = (str(path), info.st_size, info.st_mtime_ns)
    except OSError:
        java_identity = (resolved, None, None)

    return (
        "reasoning-cache-v1",
        version("owlready2"),
        executable,
        java_identity,
        getattr(backend, "JAVA_MEMORY", None),
        tuple(
            (name, os.environ.get(name))
            for name in (
                "PATH",
                "JAVA_HOME",
                "JAVA_TOOL_OPTIONS",
                "_JAVA_OPTIONS",
                "JDK_JAVA_OPTIONS",
            )
        ),
    )


def _copy_check(check: dict) -> dict:
    # Referința comună este tratată ca rezultat nemodificabil.
    # Restul rezultatului este copiat pentru fiecare consumator.
    reference = check.get("reference")
    memo = {id(reference): reference} if isinstance(reference, dict) else {}
    return deepcopy(check, memo)

def _reference_key(source: OntologySource, engine: str) -> tuple:
    return (
        str(source.path.resolve()),
        source.rdf_format,
        source.source_sha256,
        source.closure_sha256,
        engine,
        _runtime_signature(),
    )

class ReasoningCache:
    def __init__(self, max_entries: int = 32) -> None:
        if type(max_entries) is not int or max_entries < 1:
            raise ValueError("max_entries trebuie să fie un întreg pozitiv.")

        self._max_entries = max_entries
        self._references: OrderedDict[tuple, dict] = OrderedDict()
        self._checks: OrderedDict[tuple, dict] = OrderedDict()
        self._lock = Lock()

    def clear(self) -> None:
        with self._lock:
            self._references.clear()
            self._checks.clear()

    def _remember(
        self,
        cache: OrderedDict,
        key: tuple,
        value: dict,
    ) -> None:
        cache[key] = value
        cache.move_to_end(key)

        while len(cache) > self._max_entries:
            cache.popitem(last=False)

    def _invalidate_reference_locked(
        self,
        reference_key: tuple,
    ) -> None:
        """Se apelează numai cu self._lock deja deținut."""
        self._references.pop(reference_key, None)

        for check_key in tuple(self._checks):
            if check_key[0] == reference_key:
                self._checks.pop(check_key)

    def _get_reference_locked(
        self,
        source: OntologySource,
        *,
        engine: str,
        reference_key: tuple,
        force: bool = False,
    ) -> tuple[dict, bool]:
        """Obține referința; apelantul deține deja self._lock."""
        if force:
            self._invalidate_reference_locked(reference_key)

        reference = self._references.get(reference_key)

        if reference is not None:
            self._references.move_to_end(reference_key)
            return reference, True

        reference = service.run_reasoner(source, engine=engine)

        if reference.get("status") in {"consistent", "inconsistent"}:
            self._remember(
                self._references,
                reference_key,
                reference,
            )

        return reference, False

    def verify_ontology(
        self,
        source: OntologySource,
        *,
        engine: str = "hermit",
        force: bool = False,
    ) -> dict:
        if engine not in ENGINES:
            raise ValueError(f"Motor necunoscut: {engine}")

        with self._lock:
            reference, reused = self._get_reference_locked(
                source,
                engine=engine,
                reference_key=_reference_key(source, engine),
                force=force,
            )

            result = deepcopy(reference)
            result["reused"] = reused
            return result

    def verify(
        self,
        source: OntologySource,
        candidate: Graph,
        *,
        engine: str = "hermit",
        force: bool = False,
    ) -> dict:
        if engine not in ENGINES:
            raise ValueError(f"Motor necunoscut: {engine}")

        snapshot = Graph(identifier=candidate.identifier)
        snapshot += candidate
        fingerprint = graph_sha256(snapshot)

        with self._lock:
            reference_key = _reference_key(source, engine)
            check_key = (
                reference_key,
                str(snapshot.identifier),
                fingerprint,
            )

            if not force and check_key in self._checks:
                self._checks.move_to_end(check_key)
                result = _copy_check(self._checks[check_key])
                result["reused"] = True
                return result

            reference, _ = self._get_reference_locked(
                source,
                engine=engine,
                reference_key=reference_key,
                force=force,
            )

            check = verify_candidate(
                source,
                snapshot,
                engine=engine,
                reference=reference,
                candidate_sha256=fingerprint,
            )
            check["reused"] = False

            if check.get("status") in {
                "consistent",
                "inconsistent",
                "reference_inconsistent",
            }:
                self._remember(
                    self._checks,
                    check_key,
                    _copy_check(check),
                )

            return check