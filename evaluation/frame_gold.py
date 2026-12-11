"""Citirea și validarea foii de adnotare a cadrelor."""

import csv
import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from .frame_sheet import FRAME_SHEET_COLUMNS, NO_OBJECTS


OPTIONAL_MARK = "?"
VALUES_COLUMN = "valori"
UNKNOWN_VALUES = "?"


def _values(text: str) -> tuple[str, ...]:
    values = []
    for part in text.split(","):
        name = part.strip()
        if name != "" and name not in values:
            values.append(name)
    return tuple(values)


@dataclass(frozen=True)
class GoldObject:
    frame_id: str
    frame: str
    class_name: str
    class_iri: str
    object_id: str
    optional: bool
    line: int
    # Nume locale ale indivizilor predefiniți legați de obiect (coloana
    # opțională „valori”), de exemplu valori de culoare.
    values: tuple[str, ...] = ()
    # „?” în coloana valori: valoarea există, dar nu e cunoscută.
    # Valorile unui astfel de obiect nu se evaluează.
    values_unknown: bool = False


@dataclass(frozen=True)
class FrameGold:
    annotated_frame_ids: tuple[str, ...]
    objects: tuple[GoldObject, ...]
    # Pentru raport: numele imaginii și calea ei, pe cadru.
    frame_names: dict[str, str] = field(default_factory=dict)
    image_paths: dict[str, str] = field(default_factory=dict)


def read_class_list(path: Path | str) -> dict[str, str]:
    """Nume local -> IRI, din clase_ontologie.csv."""
    classes = {}

    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")

        for row in reader:
            name = row["class"].strip()
            if name in classes:
                raise ValueError(f"Clasa {name} apare de două ori în listă.")
            classes[name] = row["iri"].strip()

    return classes


def _cell(row: dict, column: str) -> str:
    value = row.get(column)
    if value is None:
        return ""
    return value.strip()


def image_sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_frame_sheet(
    path: Path | str,
    known_frame_ids: tuple[str, ...],
    classes: dict[str, str],
    frame_id_by_image: dict[str, str] | None = None,
) -> FrameGold:
    """Validează toată foaia și raportează toate erorile o dată.

    Cu frame_id_by_image (amprenta imaginii -> frame_id), cadrul fiecărui
    rând se stabilește după conținutul imaginii din image_path, iar coloana
    frame_id din foaie este ignorată. Așa aceeași foaie servește oricărei
    sesiuni care folosește aceleași imagini.
    """
    errors = []
    digest_by_path = {}
    objects = []
    empty_frames = set()
    frames_with_objects = set()
    ids_by_frame = {}
    frame_names = {}
    image_paths = {}

    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")

        missing_columns = []
        for column in FRAME_SHEET_COLUMNS:
            if reader.fieldnames is None or column not in reader.fieldnames:
                missing_columns.append(column)
        if missing_columns:
            raise ValueError(
                "Foaia nu are coloanele: " + ", ".join(missing_columns)
                + ". Verifică separatorul ';' la salvare."
            )

        # Linia 1 este antetul.
        line = 1
        for row in reader:
            line = line + 1
            frame_id = _cell(row, "frame_id")
            frame = _cell(row, "frame")
            class_name = _cell(row, "class")
            object_id = _cell(row, "object_id")
            note = _cell(row, "note")

            image_path = _cell(row, "image_path")

            if frame_id == "" and class_name == "" and image_path == "":
                continue

            if frame_id_by_image is not None:
                if image_path == "":
                    errors.append(f"Linia {line}: lipsește image_path.")
                    continue

                if image_path not in digest_by_path:
                    try:
                        digest_by_path[image_path] = image_sha256(image_path)
                    except OSError:
                        digest_by_path[image_path] = None

                digest = digest_by_path[image_path]
                if digest is None:
                    errors.append(
                        f"Linia {line}: imaginea {image_path} nu poate fi citită."
                    )
                    continue
                if digest not in frame_id_by_image:
                    errors.append(
                        f"Linia {line}: imaginea {image_path} nu aparține "
                        "sesiunii evaluate."
                    )
                    continue
                frame_id = frame_id_by_image[digest]

            if frame_id == "" and class_name == "":
                continue

            if frame_id == "":
                errors.append(
                    f"Linia {line}: lipsește frame_id; "
                    "copiază rândul cadrului întreg."
                )
                continue

            if frame_id not in known_frame_ids:
                errors.append(
                    f"Linia {line}: cadrul {frame_id} nu aparține sesiunii."
                )
                continue

            if frame != "":
                frame_names[frame_id] = frame
            if image_path != "":
                image_paths[frame_id] = image_path

            if class_name == "":
                continue

            if class_name == NO_OBJECTS:
                empty_frames.add(frame_id)
                continue

            if class_name not in classes:
                errors.append(
                    f"Linia {line}: clasa „{class_name}” nu există "
                    "în clase_ontologie.csv."
                )
                continue

            if object_id == "":
                errors.append(f"Linia {line}: lipsește object_id.")
                continue

            if frame_id not in ids_by_frame:
                ids_by_frame[frame_id] = set()
            if object_id in ids_by_frame[frame_id]:
                errors.append(
                    f"Linia {line}: object_id „{object_id}” apare de două "
                    f"ori în cadrul {frame}."
                )
                continue
            ids_by_frame[frame_id].add(object_id)

            frames_with_objects.add(frame_id)
            values_text = _cell(row, VALUES_COLUMN)
            if values_text == UNKNOWN_VALUES:
                values_text_for_list = ""
            else:
                values_text_for_list = values_text
            objects.append(
                GoldObject(
                    frame_id=frame_id,
                    frame=frame,
                    class_name=class_name,
                    class_iri=classes[class_name],
                    object_id=object_id,
                    optional=note.startswith(OPTIONAL_MARK),
                    line=line,
                    values=_values(values_text_for_list),
                    values_unknown=values_text == UNKNOWN_VALUES,
                )
            )

    for frame_id in sorted(empty_frames):
        if frame_id in frames_with_objects:
            errors.append(
                f"Cadrul {frame_id} este marcat „{NO_OBJECTS}” "
                "dar are și obiecte."
            )

    if errors:
        raise ValueError("\n".join(errors))

    annotated = []
    for frame_id in known_frame_ids:
        if frame_id in frames_with_objects or frame_id in empty_frames:
            annotated.append(frame_id)

    return FrameGold(
        annotated_frame_ids=tuple(annotated),
        objects=tuple(objects),
        frame_names=frame_names,
        image_paths=image_paths,
    )