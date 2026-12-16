"""Ordered multi-height contours, with strict total workload bounds."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_relief import png
from test_relief_obj import SCALE


Z = [75.0, 125.0, 25.0]


class ReliefBatchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "ramp.png"
        self.path.write_bytes(png(((0, 100), (0, 100))))
        self.c = Commands()

    def test_order_empty_layer_matches_single_and_image_loads_once(self):
        c = self.c
        with patch.object(c, "relief_preview", wraps=c.relief_preview) as load:
            result = c.relief_level_batch(self.path, **SCALE, levels_z_mm=Z)
            self.assertEqual(load.call_count, 1)
        self.assertEqual([row["level_z_mm"] for row in result["levels"]], Z)
        self.assertEqual((result["level_count"], result["segment_count"]), (3, 4))
        self.assertEqual([row["path_count"] for row in result["levels"]], [1, 0, 1])
        self.assertEqual(result["levels"][0]["paths"][0]["points_mm"], [[30, 0], [30, 5], [30, 20]])
        self.assertEqual(result["levels"][2]["paths"][0]["points_mm"], [[10, 0], [10, 15], [10, 20]])
        self.assertEqual(result["levels"], [c.relief_level_paths(self.path, **SCALE, level_z_mm=z) for z in Z])
        self.path.write_bytes(png(((0, 100, 0), (0, 50, 0), (0, 100, 0))))
        layer = c.relief_level_batch(self.path, **SCALE, levels_z_mm=[50])["levels"][0]
        self.assertEqual(layer["junctions"], [{"xy_mm": [20, 10], "degree": 4}])

    def test_duplicate_invalid_outside_and_total_limit_fail_without_writes(self):
        c = self.c
        before = (c.guard(), c.document.drawing)
        args = {"path": self.path.name, **SCALE, "levels_z_mm": Z}
        for value in ([], list(range(13)), [0, -0.0], [1, 1], [True], ["25"], [float("nan")], [1000001], "25"):
            with self.subTest(value=value), self.assertRaises(WorkbenchError) as exc:
                c.call_local("relief_level_batch", args | {"levels_z_mm": value}, self.root)
            self.assertEqual(exc.exception.code, "INVALID_RELIEF_LEVELS")
        with self.assertRaises(WorkbenchError) as exc:
            c.call_local("relief_level_batch", args | {"path": "../outside.png"}, self.root)
        self.assertEqual(exc.exception.code, "PATH_OUTSIDE_WORKSPACE")
        raw = png(tuple(tuple((i + j) % 2 * 255 for j in range(40)) for i in range(40)))
        self.path.write_bytes(raw)
        self.assertEqual(c.relief_level_paths(self.path, **SCALE, level_z_mm=20)["segment_count"], 3042)
        with self.assertRaises(WorkbenchError) as exc:
            c.call_local("relief_level_batch", args | {"levels_z_mm": [20, 80]}, self.root)
        self.assertEqual(exc.exception.code, "RELIEF_BATCH_LIMIT")
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual((c.guard(), c.document.drawing), before)

    def test_registered_total_limit_across_two_levels_exact_equality_and_late_overflow(self):
        from engraving.local_ipc import LocalCommandServer
        from engraving.mcp_bridge import make_server

        def dispatch(workspace, tool, arguments):
            payload = json.dumps({"tool": tool, "arguments": arguments}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), payload)

        async def request():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as routed:
                response = await make_server(self.root).call_tool("relief_level_batch", {
                    "path": self.path.name, **SCALE, "levels_z_mm": [80., 300., 20.],
                })
                routed.assert_called_once()
                return response.structured_content

        def grid(width):
            return png(tuple(tuple((x+y) % 2 * 255 for x in range(width)) for y in range(33)))

        before = (self.c.get_document(), self.c.document.drawing, self.c.document.selection)
        raw = grid(33)
        self.path.write_bytes(raw)
        good = asyncio.run(request())
        self.assertTrue(good["ok"])
        result = good["result"]
        self.assertEqual(result["segment_count"], 4096)
        self.assertEqual([layer["level_z_mm"] for layer in result["levels"]], [80., 300., 20.])
        self.assertEqual([layer["segment_count"] for layer in result["levels"]], [2048, 0, 2048])
        self.assertEqual(result["levels"], [
            self.c.relief_level_paths(self.path, **SCALE, level_z_mm=level) for level in (80., 300., 20.)
        ])
        self.assertEqual(self.path.read_bytes(), raw)

        wider = grid(34)
        self.path.write_bytes(wider)
        for level in (80., 20.):
            self.assertEqual(self.c.relief_level_paths(self.path, **SCALE, level_z_mm=level)["segment_count"], 2112)
        bad = asyncio.run(request())
        self.assertEqual(set(bad), {"ok", "error"})
        self.assertIs(bad["ok"], False)
        self.assertEqual(bad["error"]["code"], "RELIEF_BATCH_LIMIT")
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), wider)
        self.assertEqual((self.c.get_document(), self.c.document.drawing, self.c.document.selection), before)

    def test_desktop_layer_selector_matches_mcp_and_clears_on_edit(self):
        from PySide6.QtWidgets import QApplication, QComboBox, QFileDialog, QLabel, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server
        from engraving.relief_panel import _level_plot

        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        try:
            c = window.commands
            before = (c.guard(), c.document.drawing)

            async def request():
                with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                           {"ok": True, "result": c.call_local(tool, args, ws)}):
                    response = await make_server(self.root).call_tool("relief_level_batch", {
                        "path": self.path.name, **SCALE, "levels_z_mm": Z})
                    return response.structured_content["result"]

            expected = asyncio.run(request())
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "PNG")):
                next(a for a in window.actions() if a.text().startswith("灰度浮雕多高度等高线")).trigger()
            dialog = window._operation_form
            for name, value in (SCALE | {"levels_z_mm": "75，125,25"}).items():
                dialog.findChild(QLineEdit, name).setText(str(value))
            selector = dialog.findChild(QComboBox, "reliefBatchLevel")
            label = dialog.findChild(QLabel, "reliefBatchSummary")
            button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "计算多高度")
            with patch("engraving.relief_panel._level_plot", wraps=_level_plot) as plot:
                button.click()
                self.assertEqual(selector.count(), 3)
                self.assertEqual(plot.call_args.args[0], expected["levels"][0])
                selector.setCurrentIndex(1)
                self.assertEqual(plot.call_args.args[0], expected["levels"][1])
                self.assertIn("无等高线", label.text())
                selector.setCurrentIndex(2)
                self.assertEqual(plot.call_args.args[0], expected["levels"][2])
            dialog.findChild(QLineEdit, "levels_z_mm").setText("25,25")
            self.assertEqual(selector.count(), 0)
            button.click()
            self.assertIn("不重复", label.text())
            self.assertEqual((c.guard(), c.document.drawing), before)
            self.assertEqual(list(self.root.iterdir()), [self.path])
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()
