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
                           ("Next", QPushButton), ("Close", QPushButton)):
            widget = self.dialog.findChild(kind, "engravingRecipePair" + name)
            self.assertIsNotNone(widget, name)
            setattr(self, "w_" + name, widget)

    def fixture(self, base=(0, 0), reverse=False, **kwargs):
        return cases.EngravingRecipePairTests.fixture(self, base, reverse, **kwargs)[0]

    def state(self):
        return cases.EngravingRecipePairTests.state(self)

    def read_mcp(self, request, **extra):
        def invoke(workspace, name, args):
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def call():
            with patch("engraving.mcp_bridge.request_tool", side_effect=invoke) as bridge:
                result = await make_server(self.workspace).call_tool("preview_engraving_recipe_pair", request | extra)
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
