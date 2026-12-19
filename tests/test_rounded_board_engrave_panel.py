"""Real menu, two stage/level selectors, and canvas overlays for a synthetic R12 board."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QElapsedTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPushButton, QScrollArea

from engraving.desktop import WorkbenchWindow
from engraving.rounded_board_panel import DOCK_NAME, ENGRAVE_DOCK_NAME, ENGRAVE_MENU_TITLE, MENU_TITLE
from test_rounded_board_engrave import DXF, HOLE, MARK, PROJECT, TOOL
from test_rounded_board_preview import PROFILE, STOCK, write_r12


class RoundedBoardEngravePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_for(self, predicate, message, timeout=3000):
        elapsed = QElapsedTimer()
        elapsed.start()
        while not predicate():
            if elapsed.elapsed() > timeout:
                self.fail(message)
            QTest.qWait(10)

    def fixture(self, root, mark=MARK, *, reverse=False):
        write_r12(root/DXF, right_hole=HOLE, mark=mark, reverse=reverse)
        w = WorkbenchWindow(root)
        self.addCleanup(w.deleteLater)
        w.resize(1090, 700)
        w.show()
        c = w.commands
        w.load_dxf(root/DXF, c.guard(), source_unit="mm")
        c.save_project_as(root/PROJECT, **c.guard())
        roles = {e.layer:e.id for e in c.document.drawing.entities}
        ids = tuple(roles[k] for k in ("BODY","LEFT","RIGHT","MARK","NOTES"))
        out,a,b,line,_ = ids
        c.select_entities([line,b,out,a])
        cam = next(act.menu() for act in w.menuBar().actions() if act.text()=="加工")
        actions = {act.text():act for act in cam.actions()}
        return w, actions, ids

    def open(self, w, action):
        action.trigger()
        self.wait_for(lambda: w._cam_dock.objectName()==ENGRAVE_DOCK_NAME and w._cam_dock.isVisible(),
                      "加工菜单未打开真圆角双孔板刻线预览。")
        dock = w._cam_dock
        return (dock, dock.findChild(QPushButton,"roundedBoardEngraveCalculate"),
                dock.findChild(QComboBox,"roundedBoardEngraveStage"),
                dock.findChild(QComboBox,"roundedBoardEngraveDepth"))

    @staticmethod
    def fill(dock):
        dock.findChild(QLineEdit,"work_origin_mm").setText("10，5")
        dock.findChild(QLineEdit,"stock_bounds_mm").setText(", ".join(map(str,STOCK)))

    @staticmethod
    def proof(dock):
        return dock.findChild(QLabel,"roundedBoardEngraveClearance")

    def assert_empty(self, w, dock, stage, depth):
        self.assertFalse(stage.isEnabled() or depth.isEnabled())
        self.assertEqual((stage.currentIndex(), depth.count()),(-1,0))
        self.assertFalse(self.proof(dock).text())
        self.assertTrue(self.proof(dock).isHidden())
        self.assertFalse(w.canvas._cam_paths or w.canvas._cam_travel)
        self.assertIsNone(w._cam_stamp)

    def assert_mark(self, w, mark, returns_to_start=False):
        path, = w.canvas._cam_paths
        self.assertEqual(path.elementCount(),2)
        self.assertEqual([(path.elementAt(i).x,-path.elementAt(i).y) for i in range(2)],list(mark))
        if returns_to_start:
            travel, = w.canvas._cam_travel
            self.assertEqual([(travel.elementAt(i).x,-travel.elementAt(i).y) for i in range(2)],
                             list(reversed(mark)))
        else:
            self.assertFalse(w.canvas._cam_travel)

    def assert_stage(self, w, stage, depth, index, depth_labels, selected):
        self.assertTrue(stage.isEnabled() and depth.isEnabled())
        self.assertEqual(stage.currentIndex(),index)
        self.assertEqual([depth.itemText(i) for i in range(depth.count())],depth_labels)
        self.assertEqual(depth.currentText(),selected)
        self.assertIn(selected,w._cam_status.text())
        self.assertIn("未上机验证",w._cam_status.text())
        if index == 0:
            self.assert_mark(w,MARK,returns_to_start=depth.currentIndex()>0)
        else:
            paths = w.canvas._cam_paths
            self.assertEqual(len(paths),3)
            self.assertEqual([p.boundingRect().getRect() for p in paths[:2]],
                             [(6,-7,2,2),(49,-37,2,2)])
            edge = paths[2]
            self.assertEqual(edge.boundingRect().getRect(),(-1,-61,102,62))
            self.assertEqual(sum(edge.elementAt(i).isCurveTo() for i in range(edge.elementCount())),4)
            self.assertTrue(w.canvas._cam_travel)
            if depth.currentIndex()==0:
                initial = w.canvas._cam_travel[0].elementAt(0)
                self.assertEqual((initial.x,-initial.y),(8,6))
            for transfer in w.canvas._cam_travel:
                for i in range(transfer.elementCount()):
                    point = transfer.elementAt(i)
                    self.assertNotIn((point.x,-point.y),MARK)

    def test_rounded_mark_menu_switches_and_retains_independent_depths_at_two_sizes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            w,actions,(out,a,b,line,_) = self.fixture(root)
            c = w.commands
            dock,run,stage,depth = self.open(w,actions[ENGRAVE_MENU_TITLE])
            self.assert_empty(w,dock,stage,depth)
            self.assertEqual({bt.text() for bt in dock.findChildren(QPushButton)},{"计算离线预览"})
            labels = dock.findChild(QLabel,"roundedBoardEngraveSelection")
            self.assertIn("孔 1 (7, 6)",labels.text())
            self.assertIn("孔 2 (50, 36)",labels.text())
            self.assertIn("刻线",labels.text())
            for identity in (out,a,b,line):
                self.assertIn(identity,labels.toolTip())
            self.fill(dock)
            dock.findChild(QLineEdit,"engraving_max_stepdown_mm").setText("0.25")
            before = c.get_document(),c.cam_list(c.document.id),{p:p.read_bytes() for p in root.iterdir()}
            with patch.object(c,TOOL,wraps=getattr(c,TOOL)) as tool:
                QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            tool.assert_called_once_with(
                engraving_entity_id=line, outline_entity_id=out, hole_entity_ids=[a,b],
                minimum_wall_mm=3, minimum_mark_clearance_mm=3, work_origin_mm=[10,5],
                stock_bounds_mm=STOCK, safety_z_mm=6, profile=PROFILE,
                engraving={"tool_diameter_mm":2,"depth_mm":0.5,"max_stepdown_mm":0.25}, **c.guard())
            self.assertEqual([stage.itemText(i) for i in range(stage.count())],["浅刻线","两孔与外形"])
            displayed = self.proof(dock).text()
            for frame in ("图纸","工件"):
                self.assertIn(f"{frame}净壁下界：孔 1 ≥3",displayed)
                self.assertIn(f"{frame}刻线净距下界：到外壁 ≥29，到孔 1 ≥30.241，到孔 2 ≥3 mm",displayed)
            fine = ["-0.25 mm","-0.5 mm"]
            profile = ["-1 mm","-2 mm","-2.5 mm"]
            self.assert_stage(w,stage,depth,0,fine,"-0.25 mm")
            depth.setCurrentIndex(1)
            stage.setCurrentIndex(1)
            self.assert_stage(w,stage,depth,1,profile,"-1 mm")
            depth.setCurrentIndex(2)
            # Cycle twice: indices belong to stages, not to the one reused depth box.
            for _ in range(2):
                stage.setCurrentIndex(0)
                self.assert_stage(w,stage,depth,0,fine,"-0.5 mm")
                stage.setCurrentIndex(1)
                self.assert_stage(w,stage,depth,1,profile,"-2.5 mm")
            c.select_entities([out,a,line,b])
            for width,height in ((1090,700),(820,460)):
                w.resize(width,height)
                self.wait_for(lambda: w.size().toTuple()==(width,height),"桌面未达到预期尺寸。")
                scroll = dock.findChild(QScrollArea,"camSettingsScroll")
                self.assertEqual(scroll.horizontalScrollBar().maximum(),0)
                for control in (run,stage,depth):
                    self.assertTrue(control.isVisible())
                    self.assertTrue(dock.widget().rect().contains(control.geometry()))
                self.assertFalse(dock.grab().isNull())
            w.showMinimized()
            self.wait_for(w.isMinimized,"窗口未最小化。")
            w.showNormal()
            self.wait_for(lambda: not w.isMinimized() and dock.isVisible(),"窗口恢复后无加工面板。")
            self.assert_stage(w,stage,depth,1,profile,"-2.5 mm")
            self.assertEqual((c.get_document(),c.cam_list(c.document.id),{p:p.read_bytes() for p in root.iterdir()}),before)
            c.select_entities([out,a,b])
            actions[MENU_TITLE].trigger()
            self.assertEqual(w._cam_dock.objectName(),DOCK_NAME)
            self.assertTrue(w._cam_dock.findChild(QPushButton,"roundedBoardCalculate").isEnabled())
            w.hide()

    def test_rounded_mark_rejects_unsafe_midspan_and_drops_preview_on_edits_hide_or_reopen(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            w,actions,(out,a,b,line,note) = self.fixture(root)
            c = w.commands
            dock,run,stage,depth = self.open(w,actions[ENGRAVE_MENU_TITLE])
            self.fill(dock)
            copies = {p:p.read_bytes() for p in root.iterdir()}
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.assert_stage(w,stage,depth,0,["-0.5 mm"],"-0.5 mm")
            for bad in ([out,a,b],[out,a,b,note,line],[out,a,line,note]):
                c.select_entities(bad)
                self.assert_empty(w,dock,stage,depth)
                self.assertFalse(run.isEnabled())
            c.select_entities([out,a,b,line])
            c.update_layer("MARK",off=True,**c.guard())
            self.assert_empty(w,dock,stage,depth)
            self.assertFalse(run.isEnabled())
            c.undo(**c.guard())
            c.select_entities([out,a,b,line])
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.assert_stage(w,stage,depth,0,["-0.5 mm"],"-0.5 mm")
            c.move_entities([b],[0,-0.25],**c.guard())
            self.assert_empty(w,dock,stage,depth)
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.assert_empty(w,dock,stage,depth)
            self.assertIn("第 2 孔",w._cam_status.text())
            self.assertIn("2.75",w._cam_status.text())
            c.undo(**c.guard())
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.assert_stage(w,stage,depth,0,["-0.5 mm"],"-0.5 mm")
            clearance = dock.findChild(QLineEdit,"minimum_mark_clearance_mm")
            clearance.setText("3.01")
            self.assert_empty(w,dock,stage,depth)
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.assert_empty(w,dock,stage,depth)
            clearance.setText("3")
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            dock.close()
            self.assert_empty(w,dock,stage,depth)
            replacement,run2,stage2,depth2 = self.open(w,actions[ENGRAVE_MENU_TITLE])
            self.assertIsNot(replacement,dock)
            self.assert_empty(w,replacement,stage2,depth2)
            self.fill(replacement)
            QTest.mouseClick(run2,Qt.MouseButton.LeftButton)
            c.open_project(root/PROJECT,**c.guard())
            self.assert_empty(w,replacement,stage2,depth2)
            self.assertFalse(run2.isEnabled())
            c.select_entities([out,a,b,line])
            QTest.mouseClick(run2,Qt.MouseButton.LeftButton)
            self.assert_stage(w,stage2,depth2,0,["-0.5 mm"],"-0.5 mm")
            self.assertTrue(w.close())
            self.assert_empty(w,replacement,stage2,depth2)
            self.assertEqual(c.cam_list(c.document.id)["operations"],[])
            self.assertEqual({p:p.read_bytes() for p in root.iterdir()},copies)

    def test_rounded_mark_reentrance_and_wrong_stage_order_cannot_resurrect_old_result(self):
        with TemporaryDirectory() as tmp:
            mark = ((30,28),(70,30))
            w,actions,(out,a,b,line,note) = self.fixture(Path(tmp).resolve(),mark,reverse=True)
            c = w.commands
            dock,run,stage,depth = self.open(w,actions[ENGRAVE_MENU_TITLE])
            self.fill(dock)
            original = getattr(c,TOOL)
            for race in ("field","selection","dock","misordered"):
                def change(**args):
                    result = original(**args)
                    if race=="field":
                        field = dock.findChild(QLineEdit,"engraving_depth_mm")
                        field.setText("1")
                        field.setText("0.5")
                    elif race=="selection":
                        c.select_entities([note])
                        c.select_entities([out,a,b,line])
                    elif race=="dock":
                        dock.close()
                        dock.show()
                    else:
                        result["stages"].reverse()
                    return result

                with self.subTest(race=race),patch.object(c,TOOL,side_effect=change):
                    QTest.mouseClick(run,Qt.MouseButton.LeftButton)
                    self.assert_empty(w,dock,stage,depth)
                    self.assertTrue(run.isEnabled())
            QTest.mouseClick(run,Qt.MouseButton.LeftButton)
            self.assertTrue(depth.isEnabled() and stage.isEnabled())
            self.assert_mark(w,mark)
            w.hide()
