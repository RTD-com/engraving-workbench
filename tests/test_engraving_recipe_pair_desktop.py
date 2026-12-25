"""Desktop handoff and frozen action review through the machining menu."""

import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPlainTextEdit, QPushButton, QTabWidget, QTableWidget
from shiboken6 import isValid

from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.engraving_recipe_pair_panel import MAX_INPUT_BYTES, MENU_TITLE, PAGE_SIZE
from engraving.engraving_region_panel import MENU_TITLE as REGION_REVIEW_TITLE
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_engraving_recipe_pair as cases


class EngravingRecipePairDesktopTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "control.txt").write_text("unchanged", encoding="utf-8")
        self.window = WorkbenchWindow(self.workspace)
        self.window.show()
        self.c = self.window.commands
        self.app.processEvents()
        self.addCleanup(self.close_window)

    def close_window(self):
        if isValid(self.window):
            self.window.hide()
            self.window.deleteLater()
            self.app.processEvents()

    def open(self):
        next(action for action in self.window.actions() if action.text() == MENU_TITLE).trigger()
        self.app.processEvents()
        self.dialog = self.window._operation_form
        self.assertEqual(self.dialog.objectName(), "engravingRecipePairDialog")
        for name, kind in (("Input", QPlainTextEdit), ("Tabs", QTabWidget), ("Inspect", QPushButton),
                           ("Calculate", QPushButton), ("Status", QLabel), ("Summary", QPlainTextEdit),
                           ("Operation", QComboBox), ("OperationInfo", QLabel), ("Table", QTableWidget),
                           ("Detail", QPlainTextEdit), ("Page", QLabel), ("Previous", QPushButton),
                           ("Next", QPushButton), ("EngInspect", QPushButton), ("EngStatus", QLabel),
                           ("EngReport", QPlainTextEdit), ("Close", QPushButton)):
            widget = self.dialog.findChild(kind, "engravingRecipePair" + name)
            self.assertIsNotNone(widget, name)
            setattr(self, "w_" + name, widget)

    def fixture(self, base=(0, 0), reverse=False, **kwargs):
        return cases.EngravingRecipePairTests.fixture(self, base, reverse, **kwargs)[0]

    def state(self):
        return cases.EngravingRecipePairTests.state(self)

    def read_mcp(self, request, *, tool="preview_engraving_recipe_pair", **extra):
        def invoke(workspace, name, args):
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def call():
            with patch("engraving.mcp_bridge.request_tool", side_effect=invoke) as bridge:
                result = await make_server(self.workspace).call_tool(tool, request | extra)
                bridge.assert_called_once()
                return result.structured_content["result"]

        return asyncio.run(call())

    def input(self, request):
        self.w_Input.setPlainText(json.dumps(request, ensure_ascii=False))
        self.app.processEvents()

    def read_rows(self):
        return [self.w_Table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(self.w_Table.rowCount())]

    def check_then_compute(self, request):
        self.input(request)
        self.w_Inspect.click()
        self.assertIn("尚未计算", self.w_Status.text())
        self.assertTrue(self.w_Calculate.isEnabled())
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.w_Calculate.click()
        self.app.processEvents()

    def test_actual_menu_typed_pair_matches_mcp_and_keeps_frames_and_action_pages_independent(self):
        for base, reverse, two in (((0, 0), False, False), ((-663_125.75, 516_518.375), True, False),
                                   ((613_121.25, -546_294.5), True, True)):
            with self.subTest(base=base, reverse=reverse, two=two):
                request = self.fixture(base, reverse, two=two)
                result = self.read_mcp(request, limit=PAGE_SIZE)
                digest = result["batch_hash"]
                other_first = self.read_mcp(request, operation_index=1, batch_hash=digest, limit=PAGE_SIZE)
                rectangular_index = 0 if reverse else 1
                rectangular_next = self.read_mcp(request, operation_index=rectangular_index, batch_hash=digest,
                                                 offset=PAGE_SIZE, limit=PAGE_SIZE)
                before = self.state()
                self.open()
                self.assertEqual(self.w_Input.toPlainText(), "")
                self.assertFalse(self.w_Calculate.isEnabled())
                self.assertFalse(self.w_Tabs.isTabEnabled(1))
                self.assertEqual(self.read_rows(), [])
                with patch.object(self.c, "_engraving_recipe_pair_snapshot",
                                  wraps=self.c._engraving_recipe_pair_snapshot) as calculate:
                    self.input(request)
                    calculate.assert_not_called()
                    self.w_Inspect.click()
                    self.assertTrue(self.w_Calculate.isEnabled())
                    calculate.assert_not_called()
                    self.assertEqual(self.read_rows(), [])
                    self.w_Calculate.click()
                    self.assertEqual(self.w_Tabs.currentIndex(), 1)
                    self.assertEqual(self.read_rows(), result["page"]["steps"])
                    self.assertIn(digest, self.w_Summary.toPlainText())
                    summaries = result["operations"]
                    self.assertEqual(self.w_Operation.count(), 2)
                    self.assertIn(summaries[0]["frame"]["frame_id"], self.w_OperationInfo.text())
                    self.assertIn("未知", self.w_OperationInfo.text())
                    self.w_Operation.setCurrentIndex(1)
                    self.assertEqual(self.read_rows(), other_first["page"]["steps"])
                    self.assertIn(summaries[1]["frame"]["frame_id"], self.w_OperationInfo.text())
                    self.assertNotIn(summaries[0]["frame"]["frame_id"], self.w_OperationInfo.text())
                    self.assertTrue(all(str(v) in self.w_OperationInfo.text()
                                        for v in summaries[1]["frame"]["origin_drawing_xy_mm"]))
                    self.w_Operation.setCurrentIndex(rectangular_index)
                    if two:
                        ids = request["operations"][rectangular_index]["island_ids"]
                        self.assertIn("双矩形岛清料", self.w_Operation.currentText())
                        info = self.w_OperationInfo.text()
                        self.assertLess(info.index(ids[0]), info.index(ids[1]))
                    self.assertTrue(self.w_Next.isEnabled())
                    self.w_Next.click()
                    self.assertEqual(self.read_rows(), rectangular_next["page"]["steps"])
                    self.assertIn(f"{PAGE_SIZE+1}–", self.w_Page.text())
                    self.w_Previous.click()
                    self.assertEqual(self.read_rows(), (result if reverse else other_first)["page"]["steps"])
                    self.w_Operation.setCurrentIndex(1 - rectangular_index)
                    arc_index, arc = next((i, row) for i, row in enumerate(self.read_rows()) if row["type"] == "arc")
                    self.w_Table.selectRow(arc_index)
                    self.assertEqual(arc["sweep_deg"], -180)
                    self.assertIn('"sweep_deg": -180', self.w_Detail.toPlainText())
                    self.assertIn(arc["entity_id"], self.w_Detail.toPlainText())
                    self.assertIn(f"{arc['sweep_deg']}°", self.w_Table.item(arc_index, 6).text())
                    self.assertIn(str(arc["center_mm"][0]), self.w_Detail.toPlainText())
                    calculate.assert_called_once()
                self.assertEqual(self.state(), before)
                self.w_Close.click()
                self.app.processEvents()

    def test_bad_inputs_and_late_rectangular_failure_never_show_partial_actions(self):
        request = self.fixture()
        self.open()
        before = self.state()
        raw = json.dumps(request)
        with patch.object(self.c, "_engraving_recipe_pair_snapshot",
                          wraps=self.c._engraving_recipe_pair_snapshot) as calculate:
            for data, hint in (
                ("", "完整"),
                (raw[:-1] + ', "draft_hash": ""}', "不能重复"),
                (raw[:-1] + ', "output_path": "forbidden.obj"}', "只接受"),
                (raw.replace('"expected_revision": '+str(request["expected_revision"]), '"expected_revision": true'),
                 "修订须为整数"),
                (raw.replace('"depth_mm": 1.375', '"depth_mm": 1e-999999999999999999999999999999'), "须有限"),
                (raw.replace('"depth_mm": 1.375', '"depth_mm": Infinity'), "须有限"),
                (raw.replace('"trial-stock"', '"\\ud800"'), "完整"),
                (" " * (MAX_INPUT_BYTES+1), "256 KiB"),
            ):
                with self.subTest(hint=hint):
                    self.w_Input.setPlainText(data)
                    self.w_Inspect.click()
                    calculate.assert_not_called()
                    self.assertFalse(self.w_Calculate.isEnabled())
                    self.assertFalse(self.w_Tabs.isTabEnabled(1))
                    self.assertIn(hint, self.w_Status.text())

            bad = deepcopy(request)
            row = bad["operations"][1]
            row["recipe"]["tool"]["diameter_mm"] = 13.
            common = {k: value for k, value in bad.items() if k != "operations"}
            opts = dict(recipe=row["recipe"], pocket_id=row["pocket_id"], island_ids=[row["island_id"]],
                        region_hash=row["region_hash"])
            row["recipe_hash"] = self.c.inspect_engraving_region_recipe(**common, **opts)["recipe_hash"]
            self.check_then_compute(bad)
            self.assertFalse(self.w_Tabs.isTabEnabled(1))
            self.assertEqual(self.read_rows(), [])
            self.assertIn("第 2 道", self.w_Status.text())
            self.assertIn("整组未生成", self.w_Status.text())
            self.assertFalse(self.w_Calculate.isEnabled())
            calculate.assert_called_once()
        self.assertEqual(self.state(), before)

    def test_double_rectangle_without_second_id_or_with_narrow_gap_has_no_desktop_page(self):
        request = self.fixture(two=True, narrow=True)
        before = self.state()
        self.open()
        malformed = deepcopy(request)
        malformed["operations"][1]["island_ids"].pop()
        with patch.object(self.c, "_engraving_recipe_pair_snapshot",
                          wraps=self.c._engraving_recipe_pair_snapshot) as calculate:
            self.input(malformed)
            self.w_Inspect.click()
            self.assertIn("两个保留岛 ID", self.w_Status.text())
            self.assertFalse(self.w_Calculate.isEnabled())
            calculate.assert_not_called()
            self.check_then_compute(request)
            calculate.assert_called_once()
            self.assertIn("第 2 道", self.w_Status.text())
            self.assertIn("必须严格分离", self.w_Status.text())
            self.assertFalse(self.w_Tabs.isTabEnabled(1))
            self.assertEqual(self.read_rows(), [])
        self.assertEqual(self.state(), before)

    def test_stale_results_cannot_reappear_on_input_aba_hide_minimize_or_document_edit(self):
        request = self.fixture()
        self.open()
        before = self.state()
        self.check_then_compute(request)
        self.assertTrue(self.read_rows())
        raw = self.w_Input.toPlainText()
        self.w_Input.setPlainText(raw+" ")
        self.w_Input.setPlainText(raw)
        self.assertEqual(self.read_rows(), [])
        self.assertFalse(self.w_Calculate.isEnabled())
        self.assertFalse(self.w_Tabs.isTabEnabled(1))

        calculate = self.c._engraving_recipe_pair_snapshot

        def late(*args, **kwargs):
            result = calculate(*args, **kwargs)
            self.dialog.hide()
            self.app.processEvents()
            return result

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=late):
            self.check_then_compute(request)
        self.dialog.show()
        self.app.processEvents()
        self.assertEqual(self.read_rows(), [])
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.check_then_compute(request)
        self.assertTrue(self.read_rows())
        self.dialog.showMinimized()
        self.app.processEvents()
        self.dialog.showNormal()
        self.app.processEvents()
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertEqual(self.read_rows(), [])
        self.assertEqual(self.state(), before)

        self.check_then_compute(request)
        c = self.c
        eid = request["operations"][0]["recipe"]["entity_ids"][0]
        c.move_entities([eid], (0, .125), **c.guard())
        self.app.processEvents()
        self.assertEqual(self.read_rows(), [])
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertFalse(self.w_Inspect.isEnabled())
        self.assertFalse(self.w_Calculate.isEnabled())
        self.assertEqual(set(p.name for p in self.workspace.iterdir()), {"control.txt"})
        self.w_Close.click()
        self.app.processEvents()
        self.assertIsNone(self.window._operation_form)

    def test_selection_aba_and_real_command_switch_cannot_revive_paired_results(self):
        request = self.fixture()
        before = self.state()
        prior_selection = list(self.c.document.selection)
        self.open()
        self.check_then_compute(request)
        self.assertTrue(self.read_rows())
        self.c.select_entities(request["operations"][0]["recipe"]["entity_ids"])
        self.c.select_entities(prior_selection)
        self.app.processEvents()
        self.assertFalse(self.w_Inspect.isEnabled())
        self.assertFalse(self.w_Calculate.isEnabled())
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertEqual(self.read_rows(), [])
        self.assertEqual(list(self.c.document.selection), prior_selection)

        self.open()  # Fresh command can explicitly use the same independent IDs again.
        self.check_then_compute(request)
        prior = self.dialog
        next(action for action in self.window.actions() if action.text() == REGION_REVIEW_TITLE).trigger()
        self.app.processEvents()
        self.assertIsNot(self.window._operation_form, prior)
        if isValid(prior):
            self.assertEqual(self.read_rows(), [])
        after = self.state()
        self.assertEqual(after[:3], before[:3])
        self.assertEqual(after[4:], before[4:])

    def assert_eng_cleared(self):
        self.assertFalse(self.w_EngInspect.isEnabled())
        self.assertFalse(self.w_Tabs.isTabEnabled(2))
        self.assertEqual(self.w_EngReport.toPlainText(), "")
        self.assertEqual(self.w_EngStatus.text(), "")

    def test_eng_requirements_actual_menu_uses_exact_pair_mcp_and_keeps_action_pages(self):
        name = "inspect_engraving_recipe_pair_eng_requirements"
        for base, reverse, two in (((0, 0), False, False), ((-612_375.25, 503_914.5), True, True)):
            with self.subTest(base=base, reverse=reverse, two=two):
                request = self.fixture(base, reverse, two=two)
                preview = self.read_mcp(request, limit=PAGE_SIZE)
                batch_hash = preview["batch_hash"]
                expected = self.read_mcp(request, tool=name, batch_hash=batch_hash)
                before = self.state()
                self.open()
                self.assert_eng_cleared()
                with patch.object(self.c, name, wraps=getattr(self.c, name)) as inspect:
                    self.w_EngInspect.clicked.emit()
                    self.assert_eng_cleared()
                    self.check_then_compute(request)
                    self.assert_eng_cleared_before_click()
                    inspect.assert_not_called()
                    self.w_EngInspect.click()
                    inspect.assert_called_once_with(**request, batch_hash=batch_hash)
                self.assertEqual(self.w_Tabs.currentIndex(), 2)
                self.assertTrue(self.w_EngReport.isReadOnly())
                self.assertIn("写出仍受阻", self.w_EngStatus.text())
                self.assertIn("未验证可加工", self.w_EngStatus.text())
                text = self.w_EngReport.toPlainText()
                self.assertIn(batch_hash, text)
                self.assertIn(expected["diagnostic_hash"], text)
                headers = ("通用文件格式及控制器缺项", "跨道声明及过渡缺项")
                self.assertLess(text.index(headers[0]), text.index(headers[1]))
                for i, (row, declared) in enumerate(zip(expected["operations"], request["operations"], strict=True)):
                    title = {"on_line": "沿线", cases.MODE: "矩形岛清料", cases.TWO_MODE: "双矩形岛清料"}[declared["kind"]]
                    begin = text.index(f"第 {i+1} 道 · {title}")
                    end = text.index("第 2 道 ·" if i == 0 else headers[0])
                    section = text[begin:end]
                    self.assertIn(f"已有离线设计预览，{row['step_count']} 个动作", section)
                    self.assertIn(row["source_blocker"]["code"], section)
                    self.assertIn(row["source_blocker"]["reason"], section)
                    for condition in row["action_requirements"]:
                        self.assertIn(condition["code"], section)
                        self.assertIn(f"涉及 {condition['affected_count']} 个动作，列出 {len(condition['locations'])} 处",
                                      section)
                        for loc in condition["locations"]:
                            start = "，".join(map(str, loc["start_mm"]))
                            end = "，".join(map(str, loc["end_mm"]))
                            self.assertIn(f"道内动作 {loc['action_index']+1}", section)
                            self.assertIn(f"工件 XYZ ({start}) → ({end}) mm", section)
                general, cross = text.split(headers[0], 1)[1].split(headers[1], 1)
                base_codes = expected["operations"][0]["common_unverified_codes"]
                action_codes = {item["code"] for row in expected["operations"] for item in row["action_requirements"]}
                for requirement in expected["requirements"]:
                    if requirement["code"] in base_codes:
                        self.assertIn(requirement["reason"], general)
                    elif requirement["code"] not in action_codes:
                        self.assertIn(requirement["reason"], cross)
                self.assertIn("ENG_TARGET_COMPATIBILITY_UNVERIFIED", general)
                self.assertIn("ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED", cross)
                self.w_Tabs.setCurrentIndex(1)
                self.assertEqual(self.read_rows(), preview["page"]["steps"])
                self.assertEqual(self.state(), before)
                self.w_Close.click()
                self.app.processEvents()

    def assert_eng_cleared_before_click(self):
        self.assertTrue(self.w_EngInspect.isEnabled())
        self.assertFalse(self.w_Tabs.isTabEnabled(2))
        self.assertEqual(self.w_EngReport.toPlainText(), "")
        self.assertEqual(self.w_EngStatus.text(), "")

    def test_eng_diagnostic_refusal_and_busy_late_result_never_revive_old_report(self):
        request = self.fixture(two=True)
        before = self.state()
        self.open()
        self.check_then_compute(request)
        name = "inspect_engraving_recipe_pair_eng_requirements"
        inspect = getattr(self.c, name)
        self.w_EngInspect.click()
        self.assertTrue(self.w_EngReport.toPlainText())
        self.w_Tabs.setCurrentIndex(1)
        with patch.object(self.c, name, side_effect=WorkbenchError("PREVIEW_MISMATCH", "整组不一致")):
            self.w_EngInspect.click()
        self.assertEqual(self.w_EngReport.toPlainText(), "")
        self.assertIn("未取得整组缺项报告 [PREVIEW_MISMATCH]", self.w_EngStatus.text())
        self.assertTrue(self.read_rows())
        self.w_Tabs.setCurrentIndex(1)

        def late(**kwargs):
            self.assertFalse(self.w_EngInspect.isEnabled())
            self.w_EngInspect.clicked.emit()
            answer = inspect(**kwargs)
            raw = self.w_Input.toPlainText()
            self.w_Input.setPlainText(raw + " ")
            self.w_Input.setPlainText(raw)
            return answer

        with patch.object(self.c, name, side_effect=late) as runner:
            self.w_EngInspect.click()
            runner.assert_called_once()
        self.assert_eng_cleared()
        self.assertFalse(self.w_Tabs.isTabEnabled(1))

        self.check_then_compute(request)

        def hidden(**kwargs):
            answer = inspect(**kwargs)
            self.dialog.hide()
            self.app.processEvents()
            return answer

        with patch.object(self.c, name, side_effect=hidden) as runner:
            self.w_EngInspect.click()
            runner.assert_called_once()
        self.dialog.show()
        self.app.processEvents()
        self.assert_eng_cleared()
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertEqual(self.state(), before)

    def test_eng_diagnostic_report_clears_on_recompute_minimize_revision_and_command_switch(self):
        request = self.fixture()
        control = (self.workspace / "control.txt").read_bytes()
        self.open()
        self.check_then_compute(request)
        self.w_EngInspect.click()
        self.assertTrue(self.w_EngReport.toPlainText())
        self.w_Tabs.setCurrentIndex(0)
        self.w_Calculate.click()
        self.assert_eng_cleared_before_click()
        self.w_EngInspect.click()
        self.dialog.showMinimized()
        self.app.processEvents()
        self.dialog.showNormal()
        self.app.processEvents()
        self.assert_eng_cleared()
        self.check_then_compute(request)
        self.w_EngInspect.click()
        self.assertTrue(self.w_EngReport.toPlainText())
        next(action for action in self.window.actions() if action.text() == REGION_REVIEW_TITLE).trigger()
        self.app.processEvents()
        if isValid(self.dialog):
            self.assert_eng_cleared()
        self.open()
        self.check_then_compute(request)
        self.w_EngInspect.click()
        self.assertTrue(self.w_EngReport.toPlainText())
        doc = self.c.document
        selection = list(doc.selection)
        self.c.select_entities([])
        self.c.select_entities(selection)
        self.app.processEvents()
        self.assert_eng_cleared()
        self.open()
        self.check_then_compute(request)
        self.w_EngInspect.click()
        eid = request["operations"][0]["recipe"]["entity_ids"][0]
        self.c.move_entities([eid], (.125, 0), **self.c.guard())
        self.app.processEvents()
        self.assert_eng_cleared()
        self.assertEqual([p.name for p in self.workspace.iterdir()], ["control.txt"])
        self.assertEqual((self.workspace / "control.txt").read_bytes(), control)
