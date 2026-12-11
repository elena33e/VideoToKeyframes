"""Validarea foii de adnotare a cadrelor."""

import tempfile
import unittest
from pathlib import Path

from evaluation.frame_gold import (
    image_sha256,
    read_class_list,
    read_frame_sheet,
)


FRAMES = ("image_a", "image_b", "image_c")
CLASSES = {
    "Ou": "https://example.test/o#Ou",
    "Chisita": "https://example.test/o#Chisita",
}
HEADER = "frame;class;object_id;note;frame_id;image_path\n"


def write(directory, name, text):
    path = Path(directory) / name
    path.write_text(text, encoding="utf-8-sig")
    return path


class FrameGoldTest(unittest.TestCase):
    def read(self, text):
        with tempfile.TemporaryDirectory() as directory:
            path = write(directory, "adnotare.csv", text)
            return read_frame_sheet(path, FRAMES, CLASSES)

    def test_objects_empty_frames_and_unannotated_frames(self):
        gold = self.read(
            HEADER
            + "a.jpeg;Ou;ou1;;image_a;C:/a.jpeg\n"
            + "a.jpeg;Chisita;ch1;?în fundal;image_a;C:/a.jpeg\n"
            + "a.jpeg;;;;image_a;C:/a.jpeg\n"
            + "b.jpeg;-;;;image_b;C:/b.jpeg\n"
            + "c.jpeg;;;;image_c;C:/c.jpeg\n"
        )

        self.assertEqual(gold.annotated_frame_ids, ("image_a", "image_b"))
        self.assertEqual(len(gold.objects), 2)
        self.assertEqual(gold.objects[0].class_iri, CLASSES["Ou"])
        self.assertEqual(gold.objects[0].frame, "a.jpeg")
        self.assertFalse(gold.objects[0].optional)
        self.assertTrue(gold.objects[1].optional)
        self.assertEqual(gold.objects[1].line, 3)

    def test_all_errors_are_reported_together(self):
        with self.assertRaises(ValueError) as raised:
            self.read(
                HEADER
                + "x.jpeg;Ou;ou1;;image_x;\n"
                + "a.jpeg;Vas;v1;;image_a;\n"
                + "a.jpeg;Ou;;;image_a;\n"
                + "b.jpeg;Ou;ou1;;image_b;\n"
                + "b.jpeg;Ou;ou1;;image_b;\n"
            )

        message = str(raised.exception)
        self.assertIn("Linia 2", message)
        self.assertIn("Linia 3", message)
        self.assertIn("Linia 4", message)
        self.assertIn("Linia 6", message)

    def test_row_without_frame_id_is_rejected(self):
        with self.assertRaises(ValueError) as raised:
            self.read(HEADER + "a.jpeg;Ou;ou1;;;\n")

        self.assertIn("frame_id", str(raised.exception))

    def test_empty_mark_with_objects_is_rejected(self):
        with self.assertRaises(ValueError):
            self.read(
                HEADER
                + "a.jpeg;-;;;image_a;\n"
                + "a.jpeg;Ou;ou1;;image_a;\n"
            )

    def test_comma_separated_sheet_is_rejected_with_a_hint(self):
        with self.assertRaises(ValueError) as raised:
            self.read(
                "frame,class,object_id,note,frame_id,image_path\n"
                "a.jpeg,Ou,ou1,,image_a,\n"
            )

        self.assertIn("separatorul", str(raised.exception))

    def test_class_list_maps_names_to_iris(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write(
                directory, "clase.csv",
                "class;label;iri\nOu;Ou;https://example.test/o#Ou\n",
            )
            classes = read_class_list(path)

        self.assertEqual(classes, {"Ou": "https://example.test/o#Ou"})


    def write_images(self, directory):
        first = Path(directory) / "a.jpeg"
        second = Path(directory) / "b.jpeg"
        first.write_bytes(b"imaginea a")
        second.write_bytes(b"imaginea b")
        return first, second

    def test_frames_are_matched_by_image_content(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = self.write_images(directory)
            mapping = {
                image_sha256(first): "image_a",
                image_sha256(second): "image_b",
            }
            path = write(
                directory, "adnotare.csv",
                HEADER
                + f"a.jpeg;Ou;ou1;;image_din_alta_sesiune;{first}\n"
                + f"b.jpeg;-;;;;{second}\n",
            )
            gold = read_frame_sheet(path, FRAMES, CLASSES, frame_id_by_image=mapping)

        self.assertEqual(gold.annotated_frame_ids, ("image_a", "image_b"))
        self.assertEqual(gold.objects[0].frame_id, "image_a")
        self.assertEqual(gold.image_paths["image_a"], str(first))

    def test_image_outside_the_session_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = self.write_images(directory)
            mapping = {image_sha256(first): "image_a"}
            path = write(
                directory, "adnotare.csv",
                HEADER + f"b.jpeg;Ou;ou1;;image_a;{second}\n",
            )
            with self.assertRaises(ValueError) as raised:
                read_frame_sheet(path, FRAMES, CLASSES, frame_id_by_image=mapping)

        self.assertIn("nu aparține", str(raised.exception))

    def test_missing_image_file_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write(
                directory, "adnotare.csv",
                HEADER + f"a.jpeg;Ou;ou1;;image_a;{Path(directory) / 'lipsa.jpeg'}\n",
            )
            with self.assertRaises(ValueError) as raised:
                read_frame_sheet(path, FRAMES, CLASSES, frame_id_by_image={})

        self.assertIn("nu poate fi citită", str(raised.exception))


    def test_values_column_is_read_when_present(self):
        gold = self.read(
            "frame;class;object_id;note;frame_id;image_path;valori\n"
            "a.jpeg;Ou;ou1;;image_a;;Rosu_R, Rosu_G\n"
            "a.jpeg;Chisita;ch1;;image_a;;\n"
        )

        self.assertEqual(gold.objects[0].values, ("Rosu_R", "Rosu_G"))
        self.assertEqual(gold.objects[1].values, ())


    def test_question_mark_marks_unknown_values(self):
        gold = self.read(
            "frame;class;object_id;note;frame_id;image_path;valori\n"
            "a.jpeg;Ou;ou1;;image_a;;?\n"
        )

        self.assertTrue(gold.objects[0].values_unknown)
        self.assertEqual(gold.objects[0].values, ())


if __name__ == "__main__":
    unittest.main()