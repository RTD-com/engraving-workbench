"""Real CAM menu and canvas; the fixture is independent R12, not a screenshot."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

from PySide6.QtCore import QElapsedTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPushButton, QScrollArea

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Circle, Polyline
from engraving.rounded_board_panel import DOCK_NAME, MENU_TITLE
from test_rounded_board_preview import DXF, PROJECT, STOCK, write_r12


class RoundedBoardPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self,predicate,message,timeout=3000):
        elapsed = QElapsedTimer()
        elapsed.start()
        while not predicate():
            if elapsed.elapsed() > timeout:
                self.fail(message)
            QTest.qWait(10)

    def fixture(self,root):
        write_r12(root/DXF)
        w = WorkbenchWindow(root)
        self.addCleanup(w.deleteLater)
        w.resize(1080,690)
        w.show()
        cmd = w.commands
        w.load_dxf(root/DXF,cmd.guard(),source_unit="mm")
        cmd.save_project_as(root/PROJECT,**cmd.guard())
        by_layer = {e.layer:e.id for e in cmd.document.drawing.entities}
        out,a,b,note = (by_layer[layer] for layer in ("BODY","LEFT","RIGHT","NOTES"))
        cmd.select_entities([b,out,a])
        cam = next(act.menu() for act in w.menuBar().actions() if act.text()=="加工")
        action = next(act for act in cam.actions() if act.text()==MENU_TITLE)
        return w,action,(out,a,b,note)

    def open(self,window,action):
        action.trigger()
        self.wait_for(lambda: window._cam_dock.objectName()==DOCK_NAME and window._cam_dock.isVisible(),
                      "加工菜单未打开真圆角双孔木板。")
        dock = window._cam_dock
        return dock, dock.findChild(QPushButton,"roundedBoardCalculate"), dock.findChild(QComboBox,"roundedBoardDepth")

    def fill(self,dock):
        dock.findChild(QLineEdit,"work_origin_mm").setText("10，5")
        dock.findChild(QLineEdit,"stock_bounds_mm").setText(", ".join(map(str,STOCK)))

    def ready(self,w,dock,depth,z="-1 mm"):
        self.assertTrue(depth.isEnabled())
        self.assertEqual([depth.itemText(i) for i in range(depth.count())],["-1 mm","-2 mm","-2.5 mm"])
        self.assertEqual(depth.currentText(),z)
        self.assertIn("先两孔，后外形",w._cam_status.text())
        self.assertIn("未上机验证",w._cam_status.text())
        self.assertIn(z,w._cam_status.text())
        proof = dock.findChild(QLabel,"roundedBoardClearance")
        self.assertTrue(proof.isVisible())
        self.assertIn("图纸净壁下界：孔 1 ≥3，孔 2 ≥8",proof.text())
        self.assertIn("工件净壁下界：孔 1 ≥3，孔 2 ≥8",proof.text())
        self.assertEqual(proof.text().count("孔间 ≥89.941 mm"),2)
        self.assertEqual(len(w.canvas._cam_paths),3)
        self.assertTrue(w.canvas._cam_travel)

    def empty(self,w,dock,depth):
        self.assertFalse(depth.isEnabled())
        self.assertEqual(depth.count(),0)
        self.assertFalse(dock.findChild(QLabel,"roundedBoardClearance").text())
        self.assertTrue(dock.findChild(QLabel,"roundedBoardClearance").isHidden())
        self.assertFalse(w.canvas._cam_paths)
        self.assertFalse(w.canvas._cam_travel)
        self.assertIsNone(w._cam_stamp)

    def test_real_menu_dock_at_two_sizes_preserves_layers_and_minimize(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            w, action, (out,a,b,_) = self.fixture(root)
            c = w.commands
            dock,run,depth = self.open(w,action)
            before = c.get_document(), c.get_selection(c.document.id), c.cam_list(c.document.id)
            originals = {p:p.read_bytes() for p in root.iterdir()}
            names = dock.findChild(QLabel,"roundedBoardSelection")
            self.assertIn("孔 1 (7, 6)",names.text())
            self.assertIn("孔 2 (90, 50)",names.text())
            for identity in (out,a,b):
                self.assertIn(identity,names.toolTip())
            self.assertEqual({btn.text() for btn in dock.findChildren(QPushButton)},{"计算离线预览"})
            self.fill(dock)
            self.empty(w,dock,depth)
            with (patch.object(c,"preview_rounded_board_holes_then_profile",
                               wraps=c.preview_rounded_board_holes_then_profile) as tool,
                  patch.object(w.canvas,"set_cam_preview",wraps=w.canvas.set_cam_preview) as paint):
                QTest.mouseClick(run,Qt.MouseButton.LeftButton)
                self.ready(w,dock,depth)
                tool.assert_called_once_with(
                    outline_entity_id=out,hole_entity_ids=[a,b],minimum_wall_mm=3,
                    work_origin_mm=[10,5],stock_bounds_mm=STOCK,safety_z_mm=6,
                    profile={"tool_diameter_mm":2,"depth_mm":2.5,"max_stepdown_mm":1},**c.guard())
                painted = paint.call_args.args[0]
                self.assertEqual(painted[:2],[Circle((7,6),1),Circle((90,50),1)])
                self.assertIsInstance(painted[2],Polyline)
                self.assertEqual(sum(v.bulge!=0 for v in painted[2].vertices),4)
            depth.setCurrentIndex(2)
            self.ready(w,dock,depth,"-2.5 mm")
            # Selection ordering doesn't change the set of role IDs.
            c.select_entities([a,out,b])
            self.ready(w,dock,depth,"-2.5 mm")
            for width,height in ((1080,690),(820,460)):
                w.resize(width,height)
                self.wait_for(lambda: w.size().toTuple()==(width,height),"桌面未到预期宽窄尺寸。")
                scroll = dock.findChild(QScrollArea,"camSettingsScroll")
                self.assertEqual(scroll.horizontalScrollBar().maximum(),0)
                self.assertTrue(run.isVisible())
                self.assertGreaterEqual(dock.findChild(QLineEdit,"stock_bounds_mm").width(),140)
                self.assertTrue(dock.widget().rect().contains(run.geometry()))
                self.ready(w,dock,depth,"-2.5 mm")
                self.assertFalse(dock.grab().isNull())
            w.showMinimized()
            self.wait_for(w.isMinimized,"最小化状态未到达。")
            w.showNormal()
            self.wait_for(lambda: not w.isMinimized() and dock.isVisible(),"恢复后加工面板未显示。")
            self.ready(w,dock,depth,"-2.5 mm")
            self.assertEqual(c.get_document(),before[0])
            self.assertEqual({x["id"] for x in c.get_selection(c.document.id)["entities"]},
                             {x["id"] for x in before[1]["entities"]})
            self.assertEqual(c.cam_list(c.document.id),before[2])
            self.assertEqual({p:p.read_bytes() for p in root.iterdir()},originals)
            w.hide()

    def test_edits_rejected_second_hole_and_reopen_clear_the_overlay(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            w, action, (out,a,b,note) = self.fixture(root)
            c = w.commands
            dock,run,depth = self.open(w,action)
            self.fill(dock)
            wall = dock.findChild(QLineEdit,"minimum_wall_mm")
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.ready(w,dock,depth)
            wall.setText("3.25")
            self.empty(w,dock,depth)
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.empty(w,dock,depth)
            self.assertIn("第 1 孔",w._cam_status.text())
            wall.setText("3")
            self.empty(w,dock,depth)
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.ready(w,dock,depth)
            # Real scene selection signal, not reopening a different command.
            w.canvas.items_by_id[note].setSelected(True)
            self.wait_for(lambda: not run.isEnabled(),"第四个图元没有清除有效框选。")
            self.empty(w,dock,depth)
            w.canvas.items_by_id[note].setSelected(False)
            self.wait_for(run.isEnabled,"去掉无关注释后没有恢复计算。")
            c.move_entities([b],[3.25,4],**c.guard())
            self.empty(w,dock,depth)
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.empty(w,dock,depth)
            self.assertIn("第 2 孔",w._cam_status.text())
            self.assertIn("右上圆角",w._cam_status.text())
            self.assertEqual(c.cam_list(c.document.id)["operations"],[])
            c.undo(**c.guard())
            c.select_entities([out,a,b])
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.ready(w,dock,depth)
            dock.close()
            self.empty(w,dock,depth)
            other, run2, depth2 = self.open(w,action)
            self.assertIsNot(dock,other)
            self.empty(w,other,depth2)
            self.fill(other)
            QTest.mouseClick(run2,Qt.MouseButton.LeftButton)
            self.ready(w,other,depth2)
            c.open_project(root/PROJECT,**c.guard())
            self.empty(w,other,depth2)
            self.assertFalse(run2.isEnabled())
            c.select_entities([out,a,b])
            QTest.mouseClick(run2,Qt.MouseButton.LeftButton)
            self.ready(w,other,depth2)
            self.assertTrue(w.close())
            self.empty(w,other,depth2)
            self.assertEqual({p.name for p in root.iterdir()},{DXF,PROJECT})

    def test_reentrant_parameter_or_selection_change_cannot_show_stale_success(self):
        with TemporaryDirectory() as tmp:
            w, action, (out,a,b,note) = self.fixture(Path(tmp).resolve())
            c = w.commands
            dock,run,depth = self.open(w,action)
            self.fill(dock)
            original = c.preview_rounded_board_holes_then_profile
            for change in ("field","selection","dock"):
                def racing(**args):
                    result = original(**args)
                    if change=="field":
                        wall = dock.findChild(QLineEdit,"minimum_wall_mm")
                        wall.setText("5")
                        wall.setText("3")
                    elif change=="selection":
                        c.select_entities([note])
                        c.select_entities([out,a,b])
                    else:
                        dock.close()
                        dock.show()
                    return result

                with self.subTest(change=change),patch.object(c,"preview_rounded_board_holes_then_profile",side_effect=racing):
                    QTest.mouseClick(run,Qt.MouseButton.LeftButton)
                    self.empty(w,dock,depth)
                    self.assertTrue(run.isEnabled())
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.ready(w,dock,depth)
            w.hide()
