"""Public tutorial C controls for local execution, not installed-client evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from engraving import dimension_records, storage
from engraving.commands import Commands
from engraving.document import Document, WorkbenchError
from engraving.geometry import Line, Polyline


FINISHED = Path(__file__).resolve().parents[1] / "examples/a513-practice-c-finished.cad.json"
CORNERS = ((0, 0), (54, 0), (54, 18), (28, 18), (28, 36), (0, 36))


class CompletePractice(unittest.TestCase):
    def check_geometry(self, drawing):
        items = {e.layer: e.geometry for e in drawing.entities}
        outline, tick = items["frame"], items["tick"]
        self.assertIsInstance(outline, Polyline)
        self.assertTrue(outline.closed)
        self.assertEqual(tuple(v.xy for v in outline.vertices), CORNERS)
        self.assertTrue(all(v.bulge == 0 for v in outline.vertices))
        self.assertIsInstance(tick, Line)
        self.assertEqual((tick.start, tick.end), ((8, 4), (11, 8)))

    def test_final_native_project_reopens_with_real_text_and_live_measurement(self):
        original = FINISHED.read_bytes()
        with TemporaryDirectory() as temp:
            saved = Path(temp) / "repeat.cad.json"
            first = storage.read_project(FINISHED)
            storage.save_project(first, saved)
            for drawing in (first, storage.read_project(saved)):
                self.check_geometry(drawing)
                self.assertEqual(len(drawing.entities), 3)
                by_id = {e.id: e for e in drawing.entities}
                legend = by_id["practice-c-label"].geometry
                self.assertEqual((legend.anchor_mm, legend.text, legend.direction),
                                 ((6, 30), "C3\n12", "horizontal"))
                self.assertEqual((legend.height_mm, legend.letter_spacing_mm, legend.line_spacing_mm),
                                 (3, 0.5, 1))
                self.assertEqual(legend.layout_box_mm(), (6, 23, 12.5, 30))
                self.assertEqual(legend.font_family, "Segoe UI")
                self.assertIsNone(legend.fallback_family)
                dimension, = drawing.dimensions
                self.assertEqual((dimension.ids, dimension.placement_mm, dimension.prefix),
                                 (("practice-c-mark",), (13, 10), "样线"))
                result = dimension_records.project(dimension, by_id)
                self.assertEqual((result["state"], result["measurement"]["value"]), ("current", 5.0))
                self.assertFalse(drawing.cam_operations)
        self.assertEqual(FINISHED.read_bytes(), original)

    def test_refuse_full_dxf_and_verify_only_requested_geometry_roundtrips(self):
        drawing = storage.read_project(FINISHED)
        c = Commands()
        c.document = Document(drawing)
        with TemporaryDirectory() as temp:
            output = Path(temp) / "geometry-only.dxf"
            r = c.review_file_exchange(**c.guard())["r12"]
            self.assertIn("EDITABLE_TEXT", {b["code"] for b in r["blockers"]})
            with self.assertRaises(WorkbenchError):
                c.export_dxf(output, expected_exchange_review=r["review_key"], **c.guard())
            self.assertFalse(output.exists())
            layers = ["frame", "tick"]
            r = c.review_file_exchange(layer_names=layers, **c.guard())["r12"]
            self.assertFalse(r["blockers"])
            self.assertIn("dimensions", {loss["code"] for loss in r["losses"]})
            c.export_dxf(output, layer_names=layers, expected_exchange_review=r["review_key"], **c.guard())
            with self.assertRaises(WorkbenchError) as ctx:
                storage.read_dxf(output)
            self.assertEqual(ctx.exception.code, "UNIT_REQUIRED")
            copy = storage.read_dxf(output, source_unit="mm", preserve_layer_state=True)
            self.assertEqual(len(copy.entities), 2)
            self.check_geometry(copy)
            self.assertFalse(copy.dimensions)
            self.assertIs(c.document.drawing, drawing)
