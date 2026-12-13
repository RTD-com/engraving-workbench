"""Straight-line outline layout, including desktop preview and MCP persistence."""

import asyncio
import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import combined_bounds, geometry_from_dict


class TextLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])
        families = set(QFontDatabase.families())
        if not families and sys.platform == "win32":
            # Qt offscreen may not enumerate installed Windows fonts.
            for name in ("arial.ttf", "msyh.ttc"):
                path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / name
                if path.is_file():
                    font_id = QFontDatabase.addApplicationFont(str(path))
                    if font_id >= 0:
                        cls.addClassCleanup(QFontDatabase.removeApplicationFont, font_id)
                        families.update(QFontDatabase.applicationFontFamilies(font_id))
                        break
        cls.family = next((font for font in ("DejaVu Sans", "Arial", "Liberation Sans", "Microsoft YaHei")
                           if font in families), None)
        if cls.family is None:
            raise unittest.SkipTest("需要 DejaVu Sans、Arial、Liberation Sans 或微软雅黑测试字体。")

    def test_preserves_old_origin_and_aligns_by_typographic_advance(self):
        from PySide6.QtGui import QFont, QFontMetricsF
        from engraving.glyphs import text_contours

        height, spacing, anchor = 20, 2.5, (100, 30)
        args = ("HH", self.family, height, anchor)
        plain = text_contours(*args)
        self.assertEqual(plain, text_contours(*args, alignment="left", letter_spacing_mm=0))
        left = text_contours(*args, letter_spacing_mm=spacing)
        center = text_contours(*args, alignment="center", letter_spacing_mm=spacing)
        right = text_contours(*args, alignment="right", letter_spacing_mm=spacing)
        self.assertEqual(len(left), 2)
        self.assertTrue(all(g.closed for g in left))
        self.assertAlmostEqual(combined_bounds(left).width - combined_bounds(plain).width, spacing, places=2)
        self.assertAlmostEqual(combined_bounds([left[0]]).min_x, combined_bounds([plain[0]]).min_x)

        font = QFont(self.family)
        font.setPixelSize(1024)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        font.setStyleStrategy(QFont.StyleStrategy.NoFontMerging | QFont.StyleStrategy.PreferOutline)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing * 1024 / height)
        advance = QFontMetricsF(font).horizontalAdvance("HH") * height / 1024
        bb = combined_bounds(left)
        middle, end = combined_bounds(center), combined_bounds(right)
        self.assertAlmostEqual(bb.min_x - middle.min_x, advance / 2, places=2)
        self.assertAlmostEqual(bb.min_x - end.min_x, advance, places=2)
        self.assertAlmostEqual(bb.width, end.width)
        self.assertEqual((bb.min_y, bb.max_y), (end.min_y, end.max_y))

    def test_preview_is_read_only_and_invalid_parameters_do_not_write(self):
        c = Commands()
        initial = c.guard()
        args = ("OO", self.family, 20, (100, 30))
        for opts in ({"alignment": "justify"}, {"letter_spacing_mm": -1},
                     {"letter_spacing_mm": True}, {"letter_spacing_mm": 400},
                     {"letter_spacing_mm": float("nan")}):
            with self.subTest(opts=opts):
                with self.assertRaises(WorkbenchError) as raised:
                    c.create_text_outlines(*args, **initial, **opts)
                self.assertEqual(raised.exception.code, "INVALID_ARGUMENT")
                self.assertEqual(c.guard(), initial)
                self.assertEqual(c.document.drawing.entities, ())
        options = dict(alignment="right", letter_spacing_mm=2.5)
        draft = c.create_text_outlines(*args, **initial, preview=True, **options)
        self.assertEqual(len(draft["preview"]), 4)  # The counters of both O's survive.
        self.assertEqual(c.guard(), initial)
        self.assertEqual(c.document.drawing.entities, ())
        c.create_text_outlines(*args, **initial, **options)
        geometry = tuple(e.geometry for e in c.document.drawing.entities)
        self.assertEqual(geometry, tuple(geometry_from_dict(g["type"], g) for g in draft["preview"]))
        with self.assertRaises(WorkbenchError) as raised:
            c.create_text_outlines(*args, **initial, **options)
        self.assertEqual(raised.exception.code, "STALE_DOCUMENT")
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing.entities, ())
        c.redo(**c.guard())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "text-layout.cad.json"
            c.save_project_as(path, **c.guard())
            reopened = Commands()
            reopened.open_project(path, **reopened.guard())
            self.assertEqual(tuple(e.geometry for e in reopened.document.drawing.entities), geometry)

    def test_desktop_and_mcp_preview_same_outlines(self):
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QFontComboBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        with tempfile.TemporaryDirectory() as tmp:
            window = WorkbenchWindow(Path(tmp))
            try:
                c = window.commands
                action = next(a for a in window.actions() if a.text() == "文字转轮廓")
                action.trigger()
                dialog = window._operation_form
                fields = {w.accessibleName(): w for w in dialog.findChildren(QLineEdit)}
                for key, value in {"单行文字": "HH", "字高 (mm)": "20", "附加字距 (mm)": "2.5",
                                   "基线锚点 X (mm)": "100", "基线锚点 Y (mm)": "30"}.items():
                    fields[key].setText(value)
                dialog.findChild(QFontComboBox).setCurrentFont(QFont(self.family))
                choice = next(w for w in dialog.findChildren(QComboBox) if w.accessibleName() == "基线对齐")
                choice.setCurrentIndex(choice.findData("center"))
                guard = c.guard()
                next(b for b in dialog.findChildren(QPushButton) if b.text() == "预览").click()
                self.assertEqual(c.guard(), guard)

                async def request():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, args:
                               {"ok": True, "result": c.call_local(name, args, ws)}):
                        reply = await make_server(Path(tmp)).call_tool("create_text_outlines", {
                            **guard, "text": "HH", "font_family": self.family, "height_mm": 20.0,
                            "baseline_mm": [100.0, 30.0], "alignment": "center", "letter_spacing_mm": 2.5,
                            "preview": True,
                        })
                        return reply.structured_content["result"]["preview"]

                mcp = asyncio.run(request())
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
                self.assertEqual(tuple(e.geometry for e in c.document.drawing.entities),
                                 tuple(geometry_from_dict(g["type"], g) for g in mcp))
            finally:
                window.hide()
                window.deleteLater()
                self.app.processEvents()
