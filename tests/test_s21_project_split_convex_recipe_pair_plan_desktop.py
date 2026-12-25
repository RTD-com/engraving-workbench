"""Real Qt v19 workflow, paired typed history-free recompute, and current ownership."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTableWidget

from engraving import storage
from engraving.engraving_recipe_pair_panel import PAGE_SIZE
import test_s18_r12_split_convex_pair_desktop as desktop
import test_s21_project_recipe_pair_plan as legacy
import test_s21_project_split_convex_recipe_pair_plan as core

_PREFIX = "SplitConvexPlan"
_SNAPSHOT = "_project_split_convex_recipe_pair_plan_snapshot"
_PAGE = "_page_project_split_convex_recipe_pair_plan"
_CONFIRM = "_confirm_project_split_convex_recipe_pair_plan"
_REMOVE = "_remove_project_split_convex_recipe_pair_plan"


class ProjectSplitConvexPairDesktopTests(unittest.TestCase):
    setUp = desktop.R12SplitConvexPairDesktopTests.setUp
    close_window = desktop.R12SplitConvexPairDesktopTests.close_window
    state = desktop.R12SplitConvexPairDesktopTests.state
    tool = desktop.R12SplitConvexPairDesktopTests.tool
    read_mcp = desktop.R12SplitConvexPairDesktopTests.read_mcp
    fixture = desktop.R12SplitConvexPairDesktopTests.fixture
    builder = desktop.R12SplitConvexPairDesktopTests.builder
    click = desktop.R12SplitConvexPairDesktopTests.click
    widget = desktop.R12SplitConvexPairDesktopTests.widget
    params = desktop.R12SplitConvexPairDesktopTests.params
    setup_pair = desktop.R12SplitConvexPairDesktopTests.setup_pair
    form = desktop.R12SplitConvexPairDesktopTests.form
    load_form = desktop.R12SplitConvexPairDesktopTests.load_form
    pane = desktop.R12SplitConvexPairDesktopTests.pane
    identity = core.ProjectSplitConvexRecipePairPlanTests.identity

    def open(self):
        desktop.R12SplitConvexPairDesktopTests.open(self)
        self.tab_index = next(i for i in range(self.w_Tabs.count())
                              if self.w_Tabs.tabText(i) == "斜凸双道已核方案")
        for key, cls in (("Name", QLineEdit), ("Report", QPlainTextEdit), ("Status", QLabel),
                         ("Summary", QPlainTextEdit), ("Detail", QPlainTextEdit), ("OperationInfo", QLabel),
                         ("Table", QTableWidget), ("Operation", QComboBox), ("ReviewLayer", QComboBox),
                         *((key, QPushButton) for key in ("Inspect", "StageSave", "StageReplace", "StageRemove",
                                                           "Confirm", "Cancel", "Recalculate", "Next", "Back"))):
            setattr(self, "p_" + key, self.pane(_PREFIX + key, cls))

    def tab(self):
        self.w_Tabs.setCurrentIndex(self.tab_index)
        self.app.processEvents()

    def action(self, name):
        next(item for item in self.window.actions() if item.text() == name).trigger()
        self.app.processEvents()

    def rows(self):
        return [self.p_Table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(self.p_Table.rowCount())]

    def entry(self):
        return self.tool(core._INSPECT, self.c.guard())["plan"]

    def declared(self, *, far=False):
        raw, trace, rim = self.setup_pair(far=far)
        self.form(raw, trace, rim, far=far)
        handoff = self.tool("prepare_engraving_recipe_pair", raw)["handoff"]
        self.load_form(handoff)
        return handoff, trace, rim

    def temporary(self, handoff):
        self.w_Input.setPlainText(json.dumps(handoff, ensure_ascii=False))
        self.w_Inspect.click()
        self.w_Calculate.click()
        self.assertEqual(self.w_Tabs.currentIndex(), 1, self.w_Status.text())

    def stage(self, name, *, existing=False):
        self.tab()
        self.p_Inspect.click()
        self.p_Name.setText(name)
        button = self.p_StageReplace if existing else self.p_StageSave
        self.assertTrue(button.isEnabled(), self.p_Status.text())
        button.click()
        self.assertTrue(self.p_Confirm.isEnabled())

    def stored(self, *, far=False):
        handoff, trace, rim = self.declared(far=far)
        self.w_Calculate.click()
        self.stage("原边与沿线待复核")
        self.p_Confirm.click()
        plan = self.entry()
        self.assertIsNotNone(plan, self.p_Status.text())
        self.dialog.reject()
        self.open()
        self.tab()
        self.p_Inspect.click()
        return plan, handoff, trace, rim

    def verify_confirm_save_reopen(self, *, far):
        handoff, trace, rim = self.declared(far=far)
        original = self.state()
        self.tab()
        self.assertFalse(self.p_StageSave.isEnabled())
        self.p_Inspect.click()
        self.p_Name.setText("斜凸两道工作图复核")
        self.assertFalse(self.p_StageSave.isEnabled(), "A prepared declaration is not an actual trial.")
        self.assertIn("没有已核斜凸双道", self.p_Report.toPlainText())
        self.w_Tabs.setCurrentIndex(0)
        self.w_Calculate.click()
        current = self.tool(core._PAIR, handoff | {"limit": PAGE_SIZE})
        self.assertIn(current["batch_hash"], self.w_Summary.toPlainText())
        self.stage("斜凸两道工作图复核")
        self.assertIn(current["batch_hash"], self.p_Status.text())
        with (patch.object(self.c, _CONFIRM, wraps=getattr(self.c, _CONFIRM)) as commit,
              patch.object(storage, "save_project", side_effect=AssertionError("Cannot autosave.")) as write):
            QTest.keyClick(self.p_Name, Qt.Key.Key_Return)
            commit.assert_not_called()
            self.p_Cancel.click()
            self.p_Confirm.clicked.emit()
            commit.assert_not_called()
            self.assertEqual(self.state(), original)
            self.p_StageSave.click()
            self.p_Confirm.click()
            self.p_Confirm.clicked.emit()
            commit.assert_called_once()
            self.assertEqual(commit.call_args.args[:3], ("斜凸两道工作图复核", handoff, current["batch_hash"]))
            self.assertIs(commit.call_args.kwargs["confirmed"], True)
            write.assert_not_called()
        self.assertIn("未写盘", self.p_Status.text())
        self.assertFalse(self.p_Inspect.isEnabled())
        self.assertEqual(self.c.document.selection, original[2])
        self.assertEqual(self.state()[-1], original[-1])

        self.dialog.reject()
        record = self.entry()
        old_doc = self.c.document.id
        path = self.workspace / f"斜凸两道 {far}.cad.json"
        with patch("engraving.desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.action("另存为")
        native = json.loads(path.read_bytes())
        self.assertEqual((native["schema_version"], native[core._FIELD], native["cam_operations"]),
                         (19, record, []))
        for name in ("steps", "scan_rows", "batch_hash", "operation_id", "review_hash"):
            self.assertNotIn(f'"{name}"', json.dumps(native[core._FIELD]))

        with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            self.action("打开工程")
        self.assertNotEqual(self.c.document.id, old_doc)
        self.open()
        self.w_Tabs.setCurrentIndex(6)
        self.pane("PlanInspect").click()
        self.assertIn("没有已核两道", self.pane("PlanReport", QPlainTextEdit).toPlainText())
        self.tab()

        initial = self.tool(core._READ, self.identity(record) | {"limit": PAGE_SIZE})
        lane = int(not far)
        digest = initial["review_hash"]

        def wire(i, offset=0):
            return self.tool(core._READ, self.identity(record) | {
                "review_hash": digest, "operation_index": i, "limit": PAGE_SIZE, "offset": offset,
            })["page"]["steps"]

        fresh_trace, fresh_rim = wire(1-lane), wire(lane)
        later = wire(lane, PAGE_SIZE)
        before = self.state()
        self.w_Input.setPlainText("独立的手工草稿文本")
        with (patch.object(self.c, "_engraving_recipe_pair_snapshot",
                           wraps=self.c._engraving_recipe_pair_snapshot) as calculate,
              patch.object(storage, "save_project", side_effect=AssertionError("Read is not Save."))):
            self.p_Inspect.click()
            text = self.p_Report.toPlainText()
            self.assertIn(record["record_hash"], text)
            self.assertIn(record["replay_evidence_hash"], text)
            for i, edge in enumerate(rim["edges"], 1):
                self.assertIn(f'原边 {i} "{edge["entity_id"]}"（{"反向" if edge["reverse"] else "沿原方向"}）', text)
            for op in (trace, rim):
                self.assertIn(op["recipe"]["frame"]["frame_id"], text)
                self.assertIn(op["recipe"]["tool"]["tool_id"], text)
            calculate.assert_not_called()
            self.assertEqual(self.rows(), [])
            self.dialog.resize(825, 460)
            self.app.processEvents()
            self.assertTrue(self.dialog.rect().contains(
                self.p_Recalculate.mapTo(self.dialog, self.p_Recalculate.rect().center())))
            QTest.mouseClick(self.p_Recalculate, Qt.MouseButton.LeftButton)
            self.assertEqual(self.rows(), initial["page"]["steps"], self.p_Status.text())
            self.assertIn(digest, self.p_Summary.toPlainText())
            self.assertIn("不是历史刀路", self.p_Summary.toPlainText())
            self.p_Operation.setCurrentIndex(1-lane)
            self.assertEqual(self.rows(), fresh_trace)
            self.assertFalse(self.p_ReviewLayer.isVisible())
            self.assertEqual({step["sweep_deg"] > 0 for step in self.rows() if step["type"] == "arc"},
                             {True, False})
            self.p_Operation.setCurrentIndex(lane)
            self.assertEqual(self.rows(), fresh_rim)
            self.assertIn(rim["recipe"]["frame"]["frame_id"], self.p_OperationInfo.text())
            self.p_Next.click()
            self.assertEqual(self.rows(), later)
            self.assertEqual(self.p_ReviewLayer.count(), 3)
            self.p_ReviewLayer.setCurrentIndex(2)
            self.p_ReviewLayer.activated.emit(2)
            step = self.rows()[self.p_Table.currentRow()]
            self.assertEqual((step["motion"], step["path_ref"]), ("cut", [2, 0]))
            self.assertIn("清料第 3 层 · 扫描行 1", self.p_Detail.toPlainText())
            self.assertIn("起点限制原边", self.p_Detail.toPlainText())
            self.assertIn("末点限制原边", self.p_Detail.toPlainText())
            calculate.assert_called_once()
            self.p_Back.click()
            self.assertEqual(self.rows(), [])
        self.assertEqual(self.w_Input.toPlainText(), "独立的手工草稿文本")
        self.assertEqual(self.state(), before)
        self.dialog.reject()

    def test_real_no_json_and_confirm_native_reopen_near(self):
        self.verify_confirm_save_reopen(far=False)

    def test_real_no_json_and_confirm_native_reopen_mirrored_far(self):
        self.verify_confirm_save_reopen(far=True)

    def test_replace_remove_exact_previous_identity_and_late_visibility_no_edit(self):
        record, prior, _, _ = self.stored(far=True)
        current = self.tool("prepare_engraving_recipe_pair", {
            "assignments": prior["assignments"], "operations": record["operations"], **self.c.guard(),
        })["handoff"]
        self.w_Tabs.setCurrentIndex(0)
        self.temporary(current)
        self.stage("新的明确复核名称", existing=True)
        self.assertIn(record["name"], self.p_Status.text())
        before = self.state()
        self.p_Name.setText("一个临时名字")
        self.p_Name.setText("新的明确复核名称")
        self.p_Confirm.clicked.emit()
        self.assertEqual(self.state(), before)
        self.p_StageReplace.click()
        verify = self.c._verify_split_convex_pair_plan_trial

        def hide_during_verify(*args, **kwargs):
            verified = verify(*args, **kwargs)
            self.dialog.hide()
            self.dialog.show()
            self.app.processEvents()
            return verified

        with patch.object(self.c, "_verify_split_convex_pair_plan_trial", side_effect=hide_during_verify):
            self.p_Confirm.click()
        self.assertEqual(self.state(), before)
        self.assertEqual(self.entry(), record)
        self.assertFalse(self.p_Confirm.isEnabled())
        self.w_Tabs.setCurrentIndex(0)
        self.temporary(current)
        self.stage("新的明确复核名称", existing=True)
        with patch.object(self.c, _CONFIRM, wraps=getattr(self.c, _CONFIRM)) as commit:
            self.p_Confirm.click()
            self.assertEqual(commit.call_args.kwargs["expected_plan_id"], record["id"])
            self.assertEqual(commit.call_args.kwargs["expected_record_hash"], record["record_hash"])
        replaced = self.entry()
        self.assertEqual(replaced["id"], record["id"])
        self.assertNotEqual(replaced["record_hash"], record["record_hash"])
        self.dialog.reject()
        self.open()
        self.tab()
        self.p_Inspect.click()
        self.p_StageRemove.click()
        self.p_Cancel.click()
        self.assertEqual(self.entry(), replaced)
        self.p_StageRemove.click()
        with patch.object(self.c, _REMOVE, wraps=getattr(self.c, _REMOVE)) as remove:
            self.p_Confirm.click()
            self.assertEqual(remove.call_args.args, (replaced["id"], replaced["name"], replaced["record_hash"]))
            self.assertIs(remove.call_args.kwargs["confirmed"], True)
        self.assertIsNone(self.entry())
        self.assertEqual(self.state()[-1], before[-1])
        self.dialog.reject()
        self.action("撤销")
        self.assertEqual(self.entry(), replaced)
        self.action("重做")
        self.assertIsNone(self.entry())

    def test_old_rectangle_and_new_slots_visible_and_exercised_independently_together(self):
        self.path = self.workspace / "用于同图共存的旧方案源.dxf"
        previous, _, _ = legacy.S21ProjectRecipePairPlanTests.fixture(self)
        old_handoff = self.tool(legacy._PREPARE, previous | self.c.guard())["handoff"]
        old_trial = self.tool(legacy._PAIR, old_handoff | {"limit": 1})
        old_plan = self.c.confirm_project_recipe_pair_plan(
            "原单矩形两道", old_handoff, old_trial["batch_hash"], confirmed=True, **self.c.guard(),
        )["plan"]
        old_drawing = self.c.document.drawing
        self.c.save_project_as(self.workspace / "旧方案合成工程.cad.json", **self.c.guard())
        new, trace, rim = self.setup_pair(far=True)
        # Independent real DXF imports replace documents, so composition is
        # explicit in this synthetic test only, never in the UI.
        doc = self.c.document
        current = doc.drawing
        existing = {layer.name.casefold() for layer in current.layers}
        doc.edit(replace(current, layers=current.layers + tuple(
            layer for layer in old_drawing.layers if layer.name.casefold() not in existing),
            entities=current.entities + old_drawing.entities, sources=current.sources + old_drawing.sources,
            contour_roles=current.contour_roles + old_drawing.contour_roles, recipe_pair_plan=old_drawing.recipe_pair_plan))
        self.form(new, trace, rim, far=True)
        handoff = self.tool("prepare_engraving_recipe_pair", new | self.c.guard())["handoff"]
        self.load_form(handoff)
        self.w_Calculate.click()
        self.stage("另槽斜凸方案")
        self.p_Confirm.click()
        split = self.entry()
        self.assertIsNotNone(split)
        self.dialog.reject()
        self.open()
        self.w_Tabs.setCurrentIndex(6)
        self.pane("PlanInspect").click()
        self.assertIn(old_plan["record_hash"], self.pane("PlanReport", QPlainTextEdit).toPlainText())
        ordinary_steps = self.tool(legacy._READ, self.identity(old_plan) | {"limit": PAGE_SIZE})["page"]["steps"]
        self.pane("PlanRecalculate").click()
        old_table = self.pane("PlanTable", QTableWidget)
        self.assertEqual([old_table.item(i, 0).data(Qt.ItemDataRole.UserRole)
                          for i in range(old_table.rowCount())], ordinary_steps)
        self.tab()
        self.assertEqual(old_table.rowCount(), 0)
        self.p_Inspect.click()
        self.assertIn(split["record_hash"], self.p_Report.toPlainText())
        self.p_StageRemove.click()
        self.p_Confirm.click()
        self.assertIsNone(self.entry())
        self.assertEqual(self.tool(legacy._INSPECT, self.c.guard())["plan"], old_plan)

    def test_bad_tail_bad_page_tab_aba_and_changed_original_role_retire_whole(self):
        record, _, trace, rim = self.stored()
        before = self.state()
        solve = self.c._engraving_recipe_pair_snapshot

        def bad_tail(*args, **kwargs):
            paths, report = solve(*args, **kwargs)
            tail = paths[1]
            bad_last = replace(tail.steps[-1], entity_id=trace["recipe"]["entity_ids"][0])
            return (paths[0], replace(tail, steps=tail.steps[:-1] + (bad_last,))), report

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=bad_tail):
            self.p_Recalculate.click()
        self.assertIn("未显示任何动作", self.p_Status.text())
        self.assertEqual(self.rows(), [])
        actual = getattr(self.c, _SNAPSHOT)

        def after_switch(*args, **kwargs):
            frozen = actual(*args, **kwargs)
            self.w_Tabs.setCurrentIndex(0)
            self.w_Tabs.setCurrentIndex(self.tab_index)
            return frozen

        with patch.object(self.c, _SNAPSHOT, side_effect=after_switch):
            self.p_Recalculate.click()
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.p_Recalculate.isEnabled())
        self.p_Inspect.click()
        self.p_Recalculate.click()
        self.assertTrue(self.rows())
        page = getattr(self.c, _PAGE)

        def wrong_page(*args, **kwargs):
            result = deepcopy(page(*args, **kwargs))
            result["page"]["steps"][-1]["end_mm"][2] += 0.125
            return result

        with patch.object(self.c, _PAGE, side_effect=wrong_page):
            self.p_Operation.setCurrentIndex(1)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.p_Detail.toPlainText(), "")
        self.assertEqual(self.p_Summary.toPlainText(), "")
        self.assertIn("PREVIEW_MISMATCH", self.p_Status.text())
        self.assertEqual(self.state(), before)

        self.p_Recalculate.click()
        self.assertTrue(self.rows())
        self.dialog.showMinimized()
        self.app.processEvents()
        self.dialog.showNormal()
        self.app.processEvents()
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.p_Recalculate.isEnabled())
        self.p_Inspect.click()
        self.p_Recalculate.click()
        self.assertTrue(self.rows())
        original = self.c.document.selection
        self.c.select_entities([])
        self.c.select_entities(list(original))
        self.assertEqual(self.rows(), [], "Changing native selection away and back must not revive old rows.")
        self.assertFalse(self.p_Inspect.isEnabled())
        self.dialog.reject()
        target = rim["edges"][0]["entity_id"]
        self.c.set_contour_roles([{"entity_id": target, "role": "ignore"}], **self.c.guard())
        self.open()
        self.tab()
        self.p_Inspect.click()
        self.assertIn("PROJECT_RECIPE_SOURCE_ROLE_CHANGED", self.p_Report.toPlainText())
        self.assertIn(target, self.p_Report.toPlainText())
        self.assertFalse(self.p_Recalculate.isEnabled())
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.entry(), record)


if __name__ == "__main__":
    unittest.main()
