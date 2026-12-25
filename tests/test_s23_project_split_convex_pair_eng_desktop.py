"""Show only the dedicated current v19 S23 evidence, from the real Qt machining menu."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton

from engraving import cam, eng_reference_compare, storage
import test_s21_project_split_convex_recipe_pair_plan_desktop as project
import test_s23_project_split_convex_recipe_pair_eng_requirements as core

_DIAGNOSE = core._DIAG
_SOURCE = core._SNAPSHOT
_V19 = "SplitConvexPlan"


class SplitConvexPairEngDiagnosticDesktopTests(unittest.TestCase):
    setUp = project.ProjectSplitConvexPairDesktopTests.setUp
    close_window = project.ProjectSplitConvexPairDesktopTests.close_window
    state = project.ProjectSplitConvexPairDesktopTests.state
    tool = project.ProjectSplitConvexPairDesktopTests.tool
    read_mcp = project.ProjectSplitConvexPairDesktopTests.read_mcp
    fixture = project.ProjectSplitConvexPairDesktopTests.fixture
    builder = project.ProjectSplitConvexPairDesktopTests.builder
    click = project.ProjectSplitConvexPairDesktopTests.click
    widget = project.ProjectSplitConvexPairDesktopTests.widget
    params = project.ProjectSplitConvexPairDesktopTests.params
    setup_pair = project.ProjectSplitConvexPairDesktopTests.setup_pair
    form = project.ProjectSplitConvexPairDesktopTests.form
    load_form = project.ProjectSplitConvexPairDesktopTests.load_form
    pane = project.ProjectSplitConvexPairDesktopTests.pane
    identity = project.ProjectSplitConvexPairDesktopTests.identity
    declared = project.ProjectSplitConvexPairDesktopTests.declared
    temporary = project.ProjectSplitConvexPairDesktopTests.temporary
    tab = project.ProjectSplitConvexPairDesktopTests.tab
    rows = project.ProjectSplitConvexPairDesktopTests.rows
    stage = project.ProjectSplitConvexPairDesktopTests.stage
    entry = project.ProjectSplitConvexPairDesktopTests.entry
    stored = project.ProjectSplitConvexPairDesktopTests.stored
    action = project.ProjectSplitConvexPairDesktopTests.action

    def open(self):
        project.ProjectSplitConvexPairDesktopTests.open(self)
        for key, cls in (("EngInspect", QPushButton), ("EngBack", QPushButton),
                         ("EngReport", QPlainTextEdit), ("EngStatus", QLabel)):
            setattr(self,"p_"+key,self.pane(_V19+key,cls))

    def save_and_reopen(self, far):
        record, _, trace, rim = self.stored(far=far)
        self.dialog.reject()
        path = self.workspace / "离线缺项复核.cad.json"
        with patch("engraving.desktop.QFileDialog.getSaveFileName",return_value=(str(path),"")):
            self.action("另存为")
        self.assertEqual(json.loads(path.read_bytes())["schema_version"],19)
        old_id = self.c.document.id
        with patch("engraving.desktop.QFileDialog.getOpenFileName",return_value=(str(path),"")):
            self.action("打开工程")
        self.assertNotEqual(self.c.document.id,old_id)
        self.open()
        self.tab()
        self.p_Inspect.click()
        self.assertFalse(self.p_EngInspect.isEnabled())
        self.assertFalse(self.p_EngReport.isVisible())
        self.assertEqual(self.p_EngReport.toPlainText(),"")
        return record, trace, rim

    def explicit_current(self, record):
        self.p_Recalculate.click()
        self.assertTrue(self.rows(), self.p_Status.text())
        self.assertTrue(self.p_EngInspect.isEnabled(), self.p_Status.text())
        self.assertFalse(self.p_EngReport.isVisible())
        self.assertEqual(self.p_EngReport.toPlainText(),"")
        current = self.tool(project.core._READ,self.identity(record) | {"limit":1})
        return self.identity(record) | {"review_hash":current["review_hash"]}

    def compare(self, *, far):
        record, _, _ = self.save_and_reopen(far)
        frozen_scope = self.explicit_current(record)
        expected = self.tool(_DIAGNOSE,frozen_scope)
        before, original_rows = self.state(), self.rows()
        view = self.window.canvas.transform()
        self.dialog.resize(825,460)
        self.app.processEvents()
        self.assertTrue(self.dialog.rect().contains(
            self.p_EngInspect.mapTo(self.dialog,self.p_EngInspect.rect().center())))
        with (patch.object(self.c,_DIAGNOSE, wraps=getattr(self.c,_DIAGNOSE)) as report,
              patch.object(storage,"save_project",side_effect=AssertionError("diagnostic must not autosave.")),
              patch.object(eng_reference_compare,"read_reference",side_effect=AssertionError("diagnostic cannot read reference."))):
            self.assertFalse(self.p_EngBack.isVisible())
            QTest.mouseClick(self.p_EngInspect,Qt.MouseButton.LeftButton)
            report.assert_called_once_with(record["id"],record["name"],record["record_hash"],
                                           **self.c.guard(),review_hash=frozen_scope["review_hash"])
            self.assertTrue(self.p_EngReport.isVisible(),self.p_Status.text())
            self.assertTrue(self.p_EngReport.isReadOnly())
            self.assertIn("写出阻断",self.p_EngStatus.text())
            self.assertIn("不能生成 ENG",self.p_EngStatus.text())
            self.assertTrue(self.dialog.rect().contains(self.p_EngBack.mapTo(self.dialog,self.p_EngBack.rect().center())))
            details = self.p_EngReport.toPlainText()
            for value in ("已有：本道独立离线复算","仍缺：目标文件、工艺及控制器证据","道间转接尚未证明",
                          "本次未执行，未读参考",expected["diagnostic_hash"],frozen_scope["review_hash"],
                          "[ENG_ENVELOPE_UNVERIFIED]","[ENG_FEED_AND_SPEED_UNVERIFIED]",
                          "[ENG_JOB_TRANSITIONS_UNVERIFIED]","[ENG_MECHANICAL_SETUP_UNVERIFIED]",
                          "本道虚拟安全 Z","真半周弧","块", "不是格式、运动类别或控制器验收"):
                self.assertIn(value, details)
            for lane in expected["operations"]:
                self.assertIn(lane["operation_id"],details)
                self.assertIn(lane["frame"]["frame_id"],details)
                self.assertIn(lane["tool"]["tool_id"],details)
                self.assertIn(f"虚拟横移 {lane['observed_motion']['virtual_connection_count']}",details)
                self.assertIn(lane["source_blocker"]["code"],details)
            if far:
                self.assertLess(details.index("第 1 道 · 斜凸原 LINE 无岛清料"),details.index("第 2 道 · 沿线"))
            else:
                self.assertLess(details.index("第 1 道 · 沿线"),details.index("第 2 道 · 斜凸原 LINE 无岛清料"))
            self.assertIn("起点限制原边：",details)
            self.assertIn("末点限制原边：",details)
            self.assertIn("带符号真弧",details)
            for row in expected["transitions"]:
                for key in ("outgoing_last_original_action","incoming_first_original_action"):
                    loc = row[key]
                    self.assertIn(loc["frame_id"],details)
                    self.assertIn(str(loc["start_mm"][2]),details)
            self.p_EngBack.click()
            report.assert_called_once()
            self.assertFalse(self.p_EngReport.isVisible())
            self.assertEqual(self.p_EngReport.toPlainText(),"")
            self.assertEqual(self.rows(),original_rows)
            self.assertTrue(self.p_EngInspect.isEnabled())
        self.assertEqual(self.state(),before)
        self.assertEqual(self.window.canvas.transform(),view)

    def test_near_actual_menu_reopen_report_matches_registered_mcp(self):
        self.compare(far=False)

    def test_mirrored_far_compact_dialog_holds_original_lane_and_frame_order(self):
        self.compare(far=True)

    def test_changed_scope_late_second_lane_and_cancel_never_leave_previous_report(self):
        record, trace, _ = self.save_and_reopen(False)
        self.explicit_current(record)
        before = self.state()
        self.p_EngInspect.click()
        self.assertTrue(self.p_EngReport.isVisible())
        self.p_EngBack.click()
        scope = getattr(self.c,_SOURCE)

        def bad_tail(*a, **kw):
            frozen, summary, handoff = scope(*a,**kw)
            paths, batches = frozen
            last = paths[1]
            newer = replace(last.steps[-1], entity_id=trace["recipe"]["entity_ids"][0])
            return ((paths[0], replace(last,steps=last.steps[:-1]+(newer,))),batches), summary,handoff

        with patch.object(self.c,_SOURCE,side_effect=bad_tail):
            self.p_EngInspect.click()
        self.assertIn("INVALID_TOOLPATH",self.p_Status.text())
        self.assertIn("未显示任何写出缺项",self.p_Status.text())
        self.assertEqual(self.rows(),[])
        self.assertEqual(self.p_EngReport.toPlainText(),"")
        self.assertFalse(self.p_EngReport.isVisible())
        self.assertFalse(self.p_EngInspect.isEnabled())

        self.explicit_current(record)
        diagnostic = getattr(self.c,_DIAGNOSE)

        def old_return(*a,**kw):
            result = diagnostic(*a,**kw)
            changed = deepcopy(result)
            changed["operations"][1]["frame"]["frame_id"] = "wrong-frame"
            changed["diagnostic_hash"] = cam.canonical_digest({key:value for key,value in changed.items()
                                                               if key!="diagnostic_hash"})
            return changed

        with patch.object(self.c,_DIAGNOSE,side_effect=old_return):
            self.p_EngInspect.click()
        self.assertEqual(self.p_EngReport.toPlainText(),"")
        self.assertIn("PREVIEW_MISMATCH",self.p_Status.text())
        self.assertFalse(self.p_EngInspect.isEnabled())
        self.explicit_current(record)

        def leave_and_return(*a,**kw):
            result = diagnostic(*a,**kw)
            self.w_Tabs.setCurrentIndex(0)
            self.w_Tabs.setCurrentIndex(self.tab_index)
            return result

        with patch.object(self.c,_DIAGNOSE,side_effect=leave_and_return):
            self.p_EngInspect.click()
        self.assertEqual(self.p_EngReport.toPlainText(),"")
        self.assertFalse(self.p_EngReport.isVisible())
        self.assertFalse(self.p_EngInspect.isEnabled())
        self.assertEqual(self.state(),before)

    def test_input_selection_aba_minimize_and_legacy_view_cannot_reuse_v19_diagnostic(self):
        record, _, rim = self.save_and_reopen(True)
        scope = self.explicit_current(record)
        actual = getattr(self.c,_DIAGNOSE)

        def revert_input(*a,**kw):
            result = actual(*a,**kw)
            old = self.w_Input.toPlainText()
            self.w_Input.setPlainText("另一次输入")
            self.w_Input.setPlainText(old)
            return result

        with patch.object(self.c,_DIAGNOSE,side_effect=revert_input):
            self.p_EngInspect.click()
        self.assertFalse(self.p_EngReport.isVisible())
        self.assertEqual(self.p_EngReport.toPlainText(),"")
        self.assertFalse(self.p_EngInspect.isEnabled())
        self.p_Inspect.click()
        self.explicit_current(record)
        self.p_EngInspect.click()
        self.assertIn(scope["review_hash"],self.p_EngReport.toPlainText())
        self.dialog.showMinimized()
        self.app.processEvents()
        self.dialog.showNormal()
        self.app.processEvents()
        self.assertFalse(self.p_EngReport.isVisible())
        self.assertEqual(self.p_EngReport.toPlainText(),"")
        self.p_Inspect.click()
        self.explicit_current(record)
        self.p_EngInspect.click()
        self.assertTrue(self.p_EngReport.isVisible())
        previous = self.c.document.selection
        self.c.select_entities([rim["edges"][0]["entity_id"]])
        self.c.select_entities(list(previous))
        self.assertFalse(self.p_EngReport.isVisible())
        self.assertEqual(self.p_EngReport.toPlainText(),"")
        self.assertFalse(self.p_Inspect.isEnabled())

        self.dialog.reject()
        self.open()
        self.w_Tabs.setCurrentIndex(6)
        old = self.pane("PlanInspect")
        old.click()
        self.assertFalse(self.pane("PlanRecalculate").isEnabled())
        self.assertFalse(self.p_EngInspect.isEnabled())
        self.assertIn("没有已核两道",self.pane("PlanReport",QPlainTextEdit).toPlainText())
        self.assertFalse(self.p_EngReport.isVisible())
        self.assertFalse(self.w_EngInspect.isEnabled())
        self.tab()
        target = rim["edges"][-1]["entity_id"]
        self.c.set_contour_roles([{"entity_id":target,"role":"ignore"}], **self.c.guard())
        self.dialog.reject()
        self.open()
        self.tab()
        self.p_Inspect.click()
        self.assertIn("PROJECT_RECIPE_SOURCE_ROLE_CHANGED", self.p_Report.toPlainText())
        self.assertFalse(self.p_Recalculate.isEnabled())
        self.assertFalse(self.p_EngInspect.isEnabled())
        self.assertEqual(self.p_EngReport.toPlainText(),"")


if __name__ == "__main__":
    unittest.main()
