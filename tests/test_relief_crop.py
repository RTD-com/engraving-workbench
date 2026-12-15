"""Exact pixel crops that can re-enter the heightfield workflow."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_relief import png


PIXELS = ((0, 1, 2, 3, 4), (10, 11, 12, 13, 14), (20, 21, 22, 23, 255))
BOX = dict(left_px=2, top_px=1, width_px=3, height_px=2)
SCALE = dict(width_mm=20, height_mm=10, z_min_mm=0, z_max_mm=255)


class ReliefCropTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "workspace"
        self.root.mkdir()
        self.path = self.root / "source.png"
        self.path.write_bytes(png(PIXELS))
        self.target = self.root / "crop.png"
        self.c = Commands()

    def test_exact_pixels_orientation_edge_and_readback(self):
        r = self.c.relief_crop_png(self.path, self.target, **BOX)
        self.assertEqual(r["source_pixels"], {"width": 5, "height": 3})
        self.assertEqual(r["crop_pixels"], {"left": 2, "top": 1, "width": 3, "height": 2})
        self.assertEqual(r["pixel_origin"], "top_left_zero_based")
        self.assertEqual(r["bytes_written"], self.target.stat().st_size)
        encoded = self.target.read_bytes()
        self.assertEqual(encoded[24:26], b"\x08\x00")
        field = self.c.relief_preview(self.target, **SCALE)
        self.assertEqual(field["z_mm"], [[12, 13, 14], [22, 23, 255]])
        self.assertEqual((field["x_step_mm"], field["y_step_mm"]), (10, -10))
        self.target.unlink()
        self.c.relief_crop_png(self.path, self.target, left_px=0, top_px=0, width_px=5, height_px=3)
        self.assertEqual(self.c.relief_preview(self.target, **SCALE)["z_mm"], list(map(list, PIXELS)))
        self.assertEqual(self.path.read_bytes(), png(PIXELS))

    def test_invalid_input_path_and_existing_target_never_write(self):
        args = dict(path=self.path.name, output_path=self.target.name, **BOX)
        self.target.write_bytes(b"keep")
        for patch_values, code in (
            ({}, "RELIEF_PNG_EXISTS"),
            ({"output_path": self.path.name}, "RELIEF_PNG_EXISTS"),
            ({"left_px": -1}, "INVALID_RELIEF_CROP"),
            ({"top_px": 2}, "INVALID_RELIEF_CROP"),
            ({"width_px": 4}, "INVALID_RELIEF_CROP"),
            ({"height_px": 1}, "INVALID_RELIEF_CROP"),
            ({"width_px": 129}, "INVALID_RELIEF_CROP"),
            ({"left_px": True}, "INVALID_RELIEF_CROP"),
            ({"width_px": 3.0}, "INVALID_RELIEF_CROP"),
            ({"output_path": "a.obj"}, "INVALID_RELIEF_PNG_PATH"),
            ({"output_path": "../escape.png"}, "PATH_OUTSIDE_WORKSPACE"),
            ({"path": "../escape.png"}, "PATH_OUTSIDE_WORKSPACE"),
            ({"output_path": "missing/new.png"}, "RELIEF_PNG_IO"),
        ):
            with self.subTest(patch=patch_values), self.assertRaises(WorkbenchError) as exc:
                self.c.call_local("relief_crop_png", args | patch_values, self.root)
            self.assertEqual(exc.exception.code, code)
        with patch("engraving.relief.os.link", side_effect=OSError("publish denied")):
            with self.assertRaises(WorkbenchError) as exc:
                self.c.call_local("relief_crop_png", args | {"output_path": "new.png"}, self.root)
            self.assertEqual(exc.exception.code, "RELIEF_PNG_IO")
        self.assertEqual(set(self.root.iterdir()), {self.path, self.target})
        self.assertEqual(list(self.base.iterdir()), [self.root])
        self.assertEqual(self.target.read_bytes(), b"keep")
        self.assertEqual(self.path.read_bytes(), png(PIXELS))

    def test_desktop_and_mcp_identical_crop_without_project_edit(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QPushButton, QSpinBox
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
                    response = await make_server(self.root).call_tool("relief_crop_png", {
                        "path": self.path.name, "output_path": self.target.name, **BOX})
                    return response.structured_content["result"]

            self.assertEqual(asyncio.run(request())["crop_pixels"]["width"], 3)
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "PNG")):
                next(a for a in window.actions() if a.text().startswith("灰度浮雕裁剪 PNG")).trigger()
            dialog = window._operation_form
            for key, value in BOX.items():
                dialog.findChild(QSpinBox, key).setValue(value)
            button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "导出裁剪 PNG")
            desktop = self.root / "desktop.png"
            with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
                button.click()
            self.assertFalse(desktop.exists())
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(desktop), "PNG")):
                button.click()
            summary = dialog.findChild(QLabel, "reliefCropSummary")
            self.assertIn("3×2", summary.text())
            self.assertEqual(desktop.read_bytes(), self.target.read_bytes())
            self.assertEqual((c.guard(), c.document.drawing), before)
        finally:
            window.hide()
            window.deleteLater()
            app.processEvents()
