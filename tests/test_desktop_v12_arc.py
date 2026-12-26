"""V1.2 blank drawing and public synthetic three-point arc interaction regressions."""

from math import atan2, degrees, hypot, sqrt
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent, QPainterPath
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Arc


class MouseArcTests(unittest.TestCase):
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

    def start_arc(self, window):
        self.click_draw_action(window, "鼠标画三点圆弧")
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

    def assert_preview_bounds(self, window, bounds):
        shape, = window.canvas._preview
        box = shape.boundingRect()
        self.assertIn(QPainterPath.ElementType.CurveToElement,
                      {shape.elementAt(i).type for i in range(shape.elementCount())})
        for got, want in zip((box.left(), box.top(), box.right(), box.bottom()), bounds):
            self.assertAlmostEqual(got, want, places=8)

    def assert_arc(self, geometry, points, center, radius, start_deg, sweep_deg):
        self.assertIsInstance(geometry, Arc)
        cx, cy = geometry.center
        self.assertAlmostEqual(cx, center[0], places=10)
        self.assertAlmostEqual(cy, center[1], places=10)
        self.assertAlmostEqual(geometry.radius, radius, places=10)
        self.assertAlmostEqual((geometry.start_angle - start_deg + 180) % 360 - 180, 0, places=8)
        sweep = geometry.end_angle - geometry.start_angle
        self.assertGreater(sweep, 0)
        self.assertAlmostEqual(sweep, sweep_deg, places=8)
        for index, (x, y) in enumerate(points):
            self.assertAlmostEqual(hypot(x - cx, y - cy), radius, places=10)
            travel = (degrees(atan2(y - cy, x - cx)) - geometry.start_angle) % 360
            if index == 1:
                self.assertGreater(travel, 1e-8)
                self.assertLess(travel, sweep - 1e-8)
            else:
                self.assertLess(min(travel, 360 - travel, abs(travel - sweep)), 1e-8)

    def test_blank_clicks_create_a_minor_arc_and_one_edit_survives_reopen(self):
        first, through, end = (5, 0), (3, 4), (0, 5)
        window = self.open_window()
        cancel = self.start_arc(window)
        self.click(window, *first)
        self.assertIn("单击经过点", window.status.text())
        self.move(window, *through)
        self.assertFalse(window.canvas._preview)
        self.click(window, *through)
        self.assertIn("单击终点完成", window.status.text())
        self.move(window, *end)
        self.assert_preview_bounds(window, (0, -5, 5, 0))
        self.assertEqual(window.commands.document.revision, 0)
        self.assertFalse(window.commands.document.can_undo)
        self.click(window, *end)
        entity, = window.commands.document.drawing.entities
        self.assert_arc(entity.geometry, (first, through, end), (0, 0), 5, 0, 90)
        self.assertEqual(window.commands.document.revision, 1)
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertFalse(cancel.isVisible())
        window.commands.undo(**window.commands.guard())
        self.assertEqual(window.commands.document.drawing.entities, ())
        self.assertFalse(window.commands.document.can_undo)
        window.commands.redo(**window.commands.guard())
        path = window.workspace / "arc.cad.json"
        window.commands.save_project_as(path, **window.commands.guard())
        window.commands.open_project(path, **window.commands.guard())
        reopened, = window.commands.document.drawing.entities
        self.assertEqual((reopened.id, reopened.layer, reopened.geometry), (entity.id, entity.layer, entity.geometry))

    def test_clockwise_clicks_keep_the_chosen_major_locus_in_ccw_storage(self):
        first, through, end = (5, 0), (0, -5), (0, 5)
        window = self.open_window()
        self.start_arc(window)
        self.click(window, *first)
        self.click(window, *through)
        self.move(window, *end)
        self.assert_preview_bounds(window, (-5, -5, 5, 5))
        self.click(window, *end)
        entity, = window.commands.document.drawing.entities
        self.assert_arc(entity.geometry, (first, through, end), (0, 0), 5, 90, 270)
        outside = (degrees(atan2(4, 3)) - entity.geometry.start_angle) % 360
        self.assertGreater(outside, 270)  # The short alternative would go through this point.

    def test_repeated_and_collinear_picks_keep_a_retryable_draft_without_editing(self):
        window = self.open_window()
        cancel = self.start_arc(window)
        self.click(window, -4, 0)
        self.click(window, -4, 0)
        self.assertIn("不同的点", window.status.text())
        self.assertIn("单击经过点", window.status.text())
        self.assertFalse(window.canvas._preview)
        self.click(window, 0, 0)
        self.assertIn("单击终点完成", window.status.text())
        for rejected in ((4, 0), (-4, 0), (0, 0)):
            with self.subTest(point=rejected):
                self.move(window, 0, 4)
                self.assertTrue(window.canvas._preview)
                self.move(window, *rejected)
                self.assertFalse(window.canvas._preview)
                self.click(window, *rejected)
                self.assertIn("不共线", window.status.text())
                self.assertTrue(window.canvas.picking)
                self.assertTrue(cancel.isVisible())
                self.assertEqual(window.commands.document.revision, 0)
                self.assertEqual(window.commands.document.drawing.entities, ())
        self.click(window, 0, 4)
        entity, = window.commands.document.drawing.entities
        self.assert_arc(entity.geometry, ((-4, 0), (0, 0), (0, 4)), (-2, 2), sqrt(8), 225, 180)

    def test_three_nearby_mouse_clicks_use_the_same_snapped_arc_as_the_preview(self):
        window = self.open_window()
        first, through, end = (5, 0), (3, 4), (0, 5)
        window.commands.create_line(first, through, **window.commands.guard())
        window.commands.create_line(end, (-4, 7), **window.commands.guard())
        window.snap_enabled.setChecked(True)
        self.start_arc(window)
        self.click(window, *first, offset=QPoint(1, 2))
        self.click(window, *through, offset=QPoint(-1, 2))
        self.move(window, *end, offset=QPoint(2, 1))
        self.assertEqual(window.canvas._snap_marker["point_mm"], [0, 5])
        self.assert_preview_bounds(window, (0, -5, 5, 0))
        self.click(window, *end, offset=QPoint(2, 1))
        self.assertEqual(window.commands.document.revision, 3)
        self.assert_arc(window.commands.document.drawing.entities[-1].geometry,
                        (first, through, end), (0, 0), 5, 0, 90)

    def test_mouse_cancel_and_escape_retire_the_arc_preview(self):
        window = self.open_window()
        for escape in (False, True):
            with self.subTest(escape=escape):
                cancel = self.start_arc(window)
                self.click(window, 5, 0)
                self.click(window, 3, 4)
                self.move(window, 0, 5)
                self.assertTrue(window.canvas._preview)
                if escape:
                    QTest.keyClick(window.canvas, Qt.Key.Key_Escape)
                else:
                    QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)
                self.assertFalse(window.canvas.picking)
                self.assertFalse(window.canvas._preview)
                self.assertFalse(cancel.isVisible())
                self.assertEqual(window.commands.document.revision, 0)
                self.assertEqual(window.commands.document.drawing.entities, ())

    def test_reopen_during_third_click_cannot_write_an_arc_using_the_retired_draft(self):
        window = self.open_window()
        path = window.workspace / "existing.cad.json"
        window.commands.save_project_as(path, **window.commands.guard())
        guard = window.commands.guard()
        original = path.read_bytes()
        retired = self.start_arc(window)
        self.click(window, 5, 0)
        self.click(window, 3, 4)
        self.move(window, 0, 5)
        pos = self.pixel(window, 0, 5)
        QTest.mousePress(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        window.commands.open_project(path, **guard)
        self.assertEqual(window.commands.document.revision, guard["expected_revision"])
        self.assertNotEqual(window.commands.document.id, guard["document_id"])
        self.assertFalse(retired.isVisible())
        retired.clicked.emit()
        QTest.mouseRelease(window.canvas.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertEqual(window.commands.document.drawing.entities, ())
        self.assertEqual(path.read_bytes(), original)

    def test_original_numeric_three_point_arc_uses_the_same_exact_geometry(self):
        window = self.open_window()
        self.click_draw_action(window, "三点圆弧")
        dialog = next(d for d in window.findChildren(QDialog)
                      if d.isVisible() and d.windowTitle() == "三点圆弧")
        fields = dialog.findChildren(QLineEdit)
        self.assertEqual(len(fields), 6)
        for field, value in zip(fields, ("5", "0", "3", "4", "0", "5")):
            field.setText(value)
        ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        QTest.mouseClick(ok, Qt.MouseButton.LeftButton)
        entity, = window.commands.document.drawing.entities
        self.assert_arc(entity.geometry, ((5, 0), (3, 4), (0, 5)), (0, 0), 5, 0, 90)
