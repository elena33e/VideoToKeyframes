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
)
from ontology_population.session import iter_population_reports
from ontology.reader import OntologySource
from ontology.loader import load_ontology_source
from reasoning.service import ENGINES
from reasoning.cache import ReasoningCache
from session_context.graph import snapshot_session_context
from session_context.models import SessionContext
from collections.abc import Callable
from copy import deepcopy

PROVIDERS = {
    "openai": ("OPENAI", DEFAULT_OPENAI_MODEL, OpenAIClient),
    "claude": ("ANTHROPIC", DEFAULT_CLAUDE_MODEL, ClaudeClient),
}


class OntologyWindow(ttk.Frame):
    def __init__(
            self,
            parent: tk.Misc,
            *,
            session_data: dict[str, Any] | None = None,
            session_context: SessionContext | None = None,
            get_session_context: Callable[
                                     [], SessionContext
                                 ] | None = None,
            on_population_report: Callable[
                                      [dict[str, Any], OntologySource], SessionContext
                                  ] | None = None,

    ) -> None:
        super().__init__(parent, padding=12)
        self.session_data = session_data
        self.poll_id: str | None = None
        self.session_path = tk.StringVar(master=self)
        self.ontology_path = tk.StringVar(master=self)
        self.provider = tk.StringVar(master=self, value="openai")
        self.model = tk.StringVar(master=self)
        self.batch_size = tk.StringVar(master=self, value=str(MAX_BATCH_SIZE))
        self.reasoner = tk.StringVar(master=self, value="hermit")
        self.status = tk.StringVar(master=self, value="Alege un export de sesiune.")
        self.events = Queue()
        self.stop = Event()
        self.review: OntologyReview | None = None
        self.received_groups = 0
        self.received = 0
        self.session_context = session_context
        self.get_session_context = get_session_context
        self.on_population_report = on_population_report
        self.generating = False
        self.context_errors: list[str] = []
        self.reasoning_cache = ReasoningCache()

        self.tabs = ttk.Notebook(self)
        self.tabs.pack(fill="both", expand=True)
        form = ttk.Frame(self.tabs, padding=12)
        form.columnconfigure(1, weight=1)
        self.review_tab = ttk.Frame(self.tabs)
        self.tabs.add(form, text="Populare")
        self.tabs.add(self.review_tab, text="Revizie", state="disabled")

        if session_data is None:
            self._file_field(form, 0, "Exportul sesiunii", self.session_path, "*.jsonld")
        else:
            ttk.Label(form, text="Sesiunea curentă").grid(
                row=0, column=0, sticky="w", pady=5
            )
            self.ontology_path.set(session_data.get("ontology_path") or "")
            self.status.set("Alege setările și pornește popularea.")

        self._file_field(
            form, 1, "Ontologie (implicit din sesiune)",
            self.ontology_path, "*.rdf *.owl *.ttl *.nt",
        )

        ttk.Label(form, text="Furnizor").grid(row=2, column=0, sticky="w", pady=5)
        provider_box = ttk.Combobox(
            form, textvariable=self.provider, values=tuple(PROVIDERS), state="readonly"
        )
        provider_box.grid(row=2, column=1, sticky="w", padx=8)
        provider_box.bind("<<ComboboxSelected>>", self._set_default_model)

        ttk.Label(form, text="Model").grid(row=3, column=0, sticky="w", pady=5)
        ttk.Entry(form, textvariable=self.model).grid(row=3, column=1, sticky="ew", padx=8)

        ttk.Label(form, text="Cadre per apel").grid(row=4, column=0, sticky="w", pady=5)
        ttk.Combobox(
            form, textvariable=self.batch_size, state="readonly",
            values=tuple(range(1, MAX_BATCH_SIZE + 1)), width=5,
        ).grid(row=4, column=1, sticky="w", padx=8)

        ttk.Label(form, text="Motor de verificare logică").grid(
            row=5, column=0, sticky="w", pady=5
        )
        ttk.Combobox(
            form, textvariable=self.reasoner, values=ENGINES,
            state="readonly", width=12,
        ).grid(row=5, column=1, sticky="w", padx=8)

        self.generate_button = ttk.Button(
            form, text="Generează pentru cadrele selectate", command=self._start
        )
        self.generate_button.grid(row=6, column=1, sticky="e", pady=12)
        ttk.Label(self, textvariable=self.status, wraplength=800).pack(
            anchor="w", fill="x", pady=(8, 0)
        )
        self._set_default_model()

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
        return self.generating or (
            self.review is not None and self.review.reasoning_busy
        )

    def _start(self) -> None:
        if self.busy:
            self.status.set("Așteaptă finalizarea procesării curente.")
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
        self.received = 0
        self.received_groups = 0
        self.generating = True
        self.generate_button.configure(state="disabled")
        self.status.set("Se generează grafurile candidate…")
        Thread(
            target=self._generate, args=args,
            kwargs={"engine": engine}, daemon=True,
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
    ) -> None:
        try:
            session = (
                json.loads(source.read_text(encoding="utf-8-sig"))
                if isinstance(source, Path) else source
            )
            session_ontology = session.get("ontology_path")
            ontology_name = ontology_name or session_ontology
            if not ontology_name:
                raise ValueError("Alege fișierul ontologiei.")

            ontology_path = Path(ontology_name)
            rdf_format = None
            if session_ontology and ontology_path == Path(session_ontology):
                settings = session.get("interpretation_settings", {})
                rdf_format = settings.get("rdf_format")
            rdf_format = rdf_format or guess_format(ontology_path.name)
            if rdf_format is None:
                raise ValueError("Alege o ontologie RDF/XML, Turtle sau N-Triples.")

            ontology_source = load_ontology_source(ontology_path, rdf_format=rdf_format)

            prefix, _, client_type = PROVIDERS[provider]
            client = client_type(api_key=os.getenv(f"{prefix}_API_KEY", ""), model=model)
            review_ontology = prepare_review_ontology(ontology_source)
            reports = iter_population_reports(
                session, ontology_source=ontology_source,
                client=client, provider=provider, requested_model=model,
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
            self.events.put(("done", None))


    def _record_report(
        self,
        report: dict[str, Any],
        ontology_source: OntologySource,
    ) -> None:
        if self.on_population_report is None:
            return

        try:
            self.session_context = self.on_population_report(
                report, ontology_source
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

    def _poll(self) -> None:
        self.poll_id = None

        try:
            kind, payload = self.events.get_nowait()
        except Empty:
            self.poll_id = self.after(80, self._poll)
            return

        if kind == "progress":
            self.status.set(payload)

        elif kind == "batch":
            frames, report, ontology_source, engine = payload
            self._record_report(report, ontology_source)

            if self.received == 0 or self.review is None:
                if self.review is not None:
                    self.review.destroy()

                self.review = OntologyReview(
                    self.review_tab,
                    frames,
                    ontology_source=ontology_source,
                    reasoning_cache=self.reasoning_cache,
                )
                self.review.reasoner.set(engine)
                self.review.pack(fill="both", expand=True)
                self.tabs.tab(self.review_tab, state="normal")
                self.tabs.select(self.review_tab)
            else:
                self.review.add_frames(frames)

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

        elif kind in {"done", "error"}:
            self.generating = False
            self.generate_button.configure(state="normal")

            if self.review is not None:
                self.review.finish_automatic_checks()

            if kind == "error":
                message = (
                    f"Generare oprită după {self.received} grafuri. {payload}"
                )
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
