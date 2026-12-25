"""Real S30 Qt review to a separate v19 confirmation, ordinary save and replay."""

from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QPushButton, QTableWidget, QTabWidget

from engraving import chinese_edit_engraving_pair as link, storage
from engraving.engraving_recipe_pair_panel import MENU_TITLE as V19_MENU, PAGE_SIZE
import test_s21_project_split_convex_recipe_pair_plan as v19
import test_s30_chinese_engraving_pair_desktop as desktop
from test_s30_chinese_edit_task import confirmed, moving, role

_SOURCE_TOOL = "preview_chinese_edit_engraving_pair"
_CONFIRM_TOOL = "confirm_chinese_edit_engraving_pair_plan"


class ChineseEngravingPairPlanDesktopTests(unittest.TestCase):
    setUpClass = classmethod(desktop.ChineseEngravingPairDesktopTests.setUpClass.__func__)
    setUp, dispose, open, action, mcp, load, state, fixture, params, tool, widget, edited = (
        desktop.ChineseEngravingPairDesktopTests.__dict__[name] for name in ("setUp", "dispose", "open", "action", "mcp", "load", "state",
                                            "fixture", "params", "tool", "widget", "edited"))

    def read_trial(self):
        self.pair.prepare.click()
        self.pair.calculate.click()
        self.assertIsNotNone(self.pair.review.snapshot, self.pair.status.text())
        self.assertTrue(self.pair.store_stage.isEnabled())

    def stage(self, name=None):
        self.pair.store_stage.click()
        self.assertIs(self.pair.views.currentWidget(), self.pair.store_page, self.pair.status.text())
        self.assertEqual(self.pair.store_name.text(), "")
        self.assertFalse(self.pair.store_confirm.isEnabled())
        if name is not None:
            self.pair.store_name.setText(name)
            self.assertTrue(self.pair.store_confirm.isEnabled())

    def stored(self):
        return self.tool(v19._INSPECT, self.c.guard())["plan"]

    def check_roundtrip(self, far):
        args = self.edited(far)
        paired = self.pair
        before = self.state()
        self.assertFalse(paired.store_stage.isEnabled())
        paired.store_stage.clicked.emit()
        self.assertFalse(paired.store_confirm.isEnabled())
        paired.prepare.click()
        self.assertFalse(paired.store_stage.isEnabled())
        paired.calculate.click()
        self.assertTrue(paired.store_stage.isEnabled())
        review = paired.review.snapshot[1]
        query = args | {"handoff_hash": review["handoff_hash"], "limit": PAGE_SIZE}
        original = self.tool(_SOURCE_TOOL, query)
        self.assertEqual(original["review_hash"], review["review_hash"])
        rim_index, trace_index = (0, 1) if far else (1, 0)
        expected = [self.tool(_SOURCE_TOOL, query | {"operation_index": i, "review_hash": review["review_hash"]})
                    for i in (0, 1)]
        next_rim = self.tool(_SOURCE_TOOL, query | {"operation_index": rim_index, "offset": PAGE_SIZE,
                                                   "review_hash": review["review_hash"]})
        name = "据确认定稿复核斜凸两道"
        guard = self.c.guard()
        blocked = self.mcp(_CONFIRM_TOOL, args | {
            "name": name, "confirmed": False, "handoff_hash": review["handoff_hash"], "review_hash": review["review_hash"],
        })["error"]
        self.assertEqual(blocked["code"], "PROJECT_RECIPE_PLAN_CONFIRMATION_REQUIRED")
        with (patch.object(link, "confirm_plan", wraps=link.confirm_plan) as confirm,
              patch.object(self.c, "_engraving_recipe_pair_snapshot", wraps=self.c._engraving_recipe_pair_snapshot) as cut,
              patch.object(storage, "save_project", side_effect=AssertionError("Qt confirm does not save")) as disk,
              patch.object(self.c.document, "edit", wraps=self.c.document.edit) as edit):
            self.stage(name)
            self.assertIn(review["review_hash"], paired.store_context.text())
            self.assertIn("普通保存才写盘", paired.store_context.text())
            confirm.assert_not_called()
            cut.assert_not_called()
            QTest.keyClick(paired.store_name, Qt.Key.Key_Return)
            self.assertTrue(self.dialog.isVisible())
            confirm.assert_not_called()
            paired.store_cancel.click()
            paired.store_confirm.clicked.emit()
            confirm.assert_not_called()
            self.assertEqual(self.state(), before)
            self.stage(name)
            QTest.mouseClick(paired.store_confirm, Qt.MouseButton.LeftButton)
            paired.store_confirm.clicked.emit()
            confirm.assert_called_once()
            edit.assert_called_once()
            cut.assert_called_once()
            disk.assert_not_called()
        self.assertEqual(confirm.call_args.args, (self.c, name))
        for key, val in (args | {"handoff_hash": review["handoff_hash"], "review_hash": review["review_hash"],
                                 "confirmed": True, "expected_plan_id": None, "expected_record_hash": None}).items():
            self.assertEqual(confirm.call_args.kwargs[key], val)
        self.assertEqual(self.c.document.revision, guard["expected_revision"]+1)
        self.assertIn("存入工程内存，未写文件", self.window.status.text())
        self.assertIsNone(paired.review.snapshot)
        self.assertFalse(paired.store_confirm.isEnabled())
        self.assertFalse(self.panel.engraving_button.isEnabled())
        self.assertEqual(self.state()[4:6], before[4:6])  # Original selection and selection epoch.
        self.assertEqual(self.state()[-1], before[-1])
        record = self.stored()
        self.assertEqual(record["name"], name)
        self.assertEqual(record["stored_roles"][self.arc], "on_line")
        self.assertFalse(self.c.document.drawing.cam_operations)
        self.assertIsNone(self.c.document.drawing.recipe_pair_plan)

        old_id = self.c.document.id
        self.dialog.reject()
        path = self.workspace / f"明确存入双道 {far}.cad.json"
        with patch("engraving.desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.action("另存为").trigger()
        body = json.loads(path.read_bytes())
        self.assertEqual((body["schema_version"], body[v19._FIELD], body["cam_operations"]), (19, record, []))
        for key in ("steps", "scan_rows", "review_hash", "result_id", "handoff_hash"):
            self.assertNotIn(f'"{key}"', json.dumps(body[v19._FIELD]))
        with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            self.action("打开工程").trigger()
        self.assertNotEqual(self.c.document.id, old_id)
        self.assertEqual(self.stored(), record)

        self.action(V19_MENU).trigger()
        dialog = self.window._operation_form
        prefix = "engravingRecipePair"
        tabs = dialog.findChild(QTabWidget, prefix + "Tabs")
        saved = next(i for i in range(tabs.count()) if tabs.tabText(i) == "斜凸双道已核方案")
        tabs.setCurrentIndex(saved)

        def control(suffix, kind):
            item = dialog.findChild(kind, prefix + "SplitConvexPlan" + suffix)
            self.assertIsNotNone(item, suffix)
            return item

        def rows():
            table = control("Table", QTableWidget)
            return [table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(table.rowCount())]

        control("Inspect", QPushButton).click()
        self.assertEqual(rows(), [])
        control("Recalculate", QPushButton).click()
        replay = self.tool(v19._READ, self.c.guard() | {"plan_id": record["id"], "record_hash": record["record_hash"],
                                                        "name": name, "limit": PAGE_SIZE})
        self.assertNotEqual(replay["review_hash"], review["review_hash"])
        self.assertEqual(rows(), replay["page"]["steps"])
        for i in (trace_index, rim_index):
            control("Operation", QComboBox).setCurrentIndex(i)
            self.assertEqual(rows(), expected[i]["page"]["steps"])
            if i == trace_index:
                self.assertEqual({row["sweep_deg"] < 0 for row in rows() if row["type"] == "arc"}, {False, True})
        control("Next", QPushButton).click()
        self.assertEqual(rows(), next_rim["page"]["steps"])
        self.assertEqual(replay["operations"][rim_index]["source_edges"], review["operations"][rim_index]["source_edges"])

    def test_real_near_menu_two_click_memory_commit_and_original_v19_reopen(self):
        self.check_roundtrip(False)

    def test_real_mirrored_far_menu_independent_lane_order_and_v19_reopen(self):
        self.check_roundtrip(True)

    def test_late_cancel_hidden_name_and_parameter_aba_cannot_commit(self):
        self.edited(False)
        for change in ("cancel", "hide", "name", "parameter"):
            with self.subTest(change=change):
                self.read_trial()
                self.stage("原本待确认名称")
                before = self.state()
                verify = self.c._verify_split_convex_pair_plan_trial

                def late(*a, **kw):
                    result = verify(*a, **kw)
                    if change == "cancel":
                        self.pair.store_cancel.click()
                    elif change == "hide":
                        self.dialog.hide()
                        self.dialog.show()
                    elif change == "name":
                        self.pair.store_name.setText("名称瞬时变化")
                        self.pair.store_name.setText("原本待确认名称")
                    else:
                        field = self.pair.recipes["on_line"].fields["Depth"]
                        val = field.text()
                        field.setText("0.25")
                        field.setText(val)
                    return result

                with (patch.object(self.c, "_verify_split_convex_pair_plan_trial", side_effect=late),
                      patch.object(self.c.document, "edit", side_effect=AssertionError("late choice must not store"))):
                    self.pair.store_confirm.click()
                self.pair.store_confirm.clicked.emit()
                self.assertFalse(self.pair.store_confirm.isEnabled())
                self.assertFalse(self.pair.views.isTabEnabled(self.pair._store_tab))
                self.assertEqual(self.state(), before)
                self.assertIsNone(self.stored())

    def test_bad_second_model_at_confirmation_and_same_revision_replacement_are_atomic(self):
        self.edited(False)
        self.read_trial()
        self.stage("真正两道才能存")
        calc = self.c._engraving_recipe_pair_snapshot
        before = self.state()

        def malformed(*a, **kw):
            (first, last), summary = calc(*a, **kw)
            step = last.steps[-1]
            poisoned = replace(step, end=(step.end[0]+.125, *step.end[1:]))
            return (first, replace(last, steps=(*last.steps[:-1], poisoned))), summary

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=malformed):
            self.pair.store_confirm.click()
        self.assertIn("PREVIEW_MISMATCH", self.pair.status.text())
        self.assertEqual(self.state(), before)
        self.assertIsNone(self.stored())
        self.assertIsNone(self.pair.review.snapshot)

        self.read_trial()
        self.stage("同修订的原定稿")
        source_issues = v19.archive.source_issues

        def replace_receipt(*a, **kw):
            issues = source_issues(*a, **kw)
            task = role(self.arc, "沿线")
            answer = self.c.resolve_chinese_edit_task(task, **self.c.guard())
            candidate = self.c.preview_chinese_edit_task(task, answer["resolution_hash"], **self.c.guard(),
                                                         expected_selection_epoch=answer["selection_epoch"], choices=[])
            no_op = self.c.confirm_chinese_edit_task(**confirmed(candidate))
            self.assertFalse(no_op["changed"])
            self.assertEqual(no_op["revision"], before[0]["revision"])
            return issues

        with patch.object(v19.archive, "source_issues", side_effect=replace_receipt):
            self.pair.store_confirm.click()
        self.panel._poll()
        self.assertFalse(self.panel.engraving_button.isEnabled())
        self.assertFalse(self.pair.store_confirm.isEnabled())
        self.assertIsNone(self.pair.review.snapshot)
        self.assertIsNone(self.stored())
        self.assertEqual(self.state(), before)

    def test_a_current_second_review_cannot_overwrite_existing_v19_slot(self):
        args = self.edited(True)
        self.read_trial()
        self.stage("不能覆盖的旧复核")
        self.pair.store_confirm.click()
        old = self.stored()
        self.dialog.reject()
        self.dialog, self.panel = self.open()
        self.pair = self.panel.engraving
        self.load(self.panel, moving(self.arc, "+.25", "+.25"))
        self.panel.confirm_button.click()
        self.panel.engraving_button.click()
        region = next(op for op in old["operations"] if op["kind"] != "on_line")
        trace = next(op for op in old["operations"] if op["kind"] == "on_line")
        self.pair.order.setCurrentIndex(1)
        self.pair.trace_picker.setCurrentIndex(self.pair.trace_picker.findData({"result_entity_index": 0}))
        self.widget("TraceAdd", QPushButton).click()
        self.pair.trace_picker.setEditText(trace["recipe"]["entity_ids"][1])
        self.widget("TraceAdd", QPushButton).click()
        self.pair.edge_count.setCurrentIndex(self.pair.edge_count.findData(len(region["edges"])))
        for i, edge in enumerate(region["edges"], 1):
            self.widget(f"Edge{i}", QComboBox).setEditText(edge["entity_id"])
            reverse = self.widget(f"Reverse{i}", QComboBox)
            reverse.setCurrentIndex(reverse.findData(edge["reverse"]))
        self.params(args["spec"])
        self.read_trial()
        before = self.state()
        self.assertEqual(self.tool(v19._INSPECT, self.c.guard())["status"], "stale")
        with patch.object(link, "confirm_plan", side_effect=AssertionError("desktop does not replace")):
            self.pair.store_stage.click()
            self.pair.store_confirm.clicked.emit()
        self.assertIn(old["name"], self.pair.status.text())
        self.assertIn("本页不会替换", self.pair.status.text())
        self.assertFalse(self.pair.store_confirm.isEnabled())
        self.assertEqual(self.stored(), old)
        self.assertEqual(self.state(), before)


    def test_real_undo_redo_retires_pending_confirmation(self):
        self.edited(False)
        self.read_trial()
        self.stage("撤销前的旧草案")
        self.action("撤销").trigger()
        self.action("重做").trigger()
        self.pair.store_confirm.clicked.emit()
        self.assertIsNone(self.pair.review.snapshot)
        self.assertFalse(self.panel.engraving_button.isEnabled())
        self.assertIsNone(self.stored())

    def test_real_late_project_reopen_retires_old_confirmation(self):
        self.edited(True)
        path = self.workspace / "已编辑但未存方案.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        self.read_trial()
        self.stage("原工程的草案")
        original_doc = self.c.document.id
        verify = self.c._verify_split_convex_pair_plan_trial

        def reopen(*a, **kw):
            result = verify(*a, **kw)
            with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(path), "")):
                self.action("打开工程").trigger()
            return result

        with patch.object(self.c, "_verify_split_convex_pair_plan_trial", side_effect=reopen):
            self.pair.store_confirm.click()
        self.assertNotEqual(self.c.document.id, original_doc)
        self.assertIsNone(self.stored())
        self.assertNotIn("存入工程内存，未写文件", self.window.status.text())
