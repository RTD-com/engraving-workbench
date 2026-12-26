"""V1.3 no-preselection mouse repair from explicit boundaries to S11 commit."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLabel, QLineEdit, QListWidget, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Line


class MouseTrimFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.window = WorkbenchWindow(workspace)
        self.window.resize(1060, 680)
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

    def line(self, a, b, **options):
        return self.commands.create_line(a, b, **options, **self.commands.guard())["entity_id"]

    def pixel(self, x, y):
        p = self.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(self.canvas.viewport().rect().contains(p))
        return p

    def click(self, x, y):
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=self.pixel(x, y))

    def open(self):
        self.commands.select_entities([])
        next(action for action in self.window.actions() if action.text() == "鼠标修剪…").trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), "鼠标修剪")
        self.assertTrue(dialog.isVisible())
        return dialog

    def start_pick(self, dialog, control):
        button = dialog.findChild(QPushButton, control)
        self.assertTrue(button.isEnabled())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.assertTrue(self.canvas.picking)
        self.assertFalse(dialog.isVisible())

    def pick(self, dialog, control, point):
        self.start_pick(dialog, control)
        self.click(*point)
        self.assertFalse(self.canvas.picking)
        self.assertTrue(dialog.isVisible())

    def point(self, dialog, spot):
        button = next(b for b in dialog.findChildren(QPushButton)
                      if b.accessibleName() == "拾取移除段内一点")
        self.assertTrue(button.isEnabled())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.assertTrue(self.canvas.picking)
        self.click(*spot)
        self.assertTrue(dialog.isVisible())
        self.assertFalse(self.canvas.picking)

    @staticmethod
    def ids(dialog):
        items = dialog.findChild(QListWidget, "mouseTrimBoundaries")
        return [items.item(i).data(Qt.ItemDataRole.UserRole) for i in range(items.count())]

    @staticmethod
    def target(dialog):
        return dialog.findChild(QComboBox, "mouseTrimTarget").currentData()

    @staticmethod
    def preview(dialog):
        QTest.mouseClick(dialog.findChild(QPushButton, "commandPreview"), Qt.MouseButton.LeftButton)

    @staticmethod
    def confirm(dialog):
        return dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)

    def test_two_boundaries_and_separate_target_need_no_preselection(self):
        self.commands.create_layer("参考层", **self.commands.guard())
        left = self.line((-3, -6), (-3, 6), layer="参考层")
        right = self.line((3, -6), (3, 6))
        line = self.line((-8, 0), (8, 0))
        self.commands.update_layer("参考层", locked=True, **self.commands.guard())
        self.commands.set_contour_roles([{"entity_id": line, "role": "ignore"}], **self.commands.guard())
        dialog = self.open()
        self.assertFalse(dialog.findChild(QPushButton, "mouseTrimPickTarget").isEnabled())
        original = self.commands.document.drawing
        epoch = self.commands.document.selection_epoch
        guard = self.commands.guard()

        self.pick(dialog, "mouseTrimAddBoundary", (-3, 4))
        self.pick(dialog, "mouseTrimAddBoundary", (3, 4))
        self.assertEqual(self.ids(dialog), [left, right])
        self.assertIsNone(self.target(dialog))
        self.pick(dialog, "mouseTrimPickTarget", (6, 0))
        self.assertEqual(self.target(dialog), line)
        self.point(dialog, (0, 0))
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        self.assertEqual(len(self.canvas._preview), 2)
        self.assertIs(self.commands.document.drawing, original)
        self.assertEqual(self.commands.guard(), guard)
        self.assertEqual(self.commands.document.selection, ())
        self.assertEqual(self.commands.document.selection_epoch, epoch)

        QTest.mouseClick(self.confirm(dialog), Qt.MouseButton.LeftButton)
        result = self.commands.document.drawing
        fragments = [obj for obj in result.entities if obj.id not in (left, right)]
        self.assertEqual(fragments[0].id, line)
        self.assertEqual([e.geometry for e in fragments], [Line((-8, 0), (-3, 0)), Line((3, 0), (8, 0))])
        self.assertEqual({e.id: e for e in result.entities if e.id in (left, right)},
                         {e.id: e for e in original.entities if e.id in (left, right)})
        self.assertEqual(dict(result.contour_roles), {obj.id: "ignore" for obj in fragments})
        self.assertEqual(self.commands.document.revision, guard["expected_revision"] + 1)
        self.commands.undo(**self.commands.guard())
        self.assertEqual(self.commands.document.drawing, original)

    def test_overlaps_duplicates_and_same_object_never_choose_the_first_hit(self):
        self.commands.create_layer("锁定重叠", **self.commands.guard())
        self.line((-6, -6), (-6, 6), layer="锁定重叠")
        self.line((-6, -6), (-6, 6))
        edge = self.line((-2, -6), (-2, 6))
        target = self.line((-9, 0), (9, 0))
        self.commands.update_layer("锁定重叠", locked=True, **self.commands.guard())
        dialog = self.open()
        guard = self.commands.guard()

        self.start_pick(dialog, "mouseTrimAddBoundary")
        self.click(-6, 4)
        self.assertIn("多个可见对象", self.window.status.text())
        self.assertTrue(self.canvas.picking)
        self.assertEqual(self.ids(dialog), [])
        self.click(-2, 4)
        self.assertEqual(self.ids(dialog), [edge])

        self.start_pick(dialog, "mouseTrimAddBoundary")
        self.click(-2, 4)
        self.assertIn("重复添加", self.window.status.text())
        self.assertTrue(self.canvas.picking)
        QTest.keyClick(self.canvas, Qt.Key.Key_Escape)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self.ids(dialog), [edge])

        self.start_pick(dialog, "mouseTrimPickTarget")
        self.click(-6, 4)
        self.assertIn("多个可见对象", self.window.status.text())
        self.assertTrue(self.canvas.picking)
        self.click(-2, 4)
        self.assertIn("不能同时作为目标", self.window.status.text())
        self.assertTrue(self.canvas.picking)
        self.click(6, 0)
        self.assertEqual(self.target(dialog), target)
        self.assertEqual(self.commands.guard(), guard)
        self.assertEqual(self.commands.document.selection, ())

    def test_hidden_objects_cannot_be_boundaries_and_a_locked_target_is_refused(self):
        self.commands.create_layer("隐藏层", **self.commands.guard())
        self.commands.create_layer("锁定层", **self.commands.guard())
        self.line((2, -5), (2, 5), layer="隐藏层")
        self.line((6, -5), (6, 5), layer="锁定层")
        boundary = self.line((-3, -5), (-3, 5))
        target = self.line((-8, 0), (8, 0))
        self.commands.update_layer("隐藏层", off=True, **self.commands.guard())
        self.commands.update_layer("锁定层", locked=True, **self.commands.guard())
        dialog = self.open()
        guard = self.commands.guard()

        self.start_pick(dialog, "mouseTrimAddBoundary")
        self.click(2, 4)
        self.assertTrue(self.canvas.picking)
        self.assertEqual(self.ids(dialog), [])
        self.click(-3, 4)
        self.assertEqual(self.ids(dialog), [boundary])

        self.start_pick(dialog, "mouseTrimPickTarget")
        self.click(6, 4)
        self.assertIn("锁定", self.window.status.text())
        self.assertTrue(self.canvas.picking)
        self.assertIsNone(self.target(dialog))
        self.click(4, 0)
        self.assertEqual(self.target(dialog), target)
        self.assertEqual(self.commands.guard(), guard)

    def test_editing_boundary_list_consumes_old_preview_and_target_point(self):
        first = self.line((-3, -5), (-3, 5))
        second = self.line((3, -5), (3, 5))
        target = self.line((-8, 0), (8, 0))
        dialog = self.open()
        guard = self.commands.guard()
        self.pick(dialog, "mouseTrimAddBoundary", (-3, 4))
        self.pick(dialog, "mouseTrimAddBoundary", (3, 4))
        self.pick(dialog, "mouseTrimPickTarget", (6, 0))
        self.assertEqual(self.target(dialog), target)
        self.point(dialog, (0, 0))
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        rows = dialog.findChild(QListWidget, "mouseTrimBoundaries")
        rows.setCurrentRow(1)
        QTest.mouseClick(dialog.findChild(QPushButton, "mouseTrimRemoveBoundary"), Qt.MouseButton.LeftButton)
        self.assertEqual(self.ids(dialog), [first])
        self.assertNotIn(second, self.ids(dialog))
        self.assertIsNone(self.target(dialog))
        self.assertFalse(self.canvas._preview)
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertEqual([field.text() for field in dialog.findChildren(QLineEdit)], ["", ""])
        self.confirm(dialog).click()
        self.assertEqual(self.commands.guard(), guard)

    def test_stale_selection_aba_does_not_fill_a_pending_boundary_pick(self):
        boundary = self.line((-3, -5), (-3, 5))
        self.line((-8, 0), (8, 0))
        dialog = self.open()
        guard = self.commands.guard()
        self.start_pick(dialog, "mouseTrimAddBoundary")
        hit = self.pixel(-3, 4)
        QTest.mousePress(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=hit)
        self.commands.select_entities([boundary])
        self.commands.select_entities([])
        QTest.mouseRelease(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=hit)
        self.assertFalse(self.canvas.picking)
        self.assertEqual(self.ids(dialog), [])
        self.assertIsNone(self.target(dialog))
        self.assertIn("选区已变化", dialog.findChild(QLabel, "error").text())
        self.assertFalse(dialog.findChild(QPushButton, "commandPreview").isEnabled())
        self.assertFalse(self.confirm(dialog).isEnabled())
        self.assertEqual(self.commands.guard(), guard)

    def test_cancelling_the_panel_leaves_geometry_selection_and_undo_history_unchanged(self):
        self.line((-3, -5), (-3, 5))
        self.line((-8, 0), (8, 0))
        dialog = self.open()
        original = self.commands.document.drawing
        guard = self.commands.guard()
        epoch = self.commands.document.selection_epoch
        self.pick(dialog, "mouseTrimAddBoundary", (-3, 4))
        self.pick(dialog, "mouseTrimPickTarget", (6, 0))
        self.point(dialog, (6, 0))
        self.preview(dialog)
        self.assertTrue(self.confirm(dialog).isEnabled())
        cancel = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel)
        QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)
        self.assertIsNone(self.window._operation_form)
        self.assertFalse(self.canvas._preview)
        self.assertIs(self.commands.document.drawing, original)
        self.assertEqual(self.commands.guard(), guard)
        self.assertEqual(self.commands.document.selection_epoch, epoch)
        self.assertEqual(self.commands.document.selection, ())
