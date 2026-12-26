"""V1.2 blank drawing and public synthetic line interaction regressions."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Line


class MouseLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def open_window(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        window = WorkbenchWindow(Path(workspace.name))
        def dispose():
            window.hide()
            window.deleteLater()
            self.application.processEvents()

        self.addCleanup(dispose)
        window.resize(880, 550)
        window.show()
        self.application.processEvents()
        window.canvas.resetTransform()
        window.canvas.scale(8, 8)
        window.canvas.centerOn(QPointF())
        window.snap_enabled.setChecked(False)
        return window

    def click_draw_action(self, window, title):
        bar = window.menuBar()
        draw = next(action for action in bar.actions() if action.text() == "绘制")
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(draw).center())
        menu = draw.menu()
        self.application.processEvents()
        self.assertTrue(menu.isVisible())
        target = next(action for action in menu.actions() if action.text() == title)
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(target).center())
        self.application.processEvents()

    def start_line(self, window):
        self.click_draw_action(window, "鼠标画直线")
        cancel = next(button for button in window.findChildren(QPushButton, "cancelCanvasDrawing")
                      if button.isVisible())
        self.assertEqual(cancel.text(), "取消绘制")
        self.assertIn("单击起点", window.status.text())
        return cancel

    def pixel(self, window, x, y, offset=QPoint()):
        p = window.canvas.mapFromScene(QPointF(x, -y)) + offset
        self.assertTrue(window.canvas.viewport().rect().contains(p))
        return p

    def click(self, window, x, y, offset=QPoint()):
        QTest.mouseClick(window.canvas.viewport(), Qt.MouseButton.LeftButton,
                         pos=self.pixel(window, x, y, offset))

    def move_at(self, window, at, buttons=Qt.MouseButton.NoButton):
        viewport = window.canvas.viewport()
        # Use a viewport mouse event, independent of Qt offscreen's process-global cursor.
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(at), QPointF(viewport.mapToGlobal(at)),
                            Qt.MouseButton.NoButton, buttons, Qt.KeyboardModifier.NoModifier)
        self.application.sendEvent(viewport, event)

    def move(self, window, x, y, offset=QPoint()):
        self.move_at(window, self.pixel(window, x, y, offset))

    def assert_line_preview(self, window, start, end):
        path, = window.canvas._preview
        self.assertEqual(path.elementCount(), 2)
        points = tuple((path.elementAt(i).x, -path.elementAt(i).y) for i in range(2))
        self.assertEqual(points, (start, end))

    def test_blank_mouse_line_previews_two_directed_endpoints_and_commits_once(self):
        window = self.open_window()
        cancel = self.start_line(window)
        start, end = (3, -2), (-5, 4)
        self.click(window, *start)
        self.assertIn("单击终点完成", window.status.text())
        self.move(window, *end)
        self.assert_line_preview(window, start, end)
        self.assertEqual(window.commands.document.revision, 0)
        self.assertEqual(window.commands.document.drawing.entities, ())
        self.click(window, *end)
        entity, = window.commands.document.drawing.entities
        self.assertEqual(entity.geometry, Line(start, end))
        self.assertEqual(window.commands.document.revision, 1)
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertFalse(cancel.isVisible())
        window.commands.undo(**window.commands.guard())
        self.assertEqual(window.commands.document.drawing.entities, ())
        self.assertFalse(window.commands.document.can_undo)
        window.commands.redo(**window.commands.guard())
        path = window.workspace / "line.cad.json"
        window.commands.save_project_as(path, **window.commands.guard())
        window.commands.open_project(path, **window.commands.guard())
        reopened, = window.commands.document.drawing.entities
        self.assertEqual((reopened.id, reopened.layer, reopened.geometry), (entity.id, entity.layer, entity.geometry))

    def test_coincident_snapped_endpoints_do_not_advance_or_leave_a_ghost(self):
        window = self.open_window()
        window.commands.create_line((0, 0), (8, 4), **window.commands.guard())
        window.snap_enabled.setChecked(True)
        self.start_line(window)
        self.click(window, 8, 4, QPoint(2, 1))
        self.move(window, 0, 0, QPoint(2, -1))
        self.assert_line_preview(window, (8, 4), (0, 0))
        self.move(window, 8, 4, QPoint(-2, -1))
        self.assertFalse(window.canvas._preview)
        self.click(window, 8, 4, QPoint(-2, -1))
        self.assertTrue(window.canvas.picking)
        self.assertIn("不能重合", window.status.text())
        self.assertEqual(window.commands.document.revision, 1)
        self.click(window, 0, 0, QPoint(2, -1))
        former, drawn = window.commands.document.drawing.entities
        self.assertEqual(former.geometry, Line((0, 0), (8, 4)))
        self.assertEqual(drawn.geometry, Line((8, 4), (0, 0)))
        self.assertEqual(window.commands.document.revision, 2)

    def test_the_final_release_not_the_last_hover_selects_the_end(self):
        window = self.open_window()
        self.start_line(window)
        self.click(window, 4, -2)
        self.move(window, 9, 9)
        self.assert_line_preview(window, (4, -2), (9, 9))
        self.click(window, 6, 3)
        entity, = window.commands.document.drawing.entities
        self.assertEqual(entity.geometry, Line((4, -2), (6, 3)))

    def test_mouse_cancel_and_escape_do_not_write_a_line(self):
        window = self.open_window()
        for esc in (False, True):
            with self.subTest(escape=esc):
                cancel = self.start_line(window)
                self.click(window, 4, -2)
                self.move(window, 6, 3)
                self.assertTrue(window.canvas._preview)
                if esc:
                    QTest.keyClick(window.canvas, Qt.Key.Key_Escape)
                else:
                    QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)
                self.assertFalse(window.canvas.picking)
                self.assertFalse(window.canvas._preview)
                self.assertFalse(cancel.isVisible())
                self.assertEqual(window.commands.document.revision, 0)
                self.assertEqual(window.commands.document.drawing.entities, ())

    def test_pending_line_release_cannot_choose_the_center_of_a_new_circle(self):
        window = self.open_window()
        old_cancel = self.start_line(window)
        self.click(window, 4, -2)
        self.move(window, 6, 3)
        at = self.pixel(window, 6, 3)
        QTest.mousePress(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)
        next(action for action in window.actions() if action.text() == "鼠标画圆").trigger()
        self.assertFalse(old_cancel.isVisible())
        old_cancel.clicked.emit()
        QTest.mouseRelease(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)
        self.assertTrue(window.canvas.picking)
        self.assertIn("单击圆心", window.status.text())
        self.assertFalse(window.canvas._preview)
        self.assertEqual(window.commands.document.revision, 0)

    def test_original_numeric_line_retains_explicit_input(self):
        window = self.open_window()
        self.click_draw_action(window, "直线")
        dialog = next(d for d in window.findChildren(QDialog)
                      if d.isVisible() and d.windowTitle() == "绘制直线")
        edits = dialog.findChildren(QLineEdit)
        self.assertEqual(len(edits), 4)
        for field, value in zip(edits, ("1.25", "-3", "7", "6.625")):
            field.setText(value)
        ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        QTest.mouseClick(ok, Qt.MouseButton.LeftButton)
        entity, = window.commands.document.drawing.entities
        self.assertEqual(entity.geometry, Line((1.25, -3), (7, 6.625)))
