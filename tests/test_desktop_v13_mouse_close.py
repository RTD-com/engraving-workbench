"""V1.3 mouse closure uses the existing exact straight-edge close command."""

import os
from pathlib import Path
import tempfile
import unittest
from time import monotonic

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLabel, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Line, Polyline


class MouseClosureTests(unittest.TestCase):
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
        self.canvas.scale(12, 12)
        self.canvas.centerOn(QPointF(10, -3))
        self.c = self.window.commands

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def action(self, name):
        next(action for action in self.window.actions() if action.text() == name).trigger()

    def open(self, *, from_menu=False):
        if from_menu:
            bar = self.window.menuBar()
            item = next(action for action in bar.actions() if action.text() == "编辑")
            QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(item).center())
            menu = item.menu()
            contour = next(action for action in menu.actions() if action.text() == "轮廓")
            nested = contour.menu()
            close = next(action for action in nested.actions() if action.text() == "鼠标闭合…")
            pos = menu.actionGeometry(contour).center()
            event = QMouseEvent(QEvent.Type.MouseMove, QPointF(pos), QPointF(menu.mapToGlobal(pos)),
                                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
            self.app.sendEvent(menu, event)
            # Native Windows submenu delays can exceed 350 ms.
            deadline = monotonic() + 3
            while not nested.isVisible() and monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(nested.isVisible())
            QTest.mouseClick(nested, Qt.MouseButton.LeftButton, pos=nested.actionGeometry(close).center())
        else:
            self.action("鼠标闭合…")
        dialog = self.window._operation_form
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.windowTitle(), "鼠标闭合")
        self.assertTrue(dialog.isVisible())
        return dialog

    def create(self, points, *, closed=False, **options):
        return self.c.create_polyline(points, closed, **options, **self.c.guard())["entity_id"]

    def line(self, a, b, **options):
        return self.c.create_line(a, b, **options, **self.c.guard())["entity_id"]

    def click(self, x, y):
        pixel = self.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(self.canvas.viewport().rect().contains(pixel), pixel)
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=pixel)

    def press(self, button):
        self.assertIsNotNone(button)
        self.assertTrue(button.isEnabled())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def start(self, dialog):
        self.press(dialog.findChild(QPushButton, "mouseClosePickTarget"))
        self.app.processEvents()
        self.assertTrue(self.canvas.picking)
        self.assertFalse(dialog.isVisible())
        return next(button for button in self.window.findChildren(QPushButton, "cancelFormPick")
                    if button.isVisible())

    def pick(self, dialog, xy):
        self.start(dialog)
        self.click(*xy)
        self.assertFalse(self.canvas.picking)
        self.assertTrue(dialog.isVisible())

    def target(self, dialog):
        return dialog.findChild(QComboBox, "mouseCloseTarget").currentData()

    def buttons(self, dialog):
        return dialog.findChild(QDialogButtonBox)

    def confirm(self, dialog):
        return self.buttons(dialog).button(QDialogButtonBox.StandardButton.Ok)

    def preview(self, dialog):
        self.press(dialog.findChild(QPushButton, "commandPreview"))

    def error(self, dialog):
        return dialog.findChild(QLabel, "error").text()

    def assert_closed_edges(self, geometry, points, bulges):
        self.assertIsInstance(geometry, Polyline)
        self.assertTrue(geometry.closed)
        self.assertEqual(tuple(v.xy for v in geometry.vertices), points)
        for vertex, bulge in zip(geometry.vertices, bulges, strict=True):
            self.assertAlmostEqual(vertex.bulge, bulge, places=14)
        pairs = tuple(geometry.segments())
        self.assertEqual((pairs[-1][0].xy, pairs[-1][1].xy), (points[-1], points[0]))
        self.assertEqual(pairs[-1][0].bulge, 0)

    def test_mouse_menu_closes_actual_gap_with_straight_edge_preserving_id_style_and_role(self):
        points = ((0, 0), (10, 0), (10, 6), (0, 0.004))
        original = self.create(points)
        self.c.set_entity_style([original], color=3, **self.c.guard())
        other = self.line((0, -5), (10, -5))
        self.c.set_contour_roles([{"entity_id": original, "role": "ignore"}], **self.c.guard())
        self.c.select_entities([])
        old = self.c.document.drawing
        before = self.c.guard()
        epoch = self.c.document.selection_epoch

        dialog = self.open(from_menu=True)
        self.assertIsNone(self.target(dialog))
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.preview(dialog)
        self.assertIn("点选", self.error(dialog))
        self.pick(dialog, (4, 0))
        self.assertEqual(self.target(dialog), original)
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.buttons(dialog).accepted.emit()
        self.assertIs(self.c.document.drawing, old)
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.assertEqual(len(self.canvas._preview), 1)
        self.assertIs(self.c.document.drawing, old)
        self.assertEqual(self.c.guard(), before)
        self.assertEqual(self.c.document.selection, ())
        self.assertEqual(self.c.document.selection_epoch, epoch)

        self.press(self.confirm(dialog))
        closed, rest = self.c.document.drawing.entities
        self.assertEqual((closed.id, closed.color, rest.id), (original, 3, other))
        self.assertEqual(rest.geometry, Line((0, -5), (10, -5)))
        self.assert_closed_edges(closed.geometry, points, (0, 0, 0, 0))
        self.assertEqual(self.c.document.drawing.contour_roles, ((original, "ignore"),))
        self.assertEqual(self.c.document.revision, before["expected_revision"] + 1)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing, old)
        self.c.redo(**self.c.guard())
        path = self.workspace / "closed.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        self.c.open_project(path, **self.c.guard())
        reopened = next(item for item in self.c.document.drawing.entities if item.id == original)
        self.assert_closed_edges(reopened.geometry, points, (0, 0, 0, 0))
        self.assertEqual(self.c.document.drawing.contour_roles, ((original, "ignore"),))

    def test_true_half_circle_retained_with_one_exact_straight_chord(self):
        original = self.c.create_arc((10, 0), (5, 5), (0, 0), **self.c.guard())["entity_id"]
        self.c.select_entities([])
        dialog = self.open()
        self.pick(dialog, (5, 5))
        self.preview(dialog)
        self.press(self.confirm(dialog))
        closed, = self.c.document.drawing.entities
        self.assertEqual(closed.id, original)
        self.assert_closed_edges(closed.geometry, ((10, 0), (0, 0)), (1, 0))

    def test_exact_coincident_endpoints_are_topologically_open_until_confirmed(self):
        points = ((0, 0), (8, 0), (8, 6))
        key = self.create((*points, points[0]))
        self.assertFalse(self.c.document.drawing.entities[0].geometry.closed)
        self.c.select_entities([])
        dialog = self.open()
        self.pick(dialog, (4, 0))
        self.assertEqual(self.target(dialog), key)
        self.preview(dialog)
        self.assertFalse(self.c.document.drawing.entities[0].geometry.closed)
        self.press(self.confirm(dialog))
        closed, = self.c.document.drawing.entities
        self.assertEqual(closed.id, key)
        self.assert_closed_edges(closed.geometry, points, (0, 0, 0))
        self.assertEqual(len(tuple(closed.geometry.segments())), 3)

    def test_clutter_closed_hidden_locked_and_collinear_inputs_do_not_close(self):
        self.c.create_layer("locked", **self.c.guard())
        self.c.create_circle((-8, 0), 2, **self.c.guard())
        self.create(((-3, 0), (1, 0), (1, 4)), layer="locked")
        self.line((5, 0), (5, 4), layer="locked")
        self.line((5, 0), (5, 4))
        self.c.update_layer("locked", locked=True, **self.c.guard())
        self.c.create_layer("hidden", **self.c.guard())
        hidden = self.line((9, 0), (9, 5), layer="hidden")
        self.c.update_layer("hidden", off=True, **self.c.guard())
        straight = self.line((14, 0), (20, 0))
        self.c.select_entities([])
        old = self.c.document.drawing
        dialog = self.open()
        self.start(dialog)
        self.click(-8, 2)
        self.assertIn("开放", self.window.status.text())
        self.assertTrue(self.canvas.picking)
        self.click(-1, 0)
        self.assertIn("锁定", self.window.status.text())
        self.assertTrue(self.canvas.picking)
        self.click(5, 2)
        self.assertIn("多个可见对象", self.window.status.text())
        self.assertTrue(self.canvas.picking)
        self.assertNotIn(hidden, self.canvas.items_by_id)
        self.click(9, 2)
        self.assertTrue(self.canvas.picking)
        self.assertIsNone(self.target(dialog))
        self.click(17, 0)
        self.assertEqual(self.target(dialog), straight)
        self.preview(dialog)
        self.assertIn("共线", self.error(dialog))
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertFalse(self.canvas._preview)
        self.assertIs(self.c.document.drawing, old)

    def test_target_round_trip_never_reuses_old_preview(self):
        first = self.create(((0, 0), (7, 0), (7, 4)))
        second = self.create(((12, 0), (19, 0), (19, 4)))
        self.c.select_entities([second])
        old = self.c.document.drawing
        epoch = self.c.document.selection_epoch
        dialog = self.open()
        self.assertIsNone(self.target(dialog))
        self.pick(dialog, (3, 0))
        self.assertEqual(self.target(dialog), first)
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.pick(dialog, (15, 0))
        self.assertEqual(self.target(dialog), second)
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertFalse(self.canvas._preview)
        self.pick(dialog, (3, 0))
        self.assertEqual(self.target(dialog), first)
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.buttons(dialog).accepted.emit()
        self.assertIs(self.c.document.drawing, old)
        self.assertEqual(self.c.document.selection, (second,))
        self.assertEqual(self.c.document.selection_epoch, epoch)
        self.preview(dialog)
        self.press(self.confirm(dialog))
        a, b = self.c.document.drawing.entities
        self.assertTrue(a.geometry.closed)
        self.assertFalse(b.geometry.closed)

    def test_mouse_cancel_returns_to_form_without_rearming_preview(self):
        first = self.create(((0, 0), (7, 0), (7, 4)))
        self.c.select_entities([])
        old = self.c.document.drawing
        guard = self.c.guard()
        dialog = self.open()
        self.pick(dialog, (3, 0))
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        cancel_pick = self.start(dialog)
        self.press(cancel_pick)
        self.assertIsNone(self.window._drawing_buttons)
        self.assertFalse(self.canvas.picking)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self.target(dialog), first)
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertFalse(self.canvas._preview)
        self.press(self.buttons(dialog).button(QDialogButtonBox.StandardButton.Cancel))
        self.assertIsNone(self.window._operation_form)
        self.assertIs(self.c.document.drawing, old)
        self.assertEqual(self.c.guard(), guard)

    def test_selection_aba_and_layer_revision_discard_old_approval(self):
        self.c.create_layer("visible", **self.c.guard())
        first = self.create(((0, 0), (7, 0), (7, 4)), layer="visible")
        self.c.select_entities([])
        old = self.c.document.drawing
        dialog = self.open()
        self.start(dialog)
        self.c.select_entities([first])
        self.c.select_entities([])
        self.assertIsNone(self.window._drawing_buttons)
        self.assertIsNone(self.target(dialog))
        self.assertFalse(self.canvas.picking)
        self.assertIn("重新打开", self.error(dialog))
        self.assertIs(self.c.document.drawing, old)
        dialog.reject()

        dialog = self.open()
        self.pick(dialog, (3, 0))
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.c.update_layer("visible", locked=True, **self.c.guard())
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertFalse(self.canvas._preview)
        locked = self.c.document.drawing
        self.buttons(dialog).accepted.emit()
        self.assertIs(self.c.document.drawing, locked)
        self.assertFalse(locked.entities[0].geometry.closed)

    def test_existing_preselected_and_direct_close_still_work(self):
        first = self.create(((0, 0), (7, 0), (7, 5)))
        second = self.create(((15, 0), (20, 0), (20, -5)))
        self.c.select_entities([first])
        self.action("闭合")
        old_form = self.window._operation_form
        self.assertEqual(old_form.windowTitle(), "闭合")
        self.assertTrue(self.confirm(old_form).isEnabled())
        self.press(self.confirm(old_form))
        closed, open_ = self.c.document.drawing.entities
        self.assertEqual((closed.id, open_.id), (first, second))
        self.assertTrue(closed.geometry.closed)
        self.assertFalse(open_.geometry.closed)
        direct = self.c.close_contour(second, preview=True, **self.c.guard())
        self.assertTrue(direct["preview"][0]["closed"])
        self.assertFalse(self.c.document.drawing.entities[1].geometry.closed)
        self.c.close_contour(second, **self.c.guard())
        self.assertTrue(self.c.document.drawing.entities[1].geometry.closed)


if __name__ == "__main__":
    unittest.main()
