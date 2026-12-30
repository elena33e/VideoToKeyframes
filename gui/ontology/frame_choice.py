"""Lista cadrelor descrise, din care se aleg cele de populat."""

import tkinter as tk
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from tkinter import ttk
from typing import Any

from PIL import ImageTk

from gui.ontology.review import frame_preview
from ontology_population.review import frame_image_paths
from ontology_population.session import described_frames

CHECKED = "☑"
UNCHECKED = "☐"
PREVIEW_SIZE = (240, 180)


@dataclass(frozen=True)
class FrameChoice:
    """Un cadru descris, așa cum apare în listă."""

    analysis_id: str
    name: str
    image_path: Path | None


def frame_choices(session: dict[str, Any]) -> list[FrameChoice]:
    """Cadrele descrise ale sesiunii, în ordinea lor."""
    image_paths = frame_image_paths(session)
    choices = []
    for frame in described_frames(session):
        frame_id = frame["frame_id"]
        path = image_paths.get(frame_id)
        name = frame_id
        if path is not None:
            name = path.name
        analysis_id = frame["observation"]["analysis_id"]
        choices.append(FrameChoice(analysis_id, name, path))
    return choices


class FrameChoiceList(ttk.Frame):
    """Cadrele nepopulate sunt bifate implicit; cele populate doar se văd."""

    def __init__(
            self,
            parent: tk.Misc,
            choices: Sequence[FrameChoice],
            *,
            on_change: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self._choices: dict[str, FrameChoice] = {}
        for choice in choices:
            self._choices[choice.analysis_id] = choice
        self._on_change = on_change
        self._populated: frozenset[str] = frozenset()
        # Păstrăm numai ce a debifat expertul, ca alegerea să rămână
        # valabilă după ce o parte din cadre se populează.
        self._unchecked: set[str] = set()
        self._enabled = True
        self._photo: ImageTk.PhotoImage | None = None

        actions = ttk.Frame(self)
        actions.pack(fill="x", pady=(0, 4))
        ttk.Label(actions, text="Cadre de populat").pack(side="left")
        self.uncheck_all_button = ttk.Button(
            actions,
            text="Debifează toate",
            command=lambda: self.set_all(False),
        )
        self.uncheck_all_button.pack(side="right")
        self.check_all_button = ttk.Button(
            actions,
            text="Bifează toate",
            command=lambda: self.set_all(True),
        )
        self.check_all_button.pack(side="right", padx=(0, 8))

        picture_box = ttk.Frame(
            self, width=PREVIEW_SIZE[0], height=PREVIEW_SIZE[1],
        )
        picture_box.pack_propagate(False)
        picture_box.pack(side="right", anchor="n", padx=(8, 0))
        self.picture = ttk.Label(
            picture_box,
            anchor="center",
            justify="center",
            text="Selectează un rând pentru imagine.",
            wraplength=PREVIEW_SIZE[0] - 20,
        )
        self.picture.pack(fill="both", expand=True)

        scrollbar = ttk.Scrollbar(self, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        self.tree = ttk.Treeview(
            self,
            columns=("check", "name", "state"),
            show="headings",
            selectmode="browse",
            height=6,
            yscrollcommand=scrollbar.set,
        )
        scrollbar.configure(command=self.tree.yview)
        self.tree.heading("check", text="")
        self.tree.heading("name", text="Cadru")
        self.tree.heading("state", text="Stare")
        self.tree.column("check", width=36, stretch=False, anchor="center")
        self.tree.column("name", width=320)
        self.tree.column("state", width=110, stretch=False)
        self.tree.pack(side="left", fill="both", expand=True)

        for analysis_id in self._choices:
            self.tree.insert("", "end", iid=analysis_id)

        self.tree.bind("<ButtonRelease-1>", self._clicked)
        self.tree.bind("<space>", self._space_pressed)
        self.tree.bind("<<TreeviewSelect>>", self._show_picture)
        self._render()

    def remaining(self) -> frozenset[str]:
        """Analizele încă nepopulate, bifate sau nu."""
        return frozenset(self._choices) - self._populated

    def chosen(self) -> frozenset[str]:
        """Analizele nepopulate și bifate."""
        return self.remaining() - self._unchecked

    def refresh(
            self, populated: frozenset[str], *, enabled: bool,
    ) -> None:
        """Actualizează stările; enabled permite schimbarea bifelor."""
        self._populated = populated
        self._enabled = enabled
        self._render()

    def toggle(self, analysis_id: str) -> None:
        if not self._enabled or analysis_id not in self.remaining():
            return

        if analysis_id in self._unchecked:
            self._unchecked.discard(analysis_id)
        else:
            self._unchecked.add(analysis_id)
        self._changed()

    def set_all(self, checked: bool) -> None:
        if not self._enabled:
            return

        if checked:
            self._unchecked.clear()
        else:
            self._unchecked.update(self.remaining())
        self._changed()

    def _changed(self) -> None:
        self._render()
        self._on_change()

    def _render(self) -> None:
        for analysis_id, choice in self._choices.items():
            if analysis_id in self._populated:
                mark, state = "", "populat"
            elif analysis_id in self._unchecked:
                mark, state = UNCHECKED, "nepopulat"
            else:
                mark, state = CHECKED, "nepopulat"
            self.tree.item(analysis_id, values=(mark, choice.name, state))

        button_state = "disabled"
        if self._enabled and self.remaining():
            button_state = "normal"
        self.check_all_button.configure(state=button_state)
        self.uncheck_all_button.configure(state=button_state)

    def _clicked(self, event: tk.Event) -> None:
        """Numai clicul pe coloana bifei schimbă alegerea."""
        row = self.tree.identify_row(event.y)
        if row and self.tree.identify_column(event.x) == "#1":
            self.toggle(row)

    def _space_pressed(self, _event: tk.Event) -> str:
        for row in self.tree.selection():
            self.toggle(row)
        return "break"

    def _show_picture(self, _event: tk.Event | None = None) -> None:
        selection = self.tree.selection()
        if not selection:
            return

        choice = self._choices[selection[0]]
        preview = frame_preview(choice.image_path, PREVIEW_SIZE)
        if preview is None:
            self._photo = None
            self.picture.configure(image="", text="Imagine indisponibilă.")
            return

        self._photo = ImageTk.PhotoImage(preview, master=self)
        self.picture.configure(image=self._photo, text="")
