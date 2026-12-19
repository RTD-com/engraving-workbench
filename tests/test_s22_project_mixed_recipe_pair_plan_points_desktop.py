"""Actual Qt S22 mixed points tab, using one frozen S21 recompute and the registered oracle."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QComboBox, QPlainTextEdit, QPushButton, QTabWidget, QTableWidget

from engraving import cam, storage
import test_engraving_recipe_pair_desktop as desktop
import test_s21_project_mixed_recipe_pair_plan as archive
import test_s22_project_mixed_recipe_pair_plan_points as core

_PLAN = "engravingRecipePairMixedPlan"
_PREFIX = _PLAN + "Probe"
_SNAPSHOT = "_project_mixed_recipe_pair_plan_snapshot"
_PROBE = "_probe_project_mixed_recipe_pair_snapshot"


class MixedPairPointDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    state = core.ProjectMixedPairPointTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp
    stored = core.ProjectMixedPairPointTests.stored
    prepare = core.ProjectMixedPairPointTests.prepare
    identity = core.ProjectMixedPairPointTests.identity
    query = core.ProjectMixedPairPointTests.query
    source_cuts = core.ProjectMixedPairPointTests.source_cuts

    def tool(self, name, args):
        if name in ("import_dxf","save_project_as","open_project"):
            return getattr(self.c,name)(**(args | {"path":self.workspace / args["path"]}))
        if name == archive._CONFIRM:
            return self.c.confirm_project_mixed_recipe_pair_plan(**args)
        return self.read_mcp(args,tool=name)

    def open(self):
        desktop.EngravingRecipePairDesktopTests.open(self)
        self.w_Tabs.setCurrentIndex(next(i for i in range(self.w_Tabs.count())
                                         if self.w_Tabs.tabText(i)=="混合双岛已核方案"))
        for prefix, group, widgets in (
            (_PLAN,"s",(("Inspect",QPushButton),("Recalculate",QPushButton),("Report",QPlainTextEdit),
                        ("Back",QPushButton),("ResultTabs",QTabWidget))),
            (_PREFIX,"p",(("Source1",QLabel),("Source2",QLabel),("Review",QLabel),("Status",QLabel),
                          ("Input1",QPlainTextEdit),("Input2",QPlainTextEdit),("Detail",QPlainTextEdit),
                          ("Inspect",QPushButton),("Lane",QComboBox),("Frame",QComboBox),("Table",QTableWidget))),
        ):
            for name, kind in widgets:
                item=self.dialog.findChild(kind,prefix+name)
                self.assertIsNotNone(item,name)
                setattr(self,group+"_"+name,item)
        self.app.processEvents()

    def samples(self, paths, review, *, far, protected_box):
        region=int(not far)
        trace=1-region
        good={step.arc.sweep:step for step in paths[trace].steps if step.arc and step.path_ref[0]==0}
        scan=review["operations"][region]["mixed_island_pair_witnesses"]["layers"][0]
        x,y=paths[region].frame.origin
        island=[sum(p[0] for p in protected_box)/len(protected_box)-x,
                sum(p[1] for p in protected_box)/len(protected_box)-y]
        points=[None,None]
        points[region]=[*(core.at_fraction(paths[region].steps[index]) for index in scan["cut_action_indices"]),island]
        points[trace]=[core.arc_middle(good[53.]),core.arc_middle(good[-180.]),core.at_fraction(good[-180.])]
        return points

    def rows(self):
        return [self.p_Table.item(i,0).data(Qt.ItemDataRole.UserRole) for i in range(self.p_Table.rowCount())]

    def fill(self, points):
        for i,editor in enumerate((self.p_Input1,self.p_Input2)):
            sep="," if i==0 else "，"
            editor.setPlainText("\n".join(f"{x}{sep}{y}" for x,y in points[i]))

    def pane(self):
        self.s_Inspect.click()
        self.s_Recalculate.click()
        self.assertTrue(self.s_ResultTabs.isVisible())
        self.s_ResultTabs.setCurrentIndex(1)
        self.app.processEvents()

    def test_true_near_and_mirrored_r12_frames_and_signed_actions_match_mcp(self):
        for far in (False,True):
            with self.subTest(far=far):
                if self.c.document.project_path is not None:
                    # The ordinary import below still uses this same Qt Commands/document service.
                    self.assertFalse(self.c.document.dirty)
                record,rings,_,refs,review=self.stored(far=far)
                points=self.samples(self.source_cuts(refs),review,far=far,protected_box=rings[1])
                target=self.tool(core._TOOL,self.query(refs,review,points))
                before=self.state()
                self.open()
                self.assertFalse(self.s_ResultTabs.isVisible())
                self.assertFalse(self.p_Inspect.isEnabled())
                with (patch.object(self.c,_SNAPSHOT,wraps=getattr(self.c,_SNAPSHOT)) as rebuild,
                      patch.object(self.c,_PROBE,wraps=getattr(self.c,_PROBE)) as evaluate,
                      patch.object(storage,"save_project") as write):
                    self.s_Inspect.click()
                    rebuild.assert_not_called()
                    self.s_Recalculate.click()
                    rebuild.assert_called_once()
                    self.assertEqual(self.s_ResultTabs.tabText(0),"分层动作")
                    self.assertEqual(self.s_ResultTabs.tabText(1),"两道样点")
                    self.s_ResultTabs.setCurrentIndex(1)
                    self.assertIn(refs["review_hash"],self.p_Review.text())
                    self.assertEqual(self.p_Input1.toPlainText(),"")
                    self.assertEqual(self.p_Input2.toPlainText(),"")
                    self.assertFalse(self.p_Inspect.isEnabled())
                    for i, label in enumerate((self.p_Source1,self.p_Source2)):
                        frame=review["operations"][i]["frame"]
                        self.assertIn(frame["frame_id"],label.text())
                        self.assertIn(f"第 {i+1} 道",label.text())
                        self.assertTrue(all(str(value) in label.text() for value in frame["origin_drawing_xy_mm"]))
                    self.p_Input1.setPlainText(f"{points[0][0][0]},{points[0][0][1]}")
                    self.assertFalse(self.p_Inspect.isEnabled())
                    self.fill(points)
                    QTest.keyClick(self.p_Input2,Qt.Key.Key_Return)
                    self.assertTrue(self.dialog.isVisible())
                    evaluate.assert_not_called()
                    self.p_Inspect.click()
                    evaluate.assert_called_once()
                    rebuild.assert_called_once()
                    frozen,queries,digest=evaluate.call_args.args
                    self.assertEqual(digest,refs["review_hash"])
                    self.assertEqual(frozen[1]["review_hash"],digest)
                    self.assertEqual([q["points_work_xy_mm"] for q in queries],
                                     [tuple(map(tuple,lane)) for lane in points])
                    self.assertEqual(self.p_Lane.currentIndex(),-1)
                    self.assertEqual(self.rows(),[])
                    for i,lane in enumerate(target["lanes"]):
                        self.p_Lane.setCurrentIndex(i)
                        self.assertEqual(self.p_Frame.currentIndex(),-1)
                        self.assertEqual(self.rows(),[])
                        self.p_Frame.setCurrentIndex(0)
                        self.assertEqual(self.rows(),lane["frames"][0]["samples"])
                        self.p_Frame.setCurrentIndex(self.p_Frame.count()-1)
                        self.assertEqual(self.rows(),lane["frames"][-1]["samples"])
                        self.p_Table.selectRow(1)
                        sample=lane["frames"][-1]["samples"][1]
                        lower=next(row for row in lane["cut_actions"] if row["index"]==sample["last_lowering_action_index"])
                        detail=self.p_Detail.toPlainText()
                        self.assertIn(lower["entity_id"],detail)
                        self.assertIn(f"零基偏移 {lower['index']}",detail)
                        self.assertIn("工件 XYZ",detail)
                        if lane["kind"]=="on_line":
                            self.assertIn("真弧圆心",detail)
                            self.assertIn("有向扫角 -180°",detail)
                            self.p_Table.selectRow(0)
                            self.assertIn("有向扫角 +53°",self.p_Detail.toPlainText())
                        self.p_Table.selectRow(len(self.rows())-1)
                        self.assertIn("不是实物未切的证明",self.p_Detail.toPlainText())
                    self.s_ResultTabs.setCurrentIndex(0)
                    self.s_ResultTabs.setCurrentIndex(1)
                    self.assertEqual(self.p_Input1.toPlainText(),"")
                    self.assertEqual(self.p_Input2.toPlainText(),"")
                    self.assertEqual(self.rows(),[])
                    evaluate.assert_called_once()
                    write.assert_not_called()
                self.assertEqual(self.state(),before)
                self.dialog.reject()

    def test_bad_second_lane_late_return_input_and_selection_aba_never_leave_rows(self):
        record,rings,_,refs,review=self.stored(far=True)
        points=self.samples(self.source_cuts(refs),review,far=True,protected_box=rings[1])
        before=self.state()
        self.open()
        self.pane()
        real=getattr(self.c,_PROBE)
        self.fill(points)

        def bad_lane(*args,**kwargs):
            answer=deepcopy(real(*args,**kwargs))
            answer["lanes"][1]["frame"]=answer["lanes"][0]["frame"]
            answer["probe_hash"]=cam.canonical_digest({k:v for k,v in answer.items() if k!="probe_hash"})
            return answer

        with patch.object(self.c,_PROBE,side_effect=bad_lane):
            self.p_Inspect.click()
        self.assertIn("PREVIEW_MISMATCH",self.p_Status.text())
        self.assertFalse(self.p_Lane.isEnabled())
        self.assertFalse(self.p_Frame.isEnabled())
        self.assertEqual(self.rows(),[])
        self.assertEqual(self.p_Detail.toPlainText(),"")

        # A forged action number in the second lane must be refused even when
        # its frame, hard-wired input and recalculated response digest agree.
        def bad_audit(*args,**kwargs):
            answer=deepcopy(real(*args,**kwargs))
            answer["lanes"][1]["frames"][-1]["samples"][0]["last_lowering_action_index"]=32_001
            answer["probe_hash"]=cam.canonical_digest({k:v for k,v in answer.items() if k!="probe_hash"})
            return answer

        with patch.object(self.c,_PROBE,side_effect=bad_audit):
            self.p_Inspect.click()
        self.assertIn("PREVIEW_MISMATCH",self.p_Status.text())
        self.assertFalse(self.p_Lane.isEnabled())
        self.assertEqual(self.rows(),[])

        stock=review["operations"][1]["stock"]["bounds_work_mm"]
        self.p_Input2.setPlainText(f"{stock[2]+1},{stock[3]+1}")
        self.p_Inspect.click()
        self.assertIn("PLANAR_PROBE_OUTSIDE_STOCK",self.p_Status.text())
        self.assertIn("第 2 道",self.p_Status.text())
        self.assertFalse(self.p_Lane.isEnabled())
        self.assertEqual(self.rows(),[])
        self.fill(points)

        def input_aba(*args,**kwargs):
            answer=real(*args,**kwargs)
            text=self.p_Input2.toPlainText()
            self.p_Input2.setPlainText("0,0")
            self.p_Input2.setPlainText(text)
            return answer

        with patch.object(self.c,_PROBE,side_effect=input_aba):
            self.p_Inspect.click()
        self.assertFalse(self.p_Lane.isEnabled())
        self.assertEqual(self.rows(),[])

        def leave_and_return(*args,**kwargs):
            answer=real(*args,**kwargs)
            self.s_ResultTabs.setCurrentIndex(0)
            self.s_ResultTabs.setCurrentIndex(1)
            return answer

        with patch.object(self.c,_PROBE,side_effect=leave_and_return):
            self.p_Inspect.click()
        self.assertEqual(self.p_Input1.toPlainText(),"")
        self.assertEqual(self.p_Input2.toPlainText(),"")
        self.assertFalse(self.p_Inspect.isEnabled())
        self.assertEqual(self.rows(),[])
        self.assertEqual(self.state(),before)

        self.fill(points)
        self.p_Inspect.click()
        self.p_Lane.setCurrentIndex(0)
        self.p_Frame.setCurrentIndex(1)
        self.assertTrue(self.rows())
        self.dialog.showMinimized()
        self.app.processEvents()
        self.dialog.showNormal()
        self.app.processEvents()
        self.assertFalse(self.p_Inspect.isEnabled())
        self.assertFalse(self.s_ResultTabs.isVisible())
        self.assertFalse(self.s_Recalculate.isEnabled())
        self.assertTrue(self.s_Inspect.isEnabled())
        self.assertEqual(self.rows(),[])
        self.assertEqual(self.state(),before)

        self.pane()
        self.fill(points)
        original_selection=self.c.document.selection
        original_entity=record["islands"][0]["entity_id"]

        def selection_aba(*args,**kwargs):
            answer=real(*args,**kwargs)
            self.c.select_entities([original_entity])
            self.c.select_entities(list(original_selection))
            self.app.processEvents()
            return answer

        with patch.object(self.c,_PROBE,side_effect=selection_aba):
            self.p_Inspect.click()
        self.assertFalse(self.p_Lane.isEnabled())
        self.assertFalse(self.s_ResultTabs.isVisible())
        self.assertFalse(self.p_Inspect.isEnabled())
        self.assertEqual(self.rows(),[])
        after=self.state()
        self.assertEqual((after[0],after[1],after[3:]),(before[0],before[1],before[3:]))
        self.assertGreater(after[2],before[2])


if __name__=="__main__":
    unittest.main()
