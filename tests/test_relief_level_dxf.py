"""Read exported R12 drawings independently and compare the two entry points."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf

from engraving import storage
from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_relief import png
from test_relief_obj import SCALE


def read_paths(path):
    doc = ezdxf.readfile(path)
    return doc.dxfversion, [
        (e.dxftype(), e.dxf.layer, e.is_closed, [tuple(v.dxf.location) for v in e.vertices])
        for e in doc.modelspace()
    ]


class ReliefLevelDxfTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "height.png"
        self.path.write_bytes(png(((0, 100), (0, 100))))
        self.target = self.root / "contour.dxf"
        self.c = Commands()

    def test_open_and_closed_r12_preserve_mm_coordinates_on_xy_plane(self):
        c = self.c
        for pixels, z, closed, xyz in (
            (((0, 100), (0, 100)), 50, False, [(20, 0, 0), (20, 10, 0), (20, 20, 0)]),
            (((25, 25), (25, 25)), 25, True, [(0, 0, 0), (0, 20, 0), (40, 20, 0), (40, 0, 0)]),
        ):
            with self.subTest(pixels=pixels):
                original = png(pixels)
                self.path.write_bytes(original)
                r = c.relief_export_level_dxf(self.path, self.target, **SCALE, level_z_mm=z)
                self.assertEqual((r["format"], r["units"], r["projection"], r["level_z_mm"]),
                                 ("dxf-r12", "mm", "xy", z))
                self.assertEqual((r["path_count"], r["closed_count"]), (1, int(closed)))
                self.assertEqual(r["bytes_written"], self.target.stat().st_size)
                self.assertEqual(read_paths(self.target), ("AC1009", [("POLYLINE", "RELIEF_LEVEL_XY", closed, xyz)]))
                self.assertEqual(self.path.read_bytes(), original)
                self.target.unlink()

    def test_branch_empty_outside_and_existing_are_rejected(self):
        a = {"path": self.path.name, "output_path": self.target.name, **SCALE, "level_z_mm": 50}
        c = self.c
        before = (c.guard(), c.document.drawing)
        self.target.write_bytes(b"existing")
        for patch_values, err in (
            ({}, "OUTPUT_EXISTS"),
            ({"output_path": "../outside.dxf"}, "PATH_OUTSIDE_WORKSPACE"),
            ({"path": "../outside.png"}, "PATH_OUTSIDE_WORKSPACE"),
            ({"output_path": "missing/result.dxf"}, "IO_ERROR"),
            ({"output_path": "new.txt"}, "INVALID_FILE"),
            ({"level_z_mm": -1, "output_path": "empty.dxf"}, "RELIEF_LEVEL_EMPTY"),
        ):
            with self.subTest(patch_values=patch_values), self.assertRaises(WorkbenchError) as ex:
                c.call_local("relief_export_level_dxf", a | patch_values, self.root)
            self.assertEqual(ex.exception.code, err)
        self.path.write_bytes(png(((0, 100, 0), (0, 50, 0), (0, 100, 0))))
        with self.assertRaises(WorkbenchError) as ex:
            c.call_local("relief_export_level_dxf", a | {"output_path": "branch.dxf"}, self.root)
        self.assertEqual(ex.exception.code, "RELIEF_LEVEL_BRANCHES")
        self.assertEqual(set(self.root.iterdir()), {self.path, self.target})
        self.assertEqual(self.target.read_bytes(), b"existing")
        self.assertEqual((c.guard(), c.document.drawing), before)

    def test_closed_loops_export_only_if_they_do_not_share_a_junction(self):
        from engraving.local_ipc import LocalCommandServer
        from engraving.mcp_bridge import make_server

        c = self.c
        selected = c.create_line((2, 3), (5, 9), **c.guard())["entity_id"]
        c.select_entities([selected])
        before = (c.guard(), c.document.drawing, c.document.selection, c.document.selection_epoch)
        scale = SCALE | {"width_mm": 64, "height_mm": 32}
        a = {"path": self.path.name, "output_path": self.target.name, **scale, "level_z_mm": 50}
        flat = (0, 0, 0, 0, 0)
        peak = (0, 0, 100, 0, 0)
        separated = png((flat, peak, flat, peak, flat))
        self.path.write_bytes(separated)

        # Use the registered tool and real local dispatch, not a socket or fake exporter.
        def dispatch(workspace, tool, arguments):
            request = bytearray(json.dumps({"tool": tool, "arguments": arguments}).encode())
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=c), request)

        async def export(name):
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                return (await make_server(self.root).call_tool("relief_export_level_dxf",
                                                               a | {"output_path": name})).structured_content

        report = asyncio.run(export(self.target.name))["result"]
        self.assertEqual((report["path_count"], report["closed_count"]), (2, 2))
        # The two peaks meet Z=50 halfway to their six triangle neighbors, with pitch 16×8 mm.
        contours = [
            [(24, 8), (24, 12), (32, 12), (40, 8), (40, 4), (32, 4)],
            [(24, 24), (24, 28), (32, 28), (40, 24), (40, 20), (32, 20)],
        ]
        self.assertEqual(read_paths(self.target), ("AC1009", [
            ("POLYLINE", "RELIEF_LEVEL_XY", True, [(x, y, 0) for x, y in contour]) for contour in contours
        ]))
        with self.assertRaises(WorkbenchError) as exc:
            storage.read_dxf(self.target)
        self.assertEqual(exc.exception.code, "UNIT_REQUIRED")
        self.assertEqual([(row.layer, row.geometry.closed, [v.xy for v in row.geometry.vertices])
                          for row in storage.read_dxf(self.target, "mm").entities],
                         [("RELIEF_LEVEL_XY", True, contour) for contour in contours])
        original_export = self.target.read_bytes()
        self.assertEqual(self.path.read_bytes(), separated)

        touching = png((flat, peak, (0, 0, 50, 0, 0), peak, flat))
        self.path.write_bytes(touching)
        joined = c.relief_level_paths(self.path, **scale, level_z_mm=50)
        self.assertEqual([row["closed"] for row in joined["paths"]], [True, True])
        self.assertEqual(joined["junctions"], [{"xy_mm": [32, 16], "degree": 4}])
        denied = asyncio.run(export("must-not-create.dxf"))
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["error"]["code"], "RELIEF_LEVEL_BRANCHES")
        self.assertEqual(set(self.root.iterdir()), {self.path, self.target})
        self.assertEqual(self.target.read_bytes(), original_export)
        self.assertEqual(self.path.read_bytes(), touching)
        self.assertEqual((c.guard(), c.document.drawing, c.document.selection, c.document.selection_epoch), before)

    def test_desktop_and_mcp_export_same_dxf_geometry(self):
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
                    response = await make_server(self.root).call_tool("relief_export_level_dxf", {
                        "path": self.path.name, "output_path": self.target.name, **SCALE, "level_z_mm": 50.0})
                    return response.structured_content["result"]

            self.assertEqual(asyncio.run(request())["projection"], "xy")
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "PNG")):
                next(a for a in window.actions() if a.text().startswith("灰度浮雕等高线")).trigger()
            dialog = window._operation_form
            for name, value in (SCALE | {"level_z_mm": 50}).items():
                dialog.findChild(QLineEdit, name).setText(str(value))
            button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "导出二维 DXF")
            desktop = self.root / "desktop.dxf"
            with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
                button.click()
            self.assertFalse(desktop.exists())
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(desktop), "DXF")):
                button.click()
                self.assertIn("请以毫米导入", dialog.findChild(QLabel, "reliefHeightSummary").text())
                self.assertEqual(read_paths(desktop), read_paths(self.target))
                button.click()
                self.assertIn("目标已存在", dialog.findChild(QLabel, "reliefHeightSummary").text())
            self.assertEqual((c.guard(), c.document.drawing), before)
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()
