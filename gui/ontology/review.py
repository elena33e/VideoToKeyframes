"""Fereastra de revizie a grafurilor candidate."""

import argparse
import tkinter as tk
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from tkinter.scrolledtext import ScrolledText
from typing import Any
from collections.abc import Sequence

from PIL import (
    Image,
    ImageOps,
    ImageTk,
    ImageDraw
)
from urllib.parse import unquote

from rdflib import (
    Graph,
    RDFS,
    URIRef,
    RDF,
    Literal
)
from ontology_population.revision import (
    GraphRevision,
    Relation,
)
from tkinter import (
    filedialog,
    messagebox,
    simpledialog,
    ttk,
)

from ontology_population.state import PopulatedFrame
from ontology_population.storage import save_review_report
from ontology_population.bindings import source_id_from_occurrence
from ontology.models import OntologyConcept
from ontology.loader import load_ontology_source
from ontology.reader import OntologySource
from reasoning import reasoning_state
from reasoning.cache import ReasoningCache
from reasoning.service import ENGINES
from ontology_population.review import (
    ReviewFrame,
    individuals_by_class,
    load_review_frames,
    search_classes,
)
from collections.abc import Callable

LEAVE_GROUP_INTRO = (
    "Apariția face parte dintr-un grup confirmat. "
    "Ca să dispară din minigraf, trebuie scoasă întâi din grup."
)


def _local_name(iri: str) -> str:
    name = iri.rsplit("#", 1)[-1].rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    return unquote(name) or iri


def _label(graph: Graph, iri: URIRef, *, schema: Graph | None = None) -> str:
    language_order = {"ro": 0, "en": 1, "": 2}
    candidates = []

    for source_order, source in enumerate((graph, schema)):
        if source is None:
            continue

        for label in source.objects(iri, RDFS.label):
            if not isinstance(label, Literal):
                continue

            language = (label.language or "").lower().split("-", 1)[0]
            if language in language_order:
                candidates.append(
                    (language_order[language], source_order, str(label))
                )

    return min(candidates)[2] if candidates else _local_name(str(iri))

def _label_in_frame(graph: Graph, individual: URIRef, position: int) -> str:
    """Numele individului și cadrul lui, numerotat ca în lista „Cadru”."""
    return f"{_label(graph, individual)} [cadrul {position + 1}]"

def entity_text(entity: dict[str, Any]) -> str:
    """Numele, caracteristicile și poziția unei apariții din observație."""
    details = []
    for item in entity.get("characteristics", []):
        detail = f"{item['name']}: {item['value']}"
        if item["uncertain"]:
            detail += " (incert)"
        details.append(detail)

    if entity.get("features"):
        details.append(
            "Descriere din raportul vechi: "
            + "; ".join(entity["features"])
        )

    position = (
        f"Poziție: {entity['location']} · "
        f"Vizibilitate: {entity['visibility']}"
    )
    return "\n  ".join([entity["name"], *details, position])

def frame_preview(
    path: Path | None,
    size: tuple[int, int],
) -> Image.Image | None:
    """Miniatura unui cadru, sau None dacă imaginea nu poate fi citită."""
    if path is None:
        return None

    try:
        with Image.open(path) as original:
            preview = ImageOps.exif_transpose(original)
            preview.thumbnail(size)
            preview.load()
    except (OSError, ValueError):
        return None

    return preview

STRIP_BACKGROUND = "#2b2b2b"


