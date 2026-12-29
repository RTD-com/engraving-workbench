"""Desktop handoff cases on independent synthetic design geometry, not shop samples."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLineEdit, QPushButton, QTextBrowser

from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.geometry import Circle


class IndustryUiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.w = WorkbenchWindow(Path(self.enterContext(TemporaryDirectory())).resolve())
        self.w.resize(1160, 780)
        self.w.show()
        self.c, self.doc = self.w.commands, self.w.commands.document
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def dispose(self):
        if self.w._operation_form:
            self.w._operation_form.reject()
        self.w.hide()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def click(self, widget):
        self.assertTrue(widget is not None and widget.isEnabled() and widget.isVisible())
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=widget.rect().center())
        self.app.processEvents()

    def menu(self, title, key):
        bar = self.w.menuBar()
        top = next(a for a in bar.actions() if a.text() == title)
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(top).center())
        self.app.processEvents()
        m = top.menu()
        self.assertTrue(m.isVisible())
        a = next(a for a in m.actions() if a.property("catalogEntryId") == key)
        self.assertTrue(a.isEnabled())
        QTest.mouseClick(m, Qt.MouseButton.LeftButton, pos=m.actionGeometry(a).center())
        self.app.processEvents()
        return self.w._operation_form

    def boundary(self):
        key = self.c.create_circle((2, -1), 12, **self.c.guard())["entity_id"]
        self.c.select_entities([key])
        return key

    @staticmethod
    def parameters():
        return dict(radius_mm=1, pitch_mm=[4, 5], anchor_mm=[1, 2], edge_gap_mm=.5)

    def external(self, key):
        return self.c.preview_industry_circles([key], self.parameters(), self.doc.selection_epoch, **self.c.guard())

    def fill(self, f):
        for name, value in (("Radius", "1"), ("PitchX", "4"), ("PitchY", "5"),
                            ("AnchorX", "1"), ("AnchorY", "2"), ("EdgeGap", ".5")):
            f.findChild(QLineEdit, "industry" + name).setText(value)

    def preview(self, form):
        self.click(form.findChild(QPushButton, "commandPreview"))

    @staticmethod
    def btn(form, name):
        return form.findChild(QDialogButtonBox).button(getattr(QDialogButtonBox.StandardButton, name))

    def test_directory_extension_never_launches_any_action(self):
        key = self.boundary()
        original, epoch = self.doc.drawing, self.doc.selection_epoch
        f = self.menu("视图", "view.industry.routes")
        families = f.findChild(QComboBox, "industryFamily")
        choices = f.findChild(QComboBox, "industryRoute")
        self.assertEqual(families.count(), 4)
        for i in range(families.count()):
            families.setCurrentIndex(i)
            choices.setCurrentIndex(choices.count() - 1)
            self.assertIn("扩展边界", choices.currentText())
            self.assertFalse(f.findChild(QPushButton, "industryOpenCommand").isEnabled())
            self.assertIn("没有可执行入口", f.findChild(QTextBrowser, "industryRouteDetails").toPlainText())
        self.click(self.btn(f, "Close"))
        self.assertIs(self.doc.drawing, original)
        self.assertEqual((self.doc.selection_epoch, self.doc.selection), (epoch, (key,)))

    def test_directory_opens_real_layout_form_with_group_selected_without_preview_or_mutation(self):
        a = self.boundary()
        b = self.c.create_line((-4, 8), (7, 9), **self.c.guard())["entity_id"]
        self.c.select_entities([b, a])
        old, rev = self.doc.drawing, self.doc.revision
        f = self.menu("视图", "view.industry.routes")
        choices = f.findChild(QComboBox, "industryRoute")
        choices.setCurrentIndex(next(i for i in range(choices.count()) if "成组" in choices.itemText(i)))
        self.click(f.findChild(QPushButton, "industryOpenCommand"))
        real = self.w._operation_form
        self.assertIsNotNone(real)
        self.assertIsNot(real, f)
        self.assertEqual(real.findChild(QComboBox, "designLayoutMode").currentData(), "group")
        self.assertFalse(self.btn(real, "Ok").isEnabled())
        self.assertIs(self.doc.drawing, old)
        self.assertEqual((self.doc.revision, self.doc.selection), (rev, (b, a)))

    def test_mouse_pick_then_make_independent_circles_and_undo(self):
        key = self.boundary()
        self.c.select_entities([])
        self.w.canvas.fit_all()
        self.assertIsNone(self.menu("绘制", "draw.industry.circle_fill"))
        view = self.w.canvas
        self.assertTrue(view.picking)
        # Actual eastmost boundary at (14,-1), Qt scene y is negated.
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(QPointF(14, 1)))
        self.app.processEvents()
        f = self.w._operation_form
        self.assertIsNotNone(f)
        self.assertEqual(self.doc.selection, (key,))
        old, rev = self.doc.drawing, self.doc.revision
        self.fill(f)
        self.preview(f)
        self.assertTrue(self.btn(f, "Ok").isEnabled())
        self.assertGreater(len(view._preview), 1)
        self.assertIn("原边界保留", f.findChild(QTextBrowser, "industryCircleResults").toPlainText())
        self.assertIs(self.doc.drawing, old)
        self.click(self.btn(f, "Ok"))
        self.assertEqual(self.doc.revision, rev + 1)
        self.assertEqual(self.doc.drawing.entities[0], old.entities[0])
        ids = set(self.doc.selection)
        self.assertNotIn(key, ids)
        self.assertGreater(len(ids), 1)
        self.assertTrue(all(isinstance(e.geometry, Circle) for e in self.doc.drawing.entities if e.id in ids))
        self.c.undo(**self.c.guard())
        self.assertEqual(self.doc.drawing, old)

    def test_edit_invalidates_overlay_and_rejects_nonfinite_or_missing_parameter(self):
        self.boundary()
        old = self.doc.drawing
        f = self.menu("绘制", "draw.industry.circle_fill")
        self.preview(f)
        self.assertFalse(self.btn(f, "Ok").isEnabled())
        self.fill(f)
        self.preview(f)
        oldtoken = self.c.review_industry_circle_preview()["token"]
        f.findChild(QLineEdit, "industryPitchX").setText("NaN")
        self.assertFalse(self.btn(f, "Ok").isEnabled())
        self.assertFalse(self.w.canvas._preview)
        self.preview(f)
        self.assertFalse(self.btn(f, "Ok").isEnabled())
        with self.assertRaises(WorkbenchError):
            self.c._confirm_industry_circles(oldtoken)
        self.click(self.btn(f, "Cancel"))
        self.assertIs(self.doc.drawing, old)

    def test_external_exact_ticket_not_replaced_by_a_new_proposal_or_applied_on_cancel(self):
        key = self.boundary()
        old = self.doc.drawing
        first = self.external(key)
        f = self.menu("编辑", "edit.industry.review")
        self.assertFalse(self.btn(f, "Ok").isEnabled())
        self.preview(f)
        self.assertEqual(len(self.w.canvas._preview), len(first["result_ids"]))
        new = self.external(key)
        self.assertNotEqual(first["token"], new["token"])
        self.click(self.btn(f, "Ok"))
        self.assertIs(self.doc.drawing, old)
        self.assertFalse(self.btn(f, "Ok").isEnabled())
        self.click(self.btn(f, "Cancel"))
        self.assertEqual(self.c.review_industry_circle_preview()["token"], new["token"])
        f = self.menu("编辑", "edit.industry.review")
        self.preview(f)
        self.click(self.btn(f, "Cancel"))
        with self.assertRaises(WorkbenchError):
            self.c.review_industry_circle_preview()
        self.assertIs(self.doc.drawing, old)

    def test_accepted_external_adds_only_its_reviewed_ids_and_declines_replay(self):
        key = self.boundary()
        packet = self.external(key)
        old = self.doc.drawing
        f = self.menu("编辑", "edit.industry.review")
        self.preview(f)
        self.assertIs(self.doc.drawing, old)
        self.click(self.btn(f, "Ok"))
        self.assertEqual(tuple(packet["result_ids"]), self.doc.selection)
        self.assertEqual(self.doc.drawing.entities[0], old.entities[0])
        self.assertIsNone(self.menu("编辑", "edit.industry.review"))
        self.c.undo(**self.c.guard())
        self.assertEqual(self.doc.drawing, old)
