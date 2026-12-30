"""Fereastra independentă pentru populare și revizie."""

import json
import os
import time  # MASURARE
import tkinter as tk
from datetime import datetime  # MASURARE
from pathlib import Path
from queue import (
    Empty,
    Queue,
)
from threading import (
    Event,
    Thread,
)
from tkinter import (
    filedialog,
    messagebox,
    ttk,
    simpledialog
)
from typing import Any

from dotenv import load_dotenv
from PIL import ImageTk
from rdflib.util import guess_format

from gui.ontology.review import (
    OntologyReview,
    entity_text,
    frame_preview,
    frames_strip,
)
from ontology_population.strategies.claude import ClaudeClient
from ontology_population.config import (
    DEFAULT_CLAUDE_MODEL,
    DEFAULT_OPENAI_MODEL,
    MAX_BATCH_SIZE,
)
from ontology_population.strategies.openai import OpenAIClient
from ontology_population.review import (
    prepare_review_ontology,
    build_review_frames,
    ReviewFrame
)
from ontology_population.population_graphs import populated_analysis_ids
from ontology_population.session import iter_population_reports
from ontology.reader import OntologySource
from ontology.loader import load_ontology_source
from reasoning.cache import ReasoningCache
from session_context.identity.resolution.reasoning import (
    ClipMatchProposals,
    propose_clip_match_groups,
)
from session_context.graph import occurrence_frames, snapshot_session_context
from session_context.identity.graph import object_for_occurrence
from session_context.identity.clip_matching.matcher import MatchOccurrence
from session_context.identity.clip_matching.grouping import MatchGroup
from session_context.models import SessionContext
from collections.abc import Callable, Sequence
from copy import deepcopy
from tkinter.scrolledtext import ScrolledText
from ontology_population.state import PopulatedFrame, PopulationState
from reasoning.service import ENGINES
from gui.ontology.clip_match_result import (
    CHECK_LABELS,
    clip_group_rows,
    clip_member_rows,
    clip_ungrouped_rows,
    confirmation_text,
    entity_for_occurrence,
    find_review_frame,
    format_clip_check,
    frame_number,
    format_clip_group,
    is_ungrouped_row,
    leave_group_text,
    occurrence_label,
    ordered_members,
    ungrouped_text,
    cancel_separation_text,
    separated_group_text,
)
from rdflib import URIRef
from gui.ontology.frame_choice import FrameChoiceList, frame_choices
from gui.ontology.group_choice import ask_target_group
from session_context.identity.resolution.confirmation import (
    PreparedClipMatchConfirmation,
    check_selected_match_groups,
    prepare_clip_match_confirmation,
)
from session_context.identity.resolution.editing import (
    ConfirmedGroupError,
    add_member,
    create_group,
    group_index_of,
    merge_groups,
    move_member,
    remove_member,
)
from session_context.identity.resolution.retraction import (
    PreparedOccurrenceRetraction,
    prepare_occurrence_retraction,
    occurrence_separations,
    prepare_separation_retraction
)

CLIP_MINIMUM_SCORE = 0.70
CLIP_MINIMUM_COVERAGE = 0.50
CLIP_PICTURE_SIZE = (420, 300)
BUSY_MESSAGE = "Așteaptă finalizarea procesării curente."

# Nivelurile mesajului de stare: (fundal, text). Fără nivel, culorile implicite.
STATUS_SUCCESS = "success"
STATUS_WARNING = "warning"
STATUS_ERROR = "error"
STATUS_COLORS = {
    STATUS_SUCCESS: ("#d4edda", "#155724"),
    STATUS_WARNING: ("#fff3cd", "#856404"),
    STATUS_ERROR: ("#f8d7da", "#721c24"),
}
PROVIDERS = {
    "openai": ("OPENAI", DEFAULT_OPENAI_MODEL, OpenAIClient),
    "claude": ("ANTHROPIC", DEFAULT_CLAUDE_MODEL, ClaudeClient),
}

def _ontology_location(
    ontology_name: str,
    session: dict[str, Any] | None = None,
) -> tuple[Path, str]:
    session = session or {}
    session_ontology = session.get("ontology_path")
    ontology_name = ontology_name or session_ontology

    if not ontology_name:
        raise ValueError("Alege fișierul ontologiei.")

    path = Path(ontology_name)
    rdf_format = None

    if session_ontology and path == Path(session_ontology):
        rdf_format = session.get(
            "interpretation_settings", {}
        ).get("rdf_format")

    rdf_format = rdf_format or guess_format(path.name)

    if rdf_format is None:
        raise ValueError(
            "Formatul ontologiei nu poate fi dedus din extensie."
        )

    return path, rdf_format

def _local_time(value) -> str:
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return "o dată necunoscută"
    return moment.astimezone().strftime("%d.%m.%Y, %H:%M")

def ontology_description(
    result: dict | None,
    error: str | None = None,
) -> tuple[str, str, str]:
    if result is None:
        return (
            "Verificarea ontologiei a eșuat tehnic.",
            error or "Verificarea nu a returnat un rezultat.",
            "firebrick",
        )

    status = result.get("status")
    unsatisfiable = result.get("unsatisfiable_classes") or []
    lines = []
    color = "firebrick"

    if status == "consistent":
        color = "darkgreen"
        summary = "Ontologia este consistentă."

        if unsatisfiable:
            count = (
                "o clasă nesatisfiabilă"
                if len(unsatisfiable) == 1
                else f"{len(unsatisfiable)} clase nesatisfiabile"
            )
            summary += f" Conține {count}."
            color = "darkorange3"

            lines.append(
                "Clasele nesatisfiabile nu pot avea instanțe "
                "într-o ontologie consistentă."
            )
            lines.extend(["", "Clase nesatisfiabile:"])
            lines.extend(f"• {iri}" for iri in unsatisfiable)
            lines.extend([
                "",
                "Reasonerul a identificat clasele nesatisfiabile, "
                "dar nu a furnizat justificări detaliate.",
                "Poți continua pregătirea contextului.",
            ])
        else:
            lines.append(
                "Nu au fost identificate clase nesatisfiabile."
            )

    elif status == "inconsistent":
        summary = "Ontologia de bază este inconsistentă."
        lines.append(
            result.get("inconsistency_message")
            or (
                "Reasonerul a semnalat inconsistența, "
                "fără explicații suplimentare."
            )
        )

    else:
        summary = "Verificarea ontologiei a eșuat tehnic."
        details = result.get("error") or {}
        lines.append(
            details.get("message") or "Eroare necunoscută."
        )

    if result.get("reused"):
        checked_at = _local_time(result.get("started_at"))
        lines.extend([
            "",
            f"Rezultat reutilizat, verificat la {checked_at}. "
            "„Reîncarcă ontologia” reia încărcarea și verificarea.",
        ])

    inferences = result.get("inferred_triples")
    if inferences is not None:
        lines.extend([
            "",
            f"Triple inferate expuse: {len(inferences)}",
        ])
        lines.extend(
            f"• {item['subject']} "
            f"{item['predicate']} {item['object']}"
            for item in inferences
        )

    return summary, "\n".join(lines), color


def _log_timp(message: str) -> None:  # MASURARE
    moment = datetime.now().strftime("%H:%M:%S.%f")[:-3]  # MASURARE
    line = f"[timp {moment}] {message}"  # MASURARE
    try:  # MASURARE
        print(line, flush=True)  # MASURARE
    except UnicodeEncodeError:  # MASURARE
        # Consolă fără diacritice (de exemplu cp1252 în CI).  # MASURARE
        print(line.encode("ascii", "replace").decode("ascii"), flush=True)  # MASURARE
    except (OSError, ValueError):  # MASURARE
        # Un log de măsurare nu trebuie să oprească generarea.  # MASURARE
        pass  # MASURARE
