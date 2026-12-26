"""V1.4 evidence: one public R12 to mouse repair and reopened project."""

from math import sqrt
import os
from pathlib import Path
import tempfile
import unittest
from time import monotonic
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ezdxf
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QFileDialog, QListWidget, QPushButton, QToolButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Arc, Circle, Line, Polyline


OUTER = ((0, 0), (24, 0), (24, 16), (0, 16), (0, 0.004))
MARK = ((2, 22), (9, 24), (15, 22))


def make_public_r12(path):
    """Write new, independent synthetic source geometry, never a fixture repository copy."""
    drawing = ezdxf.new("R12")
    for i, layer in enumerate(("OUTER", "HOLE", "TRIM_LINE", "TRIM_GUIDE", "JOIN_ARC", "OPEN_MARK"), 1):
        drawing.layers.new(layer, dxfattribs={"color": i})
    model = drawing.modelspace()
    model.add_polyline2d(OUTER, dxfattribs={"layer": "OUTER"})
    model.add_circle((8, 8), 3, dxfattribs={"layer": "HOLE"})
    model.add_line((30, 5), (50, 5), dxfattribs={"layer": "TRIM_LINE"})
    model.add_line((45, 2), (45, 8), dxfattribs={"layer": "TRIM_GUIDE"})
    model.add_arc((45, 9), 4, 270, 360, dxfattribs={"layer": "JOIN_ARC"})
    model.add_polyline2d(MARK, dxfattribs={"layer": "OPEN_MARK"})
    drawing.saveas(path)


