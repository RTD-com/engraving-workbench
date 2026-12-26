"""Public synthetic desktop regression for V1.2 polyline mouse completion."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Polyline


class MousePolylineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def open_window(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        window = WorkbenchWindow(Path(workspace.name))
        self.addCleanup(window.deleteLater)
        window.resize(880, 550)
        window.show()
        self.application.processEvents()
        window.canvas.fit_all()
        window.snap_enabled.setChecked(False)
        return window

    def draw_menu(self, window, title):
        bar = window.menuBar()
        draw = next(action for action in bar.actions() if action.text() == "绘制")
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(draw).center())
        menu = draw.menu()
        self.application.processEvents()
        self.assertTrue(menu.isVisible())
        tool = next(action for action in menu.actions() if action.text() == title)
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(tool).center())
        self.application.processEvents()

    def buttons(self, window):
        controls = tuple(window.findChildren(QPushButton, name)
                         for name in ("finishCanvasDrawing", "cancelCanvasDrawing"))
        finish, cancel = (next(button for button in candidates if button.isVisible()) for candidates in controls)
        return finish, cancel

    def click_point(self, window, x, y):
        viewport = window.canvas.viewport()
        position = window.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(viewport.rect().contains(position))
        moved = window.canvas.mapToScene(position)
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=position)
        return (moved.x(), -moved.y())

    def assert_vertices(self, polyline, expected):
        self.assertIsInstance(polyline, Polyline)
        self.assertEqual(len(polyline.vertices), len(expected))
        for actual, target in zip(polyline.vertices, expected):
            for coordinate, wanted in zip(actual.xy, target):
                self.assertAlmostEqual(coordinate, wanted, places=10)
            self.assertEqual(actual.bulge, 0)

    def test_open_polyline_point_and_finish_are_mouse_only_and_one_edit(self):
        window = self.open_window()
        self.draw_menu(window, "连续多段线")
        finish, cancel = self.buttons(window)
        self.assertEqual(finish.text(), "完成绘制")
        self.assertFalse(finish.isEnabled())
        anchor = self.click_point(window, 0, 0)
        self.click_point(window, 0, 0)
        QTest.mouseClick(finish, Qt.MouseButton.LeftButton)
        self.assertFalse(finish.isEnabled())
        self.assertTrue(window.canvas.picking)
        target = self.click_point(window, 10, 5)
        self.assertTrue(window.canvas._preview)
        self.assertTrue(finish.isEnabled())
        self.assertEqual(window.commands.document.revision, 0)
        self.assertFalse(window.commands.document.can_undo)
        QTest.mouseClick(finish, Qt.MouseButton.LeftButton)
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertFalse(finish.isVisible())
        self.assertFalse(cancel.isVisible())
        entity, = window.commands.document.drawing.entities
        self.assertFalse(entity.geometry.closed)
        self.assert_vertices(entity.geometry, [anchor, target])
        self.assertEqual(window.commands.document.revision, 1)
        window.commands.undo(**window.commands.guard())
        self.assertEqual(window.commands.document.drawing.entities, ())
        self.assertFalse(window.commands.document.can_undo)
        window.commands.redo(**window.commands.guard())
        self.assertEqual(window.commands.document.drawing.entities, (entity,))

    def test_closed_polyline_mouse_completion_normalizes_repeated_first_point_and_reopens(self):
        window = self.open_window()
        self.draw_menu(window, "连续闭合轮廓")
        finish, _ = self.buttons(window)
        self.assertEqual(finish.text(), "闭合轮廓")
        self.click_point(window, 0, 0)
        self.click_point(window, 10, 0)
        self.click_point(window, 0, 0)
        self.assertFalse(finish.isEnabled())
        # A return to the first point with insufficient vertices must not close the draft.
        self.assertEqual(window.commands.document.revision, 0)
        self.click_point(window, 0, 5)
        self.assertTrue(finish.isEnabled())
        QTest.mouseClick(self.buttons(window)[1], Qt.MouseButton.LeftButton)
        self.assertEqual(window.commands.document.drawing.entities, ())

        self.draw_menu(window, "连续闭合轮廓")
        finish, _ = self.buttons(window)
        expected = [self.click_point(window, *p) for p in ((0, 0), (10, 0), (0, 5))]
        self.click_point(window, 0, 0)
        QTest.mouseClick(finish, Qt.MouseButton.LeftButton)
        entity, = window.commands.document.drawing.entities
        self.assertTrue(entity.geometry.closed)
        self.assert_vertices(entity.geometry, expected)
        self.assertEqual(window.commands.document.revision, 1)
        project = window.workspace / "closed.cad.json"
        window.commands.save_project_as(project, **window.commands.guard())
        window.commands.open_project(project, **window.commands.guard())
        saved, = window.commands.document.drawing.entities
        self.assertEqual((saved.id, saved.layer, saved.geometry), (entity.id, entity.layer, entity.geometry))

    def test_escape_and_mouse_cancel_leave_original_entities_and_selection_unchanged(self):
        window = self.open_window()
        window.commands.create_line((-5, -4), (6, -4), **window.commands.guard())
        entity, = window.commands.document.drawing.entities
        selection = window.commands.document.selection
        guard = window.commands.guard()
        for keyboard in (False, True):
            with self.subTest(keyboard=keyboard):
                self.draw_menu(window, "连续多段线")
                finish, cancel = self.buttons(window)
                self.click_point(window, 0, 0)
                self.click_point(window, 10, 5)
                self.assertTrue(finish.isEnabled())
                if keyboard:
                    QTest.keyClick(window.canvas, Qt.Key.Key_Escape)
                else:
                    QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)
                self.assertFalse(window.canvas.picking)
                self.assertFalse(window.canvas._preview)
                self.assertFalse(cancel.isVisible())
                self.assertEqual(window.commands.guard(), guard)
                self.assertEqual(window.commands.document.drawing.entities, (entity,))
                self.assertEqual(window.commands.document.selection, selection)

    def test_switch_retires_old_buttons_and_late_signals_do_not_use_the_new_picker(self):
        window = self.open_window()
        self.draw_menu(window, "连续多段线")
        old_finish, old_cancel = self.buttons(window)
        self.click_point(window, 0, 0)
        self.click_point(window, 10, 5)
        # Dispatch synchronously so the retired buttons are still alive until deleteLater.
        next(action for action in window.actions() if action.text() == "连续闭合轮廓").trigger()
        status = window.status.text()
        self.assertFalse(old_finish.isVisible())
        old_finish.clicked.emit()
        old_cancel.clicked.emit()
        self.assertEqual(window.status.text(), status)
        self.assertTrue(window.canvas.picking)
        self.application.processEvents()
        new_finish, _ = self.buttons(window)
        self.assertEqual(new_finish.text(), "闭合轮廓")
        self.assertFalse(new_finish.isEnabled())
        self.assertFalse(window.canvas._preview)
        self.assertEqual(window.commands.document.revision, 0)

    def test_layer_changes_and_same_file_reopen_discard_ready_drafts(self):
        window = self.open_window()
        window.commands.create_layer("Sketch", **window.commands.guard())
        project = window.workspace / "draft.cad.json"
        window.commands.save_project_as(project, **window.commands.guard())
        window.commands.open_project(project, **window.commands.guard())
        guard = window.commands.guard()
        self.draw_menu(window, "连续多段线")
        finish, _ = self.buttons(window)
        self.click_point(window, 0, 0)
        self.click_point(window, 10, 5)
        self.assertTrue(finish.isEnabled())
        window.active_layer_box.setCurrentText("Sketch")
        self.assertFalse(finish.isVisible())
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertEqual(window.commands.guard(), guard)

        self.draw_menu(window, "连续多段线")
        finish, _ = self.buttons(window)
        self.click_point(window, 0, 0)
        self.click_point(window, 10, 5)
        self.assertTrue(finish.isEnabled())
        window.commands.open_project(project, **window.commands.guard())
        self.assertFalse(finish.isVisible())
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertEqual(window.commands.document.revision, guard["expected_revision"])
        self.assertNotEqual(window.commands.document.id, guard["document_id"])
        self.assertEqual(window.commands.document.drawing.entities, ())

    def test_locking_current_layer_externally_invalidates_mouse_completion(self):
        window = self.open_window()
        self.draw_menu(window, "连续多段线")
        finish, _ = self.buttons(window)
        self.click_point(window, 0, 0)
        self.click_point(window, 10, 5)
        self.assertTrue(finish.isEnabled())
        window.commands.update_layer("0", locked=True, **window.commands.guard())
        self.assertFalse(finish.isVisible())
        finish.clicked.emit()
        self.assertFalse(window.canvas.picking)
        self.assertFalse(window.canvas._preview)
        self.assertEqual(window.commands.document.revision, 1)
        self.assertEqual(window.commands.document.drawing.entities, ())
