"""Independent checks of section direction, interpolation and read-only entry points."""

import asyncio
from math import sqrt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_relief import png


SCALE = dict(width_mm=40.0, height_mm=20.0, z_min_mm=0.0, z_max_mm=255.0)
ARGS = dict(**SCALE, start_mm=[0.0, 20.0], end_mm=[40.0, 0.0], sample_count=5)


class ReliefSectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.path = self.root / "section.png"
        self.source = png(((0, 255), (128, 64)))
        self.path.write_bytes(self.source)

    def test_diagonal_interpolation_and_reverse_preserve_coordinates(self):
        c = Commands()
        result = c.relief_section(self.path, **ARGS)
        self.assertEqual(result["interpolation"], "bilinear")
        samples = result["samples"]
        self.assertAlmostEqual(result["length_mm"], sqrt(2000))
        self.assertEqual([p["xy_mm"] for p in samples], [[0, 20], [10, 15], [20, 10], [30, 5], [40, 0]])
        expected = [0, 75.8125, 111.75, 107.8125, 64]
        for index, point in enumerate(samples):
            self.assertAlmostEqual(point["distance_mm"], sqrt(2000) * index / 4)
            self.assertAlmostEqual(point["z_mm"], expected[index])
        self.assertAlmostEqual(result["z_max_mm"], 111.75)
        reverse = c.relief_section(self.path, **(ARGS | {"start_mm": [40, 0], "end_mm": [0, 20]}))
        self.assertEqual([p["xy_mm"] for p in reverse["samples"]], [p["xy_mm"] for p in reversed(samples)])
        for item, z in zip(reverse["samples"], reversed(expected), strict=True):
            self.assertAlmostEqual(item["z_mm"], z)
        edge = c.relief_section(self.path, **(ARGS | {"start_mm": [0, 0], "end_mm": [40, 0], "sample_count": 3}))
        self.assertEqual([p["z_mm"] for p in edge["samples"]], [128, 96, 64])

    def test_uniform_gray_stays_flat_with_auto_scaled_y_axis(self):
        self.path.write_bytes(png(((128, 128), (128, 128))))
        args = ARGS | {"sample_count": 51, "z_max_mm": 3}
        result = Commands().relief_section(self.path, **args)
        self.assertEqual(result["z_min_mm"], result["z_max_mm"])
        self.assertEqual({p["z_mm"] for p in result["samples"]}, {3 * (128 / 255)})

    def test_invalid_sections_rejected_without_writes(self):
        c = Commands()
        c.create_line((0, 0), (10, 10), **c.guard())
        snapshot = (c.guard(), c.document.drawing)
        for patch_values, code in (
            ({"end_mm": [40.0001, 0]}, "RELIEF_SECTION_OUTSIDE"),
            ({"start_mm": [0, -0.1]}, "RELIEF_SECTION_OUTSIDE"),
            ({"end_mm": [0, 20]}, "INVALID_RELIEF_SECTION"),
            ({"end_mm": [float("nan"), 0]}, "INVALID_RELIEF_SECTION"),
            ({"sample_count": True}, "INVALID_RELIEF_SECTION"),
            ({"sample_count": 513}, "INVALID_RELIEF_SECTION"),
        ):
            with self.subTest(patch_values=patch_values):
                with self.assertRaises(WorkbenchError) as ex:
                    c.relief_section(self.path, **(ARGS | patch_values))
                self.assertEqual(ex.exception.code, code)
                self.assertEqual((c.guard(), c.document.drawing), snapshot)
        with self.assertRaises(WorkbenchError) as ex:
            c.call_local("relief_section", {"path": "../outside.png", **ARGS}, self.root)
        self.assertEqual(ex.exception.code, "PATH_OUTSIDE_WORKSPACE")
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), self.source)

    def test_desktop_and_mcp_show_same_section_and_clear_old_plot(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QLineEdit, QPushButton, QSpinBox
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        try:
            c = window.commands
            before = (c.guard(), c.document.drawing)

            async def request():
                with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                           {"ok": True, "result": c.call_local(tool, args, ws)}):
                    response = await make_server(self.root).call_tool("relief_section", {"path": self.path.name, **ARGS})
                    return response.structured_content["result"]

            expected = asyncio.run(request())
            self.assertEqual(expected, c.relief_section(self.path, **ARGS))
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "PNG (*.png)")):
                next(a for a in window.actions() if a.text().startswith("灰度浮雕剖面")).trigger()
            dialog = window._operation_form
            for name, value in (SCALE | {"x_start": 0, "y_start": 20, "x_end": 40, "y_end": 0}).items():
                dialog.findChild(QLineEdit, name).setText(str(value))
            dialog.findChild(QSpinBox, "sample_count").setValue(5)
            button = next(w for w in dialog.findChildren(QPushButton) if w.text() == "计算剖面")
            button.click()
            plot = dialog.findChild(QLabel, "reliefHeightMap")
            self.assertFalse(plot.pixmap().isNull())
            summary = dialog.findChild(QLabel, "reliefHeightSummary")
            self.assertIn("起点 Z 0 mm / 终点 Z 64 mm", summary.text())
            self.assertIn("111.75", summary.text())
            dialog.findChild(QLineEdit, "x_end").setText("41")
            self.assertTrue(plot.pixmap().isNull())
            button.click()
            self.assertIn("工件边界", summary.text())
            self.assertTrue(plot.pixmap().isNull())
            self.assertEqual((c.guard(), c.document.drawing), before)
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()
