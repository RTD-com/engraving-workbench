"""Exercise the desktop entry point without a physical machine or display."""
from collections import defaultdict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton

from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow


OUTLINE = [(0, 0), (60, 0), (60, 40), (40, 40), (40, 12), (20, 12), (20, 40), (0, 40)]
SETTINGS = {
    "mode": "notched_pocket",
    "stepover_mm": 3,
    "tool_diameter_mm": 4,
    "depth_mm": 2.5,
    "max_stepdown_mm": 1,
    "safety_z_mm": 6,
    "work_origin_mm": [10, 5],
    "stock_bounds_mm": [-10, -5, 50, 35],
}


class DesktopNotchedPocketTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.window = WorkbenchWindow(self.root)
        self.addCleanup(self.close_window)
        self.window.show()
        self.commands = self.window.commands

    def close_window(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def open_panel(self, outline=OUTLINE):
        c = self.commands
        entity_id = c.create_polyline(outline, True, **c.guard())["entity_id"]
        c.select_entities([entity_id])
        action = next(a for a in self.window.findChildren(QAction) if a.text() == "二维刀路预览…")
        action.trigger()
        self.app.processEvents()
        self.dock = self.window._cam_dock
        self.mode = self.control(QComboBox, "刀路方式")
        self.depth = self.control(QComboBox, "刀路深度")
        self.direction = self.control(QComboBox, "闭环刀路走向")
        self.start = self.control(QLineEdit, "闭环起点参考 X,Y (mm)")
        self.stepover = self.control(QLineEdit, "步距 (mm，仅口袋)")
        self.stock = self.control(QLineEdit, "毛坯左,下,右,上 (mm)")
        self.calculate, self.save = (next(b for b in self.dock.findChildren(QPushButton) if b.text() == name)
                                     for name in ("计算预览", "保存工序"))
        return entity_id

    def control(self, kind, name):
        return next(w for w in self.dock.findChildren(kind) if w.accessibleName() == name)

    def choose(self, mode, compensation="none"):
        idx = next((i for i in range(self.mode.count()) if self.mode.itemData(i) == (mode, compensation)), -1)
        self.assertGreaterEqual(idx, 0, mode)
        self.mode.setCurrentIndex(idx)

    def set_notched_settings(self):
        self.choose("notched_pocket")
        self.assertIn("单矩形凹口", self.mode.currentText())
        self.stepover.setText("3")
        self.control(QLineEdit, "安全 Z (mm)").setText("6")
        self.control(QLineEdit, "工件原点 X,Y (mm)").setText("10, 5")
        self.stock.setText("-10, -5, 50, 35")

    def assert_empty_preview(self):
        self.assertFalse(self.save.isEnabled())
        self.assertEqual(self.depth.count(), 0)
        self.assertFalse(self.window.canvas._cam_paths)
        self.assertFalse(self.window.canvas._cam_travel)

    @staticmethod
    def ui_lines(qpaths):
        return [tuple((path.elementAt(i).x, -path.elementAt(i).y) for i in range(path.elementCount()))
                for path in qpaths]

    def test_select_calculate_compare_layers_and_save_explicitly(self):
        border = self.open_panel()
        c = self.commands
        self.assertEqual(self.mode.currentData(), ("closed_profile", "auto"))
        self.assertFalse(self.stepover.isEnabled())
        self.assertTrue(self.direction.isEnabled())
        self.assertTrue(self.start.isEnabled())
        self.assert_empty_preview()
        # Values left in the closed-profile fields must not leak into pockets.
        self.direction.setCurrentIndex(1)
        self.start.setText("20, 20")
        self.set_notched_settings()
        self.assertTrue(self.stepover.isEnabled())
        self.assertFalse(self.direction.isEnabled())
        self.assertFalse(self.start.isEnabled())
        expected = c.cam_preview([border], SETTINGS, **c.guard())
        original = c.get_document()
        with patch.object(c, "cam_preview", wraps=c.cam_preview) as spy:
            self.calculate.click()
        args, kwargs = spy.call_args
        self.assertEqual(c.cam_preview(*args, **kwargs), expected)
        self.assertEqual(c.get_document(), original)
        self.assertEqual(c.cam_list(c.document.id)["operations"], [])
        self.assertEqual([self.depth.itemText(i) for i in range(self.depth.count())],
                         ["-1 mm", "-2 mm", "-2.5 mm"])

        def world_xy(coords):
            return (coords[0] + 10, coords[1] + 5)

        for idx, level in enumerate(expected["levels"]):
            self.depth.setCurrentIndex(idx)
            cuts = self.ui_lines(self.window.canvas._cam_paths)
            travel = self.ui_lines(self.window.canvas._cam_travel)
            self.assertEqual(cuts, [tuple(world_xy(p["centerline"][k]) for k in ("start", "end"))
                                    for p in level["paths"]])
            self.assertEqual(travel, [(world_xy(m["from_mm"]), world_xy(m["to_mm"]))
                                      for p in level["paths"] for m in p["motions"] if m["kind"] == "travel"])
            by_y = defaultdict(list)
            for start, end in cuts:
                by_y[start[1]].append(sorted((start[0], end[0])))
            self.assertEqual(len(by_y[min(by_y)]), 1)
            for y, spans in by_y.items():
                if y >= 12:
                    self.assertEqual(len(spans), 2)
                    left, right = sorted(spans)
                    self.assertLessEqual(left[1], 18)
                    self.assertGreaterEqual(right[0], 42)
            crossings = [(a, b) for a, b in travel if a[1] == b[1] and a[1] >= 12]
            self.assertTrue(crossings)
            for a, b in crossings:
                self.assertLessEqual(min(a[0], b[0]), 18)
                self.assertGreaterEqual(max(a[0], b[0]), 42)
        self.assertIn("紫虚线空移", self.window._cam_status.text())
        self.assertTrue(self.save.isEnabled())
        self.save.click()
        operation, = c.cam_list(c.document.id)["operations"]
        path = self.root / "notch.cad.json"
        c.save_project_as(path, **c.guard())
        opened = Commands()
        opened.open_project(path, **opened.guard())
        saved = opened.cam_get(opened.document.id, operation["operation_id"])
        self.assertFalse(saved["stale"])
        self.assertEqual(saved["preview"]["levels"], expected["levels"])

    def test_switch_or_edit_clears_preview_and_invalid_geometry_never_saves(self):
        self.open_panel()
        c = self.commands
        self.set_notched_settings()
        snapshot = c.get_document()
        self.calculate.click()
        self.assertTrue(self.save.isEnabled())
        self.stock.setText("-9, -5, 50, 35")
        self.assert_empty_preview()
        self.calculate.click()
        self.assertIn("超出毛坯", self.window._cam_status.text())
        self.assert_empty_preview()
        self.save.click()
        self.assertEqual(c.get_document(), snapshot)

        self.stock.setText("-10, -5, 50, 35")
        self.calculate.click()
        self.assertTrue(self.save.isEnabled())
        for mode in ("pocket_raster", "round_pocket"):
            self.choose(mode)
            self.assertTrue(self.stepover.isEnabled())
            self.assert_empty_preview()
        self.choose("closed_profile", "auto")
        self.assertTrue(self.direction.isEnabled())
        self.assertTrue(self.start.isEnabled())
        self.assertFalse(self.stepover.isEnabled())
        self.save.click()
        self.assertEqual(c.get_document(), snapshot)
        self.assertEqual(c.cam_list(c.document.id)["operations"], [])

        narrow = [(x, 4 if y == 12 else y) for x, y in OUTLINE]
        self.open_panel(narrow)
        self.set_notched_settings()
        snapshot = c.get_document()
        self.calculate.click()
        self.assertIn("余量不足", self.window._cam_status.text())
        self.assert_empty_preview()
        self.save.click()
        self.assertEqual(c.cam_list(c.document.id)["operations"], [])
        self.assertEqual(c.get_document(), snapshot)
