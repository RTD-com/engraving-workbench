"""Open the real desktop menu on a separately authored, layered R12 design."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPushButton, QScrollArea

from engraving.capsule_preview_panel import LAYER_MENU_TITLE, MENU_TITLE
from engraving.desktop import WorkbenchWindow
from engraving.geometry import Arc, Circle, Line, Polyline
from test_capsule_layer_workflow import DXF, LAYERS, write_synthetic_dxf


class CapsuleLayerPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _fixture(self, root):
        path = root / DXF
        write_synthetic_dxf(path)
        window = WorkbenchWindow(root)
        self.addCleanup(window.deleteLater)
        window.resize(820, 460)
        window.show()
        cmd = window.commands
        window.load_dxf(path, cmd.guard(), source_unit="mm")
        self.assertEqual(cmd.get_document()["entity_count"], 7)
        self.assertEqual(cmd.document.selection, ())
        cam = next(action.menu() for action in window.menuBar().actions() if action.text() == "加工")
        self.assertIn(MENU_TITLE, [action.text() for action in cam.actions()])
        next(action for action in cam.actions() if action.text() == LAYER_MENU_TITLE).trigger()
        self.app.processEvents()
        dock = window._cam_dock
        self.assertEqual(dock.objectName(), "capsuleLayerPreviewDock")
        self.assertTrue(dock.isVisible())
        boxes = {key: dock.findChild(QComboBox, f"capsuleRole_{key}") for key in LAYERS}
        run = dock.findChild(QPushButton, "capsulePreviewCalculate")
        stage = dock.findChild(QComboBox, "capsulePreviewStage")
        depth = next(b for b in dock.findChildren(QComboBox) if b.accessibleName() == "刀路深度")
        self.assertEqual(tuple(box.currentData() for box in boxes.values()), (None,) * 4)
        self.assertFalse(run.isEnabled())
        for key, value in (("work_origin_mm", "10, -5"), ("stock_bounds_mm", "-5, -5, 65, 25"),
                           ("minimum_mark_clearance_mm", "4")):
            dock.findChild(QLineEdit, key).setText(value)
        return window, dock, boxes, run, stage, depth

    def _pick(self, boxes, key, layer):
        position = boxes[key].findData(layer)
        self.assertGreaterEqual(position, 0)
        boxes[key].setCurrentIndex(position)

    def _assert_empty(self, window, stage, depth):
        self.assertEqual(window.canvas._cam_paths, ())
        self.assertEqual(window.canvas._cam_travel, ())
        self.assertEqual(stage.currentIndex(), -1)
        self.assertFalse(stage.isEnabled())
        self.assertFalse(depth.isEnabled())
        self.assertEqual(depth.count(), 0)

    def test_capsule_layer_panel_r12_without_selection_and_two_phases(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            window, dock, boxes, run, stage, depth = self._fixture(root)
            cmd = window.commands
            saved = root / "keep.cad.json"
            cmd.save_project_as(saved, **cmd.guard())
            state = cmd.get_document()
            before = {p.name: p.read_bytes() for p in (root / DXF, saved)}
            entries = {p.name for p in root.iterdir()}
            self.assertEqual(window.size().toTuple(), (820, 460))
            scroll = dock.findChild(QScrollArea, "camSettingsScroll")
            self.assertFalse(scroll.horizontalScrollBar().isVisible())
            self.assertGreaterEqual(dock.findChild(QLineEdit, "stock_bounds_mm").width(), 140)
            self.assertEqual(dock.findChild(QLineEdit, "minimum_between_marks_mm").text(), "1")
            for key, layer in LAYERS.items():
                self.assertFalse(run.isEnabled())
                self._pick(boxes, key, layer)
            self.assertTrue(run.isEnabled())
            self.assertEqual({button.text() for button in dock.findChildren(QPushButton)}, {"计算整件预览", "另存审图 SVG…"})
            self._assert_empty(window, stage, depth)
            with patch.object(cmd, "preview_capsule_plate_by_role_layers",
                              wraps=cmd.preview_capsule_plate_by_role_layers) as command:
                with patch.object(window.canvas, "set_cam_preview", wraps=window.canvas.set_cam_preview) as paint:
                    run.click()
                    self.assertTrue(stage.isEnabled(), window._cam_status.text())
                    self.assertEqual(stage.currentIndex(), 0)
                    self.assertEqual(stage.currentText(), "1 · 横直线与真半圆")
                    self.assertEqual(paint.call_args.args[0], [Line((34,10),(46,10)), Arc((40,3),4,0,180)])
                    self.assertEqual(len(window.canvas._cam_travel), 1)
                    self.assertEqual([depth.itemText(i) for i in range(depth.count())], ["-0.5 mm"])
                    summary = dock.findChild(QLabel, "capsulePreviewRoles").text()
                    for key in LAYERS:
                        self.assertIn(LAYERS[key], summary)
                    self.assertLess(summary.index("孔 1 (20, 5)"), summary.index("孔 2 (60, 5)"))
                    self.assertIn("两条刻纹净距 ≥ 1 mm", window._cam_status.text())
                    stage.setCurrentIndex(1)
                    self.assertEqual(stage.currentText(), "2 · 两孔与外形")
                    self.assertEqual(paint.call_args.args[0][:2], [Circle((20,5),2), Circle((60,5),2)])
                    self.assertIsInstance(paint.call_args.args[0][2], Polyline)
                    self.assertEqual([depth.itemText(i) for i in range(depth.count())], ["-1 mm","-2 mm","-2.5 mm"])
                    depth.setCurrentIndex(2)
                    paths, travel = window.canvas._cam_paths, window.canvas._cam_travel
                    count = paint.call_count
                    unrelated = cmd.list_entities(**cmd.guard(), layer="Notes")["entities"][0]["id"]
                    cmd.select_entities([unrelated])
                    cmd.select_entities([])
                    self.assertEqual(paint.call_count, count)
                    self.assertIs(window.canvas._cam_paths, paths)
                    self.assertIs(window.canvas._cam_travel, travel)
                    self.assertEqual((stage.currentIndex(), depth.currentIndex()), (1, 2))
                    stage.setCurrentIndex(0)
                    self.assertEqual(len(window.canvas._cam_paths), 2)
                command.assert_called_once()
                self.assertEqual(command.call_args.kwargs["role_layers"], LAYERS)
                self.assertEqual(command.call_args.kwargs["expected_revision"], state["revision"])
            self.assertEqual(cmd.get_document(), state)
            self.assertEqual(cmd.document.selection, ())
            self.assertEqual(cmd.cam_list(cmd.document.id)["operations"], [])
            self.assertEqual({p.name for p in root.iterdir()}, entries)
            self.assertEqual({name: (root / name).read_bytes() for name in before}, before)

    def test_layer_panel_does_not_overstate_mark_or_wall_lower_bound(self):
        with TemporaryDirectory() as folder:
            window, dock, boxes, run, stage, depth = self._fixture(Path(folder).resolve())
            for key, layer in LAYERS.items():
                self._pick(boxes, key, layer)
            dock.findChild(QLineEdit, "engraving_tool_diameter_mm").setText("2.0000002")
            dock.findChild(QLineEdit, "minimum_mark_clearance_mm").setText("3.9")
            between = dock.findChild(QLineEdit, "minimum_between_marks_mm")
            between.setText("0.99")
            run.click()
            self.assertTrue(stage.isEnabled(), window._cam_status.text())
            # Y=10 mark: 5 mm from outer edge, 3 mm from the arc crown.
            for title, limit in (("刻纹到外壁", 5 - 2.0000002 / 2), ("两条刻纹净距", 3 - 2.0000002)):
                label = window._cam_status.text().split(title + " ≥ ")[1].split(" mm")[0]
                self.assertLessEqual(float(label), limit)
                self.assertGreater(float(label), limit - 1e-8)
            between.setText("1")
            run.click()
            self._assert_empty(window, stage, depth)
            self.assertIn("净距", window._cam_status.text())

    def test_capsule_layer_panel_clears_stale_choices_and_overlays(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            window, dock, boxes, run, stage, depth = self._fixture(root)
            cmd = window.commands
            save = root / "same-layers.cad.json"
            cmd.save_project_as(save, **cmd.guard())
            for key, layer in LAYERS.items():
                self._pick(boxes, key, layer)

            def compute():
                self.assertTrue(run.isEnabled())
                run.click()
                self.assertEqual(len(window.canvas._cam_paths), 2, window._cam_status.text())

            def empty():
                self._assert_empty(window, stage, depth)

            compute()
            self._pick(boxes, "arc", LAYERS["line"])
            empty()
            self.assertFalse(run.isEnabled())
            self.assertIn("不同图层", window._cam_status.text())
            self._pick(boxes, "arc", "Empty")
            run.click()
            empty()
            self.assertIn("实际有 0", window._cam_status.text())
            self.assertNotIn("孔 1", dock.findChild(QLabel, "capsulePreviewRoles").text())
            cmd.delete_layer("Empty", **cmd.guard())
            self.assertIsNone(boxes["arc"].currentData())
            self.assertLess(boxes["arc"].findData("Empty"), 0)
            self._pick(boxes, "arc", "Box")
            run.click()
            empty()
            self.assertIn("须为一条独立圆弧", window._cam_status.text())
            self._pick(boxes, "arc", LAYERS["arc"])
            compute()
            extra = dock.findChild(QLineEdit, "minimum_between_marks_mm")
            extra.setText("1.1")
            empty()
            run.click()
            empty()
            self.assertIn("净距", window._cam_status.text())
            extra.setText("1")
            compute()
            cmd.create_line([34,11], [46,11], layer=LAYERS["line"], **cmd.guard())
            empty()
            self.assertEqual({key: box.currentData() for key, box in boxes.items()}, LAYERS)
            run.click()
            empty()
            self.assertIn("实际有 2", window._cam_status.text())
            cmd.undo(**cmd.guard())
            compute()
            cmd.update_layer(LAYERS["arc"], frozen=True, **cmd.guard())
            empty()
            self.assertFalse(run.isEnabled())
            self.assertIsNone(boxes["arc"].currentData())
            self.assertLess(boxes["arc"].findData(LAYERS["arc"]), 0)
            self.assertEqual({key: boxes[key].currentData() for key in ("outline", "holes", "line")},
                             {key: LAYERS[key] for key in ("outline", "holes", "line")})
            cmd.undo(**cmd.guard())
            self.assertIsNone(boxes["arc"].currentData())
            self._pick(boxes, "arc", LAYERS["arc"])
            compute()
            dock.close()
            empty()
            dock.show()
            compute()
            cmd.save_current_project()
            cmd.open_project(save, **cmd.guard())
            empty()
            self.assertTrue(all(box.currentData() is None for box in boxes.values()))
            self.assertTrue(all(boxes[key].findData(layer) >= 0 for key, layer in LAYERS.items()))
            self.assertFalse(run.isEnabled())
            self.assertEqual(cmd.cam_list(cmd.document.id)["operations"], [])
