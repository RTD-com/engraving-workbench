"""Analytic and exported-mesh cross-checks for read-only relief measurement."""

import asyncio
from math import fsum, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_relief import png
from test_relief_obj import read_mesh, SCALE
from test_relief_solid import cross


class ReliefMeasureTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "height.png"
        self.path.write_bytes(png(((0, 0), (0, 60))))
        self.c = Commands()

    def test_plane_ramp_and_twisted_quad_match_analytic_and_exported_mesh(self):
        for pixels, low, high, area, volume in (
            (((5, 5), (5, 5)), 5, 5, 800, 5600),
            (((0, 30), (0, 30)), 0, 30, 1000, 13600),
            (((0, 0), (0, 60)), 0, 60, 400 * (sqrt(3.25) + sqrt(10)), 17600),
        ):
            with self.subTest(pixels=pixels):
                self.path.write_bytes(png(pixels))
                opened = self.c.relief_measure(self.path, **SCALE)
                closed = self.c.relief_measure(self.path, **SCALE, base_z_mm=-2)
                self.assertEqual(opened["bounds_mm"], {"min": [0, 0, low], "max": [40, 20, high]})
                self.assertEqual(closed["bounds_mm"], {"min": [0, 0, -2], "max": [40, 20, high]})
                self.assertEqual(closed["top_z_range_mm"], [low, high])
                self.assertEqual(opened["surface"], "open")
                self.assertIsNone(opened["volume_mm3"])
                self.assertEqual(closed["surface"], "closed")
                self.assertAlmostEqual(opened["top_area_mm2"], area)
                self.assertAlmostEqual(closed["top_area_mm2"], area)
                self.assertAlmostEqual(closed["volume_mm3"], volume)
                output = self.root / "solid.obj"
                self.c.relief_export_obj(self.path, output, **SCALE, base_z_mm=-2)
                vertices, faces = read_mesh(output)
                area_parts, volume_parts = [], []
                for ids in faces:
                    a, b, c = (vertices[i - 1] for i in ids)
                    volume_parts.append(sum(x * y for x, y in zip(a, cross(b, c), strict=True)) / 6)
                    if all(p[2] > -2 for p in (a, b, c)):
                        n = cross(tuple(x - y for x, y in zip(b, a, strict=True)),
                                  tuple(x - y for x, y in zip(c, a, strict=True)))
                        area_parts.append(sqrt(sum(component ** 2 for component in n)) / 2)
                self.assertAlmostEqual(closed["volume_mm3"], fsum(volume_parts))
                self.assertAlmostEqual(closed["top_area_mm2"], fsum(area_parts))
                output.unlink()

    def test_corner_peak_and_interior_peak_keep_distinct_triangle_weights_and_ignore_z_translation(self):
        # Two separated peaks: the height-12 interior peak meets six triangles,
        # but the height-4 top-right corner meets only one. In this 4×3 grid a
        # bilinear average would give the corner too much volume.
        original = png(((0, 0, 0, 85), (0, 255, 0, 0), (0, 0, 0, 0)))
        self.path.write_bytes(original)
        c = self.c
        c.create_line((0, 0), (1, 1), **c.guard())
        before = c.guard(), c.document.drawing, c.document.selection
        half_cell = 3 * 5 / 2
        steeps = (5 + 2 * sqrt(1 + (12/3)**2) + 2 * sqrt(1 + (12/5)**2)
                  + 2 * sqrt(1 + (12/3)**2 + (12/5)**2) + sqrt(1 + (4/3)**2 + (4/5)**2))
        expected_area = half_cell * steeps
        expected_volume = 9 * 10 * 2.5 + half_cell * (6*12+4) / 3
        for z in (0., 892_554.625, -671_836.25):
            with self.subTest(z=z):
                args = dict(path=self.path.name, width_mm=9, height_mm=10, z_min_mm=z, z_max_mm=z+12)
                opened = c.call_local("relief_measure", args, self.root)
                closed = c.call_local("relief_measure", args | {"base_z_mm": z-2.5}, self.root)
                self.assertEqual((opened["surface"], opened["base_z_mm"], opened["volume_mm3"]),
                                 ("open", None, None))
                self.assertEqual((closed["surface"], closed["base_z_mm"], closed["volume_mm3"]),
                                 ("closed", z-2.5, expected_volume))
                self.assertEqual(opened["top_z_range_mm"], [z, z+12])
                self.assertEqual(closed["top_z_range_mm"], [z, z+12])
                self.assertEqual(opened["bounds_mm"], {"min": [0, 0, z], "max": [9, 10, z+12]})
                self.assertEqual(closed["bounds_mm"], {"min": [0, 0, z-2.5], "max": [9, 10, z+12]})
                self.assertAlmostEqual(opened["top_area_mm2"], expected_area)
                self.assertEqual(opened["top_area_mm2"], closed["top_area_mm2"])
                self.assertEqual(set(self.root.iterdir()), {self.path})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(before, (c.guard(), c.document.drawing, c.document.selection))

    def test_bad_base_path_and_source_do_not_write(self):
        c = self.c
        before = (c.guard(), c.document.drawing)
        original = self.path.read_bytes()
        args = {"path": self.path.name, **SCALE}
        for delta, code in (
            ({"base_z_mm": 0}, "INVALID_RELIEF_BASE"),
            ({"base_z_mm": -1e-7}, "INVALID_RELIEF_BASE"),
            ({"base_z_mm": float("inf")}, "INVALID_RELIEF_BASE"),
            ({"base_z_mm": True}, "INVALID_RELIEF_BASE"),
            ({"path": "../outside.png"}, "PATH_OUTSIDE_WORKSPACE"),
            ({"path": "unavailable.png"}, "RELIEF_IO"),
        ):
            with self.subTest(delta=delta), self.assertRaises(WorkbenchError) as ex:
                c.call_local("relief_measure", args | delta, self.root)
            self.assertEqual(ex.exception.code, code)
        self.assertEqual(list(self.root.iterdir()), [self.path])
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual((c.guard(), c.document.drawing), before)

    def test_gui_and_mcp_read_same_mesh_and_clear_on_edit(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QLineEdit, QPushButton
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
                    response = await make_server(self.root).call_tool("relief_measure", {
                        "path": self.path.name, "base_z_mm": -2.0, **SCALE})
                    return response.structured_content["result"]

            expected = asyncio.run(request())
            self.assertAlmostEqual(expected["volume_mm3"], 17600)
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "PNG")):
                next(a for a in window.actions() if a.text().startswith("灰度浮雕网格量测")).trigger()
            dialog = window._operation_form
            for name, value in SCALE.items():
                dialog.findChild(QLineEdit, name).setText(str(value))
            button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "量测网格")
            label = dialog.findChild(QLabel, "reliefHeightSummary")
            button.click()
            self.assertIn("开放表面，无体积", label.text())
            base = dialog.findChild(QLineEdit, "base_z_mm")
            base.setText("-2")
            self.assertNotIn("无体积", label.text())
            button.click()
            self.assertIn(f"体积 {expected['volume_mm3']:.8g} mm³", label.text())
            self.assertIn(f"上表面积 {expected['top_area_mm2']:.8g} mm²", label.text())
            self.assertEqual((c.guard(), c.document.drawing), before)
            self.assertEqual(list(self.root.iterdir()), [self.path])
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()
