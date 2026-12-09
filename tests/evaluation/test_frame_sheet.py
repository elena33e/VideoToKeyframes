"""Foaia de cadre: cadrele sesiunii, clasele și scrierea fișierului."""

import csv
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from evaluation.frame_sheet import (
    FRAME_SHEET_COLUMNS,
    SheetFrame,
    frame_sheet_path,
    ontology_classes,
    selected_sheet_frames,
    write_frame_sheet,
)
from ontology.models import ConceptKind, OntologyConcept, OntologyText


MODULE = "evaluation.frame_sheet."


def fake_path(session, frame_id):
    return Path("C:/cadre") / f"{frame_id}.jpeg"


class FrameSheetTest(unittest.TestCase):
    def test_selected_frames_keep_names_ids_and_order(self):
        selected = (
            SimpleNamespace(frame_id="image_b"),
            SimpleNamespace(frame_id="image_a"),
        )
        with patch(MODULE + "get_selected_frames", return_value=selected), \
                patch(MODULE + "get_frame_path", side_effect=fake_path):
            frames = selected_sheet_frames(object())

        self.assertEqual(frames[0].name, "image_b.jpeg")
        self.assertEqual(frames[0].frame_id, "image_b")
        self.assertEqual(frames[1].frame_id, "image_a")

    def test_empty_selection_is_rejected(self):
        with patch(MODULE + "get_selected_frames", return_value=()):
            with self.assertRaises(ValueError):
                selected_sheet_frames(object())

    def test_sheet_path_carries_the_session_id(self):
        path = frame_sheet_path(Path("C:/adnotari"), "abc123")

        self.assertEqual(
            path, Path("C:/adnotari") / "abc123" / "adnotare_abc123.csv",
        )

    def test_only_classes_are_listed_with_romanian_label(self):
        concepts = [
            OntologyConcept(
                iri="https://example.test/o#Ou",
                kinds=[ConceptKind.CLASS],
                labels=[
                    OntologyText("Egg", "en"),
                    OntologyText("Ou", "ro"),
                ],
            ),
            OntologyConcept(
                iri="https://example.test/o#ou_1",
                kinds=[ConceptKind.INDIVIDUAL],
            ),
        ]

        classes = ontology_classes(concepts)

        self.assertEqual(
            classes, (("Ou", "Ou", "https://example.test/o#Ou"),),
        )

    def test_sheet_has_one_row_per_frame_and_is_not_overwritten(self):
        frames = (
            SheetFrame("a.jpeg", "image_a", Path("C:/cadre/a.jpeg")),
            SheetFrame("b.jpeg", "image_b", Path("C:/cadre/b.jpeg")),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "adnotare.csv"
            write_frame_sheet(frames, path)

            with path.open(encoding="utf-8-sig", newline="") as handle:
                table = list(csv.reader(handle, delimiter=";"))

            with self.assertRaises(FileExistsError):
                write_frame_sheet(frames, path)

        self.assertEqual(table[0], list(FRAME_SHEET_COLUMNS))
        self.assertEqual(table[1][0], "a.jpeg")
        self.assertEqual(table[1][1:4], ["", "", ""])
        self.assertEqual(table[1][4], "image_a")
        self.assertEqual(len(table), 3)


if __name__ == "__main__":
    unittest.main()