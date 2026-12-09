"""Fereastra independentă pentru populare și revizie."""

import json
import os
import tkinter as tk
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
from rdflib.util import guess_format

from gui.ontology.review import OntologyReview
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
from ontology_population.session import iter_population_reports
from ontology_population.revision import GraphRevision
from ontology.reader import OntologySource
from ontology.loader import load_ontology_source
from reasoning.cache import ReasoningCache
from session_context.identity.resolution.reasoning import (
    ClipMatchProposals,
    propose_clip_match_groups,
    verify_identity_selection,
    verify_selected_match_groups,
)
from session_context.graph import snapshot_session_context
from session_context.models import SessionContext
from collections.abc import Callable
from copy import deepcopy
from tkinter.scrolledtext import ScrolledText
from ontology_population.state import PopulationState
from reasoning.service import ENGINES, reasoning_state
from workflow.identity import analyze_frame_identity
from gui.ontology.identity_result import (
    CHECK_LABELS,
    format_identity_result,
    identity_candidate_rows,
)
from session_context.identity.resolution.reasoning import (
    ClipMatchProposals,
    propose_clip_match_groups,
    verify_identity_selection,
)
from gui.ontology.clip_match_result import (
    clip_group_rows,
    format_clip_check,
    format_clip_group,
)
from rdflib import URIRef
from session_context.identity.resolution.confirmation import (
    PreparedClipMatchConfirmation,
    PreparedIdentityConfirmation,
    prepare_clip_match_confirmation,
    prepare_identity_confirmation,
)

