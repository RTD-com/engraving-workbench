"""V1.3 explicit mouse join uses the guarded S11 contour transaction."""

import os
from pathlib import Path
import tempfile
import unittest
from time import monotonic

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDialogButtonBox, QLabel, QLineEdit, QListWidget, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Line, Polyline


class MouseJoinTests(unittest.TestCase):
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
        self.canvas.centerOn(QPointF(10, -3))
        self.c = self.window.commands

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def action(self, text):
        next(action for action in self.window.actions() if action.text() == text).trigger()

    def open(self, *, from_menu=False):
        if from_menu:
            bar = self.window.menuBar()
            item = next(action for action in bar.actions() if action.text() == "编辑")
            QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(item).center())
            menu = item.menu()
            contour = next(action for action in menu.actions() if action.text() == "轮廓")
            nested = contour.menu()
            join = next(action for action in nested.actions() if action.text() == "鼠标拼接…")
            pos = menu.actionGeometry(contour).center()
            # Dispatch the hover locally; the offscreen plugin does not reliably move the global pointer.
            event = QMouseEvent(QEvent.Type.MouseMove, QPointF(pos), QPointF(menu.mapToGlobal(pos)),
                                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
            self.app.sendEvent(menu, event)
            # Native Windows submenu delays can exceed 350 ms.
            deadline = monotonic() + 3
            while not nested.isVisible() and monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(nested.isVisible())
            QTest.mouseClick(nested, Qt.MouseButton.LeftButton, pos=nested.actionGeometry(join).center())
        else:
            self.action("鼠标拼接…")
        dialog = self.window._operation_form
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.windowTitle(), "鼠标拼接")
        self.assertTrue(dialog.isVisible())
        return dialog

    def line(self, a, b, **options):
        return self.c.create_line(a, b, **options, **self.c.guard())["entity_id"]

    def click(self, x, y):
        pixel = self.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(self.canvas.viewport().rect().contains(pixel), pixel)
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=pixel)

    def button(self, dialog, name):
        control = dialog.findChild(QPushButton, name)
        self.assertIsNotNone(control)
        return control

    def press(self, control):
        self.assertTrue(control.isEnabled())
        QTest.mouseClick(control, Qt.MouseButton.LeftButton)

    def start(self, dialog):
        self.press(self.button(dialog, "mouseJoinAddSource"))
        self.app.processEvents()
        self.assertTrue(self.canvas.picking)
        self.assertFalse(dialog.isVisible())
        # Ignore previously retired controls that are still pending deleteLater.
        cancel = next(button for button in self.window.findChildren(QPushButton, "cancelFormPick")
                      if button.isVisible())
        self.assertEqual(cancel.text(), "取消拾取")
        return cancel

    def pick(self, dialog, xy):
        self.start(dialog)
        self.click(*xy)
        self.assertFalse(self.canvas.picking)
        self.assertTrue(dialog.isVisible())

    def rows(self, dialog):
        rows = dialog.findChild(QListWidget, "mouseJoinSources")
        self.assertIsNotNone(rows)
        return rows

    def ids(self, dialog):
        rows = self.rows(dialog)
        return [rows.item(index).data(Qt.ItemDataRole.UserRole) for index in range(rows.count())]

    def remove(self, dialog, index):
        rows = self.rows(dialog)
        item = rows.item(index)
        QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=rows.visualItemRect(item).center())
        self.press(self.button(dialog, "mouseJoinRemoveSource"))

    def form_button(self, dialog, standard):
        return dialog.findChild(QDialogButtonBox).button(standard)

    def confirm(self, dialog):
        return self.form_button(dialog, QDialogButtonBox.StandardButton.Ok)

    def preview(self, dialog):
        self.press(self.button(dialog, "commandPreview"))

    def error(self, dialog):
        return dialog.findChild(QLabel, "error").text()

    def test_real_menu_two_picks_preserve_open_true_arc_and_one_undo(self):
        stroke = self.line((0, 0), (8, 0))
        arc = self.c.create_arc((8, 0), (12, 4), (16, 0), **self.c.guard())["entity_id"]
        untouched = self.line((0, -8), (8, -8))
        self.c.select_entities([])
        before = self.c.document.drawing
        guard = self.c.guard()
        epoch = self.c.document.selection_epoch
        dialog = self.open(from_menu=True)
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.preview(dialog)
        self.assertIn("两条", self.error(dialog))

        self.pick(dialog, (4, 0))
        self.pick(dialog, (12, 4))
        self.assertEqual(self.ids(dialog), [stroke, arc])
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.assertEqual(len(self.canvas._preview), 1)
        self.assertIs(self.c.document.drawing, before)
        self.assertEqual(self.c.guard(), guard)
        self.assertEqual(self.c.document.selection, ())
        self.assertEqual(self.c.document.selection_epoch, epoch)
        self.press(self.confirm(dialog))

        combined, neighbor = self.c.document.drawing.entities
        self.assertEqual((combined.id, neighbor.id), (stroke, untouched))
        self.assertEqual(neighbor.geometry, Line((0, -8), (8, -8)))
        geom = combined.geometry
        self.assertIsInstance(geom, Polyline)
        self.assertFalse(geom.closed)
        self.assertEqual(tuple(vertex.xy for vertex in geom.vertices), ((0, 0), (8, 0), (16, 0)))
        self.assertAlmostEqual(geom.vertices[1].bulge, -1, places=14)
        self.assertEqual((geom.vertices[0].bulge, geom.vertices[2].bulge), (0, 0))
        self.assertEqual(self.c.document.revision, guard["expected_revision"] + 1)
        self.assertEqual(self.c.document.selection, (stroke,))
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing, before)

    def test_t_branch_never_guesses_at_joint_or_in_an_ambiguous_list(self):
        trunk = self.line((0, 0), (10, 0))
        straight = self.line((10, 0), (20, 0))
        turn = self.line((10, 0), (10, 9))
        # Ordinary preselection can be unrelated to the explicit input list.
        self.c.select_entities([turn])
        old = self.c.document.drawing
        epoch = self.c.document.selection_epoch
        dialog = self.open()
        self.assertEqual(self.ids(dialog), [])
        self.pick(dialog, (4, 0))
        self.start(dialog)
        self.click(10, 0)
        self.assertIn("多个可见对象", self.window.status.text())
        self.assertTrue(self.canvas.picking)
        self.assertEqual(self.ids(dialog), [trunk])
        self.click(16, 0)
        self.pick(dialog, (10, 6))
        self.assertEqual(self.ids(dialog), [trunk, straight, turn])
        self.preview(dialog)
        self.assertIn("分叉", self.error(dialog))
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertFalse(self.canvas._preview)
        self.assertIs(self.c.document.drawing, old)
        self.assertEqual(self.c.document.selection, (turn,))
        self.assertEqual(self.c.document.selection_epoch, epoch)

        self.remove(dialog, 2)
        self.assertEqual(self.ids(dialog), [trunk, straight])
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.press(self.confirm(dialog))
        result, preserved = self.c.document.drawing.entities
        self.assertEqual(result.id, trunk)
        self.assertFalse(result.geometry.closed)
        self.assertEqual(tuple(vertex.xy for vertex in result.geometry.vertices), ((0, 0), (10, 0), (20, 0)))
        self.assertEqual((preserved.id, preserved.geometry), (turn, Line((10, 0), (10, 9))))

    def test_locked_hidden_closed_duplicates_and_overlapping_hits_refuse_guess(self):
        self.c.create_layer("locked", **self.c.guard())
        self.line((-6, -6), (-6, 6), layer="locked")
        self.line((0, -6), (0, 6), layer="locked")
        self.line((0, -6), (0, 6))
        self.c.update_layer("locked", locked=True, **self.c.guard())
        self.c.create_layer("hidden", **self.c.guard())
        hidden = self.line((6, -6), (6, 6), layer="hidden")
        self.c.update_layer("hidden", frozen=True, **self.c.guard())
        circle = self.c.create_circle((13, 0), 3, **self.c.guard())["entity_id"]
        kept = self.line((20, -6), (20, 6))
        self.c.select_entities([])
        before = self.c.get_document()
        dialog = self.open()
        self.start(dialog)
        self.click(-6, 1)
        self.assertIn("锁定", self.window.status.text())
        self.click(0, 3)
        self.assertIn("多个可见对象", self.window.status.text())
        self.assertNotIn(hidden, self.canvas.items_by_id)
        self.click(6, 2)
        self.assertTrue(self.canvas.picking)
        self.assertIn(circle, self.canvas.items_by_id)
        self.click(13, 3)
        self.assertIn("开放", self.window.status.text())
        self.assertTrue(self.canvas.picking)
        self.assertEqual(self.ids(dialog), [])
        self.click(20, 2)
        self.assertEqual(self.ids(dialog), [kept])
        self.start(dialog)
        self.click(20, -2)
        self.assertIn("重复", self.window.status.text())
        self.assertEqual(self.ids(dialog), [kept])
        self.assertTrue(self.canvas.picking)
        self.assertEqual(self.c.get_document(), before)

    def test_cycle_needs_explicit_permission_and_param_edits_void_preview(self):
        chain = [
            self.line((0, 0), (10, 0)),
            self.line((10, 0), (5, 8)),
            self.line((5, 8), (0, 0)),
        ]
        self.c.select_entities([])
        original = self.c.document.drawing
        dialog = self.open()
        for xy in ((5, 0), (7.5, 4), (2.5, 4)):
            self.pick(dialog, xy)
        self.assertEqual(self.ids(dialog), chain)
        self.preview(dialog)
        self.assertIn("闭合", self.error(dialog))
        self.assertFalse(self.confirm(dialog).isEnabled())
        permission = dialog.findChild(QCheckBox, "mouseJoinAllowClose")
        self.assertFalse(permission.isChecked())
        QTest.mouseClick(permission, Qt.MouseButton.LeftButton, pos=QPoint(7, permission.height() // 2))
        self.assertTrue(permission.isChecked())
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())

        tolerance = dialog.findChild(QLineEdit, "mouseJoinTolerance")
        tolerance.setText("0.02")
        tolerance.setText("0.01")
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertFalse(self.canvas._preview)
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.remove(dialog, 2)
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertFalse(self.canvas._preview)
        self.pick(dialog, (2.5, 4))
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertIs(self.c.document.drawing, original)
        self.preview(dialog)
        self.press(self.confirm(dialog))
        result, = self.c.document.drawing.entities
        self.assertEqual(result.id, chain[0])
        self.assertTrue(result.geometry.closed)
        self.assertEqual(tuple(vertex.xy for vertex in result.geometry.vertices), ((0, 0), (10, 0), (5, 8)))

    def test_role_conflicts_remain_the_original_commands_error(self):
        first, second = self.line((0, 0), (8, 0)), self.line((8, 0), (16, 0))
        self.c.set_contour_roles([{"entity_id": first, "role": "ignore"}], **self.c.guard())
        self.c.select_entities([])
        original = self.c.document.drawing
        dialog = self.open()
        self.pick(dialog, (3, 0))
        self.pick(dialog, (13, 0))
        self.assertEqual(self.ids(dialog), [first, second])
        self.preview(dialog)
        self.assertIn("加工角色不一致", self.error(dialog))
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertFalse(self.canvas._preview)
        self.assertIs(self.c.document.drawing, original)

    def test_cancel_by_mouse_and_esc_restore_form_without_editing(self):
        first, second = self.line((0, 0), (8, 0)), self.line((8, 0), (16, 0))
        self.c.select_entities([second])
        original = self.c.document.drawing
        state = self.c.get_document()
        epoch = self.c.document.selection_epoch
        dialog = self.open()
        self.pick(dialog, (3, 0))
        cancel = self.start(dialog)
        self.press(cancel)
        self.assertIsNone(self.window._drawing_buttons)
        self.assertFalse(self.canvas.picking)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self.ids(dialog), [first])
        self.start(dialog)
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        self.assertIsNone(self.window._drawing_buttons)
        self.assertFalse(self.canvas.picking)
        self.assertTrue(dialog.isVisible())
        self.pick(dialog, (13, 0))
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.press(self.form_button(dialog, QDialogButtonBox.StandardButton.Cancel))
        self.assertIsNone(self.window._operation_form)
        self.assertIsNone(self.window._drawing_buttons)
        self.assertFalse(self.canvas._preview)
        self.assertIs(self.c.document.drawing, original)
        self.assertEqual(self.c.get_document(), state)
        self.assertEqual(self.c.document.selection, (second,))
        self.assertEqual(self.c.document.selection_epoch, epoch)

    def test_selection_aba_retires_pending_pick_and_confirm(self):
        first, second = self.line((0, 0), (8, 0)), self.line((8, 0), (16, 0))
        self.c.select_entities([])
        original = self.c.document.drawing
        dialog = self.open()
        self.pick(dialog, (3, 0))
        self.start(dialog)
        self.c.select_entities([second])
        self.c.select_entities([])
        self.assertIsNone(self.window._drawing_buttons)
        self.assertFalse(self.canvas.picking)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self.ids(dialog), [first])
        self.assertFalse(self.button(dialog, "commandPreview").isEnabled())
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertIn("重新打开", self.error(dialog))
        self.assertFalse(self.canvas._preview)
        self.assertIs(self.c.document.drawing, original)
        dialog.reject()

        dialog = self.open()
        self.pick(dialog, (3, 0))
        self.pick(dialog, (13, 0))
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.c.select_entities([second])
        self.c.select_entities([])
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertFalse(self.canvas._preview)
        dialog.findChild(QDialogButtonBox).accepted.emit()
        self.assertIs(self.c.document.drawing, original)

    def test_layer_lock_after_preview_never_uses_prior_token(self):
        self.c.create_layer("lock-later", **self.c.guard())
        first = self.line((0, 0), (8, 0))
        second = self.line((8, 0), (16, 0), layer="lock-later")
        self.c.select_entities([])
        dialog = self.open()
        self.pick(dialog, (3, 0))
        self.pick(dialog, (13, 0))
        self.assertEqual(self.ids(dialog), [first, second])
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.c.update_layer("lock-later", locked=True, **self.c.guard())
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertFalse(self.canvas._preview)
        after_lock = self.c.document.drawing
        dialog.findChild(QDialogButtonBox).accepted.emit()
        self.assertIs(self.c.document.drawing, after_lock)

    def test_switch_with_a_pressed_picker_cannot_write_into_the_next_draft(self):
        first = self.line((0, 0), (8, 0))
        self.c.select_entities([])
        old = self.c.document.drawing
        dialog = self.open()
        self.start(dialog)
        viewport = self.canvas.viewport()
        held = self.canvas.mapFromScene(QPointF(4, 0))
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=held)

        self.action("鼠标画直线")
        self.app.processEvents()
        self.assertIsNone(self.window._operation_form)
        self.assertFalse(any(button.isVisible()
                             for button in self.window.findChildren(QPushButton, "cancelFormPick")))
        self.assertTrue(self.canvas.picking)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=held)
        self.click(12, -3)
        self.assertTrue(self.canvas.picking)
        self.assertIs(self.c.document.drawing, old)
        self.click(18, -3)
        original, created = self.c.document.drawing.entities
        self.assertEqual(original.id, first)
        self.assertEqual(created.geometry, Line((12, -3), (18, -3)))
        self.assertFalse(self.canvas.picking)


if __name__ == "__main__":
    unittest.main()
