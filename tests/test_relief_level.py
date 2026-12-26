"""Independent level-plane fixtures and GUI/MCP consistency."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_relief import png
from test_relief_obj import SCALE


def edges(result):
    return {frozenset(map(tuple, segment)) for segment in result["segments_mm"]}


class ReliefLevelTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "height.png"
        self.path.write_bytes(png(((0, 100), (0, 100))))
        self.c = Commands()

    def test_ramp_and_non_coplanar_quad_follow_obj_split(self):
        r = self.c.relief_level_preview(self.path, **SCALE, level_z_mm=50)
        self.assertEqual(r["segment_count"], 2)
        self.assertEqual(edges(r), {frozenset(((20, 0), (20, 10))), frozenset(((20, 10), (20, 20)))})
        self.assertEqual(r["coplanar_triangle_count"], 0)
        self.assertEqual(self.c.relief_level_preview(self.path, **SCALE, level_z_mm=-1)["segments_mm"], [])
        self.path.write_bytes(png(((0, 0), (0, 60))))
        r = self.c.relief_level_preview(self.path, **SCALE, level_z_mm=30)
        self.assertEqual(edges(r), {frozenset(((20, 0), (20, 10))), frozenset(((20, 10), (40, 10)))})
        self.assertEqual(self.c.relief_level_preview(self.path, **SCALE, level_z_mm=60)["segment_count"], 0)

    def test_exact_shared_edge_and_flat_patch_boundary(self):
        for pixels, flat_faces, expected in (
            (((25, 0), (0, 25)), 0, [((0, 20), (40, 0))]),
            (((25, 0), (25, 25)), 1, [((0, 20), (0, 0)), ((0, 0), (40, 0)), ((0, 20), (40, 0))]),
            (((25, 25), (25, 25)), 2, [((0, 20), (0, 0)), ((0, 0), (40, 0)),
                                       ((40, 0), (40, 20)), ((40, 20), (0, 20))]),
        ):
            with self.subTest(pixels=pixels):
                self.path.write_bytes(png(pixels))
                result = self.c.relief_level_preview(self.path, **SCALE, level_z_mm=25)
                self.assertEqual(result["coplanar_triangle_count"], flat_faces)
                self.assertEqual(result["segment_count"], len(expected))
                self.assertEqual(edges(result), set(map(frozenset, expected)))

    def test_invalid_and_excessive_results_do_not_write(self):
        c = self.c
        before = (c.guard(), c.document.drawing)
        args = {"path": self.path.name, **SCALE, "level_z_mm": 50}
        for delta, code in (
            ({"level_z_mm": float("nan")}, "INVALID_RELIEF_LEVEL"),
            ({"level_z_mm": True}, "INVALID_RELIEF_LEVEL"),
            ({"level_z_mm": 1000001}, "INVALID_RELIEF_LEVEL"),
            ({"path": "../outside.png"}, "PATH_OUTSIDE_WORKSPACE"),
        ):
            with self.subTest(delta=delta), self.assertRaises(WorkbenchError) as exc:
                c.call_local("relief_level_preview", args | delta, self.root)
            self.assertEqual(exc.exception.code, code)
        noisy = png(tuple(tuple((i + j) % 2 * 255 for j in range(64)) for i in range(64)))
        self.path.write_bytes(noisy)
        with self.assertRaises(WorkbenchError) as exc:
            c.call_local("relief_level_preview", args, self.root)
        self.assertEqual(exc.exception.code, "RELIEF_LEVEL_LIMIT")
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), noisy)
        self.assertEqual((c.guard(), c.document.drawing), before)

    def test_inclusive_segment_budget_keeps_every_independent_intersection(self):
        c = self.c
        before = c.guard(), c.document.drawing

        def checker(columns):
            return png(tuple(tuple(255*((row+col) % 2) for col in range(columns)) for row in range(33)))

        full = checker(65)
        self.path.write_bytes(full)
        args = dict(path=self.path.name, **(SCALE | {"width_mm": 64, "height_mm": 32}), level_z_mm=127.5)
        result = c.call_local("relief_level_preview", args, self.root)
        # Opposite corner signs in each unit cell intersect its bottom-left and
        # top-right edge pairs, independent of which corners contain white.
        expected = {
            frozenset(segment)
            for x in range(64) for y in range(32)
            for segment in (((x, y+.5), (x+.5, y)), ((x+1, y+.5), (x+.5, y+1)))
        }
        self.assertEqual((result["segment_count"], result["coplanar_triangle_count"]), (4096, 0))
        self.assertEqual(len(result["segments_mm"]), 4096)
        self.assertEqual(edges(result), expected)
        self.assertEqual(self.path.read_bytes(), full)

        larger = checker(66)
        self.path.write_bytes(larger)
        with self.assertRaises(WorkbenchError) as error:
            c.call_local("relief_level_preview", args | {"width_mm": 65}, self.root)
        self.assertEqual(error.exception.code, "RELIEF_LEVEL_LIMIT")
        self.assertEqual(self.path.read_bytes(), larger)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual((c.guard(), c.document.drawing), before)

    def test_gui_mcp_and_clear_before_recompute(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QLineEdit, QPushButton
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
                    response = await make_server(self.root).call_tool("relief_level_preview", {
                        "path": self.path.name, **SCALE, "level_z_mm": 50.0})
                    return response.structured_content["result"]

            expected = asyncio.run(request())
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "PNG")):
                next(a for a in window.actions() if a.text().startswith("灰度浮雕等高线")).trigger()
            dialog = window._operation_form
            for name, value in (SCALE | {"level_z_mm": 50}).items():
                dialog.findChild(QLineEdit, name).setText(str(value))
            button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "计算等高线")
            with patch("engraving.relief_panel._level_plot", wraps=_level_plot) as draw:
                button.click()
                self.assertEqual(draw.call_args.args[0], expected)
            photo = dialog.findChild(QLabel, "reliefHeightMap")
            self.assertFalse(photo.pixmap().isNull())
            self.assertIn("2 条线段", dialog.findChild(QLabel, "reliefHeightSummary").text())
            dialog.findChild(QLineEdit, "level_z_mm").setText("-1")
            self.assertTrue(photo.pixmap().isNull())
            button.click()
            self.assertIn("没有线段", dialog.findChild(QLabel, "reliefHeightSummary").text())
            self.assertEqual((c.guard(), c.document.drawing), before)
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()