# MASURARE
# MASURARE
class OntologyWindow(ttk.Frame):
    def __init__(
            self,
            parent: tk.Misc,
            *,
            session_data: dict[str, Any] | None = None,
            verified_ontology: OntologySource | None = None,
            reasoning_cache: ReasoningCache | None = None,
            engine: str = "hermit",
            session_context: SessionContext | None = None,
            get_session_context: Callable[[], SessionContext] | None = None,
            on_population_report: Callable[
                                      [OntologySource, list[PopulatedFrame]],
                                      SessionContext,
                                  ] | None = None,
            get_population_state: Callable[[], PopulationState | None] | None = None,
            on_clip_match_confirmation: Callable[
                                            [PreparedClipMatchConfirmation], tuple[URIRef, ...]
                                        ] | None = None,
            on_occurrence_retraction: Callable[
                                          [PreparedOccurrenceRetraction], None
                                      ] | None = None,


    ) -> None:
        super().__init__(parent, padding=12)
        self.session_data = session_data
        self.verified_ontology = verified_ontology
        self.poll_id: str | None = None
        self.session_path = tk.StringVar(master=self)
        self.ontology_path = tk.StringVar(master=self)
        self.provider = tk.StringVar(master=self, value=next(iter(PROVIDERS)))
        self.model = tk.StringVar(master=self)
        self.batch_size = tk.StringVar(master=self, value=str(MAX_BATCH_SIZE))
        self.reasoner = tk.StringVar(master=self, value=engine)
        self.status_labels: dict[tk.Label, tuple[str, str]] = {}
        self.status = tk.StringVar(master=self, value="Alege ontologia și motorul de verificare.")
        # O scriere directă în self.status lasă mesajul fără culoare.
        self.status.trace_add("write", self._status_written)
        self.events = Queue()
        self.stop = Event()
        self.review: OntologyReview | None = None
        self.clip_proposals: ClipMatchProposals | None = None
        self.clip_context: SessionContext | None = None
        self.clip_history: list[ClipMatchProposals] = []
        self.received = 0
        self.session_context = session_context
        self.get_session_context = get_session_context
        self.on_population_report = on_population_report
        self.get_population_state = get_population_state
        self.on_clip_match_confirmation = on_clip_match_confirmation
        self.on_occurrence_retraction = on_occurrence_retraction
        self.generating = False
        self.checking_ontology = False
        self.ontology_selection = None
        self.ontology_result = None
        self.ontology_error = None
        self._ontology_summary_text = "Ontologia nu a fost verificată."
        self._ontology_summary_color = "gray40"
        self.context_errors: list[str] = []
        self.reasoning_cache = (
            reasoning_cache
            if reasoning_cache is not None
            else ReasoningCache()
        )

        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True)
        form = ttk.Frame(self.tabs, padding=12)
        form.columnconfigure(1, weight=1)
        self.review_tab = ttk.Frame(self.tabs)
        self.ontology_tab = ttk.Frame(self.tabs, padding=12)

        self.tabs.add(
            self.ontology_tab,
            text="Verificare ontologie",
        )

        self.clip_tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(
            self.clip_tab,
            text="Grupuri pe clip",
            state="disabled",
        )
        clip_actions = ttk.Frame(self.clip_tab)
        clip_actions.pack(fill="x", pady=(0, 4))
        clip_edit_actions = ttk.Frame(self.clip_tab)
        clip_edit_actions.pack(fill="x", pady=(0, 8))

        self._status_label(self.clip_tab, lines=3).pack(fill="x", pady=(0, 6))
        self.propose_clip_button = ttk.Button(
            clip_actions,
            text="Propune grupuri",
            command=self._propose_clip_groups,
            state="disabled",
        )
        self.propose_clip_button.pack(side="left")
        self.check_clip_selection_button = ttk.Button(
            clip_actions,
            text="Verifică selecția",
            command=self._verify_selected_clip_groups,
            state="disabled",
        )
        self.check_clip_selection_button.pack(side="left", padx=(8, 0))
        self.remove_member_button = ttk.Button(
            clip_edit_actions,
            text="Scoate din grup",
            command=self._remove_selected_member,
            state="disabled",
        )
        self.remove_member_button.pack(side="left")
        self.move_member_button = ttk.Button(
            clip_edit_actions,
            text="Mută în alt grup…",
            command=self._move_selected_member,
            state="disabled",
        )
        self.move_member_button.pack(side="left", padx=(8, 0))
        self.merge_groups_button = ttk.Button(
            clip_edit_actions,
            text="Unește grupurile",
            command=self._merge_selected_group,
            state="disabled",
        )
        self.merge_groups_button.pack(side="left", padx=(8, 0))
        self.add_to_group_button = ttk.Button(
            clip_edit_actions,
            text="Adaugă în grup…",
            command=self._add_selected_ungrouped,
            state="disabled",
        )
        self.add_to_group_button.pack(side="left", padx=(8, 0))
        self.group_ungrouped_button = ttk.Button(
            clip_edit_actions,
            text="Grupează aparițiile",
            command=self._group_selected_ungrouped,
            state="disabled",
        )
        self.group_ungrouped_button.pack(side="left", padx=(8, 0))
        self.undo_edit_button = ttk.Button(
            clip_edit_actions,
            text="Anulează ultima editare",
            command=self._undo_clip_edit,
            state="disabled",
        )
        self.undo_edit_button.pack(side="left", padx=(8, 0))
        self.confirm_clip_selection_button = ttk.Button(
            clip_actions,
            text="Confirmă selecția",
            command=lambda: self._verify_selected_clip_groups(confirm=True),
            state="disabled",
        )
        self.confirm_clip_selection_button.pack(side="right")
        clip_list = ttk.Frame(self.clip_tab)
        clip_list.pack(fill="x", pady=(0, 6))

        picture_box = ttk.Frame(
            clip_list,
            width=CLIP_PICTURE_SIZE[0] + 8,
            height=CLIP_PICTURE_SIZE[1] + 8,
        )
        picture_box.pack_propagate(False)
        picture_box.pack(side="right", padx=(8, 0))
        self.clip_picture = ttk.Label(
            picture_box,
            anchor="center",
            justify="center",
            wraplength=CLIP_PICTURE_SIZE[0] - 20,
        )
        self.clip_picture.pack(fill="both", expand=True)

        clip_scrollbar = ttk.Scrollbar(clip_list, orient="vertical")
        clip_scrollbar.pack(side="right", fill="y")

        self.clip_groups = ttk.Treeview(
            clip_list,
            columns=("members", "score", "coverage"),
            show="tree headings",
            selectmode="extended",
            height=10,
            yscrollcommand=clip_scrollbar.set,
        )
        clip_scrollbar.configure(command=self.clip_groups.yview)
        self.clip_groups.heading("members", text="Apariții")
        self.clip_groups.heading("score", text="Scor minim")
        self.clip_groups.heading("coverage", text="Acoperire minimă")
        self.clip_groups.column("members", width=620)
        self.clip_groups.column("score", width=90, anchor="center")
        self.clip_groups.column("coverage", width=120, anchor="center")
        self.clip_groups.column("#0", width=28, stretch=False)
        self.clip_groups.pack(side="left", fill="both", expand=True)
        self._clear_clip_picture()
        self.clip_groups.bind(
            "<<TreeviewSelect>>", self._clip_selection_changed,
        )
        self.clip_text = ScrolledText(
            self.clip_tab,
            wrap="word",
            state="disabled",
        )
        self.clip_text.pack(fill="both", expand=True)

        self._build_ontology_tab()

        self.tabs.add(form, text="Populare")
        self.tabs.add(
            self.review_tab,
            text="Revizie",
            state="disabled",
        )
        self.tabs.insert("end", self.clip_tab)
        self._status_label(self.review_tab).pack(fill="x", padx=8, pady=(8, 0))

        if session_data is None:
            self._file_field(
                form, 0, "Exportul sesiunii",
                self.session_path, "*.jsonld",
            )
        else:
            ttk.Label(
                form, text="Sesiunea curentă"
            ).grid(row=0, column=0, sticky="w", pady=5)

            self.ontology_path.set(
                session_data.get("ontology_path") or ""
            )

        if self.verified_ontology is None:
            self._file_field(
                form, 1, "Ontologie (implicit din sesiune)",
                self.ontology_path, "*.rdf *.owl *.ttl *.nt",
            )
        else:
            ttk.Label(
                form, text="Ontologie verificată"
            ).grid(row=1, column=0, sticky="w", pady=5)

            ttk.Label(
                form,
                text=str(self.verified_ontology.path),
                wraplength=650,
            ).grid(
                row=1, column=1, columnspan=2,
                sticky="w", padx=8,
            )

        ttk.Label(form, text="Furnizor").grid(
            row=2, column=0, sticky="w", pady=5
        )
        provider_box = ttk.Combobox(
            form,
            textvariable=self.provider,
            values=tuple(PROVIDERS),
            state="readonly",
        )
        provider_box.grid(
            row=2, column=1, sticky="w", padx=8
        )
        provider_box.bind(
            "<<ComboboxSelected>>", self._set_default_model
        )

        ttk.Label(form, text="Model").grid(
            row=3, column=0, sticky="w", pady=5
        )
        ttk.Entry(
            form, textvariable=self.model
        ).grid(row=3, column=1, sticky="ew", padx=8)

        ttk.Label(form, text="Cadre per apel").grid(
            row=4, column=0, sticky="w", pady=5
        )
        ttk.Combobox(
            form,
            textvariable=self.batch_size,
            state="readonly",
            values=tuple(range(1, MAX_BATCH_SIZE + 1)),
            width=5,
        ).grid(row=4, column=1, sticky="w", padx=8)

        ttk.Label(
            form, text="Motor de verificare logică"
        ).grid(row=5, column=0, sticky="w", pady=5)

        if self.verified_ontology is None:
            ttk.Combobox(
                form,
                textvariable=self.reasoner,
                values=ENGINES,
                state="readonly",
                width=12,
            ).grid(row=5, column=1, sticky="w", padx=8)
        else:
            ttk.Label(form, text=engine).grid(
                row=5, column=1, sticky="w", padx=8
            )


        # Un export ales din fișier nu este încă citit, deci nu are listă.
        self.frame_choices: FrameChoiceList | None = None
        if session_data is not None:
            self.frame_choices = FrameChoiceList(
                form,
                frame_choices(session_data),
                on_change=self._refresh_action_buttons,
            )
            self.frame_choices.grid(
                row=6, column=0, columnspan=3, sticky="nsew", pady=(8, 0),
            )
            form.rowconfigure(6, weight=1)

        self.generate_button = ttk.Button(
            form,
            text="Generează pentru cadrele bifate",
            command=self._start,
        )
        self.generate_button.grid(
            row=7,
            column=1,
            sticky="e",
            pady=12,
        )
        self._status_label(form).grid(
            row=8, column=0, columnspan=3, sticky="ew",
        )
        self._set_default_model()
        if self.verified_ontology is not None:
            self.ontology_path.set(
                str(self.verified_ontology.path)
            )
            self.tabs.hide(self.ontology_tab)
            self.tabs.select(form)
        self.ontology_path.trace_add(
            "write", self._refresh_ontology_summary
        )
        self.reasoner.trace_add(
            "write", self._refresh_ontology_summary
        )
        self.session_path.trace_add(
            "write", self._refresh_action_buttons
        )
        self._refresh_ontology_summary()
        self._refresh_action_buttons()
        self._restore_review()

    def _status_label(self, parent: tk.Misc, lines: int = 2) -> tk.Label:
        """Eticheta mesajului de stare a unei file, cu loc rezervat.

        Toate etichetele urmează același self.status; se vede cea din fila
        deschisă. Locul rezervat pentru `lines` rânduri împiedică mutarea
        celorlalte elemente când mesajul apare sau dispare.
        """
        label = tk.Label(
            parent,
            textvariable=self.status,
            anchor="nw",
            justify="left",
            height=lines,
        )

        def follow_width(event: tk.Event) -> None:
            label.configure(wraplength=max(event.width - 8, 200))

        label.bind("<Configure>", follow_width)


        def forget(event: tk.Event) -> None:
            if event.widget is label:
                self.status_labels.pop(label, None)

        label.bind("<Destroy>", forget)
        self.status_labels[label] = (
            label.cget("background"), label.cget("foreground"),
        )

        return label

    def _status_written(self, *_arguments) -> None:
        self._show_status_level(None)

    def _show_status_level(self, level: str | None) -> None:
        """Colorează etichetele după nivel; fără nivel, culorile implicite."""
        for label, defaults in self.status_labels.items():
            colors = STATUS_COLORS.get(level, defaults)
            label.configure(background=colors[0], foreground=colors[1])

    def _set_status(self, message: str, level: str | None = None) -> None:
        """Pune mesajul de stare, colorat după nivel."""
        self.status.set(message)
        self._show_status_level(level)

    def _build_ontology_tab(self) -> None:
        panel = self.ontology_tab
        panel.columnconfigure(1, weight=1)
        panel.rowconfigure(5, weight=1)

        self._file_field(
            panel,
            0,
            "Ontologie",
            self.ontology_path,
            "*.rdf *.owl *.ttl *.nt",
        )

        ttk.Label(panel, text="Motor").grid(
            row=1, column=0, sticky="w", pady=5
        )
        ttk.Combobox(
            panel,
            textvariable=self.reasoner,
            values=ENGINES,
            state="readonly",
            width=12,
        ).grid(row=1, column=1, sticky="w", padx=8)

        actions = ttk.Frame(panel)
        actions.grid(
            row=2,
            column=0,
            columnspan=3,
            sticky="w",
            pady=10,
        )

        self.verify_ontology_button = ttk.Button(
            actions,
            text="Verifică ontologia",
            command=self._start_ontology_check,
        )
        self.verify_ontology_button.pack(side="left")

        self.force_ontology_button = ttk.Button(
            actions,
            text="Rulează din nou",
            command=lambda: self._start_ontology_check(force=True),
        )
        self.force_ontology_button.pack(side="left", padx=8)

        self._status_label(panel).grid(
            row=3, column=0, columnspan=3, sticky="ew", pady=(0, 6),
        )

        self.ontology_check_status = ttk.Label(
            panel,
            text=self._ontology_summary_text,
            wraplength=850,
        )
        self.ontology_check_status.grid(
            row=4,
            column=0,
            columnspan=3,
            sticky="ew",
            pady=(0, 8),
        )

        self.ontology_check_details = ScrolledText(
            panel,
            wrap="word",
            state="disabled",
            height=12,
        )
        self.ontology_check_details.grid(
            row=5,
            column=0,
            columnspan=3,
            sticky="nsew",
        )

    def _selected_ontology(self) -> tuple[Path, str, str]:
        path, rdf_format = _ontology_location(
            self.ontology_path.get().strip(),
            self.session_data,
        )
        engine = self.reasoner.get()

        if engine not in ENGINES:
            raise ValueError("Alege motorul de verificare logică.")

        return path, rdf_format, engine

    def _populated_analyses(self) -> frozenset[str]:
        if self.session_context is None:
            return frozenset()
        return populated_analysis_ids(self.session_context)

    def _can_populate(self) -> bool:
        if self.session_data is None:
            return bool(self.session_path.get().strip())

        if self._populated_analyses() and self.review is None:
            # Grafurile din context provin din altă ontologie.
            return False

        return bool(self.frame_choices.chosen())

    def _open_review(
            self,
            entries: Sequence[PopulatedFrame],
            ontology_source: OntologySource,
            engine: str,
    ) -> None:
        if self.review is not None:
            self.review.destroy()

        self.review = OntologyReview(
            self.review_tab,
            entries,
            ontology_source=ontology_source,
            reasoning_cache=self.reasoning_cache,
            get_external_busy=lambda: (
                    self.generating or self.checking_ontology
            ),
            leave_confirmed_group=self._leave_confirmed_group,
            cancel_separation=self._cancel_separation,
        )
        self.review.reasoner.set(engine)
        self.review.pack(fill="both", expand=True)
        self.tabs.tab(self.review_tab, state="normal")
        self.tabs.select(self.review_tab)
        self._refresh_action_buttons()

    def _restore_review(self) -> None:
        """Reface revizia din grafurile deja populate în această sesiune."""
        context = self.session_context
        source = self.verified_ontology
        if self.get_population_state is None or context is None or source is None:
            return

        population = self.get_population_state()
        if population is None or not population.matches(context, source):
            if self._populated_analyses():
                self._set_status(
                    "Cadrele acestei sesiuni au fost populate cu altă "
                    "ontologie sau cu altă versiune a ei. Pentru o populare "
                    "nouă, importă din nou cadrele.",
                    STATUS_WARNING,
                )
            return

        entries = population.frames_for(context, source)
        self._open_review(entries, source, self.reasoner.get())
        self.tabs.tab(self.clip_tab, state="normal")
        message = f"{len(entries)} grafuri populate anterior în această sesiune."
        remaining = len(self.frame_choices.remaining())
        if remaining:
            message += (
                f" Cadre nepopulate: {remaining}. "
                "Le poți genera din fila „Populare”."
            )
        self.status.set(message)

    def _allowed_choices(
            self,
            candidates: list[tuple[str, str]],
            operation: Callable[[int], ClipMatchProposals],
    ) -> tuple[
        list[tuple[str, str]],
        dict[str, ClipMatchProposals],
        list[str],
    ]:
        """Grupurile în care operația reușește, cu rezultatul ei pentru fiecare.

        operation primește poziția grupului țintă și ridică ValueError dacă
        refuză. Motivele refuzurilor se întorc fără dubluri.
        """
        choices = []
        results = {}
        reasons = []
        for row, title in candidates:
            try:
                results[row] = operation(int(row))
            except ValueError as exc:
                reason = str(exc)
                if reason not in reasons:
                    reasons.append(reason)
                continue

            choices.append((row, title))
        return choices, results, reasons

    def _refresh_action_buttons(self, *_args) -> None:
        idle = not self.busy
        state = "normal" if idle else "disabled"

        if self.frame_choices is not None:
            self.frame_choices.refresh(
                self._populated_analyses(), enabled=idle,
            )

        self.verify_ontology_button.configure(state=state)
        self.force_ontology_button.configure(state=state)
        self.generate_button.configure(
            state=(
                "normal"
                if idle and self._can_populate()
                else "disabled"
            )
        )
        self.propose_clip_button.configure(
            state=(
                "normal"
                if idle and self.review is not None
                else "disabled"
            )
        )
        self._refresh_clip_edit_buttons()

    def _refresh_ontology_summary(self, *_args) -> None:
        text = self._ontology_summary_text
        color = self._ontology_summary_color

        if self.ontology_selection is not None:
            try:
                current = self._selected_ontology()
            except Exception:
                current = None

            if current != self.ontology_selection:
                text = (
                    "Se verifică selecția de la pornire; "
                    "selecția curentă diferă."
                    if self.checking_ontology
                    else (
                        "Selecția s-a schimbat. "
                        "Este necesară o nouă verificare."
                    )
                )
                color = "darkorange3"

        self.ontology_check_status.configure(
            text=text,
            foreground=color,
        )

    def _set_ontology_message(self, summary, details, color) -> None:
        self._ontology_summary_text = summary
        self._ontology_summary_color = color

        self.ontology_check_details.configure(state="normal")
        self.ontology_check_details.delete("1.0", "end")
        self.ontology_check_details.insert("1.0", details)
        self.ontology_check_details.configure(state="disabled")

        self._refresh_ontology_summary()

    def _start_ontology_check(self, *, force: bool = False) -> None:
        if self.busy:
            self._set_status(BUSY_MESSAGE, STATUS_WARNING)
            return

        try:
            selection = self._selected_ontology()
        except Exception as exc:
            self.status.set(str(exc))
            return

        self.checking_ontology = True
        self.ontology_selection = selection
        self.ontology_result = None
        self.ontology_error = None

        path, _, engine = selection
        self._set_ontology_message(
            "Se încarcă ontologia și se rulează verificarea…",
            f"Fișier: {path}\nMotor: {engine}",
            "gray40",
        )

        self.tabs.select(self.ontology_tab)
        self._refresh_action_buttons()

        if self.review is not None:
            self.review._refresh_reasoning()

        self.status.set(
            "Se verifică ontologia împreună cu importurile sale…"
        )

        try:
            Thread(
                target=self._check_ontology,
                args=(selection, force),
                daemon=True,
            ).start()
        except Exception as exc:
            self._finish_ontology_check(
                selection, None, str(exc)
            )
            return

        self.poll_id = self.after(80, self._poll)

    def _check_ontology(self, selection, force=False) -> None:
        path, rdf_format, engine = selection

        try:
            source = load_ontology_source(
                path,
                rdf_format=rdf_format,
            )
            result = self.reasoning_cache.verify_ontology(
                source,
                engine=engine,
                force=force,
            )
        except Exception as exc:
            payload = (selection, None, str(exc))
        else:
            payload = (selection, result, None)

        self.events.put(("ontology_result", payload))

    def _finish_ontology_check(self, selection, result, error) -> None:
        self.checking_ontology = False
        self.ontology_selection = selection
        self.ontology_result = result
        self.ontology_error = error

        path, _, engine = selection
        summary, details, color = ontology_description(
            result, error
        )
        self._set_ontology_message(
            summary,
            f"Fișier: {path}\nMotor: {engine}\n\n{details}",
            color,
        )

        self._refresh_action_buttons()

        if self.review is not None:
            self.review._refresh_reasoning()

        self.status.set(
            self.ontology_check_status.cget("text")
        )


    def _file_field(self, form, row, label, value, pattern) -> None:
        def choose() -> None:
            path = filedialog.askopenfilename(parent=self, filetypes=[(label, pattern)])
            if path:
                value.set(path)

        ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=5)
        ttk.Entry(form, textvariable=value).grid(row=row, column=1, sticky="ew", padx=8)
        ttk.Button(form, text="Alege…", command=choose).grid(row=row, column=2)

    def _set_default_model(self, _event=None) -> None:
        prefix, default_model, _ = PROVIDERS[self.provider.get()]
        self.model.set(os.getenv(f"{prefix}_MODEL") or default_model)

    @property
    def busy(self) -> bool:
        return self.generating or self.checking_ontology or (
                self.review is not None
                and self.review.reasoning_busy
        )

    def _start(self) -> None:
        if self.busy:
            self._set_status(BUSY_MESSAGE, STATUS_WARNING)
            return

        source = self.session_data
        if not self._can_populate():
            message = "Bifează cel puțin un cadru nepopulat."
            if source is None:
                message = "Alege exportul sesiunii."
            self.status.set(message)
            return

        analysis_ids = None
        if source is None:
            source = Path(self.session_path.get().strip())
        else:
            analysis_ids = self.frame_choices.chosen()

        model = self.model.get().strip()
        if not model:
            self.status.set("Completează modelul.")
            return

        engine = self.reasoner.get()
        if engine not in ENGINES:
            self.status.set("Alege motorul de verificare logică.")
            return

        try:
            current_context = self._current_session_context()
            context_snapshot = (
                snapshot_session_context(current_context)
                if current_context is not None
                else None
            )
            source = deepcopy(source)
            batch_size = int(self.batch_size.get())
        except Exception as exc:
            self.status.set(f"Generarea nu poate porni. {exc}")
            return

        self.session_context = current_context
        self.context_errors.clear()
        self.stop.clear()

        args = (
            source,
            self.ontology_path.get().strip(),
            self.provider.get(),
            model,
            batch_size,
            context_snapshot,
        )
        self._clear_clip_groups()
        self.received = 0
        self.generating = True
        self._refresh_action_buttons()
        self.status.set("Se generează grafurile candidate…")
        Thread(
            daemon=True,
            target=self._generate, args=args,
            kwargs={
                "engine": engine,
                "analysis_ids": analysis_ids,
            },
        ).start()
        self.poll_id = self.after(80, self._poll)

    def _verify_batch(
            self,
            ontology_source: OntologySource,
            frames: list,
            engine: str,
    ) -> None:
        """Verifică logic cadrele unui lot, în ordinea din raport."""
        verify_total = 0.0  # MASURARE
        for index, frame in enumerate(frames, start=1):
            if self.stop.is_set():
                break

            self.events.put((
                "reasoning_started",
                (frame.analysis_id, index, len(frames), engine),
            ))
            frame_started = time.perf_counter()  # MASURARE
            status = "eroare"  # MASURARE
            try:
                check = self.reasoning_cache.verify(
                    ontology_source,
                    frame.graph,
                    engine=engine,
                )
            except Exception as exc:
                result = (frame.analysis_id, None, str(exc))
            else:
                status = str(check.get("status"))  # MASURARE
                result = (frame.analysis_id, check, None)
            frame_seconds = time.perf_counter() - frame_started  # MASURARE
            verify_total += frame_seconds  # MASURARE
            _log_timp(  # MASURARE
                f"{engine} {str(frame.analysis_id)[:8]} "  # MASURARE
                f"({index}/{len(frames)}): "  # MASURARE
                f"{frame_seconds:.2f}s, {status}"  # MASURARE
            )  # MASURARE

            # Raportul publicat nu este modificat de lucrător.
            self.events.put(("reasoning_result", result))
        _log_timp(f"{engine} lot: {verify_total:.2f}s")  # MASURARE

    def _verify_queued_batches(
            self,
            ontology_source: OntologySource,
            engine: str,
            batches: Queue,
    ) -> None:
        """Verifică loturile publicate, pe măsură ce sosesc în coadă."""
        batch_number = 0  # MASURARE
        while True:
            wait_started = time.perf_counter()  # MASURARE
            frames = batches.get()
            wait_seconds = time.perf_counter() - wait_started  # MASURARE
            if frames is None:
                _log_timp(  # MASURARE
                    f"worker: așteptare finală {wait_seconds:.2f}s"  # MASURARE
                )  # MASURARE
                break

            batch_number += 1  # MASURARE
            _log_timp(  # MASURARE
                f"worker: lot {batch_number} primit după "  # MASURARE
                f"{wait_seconds:.2f}s de așteptare"  # MASURARE
            )  # MASURARE
            self._verify_batch(ontology_source, frames, engine)

    def _generate(
            self,
            source: dict[str, Any] | Path,
            ontology_name: str,
            provider: str,
            model: str,
            batch_size: int,
            context: SessionContext | None = None,
            *,
            engine: str = "hermit",
            analysis_ids: frozenset[str] | None = None,
    ) -> None:
        run_started = time.perf_counter()  # MASURARE
        llm_total = 0.0  # MASURARE
        batch_count = 0  # MASURARE
        batches: Queue = Queue()
        verifier: Thread | None = None
        failure: str | None = None

        try:
            session = (
                json.loads(source.read_text(encoding="utf-8-sig"))
                if isinstance(source, Path)
                else source
            )

            ontology_source = self.verified_ontology

            if ontology_source is None:
                ontology_path, rdf_format = _ontology_location(
                    ontology_name,
                    session,
                )
                ontology_source = load_ontology_source(
                    ontology_path,
                    rdf_format=rdf_format,
                )
                check = self.reasoning_cache.verify_ontology(
                    ontology_source,
                    engine=engine,
                )
                if check.get("status") != "consistent":
                    summary, details, _ = ontology_description(check)
                    raise ValueError(summary + "\n" + details)

            prefix, _, client_type = PROVIDERS[provider]
            client = client_type(
                api_key=os.getenv(f"{prefix}_API_KEY", ""),
                model=model,
            )

            review_ontology = prepare_review_ontology(
                ontology_source
            )
            reports = iter_population_reports(
                session,
                ontology_source=ontology_source,
                client=client,
                provider=provider,
                requested_model=model,
                batch_size=batch_size,
                context=context,
                analysis_ids=analysis_ids,
            )

            _log_timp(  # MASURARE
                f"pregătire: {time.perf_counter() - run_started:.2f}s"  # MASURARE
            )  # MASURARE
            # Verificarea logică a lotului n rulează în paralel cu
            # apelul LLM pentru lotul n+1.
            verifier = Thread(
                daemon=True,
                target=self._verify_queued_batches,
                args=(ontology_source, engine, batches),
            )
            verifier.start()

            while not self.stop.is_set():
                llm_started = time.perf_counter()  # MASURARE
                report = next(reports, None)
                llm_seconds = time.perf_counter() - llm_started  # MASURARE
                llm_total += llm_seconds  # MASURARE
                if report is None:
                    _log_timp(  # MASURARE
                        f"LLM: generator încheiat după {llm_seconds:.2f}s"  # MASURARE
                    )  # MASURARE
                    break

                batch_count += 1  # MASURARE
                build_started = time.perf_counter()  # MASURARE
                frames = build_review_frames(
                    session, report, review_ontology=review_ontology
                )
                build_seconds = time.perf_counter() - build_started  # MASURARE
                _log_timp(  # MASURARE
                    f"LLM lot {batch_count}: {llm_seconds:.2f}s; "  # MASURARE
                    f"build_review_frames: {build_seconds:.2f}s "  # MASURARE
                    f"({len(frames)} cadre)"  # MASURARE
                )  # MASURARE
                # Interfața primește grafurile înainte de verificarea logică.
                self.events.put((
                    "batch",
                    (frames, report, ontology_source, engine),
                ))
                batches.put(frames)

        except Exception as exc:
            failure = str(exc)

        generation_finished = time.perf_counter()  # MASURARE
        # Evenimentul final apare abia după ce lucrătorul a terminat
        # verificările deja puse în coadă.
        batches.put(None)
        if verifier is not None:
            verifier.join()

        _log_timp(  # MASURARE
            f"TOTAL {time.perf_counter() - run_started:.2f}s; "  # MASURARE
            f"suma LLM {llm_total:.2f}s; "  # MASURARE
            f"coadă după ultimul lot LLM: "  # MASURARE
            f"{time.perf_counter() - generation_finished:.2f}s"  # MASURARE
        )  # MASURARE
        if failure is not None:
            self.events.put(("error", failure))
        else:
            self.events.put(("done", None))

    def _current_session_context(self) -> SessionContext | None:
        """Contextul activ al sesiunii, dacă există."""
        if self.get_session_context is not None:
            return self.get_session_context()
        return self.session_context

    def _clip_sources(self) -> tuple[SessionContext, PopulationState]:
        """O copie a contextului și grafurile populate, pentru un calcul separat."""
        context = self._current_session_context()
        population = self.get_population_state()
        if context is None or population is None:
            raise ValueError(
                "Contextul sau grafurile populate nu mai sunt disponibile."
            )
        return snapshot_session_context(context), population

    def _ask_author_and_reason(
            self,
            title: str,
            author_prompt: str,
            reason_prompt: str,
    ) -> tuple[str, str] | None:
        """Autorul și motivul unei decizii; None dacă expertul renunță."""
        author = simpledialog.askstring(title, author_prompt, parent=self)
        if author is None:
            return None

        reason = simpledialog.askstring(title, reason_prompt, parent=self)
        if reason is None:
            return None

        if not author.strip() or not reason.strip():
            self._set_status("Completează ambele câmpuri.", STATUS_WARNING)
            return None

        return author, reason

    def _discard_clip_proposals(self) -> None:
        """Golește propunerile calculate înaintea unei decizii noi."""
        self._clear_clip_groups()
        self.tabs.tab(self.clip_tab, state="normal")

    def _write_retraction(
            self,
            title: str,
            author_prompt: str,
            prepare: Callable[
                [str, str], PreparedOccurrenceRetraction | None
            ],
            failure: str,
    ) -> bool:
        """Cere autorul și motivul, apoi scrie retragerea acceptată.

        prepare primește autorul și motivul, arată rezumatul și întoarce
        retragerea sau None dacă expertul renunță. Întoarce False dacă nu
        s-a scris nimic.
        """
        answer = self._ask_author_and_reason(title, author_prompt, "Motivul")
        if answer is None:
            return False
        author, reason = answer

        try:
            if self.on_occurrence_retraction is None:
                raise ValueError("Contextul activ nu este disponibil.")

            prepared = prepare(author, reason)
            if prepared is None:
                return False

            self.on_occurrence_retraction(prepared)
        except Exception as exc:
            self._set_status(f"{failure} {exc}", STATUS_ERROR)
            return False

        self._discard_clip_proposals()
        return True

    def _leave_confirmed_group(
            self,
            occurrence: URIRef,
            label: str,
            intro: str = "",
    ) -> bool | None:
        """Scoate apariția din grupul confirmat, cu acordul expertului.

        Întoarce None dacă apariția nu este într-un grup confirmat și
        False dacă expertul renunță sau dacă nu s-a scris nimic.
        """
        try:
            context = self._current_session_context()
            if (
                    context is None
                    or object_for_occurrence(context, occurrence) is None
            ):
                return None
        except ValueError as exc:
            message = f"Grupul confirmat nu poate fi citit. {exc}"
            self._set_status(message, STATUS_ERROR)
            return False

        if self.generating or self.checking_ontology:
            self._set_status(BUSY_MESSAGE, STATUS_WARNING)
            return False

        title = "Scoate din grupul confirmat"
        # Cu intro, individul urmează să dispară, deci nu mai are ce separa.
        offer_separation = not intro

        def prepare(
                author: str, reason: str,
        ) -> PreparedOccurrenceRetraction | None:
            prepared = prepare_occurrence_retraction(
                context,
                occurrence,
                decided_by=author,
                justification=reason,
            )
            summary = leave_group_text(
                label,
                len(prepared.remaining),
                len(prepared.reconnections),
                offer_separation,
            )
            if not offer_separation:
                if messagebox.askyesno(title, summary, parent=self):
                    return prepared
                return None

            separate = messagebox.askyesnocancel(title, summary, parent=self)
            if separate is None:
                return None
            if not separate:
                return prepared

            return prepare_occurrence_retraction(
                context,
                occurrence,
                decided_by=author,
                justification=reason,
                separate=True,
            )

        author_prompt = "Autorul modificării"
        if intro:
            author_prompt = f"{intro}\n\n{author_prompt}"

        written = self._write_retraction(
            title,
            author_prompt,
            prepare,
            "Apariția nu a fost scoasă din grup.",
        )
        if written:
            self._set_status(
                f"„{label}” a ieșit din grupul confirmat. "
                "Propune din nou grupurile.",
                STATUS_SUCCESS,
            )
        return written

    def _cancel_separation(
            self,
            occurrence: URIRef,
            label: str,
    ) -> bool | None:
        """Anulează o separare a apariției, aleasă dintr-o listă.

        Întoarce None dacă apariția nu este separată de nimeni și False
        dacă expertul renunță sau dacă nu s-a scris nimic.
        """
        try:
            context = self._current_session_context()
            if context is None:
                return None

            separations = occurrence_separations(context, occurrence)
            if not separations:
                return None

            in_group = object_for_occurrence(context, occurrence) is not None
            frames = occurrence_frames(context)
            choices = []
            for index, separation in enumerate(separations):
                text = separated_group_text(
                    context, separation.others, frames,
                )
                choices.append((str(index), text))
        except ValueError as exc:
            message = f"Separările nu pot fi citite. {exc}"
            self._set_status(message, STATUS_ERROR)
            return False

        if self.generating or self.checking_ontology:
            self._set_status(BUSY_MESSAGE, STATUS_WARNING)
            return False

        title = "Anulează o separare"
        row = ask_target_group(
            self,
            title,
            f"Alege de cine nu mai este separată „{label}”.",
            choices,
            "Continuă",
        )
        if row is None:
            return False

        chosen = separations[int(row)]
        group_text = choices[int(row)][1]

        def prepare(
                author: str, reason: str,
        ) -> PreparedOccurrenceRetraction | None:
            prepared = prepare_separation_retraction(
                context,
                chosen,
                decided_by=author,
                justification=reason,
            )
            summary = cancel_separation_text(
                label, group_text, len(prepared.retractions), in_group,
            )
            if not messagebox.askyesno(title, summary, parent=self):
                return None
            return prepared

        written = self._write_retraction(
            title,
            "Autorul modificării",
            prepare,
            "Separarea nu a fost anulată.",
        )
        if written:
            self._set_status(
                f"Separarea lui „{label}” a fost anulată. "
                "Propune din nou grupurile.",
                STATUS_SUCCESS,
            )
        return written


    def _record_report(
            self,
            ontology_source: OntologySource,
            entries: list[PopulatedFrame],
    ) -> None:
        if self.on_population_report is None:
            return

        try:
            self.session_context = self.on_population_report(
                ontology_source,
                entries,
            )
        except Exception as exc:
            # Rezultatele rămân disponibile în revizie.
            self.context_errors.append(str(exc))

    def _context_status(self) -> str:
        if not self.context_errors:
            return ""

        return (
            " Contextul nu a fost actualizat pentru "
            f"{len(self.context_errors)} grupuri. "
            f"Ultima problemă: {self.context_errors[-1]}"
        )

    def _clear_clip_groups(self) -> None:
        self.clip_proposals = None
        self.clip_context = None
        self.clip_history = []
        for row in self.clip_groups.get_children():
            self.clip_groups.delete(row)
        self._clear_clip_detail()
        self._set_clip_check_buttons(False)
        self.clip_groups.configure(selectmode="extended")
        self.tabs.tab(self.clip_tab, state="disabled")
        self._refresh_clip_edit_buttons()

    def _clear_clip_detail(self) -> None:
        """Golește textul și imaginea apariției sau grupului ales."""
        self.clip_text.configure(state="normal")
        self.clip_text.delete("1.0", "end")
        self.clip_text.configure(state="disabled")
        self._clear_clip_picture()

    def _set_clip_check_buttons(self, enabled: bool) -> None:
        """Verifică și Confirmă pornesc numai când există grupuri de verificat."""
        self.check_clip_selection_button.configure(
            state="normal" if enabled else "disabled",
        )
        self.confirm_clip_selection_button.configure(
            state=(
                "normal"
                if enabled and self.on_clip_match_confirmation is not None
                else "disabled"
            ),
        )

    def _fill_clip_groups(
            self,
            proposals: ClipMatchProposals,
            context: SessionContext,
    ) -> None:
        """Pune în listă un rând pentru fiecare grup și copiii lui.

        La sfârșit vine secțiunea aparițiilor negrupate, dacă există.
        """
        group_rows = clip_group_rows(proposals, context)
        for row, values in group_rows:
            self.clip_groups.insert(
                "", "end", iid=row, values=values, open=True,
            )
            group = proposals.groups[int(row)]
            member_rows = clip_member_rows(group, int(row), context)
            for member_row, member_values in member_rows:
                self.clip_groups.insert(
                    row, "end", iid=member_row, values=member_values,
                )

        ungrouped_rows = clip_ungrouped_rows(proposals, context)
        if ungrouped_rows:
            section_row, section_values = ungrouped_rows[0]
            self.clip_groups.insert(
                "", "end", iid=section_row, values=section_values, open=True,
            )
            for member_row, member_values in ungrouped_rows[1:]:
                self.clip_groups.insert(
                    section_row, "end", iid=member_row, values=member_values,
                )

    def _propose_clip_groups(self) -> None:
        if self.busy:
            self._set_status(BUSY_MESSAGE, STATUS_WARNING)
            return

        if self.review is None or self.get_population_state is None:
            return

        try:
            snapshot, population = self._clip_sources()
        except Exception as exc:
            self._set_status(str(exc), STATUS_ERROR)
            return

        ontology_source = self.review.ontology_source
        self.stop.clear()
        self.generating = True
        self._refresh_action_buttons()
        self.tabs.tab(self.review_tab, state="disabled")
        self.status.set("Se calculează grupurile propuse pentru clip.")

        def run():
            try:
                proposals = propose_clip_match_groups(
                    context=snapshot,
                    population=population,
                    ontology_source=ontology_source,
                    minimum_score=CLIP_MINIMUM_SCORE,
                    minimum_coverage=CLIP_MINIMUM_COVERAGE,
                )
            except Exception as exc:
                self.events.put(("clip_groups_error", str(exc)))
            else:
                self.events.put(("clip_groups_done", (proposals, snapshot)))

        Thread(target=run, daemon=True).start()
        self.poll_id = self.after(80, self._poll)

    def _selected_group_rows(self) -> tuple[str, ...]:
        """Pozițiile grupurilor atinse de selecție, în ordine crescătoare.

        O apariție selectată numără ca grupul ei, iar un grup și apariții
        din el selectate împreună dau un singur rând. Secțiunea aparițiilor
        negrupate nu este grup și nu intră aici.
        """
        rows = []
        for iid in self.clip_groups.selection():
            if is_ungrouped_row(iid):
                continue

            group_row = iid.split(":", 1)[0]
            if group_row not in rows:
                rows.append(group_row)

        rows.sort(key=int)
        return tuple(rows)

    def _clip_selection_changed(self, _event=None) -> None:
        self._refresh_clip_edit_buttons()
        if self.clip_proposals is None:
            return

        selection = self.clip_groups.selection()
        if len(selection) == 1 and is_ungrouped_row(selection[0]):
            self._show_ungrouped_selection()
            return

        rows = self._selected_group_rows()
        if not rows:
            return

        group = self.clip_proposals.groups[int(rows[0])]
        text = format_clip_group(group, self.clip_context)

        member = self._selected_member()
        if member is None:
            self._show_clip_strip(group)
        else:
            frames = self.review.frames if self.review is not None else ()
            frame = find_review_frame(frames, member.frame_id)
            self._show_clip_picture(frame)
            text = self._member_text(member, frame) + "\n\n" + text

        self._set_clip_text(text)

    def _set_clip_text(self, text: str) -> None:
        self.clip_text.configure(state="normal")
        self.clip_text.delete("1.0", "end")
        self.clip_text.insert("1.0", text)
        self.clip_text.configure(state="disabled")
        self.clip_text.yview_moveto(0.0)

    def _show_ungrouped_selection(self) -> None:
        """Cadrul și datele unei apariții negrupate, sau explicația secțiunii."""
        member = self._selected_ungrouped_member()
        if member is None:
            ungrouped = self.clip_proposals.ungrouped
            self._clear_clip_picture()
            self._set_clip_text(ungrouped_text(len(ungrouped)))
            return

        frames = self.review.frames if self.review is not None else ()
        frame = find_review_frame(frames, member.frame_id)
        self._show_clip_picture(frame)
        self._set_clip_text(self._member_text(member, frame))

    def _selected_member(self) -> MatchOccurrence | None:
        """Apariția aleasă, dacă selecția este exact un rând-copil de grup."""
        selection = self.clip_groups.selection()
        if (
                len(selection) != 1
                or ":" not in selection[0]
                or is_ungrouped_row(selection[0])
        ):
            return None

        group_row, position = selection[0].split(":", 1)
        group = self.clip_proposals.groups[int(group_row)]
        return group.members[int(position)]

    def _selected_ungrouped_members(self) -> tuple[MatchOccurrence, ...]:
        """Aparițiile negrupate alese; gol dacă selecția conține altceva."""
        ungrouped = self.clip_proposals.ungrouped
        members = []
        for row in self.clip_groups.selection():
            if not is_ungrouped_row(row) or ":" not in row:
                return ()

            position = int(row.split(":", 1)[1])
            members.append(ungrouped[position])
        return tuple(members)

    def _selected_ungrouped_member(self) -> MatchOccurrence | None:
        """Apariția negrupată aleasă, dacă selecția este exact una."""
        members = self._selected_ungrouped_members()
        if len(members) != 1:
            return None
        return members[0]

    def _selected_group_index(self) -> int | None:
        """Poziția grupului ales, dacă selecția atinge exact un grup."""
        rows = self._selected_group_rows()
        if len(rows) != 1:
            return None
        return int(rows[0])

    def _group_choices(
            self,
            excluded_row: str | None = None,
    ) -> list[tuple[str, str]]:
        """Grupurile ca (identificator, titlu) pentru dialogul de alegere.

        Rândul exclus, dacă este dat, nu apare printre alegeri.
        """
        choices = []
        rows = clip_group_rows(self.clip_proposals, self.clip_context)
        for target_row, values in rows:
            if target_row != excluded_row:
                choices.append((target_row, values[0]))
        return choices

    def _refresh_clip_edit_buttons(self) -> None:
        """Editarea cere o apariție sau un grup ales, anularea o editare făcută.

        Niciuna nu merge cât timp o procesare este în curs.
        """
        idle = not self.busy and self.clip_proposals is not None

        member_chosen = idle and self._selected_member() is not None
        member_state = "normal" if member_chosen else "disabled"
        self.remove_member_button.configure(state=member_state)
        self.move_member_button.configure(state=member_state)

        group_chosen = idle and self._selected_group_index() is not None
        group_state = "normal" if group_chosen else "disabled"
        self.merge_groups_button.configure(state=group_state)

        ungrouped_chosen = idle and self._selected_ungrouped_member() is not None
        ungrouped_state = "normal" if ungrouped_chosen else "disabled"
        self.add_to_group_button.configure(state=ungrouped_state)

        several_chosen = idle and len(self._selected_ungrouped_members()) >= 2
        several_state = "normal" if several_chosen else "disabled"
        self.group_ungrouped_button.configure(state=several_state)

        undo_possible = idle and len(self.clip_history) > 0
        undo_state = "normal" if undo_possible else "disabled"
        self.undo_edit_button.configure(state=undo_state)

    def _replace_clip_proposals(
            self,
            proposals: ClipMatchProposals,
            select_row: str | None = None,
    ) -> None:
        """Pune în listă o propunere editată; contextul rămâne neschimbat."""
        self.clip_proposals = proposals
        for row in self.clip_groups.get_children():
            self.clip_groups.delete(row)
        self._fill_clip_groups(proposals, self.clip_context)
        self._clear_clip_detail()
        self._set_clip_check_buttons(bool(proposals.groups))
        if select_row is not None:
            self.clip_groups.selection_set(select_row)
        self._refresh_clip_edit_buttons()

    def _edit_clip_proposals(
            self,
            proposals: ClipMatchProposals,
            select_row: str | None = None,
    ) -> None:
        """Pune în listă o propunere editată, păstrând-o pe cea de dinainte."""
        self.clip_history.append(self.clip_proposals)
        self._replace_clip_proposals(proposals, select_row)

    def _undo_clip_edit(self) -> None:
        """Revine la propunerea de dinainte de ultima editare."""
        if (
                self.busy
                or self.clip_proposals is None
                or not self.clip_history
        ):
            return

        previous = self.clip_history.pop()
        self._replace_clip_proposals(previous)

        message = "Ultima editare a fost anulată."
        message += self._pending_separations_text(previous)
        self._set_status(message, STATUS_SUCCESS)

    def _offer_review(self, member: MatchOccurrence, reason: str) -> None:
        """Arată refuzul și oferă deschiderea Reviziei la apariția dată."""
        self._set_status(reason, STATUS_WARNING)
        if self.review is None:
            return

        label = occurrence_label(self.clip_context, member)
        question = (
            f"„{label}” face parte dintr-un grup confirmat.\n\n"
            "Deschizi Revizia la această apariție, ca să o scoți din grup?"
        )
        if not messagebox.askyesno("Scoate din grup", question, parent=self):
            return

        if self.review.select_individual(
                member.frame_id, member.individual_iri,
        ):
            self.tabs.select(self.review_tab)
        else:
            self._set_status(
                f"„{label}” nu mai este în graful cadrului.", STATUS_WARNING,
            )

    def _remove_selected_member(self) -> None:
        """Scoate din grup apariția aleasă; separarea se scrie la confirmare."""
        if self.busy or self.clip_proposals is None:
            return

        member = self._selected_member()
        if member is None:
            self._set_status("Alege o singură apariție din listă.", STATUS_WARNING)
            return

        row = self.clip_groups.selection()[0]
        group_row, position = row.split(":", 1)
        before = self.clip_proposals
        try:
            edited = remove_member(before, int(group_row), int(position))
        except ConfirmedGroupError as exc:
            self._offer_review(member, str(exc))
            return

        except ValueError as exc:
            self._set_status(str(exc), STATUS_WARNING)
            return

        group_survived = len(edited.groups) == len(before.groups)
        self._edit_clip_proposals(
            edited, group_row if group_survived else None,
        )

        label = occurrence_label(self.clip_context, member)
        message = f"Apariția {label} a fost scoasă din grup."
        if not group_survived:
            message += " Grupul a dispărut: rămăsese cu o singură apariție."
        if not edited.groups:
            message += (
                " Nu mai există grupuri; separările nu se pot confirma "
                "fără cel puțin un grup."
            )
        for item in edited.ungrouped:
            if item.occurrence_iri == member.occurrence_iri:
                message += " Apariția apare acum la „Apariții negrupate”."
                break
        message += self._pending_separations_text(edited)
        self._set_status(message, STATUS_SUCCESS)

    def _pending_separations_text(self, proposals: ClipMatchProposals) -> str:
        return (
            f" Separări în așteptare: {len(proposals.separations)} "
            "(se scriu la confirmare)."
        )

    def _move_selected_member(self) -> None:
        """Mută apariția aleasă în alt grup, ales dintr-o listă."""
        if self.busy or self.clip_proposals is None:
            return

        member = self._selected_member()
        if member is None:
            self._set_status("Alege o singură apariție din listă.", STATUS_WARNING)
            return

        row = self.clip_groups.selection()[0]
        group_row, position = row.split(":", 1)
        before = self.clip_proposals

        candidates = self._group_choices(group_row)
        if not candidates:
            self._set_status(
                "Nu există alt grup în care să fie mutată apariția.",
                STATUS_WARNING,
            )
            return

        label = occurrence_label(self.clip_context, member)

        def move_to(index: int) -> ClipMatchProposals:
            return move_member(before, int(group_row), int(position), index)

        choices, results, reasons = self._allowed_choices(candidates, move_to)
        if not choices:
            self._set_status(
                f"Apariția {label} nu poate fi mutată în niciun alt grup. "
                + " ".join(reasons),
                STATUS_WARNING,
            )
            return

        target_row = ask_target_group(
            self,
            "Mută în alt grup",
            f"Alege grupul în care se mută apariția {label}.",
            choices,
            "Mută",
        )
        if target_row is None:
            return

        edited = results[target_row]
        target_index = group_index_of(edited, member)
        self._edit_clip_proposals(edited, str(target_index))

        message = f"Apariția {label} a fost mutată în grupul {target_index + 1}."
        if len(edited.groups) < len(before.groups):
            message += (
                " Grupul de unde a plecat a dispărut; "
                "numerotarea grupurilor s-a schimbat."
            )
        message += self._pending_separations_text(edited)
        self._set_status(message, STATUS_SUCCESS)

    def _merge_selected_group(self) -> None:
        """Unește grupul ales cu un alt grup, ales dintr-o listă."""
        if self.busy or self.clip_proposals is None:
            return

        group_index = self._selected_group_index()
        if group_index is None:
            self._set_status("Alege un singur grup din listă.", STATUS_WARNING)
            return

        before = self.clip_proposals
        candidates = self._group_choices(str(group_index))
        if not candidates:
            self._set_status("Nu există alt grup cu care să fie unit.", STATUS_WARNING)
            return

        def merge_with(index: int) -> ClipMatchProposals:
            return merge_groups(before, group_index, index)

        choices, results, reasons = self._allowed_choices(candidates, merge_with)
        if not choices:
            self._set_status(
                f"Grupul {group_index + 1} nu poate fi unit cu niciun alt grup. "
                + " ".join(reasons),
                STATUS_WARNING,
            )
            return

        target_row = ask_target_group(
            self,
            "Unește grupurile",
            f"Alege grupul cu care se unește Grup {group_index + 1}.",
            choices,
            "Unește",
        )
        if target_row is None:
            return

        target_index = int(target_row)
        edited = results[target_row]

        kept_member = before.groups[group_index].members[0]
        kept_index = group_index_of(edited, kept_member)
        self._edit_clip_proposals(edited, str(kept_index))

        message = (
            f"Grupurile {group_index + 1} și {target_index + 1} au fost unite "
            f"în grupul {kept_index + 1}. Numerotarea grupurilor s-a schimbat."
        )
        message += self._pending_separations_text(edited)
        self._set_status(message, STATUS_SUCCESS)

    def _add_selected_ungrouped(self) -> None:
        """Adaugă apariția negrupată aleasă unui grup, ales dintr-o listă."""
        if self.busy or self.clip_proposals is None:
            return

        member = self._selected_ungrouped_member()
        if member is None:
            self._set_status(
                "Alege o singură apariție negrupată din listă.",
                STATUS_WARNING,
            )
            return

        before = self.clip_proposals
        candidates = self._group_choices()
        if not candidates:
            self._set_status(
                "Nu există niciun grup în care să fie adăugată apariția.",
                STATUS_WARNING,
            )
            return

        label = occurrence_label(self.clip_context, member)

        def add_to(index: int) -> ClipMatchProposals:
            return add_member(before, member, index)

        choices, results, reasons = self._allowed_choices(candidates, add_to)
        if not choices:
            self._set_status(
                f"Apariția {label} nu poate fi adăugată în niciun grup. "
                + " ".join(reasons),
                STATUS_WARNING,
            )
            return

        target_row = ask_target_group(
            self,
            "Adaugă în grup",
            f"Alege grupul în care se adaugă apariția {label}.",
            choices,
            "Adaugă",
        )
        if target_row is None:
            return

        target_index = int(target_row)
        edited = results[target_row]

        self._edit_clip_proposals(edited, str(target_index))

        message = f"Apariția {label} a fost adăugată în grupul {target_index + 1}."
        message += self._pending_separations_text(edited)
        self._set_status(message, STATUS_SUCCESS)

    def _group_selected_ungrouped(self) -> None:
        """Face un grup nou din aparițiile negrupate alese."""
        if self.busy or self.clip_proposals is None:
            return

        members = self._selected_ungrouped_members()
        if len(members) < 2:
            self._set_status(
                "Alege cel puțin două apariții negrupate din listă.",
                STATUS_WARNING,
            )
            return

        try:
            edited = create_group(self.clip_proposals, members)
        except ValueError as exc:
            self._set_status(str(exc), STATUS_WARNING)
            return

        new_index = len(edited.groups) - 1
        self._edit_clip_proposals(edited, str(new_index))

        message = (
            f"Grup nou din {len(members)} apariții: grupul {new_index + 1}."
        )
        message += self._pending_separations_text(edited)
        self._set_status(message, STATUS_SUCCESS)

    def _clear_clip_picture(self) -> None:
        self.clip_photo = None
        self.clip_picture.configure(
            image="",
            text="Alege o apariție din listă pentru a vedea cadrul.",
        )

    def _put_clip_image(self, image, missing_text: str) -> None:
        self.clip_photo = None
        if image is None:
            self.clip_picture.configure(image="", text=missing_text)
            return

        self.clip_photo = ImageTk.PhotoImage(image, master=self)
        self.clip_picture.configure(image=self.clip_photo, text="")

    def _show_clip_picture(self, frame: ReviewFrame | None) -> None:
        preview = None
        if frame is not None:
            preview = frame_preview(frame.image_path, CLIP_PICTURE_SIZE)
        self._put_clip_image(preview, "Imagine indisponibilă.")

    def _show_clip_strip(self, group: MatchGroup) -> None:
        """Toate aparițiile grupului într-o imagine, în ordinea cadrelor."""
        frames = self.review.frames if self.review is not None else ()

        items = []
        for _, member in ordered_members(group, self.clip_context):
            number = frame_number(self.clip_context, member.frame_id)
            if number is None:
                label = "cadru necunoscut"
            else:
                label = f"cadrul {number}"

            frame = find_review_frame(frames, member.frame_id)
            path = frame.image_path if frame is not None else None
            items.append((label, path))

        strip = frames_strip(items, CLIP_PICTURE_SIZE)
        self._put_clip_image(strip, "Imaginile grupului nu sunt disponibile.")

    def _member_text(
        self,
        member: MatchOccurrence,
        frame: ReviewFrame | None,
    ) -> str:
        label = occurrence_label(self.clip_context, member)
        lines = [f"Apariția selectată · {label}"]

        if frame is None:
            lines.append("Cadrul nu este disponibil în revizie.")
            return "\n".join(lines)

        if frame.image_path is not None:
            lines.append(f"Imagine: {frame.image_path.name}")

        entity = entity_for_occurrence(frame, member)
        if entity is None:
            lines.append("Apariția nu a fost găsită în observația cadrului.")
        else:
            lines.append(entity_text(entity))
        return "\n".join(lines)

    def _show_clip_check(self, check) -> None:
        """Afișează rezultatul verificării în locul textului grupului."""
        proposals = self.clip_proposals
        context = self.clip_context

        if proposals is None or context is None:
            return

        try:
            text = format_clip_check(
                check,
                proposals,
                context,
                self._selected_group_rows(),
                CHECK_LABELS[check.status],
            )
        except Exception as exc:
            # Afișarea detaliilor nu trebuie să blocheze restul fluxului.
            text = f"Detaliile verificării nu au putut fi afișate: {exc}"

        self._set_clip_text(text)

    def _show_clip_groups(
            self,
            proposals: ClipMatchProposals,
            context: SessionContext,
    ) -> str:
        self._clear_clip_groups()
        self.clip_proposals = proposals
        self.clip_context = context
        self._fill_clip_groups(proposals, context)

        self.tabs.tab(self.clip_tab, state="normal")
        self.tabs.select(self.clip_tab)
        self._set_clip_check_buttons(bool(proposals.groups))

        if not proposals.groups:
            return (
                "Niciun grup nu trece pragurile "
                f"(scor ≥ {CLIP_MINIMUM_SCORE}, acoperire ≥ {CLIP_MINIMUM_COVERAGE})."
            )
        return f"Grupuri propuse pentru clip · {len(proposals.groups)}."


    def _verify_selected_clip_groups(self, *, confirm: bool = False) -> None:
        if self.busy:
            self._set_status(BUSY_MESSAGE, STATUS_WARNING)
            return

        if (
                self.clip_proposals is None
                or self.review is None
                or self.get_population_state is None
        ) or (confirm and self.on_clip_match_confirmation is None):
            return

        proposals = self.clip_proposals
        selection = self._selected_group_rows()
        if not selection:
            self._set_status("Alege cel puțin un grup din listă.", STATUS_WARNING)
            return

        selected = []
        for row in selection:
            selected.append(proposals.groups[int(row)])
        groups = tuple(selected)

        actor = justification = ""
        if confirm:
            answer = self._ask_author_and_reason(
                "Confirmă grupurile",
                "Autorul deciziilor",
                f"Justificarea pentru cele {len(groups)} grupuri selectate",
            )
            if answer is None:
                return
            actor, justification = answer

        try:
            snapshot, population = self._clip_sources()
        except Exception as exc:
            self._set_status(str(exc), STATUS_ERROR)
            return

        ontology_source = self.review.ontology_source
        self.stop.clear()
        self.generating = True
        self._refresh_action_buttons()
        self.tabs.tab(self.review_tab, state="disabled")
        self._set_clip_check_buttons(False)
        self.clip_groups.configure(selectmode="none")
        self.status.set("Se verifică împreună grupurile selectate.")

        def run():
            inputs = {
                "context": snapshot,
                "population": population,
                "ontology_source": ontology_source,
                "cache": self.reasoning_cache,
            }
            try:
                if confirm:
                    prepared = prepare_clip_match_confirmation(
                        proposals,
                        groups,
                        decided_by=actor,
                        justification=justification,
                        **inputs,
                    )
                    event = ("clip_confirmation_ready", prepared)
                else:
                    check = check_selected_match_groups(
                        proposals, groups, **inputs,
                    )
                    event = ("clip_selection_done", check)
            except Exception as exc:
                event = ("clip_selection_error", str(exc))

            self.events.put(event)

        Thread(target=run, daemon=True).start()
        self.poll_id = self.after(80, self._poll)

    def _finish_clip_confirmation(
            self,
            prepared: PreparedClipMatchConfirmation,
    ) -> tuple[str, str | None]:
        if prepared.check.status != "compatible":
            self._show_clip_check(prepared.check)
            message = f"Confirmare blocată · {CHECK_LABELS[prepared.check.status]}."
            return message, STATUS_WARNING

        if prepared.pair_count + prepared.separation_count > 0:
            selected_count = len(self._selected_group_rows())
            unselected_count = len(self.clip_proposals.groups) - selected_count
            summary = confirmation_text(
                prepared.pair_count,
                prepared.separation_count,
                unselected_count,
                len(self.clip_proposals.ungrouped),
            )
            if not messagebox.askyesno(
                    "Confirmă grupurile", summary, parent=self,
            ):
                message = "Confirmare anulată · nu s-a înregistrat nimic."
                return message, STATUS_WARNING

        try:
            if self.on_clip_match_confirmation is None:
                raise ValueError("Contextul activ nu este disponibil.")
            decisions = self.on_clip_match_confirmation(prepared)
        except Exception as exc:
            message = f"Deciziile nu au fost înregistrate. {exc}"
            return message, STATUS_ERROR

        if not decisions:
            return "Grupurile selectate erau deja confirmate.", None

        # Deciziile schimbă sesiunea, deci propunerile curente nu mai sunt valabile.
        self._discard_clip_proposals()
        message = (
            f"Decizii înregistrate în contextul sesiunii · {len(decisions)}. "
            "Regenerează propunerile."
        )
        return message, STATUS_SUCCESS


    def _poll(self) -> None:
        self.poll_id = None

        try:
            kind, payload = self.events.get_nowait()
        except Empty:
            self.poll_id = self.after(80, self._poll)
            return

        if kind == "ontology_result":
            self._finish_ontology_check(*payload)
            return

        if kind in {"clip_groups_done", "clip_groups_error"}:
            self.generating = False
            self.tabs.tab(self.review_tab, state="normal")
            self._refresh_action_buttons()

            level = None
            if kind == "clip_groups_error":
                message = f"Grupurile nu au putut fi calculate. {payload}"
                level = STATUS_ERROR
            else:
                message = self._show_clip_groups(*payload)

            self._set_status(message, level)
            return

        if kind in {
            "clip_selection_done",
            "clip_selection_error",
            "clip_confirmation_ready",
        }:
            self.generating = False
            self.tabs.tab(self.review_tab, state="normal")
            self.clip_groups.configure(selectmode="extended")
            self._set_clip_check_buttons(True)
            self._refresh_action_buttons()

            level = None
            if kind == "clip_selection_error":
                message = f"Selecția nu a putut fi verificată. {payload}"
                level = STATUS_ERROR
            elif kind == "clip_selection_done":
                message = f"Selecție verificată · {CHECK_LABELS[payload.status]}."
                self._show_clip_check(payload)
            else:
                message, level = self._finish_clip_confirmation(payload)

            self._set_status(message, level)
            return

        if kind == "progress":
            self.status.set(payload)

        elif kind == "batch":
            frames, _report, ontology_source, engine = payload

            entries = []
            for frame in frames:
                entries.append(
                    PopulatedFrame.from_candidate(frame, ontology_source)
                )

            # În sesiunea aplicației, cadrele noi se adaugă la revizie.
            replaces_review = (
                    self.received == 0 and self.on_population_report is None
            )
            if self.review is None or replaces_review:
                self._open_review(entries, ontology_source, engine)
            else:
                self.review.add_frames(entries)

            self._record_report(ontology_source, entries)
            self._refresh_action_buttons()
            self.review.set_automatic_pending(
                frame.analysis_id for frame in frames
            )
            self.received += len(frames)
            self.status.set(
                f"{self.received} grafuri generate. "
                "Verificarea logică rulează în fundal."
                + self._context_status()
            )


        elif kind == "reasoning_started":
            analysis_id, index, total, engine = payload

            if self.review is not None:
                self.review.set_automatic_running(analysis_id)

            self.status.set(
                f"Se verifică logic graful {index}/{total} "
                f"cu {engine}…" + self._context_status()
            )

        elif kind == "reasoning_result":
            if self.review is not None:
                self.review.accept_automatic_result(*payload)


        elif kind in {"done", "error"}:

            self.generating = False

            if self.review is not None:
                self.review.finish_automatic_checks()

            self._refresh_action_buttons()

            # Fila de grupuri redevine utilizabilă abia după ce popularea
            # și verificările din fundal s-au încheiat.
            if self.review is not None:
                self.tabs.tab(self.clip_tab, state="normal")

            if kind == "error":

                message = f"Generare oprită după {self.received} grafuri. {payload}"

            else:

                message = (

                    f"Procesare încheiată. {self.received} grafuri generate. "

                    "Consultă rezultatele verificării în revizie."

                )

            self.status.set(message + self._context_status())

            return

        self.poll_id = self.after(80, self._poll)

    def close(self) -> None:
        if not self.winfo_exists():
            return

        self.stop.set()

        if self.busy:
            self.status.set(
                "Oprire solicitată. Așteaptă finalizarea operației "
                "curente, apoi închide din nou fereastra."
            )
            return

        if self.context_errors:
            if not messagebox.askyesno(
                    "Rezultate neintegrate",
                    "Unele rezultate nu au fost înregistrate în context. "
                    "Le poți salva din revizie înainte de închidere.\n\n"
                    "Închizi fereastra?",
                    parent=self,
            ):
                return

        if self.poll_id is not None:
            self.after_cancel(self.poll_id)
            self.poll_id = None

        self.winfo_toplevel().destroy()


def main() -> None:
    load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
    root = tk.Tk()
    root.title("Populare și revizie ontologică")
    root.geometry("1000x650")
    root.minsize(700, 420)
    window = OntologyWindow(root)
    window.pack(fill="both", expand=True)
    root.protocol("WM_DELETE_WINDOW", window.close)
    root.mainloop()


if __name__ == "__main__":
    main()
