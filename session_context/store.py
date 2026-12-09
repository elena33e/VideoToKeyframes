"""Locul și regulile de salvare automată ale contextului unei sesiuni."""

import shutil
from pathlib import Path

from .models import SessionContext
from .persistence import load_session_context, save_session_context


class SessionStore:
    """Fișierul TriG al unui context, într-un director dat.

    Numele fișierului depinde de sesiune și de amprenta observațiilor,
    deci alte observații duc la alt fișier, nu la o suprascriere.
    """

    def __init__(self, directory, protected_paths=()):
        self.directory = Path(directory)
        self.protected_paths = set()

        for path in protected_paths:
            resolved = Path(path).resolve()
            self.protected_paths.add(resolved)

    def path_for(self, session_id: str, source_sha256: str) -> Path:
        name = f"context_{session_id}_{source_sha256[:8]}.trig"
        return self.directory / name

    def autosave(self, context: SessionContext) -> Path:
        """Salvează în fișierul implicit și păstrează starea anterioară în .bak."""
        destination = self.path_for(
            context.session_id,
            context.source_sha256,
        ).resolve()

        if destination in self.protected_paths:
            raise ValueError("Contextul nu poate înlocui un fișier sursă.")

        self._keep_backup(destination)
        return save_session_context(context, destination)

    def load(
        self,
        session_id: str,
        source_sha256: str,
    ) -> SessionContext | None:
        """Returnează contextul salvat sau None dacă fișierul nu există.

        Un fișier existent dar nevalid sau nepotrivit ridică excepție;
        apelantul decide ce face.
        """
        source = self.path_for(session_id, source_sha256)

        if not source.is_file():
            return None

        return load_session_context(
            source,
            expected_session_id=session_id,
            expected_source_sha256=source_sha256,
        )

    @staticmethod
    def _keep_backup(destination: Path) -> None:
        if not destination.is_file():
            return

        backup = destination.with_name(destination.name + ".bak")
        shutil.copy2(destination, backup)