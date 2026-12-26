"""Verify the layer map, partial-failure semantics, and UI/MCP entry points."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_relief import png
from test_relief_batch import Z
from test_relief_level_dxf import read_paths
from test_relief_obj import SCALE


class ReliefBatchDxfTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "ramp.png"
        self.image = png(((0, 100), (0, 100)))
        self.path.write_bytes(self.image)
        self.target = self.root / "levels.dxf"
        self.args = {"path": self.path.name, "output_path": self.target.name, **SCALE, "levels_z_mm": Z}
        self.c = Commands()

    def test_ordered_layer_mapping_and_r12_xy_round_trip(self):
        c = self.c
        before = (c.guard(), c.document.drawing)
        with patch.object(c, "relief_preview", wraps=c.relief_preview) as load:
            r = c.call_local("relief_export_batch_dxf", self.args, self.root)
            self.assertEqual(load.call_count, 1)
        self.assertEqual((r["format"], r["units"], r["projection"]), ("dxf-r12", "mm", "xy"))
        self.assertEqual((r["level_count"], r["exported_layer_count"], r["path_count"]), (3, 2, 2))
        self.assertEqual(r["bytes_written"], self.target.stat().st_size)
        self.assertEqual(r["levels"], [
            {"level_index": 1, "level_z_mm": 75, "layer": "RELIEF_Z_01", "path_count": 1, "closed_count": 0},
            {"level_index": 2, "level_z_mm": 125, "layer": None, "path_count": 0, "closed_count": 0},
            {"level_index": 3, "level_z_mm": 25, "layer": "RELIEF_Z_03", "path_count": 1, "closed_count": 0},
        ])
        self.assertEqual(read_paths(self.target), ("AC1009", [
            ("POLYLINE", "RELIEF_Z_01", False, [(30, 0, 0), (30, 5, 0), (30, 20, 0)]),
            ("POLYLINE", "RELIEF_Z_03", False, [(10, 0, 0), (10, 15, 0), (10, 20, 0)]),
        ]))
        self.assertNotIn("RELIEF_Z_02", ezdxf.readfile(self.target).layers)
        self.assertEqual(self.path.read_bytes(), self.image)
        self.assertEqual((c.guard(), c.document.drawing), before)

    def test_closed_path_and_exact_unrounded_height_mapping(self):
        z = 25.125000001
        self.path.write_bytes(png(((25, 25), (25, 25))))
        r = self.c.call_local("relief_export_batch_dxf",
                             self.args | {"levels_z_mm": [z, 25]}, self.root)
        self.assertEqual([row["level_z_mm"] for row in r["levels"]], [z, 25])
        self.assertEqual([row["closed_count"] for row in r["levels"]], [0, 1])
        self.assertEqual(read_paths(self.target), ("AC1009", [
            ("POLYLINE", "RELIEF_Z_02", True, [(0, 0, 0), (0, 20, 0), (40, 20, 0), (40, 0, 0)]),
        ]))

    def test_no_partial_output_on_branch_empty_limits_or_occupied_path(self):
        c = self.c
        before = (c.guard(), c.document.drawing)
        self.target.write_bytes(b"keep")
        for overrides, error in (
            ({}, "OUTPUT_EXISTS"),
            ({"output_path": "../outside.dxf"}, "PATH_OUTSIDE_WORKSPACE"),
            ({"path": "../outside.png"}, "PATH_OUTSIDE_WORKSPACE"),
            ({"output_path": "empty.dxf", "levels_z_mm": [125, 130]}, "RELIEF_LEVEL_EMPTY"),
            ({"output_path": "duplicate.dxf", "levels_z_mm": [25, 25]}, "INVALID_RELIEF_LEVELS"),
        ):
            with self.subTest(overrides=overrides), self.assertRaises(WorkbenchError) as exc:
                c.call_local("relief_export_batch_dxf", self.args | overrides, self.root)
            self.assertEqual(exc.exception.code, error)
        self.path.write_bytes(png(((0, 100, 0), (0, 50, 0), (0, 100, 0))))
        first = c.relief_level_paths(self.path, **SCALE, level_z_mm=25)
        self.assertTrue(first["paths"])
        self.assertFalse(first["junctions"])
        with self.assertRaises(WorkbenchError) as exc:
            c.call_local("relief_export_batch_dxf", self.args | {
                "output_path": "branched.dxf", "levels_z_mm": [25, 50]}, self.root)
        self.assertEqual(exc.exception.code, "RELIEF_LEVEL_BRANCHES")
        self.assertIn("第 2 层", str(exc.exception))
        self.assertEqual(self.target.read_bytes(), b"keep")
        self.assertEqual(set(self.root.iterdir()), {self.path, self.target})
        self.assertEqual((c.guard(), c.document.drawing), before)

    def test_registered_dispatch_late_branch_after_empty_layer_and_outside_no_files(self):
        from engraving.local_ipc import LocalCommandServer
        from engraving.mcp_bridge import make_server

        self.path.write_bytes(png(((0, 100, 0), (0, 50, 0), (0, 100, 0))))
        c = self.c
        levels = [25, 125, 50]
        outside = Path(self.enterContext(TemporaryDirectory())).resolve() / "not-published.dxf"
        before = c.guard(), c.document.drawing, c.document.selection, tuple(c.document._history)
        original = self.path.read_bytes()

        def dispatch(workspace, name, arguments):
            return LocalCommandServer._execute(
                SimpleNamespace(workspace=workspace, commands=c),
                json.dumps({"tool": name, "arguments": arguments}).encode(),
            )

        async def audit():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as called:
                server = make_server(self.root)
                prior = await server.call_tool("relief_level_batch", {
                    k: v for k, v in (self.args | {"levels_z_mm": levels}).items() if k != "output_path"
                })
                first, middle, last = prior.structured_content["result"]["levels"]
                self.assertTrue(first["paths"] and not first["junctions"])
                self.assertFalse(middle["paths"] or middle["junctions"])
                self.assertTrue(last["junctions"])
                later = await server.call_tool("relief_export_batch_dxf", self.args | {"levels_z_mm": levels})
                self.assertFalse(later.structured_content["ok"])
                failure = later.structured_content["error"]
                self.assertEqual(failure["code"], "RELIEF_LEVEL_BRANCHES")
                self.assertIn("第 3 层", failure["message"])
                self.assertTrue({"levels", "bytes_written"}.isdisjoint(failure))
                invalid = await server.call_tool("relief_export_batch_dxf", self.args | {
                    "output_path": str(outside), "levels_z_mm": [25],
                })
                self.assertFalse(invalid.structured_content["ok"])
                self.assertEqual(invalid.structured_content["error"]["code"], "PATH_OUTSIDE_WORKSPACE")
                self.assertEqual(called.call_count, 3)

        asyncio.run(audit())
        self.assertEqual(set(self.root.iterdir()), {self.path})
        self.assertFalse(outside.exists())
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual((c.guard(), c.document.drawing, c.document.selection, tuple(c.document._history)), before)

    def test_desktop_and_mcp_export_same_layers(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        try:
            c = window.commands
            c.create_line((0, 0), (1, 1), **c.guard())
            before = (c.guard(), c.document.drawing)

            async def request():
                with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                           {"ok": True, "result": c.call_local(tool, args, ws)}):
                    response = await make_server(self.root).call_tool("relief_export_batch_dxf", self.args)
                    return response.structured_content["result"]

            self.assertEqual(asyncio.run(request())["exported_layer_count"], 2)
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "PNG")):
                next(a for a in window.actions() if a.text().startswith("灰度浮雕多高度等高线")).trigger()
            dialog = window._operation_form
            for name, value in (SCALE | {"levels_z_mm": "75，125,25"}).items():
                dialog.findChild(QLineEdit, name).setText(str(value))
            button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "导出分层二维 DXF")
            desktop = self.root / "desktop.dxf"
            with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
                button.click()
            self.assertFalse(desktop.exists())
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(desktop), "DXF")):
                button.click()
                summary = dialog.findChild(QLabel, "reliefBatchSummary")
                self.assertIn("125.0 mm → 无等高线", summary.text())
                self.assertIn("请以毫米导入", summary.text())
                self.assertEqual(read_paths(desktop), read_paths(self.target))
                button.click()
                self.assertIn("目标已存在", summary.text())
            self.assertEqual((c.guard(), c.document.drawing), before)
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()
