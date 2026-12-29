"""Motoarele de reasoning și felul în care este apelat fiecare."""

import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

from rdflib import Graph


@dataclass(frozen=True)
class ConsistencyAnswer:
    """Răspunsul unui motor; reason există doar dacă motorul îl oferă."""

    consistent: bool
    reason: str | None = None


class ReasonerEngine(ABC):
    """Ce trebuie să ofere un motor ca să fie folosit de aplicație."""

    name: str

    @abstractmethod
    def classify(self, owlready, world) -> None:
        """Calculează toate inferențele în world."""

    @abstractmethod
    def _consistency_command(self, settings, path: Path) -> list[str]:
        """Argumentele Java care verifică doar consistența."""

    @abstractmethod
    def _read_answer(self, output: str) -> ConsistencyAnswer | None:
        """Interpretează răspunsul; None dacă nu este recunoscut."""

    def check_consistency(self, owlready, graph: Graph) -> ConsistencyAnswer:
        """Verifică doar consistența grafului, fără inferențe."""
        settings = import_module("owlready2.reasoning")

        with TemporaryDirectory(prefix="reasoning_") as folder:
            path = Path(folder) / "input.nt"
            graph.serialize(
                destination=str(path), format="nt", encoding="utf-8",
            )
            command = [
                owlready.JAVA_EXE,
                f"-Xmx{settings.JAVA_MEMORY}M",
                *self._consistency_command(settings, path),
            ]
            finished = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

        answer = self._read_answer(finished.stdout)
        if answer is None:
            # Un răspuns necunoscut este o eroare, nu un graf consistent.
            message = finished.stdout.strip()[:2000]
            raise RuntimeError(message or f"{self.name} nu a răspuns.")
        return answer


class HermitEngine(ReasonerEngine):
    name = "hermit"

    def classify(self, owlready, world) -> None:
        owlready.sync_reasoner_hermit(
            world, infer_property_values=True, debug=0,
        )

    def _consistency_command(self, settings, path: Path) -> list[str]:
        return [
            "-cp",
            settings._HERMIT_CLASSPATH,
            "org.semanticweb.HermiT.cli.CommandLine",
            "-k",
            path.as_uri(),
        ]

    def _read_answer(self, output: str) -> ConsistencyAnswer | None:
        if "Inconsistent ontology" in output:
            return ConsistencyAnswer(False)
        if "owl#Thing is satisfiable" in output:
            return ConsistencyAnswer(True)
        return None


class PelletEngine(ReasonerEngine):
    name = "pellet"

    def classify(self, owlready, world) -> None:
        owlready.sync_reasoner_pellet(
            world,
            infer_property_values=True,
            infer_data_property_values=True,
            debug=0,
        )

    def _consistency_command(self, settings, path: Path) -> list[str]:
        return [
            "-cp",
            settings._PELLET_CLASSPATH,
            "pellet.Pellet",
            "consistency",
            "--loader",
            "Jena",
            "--input-format",
            "N-Triples",
            "--ignore-imports",
            str(path),
        ]

    def _read_answer(self, output: str) -> ConsistencyAnswer | None:
        for line in output.splitlines():
            if line.startswith("Consistent: Yes"):
                return ConsistencyAnswer(True)
            if line.startswith("Consistent: No"):
                _, _, reason = output.partition("Reason:")
                return ConsistencyAnswer(False, reason.strip() or None)
        return None


REASONERS: dict[str, ReasonerEngine] = {
    "hermit": HermitEngine(),
    "pellet": PelletEngine(),
}