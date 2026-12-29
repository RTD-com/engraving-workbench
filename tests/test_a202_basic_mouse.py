"""A-202 ordinary desktop menu, real viewport picks and shared document history."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLineEdit, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import DesignPoint, Ellipse


class BasicMouseTests(unittest.TestCase):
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

    def test_continuous_points_finish_once_cancel_and_undo(self):
        c = self.w.commands
        self.menu("鼠标画点列")
        self.pick(-4, -2)
        self.pick(3, 2)
        self.assertFalse(c.document.can_undo)
        self.assertEqual(len(self.w.canvas._preview_points), 2)
        self.button(self.w, "finishCanvasDrawing")
        a, b = c.document.drawing.entities
        self.assertEqual((a.geometry, b.geometry), (DesignPoint((-4, -2)), DesignPoint((3, 2))))
        self.assertEqual(c.document.revision, 1)
        self.menu("鼠标画点列")
        self.pick(1, 0)
        self.button(self.w, "cancelCanvasDrawing")
        self.assertEqual(c.document.revision, 1)
        self.assertFalse(self.w.canvas._preview_points)
        c.undo(**c.guard())
        self.assertFalse(c.document.drawing.entities)
        self.assertFalse(c.document.can_undo)

    def test_mouse_picks_native_ellipse_preview_and_input_change_disarms_commit(self):
        self.menu("基础图形构造…")
        form = self.w._operation_form
        modes = form.findChild(QComboBox, "constructionMode")
        modes.setCurrentIndex(modes.findData("ellipse_directed"))
        for key, coords in (("center_mm", (0, 0)), ("axis_point_mm", (6, 0)), ("width_point_mm", (0, 3))):
            self.button(form, "ellipse_directed_"+key+"_pick")
            self.assertTrue(self.w.canvas.picking)
            self.pick(*coords)
            self.assertTrue(form.isVisible())
        confirm = form.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        self.assertFalse(confirm.isEnabled())
        self.button(form, "commandPreview")
        self.assertTrue(confirm.isEnabled())
        self.assertFalse(self.w.commands.document.drawing.entities)
        field = form.findChild(QLineEdit, "ellipse_directed_width_point_mm")
        field.setText("0, 2")
        self.assertFalse(confirm.isEnabled())
        self.button(form, "commandPreview")
        QTest.mouseClick(confirm, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        e, = self.w.commands.document.drawing.entities
        self.assertEqual(e.geometry, Ellipse((0, 0), (6, 0), 1/3))
        self.w.commands.undo(**self.w.commands.guard())
        self.assertFalse(self.w.commands.document.drawing.entities)

    def test_switch_mode_after_preview_invalidates_then_cancel_creates_nothing(self):
        self.menu("基础图形构造…")
        form = self.w._operation_form
        modes = form.findChild(QComboBox, "constructionMode")
        form.findChild(QLineEdit, "point_position_mm").setText("2, -3")
        self.button(form, "commandPreview")
        buttons = form.findChild(QDialogButtonBox)
        self.assertTrue(buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
        modes.setCurrentIndex(modes.findData("circle_three_points"))
        self.assertFalse(buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled())
        QTest.mouseClick(buttons.button(QDialogButtonBox.StandardButton.Cancel), Qt.MouseButton.LeftButton)
        self.assertFalse(self.w.commands.document.can_undo)
        self.assertEqual(self.w.commands.document.revision, 0)