def frames_strip(
    items: Sequence[tuple[str, Path | None]],
    size: tuple[int, int],
) -> Image.Image | None:
    """Miniaturile mai multor cadre într-o singură imagine, în grilă.

    Fiecare element este (etichetă, calea imaginii), în ordinea dorită.
    Un cadru fără imagine citibilă lasă locul gol, ca ordinea să rămână
    aceeași. Dacă nicio imagine nu poate fi citită, întoarce None.
    """
    if not items:
        return None

    columns = 2
    if len(items) > 4:
        columns = 3
    rows = (len(items) + columns - 1) // columns

    tile_width = size[0] // columns
    tile_height = size[1] // rows

    canvas = Image.new(
        "RGB",
        (tile_width * columns, tile_height * rows),
        STRIP_BACKGROUND,
    )
    drawer = ImageDraw.Draw(canvas)
    readable = 0

    for index, item in enumerate(items):
        label, path = item
        left = (index % columns) * tile_width
        top = (index // columns) * tile_height

        preview = frame_preview(path, (tile_width - 4, tile_height - 4))
        if preview is not None:
            readable += 1
            offset_x = left + (tile_width - preview.width) // 2
            offset_y = top + (tile_height - preview.height) // 2
            canvas.paste(preview.convert("RGB"), (offset_x, offset_y))

        box = drawer.textbbox((left + 4, top + 4), label)
        drawer.rectangle(
            (box[0] - 2, box[1] - 2, box[2] + 2, box[3] + 2),
            fill=STRIP_BACKGROUND,
        )
        drawer.text((left + 4, top + 4), label, fill="white")

    if readable == 0:
        return None
    return canvas


def _source_text(observation: dict[str, Any]) -> str:
    names = {
        entity["id"]: entity["name"] + (
            " (identificare incertă)" if entity.get("uncertain") is True else ""
        )
        for entity in observation["entities"]
    }
    entities = []

    for entity in observation["entities"]:
        text = entity_text(entity)
        entities.append((text, entity.get("uncertain")))
    relations = [
        (
            f"{names[relation['subject_id']]} — {relation['predicate']} — "
            f"{names[relation['object_id']]}",
            relation.get("uncertain"),
        )
        for relation in observation["relations"]
    ]
    actions = [
        (
            action["description"] + (
                "\n  Participanți: "
                + ", ".join(names[entity_id] for entity_id in action["entity_ids"])
                if action["entity_ids"] else ""
            ),
            action.get("uncertain"),
        )
        for action in observation["actions"]
    ]

    lines = [observation["description"]]
    hypotheses = []
    for title, entries in (
        ("Obiecte", entities),
        ("Relații", relations),
        ("Acțiuni", actions),
    ):
        lines.extend(["", title])
        for text, uncertain in entries:
            if uncertain is True:
                hypotheses.append(f"• {text}")
            else:
                marker = " (nemarcat)" if uncertain is None else ""
                lines.append(f"• {text}{marker}")

    if observation["visible_text"]:
        lines.extend(["", "Text vizibil", *observation["visible_text"]])

    hypotheses.extend(f"• {text}" for text in observation["uncertainties"])
    lines.extend(["", "Ipoteze de verificat"])
    lines.extend(hypotheses or ["Nicio ipoteză în observația sursă."])
    return "\n".join(lines)

def _reasoning_description(
    check,
    graph,
    source=None,
    *,
    candidate_sha256: str | None = None,
) -> tuple[str, str, str]:
    state = reasoning_state(
        check,
        graph,
        source=source,
        candidate_sha256=candidate_sha256,
    )
    labels = {
        "not_checked": "Verificarea logică nu a fost rulată.",
        "stale": "Graful sau ontologia s-a schimbat. Este necesară reverificarea.",
        "consistent": "Graful verificat este consistent împreună cu ontologia.",
        "inconsistent": "Graful candidat este inconsistent împreună cu ontologia.",
        "reference_inconsistent": "Ontologia de bază este inconsistentă; candidatul nu a fost verificat separat.",
        "error": "Verificarea logică nu a putut fi efectuată: eroare tehnică.",
    }
    colors = {"consistent": "darkgreen", "not_checked": "gray40"}
    summary = labels[state]
    if state == "not_checked":
        return summary, summary, colors[state]

    reference = check.get("reference") or {}
    candidate = check.get("candidate") or {}
    unsatisfiable = reference.get("unsatisfiable_classes") or []
    if state == "consistent" and unsatisfiable:
        summary += f" Ontologia conține {len(unsatisfiable)} clase nesatisfiabile."
        colors[state] = "darkorange3"
    lines = [summary, "", f"Motor: {check.get('engine', 'necunoscut')}"]
    if check.get("reused"):
        lines.append(
            "Rezultat reutilizat pentru aceleași date și configurație."
        )
    if state == "stale":
        lines.append("Informațiile de mai jos descriu ultima versiune verificată.")
    names = {"consistent": "consistentă", "inconsistent": "inconsistentă", "error": "eroare tehnică"}
    lines.append(f"Ontologia de bază: {names.get(reference.get('status'), 'neverificată')}.")
    lines.append(f"Ontologia cu mini-graful: {names.get(candidate.get('status'), 'neverificată')}.")
    if unsatisfiable:
        lines.extend(["", "Clase nesatisfiabile în ontologia de bază:"])
        lines.extend(f"• {_local_name(iri)} — {iri}" for iri in unsatisfiable)
    problems = check.get("asserted_unsatisfiable_types") or []
    if problems:
        lines.extend(["", "Instanțe declarate în clase nesatisfiabile:"])
        for item in problems:
            individual = URIRef(item["individual_iri"])
            lines.append(f"• {_label(graph, individual)} → {_local_name(item['class_iri'])}")
    for run in (reference, candidate):
        error = run.get("error")
        if error:
            message = error.get("message", "Eroare necunoscută.")
            if "UnsupportedClassVersionError" in message:
                lines.extend(["", "Bibliotecile motorului nu sunt compatibile cu versiunea Java configurată."])
            lines.extend(["", "Detalii eroare:", message])
    inferences = check.get("additional_inferences") or []
    if (
            candidate.get("status") == "consistent"
            and candidate.get("inferred_triples") is None
    ):
        lines.extend(["", "S-a verificat doar consistența, fără inferențe."])
    elif candidate.get("status") == "consistent":
        lines.extend(["", f"Concluzii suplimentare față de referință: {len(inferences)}"])
        lines.extend(
            f"• {item['subject']} {item['predicate']} {item['object']}"
            for item in inferences
        )
    lines.extend(["", "Verificarea folosește faptele propuse din mini-graf. Consistența nu confirmă observațiile vizuale sau gruparea aparițiilor."])
    return summary, "\n".join(lines), colors.get(state, "firebrick")


def _isolated_without_occurrence(
        frame: ReviewFrame,
        revision: GraphRevision,
        individual: URIRef,
) -> tuple[URIRef, ...]:
    """Vecinii fără apariție care rămân fără nicio relație după ștergere."""
    result = []
    for neighbor in revision.neighbors_left_isolated(individual):
        if frame.occurrence_for_individual(neighbor, revision.graph) is None:
            result.append(neighbor)
    return tuple(result)


def _isolated_question(
        graph: Graph, individual: URIRef, isolated: tuple[URIRef, ...],
) -> str:
    """Textul întrebării; etichetele se citesc înainte de ștergere."""
    lines = [
        f"După ștergerea lui „{_label(graph, individual)}” rămân fără nicio "
        "relație cu alt individ:",
        "",
    ]
    for neighbor in isolated:
        lines.append(f"  • {_label(graph, neighbor)}")
    lines.extend([
        "",
        "Da: îi șterg și pe ei.",
        "Nu: șterg doar individul selectat; ei rămân în minigraf.",
        "Anulează: nu șterg nimic.",
    ])
    return "\n".join(lines)

class IriChoiceDialog(simpledialog.Dialog):
    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        choices: set[URIRef],
        revision: GraphRevision,
    ) -> None:
        self.options = sorted(
            (
                f"{_label(revision.graph, iri, schema=revision.ontology_graph)} — {iri}",
                iri,
            )
            for iri in choices
        )
        super().__init__(parent, title=title)

    def body(self, master):
        self.choice = ttk.Combobox(
            master,
            state="readonly",
            width=64,
            values=[label for label, _ in self.options],
        )
        self.choice.pack(fill="x", padx=8, pady=8)
        return self.choice

    def validate(self) -> bool:
        if self.choice.current() >= 0:
            return True
        self.bell()
        return False

    def apply(self) -> None:
        self.result = self.options[self.choice.current()][1]

