"""Rezultatele verificării ontologiilor, păstrate între porniri."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

_FINAL_STATUSES = {"consistent", "inconsistent"}


class OntologyCheckStore:
    """Un fișier JSON pentru fiecare ontologie și motor.

    Cheia este calculată de apelant din tot ce poate schimba rezultatul,
    deci o ontologie modificată sau alt motor înseamnă alt fișier.
    """

    def __init__(self, *, directory: str | Path = ".cache/reasoning") -> None:
        self.directory = Path(directory)

    def _path_for(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def load(self, key: str) -> dict | None:
        """Rezultatul salvat; None dacă lipsește sau nu poate fi citit."""
        try:
            text = self._path_for(key).read_text(encoding="utf-8")
            result = json.loads(text)
        except (OSError, ValueError):
            return None

        if not isinstance(result, dict):
            return None
        if result.get("status") not in _FINAL_STATUSES:
            return None
        return result

    def save(self, key: str, result: dict) -> None:
        """Salvează numai un răspuns al reasonerului, nu o eroare tehnică."""
        if result.get("status") not in _FINAL_STATUSES:
            return

        text = json.dumps(result, ensure_ascii=False, indent=2)
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            # Fișierul apare numai după ce a fost scris complet.
            with TemporaryDirectory(
                prefix="ontology_check_", dir=self.directory,
            ) as temporary:
                working_path = Path(temporary) / "result.json"
                working_path.write_text(text, encoding="utf-8")
                working_path.replace(self._path_for(key))
        except OSError:
            # Rezultatul rămâne valabil în memorie; se pierde doar economia.
            return

    def remove(self, key: str) -> None:
        self._path_for(key).unlink(missing_ok=True)