class ImportedMouseWorkflowTests(unittest.TestCase):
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
        self.c = self.window.commands

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def menu(self, text, choice, *, contour=False):
        bar = self.window.menuBar()
        menu_action = next(action for action in bar.actions() if action.text() == text)
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(menu_action).center())
        menu = menu_action.menu()
        self.app.processEvents()
        self.assertTrue(menu.isVisible())
        if contour:
            entry = next(action for action in menu.actions() if action.text() == "轮廓")
            pos = menu.actionGeometry(entry).center()
            event = QMouseEvent(QEvent.Type.MouseMove, QPointF(pos), QPointF(menu.mapToGlobal(pos)),
                                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
            self.app.sendEvent(menu, event)
            menu = entry.menu()
            # Native Windows submenu delays can exceed 350 ms.
            deadline = monotonic() + 3
            while not menu.isVisible() and monotonic() < deadline:
                QTest.qWait(10)
            self.assertTrue(menu.isVisible())
        action = next(action for action in menu.actions() if action.text() == choice)
        self.assertTrue(action.isEnabled())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()

    def press(self, button):
        self.assertIsNotNone(button)
        self.assertTrue(button.isEnabled())
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def point(self, xy):
        x, y = xy
        pos = self.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(self.canvas.viewport().rect().contains(pos), xy)
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=pos)
        self.app.processEvents()

    def form(self, title):
        dialog = self.window._operation_form
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.windowTitle(), title)
        self.assertTrue(dialog.isVisible())
        return dialog

    def pick(self, dialog, button, xy):
        self.press(button)
        self.assertFalse(dialog.isVisible())
        self.assertTrue(self.canvas.picking)
        self.point(xy)
        self.assertTrue(dialog.isVisible())
        self.assertFalse(self.canvas.picking)

    def mouse_repair(self, dialog, expected_paths):
        before = self.c.document.drawing
        stamp = self.window._context_stamp()
        confirm = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        self.assertFalse(confirm.isEnabled())
        self.press(dialog.findChild(QPushButton, "commandPreview"))
        self.assertTrue(confirm.isEnabled())
        self.assertEqual(len(self.canvas._preview), expected_paths)
        self.assertIs(self.c.document.drawing, before)
        self.assertEqual(self.window._context_stamp(), stamp)
        self.press(confirm)
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(self.c.document.revision, stamp[1] + 1)
        self.assertFalse(self.canvas._preview)

    def polyline(self, shape, coordinates, closed, bulges):
        self.assertIsInstance(shape, Polyline)
        self.assertEqual(shape.closed, closed)
        self.assertEqual(tuple(node.xy for node in shape.vertices), coordinates)
        for node, bulge in zip(shape.vertices, bulges, strict=True):
            self.assertAlmostEqual(node.bulge, bulge, places=13)

    def by_layer(self):
        return {piece.layer: piece for piece in self.c.document.drawing.entities}

    def imported_state(self, ids):
        sheets = self.by_layer()
        self.assertEqual({layer: item.id for layer, item in sheets.items()}, ids)
        self.assertEqual(len(self.c.document.drawing.entities), 6)
        self.polyline(sheets["OUTER"].geometry, OUTER, False, (0,) * 5)
        self.polyline(sheets["OPEN_MARK"].geometry, MARK, False, (0,) * 3)
        self.assertEqual(sheets["HOLE"].geometry, Circle((8, 8), 3))
        self.assertEqual(sheets["TRIM_LINE"].geometry, Line((30, 5), (50, 5)))
        self.assertEqual(sheets["TRIM_GUIDE"].geometry, Line((45, 2), (45, 8)))
        arc = sheets["JOIN_ARC"].geometry
        self.assertIsInstance(arc, Arc)
        self.assertEqual((arc.center, arc.radius, arc.start_angle % 360, (arc.end_angle - arc.start_angle) % 360),
                         ((45, 9), 4, 270, 90))
        return sheets

    def repaired_state(self, ids):
        sheets = self.by_layer()
        self.assertEqual(len(self.c.document.drawing.entities), 5)
        self.assertEqual({layer: item.id for layer, item in sheets.items()},
                         {layer: key for layer, key in ids.items() if layer != "JOIN_ARC"})
        self.polyline(sheets["OUTER"].geometry, OUTER, True, (0,) * 5)
        outer = sheets["OUTER"].geometry
        before, after = tuple(outer.segments())[-1]
        self.assertEqual((before.xy, after.xy, before.bulge), ((0, 0.004), (0, 0), 0))
        self.assertEqual(sheets["HOLE"].geometry, Circle((8, 8), 3))
        self.assertEqual(sheets["TRIM_GUIDE"].geometry, Line((45, 2), (45, 8)))
        # A retained 15 mm LINE and an independent R=4, 90 degree bulge, not a sampling of the output.
        chain = sheets["TRIM_LINE"].geometry
        self.polyline(chain, ((30, 5), (45, 5), (49, 9)), False, (0, sqrt(2) - 1, 0))
        self.assertEqual(len(tuple(chain.segments())), 2)
        self.polyline(sheets["OPEN_MARK"].geometry, MARK, False, (0,) * 3)
        self.assertEqual(self.c.document.drawing.cam_operations, ())
        self.assertEqual(self.c.document.drawing.contour_roles, ())
        return sheets

    def test_dxf_diagnose_repair_save_reopen_in_one_desktop(self):
        source = self.workspace / "mouse-repair.dxf"
        saved = self.workspace / "repaired.cad.json"
        make_public_r12(source)
        original_bytes = source.read_bytes()
        blank = self.c.document.id
        self.assertEqual(self.c.document.drawing.entities, ())
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(source), "DXF")) as open_file:
            self.menu("文件", "预检 DXF…")
        self.assertEqual(open_file.call_count, 1)
        preflight = self.form("DXF 导入预检")
        unit = preflight.findChild(QComboBox, "dxfPreflightUnit")
        confirm_import = preflight.findChild(QPushButton, "dxfPreflightImport")
        self.assertIsNone(unit.currentData())
        self.assertFalse(confirm_import.isEnabled())  # No guessed unit for this AC1009.
        QTest.mouseClick(unit, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        # Qt initially traps the opening mouse release in a combo's popup.
        QTest.qWait(self.app.doubleClickInterval() + 40)
        index = unit.model().index(unit.findData("mm"), 0)
        choice = unit.view().visualRect(index).center()
        viewport = unit.view().viewport()
        self.assertTrue(viewport.isVisible())
        self.assertTrue(viewport.rect().contains(choice))
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(choice), QPointF(viewport.mapToGlobal(choice)),
                            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        self.app.sendEvent(viewport, event)
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=choice)
        self.assertEqual(unit.currentData(), "mm")
        self.press(preflight.findChild(QPushButton, "dxfPreflightInspect"))
        self.assertEqual(self.c.document.id, blank)
        self.assertEqual(self.c.document.drawing.entities, ())
        self.press(confirm_import)
        self.assertNotEqual(self.c.document.id, blank)
        original_document = self.c.document.id
        ids = {layer: e.id for layer, e in self.by_layer().items()}
        initial = self.imported_state(ids)
        self.assertEqual(self.c.document.selection, ())
        self.canvas.resetTransform()
        self.canvas.scale(14, 14)
        self.canvas.centerOn(QPointF(24, -11))

        # A row at the same coordinates may refer to the real arc instead of the trim boundary.
        self.menu("编辑", "断口检查", contour=True)
        diag = self.form("轮廓诊断")
        rows = diag.findChild(QListWidget, "contourIssues")
        pair = tuple(ids[key] for key in ("TRIM_LINE", "TRIM_GUIDE"))
        row = next(rows.item(i) for i in range(rows.count())
                   if all(key in rows.item(i).toolTip() for key in pair))
        rows.scrollToItem(row)
        self.app.processEvents()
        QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=rows.visualItemRect(row).center())
        self.assertEqual(tuple((v.x(), -v.y()) for v in self.canvas._marked), ((45, 5),))
        self.assertCountEqual(self.canvas._preview_references, [self.canvas.items_by_id[key].path() for key in pair])
        self.assertEqual(self.c.document.selection, ())
        self.assertEqual(self.c.document.revision, 0)
        self.press(diag.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Close))
        self.assertFalse(self.canvas._preview_references)
        self.assertFalse(self.canvas._marked)

        self.menu("编辑", "鼠标修剪…", contour=True)
        trim = self.form("鼠标修剪")
        self.pick(trim, trim.findChild(QPushButton, "mouseTrimAddBoundary"), (45, 7))
        self.pick(trim, trim.findChild(QPushButton, "mouseTrimPickTarget"), (36, 5))
        delete = next(button for button in trim.findChildren(QPushButton)
                      if button.accessibleName() == "拾取移除段内一点")
        self.pick(trim, delete, (48, 5))
        self.mouse_repair(trim, 1)
        with_trim = self.by_layer()
        self.assertEqual(len(self.c.document.drawing.entities), 6)
        self.assertEqual((with_trim["TRIM_LINE"].id, with_trim["TRIM_LINE"].geometry),
                         (ids["TRIM_LINE"], Line((30, 5), (45, 5))))
        self.assertEqual({k: item for k, item in with_trim.items() if k != "TRIM_LINE"},
                         {k: item for k, item in initial.items() if k != "TRIM_LINE"})

        self.menu("编辑", "鼠标拼接…", contour=True)
        join = self.form("鼠标拼接")
        add = join.findChild(QPushButton, "mouseJoinAddSource")
        self.pick(join, add, (36, 5))
        self.pick(join, add, (47.4, 5.8))
        self.mouse_repair(join, 1)
        self.polyline(self.by_layer()["TRIM_LINE"].geometry, ((30, 5), (45, 5), (49, 9)), False,
                      (0, sqrt(2) - 1, 0))

        self.menu("编辑", "鼠标闭合…", contour=True)
        close = self.form("鼠标闭合")
        self.pick(close, close.findChild(QPushButton, "mouseClosePickTarget"), (12, 16))
        self.mouse_repair(close, 1)
        self.assertEqual(self.c.document.revision, 3)
        after = self.repaired_state(ids)
        for name in ("HOLE", "TRIM_GUIDE", "OPEN_MARK"):
            self.assertEqual(after[name], initial[name])
        self.assertFalse(self.canvas.picking)

        for menu_text, closed in (("撤销", False), ("重做", True)):
            action = self.window.undo_action if menu_text == "撤销" else self.window.redo_action
            self.press(next(button for button in self.window.findChildren(QToolButton)
                            if button.defaultAction() == action and button.isVisible()))
            self.polyline(self.by_layer()["OUTER"].geometry, OUTER, closed, (0,) * 5)
            self.assertEqual(self.by_layer()["OPEN_MARK"], initial["OPEN_MARK"])

        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(saved), "")) as save_file:
            self.menu("文件", "另存为")
        self.assertEqual(save_file.call_count, 1)
        self.assertTrue(saved.is_file())
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(saved), "")) as reopen_file:
            self.menu("文件", "打开工程")
        self.assertEqual(reopen_file.call_count, 1)
        self.assertNotEqual(self.c.document.id, original_document)
        readback = self.repaired_state(ids)
        self.assertEqual(readback, after)
        self.assertEqual(source.read_bytes(), original_bytes)


if __name__ == "__main__":
    unittest.main()
