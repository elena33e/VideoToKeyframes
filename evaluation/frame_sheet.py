"""Foaia de adnotare a cadrelor unei sesiuni, completată înaintea descrierii."""

import csv
from dataclasses import dataclass
from pathlib import Path

from ontology.models import ConceptKind, OntologyConcept
from workflow.models import WorkflowSession
from workflow.service import get_frame_path, get_selected_frames


# Coloanele de completat sunt primele; frame_id și image_path leagă
# rândul de sesiune și nu se modifică.
FRAME_SHEET_COLUMNS = (
    "frame",
    "class",
    "object_id",
    "note",
    "frame_id",
    "image_path",
)
CLASS_LIST_COLUMNS = ("class", "label", "iri")

# output/<ANNOTATION_FOLDER>/ conține clase_ontologie.csv, referinte/
# și câte un folder pe sesiune, cu foaia exportată și rapoartele ei.
ANNOTATION_FOLDER = "adnotari"
CLASS_LIST_NAME = "clase_ontologie.csv"

# Marcaj pentru un cadru adnotat în care nu există obiecte.
# Un rând cu "class" gol înseamnă „neadnotat", nu „fără obiecte".
NO_OBJECTS = "-"


@dataclass(frozen=True)
class SheetFrame:
    name: str
    frame_id: str
    image_path: Path


def selected_sheet_frames(
    session: WorkflowSession,
) -> tuple[SheetFrame, ...]:
    """Cadrele selectate în sesiune, în ordinea din sesiune."""
    frames = []

    for frame in get_selected_frames(session):
        path = get_frame_path(session, frame.frame_id)
        frames.append(
            SheetFrame(
                name=path.name,
                frame_id=frame.frame_id,
                image_path=path,
            )
        )

    if not frames:
        raise ValueError("Selectează cel puțin o imagine în pasul 2.")

    return tuple(frames)


def session_directory(annotation_root: Path | str, session_id: str) -> Path:
    return Path(annotation_root) / session_id


def frame_sheet_path(annotation_root: Path | str, session_id: str) -> Path:
    directory = session_directory(annotation_root, session_id)
    return directory / f"adnotare_{session_id}.csv"


def write_frame_sheet(
    frames: tuple[SheetFrame, ...],
    path: Path | str,
) -> None:
    """Un rând pe cadru. Pentru fiecare obiect în plus, copiezi rândul întreg."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    # "x" refuză un fișier existent: o foaie completată nu se suprascrie.
    with target.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(FRAME_SHEET_COLUMNS)

        for frame in frames:
            writer.writerow([
                frame.name,
                "",
                "",
                "",
                frame.frame_id,
                str(frame.image_path),
            ])


def _local_name(iri: str) -> str:
    after_hash = iri.rsplit("#", 1)[-1]
    return after_hash.rsplit("/", 1)[-1]


def _preferred_label(concept: OntologyConcept) -> str:
    for text in concept.labels:
        if text.language == "ro":
            return text.value

    if concept.labels:
        return concept.labels[0].value

    return ""


def ontology_classes(
    concepts: list[OntologyConcept],
) -> tuple[tuple[str, str, str], ...]:
    """(nume local, etichetă, IRI) pentru fiecare clasă."""
    rows = []

    for concept in concepts:
        if ConceptKind.CLASS not in concept.kinds:
            continue

        rows.append((
            _local_name(concept.iri),
            _preferred_label(concept),
            concept.iri,
        ))

    rows.sort()
    return tuple(rows)


def write_class_list(
    classes: tuple[tuple[str, str, str], ...],
    path: Path | str,
) -> None:
    """Lista de referință a claselor permise în coloana "class"."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    with target.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(CLASS_LIST_COLUMNS)

        for row in classes:
            writer.writerow(row)