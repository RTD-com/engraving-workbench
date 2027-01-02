"""Synthetic user-entry regressions for S04 command ownership."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialogButtonBox, QInputDialog, QLabel, QLineEdit, QPushButton,
)

from menu_test_support import entries
from engraving.desktop import CommandTab, WorkbenchWindow


class DesktopCommandStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.window = WorkbenchWindow(Path(folder))
        self.commands = self.window.commands
        self.canvas = self.window.canvas
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose_window)

    def dispose_window(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def action(self, title):
        return next(action for action in self.window.actions() if action.text() == title)

    @staticmethod
    def button(parent, text):
        return next(button for button in parent.findChildren(QPushButton) if button.text() == text)

    @staticmethod
    def buttons(dialog):
        return dialog.findChild(QDialogButtonBox)

    def position(self, x, y):
        return self.canvas.mapFromScene(QPointF(x, -y))

    def circle(self, center):
        return self.commands.create_circle(center, 5, **self.commands.guard())["entity_id"]

    def open_cam(self):
        self.action("二维刀路预览…").trigger()
        dock = self.window._cam_dock
        self.assertIsNotNone(dock)
        return (dock, self.button(dock, "计算预览"), self.button(dock, "保存工序"),
                next(box for box in dock.findChildren(QComboBox) if box.accessibleName() == "刀路深度"))

    def test_shared_action_and_shortcut_leave_old_pick_without_reopening_form(self):
        original = self.commands.create_line((10, 15), (40, 15), **self.commands.guard())["entity_id"]
        self.canvas.fit_all()
        self.canvas.set_layout_frame((0, 0), (50, 30))
        frame = self.canvas._frame
        shared = self.action("圆角矩形")
        tab = next(tab for tab in self.window.findChildren(CommandTab) if tab.text() == "绘制与编辑")
        self.assertIn(shared, [path[-1] for path in entries(tab.menu())])
        shared.trigger()
        old = self.window._operation_form
        self.button(old, "预览").click()
        self.assertTrue(self.canvas._preview)
        picker = self.button(old, "拾取")
        picker.click()
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton,
                         pos=self.position(10, 15) + QPoint(2, 1))
        self.assertIs(self.window._operation_form, old)
        self.assertEqual([float(field.text()) for field in old.findChildren(QLineEdit)[:2]], [10, 15])
        self.assertFalse(self.canvas._preview)
        self.assertEqual(self.commands.document.selection, (original,))
        picker.click()
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        self.assertTrue(old.isVisible())  # Cancel only the point, not the numeric form.
        self.assertFalse(self.canvas.picking)

        picker.click()
        self.assertTrue(self.canvas.picking)
        QTest.keyClick(self.canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertIsNone(self.window._operation_form)
        self.assertFalse(self.canvas.picking)
        self.assertFalse(self.canvas._preview)
        self.assertEqual(self.canvas._frame, frame)
        self.assertEqual(self.commands.get_document()["entity_count"], 0)
        self.action("重做").trigger()
        self.assertIn(original, self.canvas.items_by_id)

    def test_mouse_release_started_by_an_old_picker_cannot_fill_new_form(self):
        self.commands.create_line((15, 10), (35, 15), **self.commands.guard())
        self.canvas.fit_all()
        pos = self.position(15, 10)
        self.action("直线").trigger()
        old = self.window._operation_form
        next(button for button in old.findChildren(QPushButton)
             if button.accessibleName() == "拾取终点").click()
        QTest.mousePress(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        self.action("圆").trigger()
        fresh = self.window._operation_form
        self.button(fresh, "拾取").click()
        QTest.mouseRelease(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        self.assertTrue(self.canvas.picking)
        self.assertFalse(fresh.isVisible())
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        self.assertTrue(fresh.isVisible())
        self.assertEqual([float(field.text()) for field in fresh.findChildren(QLineEdit)[:2]], [15, 10])
        self.assertEqual(self.commands.get_document()["entity_count"], 1)

    def test_escape_leaves_selection_then_real_box_selects_another_object(self):
        first = self.circle((0, 0))
        other = self.circle((40, 15))
        self.commands.select_entities([first])
        self.canvas.fit_all()
        self.window.snap_enabled.setChecked(False)
        self.action("连续多段线").trigger()
        for x, y in ((10, 0), (16, 4)):
            QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=self.position(x, y))
        self.assertTrue(self.canvas._preview)
        before = self.commands.guard()
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        self.assertFalse(self.canvas._preview)
        self.assertFalse(self.canvas.picking)
        self.assertEqual(self.commands.document.selection, (first,))
        self.assertEqual(self.commands.guard(), before)
        start, end = self.position(33, 22), self.position(47, 8)
        self.assertTrue(self.canvas.viewport().rect().contains(start))
        self.assertTrue(self.canvas.viewport().rect().contains(end))
        QTest.mousePress(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(self.canvas.viewport(), end)
        QTest.mouseRelease(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=end)
        self.assertEqual(self.commands.document.selection, (other,))
        self.assertEqual(self.commands.guard(), before)

    def drag_box(self, start, end, modifiers=Qt.KeyboardModifier.NoModifier):
        viewport = self.canvas.viewport()
        start, end = self.position(*start), self.position(*end)
        self.assertTrue(viewport.rect().contains(start))
        self.assertTrue(viewport.rect().contains(end))
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, modifiers, start)
        QTest.mouseMove(viewport, end)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, modifiers, end)

    def test_box_direction_changes_hit_rule_and_ctrl_remains_additive_containment(self):
        inside = self.circle((0, 0))
        crossing = self.commands.create_line((-18, 9), (18, 9), **self.commands.guard())["entity_id"]
        outside = self.circle((26, 0))
        self.canvas.set_layout_frame((-38, -22), (38, 23))
        self.canvas.fit_all()
        for scale in (1.0, 1.15, 1.12):
            with self.subTest(scale=scale):
                self.canvas.zoom(scale)
                before = self.commands.guard()
                self.drag_box((-10, 16), (10, -12))
                self.assertEqual(self.commands.document.selection, (inside,))
                self.drag_box((10, 16), (-10, -12))
                self.assertEqual(self.commands.document.selection, (inside, crossing))
                self.drag_box((-10, 16), (10, -12))
                self.assertEqual(self.commands.document.selection, (inside,))
                self.assertEqual(self.commands.guard(), before)
        self.commands.select_entities([outside])
        self.drag_box((10, 16), (-10, -12), Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.commands.document.selection, (inside, outside))

    def test_box_reversal_discards_provisional_crossing_and_resets_mode(self):
        left = self.circle((-14, 0))
        crossing = self.commands.create_line((-31, 9), (31, 9), **self.commands.guard())["entity_id"]
        right = self.circle((14, 0))
        self.canvas.set_layout_frame((-38, -22), (38, 23))
        self.canvas.fit_all()
        before = self.commands.guard()
        viewport = self.canvas.viewport()
        start, left_side, right_side = (self.position(*p) for p in ((0, 16), (-23, -12), (23, -12)))
        self.assertTrue(all(viewport.rect().contains(p) for p in (start, left_side, right_side)))
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(viewport, left_side)
        self.assertEqual(self.commands.document.selection, (left, crossing))
        QTest.mouseMove(viewport, right_side)
        self.assertEqual(self.commands.document.selection, (right,))
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=right_side)
        self.assertEqual(self.commands.document.selection, (right,))
        self.assertEqual(self.commands.guard(), before)
        self.assertEqual(self.canvas.rubberBandSelectionMode(), Qt.ItemSelectionMode.ContainsItemShape)

    def test_escape_clears_directional_band_before_late_move_and_release(self):
        inside = self.circle((0, 0))
        crossing = self.commands.create_line((-18, 9), (18, 9), **self.commands.guard())["entity_id"]
        self.canvas.set_layout_frame((-38, -22), (38, 23))
        self.canvas.fit_all()
        before = self.commands.guard()
        viewport = self.canvas.viewport()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=self.position(10, 16))
        QTest.mouseMove(viewport, self.position(-10, -12))
        self.assertEqual(self.commands.document.selection, (inside, crossing))
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        self.assertTrue(self.canvas.rubberBandRect().isEmpty())
        QTest.mouseMove(viewport, self.position(-11, -12))
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=self.position(-11, -12))
        self.assertEqual(self.commands.document.selection, ())
        self.assertEqual(self.commands.guard(), before)
        self.assertEqual(self.canvas.rubberBandSelectionMode(), Qt.ItemSelectionMode.ContainsItemShape)

    def test_form_selection_aba_disarms_preview_and_confirm(self):
        first = self.circle((0, 0))
        other = self.circle((30, 5))
        self.commands.select_entities([first])
        self.action("偏移").trigger()
        old = self.window._operation_form
        self.button(old, "预览").click()
        self.assertTrue(self.canvas._preview)
        before = self.commands.guard()
        self.commands.select_entities([other])
        self.commands.select_entities([first])
        self.assertFalse(self.canvas._preview)
        self.assertIn("选区已变化", old.findChild(QLabel, "error").text())
        self.assertFalse(self.button(old, "预览").isEnabled())
        self.assertFalse(self.buttons(old).button(QDialogButtonBox.StandardButton.Ok).isEnabled())
        self.buttons(old).accepted.emit()  # A queued signal is no authority to update the drawing.
        self.assertEqual(self.commands.guard(), before)
        self.action("偏移").trigger()
        fresh = self.window._operation_form
        self.assertIsNot(fresh, old)
        self.button(fresh, "预览").click()
        self.assertEqual(self.commands.guard(), before)
        self.buttons(fresh).button(QDialogButtonBox.StandardButton.Ok).click()
        self.assertFalse(self.canvas._preview)
        self.assertEqual(self.commands.get_document()["entity_count"], 3)
        self.assertEqual(self.commands.document.revision, before["expected_revision"] + 1)

    def test_reentered_form_and_retired_signal_cannot_repaint_next_tool(self):
        self.action("圆角矩形").trigger()
        old = self.window._operation_form
        button = self.button(old, "预览")
        calculate = self.commands.create_rounded_rectangle

        def changed_during_calculation(*args, **kwargs):
            result = calculate(*args, **kwargs)
            self.action("精确多段线").trigger()
            new = self.window._operation_form
            self.assertEqual(new.windowTitle(), "精确多段线")
            return result

        old.rejected.connect(self.action("直线").trigger)
        with patch.object(self.commands, "create_rounded_rectangle", side_effect=changed_during_calculation):
            button.click()
        self.assertEqual(self.window._operation_form.windowTitle(), "精确多段线")
        self.assertFalse(self.canvas._preview)
        before = self.commands.guard()
        self.buttons(old).accepted.emit()
        button.clicked.emit()
        self.assertEqual(self.commands.guard(), before)
        self.assertFalse(self.canvas._preview)

    def test_selection_change_invalidates_cam_and_never_uses_old_entity_ids(self):
        first = self.circle((0, 0))
        other = self.circle((30, 5))
        self.commands.select_entities([first])
        _, preview, save, depth = self.open_cam()
        preview.click()
        self.assertTrue(self.canvas._cam_paths)
        self.assertTrue(save.isEnabled())
        self.commands.select_entities([other])
        self.commands.select_entities([first])
        self.assertFalse(self.canvas._cam_paths)
        self.assertEqual(depth.count(), 0)
        self.assertFalse(save.isEnabled())
        self.assertFalse(preview.isEnabled())
        with (patch.object(self.commands, "cam_commit") as commit,
              patch.object(self.commands, "cam_preview") as calculate):
            preview.clicked.emit()
            save.clicked.emit()
        commit.assert_not_called()
        calculate.assert_not_called()
        self.assertEqual(self.commands.cam_list(self.commands.document.id)["operations"], [])

    def test_retired_cam_callbacks_cannot_clear_or_paint_over_next_dock(self):
        entity = self.circle((5, -8))
        self.commands.select_entities([entity])
        old, preview, save, first_depth = self.open_cam()
        preview.click()
        stale_level = first_depth._cam_show_level
        _, new_preview, new_save, second_depth = self.open_cam()
        new_preview.click()
        second_depth.setCurrentIndex(2)
        expected = self.canvas._cam_paths
        self.assertTrue(expected)
        self.assertTrue(new_save.isEnabled())
        next(field for field in old.findChildren(QLineEdit) if field.accessibleName() == "刀径 (mm)").setText("3")
        with patch.object(self.commands, "cam_commit") as commit:
            save.clicked.emit()
        commit.assert_not_called()
        stale_level(0)
        self.assertIs(self.canvas._cam_paths, expected)
        self.assertEqual(second_depth.currentIndex(), 2)
        new_save.click()
        saved = self.commands.cam_list(self.commands.document.id)["operations"]
        self.assertEqual(len(saved), 1)
        self.action("圆").trigger()
        self.assertEqual(self.commands.cam_list(self.commands.document.id)["operations"], saved)
        self.assertEqual(self.commands.document.selection, (entity,))
        self.assertFalse(self.canvas._cam_paths)

    def test_cam_pick_order_matters_but_view_shortcut_is_passive(self):
        first = self.commands.create_line((0, 0), (10, 0), **self.commands.guard())["entity_id"]
        second = self.commands.create_line((0, 10), (10, 10), **self.commands.guard())["entity_id"]
        self.commands.select_entities([first, second])
        dock, preview, save, depth = self.open_cam()
        mode = next(box for box in dock.findChildren(QComboBox) if box.accessibleName() == "刀路方式")
        mode.setCurrentIndex(next(i for i in range(mode.count())
                                  if mode.itemData(i) == ("on_line", "none")))
        preview.click()
        self.assertTrue(save.isEnabled())
        self.canvas.setFocus()
        QTest.keyClick(self.canvas, Qt.Key.Key_F)
        self.assertIs(self.window._cam_dock, dock)
        self.assertTrue(save.isEnabled())
        self.assertGreater(depth.count(), 0)
        self.commands.select_entities([second, first])
        self.assertFalse(self.canvas._cam_paths)
        self.assertFalse(save.isEnabled())
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        self.assertIsNone(self.window._cam_dock)
        self.assertEqual(self.commands.document.selection, (second, first))

    def test_modal_saved_operation_selector_cannot_replace_a_later_command(self):
        entity = self.circle((0, 0))
        self.commands.select_entities([entity])
        _, preview, save, _ = self.open_cam()
        preview.click()
        save.click()

        def choose(_parent, _title, _label, choices, **_options):
            self.action("圆").trigger()
            return choices[0], True

        with patch.object(QInputDialog, "getItem", side_effect=choose):
            self.action("查看保存的工序…").trigger()
        self.assertEqual(self.window._operation_form.windowTitle(), "绘制圆")
        self.assertIsNone(self.window._cam_dock)
        self.assertFalse(self.canvas._cam_paths)
        self.assertEqual(len(self.commands.cam_list(self.commands.document.id)["operations"]), 1)

    def test_cam_calculation_returning_after_a_switch_cannot_rearm_save(self):
        entity = self.circle((0, 0))
        self.commands.select_entities([entity])
        _, preview, save, depth = self.open_cam()
        calculate = self.commands.cam_preview

        def changed_during_calculation(*args, **kwargs):
            result = calculate(*args, **kwargs)
            self.action("直线").trigger()
            return result

        with patch.object(self.commands, "cam_preview", side_effect=changed_during_calculation):
            preview.click()
        self.assertEqual(self.window._operation_form.windowTitle(), "绘制直线")
        self.assertIsNone(self.window._cam_dock)
        self.assertFalse(save.isEnabled())
        self.assertEqual(depth.count(), 0)
        self.assertFalse(self.canvas._cam_paths)
        self.assertEqual(self.commands.document.selection, (entity,))


if __name__ == "__main__":
    unittest.main()
