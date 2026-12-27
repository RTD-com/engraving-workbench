"""A-105 input ownership scenarios; synthetic graphs, local execution only."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Line


class CommandStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.window = WorkbenchWindow(directory)
        self.window.resize(1120, 720)
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)
        self.canvas = self.window.canvas
        self.commands = self.window.commands
        self.reset_view()

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def reset_view(self):
        self.canvas.resetTransform()
        self.canvas.scale(8, 8)
        self.canvas.centerOn(QPointF(4, -4))

    def action(self, title):
        next(a for a in self.window.actions() if a.text() == title).trigger()

    def point(self, x, y):
        return self.canvas.mapFromScene(QPointF(x, -y))

    def click(self, x, y):
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=self.point(x, y))

    def button(self, dialog, text):
        return next(b for b in dialog.findChildren(QPushButton) if b.text() == text)

    def test_same_callable_rearmed_inside_snap_cannot_receive_old_release(self):
        received = []
        callback = received.append
        before = self.commands.guard()

        def replaced(point, tolerance):
            # Same callback object, new logical stage, no new mouse-down.
            self.canvas.begin_pick(callback)
            return {"point_mm": (40, 40), "kind": "endpoint"}

        self.canvas.begin_pick(callback, snap_query=replaced)
        self.click(2, 3)
        self.assertEqual(received, [])
        self.assertTrue(self.canvas.picking)
        self.assertIsNone(self.canvas._snap_marker)
        self.click(5, 6)
        self.assertEqual(received, [(5, 6)])
        self.assertEqual(self.commands.guard(), before)

    def test_reentrant_hover_snap_does_not_paint_old_marker_or_invoke_new_hover(self):
        received = []
        hovers = []

        def callback(value):
            received.append(value)

        def snap(point, tolerance):
            self.canvas.begin_pick(callback, hover=hovers.append)
            return {"point_mm": (100, 100), "kind": "endpoint"}

        self.canvas.begin_pick(callback, snap_query=snap)
        self.assertEqual(self.canvas._point_feedback((1, 2)), (1, 2))
        self.assertIsNone(self.canvas._snap_marker)
        self.assertEqual(hovers, [])
        self.assertEqual(received, [])
        self.assertEqual(self.canvas._point_feedback((3, 4)), (3, 4))
        self.assertEqual(hovers, [(3, 4)])

    def test_reference_filter_reentry_can_replace_scene_without_touching_retired_items(self):
        c = self.commands
        first = c.create_line((-7, 0), (12, 0), **c.guard())["entity_id"]
        second = c.create_line((0, -8), (0, 9), **c.guard())["entity_id"]
        ids = frozenset((first, second))
        self.reset_view()
        received, filters = [], []
        callback = received.append
        initial = c.document

        def replaced(key, position, tolerance):
            filters.append(key)
            c.new_blank_project(discard_unsaved=True, **c.guard())
            self.canvas.begin_pick(callback)
            return False  # Old loop formerly tried the following deleted item.

        self.canvas.begin_pick(callback, reference_ids=ids, reference_filter=replaced)
        self.click(0, 0)
        self.assertEqual(len(filters), 1)
        self.assertIn(filters[0], ids)
        self.assertIsNot(c.document, initial)
        self.assertEqual(c.document.drawing.entities, ())
        self.assertTrue(self.canvas.picking)
        self.assertEqual(received, [])
        self.reset_view()
        self.click(6, 7)
        self.assertEqual(received, [(6, 7)])
        self.assertEqual(c.document.revision, 0)

    def _mouse_event(self, kind, button, held, x=8, y=8):
        # Explicit button masks represent real interleaved L/M gestures without
        # relying on QTest to synthesize more than one simultaneously held key.
        p = self.point(x, y)
        e = QMouseEvent(kind, QPointF(p), QPointF(self.canvas.viewport().mapToGlobal(p)),
                        button, held, Qt.KeyboardModifier.NoModifier)
        if kind == QEvent.Type.MouseButtonPress:
            self.canvas.mousePressEvent(e)
        else:
            self.canvas.mouseReleaseEvent(e)

    def test_interleaved_pan_and_left_buttons_do_not_take_a_point(self):
        press, release = QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease
        left, middle = Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton
        none = Qt.MouseButton.NoButton
        sequences = (
            ((press, left, left), (press, middle, left | middle),
             (release, left, middle), (release, middle, none)),
            ((press, middle, middle), (press, left, middle | left),
             (release, left, middle), (release, middle, none)),
            ((press, middle, middle), (press, left, middle | left),
             (release, middle, left), (release, left, none)),
        )
        for sequence in sequences:
            with self.subTest(sequence=sequence):
                self.action("鼠标画直线")
                self.click(0, 0)
                before = self.commands.get_document()
                for event in sequence:
                    self._mouse_event(*event)
                self.assertEqual(self.commands.get_document(), before)
                self.assertTrue(self.canvas.picking)
                self.assertIsNone(self.canvas._pan_from)
                self.canvas.zoom(1.25)
                self.reset_view()
                self.click(5, 7)
                entity = self.commands.document.drawing.entities[-1]
                self.assertEqual(entity.geometry, Line((0, 0), (5, 7)))
                self.assertEqual(self.commands.document.revision, before["revision"] + 1)
                self.commands.undo(**self.commands.guard())

    def test_late_release_after_exit_to_selection_does_not_act_as_click(self):
        key = self.commands.create_line((-3, 0), (9, 0), **self.commands.guard())["entity_id"]
        self.commands.select_entities([])
        self.reset_view()
        self.action("鼠标画直线")
        viewport, pos = self.canvas.viewport(), self.point(0, 0)
        before = self.commands.get_document()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=pos)
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        self.assertFalse(self.canvas.picking)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=pos)
        self.assertEqual(self.commands.get_document(), before)
        self.assertEqual(self.commands.document.selection, ())
        self.click(0, 0)
        self.assertEqual(self.commands.document.selection, (key,))

    def test_change_drawing_layer_during_form_pick_cancels_only_this_pick(self):
        self.commands.create_layer("new sketch", **self.commands.guard())
        self.action("圆角矩形")
        dialog = self.window._operation_form
        fields = dialog.findChildren(QLineEdit)
        fields[0].setText("3")
        fields[1].setText("-4")
        expected = [field.text() for field in fields]
        self.button(dialog, "预览").click()
        self.assertTrue(self.canvas._preview)
        self.button(dialog, "拾取").click()
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        self.assertTrue(dialog.isVisible())
        self.assertEqual([field.text() for field in fields], expected)
        self.button(dialog, "预览").click()
        self.button(dialog, "拾取").click()
        drawn_before = self.commands.get_document()
        self.window.active_layer_box.setCurrentText("new sketch")
        self.assertIs(self.window._operation_form, dialog)
        self.assertTrue(dialog.isVisible())
        self.assertEqual([field.text() for field in fields], expected)
        self.assertFalse(self.canvas.picking)
        self.assertFalse(self.canvas._preview)
        self.assertEqual(self.commands.get_document(), drawn_before)
        self.window.active_layer_box.setCurrentText("0")
        self.assertFalse(self.canvas._preview)
        self.assertEqual(self.commands.get_document(), drawn_before)

    def test_required_preview_is_revoked_on_layer_change_even_without_pending_pick(self):
        self.commands.create_layer("other", **self.commands.guard())
        dialog, layout, form = self.window._command_form("合成预览")
        layout.addLayout(form)
        before = self.commands.get_document()
        received = []
        confirm = self.window._command_buttons(
            dialog, layout, lambda: received.append(True),
            preview=lambda: {"preview": []}, guard=self.commands.guard(), preview_required=True)
        dialog.open()
        self.button(dialog, "预览").click()
        self.assertTrue(confirm.isEnabled())
        self.window.active_layer_box.setCurrentText("other")
        self.window.active_layer_box.setCurrentText("0")
        self.assertFalse(confirm.isEnabled())
        confirm.clicked.emit()
        self.assertEqual(received, [])
        self.assertEqual(self.commands.get_document(), before)

    def test_hide_reentry_cannot_reinstall_outgoing_form_picker(self):
        self.action("圆角矩形")
        old = self.window._operation_form
        picker = self.button(old, "拾取")
        switched = []

        def reenter():
            if not switched:
                switched.append(True)
                self.action("鼠标画直线")

        old.preview_hidden.connect(reenter)
        before = self.commands.guard()
        picker.click()
        self.assertEqual(switched, [True])
        self.assertIsNone(self.window._operation_form)
        self.assertTrue(self.canvas.picking)
        self.assertEqual(self.window._pick_guard, before)
        self.assertIsNotNone(self.window._drawing_buttons)
        self.assertIsNone(self.window._form_pick_owner)
        self.reset_view()
        self.click(1, 3)
        self.click(8, 4)
        self.assertEqual(self.commands.document.drawing.entities[0].geometry, Line((1, 3), (8, 4)))

    def test_invalidation_reset_reentry_does_not_cancel_new_picker(self):
        self.action("圆角矩形")
        old = self.window._operation_form
        switched = []

        def reenter():
            if not switched:
                switched.append(True)
                self.action("鼠标画直线")

        old._repair_reset = reenter
        self.window._invalidate_form(old)
        self.assertEqual(switched, [True])
        self.assertIsNone(self.window._operation_form)
        self.assertTrue(self.canvas.picking)
        self.assertIsNotNone(self.window._drawing_buttons)
        self.assertIsNotNone(self.window._pick_guard)
        self.reset_view()
        self.click(1, 3)
        self.click(8, 4)
        self.assertEqual(self.commands.document.drawing.entities[0].geometry, Line((1, 3), (8, 4)))


if __name__ == "__main__":
    unittest.main()