class ClassSearchDialog(simpledialog.Dialog):
    def __init__(
            self,
            parent: tk.Misc,
            classes: tuple[OntologyConcept, ...],
            *,
            sources: tuple[str, ...] = (),
    ) -> None:
        self.classes = classes
        self.sources = sources
        self.matches: list[OntologyConcept] = []
        self.result: URIRef | None = None
        self.source_choice: ttk.Combobox | None = None
        self.source_index: int | None = None
        title = "Adaugă apariție din observație" if sources else "Alege clasa nouă"
        super().__init__(parent, title=title)

    def body(self, master):
        if self.sources:
            ttk.Label(master, text="Apariție din observația sursă").pack(anchor="w")
            self.source_choice = ttk.Combobox(
                master, state="readonly", values=self.sources, width=56,
            )
            self.source_choice.pack(fill="x", pady=(0, 8))
            self.source_choice.current(0)

        ttk.Label(master, text="Caută după nume, etichetă sau sinonim").pack(anchor="w")
        self.query = tk.StringVar(master=self)
        entry = ttk.Entry(master, textvariable=self.query, width=56)
        entry.pack(fill="x", pady=6)

        self.results = tk.Listbox(master, width=56, height=8, exportselection=False)
        self.results.pack(fill="both", expand=True)

        self.status = ttk.Label(master, text="Tastează pentru a căuta.", wraplength=450)
        self.status.pack(anchor="w", pady=(6, 0))

        self.query.trace_add("write", self._search)
        self.results.bind("<<ListboxSelect>>", self._show_iri)
        self.results.bind("<Double-Button-1>", self.ok)
        return entry

    def _search(self, *_args) -> None:
        query = self.query.get()
        self.matches = search_classes(self.classes, query)
        self.results.delete(0, "end")

        for concept in self.matches:
            label = concept.labels[0].value if concept.labels else _local_name(concept.iri)
            self.results.insert("end", label)

        if not query.strip():
            self.status.configure(text="Tastează pentru a căuta.")
        elif not self.matches:
            self.status.configure(text="Nicio clasă găsită.")
        else:
            self.status.configure(text="Alege o clasă din rezultate.")

    def _show_iri(self, _event=None) -> None:
        selection = self.results.curselection()
        if selection:
            self.status.configure(text=self.matches[selection[0]].iri)

    def validate(self) -> bool:
        if self.results.curselection():
            return True
        self.bell()
        return False

    def apply(self) -> None:
        self.result = URIRef(self.matches[self.results.curselection()[0]].iri)
        if self.source_choice is not None:
            self.source_index = self.source_choice.current()

