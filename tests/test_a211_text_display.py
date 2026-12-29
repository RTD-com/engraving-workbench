"""A-211 desktop display acceptance: no silent font substitution or text-to-cut geometry."""
from dataclasses import replace
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from engraving.canvas import Canvas, drawing_path
from engraving.document import Drawing, Entity, Layer
from engraving.editable_text import EditableText
from engraving.editable_text_display import font_report, render_text
from outline_support import OutlineTestCase


def master(font="A211 deliberately absent family", **changes):
    return replace(EditableText((10., 20.), "ABC", font, None, "horizontal", 12., 0., 3.), **changes)


class MissingFaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_missing_family_crossed_grid_and_native_mouse_selection(self):
        # Test the real view/scene rather than only the font-report helper.
        text = master(text="A\nB", direction="vertical", letter_spacing_mm=2.)
        drawing = Drawing(layers=(Layer("0"), Layer("notes", off=True)), entities=(
            Entity("label", text), Entity("hidden-label", text, "notes")))
        w = Canvas()
        try:
            w.resize(680, 420)
            w.show()
            self.app.setActiveWindow(w)
            w.setFocus()
            self.app.processEvents()
            w.render(drawing, (), fit=True)
            self.app.processEvents()
            self.assertEqual(list(w.items_by_id), ["label"])
            item = w.items_by_id["label"]
            self.assertEqual(item.text_report["status"],"missing_font")
            self.assertIsNone(item.text_report["used_family"])
            self.assertIn("交叉框", item.toolTip())
            self.assertEqual(item.path(), drawing_path(text))
            click = w.mapFromScene(item.path().boundingRect().center())
            self.assertTrue(w.viewport().rect().contains(click))
            QTest.mouseClick(w.viewport(), Qt.MouseButton.LeftButton, pos=click)
            self.assertEqual([i.entity_id for i in w.scene().selectedItems()], ["label"])
            w.set_preview((text,))
            self.assertEqual(w._preview[0], item.path())
            self.assertNotIn("glyphs", text.as_fields())
            self.assertEqual(drawing.entities[0].geometry, text)
        finally:
            w.close()
            w.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    def test_no_font_lookup_without_graphics_context_and_when_budget_exhausted(self):
        from engraving import editable_text_display as disp
        with patch.object(disp, "QGuiApplication") as gui, patch.object(disp, "QFontDatabase") as db:
            gui.instance.return_value = None
            self.assertEqual(render_text(master(), available_elements=0).report["status"],"display_limit")
            gui.instance.assert_not_called()
            db.families.assert_not_called()
        # QThread guard or no GUI must leave the master portable and unmodified.
        with patch.object(disp, "QThread") as thread:
            thread.currentThread.return_value = object()
            self.assertEqual(font_report(master())["status"], "unavailable")

    def test_unsupported_vertical_combining_sequence_keeps_original(self):
        text = master(text="e\N{COMBINING ACUTE ACCENT}", direction="vertical")
        report = font_report(text)
        self.assertEqual(report["status"], "unsupported_layout")
        self.assertEqual(text.text, "e\u0301")
        self.assertFalse(report["machining_geometry"])


class LocalFaceTests(OutlineTestCase):
    def test_primary_and_explicit_whole_text_fallback_no_license_claim(self):
        text = master(self.family, text="WOOD")
        original = render_text(text)
        sub = render_text(replace(text,font_family="A211 unknown",fallback_family=self.family))
        self.assertEqual(original.report["status"], "primary")
        self.assertEqual(sub.report["status"], "substituted")
        self.assertEqual(sub.report["used_family"], self.family)
        self.assertEqual(sub.report["attempts"][0]["status"], "missing_font")
        self.assertEqual(sub.report["license_status"], "not_checked")
        self.assertEqual(original.path,sub.path)

    def test_empty_rows_spacing_axis_and_logical_bounds(self):
        base = master(self.family,text="I")
        normal = render_text(base).path.boundingRect()
        horizontal = master(self.family, text="I\n\nI")
        vertical = replace(horizontal, direction="vertical")
        h, v = render_text(horizontal), render_text(vertical)
        self.assertEqual(h.report["status"],"primary")
        self.assertEqual(v.report["status"],"primary")
        self.assertAlmostEqual(h.path.boundingRect().height()-normal.height(),30.,places=5)
        self.assertAlmostEqual(v.path.boundingRect().width()-normal.width(),30.,places=5)
        twin = master(self.family,text="II")
        wide = render_text(replace(twin,letter_spacing_mm=2.)).path.boundingRect()
        self.assertGreater(wide.width(),render_text(twin).path.boundingRect().width())
        self.assertLessEqual(wide.right(), twin.anchor_mm[0] + 26.)
        stacked = master(self.family,text="II",direction="vertical",letter_spacing_mm=2.)
        self.assertAlmostEqual(render_text(stacked).path.boundingRect().height()-normal.height(),
                               14.,places=5)

    def test_unmapped_scalar_does_not_render_system_fallback_as_real_ink(self):
        text = master(self.family, text="A\U0010FFFD")
        r = font_report(text)
        self.assertEqual(r["status"], "missing_glyph")
        self.assertIn("U+10FFFD",r["missing_codepoints"])
        self.assertIsNone(r["used_family"])
        self.assertEqual(text.text, "A\U0010FFFD")
