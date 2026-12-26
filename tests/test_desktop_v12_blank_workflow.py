"""V1.2 public six-primitive blank-canvas gate using desktop mouse actions."""

from math import atan2, cos, degrees, hypot, radians, sin
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QPushButton, QToolButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Arc, Circle, Line, Polyline


class BlankCanvasMouseWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.window = WorkbenchWindow(self.workspace)
        self.window.resize(1120, 720)
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)
        self.canvas = self.window.canvas
        self.canvas.resetTransform()
        self.canvas.scale(8, 8)
        self.canvas.centerOn(QPointF(16, -5))
        self.commands = self.window.commands
        self.assertTrue(self.window.snap_enabled.isChecked())
        QTest.mouseClick(self.window.snap_enabled, Qt.MouseButton.LeftButton)
        self.assertFalse(self.window.snap_enabled.isChecked())

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def menu(self, name, choice):
        bar = self.window.menuBar()
        menu_action = next(action for action in bar.actions() if action.text() == name)
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(menu_action).center())
        menu = menu_action.menu()
        self.app.processEvents()
        self.assertTrue(menu.isVisible())
        action = next(action for action in menu.actions() if action.text() == choice)
        self.assertTrue(action.isEnabled())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()

    def pixel(self, point):
        x, y = point
        pos = self.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(self.canvas.viewport().rect().contains(pos))
        return pos

    def point(self, point):
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=self.pixel(point))

    def hover(self, point):
        viewport = self.canvas.viewport()
        pos = self.pixel(point)
        # Dispatch a Qt viewport event without relying on the offscreen global cursor.
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(pos), QPointF(viewport.mapToGlobal(pos)),
                            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        self.app.sendEvent(viewport, event)

    def draw_button(self, name, caption):
        button = next(b for b in self.window.findChildren(QPushButton, name) if b.isVisible())
        self.assertEqual(button.text(), caption)
        self.assertTrue(button.isEnabled())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def toolbar(self, action):
        button = next(b for b in self.window.findChildren(QToolButton)
                      if b.defaultAction() is action and b.isVisible())
        self.assertTrue(button.isEnabled())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def draw_fixed(self, title, points):
        guard = self.commands.guard()
        self.menu("绘制", title)
        for anchor in points[:-1]:
            self.point(anchor)
        self.hover(points[-1])
        self.assertTrue(self.canvas._preview)
        self.assertEqual(self.commands.guard(), guard)
        self.point(points[-1])
        self.assertEqual(self.commands.document.revision, guard["expected_revision"] + 1)
        self.assertFalse(self.canvas.picking)
        self.assertFalse(self.canvas._preview)

    def draw_polyline(self, title, points, caption):
        guard = self.commands.guard()
        self.menu("绘制", title)
        for point in points:
            self.point(point)
        self.assertTrue(self.canvas._preview)
        self.assertEqual(self.commands.guard(), guard)
        self.draw_button("finishCanvasDrawing", caption)
        self.assertEqual(self.commands.document.revision, guard["expected_revision"] + 1)
        self.assertFalse(self.canvas.picking)
        self.assertFalse(self.canvas._preview)

    def assert_polyline(self, geometry, points, closed):
        self.assertIsInstance(geometry, Polyline)
        self.assertEqual(geometry.closed, closed)
        self.assertEqual([(v.x, v.y, v.bulge) for v in geometry.vertices],
                         [(x, y, 0) for x, y in points])
        expected_edges = len(points) if closed else len(points) - 1
        self.assertEqual(len(tuple(geometry.segments())), expected_edges)

    def assert_joined_open_primitives(self, line, arc):
        self.assertEqual(line, Line((39, -8), (39, 0)))
        self.assertIsInstance(arc, Arc)
        cx, cy = arc.center
        self.assertAlmostEqual(cx, 34, places=9)
        self.assertAlmostEqual(cy, 0, places=9)
        self.assertAlmostEqual(arc.radius, 5, places=9)
        self.assertAlmostEqual((arc.start_angle + 180) % 360 - 180, 0, places=8)
        sweep = arc.end_angle - arc.start_angle
        self.assertAlmostEqual(sweep, 90, places=8)
        through = (37, 4)
        tx, ty = through[0] - cx, through[1] - cy
        self.assertAlmostEqual(hypot(tx, ty), arc.radius, places=9)
        angle = (degrees(atan2(ty, tx)) - arc.start_angle) % 360
        self.assertLess(0, angle)
        self.assertLess(angle, sweep)
        for degrees_, target in ((arc.start_angle, line.end), (arc.end_angle, (34, 5))):
            a = radians(degrees_)
            for got, want in zip((cx + arc.radius * cos(a), cy + arc.radius * sin(a)), target):
                self.assertAlmostEqual(got, want, places=9)
        self.assertNotEqual(line.start, (34, 5))

    def test_one_blank_window_six_primitives_by_mouse_with_cancel_undo_save_and_reopen(self):
        first_document = self.commands.document.id
        self.assertEqual(self.commands.document.drawing.entities, ())
        self.assertIsNone(self.commands.document.project_path)
        self.assertEqual(self.commands.document.revision, 0)

        self.draw_fixed("鼠标画矩形", ((28, 20), (0, 0)))
        self.draw_fixed("鼠标画圆", ((9, 8), (12, 8)))

        after_hole = self.commands.document.drawing
        before_cancel = self.commands.guard()
        self.menu("绘制", "鼠标画直线")
        self.point((-8, 4))
        self.hover((-4, 7))
        self.assertTrue(self.canvas._preview)
        self.draw_button("cancelCanvasDrawing", "取消绘制")
        self.assertIs(self.commands.document.drawing, after_hole)
        self.assertEqual(self.commands.guard(), before_cancel)
        self.assertFalse(self.canvas.picking)
        self.assertFalse(self.canvas._preview)

        self.draw_fixed("鼠标画直线", ((39, -8), (39, 0)))
        self.draw_fixed("鼠标画三点圆弧", ((39, 0), (37, 4), (34, 5)))
        open_points = [(1, -10), (5, -6), (10, -10)]
        closed_points = [(15, -10), (20, -6), (25, -10)]
        self.draw_polyline("连续多段线", open_points, "完成绘制")
        self.draw_polyline("连续闭合轮廓", closed_points, "闭合轮廓")

        entities = self.commands.document.drawing.entities
        outer, hole, line, arc, open_polyline, closed_polyline = (obj.geometry for obj in entities)
        self.assert_polyline(outer, [(0, 0), (28, 0), (28, 20), (0, 20)], True)
        self.assertEqual(hole, Circle((9, 8), 3))
        for coordinate, far_edge in zip(hole.center, (28, 20)):
            self.assertLess(0, coordinate - hole.radius)
            self.assertLess(coordinate + hole.radius, far_edge)
        self.assert_joined_open_primitives(line, arc)
        self.assert_polyline(open_polyline, open_points, False)
        self.assert_polyline(closed_polyline, closed_points, True)
        self.assertEqual(len({obj.id for obj in entities}), 6)
        self.assertTrue(all(obj.layer == "0" for obj in entities))
        self.assertEqual(self.commands.get_document()["entity_counts"],
                         {"POLYLINE": 3, "CIRCLE": 1, "LINE": 1, "ARC": 1})
        self.assertEqual(self.commands.document.id, first_document)
        self.assertEqual(self.commands.document.revision, 6)

        self.toolbar(self.window.undo_action)
        self.assertEqual(self.commands.document.drawing.entities, entities[:-1])
        self.toolbar(self.window.redo_action)
        self.assertEqual(self.commands.document.drawing.entities, entities)

        target = self.workspace / "six-mouse-shapes.cad.json"
        # Substitute only the OS filename selection: menus, writes, and reads are real.
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")) as choose:
            self.menu("文件", "另存为")
            choose.assert_called_once()
        written = target.read_bytes()
        self.assertTrue(written)
        self.assertFalse(self.commands.document.dirty)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(target), "")) as choose:
            self.menu("文件", "打开工程")
            choose.assert_called_once()

        self.assertNotEqual(self.commands.document.id, first_document)
        self.assertTrue(target.samefile(self.commands.document.project_path))
        self.assertEqual(self.commands.get_document()["units"], "mm")
        self.assertEqual(self.commands.document.drawing.entities, entities)
        self.assertEqual(target.read_bytes(), written)
        self.assertFalse(self.canvas.picking)
        self.assertFalse(self.canvas._preview)
