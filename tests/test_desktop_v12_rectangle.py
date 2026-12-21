"""V1.2 blank drawing and public synthetic rectangle interaction regressions."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Polyline


class MouseRectangleTests(unittest.TestCase):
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

    def start_rectangle(self, window):
        self.click_draw_action(window, "鼠标画矩形")
        cancel = next(button for button in window.findChildren(QPushButton, "cancelCanvasDrawing")
                      if button.isVisible())
        self.assertEqual(cancel.text(), "取消绘制")
        self.assertIn("单击第一个角点", window.status.text())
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

    def assert_rectangle(self, geometry, left, bottom, right, top):
        self.assertIsInstance(geometry, Polyline)
        self.assertTrue(geometry.closed)
        self.assertEqual([(p.x, p.y, p.bulge) for p in geometry.vertices],
                         [(left, bottom, 0), (right, bottom, 0), (right, top, 0), (left, top, 0)])
        self.assertEqual(len(tuple(geometry.segments())), 4)

    def test_blank_reverse_diagonal_has_one_closed_shape_and_survives_undo_and_reopen(self):
        window = self.open_window()
        cancel = self.start_rectangle(window)
        self.click(window, 8, 7)
        self.assertIn("单击对角点完成", window.status.text())
        self.move(window, -5, -4)
        preview, = window.canvas._preview
        self.assertEqual(preview.boundingRect(), QRectF(-5, -7, 13, 11))
        self.assertEqual(window.commands.document.revision, 0)
        self.assertFalse(window.commands.document.can_undo)
        self.click(window, -5, -4)
        entity, = window.commands.document.drawing.entities
        self.assert_rectangle(entity.geometry, -5, -4, 8, 7)
        self.assertEqual(window.commands.document.revision, 1)
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertFalse(cancel.isVisible())
        window.commands.undo(**window.commands.guard())
        self.assertEqual(window.commands.document.drawing.entities, ())
        self.assertFalse(window.commands.document.can_undo)
        window.commands.redo(**window.commands.guard())
        path = window.workspace / "reverse.cad.json"
        window.commands.save_project_as(path, **window.commands.guard())
        original = path.read_bytes()
        window.commands.open_project(path, **window.commands.guard())
        shown, = window.commands.document.drawing.entities
        self.assertEqual((shown.id, shown.layer, shown.geometry), (entity.id, entity.layer, entity.geometry))
        self.assertEqual(path.read_bytes(), original)

    def test_zero_spans_clear_preview_without_consuming_the_first_corner(self):
        window = self.open_window()
        cancel = self.start_rectangle(window)
        self.click(window, 8, 7)
        for x, y in ((8, -4), (-5, 7), (8, 7)):
            with self.subTest(point=(x, y)):
                self.move(window, -5, -4)
                self.assertTrue(window.canvas._preview)
                self.move(window, x, y)
                self.assertFalse(window.canvas._preview)
                self.click(window, x, y)
                self.assertTrue(cancel.isVisible())
                self.assertTrue(window.canvas.picking)
                self.assertIn("X 和 Y", window.status.text())
                self.assertEqual(window.commands.document.revision, 0)
                self.assertEqual(window.commands.document.drawing.entities, ())
        self.click(window, -5, -4)
        entity, = window.commands.document.drawing.entities
        self.assert_rectangle(entity.geometry, -5, -4, 8, 7)
        self.assertEqual(window.commands.document.revision, 1)

    def test_nearby_mouse_clicks_snap_to_both_exact_corners(self):
        window = self.open_window()
        first = window.commands.create_line((1, 2), (7, 6), **window.commands.guard())["entity_id"]
        window.snap_enabled.setChecked(True)
        self.start_rectangle(window)
        self.click(window, 7, 6, QPoint(1, -2))
        self.move(window, 1, 2, QPoint(2, 1))
        marker = window.canvas._snap_marker
        self.assertEqual((marker["entity_id"], marker["point_mm"]), (first, [1, 2]))
        preview, = window.canvas._preview
        self.assertEqual(preview.boundingRect(), QRectF(1, -6, 6, 4))
        self.click(window, 1, 2, QPoint(2, 1))
        line, rectangle = window.commands.document.drawing.entities
        self.assertEqual(line.id, first)
        self.assert_rectangle(rectangle.geometry, 1, 2, 7, 6)
        self.assertEqual(window.commands.document.revision, 2)

    def test_cancel_after_window_shrinks_is_visible_and_preserves_the_document(self):
        window = self.open_window()
        window.commands.create_line((-5, -4), (6, -4), **window.commands.guard())
        document = window.commands.document
        selection, before = document.selection, document.drawing
        cancel = self.start_rectangle(window)
        self.click(window, 8, 7)
        self.move(window, -5, -4)
        self.assertTrue(window.canvas._preview)
        window.resize(820, 460)
        self.application.processEvents()
        self.assertTrue(cancel.isVisible())
        self.assertTrue(window.rect().contains(QRect(cancel.mapTo(window, QPoint()), cancel.size())))
        self.assertTrue(window.canvas.picking)
        self.move(window, -4, -3)
        self.assertTrue(window.canvas._preview)
        QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertIs(window.commands.document, document)
        self.assertIs(document.drawing, before)
        self.assertEqual(document.selection, selection)
        self.assertEqual(document.revision, 1)

    def test_same_file_and_revision_reopen_rejects_inflight_second_click(self):
        window = self.open_window()
        window.commands.create_line((0, 0), (5, 1), **window.commands.guard())
        path = window.workspace / "original.cad.json"
        window.commands.save_project_as(path, **window.commands.guard())
        window.commands.open_project(path, **window.commands.guard())
        window.canvas.resetTransform()
        window.canvas.scale(8, 8)
        window.canvas.centerOn(QPointF())
        guard = window.commands.guard()
        original_bytes = path.read_bytes()
        original_entities = window.commands.document.drawing.entities
        cancel = self.start_rectangle(window)
        self.click(window, 0, 0)
        self.move(window, 10, 5)
        position = self.pixel(window, 10, 5)
        QTest.mousePress(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=position)
        window.commands.open_project(path, **guard)
        self.assertEqual(window.commands.document.revision, guard["expected_revision"])
        self.assertNotEqual(window.commands.document.id, guard["document_id"])
        self.assertFalse(cancel.isVisible())
        cancel.clicked.emit()
        QTest.mouseRelease(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=position)
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertEqual(window.commands.document.drawing.entities, original_entities)
        self.assertEqual(path.read_bytes(), original_bytes)

    def test_original_numeric_rectangle_still_uses_explicit_dimensions(self):
        window = self.open_window()
        self.click_draw_action(window, "矩形")
        dialog = next(d for d in window.findChildren(QDialog)
                      if d.isVisible() and d.windowTitle() == "绘制矩形")
        edits = dialog.findChildren(QLineEdit)
        self.assertEqual(len(edits), 4)
        for field, value in zip(edits, ("3", "-2", "7", "4")):
            field.setText(value)
        ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        QTest.mouseClick(ok, Qt.MouseButton.LeftButton)
        entity, = window.commands.document.drawing.entities
        self.assert_rectangle(entity.geometry, 3, -2, 10, 2)
