"""Synthetic complete R12 import; no production fixture, CAM, or device involved."""
import asyncio
from math import atan, degrees
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving import storage
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Arc, Circle, Line, Polyline, Vertex, arc_span, bulge_span


def synthetic_r12(path):
    doc = ezdxf.new("R12")
    for name, color in (("Ink", 2), ("Bend", 4), ("Stock", 6), ("Notes", 3)):
        doc.layers.new(name, dxfattribs={"color": color})
    doc.layers.get("Bend").lock()
    doc.layers.get("Stock").freeze()
    doc.layers.get("Notes").off()
    m = doc.modelspace()
    m.add_polyline2d([(-31.125, 4.5, -1), (-21.125, 4.5, 0.5)], format="xyb", dxfattribs={"layer": "Ink"})
    m.add_arc((-26, 12), 2.25, 345, 25, dxfattribs={"layer": "Bend"})
    m.add_line((-22, 15.5), (-14, 22.75), dxfattribs={"layer": "Ink", "color": 5})
    m.add_polyline2d([(53.25, -16, 0), (66.875, -16, 0.25), (63.5, -5, 2)],
                     format="xyb", close=True, dxfattribs={"layer": "Stock", "flags": 128})
    m.add_arc((61, -11), 1.75, 25, 345, dxfattribs={"layer": "Bend"})
    m.add_arc((65, -12), 0.75, 45, 405, dxfattribs={"layer": "Stock"})
    m.add_circle((62.5, -7), 0.625, dxfattribs={"layer": "Notes"})
    doc.saveas(path)


