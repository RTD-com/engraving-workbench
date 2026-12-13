"""Measure the grayscale heightfield independently through its public entry points."""

import asyncio
from pathlib import Path
from struct import pack
import tempfile
import unittest
from unittest.mock import patch
from zlib import compress, crc32

from engraving.commands import Commands
from engraving.document import WorkbenchError


SCALE = dict(width_mm=40.0, height_mm=20.0, z_min_mm=-1.0, z_max_mm=3.0)
GRAY = ((0, 128, 255), (255, 64, 16))


def chunk(kind, data):
    return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))


def png(samples=GRAY, *, transparent=False, bits=8, color_type=0):
    header = pack(">IIBBBBB", len(samples[0]), len(samples), bits, color_type, 0, 0, 0)
    pixels = compress(b"".join(b"\x00" + bytes(row) for row in samples))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + (chunk(b"tRNS", b"\0\x80") if transparent else b"")
            + chunk(b"IDAT", pixels) + chunk(b"IEND", b""))


class ReliefTests(unittest.TestCase):
    def test_direct_nodes_keep_orientation_endpoints_and_gray_values(self):
        c = Commands()
        c.create_line((0, 0), (9, 4), **c.guard())
        before = (c.guard(), c.document.drawing)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "sample.png"
            source.write_bytes(png())
            data = c.relief_preview(source, **SCALE)
            self.assertEqual(source.read_bytes(), png())
            self.assertEqual(list(Path(tmp).iterdir()), [source])
        self.assertEqual((c.guard(), c.document.drawing), before)
        self.assertEqual((data["columns"], data["rows"]), (3, 2))
        self.assertEqual(data["sample_placement"], "boundary_nodes")
        self.assertEqual(data["row_order"], "top_to_bottom")
        self.assertEqual((data["x_first_mm"], data["y_first_mm"]), (0, 20))
        self.assertEqual((data["x_step_mm"], data["y_step_mm"]), (20, -20))
        top, bottom = data["z_mm"]
        self.assertEqual((top[0], top[2], bottom[0]), (-1, 3, 3))
        for result, gray in ((top[1], 128), (bottom[1], 64), (bottom[2], 16)):
            self.assertAlmostEqual(result, -1 + 4 * gray / 255)

    def test_rejects_transparency_depth_malformed_limits_and_escapes(self):
        c = Commands()
        before = (c.guard(), c.document.drawing)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "input.png"
            comment = bytearray(chunk(b"tEXt", b"key\x00value"))
            comment[-1] ^= 1
            bad_crc = png()[:33] + comment + png()[33:]
            cases = [(bad_crc, "RELIEF_FORMAT"),
                     (png(transparent=True), "RELIEF_FORMAT"),
                     (png(bits=16), "RELIEF_FORMAT"),
                     (png(color_type=2), "RELIEF_FORMAT"),
                     (png()[:-12], "RELIEF_FORMAT"),
                     (b"0" * (1024 * 1024 + 1), "RELIEF_LIMIT"),
                     (png(samples=((0,) * 129,) * 2), "RELIEF_LIMIT")]
            for code_fixture, code in cases:
                with self.subTest(code=code, size=len(code_fixture)):
                    source.write_bytes(code_fixture)
                    with self.assertRaises(WorkbenchError) as raised:
                        c.relief_preview(source, **SCALE)
                    self.assertEqual(raised.exception.code, code)
                    self.assertEqual(source.read_bytes(), code_fixture)
            source.write_bytes(png())
            for bad in ({"width_mm": 0}, {"width_mm": True}, {"height_mm": float("nan")}, {"z_min_mm": 3}):
                with self.assertRaises(WorkbenchError) as raised:
                    c.relief_preview(source, **(SCALE | bad))
                self.assertEqual(raised.exception.code, "INVALID_RELIEF_SCALE")
            with self.assertRaises(WorkbenchError) as raised:
                c.call_local("relief_preview", {"path": "../outside.png", **SCALE}, root)
            self.assertEqual(raised.exception.code, "PATH_OUTSIDE_WORKSPACE")
            self.assertEqual(list(root.iterdir()), [source])
        self.assertEqual((c.guard(), c.document.drawing), before)

    def test_mcp_and_desktop_height_preview_match_and_never_edit_project(self):
        from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "sample.png"
            source.write_bytes(png())
            window = WorkbenchWindow(root)
            try:
                c = window.commands
                before = (c.guard(), c.document.drawing)

                async def request():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, args:
                               {"ok": True, "result": c.call_local(name, args, ws)}):
                        reply = await make_server(root).call_tool("relief_preview", {"path": source.name, **SCALE})
                        return reply.structured_content["result"]

                expected = asyncio.run(request())
                self.assertEqual(expected, c.relief_preview(source, **SCALE))
                with patch.object(QFileDialog, "getOpenFileName", return_value=(str(source), "PNG (*.png)")):
                    next(a for a in window.actions() if a.text().startswith("灰度浮雕高度预览")).trigger()
                dialog = window._operation_form
                for key, value in SCALE.items():
                    dialog.findChild(QLineEdit, key).setText(str(value))
                button = next(w for w in dialog.findChildren(QPushButton) if w.text() == "计算高度预览")
                button.click()
                picture = dialog.findChild(QLabel, "reliefHeightMap")
                image = picture.pixmap().toImage()
                self.assertEqual(image.pixelColor(0, 0).red(), 0)
                self.assertEqual(image.pixelColor(image.width() - 1, 0).red(), 255)
                self.assertEqual(image.pixelColor(0, image.height() - 1).red(), 255)
                self.assertEqual(image.pixelColor(image.width() - 1, image.height() - 1).red(), 16)
                summary = dialog.findChild(QLabel, "reliefHeightSummary")
                self.assertIn("左上 -1 / 右上 3 mm", summary.text())
                dialog.findChild(QLineEdit, "z_max_mm").setText("-2")
                self.assertTrue(picture.pixmap().isNull())
                button.click()
                self.assertTrue(picture.pixmap().isNull())
                self.assertEqual((c.guard(), c.document.drawing), before)
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
