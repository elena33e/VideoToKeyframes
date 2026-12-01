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
            reference_key = (
                str(source.path.resolve()),
                source.rdf_format,
                source.source_sha256,
                source.closure_sha256,
                engine,
                _runtime_signature(),
            )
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

            if force:
                self._checks.pop(check_key, None)
                self._references.pop(reference_key, None)

            reference = self._references.get(reference_key)
            if reference is not None:
                self._references.move_to_end(reference_key)

            check = verify_candidate(
                source,
                snapshot,
                engine=engine,
                reference=reference,
                candidate_sha256=fingerprint,
            )
            reference = check["reference"]

            if reference.get("status") in {"consistent", "inconsistent"}:
                self._remember(
                    self._references,
                    reference_key,
                    reference,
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