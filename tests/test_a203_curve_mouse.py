"""A-203 ordinary desktop menu, real viewport picks and shared document history."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialogButtonBox, QLineEdit, QPushButton

from engraving.desktop import WorkbenchWindow


class NativeCurveMouseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.w = WorkbenchWindow(Path(self.directory))
        def close():
            self.w.hide()
            self.w.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        self.addCleanup(close)
        self.w.resize(1040, 720)
        self.w.show()
        self.app.processEvents()
        self.w.canvas.resetTransform()
        self.w.canvas.scale(8, 8)
        self.w.canvas.centerOn(QPointF())
        self.w.snap_enabled.setChecked(False)

    def menu(self, label):
        bar = self.w.menuBar()
        action = next(a for a in bar.actions() if a.text() == "绘制")
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(action).center())
        self.app.processEvents()
        menu = action.menu()
        self.assertTrue(menu.isVisible())
        action = next(a for a in menu.actions() if a.text() == label)
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()

    def pick(self, x, y):
        p = self.w.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(self.w.canvas.viewport().rect().contains(p))
        QTest.mouseClick(self.w.canvas.viewport(), Qt.MouseButton.LeftButton, pos=p)
        self.app.processEvents()

    def button(self, parent, name):
        b = next(b for b in parent.findChildren(QPushButton, name) if b.isVisible())
        self.assertTrue(b.isEnabled())
        QTest.mouseClick(b, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def test_native_spline_mouse_points_and_no_stale_confirmation(self):
        self.menu("原生通过点样条…")
        form = self.w._operation_form
        add = next(b for b in form.findChildren(QPushButton) if b.text() == "添加画布点")
        for xy in ((-3, 0), (1, 5), (6, 0)):
            QTest.mouseClick(add, Qt.MouseButton.LeftButton)
            self.pick(*xy)
        confirm = form.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        self.button(form, "commandPreview")
        self.assertTrue(confirm.isEnabled())
        form.findChild(QCheckBox, "curveClosed").setChecked(True)
        self.assertFalse(confirm.isEnabled())
        self.assertFalse(self.w.commands.document.can_undo)
        self.button(form, "commandPreview")
        QTest.mouseClick(confirm, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        e, = self.w.commands.document.drawing.entities
        self.assertTrue(e.geometry.closed)
        self.assertEqual([s.end for s in e.geometry.steps], [(1, 5), (6, 0), (-3, 0)])
        self.w.commands.undo(**self.w.commands.guard())
        self.assertFalse(self.w.commands.document.can_undo)

    def test_native_chain_explicit_handles_and_editing_invalidates_preview(self):
        self.menu("原生混合多义线…")
        form = self.w._operation_form
        self.button(form, "curveOrigin_pick")
        self.pick(0, 0)
        modes = form.findChild(QComboBox, "constructionMode")
        modes.setCurrentIndex(modes.findData("cubic"))
        for key, xy in (("out_control", (0, 4)), ("in_control", (4, 5)), ("end", (6, 1))):
            self.button(form, "cubic_" + key + "_pick")
            self.pick(*xy)
        self.button(form, "curveAdd")
        self.button(form, "commandPreview")
        buttons = form.findChild(QDialogButtonBox)
        confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.assertTrue(confirm.isEnabled())
        self.button(form, "curveUndoStep")
        self.assertFalse(confirm.isEnabled())
        self.button(form, "curveAdd")
        self.button(form, "commandPreview")
        QTest.mouseClick(confirm, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        e, = self.w.commands.document.drawing.entities
        self.assertEqual(e.geometry.steps[0].handles, ((0, 4), (4, 5)))
        self.assertFalse(e.geometry.closed)
