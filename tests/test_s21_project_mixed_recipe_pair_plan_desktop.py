"""Actual Qt entry: no-JSON R12 → explicit mixed-plan confirmation → ordinary reopen."""

import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QComboBox, QLineEdit, QPlainTextEdit, QPushButton, QTableWidget

from engraving import storage
from engraving.engraving_recipe_pair_panel import PAGE_SIZE
import test_engraving_recipe_pair_desktop as desktop
import test_s18_mixed_island_pair_builder as forms
import test_s18_r12_mixed_island_pair as mixed
import test_s21_project_mixed_recipe_pair_plan as core

_PREFIX = "engravingRecipePairMixedPlan"
_INSPECT = "inspect_project_mixed_recipe_pair_plan"
_READ = "read_project_mixed_recipe_pair_plan"
_MUTATION = "_confirm_project_mixed_recipe_pair_plan"
_SNAPSHOT = "_project_mixed_recipe_pair_plan_snapshot"


class MixedRecipePairPlanDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    state = forms.MixedIslandPairBuilderTests.state
    builder = forms.MixedIslandPairBuilderTests.builder
    widget = forms.MixedIslandPairBuilderTests.widget
    click = forms.MixedIslandPairBuilderTests.click
    targets = forms.MixedIslandPairBuilderTests.targets
    params = forms.MixedIslandPairBuilderTests.params
    import_drawing = forms.MixedIslandPairBuilderTests.import_drawing
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp

    def tool(self, tool, data):
        if tool == "import_dxf":
            # Ordinary app mutation happens on the Qt thread, not the MCP test worker.
            return self.c.import_dxf(**(data | {"path":self.workspace / data["path"]}))
        return self.read_mcp(data, tool=tool)

    def open(self):
        desktop.EngravingRecipePairDesktopTests.open(self)
        for name, kind in (("Name", QLineEdit), ("Report", QPlainTextEdit), ("Status", QLabel), ("Table", QTableWidget),
                           ("Summary", QPlainTextEdit), ("Detail", QPlainTextEdit), ("OperationInfo", QLabel),
                           ("Operation", QComboBox), *((key, QPushButton) for key in (
                               "Inspect", "StageSave", "StageReplace", "StageRemove", "Confirm", "Cancel",
                               "Recalculate", "Previous", "Next", "Back"))):
            value = self.dialog.findChild(kind, _PREFIX + name)
            self.assertIsNotNone(value, name)
            setattr(self, "p_" + name, value)

    def tab(self):
        self.assertEqual(self.w_Tabs.tabText(6),"工程已核方案")
        i = next(i for i in range(self.w_Tabs.count()) if self.w_Tabs.tabText(i) == "混合双岛已核方案")
        self.w_Tabs.setCurrentIndex(i)
        self.app.processEvents()
        return i

    def build_handoff(self, raw, ids, order, *, far):
        self.builder()
        self.targets(ids, reverse=far, mode=mixed._MODE, islands=order)
        self.params(raw)
        self.click("Prepare")
        self.assertTrue(self.widget("Use").isEnabled())
        self.click("Use")
        self.w_Inspect.click()
        self.assertTrue(self.w_Calculate.isEnabled())
        return json.loads(self.w_Input.toPlainText())

    def rows(self):
        return [self.p_Table.item(i,0).data(Qt.ItemDataRole.UserRole) for i in range(self.p_Table.rowCount())]

    def entry(self):
        return self.tool(_INSPECT,self.c.guard())["plan"]

    def action(self,name):
        next(item for item in self.window.actions() if item.text() == name).trigger()
        self.app.processEvents()

    def identity(self, plan):
        return dict(plan_id=plan["id"], name=plan["name"], record_hash=plan["record_hash"], **self.c.guard())

    def test_actual_no_json_confirmation_save_open_and_same_frozen_mcp_pages(self):
        for far in (False,True):
            with self.subTest(far=far):
                raw, ids, order = self.import_drawing(far=far)
                before = self.state()
                settings = self.build_handoff(raw,ids,order,far=far)
                preview = self.tool(mixed._PAIR,settings | {"limit":PAGE_SIZE})
                self.tab()
                self.assertEqual(self.p_Report.toPlainText(),"")
                self.p_Name.setText("木作原岛复核")
                self.p_Inspect.click()
                self.assertIn("没有已核混合",self.p_Report.toPlainText())
                self.assertFalse(self.p_StageSave.isEnabled(), "a checked handoff is not a trial")
                self.w_Tabs.setCurrentIndex(0)
                self.w_Calculate.click()
                self.assertIn(preview["batch_hash"],self.w_Summary.toPlainText())
                self.assertFalse(self.w_EngInspect.isEnabled())
                self.tab()
                self.p_Inspect.click()
                with (patch.object(self.c,_MUTATION,wraps=getattr(self.c,_MUTATION)) as commit,
                      patch.object(storage,"save_project") as write):
                    self.p_StageSave.click()
                    self.assertIn(preview["batch_hash"],self.p_Status.text())
                    QTest.keyClick(self.p_Name,Qt.Key.Key_Return)
                    commit.assert_not_called()
                    self.assertEqual(self.state(),before)
                    self.p_Cancel.click()
                    self.assertFalse(self.p_Confirm.isEnabled())
                    self.p_StageSave.click()
                    self.p_Confirm.click()
                    commit.assert_called_once()
                    self.assertEqual(commit.call_args.args[:3],("木作原岛复核",settings,preview["batch_hash"]))
                    self.assertTrue(commit.call_args.kwargs["confirmed"])
                    write.assert_not_called()
                self.assertEqual(self.c.document.revision,before[3]+1)
                self.assertEqual(self.c.document.selection,before[1])
                self.assertEqual(self.state()[-1],before[-1])
                self.assertIn("已在工程内存存入方案，未写盘",self.p_Status.text())
                self.assertFalse(self.p_Inspect.isEnabled())
                self.dialog.reject()
                record = self.entry()
                self.action("撤销")
                self.assertIsNone(self.entry())
                self.action("重做")
                self.assertEqual(self.entry(),record)

                path = self.workspace / f"正常另存 混合方案 {far}.cad.json"
                with patch("engraving.desktop.QFileDialog.getSaveFileName",return_value=(str(path),"")):
                    self.action("另存为")
                native = json.loads(path.read_bytes())
                self.assertEqual((native["schema_version"],native["recipe_pair_plan"]),(15,record))
                source_doc = self.c.document.id
                with patch("engraving.desktop.QFileDialog.getOpenFileName",return_value=(str(path),"")):
                    self.action("打开工程")
                self.assertNotEqual(self.c.document.id,source_doc)
                self.open()
                self.w_Input.setPlainText("手填交接应原样保留")
                self.w_Tabs.setCurrentIndex(6)
                self.dialog.findChild(QPushButton,"engravingRecipePairPlanInspect").click()
                self.assertIn("已核槽由混合双岛方案占用",
                              self.dialog.findChild(QPlainTextEdit,"engravingRecipePairPlanReport").toPlainText())
                self.assertFalse(self.dialog.findChild(QPushButton,"engravingRecipePairPlanRecalculate").isEnabled())
                self.tab()
                initial = self.tool(_READ,self.identity(record) | {"limit":PAGE_SIZE})
                digest = initial["review_hash"]
                before = self.state()
                lane = int(not far)
                trace = self.tool(_READ,self.identity(record) | {"operation_index":1-lane,"review_hash":digest,"limit":PAGE_SIZE})
                cut = self.tool(_READ,self.identity(record) | {"operation_index":lane,"review_hash":digest,"limit":PAGE_SIZE})
                later = self.tool(_READ,self.identity(record) | {"operation_index":lane,"review_hash":digest,
                                                                  "limit":PAGE_SIZE,"offset":PAGE_SIZE})
                with (patch.object(self.c,_SNAPSHOT,wraps=getattr(self.c,_SNAPSHOT)) as solve,
                      patch.object(storage,"save_project") as write):
                    self.p_Inspect.click()
                    text = self.p_Report.toPlainText()
                    self.assertIn(record["record_hash"],text)
                    for index,key in enumerate(order,1):
                        self.assertIn(f'原岛 {index}：{"原矩形岛" if key == "Rectangle" else "原正交 L 岛"} "{ids[key]}"',text)
                    self.assertEqual(self.rows(),[])
                    solve.assert_not_called()
                    self.p_Recalculate.click()
                    self.assertEqual(self.rows(),initial["page"]["steps"])
                    self.assertIn(digest,self.p_Summary.toPlainText())
                    self.p_Operation.setCurrentIndex(lane)
                    self.assertEqual(self.rows(),cut["page"]["steps"])
                    self.p_Table.selectRow(0)
                    witness = cut["operations"][lane]["mixed_island_pair_witnesses"]["layers"][0]
                    self.assertIn("道内动作 " + "、".join(str(index+1) for index in witness["cut_action_indices"]),
                                  self.p_Detail.toPlainText())
                    self.assertIn(f"原 L 凹角切段为动作 {witness['concavity_action_index']+1}",self.p_Detail.toPlainText())
                    self.p_Next.click()
                    self.assertEqual(self.rows(),later["page"]["steps"])
                    self.p_Previous.click()
                    self.assertEqual(self.rows(),cut["page"]["steps"])
                    self.p_Operation.setCurrentIndex(1-lane)
                    self.assertEqual(self.rows(),trace["page"]["steps"])
                    self.assertEqual({row["sweep_deg"] for row in self.rows() if row["type"]=="arc"},{-180.,53.})
                    self.p_Back.click()
                    self.assertEqual(self.rows(),[])
                    solve.assert_called_once()
                    write.assert_not_called()
                self.assertEqual(self.w_Input.toPlainText(),"手填交接应原样保留")
                self.assertEqual(self.state(),before)
                self.dialog.reject()

    def test_pending_and_late_aba_cannot_commit_or_show_stale_lanes(self):
        raw,ids,order = self.import_drawing(far=True)
        self.build_handoff(raw,ids,order,far=True)
        self.w_Calculate.click()
        self.tab()
        self.p_Inspect.click()
        self.p_Name.setText("复核混合方案")
        self.p_StageSave.click()
        before = self.state()
        with patch.object(self.c,_MUTATION,wraps=getattr(self.c,_MUTATION)) as commit:
            self.p_Name.setText("另一个名称")
            self.p_Name.setText("复核混合方案")
            self.p_Confirm.clicked.emit()
            commit.assert_not_called()
        self.p_StageSave.click()
        actual = self.c._verified_project_mixed_pair

        def late_hide(*args,**kwargs):
            result = actual(*args,**kwargs)
            self.dialog.hide()
            self.app.processEvents()
            self.dialog.show()
            self.app.processEvents()
            return result

        with patch.object(self.c,"_verified_project_mixed_pair",side_effect=late_hide) as verified:
            self.p_Confirm.click()
            verified.assert_called_once()
        self.assertEqual(self.state(),before)
        self.assertIsNone(self.entry())
        self.assertFalse(self.p_Confirm.isEnabled())
        self.assertEqual(self.rows(),[])

        self.build_handoff(raw,ids,order,far=True)
        self.w_Calculate.click()
        index = self.tab()
        self.p_Inspect.click()
        self.p_Name.setText("明确混合方案")
        self.p_StageSave.click()
        self.p_Confirm.click()
        record = self.entry()
        self.assertIsNotNone(record)
        self.dialog.reject()
        self.open()
        index = self.tab()
        self.p_Inspect.click()
        read = getattr(self.c,_SNAPSHOT)

        def leave_then_return(*args,**kwargs):
            result = read(*args,**kwargs)
            self.w_Tabs.setCurrentIndex(0)
            self.w_Tabs.setCurrentIndex(index)
            return result

        before = self.state()
        with patch.object(self.c,_SNAPSHOT,side_effect=leave_then_return):
            self.p_Recalculate.click()
        self.assertEqual(self.rows(),[])
        self.assertEqual(self.p_Summary.toPlainText(),"")
        self.assertFalse(self.p_Recalculate.isEnabled())
        self.assertEqual(self.state(),before)
        self.p_Inspect.click()
        self.p_Recalculate.click()
        self.assertTrue(self.rows())
        self.dialog.showMinimized()
        self.app.processEvents()
        self.dialog.showNormal()
        self.app.processEvents()
        self.assertEqual(self.rows(),[])
        self.assertFalse(self.p_Recalculate.isEnabled())

        self.c.move_entities([ids["Rectangle"]],(.25,0.),**self.c.guard())
        self.assertFalse(self.p_Inspect.isEnabled())
        self.dialog.reject()
        self.open()
        self.tab()
        self.p_Inspect.click()
        self.assertIn("来源失效",self.p_Report.toPlainText())
        self.assertIn("PROJECT_RECIPE_SOURCE_CHANGED",self.p_Report.toPlainText())
        self.assertIn(ids["Rectangle"],self.p_Report.toPlainText())
        self.assertFalse(self.p_Recalculate.isEnabled())
        self.assertTrue(self.p_StageRemove.isEnabled())
        self.assertEqual(self.rows(),[])
        self.assertEqual(self.entry(),record)

    def test_occupied_other_kind_and_exact_two_click_replace_remove(self):
        raw,ids,order = self.import_drawing()
        ordinary = core.S21MixedRecipePairPlanTests.rect_declaration(raw)
        handoff = self.tool(mixed._PREPARE,ordinary | self.c.guard())["handoff"]
        report = self.tool(mixed._PAIR,handoff | {"limit":1})
        legacy = self.c.confirm_project_recipe_pair_plan("已有单矩形岛",handoff,report["batch_hash"],
                                                        **self.c.guard(),confirmed=True)["plan"]
        self.build_handoff(raw,ids,order,far=False)
        self.w_Calculate.click()
        self.tab()
        self.p_Inspect.click()
        self.p_Name.setText("不会越过已有类型")
        self.assertIn("原单矩形岛方案占用",self.p_Report.toPlainText())
        for action in (self.p_StageSave,self.p_StageReplace,self.p_StageRemove,self.p_Recalculate):
            self.assertFalse(action.isEnabled())
        self.assertEqual(self.c.inspect_project_recipe_pair_plan(**self.c.guard())["plan"],legacy)
        self.dialog.reject()
        self.c.remove_project_recipe_pair_plan(**self.identity(legacy))

        self.build_handoff(raw,ids,order,far=False)
        self.w_Calculate.click()
        self.tab()
        self.p_Inspect.click()
        self.p_Name.setText("原混合方案")
        self.p_StageSave.click()
        self.p_Confirm.click()
        record = self.entry()
        self.dialog.reject()

        self.build_handoff(raw,ids,order,far=False)
        self.w_Calculate.click()
        self.tab()
        self.p_Inspect.click()
        self.p_Name.setText("明确替换混合方案")
        self.assertTrue(self.p_StageReplace.isEnabled())
        self.p_StageReplace.click()
        self.assertEqual(self.entry(),record)
        with patch.object(self.c,_MUTATION,wraps=getattr(self.c,_MUTATION)) as confirm:
            self.p_Confirm.click()
            self.assertEqual(confirm.call_args.kwargs["expected_plan_id"],record["id"])
            self.assertEqual(confirm.call_args.kwargs["expected_record_hash"],record["record_hash"])
        replaced = self.entry()
        self.assertEqual(replaced["id"],record["id"])
        self.assertNotEqual(replaced["record_hash"],record["record_hash"])
        self.dialog.reject()
        self.open()
        self.tab()
        self.p_Inspect.click()
        self.p_StageRemove.click()
        actual = self.c._require_project_mixed_pair

        def hide_after_bind(*args,**kwargs):
            result = actual(*args,**kwargs)
            self.dialog.hide()
            self.dialog.show()
            self.app.processEvents()
            return result

        with patch.object(self.c,"_require_project_mixed_pair",side_effect=hide_after_bind):
            self.p_Confirm.click()
        self.assertEqual(self.entry(),replaced)
        self.assertFalse(self.p_Confirm.isEnabled())
        self.p_Inspect.click()
        self.p_StageRemove.click()
        before = self.state()
        with (patch.object(self.c,"_remove_project_mixed_recipe_pair_plan",
                           wraps=self.c._remove_project_mixed_recipe_pair_plan) as remove,
              patch.object(storage,"save_project") as write):
            self.p_Confirm.click()
            self.assertEqual(remove.call_args.args,(replaced["id"],replaced["name"],replaced["record_hash"]))
            write.assert_not_called()
        self.assertIsNone(self.entry())
        self.assertEqual(self.state()[-1],before[-1])


if __name__ == "__main__":
    unittest.main()
