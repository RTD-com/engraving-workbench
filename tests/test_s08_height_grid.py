"""Synthetic height grid capture, persistence and user-entry checks."""

import asyncio
from base64 import b64decode, b64encode
from dataclasses import replace
import json
from math import copysign
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtWidgets import QApplication, QComboBox, QFileDialog, QLineEdit, QPlainTextEdit, QPushButton

from engraving import storage
from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import Drawing, WorkbenchError
from engraving.height_grid import DESIGN_Z, SOURCE_Z, HeightGrid
from engraving.jdp_sections import inspect_jdp_relief_grid, read_jdp_height_grid
from engraving.mcp_bridge import make_server
from test_s07_jdp_sections import edge, framed


VALUES = (6.5, -0.0, -8.25, 20.5, 14.125, 3.75)
ELEVATIONS = pack("<6f", *VALUES)
COLORS = bytes([197, 19, 26, 90, 171, 33, 120, 14, 55, 6, 8, 132, 61, 73, 71, 19, 62, 92])


def grid_payload(nx=2, ny=3, *, origin=(9.25, -14.5), pitch=(.375, 1.75),
                 elevations=ELEVATIONS, colors=COLORS):
    count = nx * ny
    return (bytes(20) + pack("<ffIIffI", *pitch, nx, ny, *origin, count)
            + elevations + pack("<I", 5001) + colors)


def bundled():
    return framed([("Drawings", [("line", *edge(27))]), ("Relief", [
        ("narrow", 256, grid_payload()),
        ("wide", 256, grid_payload(3, 2, origin=(-12, 19), pitch=(1.5, .5))),
    ])])