CLIP_MINIMUM_SCORE = 0.70
CLIP_MINIMUM_COVERAGE = 0.50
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
        lines.extend([
            "",
            "Rezultat reutilizat din cache pentru aceleași date.",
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
                                      [
                                          dict[str, Any],
                                          OntologySource,
                                          list[ReviewFrame],
                                          dict[str, GraphRevision],
                                      ],
                                      SessionContext,
                                  ] | None = None,
            get_population_state: Callable[[], PopulationState | None] | None = None,
            on_identity_confirmation: Callable[
                                          [PreparedIdentityConfirmation], tuple[URIRef, ...]
                                      ] | None = None,
            on_clip_match_confirmation: Callable[
                                            [PreparedClipMatchConfirmation], tuple[URIRef, ...]
                                        ] | None = None,


    ) -> None:
        super().__init__(parent, padding=12)
        self.session_data = session_data
        self.verified_ontology = verified_ontology
        self.poll_id: str | None = None
        self.session_path = tk.StringVar(master=self)
        self.ontology_path = tk.StringVar(master=self)
        self.provider = tk.StringVar(master=self, value="openai")
        self.model = tk.StringVar(master=self)
        self.batch_size = tk.StringVar(master=self, value=str(MAX_BATCH_SIZE))
        self.reasoner = tk.StringVar(master=self, value=engine)
        self.status = tk.StringVar(master=self, value="Alege ontologia și motorul de verificare.")
        self.events = Queue()
        self.stop = Event()
        self.review: OntologyReview | None = None
        self.received_groups = 0
        self.received = 0
        self.session_context = session_context
        self.get_session_context = get_session_context
        self.on_population_report = on_population_report
        self.get_population_state = get_population_state
        self.on_identity_confirmation = on_identity_confirmation
        self.on_clip_match_confirmation = on_clip_match_confirmation
        self.identity_result = None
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
        self.identity_tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(
            self.identity_tab,
            text="Identitate între cadre",
            state="disabled",
        )
        self.identity_candidates = ttk.Treeview(
            self.identity_tab,
            columns=("target", "reference"),
            show="headings",
            selectmode="extended",
            height=5,
        )
        self.identity_candidates.heading("target", text="Apariție analizată")
        self.identity_candidates.heading("reference", text="Candidat de referință")
        self.identity_candidates.pack(fill="x", pady=(0, 6))
        self.identity_candidates.bind(
            "<<TreeviewSelect>>", self._identity_selection_changed,
        )

        actions = ttk.Frame(self.identity_tab)
        actions.pack(fill="x", pady=(0, 8))

        self.check_identity_selection_button = ttk.Button(
            actions,
            text="Verifică selecția",
            command=self._verify_selected_identities,
            state="disabled",
        )
        self.check_identity_selection_button.pack(side="left")

        self.confirm_identity_selection_button = ttk.Button(
            actions,
            text="Confirmă selecția",
            command=lambda: self._verify_selected_identities(confirm=True),
            state="disabled",
        )
        self.confirm_identity_selection_button.pack(side="right")
        self.identity_text = ScrolledText(
            self.identity_tab,
            wrap="word",
            state="disabled",
        )
        self.identity_text.pack(fill="both", expand=True)

        self.clip_tab = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(
            self.clip_tab,
            text="Grupuri pe clip",
            state="disabled",
        )
        clip_actions = ttk.Frame(self.clip_tab)
        clip_actions.pack(fill="x", pady=(0, 8))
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
        self.confirm_clip_selection_button = ttk.Button(
            clip_actions,
            text="Confirmă selecția",
            command=lambda: self._verify_selected_clip_groups(confirm=True),
            state="disabled",
        )
        self.confirm_clip_selection_button.pack(side="right")
        self.clip_groups = ttk.Treeview(
            self.clip_tab,
            columns=("members", "score", "coverage"),
            show="headings",
            selectmode="extended",
            height=6,
        )
        self.clip_groups.heading("members", text="Apariții")
        self.clip_groups.heading("score", text="Scor minim")
        self.clip_groups.heading("coverage", text="Acoperire minimă")
        self.clip_groups.column("members", width=620)
        self.clip_groups.column("score", width=90, anchor="center")
        self.clip_groups.column("coverage", width=120, anchor="center")
        self.clip_groups.pack(fill="x", pady=(0, 6))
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
        self.tabs.hide(self.identity_tab)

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


        self.generate_button = ttk.Button(
            form,
            text="Generează pentru cadrele selectate",
            command=self._start,
        )
        self.generate_button.grid(
            row=6,
            column=1,
            sticky="e",
            pady=12,
        )
        ttk.Label(self, textvariable=self.status, wraplength=800).pack(
            anchor="w", fill="x", pady=(8, 0)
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

    def _build_ontology_tab(self) -> None:
        panel = self.ontology_tab
        panel.columnconfigure(1, weight=1)
        panel.rowconfigure(4, weight=1)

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

        self.ontology_check_status = ttk.Label(
            panel,
            text=self._ontology_summary_text,
            wraplength=850,
        )
        self.ontology_check_status.grid(
            row=3,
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
            row=4,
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

    def _can_populate(self) -> bool:
        if self.session_data is None:
            return bool(self.session_path.get().strip())

        return any(
            frame.get("selected")
            and frame.get("description_status") == "completed"
            and frame.get("observation") is not None
            for frame in self.session_data.get("frames", [])
        )

    def _refresh_action_buttons(self, *_args) -> None:
        idle = not self.busy
        state = "normal" if idle else "disabled"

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
            self.status.set(
                "Așteaptă finalizarea procesării curente."
            )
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
            self.status.set(
                "Așteaptă finalizarea procesării curente."
            )
            return

        if not self._can_populate():
            self.status.set(
                "Popularea necesită o sesiune cu observații selectate."
            )
            return

        source = self.session_data
        if source is None:
            session_path = self.session_path.get().strip()
            if not session_path:
                self.status.set("Alege exportul sesiunii.")
                return
            source = Path(session_path)

        model = self.model.get().strip()
        if not model:
            self.status.set("Completează modelul.")
            return

        engine = self.reasoner.get()
        if engine not in ENGINES:
            self.status.set("Alege motorul de verificare logică.")
            return

        try:
            current_context = (
                self.get_session_context()
                if self.get_session_context is not None
                else self.session_context
            )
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
        self.identity_result = None
        self._clear_clip_groups()
        self.received = 0
        self.received_groups = 0
        self.generating = True
        self._refresh_action_buttons()
        self.status.set("Se generează grafurile candidate…")
        Thread(
            daemon=True,
            target=self._generate, args=args,
            kwargs={
                "engine": engine,
                "analyze_identity": False,
            },
        ).start()
        self.poll_id = self.after(80, self._poll)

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
            analyze_identity: bool = False
    ) -> None:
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
            )

            while not self.stop.is_set():
                report = next(reports, None)
                if report is None:
                    break

                frames = build_review_frames(
                    session, report, review_ontology=review_ontology
                )
                # Interfața primește grafurile înainte de verificarea logică.
                self.events.put((
                    "batch",
                    (frames, report, ontology_source, engine),
                ))

                for index, frame in enumerate(frames, start=1):
                    if self.stop.is_set():
                        break

                    self.events.put((
                        "reasoning_started",
                        (frame.analysis_id, index, len(frames), engine),
                    ))
                    try:
                        check = self.reasoning_cache.verify(
                            ontology_source,
                            frame.graph,
                            engine=engine,
                        )
                    except Exception as exc:
                        result = (frame.analysis_id, None, str(exc))
                    else:
                        result = (frame.analysis_id, check, None)

                    # Raportul publicat nu este modificat de lucrător.
                    self.events.put(("reasoning_result", result))

        except Exception as exc:
            self.events.put(("error", str(exc)))
        else:
            identity_inputs = (
                (ontology_source, client, provider, model, engine)
                if analyze_identity
                else None
            )
            self.events.put(("done", identity_inputs))

    def _record_report(
            self,
            report: dict[str, Any],
            ontology_source: OntologySource,
            frames: list[ReviewFrame],
            revisions: dict[str, GraphRevision],
    ) -> None:
        if self.on_population_report is None:
            return

        try:
            self.session_context = self.on_population_report(
                report,
                ontology_source,
                frames,
                revisions,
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

    def _start_identity_analysis(self, ontology_source, client, provider, model, engine):
        review = self.review
        context = self.session_context

        if (
                self.stop.is_set()
                or self.context_errors
                or self.get_population_state is None
                or context is None
                or review is None
                or len(review.frames) != 2
        ):
            return False

        population = self.get_population_state()
        if population is None:
            return False

        for frame in review.frames:
            revision = review.revisions[frame.analysis_id]
            if reasoning_state(
                    frame.reasoning,
                    revision.graph,
                    source=ontology_source,
                    candidate_sha256=revision.sha256,
            ) != "consistent":
                return False

        compared_ids = {frame.frame_id for frame in review.frames}
        reference_id, target_id = (
            frame_id for frame_id in context.frame_iris
            if frame_id in compared_ids
        )
        snapshot = snapshot_session_context(context)
        review.finish_automatic_checks()
        self.status.set("Se generează și se verifică propunerile de identitate.")

        def run():
            try:
                result = analyze_frame_identity(
                    context=snapshot,
                    population=population,
                    ontology_source=ontology_source,
                    reference_frame_id=reference_id,
                    target_frame_id=target_id,
                    client=client,
                    provider=provider,
                    requested_model=model,
                    cache=self.reasoning_cache,
                    max_characters=100_000,
                    engine=engine,
                )
            except Exception as exc:
                self.events.put(("identity_error", str(exc)))
            else:
                self.events.put(("identity_done", result))

        Thread(target=run, daemon=True).start()
        return True

    def _identity_selection_changed(self, _event=None) -> None:
        if not self.busy and self.identity_result is not None:
            self.status.set("Verifică împreună ipotezele selectate.")

    def _verify_selected_identities(self, *, confirm: bool = False) -> None:
        if (
                self.busy
                or self.identity_result is None
                or self.review is None
                or self.get_population_state is None
        ) or (confirm and self.on_identity_confirmation is None):
            return

        result = self.identity_result
        selection = self.identity_candidates.selection()
        if not selection:
            self.status.set("Alege cel puțin o ipoteză din listă.")
            return

        pairs = tuple(result.candidates[int(row)].occurrences for row in selection)
        actor = justification = ""
        if confirm:
            actor = simpledialog.askstring(
                "Confirmă selecția", "Autorul deciziilor", parent=self,
            )
            if actor is None:
                return

            justification = simpledialog.askstring(
                "Confirmă selecția",
                f"Justificarea pentru cele {len(pairs)} ipoteze selectate",
                parent=self,
            )
            if justification is None:
                return

            if not actor.strip() or not justification.strip():
                self.status.set("Completează autorul și justificarea deciziei.")
                return
        try:
            context = (
                self.get_session_context()
                if self.get_session_context is not None
                else self.session_context
            )
            population = self.get_population_state()
            if context is None or population is None:
                raise ValueError("Contextul sau grafurile populate nu mai sunt disponibile.")
            snapshot = snapshot_session_context(context)
        except Exception as exc:
            self.status.set(str(exc))
            return

        ontology_source = self.review.ontology_source
        self.stop.clear()
        self.generating = True
        self._refresh_action_buttons()
        self.tabs.tab(self.review_tab, state="disabled")
        self.check_identity_selection_button.configure(state="disabled")
        self.confirm_identity_selection_button.configure(state="disabled")
        self.identity_candidates.configure(selectmode="none")
        self.status.set("Se verifică împreună ipotezele selectate.")

        def run():
            inputs = {
                "context": snapshot,
                "population": population,
                "ontology_source": ontology_source,
                "cache": self.reasoning_cache,
            }
            try:
                if confirm:
                    prepared = prepare_identity_confirmation(
                        result,
                        pairs,
                        decided_by=actor,
                        justification=justification,
                        **inputs,
                    )
                    event = ("identity_confirmation_ready", prepared)
                else:
                    check = verify_identity_selection(result, pairs, **inputs)
                    event = ("identity_selection_done", check)
            except Exception as exc:
                event = ("identity_selection_error", str(exc))

            self.events.put(event)

        Thread(target=run, daemon=True).start()
        self.poll_id = self.after(80, self._poll)

    def _clear_clip_groups(self) -> None:
        self.clip_proposals = None
        self.clip_context = None
        for row in self.clip_groups.get_children():
            self.clip_groups.delete(row)
        self.clip_text.configure(state="normal")
        self.clip_text.delete("1.0", "end")
        self.clip_text.configure(state="disabled")
        self.check_clip_selection_button.configure(state="disabled")
        self.confirm_clip_selection_button.configure(state="disabled")
        self.clip_groups.configure(selectmode="extended")
        self.tabs.tab(self.clip_tab, state="disabled")

    def _propose_clip_groups(self) -> None:
        if (
                self.busy
                or self.review is None
                or self.get_population_state is None
        ):
            return

        try:
            context = (
                self.get_session_context()
                if self.get_session_context is not None
                else self.session_context
            )
            population = self.get_population_state()
            if context is None or population is None:
                raise ValueError(
                    "Contextul sau grafurile populate nu mai sunt disponibile."
                )
            snapshot = snapshot_session_context(context)
        except Exception as exc:
            self.status.set(str(exc))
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

    def _clip_selection_changed(self, _event=None) -> None:
        selection = self.clip_groups.selection()
        if not selection or self.clip_proposals is None:
            return

        group = self.clip_proposals.groups[int(selection[0])]
        self.clip_text.configure(state="normal")
        self.clip_text.delete("1.0", "end")
        self.clip_text.insert("1.0", format_clip_group(group, self.clip_context))
        self.clip_text.configure(state="disabled")
        self.clip_text.yview_moveto(0.0)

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
                tuple(self.clip_groups.selection()),
                CHECK_LABELS[check.status],
            )
        except Exception as exc:
            # Afișarea detaliilor nu trebuie să blocheze restul fluxului.
            text = f"Detaliile verificării nu au putut fi afișate: {exc}"

        self.clip_text.configure(state="normal")
        self.clip_text.delete("1.0", "end")
        self.clip_text.insert("1.0", text)
        self.clip_text.configure(state="disabled")
        self.clip_text.yview_moveto(0.0)


    def _show_clip_groups(
            self,
            proposals: ClipMatchProposals,
            context: SessionContext,
    ) -> str:
        self._clear_clip_groups()
        self.clip_proposals = proposals
        self.clip_context = context

        for row, values in clip_group_rows(proposals, context):
            self.clip_groups.insert("", "end", iid=row, values=values)

        self.tabs.tab(self.clip_tab, state="normal")
        self.tabs.select(self.clip_tab)

        if proposals.groups:
            self.check_clip_selection_button.configure(state="normal")
            self.confirm_clip_selection_button.configure(
                state=(
                    "normal"
                    if self.on_clip_match_confirmation is not None
                    else "disabled"
                ),
            )

        if not proposals.groups:
            return (
                "Niciun grup nu trece pragurile "
                f"(scor ≥ {CLIP_MINIMUM_SCORE}, acoperire ≥ {CLIP_MINIMUM_COVERAGE})."
            )
        return f"Grupuri propuse pentru clip · {len(proposals.groups)}."


    def _verify_selected_clip_groups(self, *, confirm: bool = False) -> None:
        if (
                self.busy
                or self.clip_proposals is None
                or self.review is None
                or self.get_population_state is None
        ) or (confirm and self.on_clip_match_confirmation is None):
            return

        proposals = self.clip_proposals
        selection = self.clip_groups.selection()
        if not selection:
            self.status.set("Alege cel puțin un grup din listă.")
            return

        selected = []
        for row in selection:
            selected.append(proposals.groups[int(row)])
        groups = tuple(selected)

        actor = justification = ""
        if confirm:
            actor = simpledialog.askstring(
                "Confirmă grupurile", "Autorul deciziilor", parent=self,
            )
            if actor is None:
                return

            justification = simpledialog.askstring(
                "Confirmă grupurile",
                f"Justificarea pentru cele {len(groups)} grupuri selectate",
                parent=self,
            )
            if justification is None:
                return

            if not actor.strip() or not justification.strip():
                self.status.set("Completează autorul și justificarea deciziei.")
                return

        try:
            context = (
                self.get_session_context()
                if self.get_session_context is not None
                else self.session_context
            )
            population = self.get_population_state()
            if context is None or population is None:
                raise ValueError(
                    "Contextul sau grafurile populate nu mai sunt disponibile."
                )
            snapshot = snapshot_session_context(context)
        except Exception as exc:
            self.status.set(str(exc))
            return

        ontology_source = self.review.ontology_source
        self.stop.clear()
        self.generating = True
        self._refresh_action_buttons()
        self.tabs.tab(self.review_tab, state="disabled")
        self.check_clip_selection_button.configure(state="disabled")
        self.confirm_clip_selection_button.configure(state="disabled")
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
                    check = verify_selected_match_groups(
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
    ) -> str:
        if prepared.check.status != "compatible":
            self._show_clip_check(prepared.check)
            return f"Confirmare blocată · {CHECK_LABELS[prepared.check.status]}."
        
        try:
            if self.on_clip_match_confirmation is None:
                raise ValueError("Contextul activ nu este disponibil.")
            decisions = self.on_clip_match_confirmation(prepared)
        except Exception as exc:
            return f"Deciziile nu au fost înregistrate. {exc}"

        if not decisions:
            return "Asocierile selectate erau deja înregistrate."

        # Deciziile schimbă sesiunea, deci propunerile curente nu mai sunt valabile.
        self._clear_clip_groups()
        self.tabs.tab(self.clip_tab, state="normal")
        return (
            f"Decizii înregistrate în contextul sesiunii · {len(decisions)}. "
            "Regenerează propunerile."
        )


    def _finish_identity_confirmation(self, prepared: PreparedIdentityConfirmation) -> str:
        if prepared.check.status != "compatible":
            return f"Confirmare blocată · {CHECK_LABELS[prepared.check.status]}."

        try:
            if self.on_identity_confirmation is None:
                raise ValueError("Contextul activ nu este disponibil.")
            decisions = self.on_identity_confirmation(prepared)
        except Exception as exc:
            return f"Deciziile nu au fost înregistrate. {exc}"

        if not decisions:
            return "Asocierile selectate erau deja înregistrate."

        self.identity_result = None
        self.identity_candidates.configure(selectmode="none")
        self.check_identity_selection_button.configure(state="disabled")
        self.confirm_identity_selection_button.configure(state="disabled")
        return f"Decizii înregistrate în contextul sesiunii · {len(decisions)}."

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

            if kind == "clip_groups_error":
                message = f"Grupurile nu au putut fi calculate. {payload}"
            else:
                message = self._show_clip_groups(*payload)

            self.status.set(message)
            return

        if kind in {
            "clip_selection_done",
            "clip_selection_error",
            "clip_confirmation_ready",
        }:
            self.generating = False
            self.tabs.tab(self.review_tab, state="normal")
            self.clip_groups.configure(selectmode="extended")
            self.check_clip_selection_button.configure(state="normal")
            self.confirm_clip_selection_button.configure(
                state=(
                    "normal"
                    if self.on_clip_match_confirmation is not None
                    else "disabled"
                ),
            )
            self._refresh_action_buttons()

            if kind == "clip_selection_error":
                message = f"Selecția nu a putut fi verificată. {payload}"
            elif kind == "clip_selection_done":
                message = f"Selecție verificată · {CHECK_LABELS[payload.status]}."
                self._show_clip_check(payload)
            else:
                message = self._finish_clip_confirmation(payload)

            self.status.set(message)
            return

        if kind in {
            "identity_selection_done",
            "identity_selection_error",
            "identity_confirmation_ready",
        }:
            self.generating = False
            self.tabs.tab(self.review_tab, state="normal")
            self.identity_candidates.configure(selectmode="extended")
            self.check_identity_selection_button.configure(state="normal")
            self.confirm_identity_selection_button.configure(
                state="normal" if self.on_identity_confirmation is not None else "disabled"
            )
            self._refresh_action_buttons()

            if self.stop.is_set():
                message = "Verificarea selecției a fost oprită."
            elif kind == "identity_selection_error":
                message = f"Selecția nu a putut fi verificată. {payload}"
            elif kind == "identity_selection_done":
                message = f"Selecție verificată · {CHECK_LABELS[payload.status]}."
            else:
                message = self._finish_identity_confirmation(payload)

            self.status.set(message)
            return

        if kind == "progress":
            self.status.set(payload)

        elif kind == "batch":
            frames, report, ontology_source, engine = payload

            if self.received == 0 or self.review is None:
                if self.review is not None:
                    self.review.destroy()

                self.review = OntologyReview(
                    self.review_tab,
                    frames,
                    ontology_source=ontology_source,
                    reasoning_cache=self.reasoning_cache,
                    get_external_busy=lambda: (
                            self.generating or self.checking_ontology
                    ),
                )
                self.review.reasoner.set(engine)
                self.review.pack(fill="both", expand=True)
                self.tabs.tab(self.review_tab, state="normal")
                self.tabs.select(self.review_tab)
                self.tabs.tab(self.clip_tab, state="normal")
                self._refresh_action_buttons()
            else:
                self.review.add_frames(frames)

            self._record_report(
                report,
                ontology_source,
                frames,
                self.review.revisions,
            )
            self.review.set_automatic_pending(
                frame.analysis_id for frame in frames
            )

            self.received_groups += 1
            self.received += len(frames)
            self.status.set(
                f"{self.received} grafuri disponibile. "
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


        elif kind in {"done", "error", "identity_done", "identity_error"}:

            if kind == "done" and payload is not None:

                if self._start_identity_analysis(*payload):
                    self.poll_id = self.after(80, self._poll)

                    return

            self.generating = False

            if self.review is not None:
                self.review.finish_automatic_checks()

            self._refresh_action_buttons()

            if kind.startswith("identity_") and self.stop.is_set():

                message = "Analiza de identitate a fost oprită."

            elif kind == "identity_done":

                self.identity_result = payload
                for row in self.identity_candidates.get_children():
                    self.identity_candidates.delete(row)

                for row, values in identity_candidate_rows(payload):
                    self.identity_candidates.insert("", "end", iid=row, values=values)

                self.check_identity_selection_button.configure(
                    state="normal" if self.identity_candidates.get_children() else "disabled"
                )
                self.confirm_identity_selection_button.configure(
                    state=(
                        "normal"
                        if self.on_identity_confirmation is not None
                        and self.identity_candidates.get_children()
                        else "disabled"
                    )
                )
                self.identity_text.configure(state="normal")
                self.identity_text.delete("1.0", "end")
                self.identity_text.insert("1.0", format_identity_result(payload))
                self.identity_text.configure(state="disabled")
                self.identity_text.yview_moveto(0.0)

                self.tabs.tab(self.identity_tab, state="normal")
                self.tabs.select(self.identity_tab)

                message = (

                    f"Propuneri de identitate: {len(payload.candidates)}. "

                    f"Graful comun: {payload.baseline.status}."

                )

            elif kind == "identity_error":

                message = f"Analiza de identitate a eșuat. {payload}"

            elif kind == "error":

                message = f"Generare oprită după {self.received} grafuri. {payload}"

            else:

                message = (

                    f"Procesare încheiată. {self.received} grafuri disponibile. "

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