class R12CompleteImportTests(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        self.path = self.root / "separated.dxf"
        synthetic_r12(self.path)

    def assert_geometry(self, drawing):
        shapes = [e.geometry for e in drawing.entities]
        self.assertEqual([e.layer for e in drawing.entities], ["Ink", "Bend", "Ink", "Stock", "Bend", "Stock", "Notes"])
        self.assertEqual(shapes, [
            Polyline((Vertex(-31.125, 4.5, -1), Vertex(-21.125, 4.5, .5)), False),
            Arc((-26, 12), 2.25, 345, 25),
            Line((-22, 15.5), (-14, 22.75)),
            Polyline((Vertex(53.25, -16), Vertex(66.875, -16, .25), Vertex(63.5, -5, 2)), True),
            Arc((61, -11), 1.75, 25, 345),
            Arc((65, -12), .75, 45, 405),
            Circle((62.5, -7), .625),
        ])
        self.assertEqual(drawing.entities[2].color, 5)
        self.assertEqual((len(list(shapes[0].segments())), len(list(shapes[3].segments()))), (1, 3))
        self.assertEqual(bulge_span(*next(shapes[0].segments())).sweep, -180)
        close = list(shapes[3].segments())[-1]
        self.assertEqual((close[0].xy, close[1].xy), ((63.5, -5), (53.25, -16)))
        self.assertAlmostEqual(bulge_span(*close).sweep, degrees(4 * atan(2)))
        self.assertEqual([arc_span(shapes[i]).sweep for i in (1, 4, 5)], [40, 320, 360])
        self.assertEqual(arc_span(shapes[1]).at(0), (-23.75, 12))
        self.assertEqual(arc_span(shapes[5]).start, 45)
        layers = {layer.name: layer for layer in drawing.layers}
        self.assertTrue(layers["Bend"].locked)
        self.assertTrue(layers["Stock"].frozen)
        self.assertTrue(layers["Notes"].off)
        self.assertEqual(drawing.groups, ())
        self.assertEqual(drawing.cam_operations, ())
        source, = drawing.sources
        self.assertEqual((source.kind, source.source_unit, source.unit_basis), ("dxf", "mm", "explicit"))
        self.assertEqual(source.to_project_mm, (1, 0, 0, 0, 1, 0))
        self.assertEqual(source.entity_ids, tuple(e.id for e in drawing.entities))

    def test_preserves_order_absolute_frames_signed_bulges_layers_and_reopen(self):
        c = Commands()
        before = c.guard()
        original = self.path.read_bytes()
        with self.assertRaises(WorkbenchError) as raised:
            c.import_dxf(self.path, preserve_layer_state=True, **before)
        self.assertEqual(raised.exception.code, "UNIT_REQUIRED")
        self.assertEqual(c.guard(), before)
        preflight = c.preflight_dxf(self.path, "mm", preserve_layer_state=True)
        self.assertEqual((preflight["modelspace_count"], preflight["accepted_count"], preflight["paperspace_count"]),
                         (7, 7, 0))
        self.assertTrue(preflight["ready_to_import"])
        opened = c.import_dxf(self.path, source_unit="mm", preserve_layer_state=True, **before)
        self.assertEqual(opened["entity_count"], 7)
        self.assert_geometry(c.document.drawing)
        target = self.root / "copy.cad.json"
        c.save_project_as(target, **c.guard())
        self.assertEqual(storage.read_project(target), c.document.drawing)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(set(self.root.iterdir()), {self.path, target})

    def test_unknown_type_ambiguous_vertex_nonplanar_and_precision_loss_are_located(self):
        def flagged(m):
            p = m.add_polyline2d([(0, 0), (7, 2)])
            p.vertices[1].dxf.flags = 16

        def fitted(m):
            p = m.add_polyline2d([(0, 0), (7, 2)])
            p.dxf.smooth_type = 8

        for name, add, detail in (
            ("unsupported", lambda m: m.add_text("known but unsupported"), "TEXT"),
            ("flags", flagged, "第 2 个 R12 顶点"),
            ("fitted", fitted, "曲面拟合"),
            ("z", lambda m: m.add_line((0, 0, 5e-10), (7, 2)), "非零 Z"),
            ("circle", lambda m: m.add_circle((2**60, 12), 1), "无法表示"),
            ("arc", lambda m: m.add_arc((2, 3), 1, 31, 31), "非零角差"),
            ("nan", lambda m: m.add_line((float("nan"), 0), (3, 2)), "有限"),
            ("tiny-bulge", lambda m: m.add_polyline2d([(0, 0, 1e-16), (7, 2, 0)], format="xyb"), "凸度"),
        ):
            with self.subTest(name=name):
                doc = ezdxf.new("R12")
                doc.modelspace().add_line((1, 2), (3, 4))
                add(doc.modelspace())
                bad = self.root / f"{name}.dxf"
                doc.saveas(bad)
                c = Commands()
                c.import_dxf(self.path, source_unit="mm", preserve_layer_state=True, **c.guard())
                c.select_entities([c.document.drawing.entities[0].id])
                baseline = (c.get_document(), c.document.drawing, c.document.selection)
                snapshot = bad.read_bytes()
                report = c.preflight_dxf(bad, "mm")
                self.assertFalse(report["ready_to_import"])
                self.assertEqual(report["accepted_count"], 1)
                row, = report["issues"]
                self.assertEqual(row["modelspace_index"], 2)
                with self.assertRaises(WorkbenchError) as raised:
                    c.import_dxf(bad, source_unit="mm", **c.guard())
                self.assertEqual(raised.exception.code, "UNSUPPORTED_GEOMETRY")
                self.assertIn("#2", str(raised.exception))
                self.assertIn(detail, str(raised.exception))
                self.assertEqual((c.get_document(), c.document.drawing, c.document.selection), baseline)
                self.assertEqual(bad.read_bytes(), snapshot)

    def test_paperspace_cannot_be_silently_dropped_and_scheme_conflicts_reject(self):
        doc = ezdxf.readfile(self.path)
        doc.paperspace().add_line((1, 2), (3, 5))
        path = self.root / "paper.dxf"
        doc.saveas(path)
        c = Commands()
        report = c.preflight_dxf(path, "mm", preserve_layer_state=True)
        self.assertEqual(report["paperspace_count"], 1)
        self.assertEqual(report["accepted_count"], 7)
        self.assertFalse(report["ready_to_import"])
        guard = c.guard()
        with self.assertRaises(WorkbenchError) as raised:
            c.import_dxf(path, source_unit="mm", preserve_layer_state=True, **guard)
        self.assertEqual(raised.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertIn("图纸空间", str(raised.exception))

        # Header declarations on newer files still take precedence; no S10 unit fallback.
        other = self.root / "declared_inch.dxf"
        inches = ezdxf.new("R2000", units=1)
        inches.modelspace().add_line((1, 2), (3, 5))
        inches.saveas(other)
        report = c.preflight_dxf(other, "mm")
        self.assertEqual(report["units"]["error"]["code"], "UNIT_MISMATCH")
        with self.assertRaises(WorkbenchError) as wrong:
            c.import_dxf(other, source_unit="mm", **guard)
        self.assertEqual(wrong.exception.code, "UNIT_MISMATCH")
        self.assertEqual(c.guard(), guard)

    def test_desktop_preflight_explicit_mm_and_strict_mcp_import_agree(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QFileDialog, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        try:
            desktop_guard = w.commands.guard()
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "DXF")):
                next(a for a in w.actions() if a.text() == "预检 DXF…").trigger()
            dlg = w._operation_form
            confirm = dlg.findChild(QPushButton, "dxfPreflightImport")
            self.assertFalse(confirm.isEnabled())
            combo = dlg.findChild(QComboBox, "dxfPreflightUnit")
            self.assertIsNone(combo.currentData())
            combo.setCurrentIndex(combo.findData("mm"))
            self.assertEqual(w.commands.guard(), desktop_guard)
            dlg.findChild(QPushButton, "dxfPreflightInspect").click()
            self.assertTrue(confirm.isEnabled())
            confirm.click()
            self.assert_geometry(w.commands.document.drawing)

            c = Commands()
            async def run():
                def invoke(ws, name, args):
                    return {"ok": True, "result": c.call_local(name, args, ws)}
                with patch("engraving.mcp_bridge.request_tool", side_effect=invoke):
                    server = make_server(self.root)
                    kwargs = dict(path=self.path.name, source_unit="mm", preserve_layer_state=True)
                    report = (await server.call_tool("preflight_dxf", kwargs)).structured_content["result"]
                    self.assertTrue(report["ready_to_import"])
                    result = await server.call_tool("import_dxf", kwargs | c.guard())
                    self.assertEqual(result.structured_content["result"]["entity_count"], 7)

            asyncio.run(run())
            self.assert_geometry(c.document.drawing)
        finally:
            w.hide()
            w.deleteLater()
            app.processEvents()
