"""Textul observației afișat la revizie, fără fereastră Tkinter."""

import unittest
import tempfile
from pathlib import Path
from PIL import Image
from gui.ontology.review import (
    _source_text,
    entity_text,
    frame_preview,
    frames_strip,
)


def make_observation():
    return {
        "description": "Un ou pe masă.",
        "entities": [
            {
                "id": "e1",
                "name": "Ou",
                "characteristics": [
                    {"name": "culoare", "value": "roșu", "uncertain": False},
                    {"name": "formă", "value": "ovală", "uncertain": True},
                ],
                "location": "centru",
                "visibility": "clear",
            },
            {
                "id": "e2",
                "name": "Vas",
                "characteristics": [],
                "features": ["din lut", "vechi"],
                "location": "stânga",
                "visibility": "partial",
                "uncertain": True,
            },
        ],
        "relations": [],
        "actions": [],
        "visible_text": [],
        "uncertainties": [],
    }


class SourceTextTest(unittest.TestCase):
    def test_source_text_is_unchanged(self):
        expected_lines = [
            "Un ou pe masă.",
            "",
            "Obiecte",
            "• Ou",
            "  culoare: roșu",
            "  formă: ovală (incert)",
            "  Poziție: centru · Vizibilitate: clear (nemarcat)",
            "",
            "Relații",
            "",
            "Acțiuni",
            "",
            "Ipoteze de verificat",
            "• Vas",
            "  Descriere din raportul vechi: din lut; vechi",
            "  Poziție: stânga · Vizibilitate: partial",
        ]
        expected = "\n".join(expected_lines)

        text = _source_text(make_observation())

        self.assertEqual(text, expected)

class EntityTextTest(unittest.TestCase):
        def test_characteristics_and_position(self):
            entity = make_observation()["entities"][0]

            text = entity_text(entity)

            expected_lines = [
                "Ou",
                "  culoare: roșu",
                "  formă: ovală (incert)",
                "  Poziție: centru · Vizibilitate: clear",
            ]
            self.assertEqual(text, "\n".join(expected_lines))

        def test_legacy_features_come_before_position(self):
            entity = make_observation()["entities"][1]

            text = entity_text(entity)

            expected_lines = [
                "Vas",
                "  Descriere din raportul vechi: din lut; vechi",
                "  Poziție: stânga · Vizibilitate: partial",
            ]
            self.assertEqual(text, "\n".join(expected_lines))

        def test_entity_without_characteristics_key(self):
            entity = {
                "id": "e3",
                "name": "Farfurie",
                "location": "dreapta",
                "visibility": "unclear",
            }

            text = entity_text(entity)

            self.assertEqual(
                text,
                "Farfurie\n  Poziție: dreapta · Vizibilitate: unclear",
            )


class FramePreviewTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_large_image_is_reduced_to_fit(self):
        path = self.folder / "cadru.png"
        Image.new("RGB", (800, 600), "red").save(path)

        preview = frame_preview(path, (420, 300))

        self.assertEqual(preview.size, (400, 300))

    def test_missing_path_or_file_gives_none(self):
        self.assertIsNone(frame_preview(None, (420, 300)))
        self.assertIsNone(
            frame_preview(self.folder / "lipsa.png", (420, 300)),
        )

    def test_file_that_is_not_an_image_gives_none(self):
        path = self.folder / "fals.png"
        path.write_text("nu este imagine", encoding="utf-8")

        self.assertIsNone(frame_preview(path, (420, 300)))


class FramesStripTest(unittest.TestCase):
    BACKGROUND = (43, 43, 43)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def make_image(self, name, color):
        path = self.folder / name
        Image.new("RGB", (800, 600), color).save(path)
        return path

    def test_two_frames_go_side_by_side(self):
        red = self.make_image("rosu.png", (200, 0, 0))
        blue = self.make_image("albastru.png", (0, 0, 200))
        items = [("cadrul 1", red), ("cadrul 2", blue)]

        strip = frames_strip(items, (420, 300))

        self.assertEqual(strip.size, (420, 300))
        self.assertEqual(strip.getpixel((105, 150)), (200, 0, 0))
        self.assertEqual(strip.getpixel((315, 150)), (0, 0, 200))

    def test_five_frames_use_three_columns_and_leave_the_last_tile_empty(self):
        colors = [
            (200, 0, 0),
            (0, 200, 0),
            (0, 0, 200),
            (200, 200, 0),
            (0, 200, 200),
        ]
        items = []
        for number, color in enumerate(colors, start=1):
            path = self.make_image(f"cadru{number}.png", color)
            items.append((f"cadrul {number}", path))

        strip = frames_strip(items, (420, 300))

        self.assertEqual(strip.size, (420, 300))
        self.assertEqual(strip.getpixel((70, 75)), colors[0])
        self.assertEqual(strip.getpixel((350, 75)), colors[2])
        self.assertEqual(strip.getpixel((210, 225)), colors[4])
        self.assertEqual(strip.getpixel((350, 225)), self.BACKGROUND)

    def test_unreadable_frame_keeps_its_place_empty(self):
        broken = self.folder / "fals.png"
        broken.write_text("nu este imagine", encoding="utf-8")
        blue = self.make_image("albastru.png", (0, 0, 200))
        items = [("cadrul 1", broken), ("cadrul 2", blue)]

        strip = frames_strip(items, (420, 300))

        self.assertEqual(strip.getpixel((105, 150)), self.BACKGROUND)
        self.assertEqual(strip.getpixel((315, 150)), (0, 0, 200))

    def test_no_readable_frame_gives_none(self):
        missing = self.folder / "lipsa.png"
        items = [("cadrul 1", missing), ("cadrul 2", None)]

        self.assertIsNone(frames_strip(items, (420, 300)))
        self.assertIsNone(frames_strip([], (420, 300)))

    def test_each_tile_has_its_label(self):
        red = self.make_image("rosu.png", (200, 0, 0))
        blue = self.make_image("albastru.png", (0, 0, 200))
        items = [("cadrul 1", red), ("cadrul 2", blue)]

        strip = frames_strip(items, (420, 300))

        first_label = strip.crop((0, 0, 100, 20))
        second_label = strip.crop((210, 0, 310, 20))
        self.assertGreater(first_label.getextrema()[0][1], 128)
        self.assertGreater(second_label.getextrema()[0][1], 128)


if __name__ == "__main__":
    unittest.main()