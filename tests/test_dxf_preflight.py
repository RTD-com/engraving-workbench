"""Independent DXF fixtures for strict, read-only desktop and AI preflight."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_ai_2d_roundtrip import write_plate


class DxfPreflightTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "plate.dxf"
        self.c = Commands()

    def test_r12_units_counts_and_no_writes_even_with_dirty_document(self):
        write_plate(self.path)
        self.c.create_line((0, 0), (3, 1), **self.c.guard())
        before = self.c.get_document()
        original = self.path.read_bytes()
        missing = self.c.preflight_dxf(self.path)
        self.assertEqual(missing["units"]["error"]["code"], "UNIT_REQUIRED")
        self.assertTrue(missing["units"]["needs_source_unit"])
        self.assertFalse(missing["ready_to_import"])
        self.assertEqual((missing["modelspace_count"], missing["unchecked_count"]), (5, 5))
        result = self.c.preflight_dxf(self.path, "mm")
        self.assertTrue(result["ready_to_import"])
        self.assertEqual(result["dxf_version"], "AC1009")
        self.assertEqual((result["units"]["source"], result["units"]["scale_to_mm"]), ("explicit", 1))
        self.assertEqual((result["accepted_count"], result["rejected_count"], result["unchecked_count"]), (5, 0, 0))
        self.assertEqual({row["type"]: row["count"] for row in result["types"]}, {"POLYLINE": 1, "CIRCLE": 4})
        self.assertEqual({row["name"]: row["count"] for row in result["layers"]}, {"OUTLINE": 1, "HOLES": 4})
        self.assertEqual(self.c.get_document(), before)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), original)
        fresh = Commands()
        with self.assertRaises(WorkbenchError) as exc:
            fresh.import_dxf(self.path, **fresh.guard())
        self.assertEqual(exc.exception.code, "UNIT_REQUIRED")
        imported = fresh.import_dxf(self.path, source_unit="mm", **fresh.guard())
        self.assertEqual(imported["entity_count"], result["accepted_count"])

    def test_header_mismatch_visibility_and_unsupported_geometry_match_import(self):
        drawing = ezdxf.new("R2000", units=1)
        drawing.layers.new("HIDDEN").off()
        drawing.layers.new("FROZEN").freeze()
        model = drawing.modelspace()
        model.add_line((0, 0), (1, 0))
        model.add_circle((0, 0), 3, dxfattribs={"layer": "HIDDEN"})
        model.add_circle((0, 0), 4, dxfattribs={"layer": "FROZEN"})
        drawing.saveas(self.path)
        wrong = self.c.preflight_dxf(self.path, "mm", preserve_layer_state=True)
        self.assertEqual(wrong["units"]["error"]["code"], "UNIT_MISMATCH")
        with self.assertRaises(WorkbenchError) as exc:
            self.c.import_dxf(self.path, source_unit="mm", preserve_layer_state=True, **self.c.guard())
        self.assertEqual(exc.exception.code, "UNIT_MISMATCH")
        default = self.c.preflight_dxf(self.path)
        self.assertEqual((default["accepted_count"], default["rejected_count"]), (1, 2))
        self.assertFalse(default["ready_to_import"])
        preserved = self.c.preflight_dxf(self.path, preserve_layer_state=True)
        self.assertTrue(preserved["ready_to_import"])
        self.assertEqual((preserved["units"]["source"], preserved["units"]["header_code"]), ("header", 1))
        self.assertAlmostEqual(preserved["units"]["scale_to_mm"], 25.4)
        states = {row["name"]: row for row in preserved["layers"]}
        self.assertTrue(states["HIDDEN"]["off"])
        self.assertTrue(states["FROZEN"]["frozen"])
        other = Commands()
        imported = other.import_dxf(self.path, preserve_layer_state=True, **other.guard())
        self.assertEqual(imported["entity_count"], 3)

        drawing.blocks.new("PART").add_line((0, 0), (1, 0))
        model.add_blockref("PART", (0, 0))
        model.add_line((0, 0, 1), (1, 0, 1))
        model.add_line((0, 0), (1, 0), dxfattribs={"invisible": 1})
        drawing.saveas(self.path)
        result = self.c.preflight_dxf(self.path, preserve_layer_state=True)
        self.assertEqual([row["modelspace_index"] for row in result["issues"]], [4, 5, 6])
        self.assertEqual([row["reason"] for row in result["issues"]], ["UNSUPPORTED_TYPE", "NOT_IMPORTABLE", "NOT_IMPORTABLE"])
        self.assertIn("非零 Z", result["issues"][1]["message"])
        self.assertFalse(result["ready_to_import"])
        before = self.c.get_document()
        with self.assertRaises(WorkbenchError) as exc:
            self.c.import_dxf(self.path, preserve_layer_state=True, **self.c.guard())
        self.assertEqual(exc.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertEqual(self.c.get_document(), before)

    def test_report_caps_and_workspace_validation(self):
        drawing = ezdxf.new("R2000", units=4)
        for i in range(38):
            layer = f"LAYER{i:02}"
            drawing.layers.new(layer)
            drawing.modelspace().add_text("not supported", dxfattribs={"layer": layer})
        drawing.modelspace().add_text("not supported", dxfattribs={"layer": "LAYER00"})
        drawing.saveas(self.path)
        r = self.c.call_local("preflight_dxf", {"path": self.path.name}, self.root)
        self.assertFalse(r["ready_to_import"])
        self.assertEqual((r["modelspace_count"], r["rejected_count"]), (39, 39))
        self.assertEqual((len(r["issues"]), r["unlisted_issue_count"]), (20, 19))
        self.assertEqual((len(r["layers"]), r["unlisted_layer_entities"]), (32, 6))
        self.assertEqual(r["layers"][0]["count"], 2)
        self.assertEqual(r["types"], [{"type": "TEXT", "count": 39}])
        for path, code in (("../outside.dxf", "PATH_OUTSIDE_WORKSPACE"), ("missing.dxf", "FILE_NOT_FOUND")):
            with self.subTest(path=path), self.assertRaises(WorkbenchError) as exc:
                self.c.call_local("preflight_dxf", {"path": path}, self.root)
            self.assertEqual(exc.exception.code, code)
        invalid = self.root / "invalid.dxf"
        invalid.write_text("invalid", encoding="ascii")
        with self.assertRaises(WorkbenchError) as exc:
            self.c.preflight_dxf(invalid)
        self.assertEqual(exc.exception.code, "INVALID_FILE")

    def test_desktop_reports_same_as_mcp_and_unit_change_never_imports(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QComboBox, QPlainTextEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        write_plate(self.path)
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        try:
            c = window.commands
            c.create_line((0, 0), (2, 3), **c.guard())
            before = c.get_document()
            original = self.path.read_bytes()

            async def request(unit):
                with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                           {"ok": True, "result": c.call_local(tool, args, ws)}):
                    return (await make_server(self.root).call_tool("preflight_dxf", {
                        "path": self.path.name, "source_unit": unit, "preserve_layer_state": True}
                    )).structured_content["result"]

            self.assertFalse(asyncio.run(request(None))["ready_to_import"])
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "DXF")):
                next(a for a in window.actions() if a.text() == "预检 DXF…").trigger()
            dlg = window._operation_form
            report = dlg.findChild(QPlainTextEdit, "dxfPreflightReport")
            self.assertIn("UNIT_REQUIRED", report.toPlainText())
            self.assertTrue(report.isReadOnly())
            combo = dlg.findChild(QComboBox, "dxfPreflightUnit")
            combo.setCurrentIndex(combo.findData("mm"))
            self.assertNotIn("UNIT_REQUIRED", report.toPlainText())
            next(b for b in dlg.findChildren(QPushButton) if b.text() == "重新预检").click()
            expected = asyncio.run(request("mm"))
            self.assertTrue(expected["ready_to_import"])
            self.assertIn(f"可导入 {expected['accepted_count']}", report.toPlainText())
            for row in expected["layers"]:
                self.assertIn(f"{row['name']}：{row['count']}", report.toPlainText())
            self.assertEqual(c.get_document(), before)
            self.assertEqual(self.path.read_bytes(), original)
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()
