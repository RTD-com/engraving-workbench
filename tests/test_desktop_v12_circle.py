"""V1.2 blank drawing and public synthetic circle interaction regressions."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Circle


class MouseCircleTests(unittest.TestCase):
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

    def start_circle(self, window):
        bar = window.menuBar()
        draw = next(action for action in bar.actions() if action.text() == "绘制")
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(draw).center())
        menu = draw.menu()
        self.application.processEvents()
        self.assertTrue(menu.isVisible())
        target = next(action for action in menu.actions() if action.text() == "鼠标画圆")
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(target).center())
        self.application.processEvents()
        cancel = next(button for button in window.findChildren(QPushButton, "cancelCanvasDrawing")
                      if button.isVisible())
        self.assertEqual(cancel.text(), "取消绘制")
        self.assertIn("单击圆心", window.status.text())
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

    def assert_circle_preview(self, window, x, y, radius):
        preview, = window.canvas._preview
        bounds = preview.boundingRect()
        self.assertEqual(bounds.center(), QPointF(x, -y))
        self.assertEqual((bounds.width(), bounds.height()), (2 * radius, 2 * radius))

    def test_mouse_circle_from_blank_previews_and_commits_oblique_euclidean_radius(self):
        window = self.open_window()
        cancel = self.start_circle(window)
        guard = window.commands.guard()
        self.click(window, 4, -6)
        self.assertIn("单击圆周点完成", window.status.text())
        self.assertFalse(window.canvas._preview)
        self.move(window, 10, 2)
        self.assert_circle_preview(window, 4, -6, 10)
        self.move(window, 7, -2)
        self.assert_circle_preview(window, 4, -6, 5)
        self.assertEqual(window.commands.guard(), guard)
        self.assertFalse(window.commands.document.can_undo)
        self.assertEqual(window.commands.document.drawing.entities, ())
        self.click(window, 7, -2)
        entity, = window.commands.document.drawing.entities
        self.assertEqual(entity.geometry, Circle((4, -6), 5))
        self.assertEqual(window.commands.document.revision, 1)
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertFalse(cancel.isVisible())
        window.commands.undo(**window.commands.guard())
        self.assertEqual(window.commands.document.drawing.entities, ())
        self.assertFalse(window.commands.document.can_undo)
        window.commands.redo(**window.commands.guard())
        self.assertEqual(window.commands.document.drawing.entities, (entity,))
        project = window.workspace / "circle.cad.json"
        window.commands.save_project_as(project, **window.commands.guard())
        window.commands.open_project(project, **window.commands.guard())
        saved, = window.commands.document.drawing.entities
        self.assertEqual((saved.id, saved.layer, saved.geometry), (entity.id, entity.layer, entity.geometry))

    def test_coincident_radius_click_does_not_commit_or_lose_center(self):
        window = self.open_window()
        cancel = self.start_circle(window)
        self.click(window, 4, -6)
        self.move(window, 7, -2)
        self.assertTrue(window.canvas._preview)
        self.move(window, 4, -6)
        self.assertFalse(window.canvas._preview)
        self.click(window, 4, -6)
        self.assertTrue(cancel.isVisible())
        self.assertTrue(window.canvas.picking)
        self.assertIn("单击圆周点完成", window.status.text())
        self.assertEqual(window.commands.document.revision, 0)
        self.click(window, 10, 2)
        item, = window.commands.document.drawing.entities
        self.assertEqual(item.geometry, Circle((4, -6), 10))

    def test_preview_and_commit_share_the_same_snapped_edge(self):
        window = self.open_window()
        window.commands.create_line((0, 0), (3, 4), **window.commands.guard())
        window.snap_enabled.setChecked(True)
        self.start_circle(window)
        self.click(window, 0, 0, QPoint(2, 1))
        self.move(window, 3, 4, QPoint(2, -1))
        self.assertEqual(window.canvas._snap_marker["point_mm"], [3, 4])
        self.assert_circle_preview(window, 0, 0, 5)
        window.snap_enabled.setChecked(False)
        self.assertIsNone(window.canvas._snap_marker)
        self.assertFalse(window.canvas._preview)
        window.snap_enabled.setChecked(True)
        self.move(window, 3, 4, QPoint(2, -1))
        self.assert_circle_preview(window, 0, 0, 5)
        self.click(window, 3, 4, QPoint(2, -1))
        self.assertEqual(window.commands.document.drawing.entities[-1].geometry, Circle((0, 0), 5))
        self.assertEqual(window.commands.document.revision, 2)

    def test_pan_and_mouse_cancel_leave_the_blank_canvas_unchanged(self):
        window = self.open_window()
        cancel = self.start_circle(window)
        self.click(window, 0, 0)
        self.move(window, 3, 4)
        self.assertTrue(window.canvas._preview)
        viewport = window.canvas.viewport()
        at = self.pixel(window, 3, 4)
        scroll = window.canvas.horizontalScrollBar()
        previous = scroll.value()
        QTest.mousePress(viewport, Qt.MouseButton.MiddleButton, pos=at)
        self.move_at(window, at + QPoint(15, 10), Qt.MouseButton.MiddleButton)
        QTest.mouseRelease(viewport, Qt.MouseButton.MiddleButton, pos=at + QPoint(15, 10))
        self.assertNotEqual(scroll.value(), previous)
        self.assertTrue(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertEqual(window.commands.document.revision, 0)
        self.move(window, 6, 8)
        self.assert_circle_preview(window, 0, 0, 10)
        QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertEqual(window.commands.document.revision, 0)
        self.assertEqual(window.commands.document.drawing.entities, ())

    def test_late_circle_release_and_cancel_do_not_act_on_the_next_picker(self):
        window = self.open_window()
        retired_cancel = self.start_circle(window)
        self.click(window, 0, 0)
        self.move(window, 3, 4)
        at = self.pixel(window, 3, 4)
        QTest.mousePress(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)
        next(action for action in window.actions() if action.text() == "连续多段线").trigger()
        self.assertFalse(retired_cancel.isVisible())
        retired_cancel.clicked.emit()
        QTest.mouseRelease(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)
        self.assertTrue(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertIn("已拾取 0 点", window.status.text())
        self.assertEqual(window.commands.document.revision, 0)

    def test_reopen_at_same_revision_retires_circle_and_its_preview(self):
        window = self.open_window()
        project = window.workspace / "empty.cad.json"
        window.commands.save_project_as(project, **window.commands.guard())
        guard = window.commands.guard()
        cancel = self.start_circle(window)
        self.click(window, 0, 0)
        self.move(window, 3, 4)
        self.assertTrue(window.canvas._preview)
        window.commands.open_project(project, **guard)
        self.assertFalse(cancel.isVisible())
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertNotEqual(window.commands.guard()["document_id"], guard["document_id"])
        self.assertEqual(window.commands.document.revision, guard["expected_revision"])
        self.click(window, 3, 4)
        self.assertEqual(window.commands.document.drawing.entities, ())
