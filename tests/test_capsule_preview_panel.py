"""Exercise the real desktop menu, shared command, stage picker and canvas."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox, QDockWidget, QLabel, QLineEdit, QPushButton, QScrollArea

from engraving.capsule_preview_panel import MENU_TITLE
from engraving.desktop import WorkbenchWindow
from engraving.geometry import Arc, Circle, Polyline
from test_capsule_mounting_plate import BASE, SPEC


class CapsulePreviewPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _fixture(self, root):
        window = WorkbenchWindow(root)
        self.addCleanup(window.deleteLater)
        window.show()
        self.app.processEvents()
        cmd = window.commands
        for name in ("BODY", "MOUNTS", "MARK", "LOWER"):
            cmd.create_layer(name, **cmd.guard())
        outer, left, right = cmd.create_capsule_mounting_plate(**BASE, **cmd.guard())["entity_ids"]
        top = cmd.create_arc([44,3], [40,7], [36,3], layer="MARK", **cmd.guard())["entity_id"]
        bottom = cmd.create_arc([36,3], [40,-1], [44,3], layer="LOWER", **cmd.guard())["entity_id"]
        selected = [right, top, outer, left]
        cmd.select_entities(selected)
        return window, outer, left, right, top, bottom

    def _open(self, window):
        action = next(a for a in window.actions() if a.text() == MENU_TITLE)
        action.trigger()
        self.app.processEvents()
        dock = window.findChild(QDockWidget, "capsuleSemicirclePreviewDock")
        self.assertTrue(dock.isVisible())
        run = dock.findChild(QPushButton, "capsulePreviewCalculate")
        stage = dock.findChild(QComboBox, "capsulePreviewStage")
        depth = next(x for x in dock.findChildren(QComboBox) if x.accessibleName() == "刀路深度")
        return dock, run, stage, depth

    def test_semicircle_panel_does_not_round_clearance_up_to_seven(self):
        with TemporaryDirectory() as folder:
            window, *_ = self._fixture(Path(folder).resolve())
            dock, run, stage, _ = self._open(window)
            dock.findChild(QLineEdit, "engraving_tool_diameter_mm").setText("2.0000002")
            run.click()
            self.assertTrue(stage.isEnabled(), window._cam_status.text())
            # 8 mm from the arc to the board edge, less the cutter radius.
            label = window._cam_status.text().split("刻纹到外壁 ≥ ")[1].split(" mm")[0]
            self.assertLessEqual(float(label), 8 - 2.0000002 / 2)
            self.assertGreater(float(label), 6.9999998)
            dock.findChild(QLineEdit, "minimum_mark_clearance_mm").setText("7")
            run.click()
            self.assertFalse(stage.isEnabled())
            self.assertFalse(window.canvas._cam_paths)

    def test_capsule_semicircle_panel_switches_stages_and_invalidates_preview(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            window, outer, left, right, top, bottom = self._fixture(root)
            cmd = window.commands
            ids = [outer,left,right]
            old = cmd.cam_preview(ids, SPEC, **cmd.guard())
            cmd.cam_commit(ids, SPEC, plan_hash=old["plan_hash"], request_id="prior-profile", **cmd.guard())
            path = root/"desktop-capsule.cad.json"
            cmd.save_project_as(path, **cmd.guard())
            raw = path.read_bytes()
            selected = [right, top, outer, left]
            cmd.select_entities(selected)

            dock, run, stage, depth = self._open(window)
            state = cmd.get_document()
            selection = cmd.get_selection(cmd.document.id)
            operations = cmd.cam_list(cmd.document.id)
            self.assertEqual(len(operations["operations"]), 1)
            self.assertEqual({b.text() for b in dock.findChildren(QPushButton)}, {"计算整件预览"})
            self.assertIn("孔 1 (20, 5)", dock.findChild(QLabel,"capsulePreviewSelection").text())
            self.assertIn("孔 2 (60, 5)", dock.findChild(QLabel,"capsulePreviewSelection").text())
            origin = dock.findChild(QLineEdit,"work_origin_mm")
            stock = dock.findChild(QLineEdit,"stock_bounds_mm")
            origin.setText("10，-5")
            stock.setText("-5, -5, 65, 25")

            def empty():
                self.assertEqual(window.canvas._cam_paths, ())
                self.assertEqual(window.canvas._cam_travel, ())
                self.assertFalse(stage.isEnabled())
                self.assertFalse(depth.isEnabled())
                self.assertEqual(depth.count(), 0)

            empty()
            with patch.object(cmd, "preview_capsule_plate_semicircle_then_profile",
                              wraps=cmd.preview_capsule_plate_semicircle_then_profile) as shared:
                with patch.object(window.canvas, "set_cam_preview", wraps=window.canvas.set_cam_preview) as paint:
                    run.click()
                    self.assertTrue(stage.isEnabled())
                    self.assertEqual(stage.currentIndex(), 0)
                    self.assertEqual([depth.itemText(i) for i in range(depth.count())], ["-0.5 mm"])
                    self.assertEqual(paint.call_args.args[0], [Arc((40,3),4,0,180)])
                    self.assertEqual(len(window.canvas._cam_paths), 1)
                    self.assertAlmostEqual(window.canvas._cam_paths[0].boundingRect().height(), 4)
                    stage.setCurrentIndex(1)
                    geometry = paint.call_args.args[0]
                    self.assertEqual(geometry[:2], [Circle((20,5),2), Circle((60,5),2)])
                    self.assertIsInstance(geometry[2], Polyline)
                    self.assertEqual(len(window.canvas._cam_paths), 3)
                    self.assertTrue(window.canvas._cam_travel)
                    self.assertEqual([depth.itemText(i) for i in range(depth.count())], ["-1 mm","-2 mm","-2.5 mm"])
                    depth.setCurrentIndex(2)
                    self.assertEqual(len(window.canvas._cam_paths), 3)
                    stage.setCurrentIndex(0)
                    self.assertEqual(len(window.canvas._cam_paths), 1)
                    self.assertEqual(window.canvas._cam_travel, ())
                shared.assert_called_once()
                self.assertEqual(shared.call_args.kwargs["hole_entity_ids"], [left,right])
                self.assertEqual(shared.call_args.kwargs["work_origin_mm"], [10,-5])
                self.assertEqual(shared.call_args.kwargs["stock_bounds_mm"], [-5,-5,65,25])

            self.assertEqual(cmd.get_document(),state)
            self.assertEqual(cmd.get_selection(cmd.document.id),selection)
            self.assertEqual(cmd.cam_list(cmd.document.id),operations)
            engagement = dock.findChild(QLineEdit,"engraving_depth_mm")
            engagement.setText("0.75")
            empty()
            run.click()
            self.assertEqual([depth.itemText(i) for i in range(depth.count())], ["-0.5 mm","-0.75 mm"])
            cmd.select_entities(ids + [bottom])
            empty()
            run.click()
            self.assertIn("外壁", window._cam_status.text())
            self.assertIn("3 mm", window._cam_status.text())
            empty()
            cmd.select_entities(selected)
            run.click()
            self.assertTrue(window.canvas._cam_paths)
            window.showMinimized()
            self.app.processEvents()
            window.showNormal()
            self.app.processEvents()
            self.assertEqual(len(window.canvas._cam_paths), 1)
            dock.close()
            empty()

            dock.show()
            run.click()
            self.assertTrue(window.canvas._cam_paths)
            cmd.open_project(path, **cmd.guard())
            empty()
            self.assertNotEqual(cmd.document.id, state["document_id"])
            self.assertFalse(run.isEnabled())
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(set(root.iterdir()),{path})

    def test_capsule_semicircle_panel_clears_on_layer_and_revision_changes(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            window, outer, left, right, top, bottom = self._fixture(root)
            cmd = window.commands
            window.resize(820,460)
            dock, run, stage, depth = self._open(window)
            scroll = dock.findChild(QScrollArea, "camSettingsScroll")
            self.assertIsNotNone(scroll)
            self.assertFalse(scroll.horizontalScrollBar().isVisible())
            self.assertGreaterEqual(dock.findChild(QLineEdit, "stock_bounds_mm").width(), 140)
            self.assertEqual(window.size().toTuple(), (820,460))
            run.click()
            self.assertTrue(window.canvas._cam_paths)
            cmd.create_layer("UNSELECTED", **cmd.guard())
            self.assertFalse(window.canvas._cam_paths)
            self.assertFalse(depth.isEnabled())
            run.click()
            self.assertTrue(window.canvas._cam_paths)
            cmd.update_layer("MARK", off=True, **cmd.guard())
            self.assertFalse(run.isEnabled())
            self.assertFalse(stage.isEnabled())
            self.assertFalse(window.canvas._cam_paths)
            # Switching to the regular panel must not keep the capsule selection
            # hook or disable the existing workflow's ready-to-save preview.
            cmd.select_entities([left])
            window.open_cam_preview()
            self.app.processEvents()
            old = window.findChild(QDockWidget,"camPreviewDock")
            next(b for b in old.findChildren(QPushButton) if b.text()=="计算预览").click()
            save = next(b for b in old.findChildren(QPushButton) if b.text()=="保存工序")
            self.assertTrue(save.isEnabled())
            self.assertEqual(len(window.canvas._cam_paths), 1)
            self.assertEqual(tuple(root.iterdir()), ())
