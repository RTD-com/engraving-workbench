"""One-arc layout preserves glyph shape and leaves the selected guide unchanged."""

import asyncio
from math import cos, pi, sin, sqrt
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import geometry_from_dict


def quarter_arc(c, radius=40):
    on_arc = radius / sqrt(2)
    return c.create_arc((radius, 0), (on_arc, on_arc), (0, radius), **c.guard())["entity_id"]


class ArcTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])
        families = set(QFontDatabase.families())
        cls.family = next((font for font in ("DejaVu Sans", "Arial", "Liberation Sans", "Microsoft YaHei")
                           if font in families), None)
        if cls.family is None:
            raise unittest.SkipTest("沿弧布字样件需要一种含拉丁字母的常用字体。")

    def test_each_glyph_is_rigid_on_analytic_tangent_and_spacing_follows_arc(self):
        from PySide6.QtGui import QFont, QFontMetricsF
        from engraving.glyphs import text_contours

        c = Commands()
        arc_id = quarter_arc(c)
        arc = c.document.drawing.entities[0].geometry
        # The first glyph anchor starts at (40,0) northbound or (0,40) eastbound.
        flat = text_contours("O", self.family, 10, (0, 0))
        for reverse in (False, True):
            placed = text_contours("O", self.family, 10, (0, 0), arc=arc, reverse=reverse)
            self.assertEqual(len(placed), 2)
            for outline, original in zip(placed, flat, strict=True):
                self.assertEqual(len(outline.vertices), len(original.vertices))
                self.assertTrue(outline.closed)
                for vertex, source in zip(outline.vertices, original.vertices, strict=True):
                    x, y = (source.x, 40 + source.y) if reverse else (40 - source.y, source.x)
                    self.assertAlmostEqual(vertex.x, x)
                    self.assertAlmostEqual(vertex.y, y)
        spacing = 2.5
        font = QFont(self.family)
        font.setPixelSize(1024)
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        font.setStyleStrategy(QFont.StyleStrategy.NoFontMerging | QFont.StyleStrategy.PreferOutline)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing * 1024 / 10)
        width = QFontMetricsF(font).horizontalAdvance("HH") * 10 / 1024
        straight = text_contours("HH", self.family, 10, (0, 0), letter_spacing_mm=spacing)
        # Isolate one identical H. Its displacement in the flat run gives its baseline advance.
        glyphs = (straight[0], straight[1])
        second_origin = glyphs[1].vertices[0].x - glyphs[0].vertices[0].x
        self.assertGreater(second_origin, spacing)
        for label, fraction in (("left", 0), ("center", .5), ("right", 1)):
            draft = c.create_arc_text_outlines("HH", self.family, 10, arc_id, alignment=label,
                                             letter_spacing_mm=spacing, preview=True, **c.guard())
            self.assertEqual(len(draft["preview"]), 2)
            for entry, distance in zip(draft["preview"], (0, second_origin), strict=True):
                glyph = geometry_from_dict(entry["type"], entry)
                angle = ((40 * pi / 2 - width) * fraction + distance) / 40
                for vertex, source in zip(glyph.vertices, glyphs[0].vertices, strict=True):
                    self.assertAlmostEqual(vertex.x, (40 - source.y) * cos(angle) - source.x * sin(angle), places=3)
                    self.assertAlmostEqual(vertex.y, (40 - source.y) * sin(angle) + source.x * cos(angle), places=3)

    def test_refuses_wrong_guide_short_arc_and_stale_revision_then_saves_undoably(self):
        c = Commands()
        arc = quarter_arc(c)
        short = quarter_arc(c, 2)
        circle = c.create_circle((5, 5), 3, **c.guard())["entity_id"]
        start, snapshot = c.guard(), c.document.drawing
        for guide, code in ((circle, "INVALID_TEXT_GUIDE"), (short, "INVALID_ARGUMENT"),
                            (arc[:8], "UNKNOWN_ENTITY")):
            with self.subTest(code=code):
                with self.assertRaises(WorkbenchError) as ex:
                    c.create_arc_text_outlines("OO", self.family, 10, guide, **start)
                self.assertEqual(ex.exception.code, code)
                self.assertEqual((c.guard(), c.document.drawing), (start, snapshot))
        draft = c.create_arc_text_outlines("OO", self.family, 10, arc, preview=True, **start)
        self.assertEqual((c.guard(), c.document.drawing), (start, snapshot))
        c.create_arc_text_outlines("OO", self.family, 10, arc, **start)
        updated = c.document.drawing
        self.assertEqual(updated.entities[:3], snapshot.entities)
        self.assertEqual(tuple(e.geometry for e in updated.entities[3:]),
                         tuple(geometry_from_dict(g["type"], g) for g in draft["preview"]))
        with self.assertRaises(WorkbenchError) as ex:
            c.create_arc_text_outlines("OO", self.family, 10, arc, **start)
        self.assertEqual(ex.exception.code, "STALE_DOCUMENT")
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing, snapshot)
        c.redo(**c.guard())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "arc-label.cad.json"
            c.save_project_as(path, **c.guard())
            new = Commands()
            new.open_project(path, **new.guard())
            self.assertEqual(new.document.drawing, updated)

    def test_desktop_and_mcp_are_equal_and_cancel_is_read_only(self):
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QCheckBox, QDialogButtonBox, QFontComboBox, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window = WorkbenchWindow(root)
            try:
                c = window.commands
                guide = quarter_arc(c)
                c.select_entities([guide])
                action = next(a for a in window.actions() if a.text() == "沿圆弧布字")

                def show_layout():
                    action.trigger()
                    panel = window._operation_form
                    next(w for w in panel.findChildren(QLineEdit) if w.accessibleName() == "单行文字").setText("OO")
                    panel.findChild(QFontComboBox).setCurrentFont(QFont(self.family))
                    panel.findChild(QCheckBox).setChecked(True)
                    return panel

                guard = c.guard()
                panel = show_layout()
                next(b for b in panel.findChildren(QPushButton) if b.text() == "预览").click()
                panel.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel).click()
                self.assertEqual(c.guard(), guard)

                async def request():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, args:
                               {"ok": True, "result": c.call_local(name, args, ws)}):
                        reply = await make_server(root).call_tool("create_arc_text_outlines", {
                            **guard, "text": "OO", "font_family": self.family, "height_mm": 10.0,
                            "arc_entity_id": guide, "reverse": True, "preview": True,
                        })
                        return reply.structured_content["result"]["preview"]

                expected = asyncio.run(request())
                panel = show_layout()
                panel.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
                self.assertEqual(tuple(e.geometry for e in c.document.drawing.entities[1:]),
                                 tuple(geometry_from_dict(g["type"], g) for g in expected))
            finally:
                window.hide()
                window.deleteLater()
                self.app.processEvents()
