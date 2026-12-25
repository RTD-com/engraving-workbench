"""True Qt action, in-memory confirmation, and one shared two-lane read-only replay."""
from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QComboBox, QLineEdit, QPlainTextEdit, QPushButton, QTableWidget

from engraving import storage
from engraving.engraving_recipe_pair_panel import PAGE_SIZE
import test_engraving_recipe_pair_desktop as desktop
import test_s21_project_recipe_pair_plan as core

_INSPECT = "inspect_project_recipe_pair_plan"
_READ = "read_project_recipe_pair_plan"
_PREFIX = "engravingRecipePairPlan"


class S21ProjectRecipePairPlanDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    state = desktop.EngravingRecipePairDesktopTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp
    input = desktop.EngravingRecipePairDesktopTests.input
    check_then_compute = desktop.EngravingRecipePairDesktopTests.check_then_compute

    def tool(self, name, params):
        if name == "import_dxf":
            # In the app, local dispatch runs on Qt's thread. This harness
            # uses a connector stub for read-only evidence, not Qt mutations.
            args = params | {"path": self.workspace / params["path"]}
            return self.c.import_dxf(**args)
        return self.read_mcp(params, tool=name)

    def public(self, base=(16.75, -43.125), *, reverse=False):
        self.path = self.workspace / "public-native.dxf"
        return core.S21ProjectRecipePairPlanTests.fixture(self, base, reverse=reverse)

    def open(self):
        desktop.EngravingRecipePairDesktopTests.open(self)
        for key, cls in (
            ("Name", QLineEdit), ("Status", QLabel), ("Report", QPlainTextEdit), ("Summary", QPlainTextEdit),
            ("Operation", QComboBox), ("OperationInfo", QLabel), ("Table", QTableWidget), ("Detail", QPlainTextEdit),
            ("Page", QLabel), *((k, QPushButton) for k in (
                "Inspect", "StageSave", "StageReplace", "StageRemove", "Confirm", "Cancel", "Recalculate",
                "Back", "Previous", "Next",
            )),
        ):
            widget = self.dialog.findChild(cls, _PREFIX+key)
            self.assertIsNotNone(widget, key)
            setattr(self, "p_"+key, widget)

    def tab(self):
        self.assertEqual(self.w_Tabs.tabText(4), "工程配方草稿")
        i = next(i for i in range(self.w_Tabs.count()) if self.w_Tabs.tabText(i) == "工程已核方案")
        self.w_Tabs.setCurrentIndex(i)
        self.app.processEvents()
        return i

    def handoff(self, declared):
        return self.tool("prepare_engraving_recipe_pair", declared | self.c.guard())["handoff"]

    def checked(self, handoff):
        self.w_Tabs.setCurrentIndex(0)
        self.input(handoff)
        self.w_Inspect.click()
        self.assertTrue(self.w_Calculate.isEnabled())

    def rows(self):
        return [self.p_Table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(self.p_Table.rowCount())]

    def identity(self, plan):
        return dict(plan_id=plan["id"], name=plan["name"], record_hash=plan["record_hash"], **self.c.guard())

    def entry(self):
        return self.tool(_INSPECT, self.c.guard())["plan"]

    def test_actual_confirm_save_as_reopen_one_recalculation_matches_current_mcp_both_lanes(self):
        c = self.c
        declared, (_, _, _, other), _ = self.public((-566_179.625, 671_344.375), reverse=True)
        handoff = self.handoff(declared)
        trial = self.tool("preview_engraving_recipe_pair", handoff | {"limit": 1})
        self.open()
        before = self.state()
        with (patch.object(c, "_confirm_project_recipe_pair_plan", wraps=c._confirm_project_recipe_pair_plan) as commit,
              patch.object(storage, "save_project") as write):
            self.tab()
            self.assertFalse(self.p_StageSave.isEnabled())
            self.assertEqual(self.p_Report.toPlainText(), "")
            self.p_Inspect.click()
            self.assertIn("没有已核", self.p_Report.toPlainText())
            self.checked(handoff)
            self.tab()
            self.p_Inspect.click()
            self.p_Name.setText("已复核 雕线与清料")
            self.assertFalse(self.p_StageSave.isEnabled(), "checking an input is not an actual trial")
            self.w_Tabs.setCurrentIndex(0)
            self.w_Calculate.click()
            self.assertIn(trial["batch_hash"], self.w_Summary.toPlainText())
            self.tab()
            self.p_Inspect.click()
            self.assertTrue(self.p_StageSave.isEnabled())
            self.p_StageSave.click()
            self.assertIn(trial["batch_hash"], self.p_Status.text())
            self.assertIn("待确认", self.p_Status.text())
            self.assertEqual(self.state(), before)
            QTest.keyClick(self.p_Name, Qt.Key.Key_Return)
            self.assertTrue(self.dialog.isVisible())
            commit.assert_not_called()
            self.p_Cancel.click()
            self.assertFalse(self.p_Confirm.isEnabled())
            self.p_StageSave.click()
            self.p_Confirm.click()
            commit.assert_called_once()
            write.assert_not_called()
            args = commit.call_args.args
            self.assertEqual((args[0], args[1], args[2]), ("已复核 雕线与清料", handoff, trial["batch_hash"]))
            self.assertIs(commit.call_args.kwargs["confirmed"], True)
        self.assertEqual(c.document.revision, before[1]+1)
        self.assertTrue(c.document.dirty)
        self.assertEqual(c.document.selection, (other,))
        self.assertEqual(self.state()[-1], before[-1])
        self.assertIn("已在工程内存存入方案，未写盘", self.p_Status.text())
        self.assertFalse(self.p_Inspect.isEnabled())
        self.assertFalse(self.w_Inspect.isEnabled())
        plan = self.entry()
        self.assertEqual(c.cam_list(c.document.id)["operations"], [])
        self.assertIsNone(c.document.drawing.recipe_pair_draft)
        self.dialog.reject()
        self.window.undo_action.trigger()
        self.assertIsNone(self.entry())
        self.window.redo_action.trigger()
        self.assertEqual(self.entry(), plan)

        old_document = c.document.id
        disk = self.workspace / "普通另存 两道方案.cad.json"
        c.save_project_as(disk, **c.guard())
        self.assertEqual(json.loads(disk.read_text("utf-8"))["schema_version"], 13)
        c.open_project(disk, **c.guard())
        self.assertNotEqual(c.document.id, old_document)
        self.open()
        self.w_Input.setPlainText("重开后手工交接不被替换")
        self.tab()
        argument = self.identity(plan)
        first = self.tool(_READ, argument | {"limit": PAGE_SIZE})
        digest = first["review_hash"]
        trace = self.tool(_READ, argument | dict(operation_index=1, review_hash=digest, limit=PAGE_SIZE))
        later = self.tool(_READ, argument | dict(operation_index=0, review_hash=digest, limit=PAGE_SIZE, offset=PAGE_SIZE))
        before = self.state()
        with (patch.object(c, "_project_recipe_pair_plan_snapshot", wraps=c._project_recipe_pair_plan_snapshot) as calc,
              patch.object(storage, "save_project") as write):
            self.assertEqual(self.rows(), [])
            self.assertFalse(self.p_Recalculate.isEnabled())
            self.p_Inspect.click()
            self.assertIn(plan["record_hash"], self.p_Report.toPlainText())
            self.assertIn("尚未计算本次动作", self.p_Report.toPlainText())
            calc.assert_not_called()
            self.p_Recalculate.click()
            calc.assert_called_once()
            self.assertEqual(self.rows(), first["page"]["steps"])
            self.assertIn(digest, self.p_Summary.toPlainText())
            self.assertIn("新算的两道动作", self.p_Summary.toPlainText())
            self.assertIn(first["operations"][0]["frame"]["frame_id"], self.p_OperationInfo.text())
            self.p_Next.click()
            self.assertEqual(self.rows(), later["page"]["steps"])
            self.p_Previous.click()
            self.assertEqual(self.rows(), first["page"]["steps"])
            self.p_Operation.setCurrentIndex(1)
            self.assertEqual(self.rows(), trace["page"]["steps"])
            self.assertIn(trace["operations"][1]["frame"]["frame_id"], self.p_OperationInfo.text())
            self.assertNotIn(trace["operations"][0]["frame"]["frame_id"], self.p_OperationInfo.text())
            arcs = {row["sweep_deg"]: index for index, row in enumerate(self.rows()) if row["type"] == "arc"}
            self.assertEqual(set(arcs), {-180, 55})
            self.p_Table.selectRow(arcs[-180])
            original = json.loads(self.p_Detail.toPlainText().split("\n", 1)[1])
            self.assertEqual(original, trace["page"]["steps"][arcs[-180]])
            self.assertEqual(original["sweep_deg"], -180)
            self.p_Back.click()
            self.assertEqual(self.rows(), [])
            self.assertEqual(self.p_Summary.toPlainText(), "")
            self.assertTrue(self.p_Recalculate.isEnabled())
            calc.assert_called_once()
            write.assert_not_called()
        self.assertEqual(self.w_Input.toPlainText(), "重开后手工交接不被替换")
        self.assertEqual(self.state(), before)

    def test_stored_plan_late_failure_return_and_source_invalid_never_show_first_lane(self):
        c = self.c
        declared, (_, _, keep, _), _ = self.public()
        handoff = self.handoff(declared)
        trial = c.preview_engraving_recipe_pair(**handoff)
        entry = c.confirm_project_recipe_pair_plan("另一组已核方案", handoff, trial["batch_hash"], **c.guard(),
                                                   confirmed=True)["plan"]
        self.open()
        i = self.tab()
        self.p_Inspect.click()
        before = self.state()
        actual = c._engraving_region_toolpath_snapshot

        def bad_tail(*args, **kwargs):
            path, row = actual(*args, **kwargs)
            return replace(path, steps=(*path.steps[:-1], replace(path.steps[-1], end=path.steps[-1].start))), row

        with patch.object(c, "_engraving_region_toolpath_snapshot", side_effect=bad_tail):
            self.p_Recalculate.click()
            self.assertIn("INVALID_TOOLPATH", self.p_Status.text())
            self.assertIn("第 2 道", self.p_Status.text())
            self.assertEqual(self.rows(), [])
            self.assertEqual(self.p_Summary.toPlainText(), "")

        actual_read = c._project_recipe_pair_plan_snapshot

        def bad_digest(*args, **kwargs):
            snapshot, meta = actual_read(*args, **kwargs)
            return snapshot, meta | {"review_hash": "0"*64}

        with patch.object(c, "_project_recipe_pair_plan_snapshot", side_effect=bad_digest):
            self.p_Recalculate.click()
            self.assertIn("PREVIEW_MISMATCH", self.p_Status.text())
            self.assertEqual(self.rows(), [])
            self.assertEqual(self.p_Summary.toPlainText(), "")

        def leave_then_return(*args, **kwargs):
            result = actual_read(*args, **kwargs)
            self.w_Tabs.setCurrentIndex(0)
            self.w_Tabs.setCurrentIndex(i)
            return result

        with patch.object(c, "_project_recipe_pair_plan_snapshot", side_effect=leave_then_return):
            self.p_Recalculate.click()
            self.assertEqual(self.rows(), [])
            self.assertFalse(self.p_Recalculate.isEnabled())
            self.assertEqual(self.p_Report.toPlainText(), "")
        self.assertEqual(self.state(), before)
        self.p_Inspect.click()
        self.p_Recalculate.click()
        self.assertTrue(self.rows())
        self.dialog.showMinimized()
        self.app.processEvents()
        self.dialog.showNormal()
        self.app.processEvents()
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.p_Report.toPlainText(), "")
        self.assertEqual(self.entry(), entry)

        c.move_entities([keep], [1.125, -.125], **c.guard())
        self.assertEqual(self.rows(), [])
        self.dialog.reject()
        self.open()
        self.tab()
        before = self.state()
        with patch.object(c, "_project_recipe_pair_plan_snapshot") as fake:
            self.p_Inspect.click()
            self.assertIn("来源失效", self.p_Report.toPlainText())
            self.assertIn(keep, self.p_Report.toPlainText())
            self.assertFalse(self.p_Recalculate.isEnabled())
            self.p_Recalculate.clicked.emit()
            fake.assert_not_called()
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.state(), before)

    def test_replace_remove_and_observations_fail_closed_on_cancel_and_same_window_hide(self):
        c = self.c
        declared, _, _ = self.public()
        initial = self.handoff(declared)
        first = c.preview_engraving_recipe_pair(**initial)
        old = c.confirm_project_recipe_pair_plan("原方案", initial, first["batch_hash"], **c.guard(), confirmed=True)["plan"]
        observed = deepcopy(declared)
        observed["operations"][0]["recipe"]["spindle_rpm"] = 4270
        modified = deepcopy(declared)
        modified["operations"][1]["recipe"]["stepover_mm"] = 2.1875
        self.open()
        self.check_then_compute(self.handoff(observed))
        self.tab()
        self.p_Inspect.click()
        self.p_Name.setText("想替换的方案")
        self.assertFalse(self.p_StageReplace.isEnabled())
        self.assertIn("进给或主轴", self.p_Status.text())
        self.assertEqual(self.entry(), old)

        handoff = self.handoff(modified)
        self.w_Tabs.setCurrentIndex(0)
        self.check_then_compute(handoff)
        i = self.tab()
        self.p_Inspect.click()
        self.p_StageReplace.click()
        original_status = self.p_Status.text()
        self.assertIn("替换", original_status)
        self.p_Name.setText("临时别名")
        self.p_Name.setText("想替换的方案")
        self.assertFalse(self.p_Confirm.isEnabled())
        self.p_StageReplace.click()
        self.p_Cancel.click()
        self.assertEqual(self.entry(), old)
        self.p_StageReplace.click()
        before = self.state()
        original_calculate = c._engraving_recipe_pair_snapshot

        def hide_in_confirm(*args, **kwargs):
            actual = original_calculate(*args, **kwargs)
            self.dialog.hide()
            self.dialog.show()
            return actual

        with patch.object(c, "_engraving_recipe_pair_snapshot", side_effect=hide_in_confirm):
            self.p_Confirm.click()
        self.assertEqual(self.state(), before)
        self.assertEqual(self.entry(), old)
        self.assertFalse(self.p_Confirm.isEnabled())
        self.assertEqual(self.p_Report.toPlainText(), "")
        self.w_Tabs.setCurrentIndex(0)
        self.check_then_compute(handoff)
        self.w_Tabs.setCurrentIndex(i)
        self.p_Inspect.click()
        self.p_StageReplace.click()
        self.p_Confirm.click()
        new = self.entry()
        self.assertEqual(new["id"], old["id"])
        self.assertEqual(new["name"], "想替换的方案")
        self.assertNotEqual(new["record_hash"], old["record_hash"])
        self.assertEqual(self.state()[-1], before[-1])
        self.dialog.reject()

        self.open()
        self.tab()
        self.p_Inspect.click()
        self.p_StageRemove.click()
        self.assertIn(new["name"], self.p_Status.text())
        self.p_Cancel.click()
        self.assertEqual(self.entry(), new)
        self.p_StageRemove.click()
        self.p_Confirm.click()
        self.assertIsNone(self.entry())
        self.window.undo_action.trigger()
        self.assertEqual(self.entry(), new)
        self.assertEqual(self.state()[-1], before[-1])