class OntologyReview(ttk.Frame):
    def __init__(
            self,
            parent: tk.Misc,
            entries: Sequence[PopulatedFrame],
            *,
            ontology_source: OntologySource | None = None,
            reasoning_cache: ReasoningCache | None = None,
            get_external_busy: Callable[[], bool] | None = None,
            leave_confirmed_group: Callable[
                                       [URIRef, str, str], bool | None
                                   ] | None = None,
            cancel_separation: Callable[
                                   [URIRef, str], bool | None
                               ] | None = None,
    ) -> None:
        super().__init__(parent, padding=12)
        self.ontology_source = ontology_source
        self._get_external_busy = get_external_busy
        self._leave_confirmed_group = leave_confirmed_group
        self._cancel_separation = cancel_separation
        self.reasoning_cache = (
            reasoning_cache
            if reasoning_cache is not None
            else ReasoningCache()
        )
        self.reasoning_events = Queue()
        self.reasoning_poll_id = None
        self.checking_analysis_id = None
        self.automatic_pending: set[str] = set()
        self.automatic_active_id: str | None = None
        self.reasoning_errors: dict[str, str] = {}
        self.reasoner = tk.StringVar(master=self, value="hermit")
        self.entries: list[PopulatedFrame] = []
        self.individuals_by_row: dict[str, URIRef] = {}

        self.types_by_row: dict[str, URIRef] = {}

        self.relations_by_row: dict[str, Relation] = {}

        ttk.Label(self, text="Cadru").pack(anchor="w")
        self.selector = ttk.Combobox(self, state="readonly")
        self.selector.pack(fill="x", pady=(4, 12))

        self.logic_status = ttk.Label(self, wraplength=850)
        self.logic_status.pack(fill="x", pady=(0, 8))

        self.save_button = ttk.Button(
            self,
            text="Salvează revizia…",
            command=self._save_review,
            state="disabled",
        )
        self.save_button.pack(side="bottom", anchor="e", pady=(8, 0))

        body = ttk.Panedwindow(self, orient="horizontal")
        body.pack(fill="both", expand=True)

        tree_panel = ttk.Frame(body)
        body.add(tree_panel, weight=2)
        self.tree = ttk.Treeview(tree_panel, show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="Clasă / individ")
        tree_scroll = ttk.Scrollbar(
            tree_panel, orient="vertical", command=self.tree.yview
        )
        self.tree.configure(yscrollcommand=tree_scroll.set)
        tree_scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)

        tabs = ttk.Notebook(body)
        body.add(tabs, weight=3)

        detail_panel = ttk.Frame(tabs, padding=8)
        tabs.add(detail_panel, text="Fișa individului")
        self.detail_panel = detail_panel

        # Rândul de jos își rezervă locul primul, ca să rămână vizibil.
        actions = ttk.Frame(detail_panel)
        actions.pack(side="bottom", fill="x", pady=(6, 0))
        self.details = ScrolledText(detail_panel, wrap="word", state="disabled", width=45, height=6)
        self.details.pack(fill="both", expand=True)

        individual_actions = ttk.Frame(detail_panel)
        individual_actions.pack(fill="x")
        individual_actions.columnconfigure((0, 1), weight=1)

        self.change_type_button = ttk.Button(
            individual_actions,
            text="Schimbă tipul…",
            state="disabled",
            command=self._change_type,
        )
        self.add_occurrence_button = ttk.Button(
            individual_actions,
            text="Adaugă apariție din observație…",
            state="disabled",
            command=self._add_source_occurrence,
        )
        self.add_relation_button = ttk.Button(
            individual_actions,
            text="Adaugă relație…",
            state="disabled",
            command=self._add_relation,
        )
        self.remove_individual_button = ttk.Button(
            individual_actions,
            text="Șterge individul",
            state="disabled",
            command=self._remove_selected_individual,
        )
        self.leave_group_button = ttk.Button(
            individual_actions,
            text="Scoate din grupul confirmat…",
            state="disabled",
            command=self._leave_selected_group,
        )
        self.cancel_separation_button = ttk.Button(
            individual_actions,
            text="Anulează o separare…",
            state="disabled",
            command=self._cancel_selected_separation,
        )

        individual_buttons = (
            self.change_type_button,
            self.add_occurrence_button,
            self.add_relation_button,
            self.remove_individual_button,
            self.leave_group_button,
            self.cancel_separation_button,
        )
        for index, button in enumerate(individual_buttons):
            row, column = divmod(index, 2)
            button.grid(
                row=row, column=column, sticky="ew", padx=2, pady=(6, 0),
            )

        relations_panel = ttk.Frame(detail_panel)
        relations_panel.pack(fill="both", expand=True, pady=(8, 0))
        self.relation_table = ttk.Treeview(
            relations_panel,
            columns=("property", "target"),
            show="headings",
            selectmode="browse",
            height=7,
        )
        self.relation_table.heading("property", text="Proprietate")
        self.relation_table.heading("target", text="Individ țintă")
        self.relation_table.column("property", width=175)
        self.relation_table.column("target", width=180)
        scroll = ttk.Scrollbar(
            relations_panel, orient="vertical", command=self.relation_table.yview
        )
        self.relation_table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.relation_table.pack(side="left", fill="both", expand=True)
        self.relation_table.bind("<<TreeviewSelect>>", self._sync_edit_buttons)

        self.remove_button = ttk.Button(
            actions, text="Elimină relația", state="disabled",
            command=self._remove_selected_relation,
        )
        self.remove_button.pack(side="left")

        self.change_target_button = ttk.Button(
            actions, text="Schimbă ținta…", state="disabled",
            command=self._change_relation_target,
        )
        self.change_target_button.pack(side="left", padx=(6, 0))

        self.undo_button = ttk.Button(
            actions, text="Anulează ultima modificare", state="disabled",
            command=self._undo_edit,
        )
        self.undo_button.pack(side="left", padx=(6, 0))

        source_panel = ttk.Frame(tabs, padding=8)
        tabs.add(source_panel, text="Imagine și observație")
        self.source_photo = None
        self.source_image = ttk.Label(source_panel, anchor="center")
        self.source_image.pack(fill="x", pady=(0, 8))
        self.source_text = ScrolledText(
            source_panel, wrap="word", state="disabled", width=45, height=12
        )
        self.source_text.pack(fill="both", expand=True)

        check_panel = ttk.Frame(tabs, padding=8)
        tabs.add(check_panel, text="Vocabular și IRI-uri")
        self.check_text = ScrolledText(
            check_panel, wrap="word", state="disabled", width=45
        )
        self.check_text.pack(fill="both", expand=True)

        logic_panel = ttk.Frame(tabs, padding=8)
        tabs.add(logic_panel, text="Verificare logică")
        logic_actions = ttk.Frame(logic_panel)
        logic_actions.pack(fill="x", pady=(0, 8))
        ttk.Label(logic_actions, text="Motor pentru reverificare").pack(side="left")
        ttk.Combobox(
            logic_actions, textvariable=self.reasoner, values=ENGINES,
            state="readonly", width=10,
        ).pack(side="left", padx=6)
        self.recheck_button = ttk.Button(
            logic_actions,
            text="Verifică graful curent",
            command=self._recheck_reasoning,
        )
        self.recheck_button.pack(side="left")

        self.force_check_button = ttk.Button(
            logic_actions,
            text="Rulează din nou",
            command=lambda: self._recheck_reasoning(force=True),
        )
        self.force_check_button.pack(side="left", padx=(6, 0))
        self.logic_text = ScrolledText(
            logic_panel, wrap="word", state="disabled", width=45,
        )
        self.logic_text.pack(fill="both", expand=True)

        self.selector.bind("<<ComboboxSelected>>", self._show_frame)
        self.tree.bind("<<TreeviewSelect>>", self._show_individual)
        self.add_frames(entries)

    @property
    def reasoning_busy(self) -> bool:
        external_busy = (
            self._get_external_busy()
            if self._get_external_busy is not None
            else False
        )

        return bool(
            external_busy
            or self.automatic_pending
            or self.checking_analysis_id is not None
        )

    def set_automatic_pending(self, analysis_ids) -> None:
        self.automatic_pending.update(
            analysis_id
            for analysis_id in analysis_ids
            if analysis_id in self.revisions
        )
        self._refresh_reasoning()

    def set_automatic_running(self, analysis_id: str) -> None:
        if analysis_id in self.automatic_pending:
            self.automatic_active_id = analysis_id

        self._refresh_reasoning()

    def _apply_check(self, analysis_id, check, error) -> None:
        for entry in self.entries:
            if entry.source.analysis_id == analysis_id:
                break
        else:
            return

        if check is not None:
            entry.record_reasoning(check)
            self.reasoning_errors.pop(analysis_id, None)
        else:
            self.reasoning_errors[analysis_id] = (
                error or "Verificarea nu a putut fi efectuată."
            )

    def accept_automatic_result(self, analysis_id, check, error) -> None:
        self.automatic_pending.discard(analysis_id)

        if self.automatic_active_id == analysis_id:
            self.automatic_active_id = None

        self._apply_check(analysis_id, check, error)
        self._refresh_reasoning()

    def finish_automatic_checks(self) -> None:
        self.automatic_pending.clear()
        self.automatic_active_id = None
        self._refresh_reasoning()

    def _save_review(self) -> None:
        default_dir = Path(__file__).resolve().parents[1] / "output" / "ontology_reviews"
        try:
            default_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("Salvarea reviziei", str(exc), parent=self)
            return

        filename = filedialog.asksaveasfilename(
            parent=self,
            title="Salvează revizia",
            initialdir=str(default_dir),
            initialfile="revizie.json",
            defaultextension=".json",
            filetypes=[("Raport de revizie", "*.json")],
        )
        if not filename:
            return

        path = Path(filename)
        try:
            save_review_report(
                path, self.frames, self.revisions,
                ontology_source=self.ontology_source,
            )
        except FileExistsError:
            messagebox.showerror(
                "Salvarea reviziei", "Alege un nume de fișier nou.", parent=self
            )
        except (OSError, ValueError) as exc:
            messagebox.showerror("Salvarea reviziei", str(exc), parent=self)
        else:
            messagebox.showinfo(
                "Revizie salvată",
                f"Am salvat {len(self.frames)} grafuri în:\n{path}",
                parent=self,
            )

    @property
    def frames(self) -> list[ReviewFrame]:
        """Cadrele afișate, cu ultimul rezultat al verificării logice."""
        frames = []
        for entry in self.entries:
            frames.append(entry.source)
        return frames

    @property
    def revisions(self) -> dict[str, GraphRevision]:
        """Reviziile cadrelor afișate, după analiză."""
        revisions = {}
        for entry in self.entries:
            revisions[entry.source.analysis_id] = entry.revision
        return revisions

    def add_frames(self, entries: Sequence[PopulatedFrame]) -> None:
        first_load = not self.entries
        self.entries.extend(entries)

        if first_load:
            for entry in entries:
                reasoning = entry.source.reasoning
                if isinstance(reasoning, dict):
                    engine = reasoning.get("engine")
                    if engine in ENGINES:
                        self.reasoner.set(engine)
                        break

        self._update_frame_choices()

        if self.frames:
            self.save_button.configure(state="normal")

        if first_load and self.frames:
            self.selector.current(0)
            self._show_frame()

    @staticmethod
    def _set_text(widget: tk.Text, text: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _show_frame(
            self,
            _event=None,
            selection: tuple[URIRef, URIRef] | None = None,
    ) -> None:
        frame = self.frames[self.selector.current()]

        self._show_source(frame)
        issues = frame.vocabulary_issues

        if issues is None:
            text = "Verificarea vocabularului și a IRI-urilor nu a fost rulată."
        elif issues:
            text = "\n".join(f"• {issue}" for issue in issues)
        else:
            text = "Vocabularul și IRI-urile au trecut verificarea."

        self._set_text(
            self.check_text,
            "Rezultatul pentru graful candidat inițial.\n\n" + text,
        )
        self._render_tree(selection)

    def select_individual(self, frame_id: str, individual: URIRef) -> bool:
        """Deschide fișa individului; False dacă nu mai este în graf."""
        for position, frame in enumerate(self.frames):
            if frame.frame_id != frame_id:
                continue

            graph = self.revisions[frame.analysis_id].graph
            class_iri = graph.value(individual, RDF.type)
            if class_iri is None:
                return False

            self.selector.current(position)
            self._show_frame(selection=(individual, class_iri))
            self.detail_panel.master.select(self.detail_panel)
            return True

        return False

    def _render_tree(self, selection: tuple[URIRef, URIRef] | None = None) -> None:
        graph = self._current_revision().graph
        self.tree.delete(*self.tree.get_children())
        self.individuals_by_row.clear()
        self.types_by_row.clear()

        groups = individuals_by_class(graph)
        selected_row = None
        for class_iri in sorted(groups, key=lambda iri: (_label(graph, iri).casefold(), iri)):
            class_row = self.tree.insert("", "end", text=_label(graph, class_iri), open=True)

            for individual in sorted(
                groups[class_iri], key=lambda iri: (_label(graph, iri).casefold(), iri)
            ):
                row = self.tree.insert(class_row, "end", text=_label(graph, individual))
                self.individuals_by_row[row] = individual
                self.types_by_row[row] = class_iri

                if selection and individual == selection[0]:
                    if selected_row is None or class_iri == selection[1]:
                        selected_row = row

        if selected_row is not None:
            self.tree.selection_set(selected_row)
            self.tree.see(selected_row)

        self._show_individual()
        can_add = (
            bool(self._current_revision().allowed_classes)
            and bool(self._untyped_source_individuals())
        )
        self.add_occurrence_button.configure(
            state="normal" if can_add else "disabled"
        )

    def _show_source(self, frame: ReviewFrame) -> None:
        self.source_photo = None
        self.source_image.configure(image="", text="Imagine indisponibilă.")

        preview = frame_preview(frame.image_path, (420, 300))
        if preview is not None:
            self.source_photo = ImageTk.PhotoImage(preview, master=self)
            self.source_image.configure(image=self.source_photo, text="")

        self._set_text(self.source_text, _source_text(frame.observation))

    def _current_revision(self) -> GraphRevision:
        return self.entries[self.selector.current()].revision

    def _show_individual(self, _event=None) -> None:
        self._refresh_reasoning()
        self.relation_table.delete(*self.relation_table.get_children())
        self.relations_by_row.clear()

        selected = self.tree.selection()
        individual = self.individuals_by_row.get(selected[0]) if selected else None

        if individual is None:
            text = (
                "Selectează un individ din arbore."
                if self.individuals_by_row else "Graful nu conține indivizi clasificați."
            )
            self._set_text(self.details, text)
            self._sync_edit_buttons()
            return

        revision = self._current_revision()
        graph = revision.graph
        lines = [_label(graph, individual), str(individual), ""]
        for predicate, value in sorted(graph.predicate_objects(individual)):
            if (
                    predicate != RDF.type
                    and isinstance(predicate, URIRef)
                    and isinstance(value, URIRef)
            ):
                row = self.relation_table.insert("", "end", values=(
                    _label(graph, predicate, schema=revision.ontology_graph),
                    _label(graph, value, schema=revision.ontology_graph),
                ))
                self.relations_by_row[row] = (individual, predicate, value)
            else:
                text = _label(graph, value) if isinstance(value, URIRef) else str(value)
                lines.append(f"{_label(graph, predicate)}: {text}")

        self._set_text(self.details, "\n".join(lines))
        self._sync_edit_buttons()

    def _sync_edit_buttons(self, _event=None) -> None:
        individual_state = "disabled"
        if self._selected_individual() is not None:
            individual_state = "normal"
        self.remove_individual_button.configure(state=individual_state)


        group_state = "disabled"
        if self._leave_confirmed_group is not None:
            group_state = individual_state
        self.leave_group_button.configure(state=group_state)


        separation_state = "disabled"
        if self._cancel_separation is not None:
            separation_state = individual_state
        self.cancel_separation_button.configure(state=separation_state)

        can_add_relation = (
            self.ontology_source is not None
            and self._selected_individual() is not None
        )
        self.add_relation_button.configure(
            state="normal" if can_add_relation else "disabled"
        )
        selected = self.relation_table.selection()
        can_remove = bool(selected and selected[0] in self.relations_by_row)
        self.remove_button.configure(state="normal" if can_remove else "disabled")

        self.change_target_button.configure(
            state="normal" if can_remove else "disabled"
        )

        can_undo = self.selector.current() >= 0 and self._current_revision().can_undo
        self.undo_button.configure(state="normal" if can_undo else "disabled")

        can_change_type = (
            self._selected_type() is not None
            and bool(self._current_revision().allowed_classes)
        )
        self.change_type_button.configure(
            state="normal" if can_change_type else "disabled"
        )

    def _remove_selected_relation(self) -> None:
        selected = self.relation_table.selection()
        if selected and (relation := self.relations_by_row.get(selected[0])) is not None:
            if self._current_revision().remove_relation(relation):
                self._show_individual()

    def _selected_individual(self) -> URIRef | None:
        selected = self.tree.selection()
        return self.individuals_by_row.get(selected[0]) if selected else None

    def _leave_group(self, individual: URIRef, intro: str = "") -> bool | None:
        """Scoate apariția individului din grupul confirmat.

        Întoarce None dacă nu este într-un grup confirmat și False dacă
        a rămas în el.
        """
        if self._leave_confirmed_group is None:
            return None

        position = self.selector.current()
        frame = self.frames[position]
        graph = self._current_revision().graph
        occurrence = frame.occurrence_for_individual(individual, graph)
        if occurrence is None:
            return None

        label = _label_in_frame(graph, individual, position)
        return self._leave_confirmed_group(occurrence, label, intro)

    def _leave_selected_group(self) -> None:
        individual = self._selected_individual()
        if individual is None:
            return

        if self._leave_group(individual) is None:
            graph = self._current_revision().graph
            label = _label_in_frame(
                graph, individual, self.selector.current(),
            )
            messagebox.showinfo(
                "Scoate din grupul confirmat",
                f"„{label}” nu face parte dintr-un grup confirmat.",
                parent=self,
            )

    def _cancel_selected_separation(self) -> None:
        individual = self._selected_individual()
        if individual is None or self._cancel_separation is None:
            return

        position = self.selector.current()
        frame = self.frames[position]
        graph = self._current_revision().graph
        label = _label_in_frame(graph, individual, position)
        occurrence = frame.occurrence_for_individual(individual, graph)

        cancelled = None
        if occurrence is not None:
            cancelled = self._cancel_separation(occurrence, label)

        if cancelled is None:
            messagebox.showinfo(
                "Anulează o separare",
                f"„{label}” nu este separat de nicio apariție.",
                parent=self,
            )

    def _remove_selected_individual(self) -> None:
        individual = self._selected_individual()
        if individual is None:
            return

        frame = self.frames[self.selector.current()]
        revision = self._current_revision()

        together_with = ()
        isolated = _isolated_without_occurrence(frame, revision, individual)
        if isolated:
            answer = messagebox.askyesnocancel(
                "Șterge individul",
                _isolated_question(revision.graph, individual, isolated),
                parent=self,
            )
            if answer is None:
                return
            if answer:
                together_with = isolated

        # Ieșirea din grup se scrie ultima, după toate întrebările.
        if self._leave_group(individual, LEAVE_GROUP_INTRO) is False:
            return

        if revision.remove_individual(individual, together_with):
            self._render_tree()

    def _choose_relation_target(
            self, revision: GraphRevision, subject: URIRef, predicate: URIRef,
    ) -> URIRef | None:
        choices = revision.relation_targets() - set(
            revision.graph.objects(subject, predicate)
        )
        if not choices:
            messagebox.showinfo(
                "Alege ținta", "Nu există altă țintă disponibilă.", parent=self
            )
            return None

        return IriChoiceDialog(self, "Alege ținta", choices, revision).result

    def _add_relation(self) -> None:
        subject = self._selected_individual()
        if subject is None:
            return

        revision = self._current_revision()
        properties = revision.object_properties()
        if not properties:
            messagebox.showinfo(
                "Adaugă relație",
                "Ontologia încărcată nu conține proprietăți obiect disponibile.",
                parent=self,
            )
            return

        predicate = IriChoiceDialog(
            self, "Alege proprietatea", properties, revision
        ).result
        if predicate is None:
            return

        target = self._choose_relation_target(revision, subject, predicate)
        if target is not None and revision.add_relation((subject, predicate, target)):
            self._show_individual()

    def _change_relation_target(self) -> None:
        selected = self.relation_table.selection()
        relation = self.relations_by_row.get(selected[0]) if selected else None
        if relation is None:
            return

        revision = self._current_revision()
        subject, predicate, _ = relation
        target = self._choose_relation_target(revision, subject, predicate)
        if target is not None and revision.replace_relation_target(relation, target):
            self._show_individual()

    def _selected_type(self) -> tuple[URIRef, URIRef] | None:
        selection = self.tree.selection()
        if selection and (row := selection[0]) in self.types_by_row:
            return self.individuals_by_row[row], self.types_by_row[row]
        return None

    def _untyped_source_individuals(self) -> list[tuple[URIRef, str]]:
        frame = self.frames[self.selector.current()]
        typed = set(self.individuals_by_row.values())
        candidates = []

        for entity in frame.observation["entities"]:
            source_id = source_id_from_occurrence(entity["id"])
            reserved_iri = frame.entity_iris_by_source_id.get(source_id)
            if reserved_iri is None:
                continue

            individual = URIRef(reserved_iri)
            if individual not in typed:
                label = f"{entity['name']} · {entity['location']} · {source_id}"
                candidates.append((individual, label))

        return candidates

    def _add_source_occurrence(self) -> None:
        frame = self.frames[self.selector.current()]
        revision = self._current_revision()
        candidates = self._untyped_source_individuals()
        if not candidates or not frame.ontology_classes:
            return

        dialog = ClassSearchDialog(
            self,
            frame.ontology_classes,
            sources=tuple(label for _, label in candidates),
        )
        if dialog.result is None or dialog.source_index is None:
            return

        individual, _ = candidates[dialog.source_index]
        if revision.add_type(individual, dialog.result):
            self._render_tree((individual, dialog.result))

    def _change_type(self) -> None:
        current_type = self._selected_type()
        if current_type is None:
            return

        individual, old_class = current_type
        revision = self._current_revision()
        frame = self.frames[self.selector.current()]
        classes = tuple(
            concept for concept in frame.ontology_classes
            if (individual, RDF.type, URIRef(concept.iri)) not in revision.graph
        )
        if not classes:
            messagebox.showinfo(
                "Schimbă tipul", "Nu există altă clasă disponibilă.", parent=self
            )
            return

        dialog = ClassSearchDialog(self, classes)
        if dialog.result is not None and revision.replace_type(
                individual, old_class, dialog.result
        ):
            self._render_tree((individual, dialog.result))

    def _undo_edit(self) -> None:
        revision = self._current_revision()

        for individual in revision.individuals_lost_by_undo():
            if self._leave_group(individual, LEAVE_GROUP_INTRO) is False:
                return

        selection = self._selected_type()
        if revision.undo():
            self._render_tree(selection)

    def _refresh_reasoning(self) -> None:
        if not self.frames or self.selector.current() < 0:
            self.recheck_button.configure(state="disabled")
            self.force_check_button.configure(state="disabled")
            return

        frame = self.frames[self.selector.current()]
        revision = self._current_revision()

        summary, text, color = _reasoning_description(
            frame.reasoning,
            revision.graph,
            self.ontology_source,
            candidate_sha256=revision.sha256,
        )

        if frame.analysis_id in {
            self.checking_analysis_id,
            self.automatic_active_id,
        }:
            summary, color = "Se verifică logic graful curent…", "gray40"

        elif frame.analysis_id in self.automatic_pending:
            summary, color = (
                "Graful este în așteptarea verificării.",
                "gray40",
            )

        elif frame.analysis_id in self.reasoning_errors:
            summary, color = "Verificarea a eșuat tehnic.", "firebrick"
            text = self.reasoning_errors[frame.analysis_id] + "\n\n" + text

        self.logic_status.configure(text=summary, foreground=color)
        self._set_text(self.logic_text, text)

        state = (
            "normal"
            if self.ontology_source is not None and not self.reasoning_busy
            else "disabled"
        )
        self.recheck_button.configure(state=state)
        self.force_check_button.configure(state=state)
        self._update_frame_choices()

    def _update_frame_choices(self) -> None:
        selected = self.selector.current()
        labels = {
            "consistent": "consistent",
            "inconsistent": "inconsistent",
            "reference_inconsistent": "bază inconsistentă",
            "error": "eroare tehnică",
            "stale": "de reverificat",
            "not_checked": "neverificat",
        }
        values = []

        for index, entry in enumerate(self.entries, start=1):
            frame = entry.source
            if frame.analysis_id in {
                self.checking_analysis_id,
                self.automatic_active_id,
            }:
                label = "în verificare"

            elif frame.analysis_id in self.automatic_pending:
                label = "în așteptare"

            elif frame.analysis_id in self.reasoning_errors:
                label = "eroare tehnică"

            else:
                revision = entry.revision
                state = reasoning_state(
                    frame.reasoning,
                    revision.graph,
                    source=self.ontology_source,
                    candidate_sha256=revision.sha256,
                )
                label = labels[state]

            name = frame.image_path.name if frame.image_path else frame.frame_id
            values.append(f"{index}. {name} — {label}")

        self.selector.configure(values=values)

        if 0 <= selected < len(self.frames):
            self.selector.current(selected)

    def _recheck_reasoning(self, *, force: bool = False) -> None:
        if self.ontology_source is None or self.reasoning_busy:
            return

        if not self.frames or self.selector.current() < 0:
            return

        frame = self.frames[self.selector.current()]
        revision = self._current_revision()

        graph = Graph(identifier=revision.graph.identifier)
        graph += revision.graph
        engine = self.reasoner.get()

        self.checking_analysis_id = frame.analysis_id
        self.reasoning_errors.pop(frame.analysis_id, None)
        self._refresh_reasoning()

        Thread(
            target=self._check_worker,
            args=(frame.analysis_id, graph, engine, force),
            daemon=True,
        ).start()

        self.reasoning_poll_id = self.after(80, self._poll_reasoning)

    def _check_worker(self, analysis_id, graph, engine, force=False) -> None:
        try:
            check = self.reasoning_cache.verify(
                self.ontology_source,
                graph,
                engine=engine,
                force=force,
            )
            self.reasoning_events.put((analysis_id, check, None))

        except Exception as exc:
            self.reasoning_events.put((analysis_id, None, str(exc)))

    def _poll_reasoning(self) -> None:
        self.reasoning_poll_id = None

        try:
            analysis_id, check, error = self.reasoning_events.get_nowait()
        except Empty:
            self.reasoning_poll_id = self.after(80, self._poll_reasoning)
            return

        self.checking_analysis_id = None
        self._apply_check(analysis_id, check, error)
        self._refresh_reasoning()

    def destroy(self) -> None:
        if self.reasoning_poll_id is not None:
            self.after_cancel(self.reasoning_poll_id)
            self.reasoning_poll_id = None
        super().destroy()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--ontology", type=Path)
    args = parser.parse_args()

    try:
        ontology_source = (
            load_ontology_source(args.ontology)
            if args.ontology is not None else None
        )
        frames = load_review_frames(
            args.session, args.report, ontology_path=args.ontology
        )
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))

    if not frames:
        parser.error("Raportul nu conține grafuri candidate.")

    root = tk.Tk()
    root.title("Revizie ontologică")
    root.geometry("1000x650")
    root.minsize(700, 420)
    entries = []
    for frame in frames:
        entries.append(PopulatedFrame.from_candidate(frame, ontology_source))

    OntologyReview(root, entries, ontology_source=ontology_source).pack(fill="both", expand=True)
    root.mainloop()


if __name__ == "__main__":
    main()