class S08HeightGridTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.source = self.root / "toy-grids.jdp"
        self.raw, self.positions = bundled()
        self.source.write_bytes(self.raw)
        self.c = Commands()

    def capture(self, index=0, **fields):
        return self.c.import_jdp_height_grid(self.source, index, **self.c.guard(), **fields)["height_grid"]

    def test_append_two_grids_preserves_exact_data_origin_axes_and_declared_z(self):
        first = self.capture(name="原高度")
        second = self.capture(1, name="参考平面", z_datum_mm=-12.75)
        self.assertEqual((first["nx"], first["ny"], first["origin_xy_mm"], first["pitch_xy_mm"],
                          first["last_xy_mm"]), (2, 3, [9.25, -14.5], [.375, 1.75], [9.625, -11]))
        self.assertEqual((second["nx"], second["ny"], second["last_xy_mm"]), (3, 2, [-9, 19.5]))
        self.assertEqual((first["z_basis"], first["z_datum_mm"], second["z_basis"], second["z_datum_mm"]),
                         (SOURCE_Z, None, DESIGN_Z, -12.75))
        self.assertEqual(first["z_range_mm"], [-8.25, 20.5])
        self.assertEqual(first["color_layout"], "raw_triplets_unverified")
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(tuple(grid.elevations for grid in self.c.document.drawing.height_grids),
                         (ELEVATIONS, ELEVATIONS))
        selected = self.c.get_height_grid(self.c.document.id, first["id"], offset=1, limit=3)
        raw = inspect_jdp_relief_grid(self.source, 0, offset=1, limit=3)
        self.assertEqual(selected["samples"], raw["samples"])
        self.assertEqual(copysign(1, selected["samples"][0]["z_mm"]), -1)
        self.assertEqual([sample["z_mm"] for sample in selected["samples"]], [-0.0, -8.25, 20.5])
        self.assertEqual((selected["offset"], selected["next_offset"]), (1, 4))
        self.assertEqual(self.c.document.drawing.cam_operations, ())
        self.assertEqual(self.source.read_bytes(), self.raw)

    def test_saved_grids_reopen_exactly_without_jdp_and_planar_state_is_untouched(self):
        g = self.c.guard()
        line = self.c.create_line((2, 3), (4, 5), **g)["entity_id"]
        self.c.select_entities([line])
        spec = dict(mode="on_line", tool_diameter_mm=1, depth_mm=.5, max_stepdown_mm=.5,
                    safety_z_mm=2, stock_bounds_mm=[0, 0, 20, 20])
        preview = self.c.cam_preview([line], spec, **self.c.guard())
        self.c.cam_commit([line], spec, plan_hash=preview["plan_hash"], request_id="prior-preview", **self.c.guard())
        operations = self.c.cam_list(self.c.document.id)["operations"]
        first = self.capture(z_datum_mm=.125)
        self.assertEqual(self.c.document.selection, (line,))
        self.assertEqual(self.c.get_document()["entity_count"], 1)
        self.assertEqual(self.c.cam_list(self.c.document.id)["operations"], operations)
        with self.assertRaises(WorkbenchError) as unknown:
            self.c.cam_preview([first["id"]], spec, **self.c.guard())
        self.assertEqual(unknown.exception.code, "UNKNOWN_ENTITY")
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.height_grids, ())
        self.c.redo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.height_grids[0].id, first["id"])
        name = self.root / "height-native.cad.json"
        self.c.save_project_as(name, **self.c.guard())
        grid_file = json.loads(name.read_bytes())
        self.assertEqual(grid_file["schema_version"], 9)  # Bound CAM state needs v9; the grid schema is unchanged.
        row, = grid_file["height_grids"]
        self.assertEqual(b64decode(row["elevations_base64"]), ELEVATIONS)
        self.assertEqual(b64decode(row["color_triplets_base64"]), COLORS)
        self.assertEqual(row["color_marker_raw"], 5001)
        drawing = self.c.document.drawing
        self.source.unlink()
        c2 = Commands()
        c2.open_project(name, **c2.guard())
        self.assertEqual(c2.document.drawing, drawing)
        self.assertEqual(c2.cam_list(c2.document.id)["operations"], operations)
        self.assertEqual(c2.get_height_grid(c2.document.id, first["id"])["samples"][-1]["z_mm"], 3.75)
        out = self.root / "planar.dxf"
        with self.assertRaisesRegex(WorkbenchError, "R12 不保存高度网格"):
            c2.export_dxf(out, **c2.guard())
        self.assertFalse(out.exists())
        self.assertEqual(c2.export_dxf(out, layer_names=["0"], **c2.guard())["entity_count"], 1)
        self.assertEqual(c2.document.drawing, drawing)

    def test_native_without_color_and_legacy_file_without_grids(self):
        plain = self.root / "old.cad.json"
        self.c.create_line([0, 0], [3, 5], **self.c.guard())
        self.c.save_project_as(plain, **self.c.guard())
        old = json.loads(plain.read_bytes())
        self.assertEqual(old["schema_version"], 2)
        self.assertNotIn("height_grids", old)
        self.assertEqual(storage.read_project(plain).height_grids, ())
        colorless = HeightGrid("plain-grid", "No color", 1, 2, (0, 1), (2, 1), pack("<2f", -0.0, 3))
        native = self.root / "no-color.cad.json"
        storage.save_project(Drawing(height_grids=(colorless,)), native)
        self.assertEqual(storage.read_project(native).height_grids, (colorless,))
        self.assertIsNone(colorless.page(0, 1)["samples"][0]["color_bytes"])
        self.assertNotIn(repr(colorless.elevations), repr(colorless))

    def test_malformed_native_rows_and_conflicting_ids_leave_open_doc_unchanged(self):
        self.capture()
        target = self.root / "bad.cad.json"
        self.c.save_project_as(target, **self.c.guard())
        valid = target.read_bytes()
        before = self.c.get_document()
        transforms = {
            "downgrade": lambda d: d.update(schema_version=5),
            "boolean size": lambda d: d["height_grids"][0].update(nx=True),
            "wrong data length": lambda d: d["height_grids"][0].update(elevations_base64="AA=="),
            "invalid color": lambda d: d["height_grids"][0].update(color_triplets_base64="!" * 24),
            "nonfinite height": lambda d: d["height_grids"][0].update(
                elevations_base64=b64encode(pack("<f", float("inf")) + ELEVATIONS[4:]).decode()),
            "datum rules": lambda d: d["height_grids"][0].update(z_datum_mm=0),
            "collapsed x": lambda d: d["height_grids"][0].update(origin_xy_mm=[2**55, 1]),
            "duplicate id": lambda d: d["height_grids"].append(d["height_grids"][0]),
            "unknown field": lambda d: d["height_grids"][0].update(note="not schema"),
        }
        for title, change in transforms.items():
            with self.subTest(title=title):
                data = json.loads(valid)
                change(data)
                target.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(WorkbenchError):
                    self.c.open_project(target, **self.c.guard())
                self.assertEqual(self.c.get_document(), before)
        # Repeated keys are refused before applying any new object.
        needle = b'"nx": 2'
        target.write_bytes(valid.replace(needle, needle + b', "nx":2', 1))
        with self.assertRaisesRegex(WorkbenchError, "重复"):
            self.c.open_project(target, **self.c.guard())
        self.assertEqual(self.c.get_document(), before)

    def test_nonfinite_source_budget_stale_guard_and_workspace_fail_atomically(self):
        self.capture()
        before = self.c.get_document()
        with patch("engraving.commands.MAX_HEIGHT_SAMPLES", 10):
            with self.assertRaisesRegex(WorkbenchError, "剩余采样容量") as budget:
                self.capture(1)
            self.assertEqual(budget.exception.code, "HEIGHT_GRID_LIMIT")
        broken = bytearray(self.raw)
        position = self.positions["wide"]
        pack_into("<I", broken, position + 84 + 20, 0x7f800000)
        self.source.write_bytes(broken)
        with self.assertRaisesRegex(WorkbenchError, "采样不是有限数"):
            self.capture(1)
        with self.assertRaises(WorkbenchError) as outside:
            self.c.call_local("import_jdp_height_grid", {"path": "../outside.jdp", "index": 0, **self.c.guard()}, self.root)
        self.assertEqual(outside.exception.code, "PATH_OUTSIDE_WORKSPACE")
        self.assertEqual(self.c.get_document(), before)
        self.assertEqual(self.source.read_bytes(), broken)
        self.source.write_bytes(self.raw)

        def changed(*args, **kwargs):
            got = read_jdp_height_grid(*args, **kwargs)
            self.c.create_line([2, 8], [9, 9], **self.c.guard())
            return got

        with patch("engraving.jdp_sections.read_jdp_height_grid", side_effect=changed):
            with self.assertRaises(WorkbenchError) as stale:
                self.capture(1)
        self.assertEqual(stale.exception.code, "STALE_DOCUMENT")
        self.assertEqual(self.c.get_document()["height_grid_count"], 1)
        self.assertEqual(self.c.get_document()["entity_count"], 1)

    def test_refuse_project_output_size_and_collisions_before_replacing_target(self):
        self.capture()
        native = self.root / "one.cad.json"
        self.c.save_project_as(native, **self.c.guard())
        original = native.read_bytes()
        with patch.object(storage, "_MAX_PROJECT_FILE_BYTES", 120):
            with self.assertRaisesRegex(WorkbenchError, "未覆盖目标") as big:
                storage.save_project(self.c.document.drawing, native, overwrite=True)
            self.assertEqual(big.exception.code, "PROJECT_FILE_LIMIT")
            with self.assertRaises(WorkbenchError):
                storage.read_project(native)
        self.assertEqual(native.read_bytes(), original)
        self.assertEqual(set(self.root.iterdir()), {self.source, native})
        grid, = self.c.document.drawing.height_grids
        with self.assertRaisesRegex(WorkbenchError, "重复"):
            self.c.document.edit(replace(self.c.document.drawing, height_grids=(grid, grid)))
        self.assertEqual(self.c.document.drawing.height_grids, (grid,))

    def test_mcp_uses_strict_shared_guard_and_bounded_page(self):
        async def verify():
            server = make_server(self.root)
            fields = dict(path=self.source.name, index=1, z_datum_mm=-2.5, **self.c.guard())
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, params:
                       {"ok": True, "result": self.c.call_local(name, params, ws)}):
                for bad in ({"index": True}, {"z_datum_mm": float("inf")}, {"ignore_guard": True}):
                    with self.subTest(bad=bad), self.assertRaises(ToolError):
                        await server.call_tool("import_jdp_height_grid", fields | bad)
                reply = await server.call_tool("import_jdp_height_grid", fields)
                grid = reply.structured_content["result"]["height_grid"]
                data = dict(document_id=self.c.document.id, grid_id=grid["id"], limit=2)
                page = await server.call_tool("get_height_grid", data)
                self.assertEqual(page.structured_content["result"]["next_offset"], 2)
                found = await server.call_tool("list_height_grids", {"document_id": self.c.document.id})
                self.assertEqual(found.structured_content["result"]["height_grids"], [grid])
        asyncio.run(verify())
        self.assertEqual(self.c.document.drawing.cam_operations, ())

    def test_desktop_cancellation_and_append_show_source_basis(self):
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.deleteLater)
        window.show()
        app.processEvents()
        c = window.commands
        line = c.create_line([1, 4], [3, 5], **c.guard())["entity_id"]
        c.select_entities([line])
        before = c.get_document()
        launch = next(a for a in window.actions() if a.text() == "JDP 5.21：追加浮雕网格…")
        view = next(a for a in window.actions() if a.text() == "查看工程高度网格…")
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.source), "JDP")):
            launch.trigger()
            form = window._operation_form
            form.findChild(QPushButton, "jdpReliefSourcePick").click()
            form.findChild(QPushButton, "jdpReliefSourceInspect").click()
            grid = form.findChild(QComboBox, "jdpReliefSourceGrid")
            self.assertIsNone(grid.currentData())
            grid.setCurrentIndex(2)
            form.findChild(QLineEdit, "jdpReliefSourceName").setText("明确追加")
            form.findChild(QPushButton, "jdpReliefSourcePreview").click()
            self.assertTrue(form.findChild(QPushButton, "jdpReliefSourceConfirm").isEnabled())
            form.findChild(QPushButton, "jdpReliefSourceCancel").click()
            self.assertEqual(c.get_document(), before)
            self.assertFalse(form.findChild(QPushButton, "jdpReliefSourceConfirm").isEnabled())
            form.findChild(QPushButton, "jdpReliefSourcePreview").click()
            form.findChild(QPushButton, "jdpReliefSourceConfirm").click()
        self.assertEqual(c.document.selection, (line,))
        self.assertEqual(c.document.drawing.height_grids[0].origin_xy_mm, (-12, 19))
        view.trigger()
        report = window.findChild(QPlainTextEdit, "heightGridsReport")
        self.assertTrue(report.isReadOnly())
        self.assertIn("3 × 2", report.toPlainText())
        self.assertIn("来源未确认", report.toPlainText())
        self.assertEqual(c.document.drawing.height_grids[0].elevations, ELEVATIONS)
        report.window().reject()

    def test_same_name_grid_report_identifies_both_reopened_grids(self):
        first = self.capture(name="同名")
        second = self.capture(1, name="同名", z_datum_mm=-12.75)
        path = self.root / "duplicate.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.deleteLater)
        window.commands.open_project(path, **window.commands.guard())
        window.inspect_height_grids()
        report = window.findChild(QPlainTextEdit, "heightGridsReport")
        text = report.toPlainText()
        for index, grid in enumerate((first, second), 1):
            self.assertIn(f"{index}. 同名", text)
            self.assertIn(grid["id"], text)
        self.assertIn("-12.75 mm", text)
        self.assertIn("来源未确认", text)
        report.window().reject()
