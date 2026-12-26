"""V1.3 synthetic mouse tests for target-bound line trimming."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLabel, QLineEdit, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Arc, Line


class TrimTargetMouseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.window = WorkbenchWindow(workspace)
        self.window.resize(1100, 660)
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)
        self.canvas = self.window.canvas
        self.canvas.resetTransform()
        self.canvas.scale(8, 8)
        self.canvas.centerOn(QPointF())
        self.commands = self.window.commands

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def line(self, first, end):
        return self.commands.create_line(first, end, **self.commands.guard())["entity_id"]

    def cross(self):
        boundary = self.line((0, -5), (0, 5))
        target = self.line((-8, 0), (8, 0))
        return target, boundary

    def pixel(self, x, y):
        pos = self.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(self.canvas.viewport().rect().contains(pos))
        return pos

    def click(self, x, y):
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=self.pixel(x, y))

    def open(self, *selection):
        if selection:
            self.commands.select_entities(list(selection))
        next(action for action in self.window.actions() if action.text() == "修剪").trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), "修剪")
        self.assertTrue(dialog.isVisible())
        return dialog

    @staticmethod
    def button(dialog, name):
        return next(button for button in dialog.findChildren(QPushButton) if button.text() == name)

    @staticmethod
    def fields(dialog):
        fields = {field.accessibleName(): field for field in dialog.findChildren(QLineEdit)}
        return tuple(fields[f"移除段内一点 {axis} (mm)"] for axis in ("X", "Y"))

    @staticmethod
    def target_choice(dialog):
        return next(box for box in dialog.findChildren(QComboBox) if box.accessibleName().startswith("目标"))

    @staticmethod
    def confirm(dialog):
        return dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)

    def choose_side(self, dialog):
        picker = next(button for button in dialog.findChildren(QPushButton)
                      if button.accessibleName() == "拾取移除段内一点")
        QTest.mouseClick(picker, Qt.MouseButton.LeftButton)
        self.assertTrue(self.canvas.picking)
        self.assertFalse(dialog.isVisible())

    def preview(self, dialog):
        QTest.mouseClick(dialog.findChild(QPushButton, "commandPreview"), Qt.MouseButton.LeftButton)

    def entity(self, entity_id):
        return next(entity for entity in self.commands.document.drawing.entities if entity.id == entity_id)

    def test_mouse_chooses_target_and_ignores_wrong_object_before_guarded_trim(self):
        target, boundary = self.cross()
        decoy = self.line((6.125, 0.375), (12, 8))
        viewport = self.canvas.viewport()
        start, end = self.pixel(-9, 6), self.pixel(9, -6)
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        drag = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)),
                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        self.app.sendEvent(viewport, drag)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
        self.assertEqual(set(self.commands.document.selection), {target, boundary})
        dialog = self.open()
        # The boundary was created first. Explicitly pick the intended target on the canvas.
        QTest.mouseClick(self.button(dialog, "在画布点选目标"), Qt.MouseButton.LeftButton)
        self.click(-6, 0)
        self.assertEqual(self.target_choice(dialog).currentData(), target)
        before = self.commands.document.drawing
        guard = self.commands.guard()
        self.choose_side(dialog)
        self.click(0, 4)  # The boundary is not the target even though it was selected.
        self.assertTrue(self.canvas.picking, "a boundary-only click ended the target-side picker")
        self.assertFalse(dialog.isVisible())
        self.assertEqual(tuple(field.text() for field in self.fields(dialog)), ("", ""))
        self.click(12, 8)
        self.assertTrue(self.canvas.picking)
        self.click(6, 0)  # A nearby endpoint must not replace the raw click via global snap.
        self.assertFalse(self.canvas.picking)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(tuple(float(field.text()) for field in self.fields(dialog)), (6, 0))
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.assertIs(self.commands.document.drawing, before)
        self.assertEqual(self.commands.guard(), guard)
        path, = self.canvas._preview
        self.assertEqual((path.elementAt(0).x, path.elementAt(1).x), (-8, 0))
        QTest.mouseClick(self.confirm(dialog), Qt.MouseButton.LeftButton)
        self.assertEqual(self.entity(target).geometry, Line((-8, 0), (0, 0)))
        for key in (boundary, decoy):
            self.assertEqual(self.entity(key), next(obj for obj in before.entities if obj.id == key))
        self.assertEqual(self.commands.document.revision, guard["expected_revision"] + 1)
        self.commands.undo(**self.commands.guard())
        self.assertEqual(self.commands.document.drawing, before)

    def test_changing_target_clears_old_mouse_point_and_a_late_release_cannot_refill_it(self):
        target, boundary = self.cross()
        dialog = self.open(target, boundary)
        self.choose_side(dialog)
        self.click(6, 0)
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.choose_side(dialog)
        at = self.pixel(6, 0)
        QTest.mousePress(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)
        choice = self.target_choice(dialog)
        choice.setCurrentIndex(choice.findData(boundary))
        QTest.mouseRelease(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)
        self.assertFalse(self.canvas.picking)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(tuple(field.text() for field in self.fields(dialog)), ("", ""))
        self.assertFalse(self.canvas._preview)
        self.assertFalse(self.confirm(dialog).isEnabled())
        choice.setCurrentIndex(choice.findData(target))
        self.assertEqual(tuple(field.text() for field in self.fields(dialog)), ("", ""))
        self.assertEqual(self.commands.document.revision, 2)

    def test_overlapping_subsegments_of_one_target_do_not_resolve_by_list_order(self):
        target = self.commands.create_polyline([(-5, -5), (5, 5), (-5, 5), (5, -5)],
                                              **self.commands.guard())["entity_id"]
        boundary = self.line((0, -7), (0, 7))
        dialog = self.open(target, boundary)
        self.choose_side(dialog)
        self.click(0, 0)  # Two subject segments pass through this exact point.
        self.assertTrue(self.canvas.picking)
        self.assertIn("多个子段", self.window.status.text())
        self.assertEqual(tuple(field.text() for field in self.fields(dialog)), ("", ""))
        self.click(-3, -3)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(tuple(float(field.text()) for field in self.fields(dialog)), (-3, -3))
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertEqual(self.commands.document.revision, 2)

    def test_exact_boundary_intersection_still_fails_s11_preview(self):
        target, boundary = self.cross()
        dialog = self.open(target, boundary)
        self.choose_side(dialog)
        self.click(0, 0)
        self.assertTrue(dialog.isVisible())
        self.preview(dialog)
        self.assertIn("移除", dialog.findChild(QLabel, "error").text())
        self.assertFalse(self.canvas._preview)
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertEqual(self.commands.document.revision, 2)
        self.choose_side(dialog)
        self.click(6, 0)
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())

    def test_selection_aba_while_mouse_is_down_invalidates_the_form(self):
        target, boundary = self.cross()
        dialog = self.open(target, boundary)
        guard = self.commands.guard()
        self.choose_side(dialog)
        at = self.pixel(6, 0)
        QTest.mousePress(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)
        self.commands.select_entities([target])
        self.commands.select_entities([target, boundary])
        QTest.mouseRelease(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=at)
        self.assertFalse(self.canvas.picking)
        self.assertEqual(tuple(field.text() for field in self.fields(dialog)), ("", ""))
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertFalse(dialog.findChild(QPushButton, "commandPreview").isEnabled())
        self.assertEqual(self.commands.guard(), guard)

    def test_typed_coordinates_still_use_legacy_s11_preview_and_confirmation(self):
        target, boundary = self.cross()
        dialog = self.open(target, boundary)
        x, y = self.fields(dialog)
        x.setText("-6")
        y.setText("0")
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.assertEqual(self.commands.document.revision, 2)
        QTest.mouseClick(self.confirm(dialog), Qt.MouseButton.LeftButton)
        self.assertEqual(self.entity(target).geometry, Line((0, 0), (8, 0)))

    def test_mouse_trim_preserves_the_remaining_true_arc_and_ignore_role(self):
        target = self.commands.create_arc((5, 0), (0, 5), (-5, 0), **self.commands.guard())["entity_id"]
        boundary = self.line((0, 3), (0, 7))
        self.commands.set_contour_roles([{"entity_id": target, "role": "ignore"}], **self.commands.guard())
        dialog = self.open(target, boundary)
        self.choose_side(dialog)
        self.click(3, 4)
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        QTest.mouseClick(self.confirm(dialog), Qt.MouseButton.LeftButton)
        shape = self.entity(target).geometry
        self.assertIsInstance(shape, Arc)
        self.assertAlmostEqual(shape.radius, 5)
        self.assertAlmostEqual(shape.start_angle, 90)
        self.assertAlmostEqual(shape.end_angle, 180)
        self.assertEqual(dict(self.commands.document.drawing.contour_roles), {target: "ignore"})
        self.assertEqual(self.entity(boundary).geometry, Line((0, 3), (0, 7)))
