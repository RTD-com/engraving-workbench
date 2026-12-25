"""Real Qt form and registered MCP share an explicitly authored R12 split-rim pair."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea

from engraving.engraving_recipe import SPLIT_CONVEX_PAIR_KIND
from engraving.machining_setup import OFFLINE_TRIAL_SOURCE
import test_engraving_recipe_pair_desktop as desktop
import test_s18_r12_split_convex_pair as core
import test_s18_recipe_pair_builder_desktop as legacy_builder

_KIND = SPLIT_CONVEX_PAIR_KIND
_PREPARE = "prepare_engraving_recipe_pair"
_PREVIEW = "preview_engraving_recipe_pair"


class R12SplitConvexPairDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    open = desktop.EngravingRecipePairDesktopTests.open
    state = desktop.EngravingRecipePairDesktopTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp
    read_rows = desktop.EngravingRecipePairDesktopTests.read_rows
    input = desktop.EngravingRecipePairDesktopTests.input

    def tool(self, name, arguments):
        if name == "import_dxf":
            # Import mutates the actual widget's document on the Qt thread;
            # all review and pagination comparisons use the registered MCP route.
            return self.c.import_dxf(**(arguments | {"path": self.workspace / arguments["path"]}))
        return self.read_mcp(arguments, tool=name)

    fixture = core.R12SplitConvexPairTests.fixture
    builder = legacy_builder.S18PairBuilderDesktopTests.builder
    widget = legacy_builder.S18PairBuilderDesktopTests.widget
    click = legacy_builder.S18PairBuilderDesktopTests.click
    params = legacy_builder.S18PairBuilderDesktopTests.params

    def setup_pair(self, *, far=False):
        original, _, other = self.fixture(mirror=far)
        trace = next(row for row in original["operations"] if row["kind"] == "on_line")
        rim = next(row for row in original["operations"] if row["kind"] == _KIND)
        for row in (trace, rim):
            recipe = row["recipe"]
            recipe["sources"] = dict.fromkeys(recipe["sources"], OFFLINE_TRIAL_SOURCE)
        rim["recipe"].pop("feed_mm_min")
        original["assignments"] = [{"entity_id": row["entity_id"], "role": "pocket"} for row in rim["edges"]]
        original["assignments"] += [{"entity_id": key, "role": "on_line"} for key in trace["recipe"]["entity_ids"]]
        self.c.select_entities([other, rim["edges"][-1]["entity_id"]])
        return original, trace, rim

    def form(self, original, trace, rim, *, far):
        self.builder()
        self.dialog.resize(825, 460)
        edge_count = self.widget("EdgeCount", QComboBox)
        self.assertFalse(edge_count.isVisible())
        mode = self.widget("Mode", QComboBox)
        self.assertEqual(mode.currentIndex(), -1)
        mode.setCurrentIndex(mode.findData(_KIND))
        self.assertTrue(edge_count.isVisible())
        self.assertEqual(edge_count.currentIndex(), -1)
        self.assertFalse(self.widget("Outer", QComboBox).isVisible())
        self.assertFalse(self.widget("Island", QComboBox).isVisible())
        self.widget("Order", QComboBox).setCurrentIndex(int(far))
        for key in trace["recipe"]["entity_ids"]:
            picker = self.widget("TracePicker", QComboBox)
            picker.setCurrentIndex(picker.findData(key))
            self.click("TraceAdd")
        if far:
            edge_count.setCurrentIndex(edge_count.findData(16))
            last = self.widget("Reverse16", QComboBox)
            scroll = self.widget("Scroll", QScrollArea)
            self.app.processEvents()  # Lay out the newly visible rows before scrolling.
            self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
            scroll.ensureWidgetVisible(last, 8, 8)
            self.app.processEvents()
            self.assertTrue(scroll.viewport().rect().contains(last.mapTo(scroll.viewport(), last.rect().center())))
            self.assertEqual(last.currentIndex(), -1)
            self.widget("Edge16", QComboBox).setEditText(rim["edges"][0]["entity_id"])
            last.setCurrentIndex(last.findData(True))
        edge_count.setCurrentIndex(edge_count.findData(len(rim["edges"])))
        self.assertFalse(self.widget("Edge16", QComboBox).currentText())
        for i, edge in enumerate(rim["edges"], 1):
            pick = self.widget(f"Edge{i}", QComboBox)
            reverse = self.widget(f"Reverse{i}", QComboBox)
            self.assertEqual(pick.currentIndex(), -1)
            self.assertEqual(reverse.currentIndex(), -1)
            self.assertGreaterEqual(pick.findData(edge["entity_id"]), 0)
            pick.setCurrentIndex(pick.findData(edge["entity_id"]))
            reverse.setCurrentIndex(reverse.findData(edge["reverse"]))
        self.params(original)

    def load_form(self, expected):
        self.click("Prepare")
        self.assertTrue(self.widget("Use").isEnabled(), self.widget("Report", QPlainTextEdit).toPlainText())
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.click("Use")
        self.assertEqual(json.loads(self.w_Input.toPlainText()), expected)
        self.assertFalse(self.w_Calculate.isEnabled())
        self.w_Inspect.click()
        self.assertTrue(self.w_Calculate.isEnabled(), self.w_Status.text())
        self.assertIn("尚未计算刀路", self.w_Status.text())

    def pane(self, suffix, kind=QPushButton):
        w = self.dialog.findChild(kind, "engravingRecipePair" + suffix)
        self.assertIsNotNone(w)
        return w

    def check_live(self, *, far):
        original, trace, rim = self.setup_pair(far=far)
        before, transform = self.state(), self.window.canvas.transform()
        handoff = self.read_mcp(original, tool=_PREPARE)["handoff"]
        self.form(original, trace, rim, far=far)
        with (patch.object(self.c, _PREPARE, wraps=self.c.prepare_engraving_recipe_pair) as prepare,
              patch.object(self.c, "_engraving_recipe_pair_snapshot", wraps=self.c._engraving_recipe_pair_snapshot) as trial):
            self.load_form(handoff)
            self.assertEqual(prepare.call_count, 2)
            prepare.assert_called_with(original["assignments"], original["operations"], **self.c.guard())
            trial.assert_not_called()
            self.assertFalse(self.pane("CopyPreset").isEnabled())
            self.w_Calculate.click()
            trial.assert_called_once_with(**handoff)
            first = self.read_rows()
            self.assertTrue(first, self.w_Status.text())
            self.assertEqual(self.w_Tabs.currentIndex(), 1)
            self.assertFalse(self.w_EngInspect.isEnabled())
            layer_pick = self.pane("ReviewLayer", QComboBox)
            trace_index, rim_index = (1, 0) if far else (0, 1)
            self.w_Operation.setCurrentIndex(trace_index)
            self.assertFalse(layer_pick.isVisible())
            trace_steps = self.read_rows()
            self.assertEqual({row["sweep_deg"] < 0 for row in trace_steps if row["type"] == "arc"}, {True, False})
            self.assertIn(trace["recipe"]["frame"]["frame_id"], self.w_OperationInfo.text())
            self.assertIn(trace["recipe"]["tool"]["tool_id"], self.w_OperationInfo.text())
            self.w_Operation.setCurrentIndex(rim_index)
            rim_steps = self.read_rows()
            self.assertTrue(layer_pick.isVisible())
            self.assertEqual(layer_pick.count(), 3)
            self.assertIn(rim["recipe"]["frame"]["frame_id"], self.w_OperationInfo.text())
            self.assertIn(rim["recipe"]["tool"]["tool_id"], self.w_OperationInfo.text())
            self.assertIn("只是动作锚点", self.w_OperationInfo.text())
            self.assertTrue(self.w_Next.isEnabled())
            page_size = desktop.PAGE_SIZE
            self.w_Next.click()
            next_steps = self.read_rows()
            self.assertEqual(next_steps[0]["index"], page_size)
            layer_pick.setCurrentIndex(2)
            layer_pick.activated.emit(2)
            step = self.read_rows()[self.w_Table.currentRow()]
            self.assertEqual((step["motion"], step["path_ref"]), ("cut", [2, 0]))
            detail = self.w_Detail.toPlainText()
            self.assertIn("清料第 3 层 · 扫描行 1", detail)
            trial.assert_called_once_with(**handoff)

        result = self.read_mcp(handoff, limit=page_size)
        digest = result["batch_hash"]
        self.assertIn(digest, self.w_Summary.toPlainText())
        self.assertEqual(first, result["page"]["steps"])
        for i, offset, rows in ((trace_index, 0, trace_steps), (rim_index, 0, rim_steps),
                                (rim_index, page_size, next_steps)):
            page = self.read_mcp(handoff, operation_index=i, offset=offset, limit=page_size, batch_hash=digest)
            self.assertEqual(rows, page["page"]["steps"])
        summary = result["operations"][rim_index]
        witness = summary["scan_rows"][0]
        self.assertNotIn("pocket_id", summary)
        self.assertEqual(summary["source_edges"], rim["edges"])
        for label, indices in (("起点限制原边", witness["start_edge_indices"]),
                               ("末点限制原边", witness["end_edge_indices"])):
            block = detail.split(label + "：", 1)[1].split("。", 1)[0].split("；", 1)[0]
            for i in indices:
                edge = rim["edges"][i]
                self.assertIn(edge["entity_id"], block)
                self.assertIn("反向" if edge["reverse"] else "沿原方向", block)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.window.canvas.transform(), transform)
        for tab, prefix in (("工程已核方案", "Plan"), ("混合双岛已核方案", "MixedPlan")):
            i = next(i for i in range(self.w_Tabs.count()) if self.w_Tabs.tabText(i) == tab)
            self.w_Tabs.setCurrentIndex(i)
            self.pane(prefix + "Inspect").click()
            self.pane(prefix + "Name", QLineEdit).setText("不可存入的临时清料")
            self.assertFalse(self.pane(prefix + "StageSave").isEnabled())
        self.assertEqual(self.state(), before)

    def test_near_no_json_reaches_real_paged_actions_with_both_arc_signs(self):
        self.check_live(far=False)

    def test_mirrored_far_clear_first_and_compact_edge_rows_reachable(self):
        self.check_live(far=True)

    def test_bad_role_wrong_edge_order_late_collapse_and_bad_pagination_are_atomic(self):
        original, trace, rim = self.setup_pair()
        before = self.state()
        handoff = self.read_mcp(original, tool=_PREPARE)["handoff"]
        self.form(original, trace, rim, far=False)
        first_edge, last = rim["edges"][0], rim["edges"][-1]
        field = self.widget(f"Reverse{len(rim['edges'])}", QComboBox)
        field.setCurrentIndex(-1)
        self.click("Prepare")
        self.assertIn("方向", self.widget("Status", QLabel).text())
        field.setCurrentIndex(field.findData(not last["reverse"]))
        self.click("Prepare")
        self.assertFalse(self.widget("Use").isEnabled())
        field.setCurrentIndex(field.findData(last["reverse"]))
        key = self.widget("Edge1", QComboBox)
        key.setEditText(rim["edges"][1]["entity_id"])
        self.click("Prepare")
        self.assertIn("同一原对象", self.widget("Status", QLabel).text())
        key.setEditText(first_edge["entity_id"])
        self.load_form(handoff)
        self.w_Calculate.click()
        self.assertTrue(self.read_rows())

        # The first lane is valid, but a corrupted last scan never leaves the first lane on screen.
        fetch = self.c._page_engraving_recipe_pair

        def late_corrupt(*args, **kw):
            result = fetch(*args, **kw)
            result["operations"][1]["scan_rows"][-1]["end_edge_indices"] = [-1]
            return result

        with patch.object(self.c, "_page_engraving_recipe_pair", side_effect=late_corrupt):
            self.w_Operation.setCurrentIndex(1)
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertEqual(self.read_rows(), [])
        self.assertIn("整组未显示", self.w_Status.text())

        bad = deepcopy(handoff)
        bad["assignments"][0]["role"] = "hold"
        self.input(bad)
        self.w_Inspect.click()
        self.assertFalse(self.w_Calculate.isEnabled())
        self.assertIn("第 2 道", self.w_Status.text())

        tight = deepcopy(original)
        tight["operations"][1]["recipe"]["tool"]["diameter_mm"] = 96.
        late = self.read_mcp(tight, tool=_PREPARE)["handoff"]
        self.input(late)
        self.w_Inspect.click()
        with patch.object(self.c, "_engraving_recipe_toolpath_snapshot", wraps=self.c._engraving_recipe_toolpath_snapshot) as trace:
            self.w_Calculate.click()
            trace.assert_called_once()
        self.assertEqual(self.read_rows(), [])
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertIn("第 2 道", self.w_Status.text())
        self.assertEqual(self.state(), before)

    def test_form_aba_selection_and_hidden_late_result_never_revive_old_actions(self):
        original, trace, rim = self.setup_pair()
        before = self.state()
        handoff = self.read_mcp(original, tool=_PREPARE)["handoff"]
        self.form(original, trace, rim, far=False)
        self.load_form(handoff)
        self.w_Calculate.click()
        self.assertTrue(self.read_rows())
        self.w_Tabs.setCurrentIndex(5)
        direction = self.widget("Reverse1", QComboBox)
        first = direction.currentIndex()
        direction.setCurrentIndex(1-first)
        direction.setCurrentIndex(first)
        self.assertEqual(self.read_rows(), [])
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertFalse(self.widget("Use").isEnabled())
        self.w_Tabs.setCurrentIndex(0)
        snapshot = self.c._engraving_recipe_pair_snapshot
        self.w_Inspect.click()

        def hidden(*args, **kw):
            result = snapshot(*args, **kw)
            self.dialog.hide()
            self.app.processEvents()
            self.dialog.show()
            self.app.processEvents()
            return result

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=hidden):
            self.w_Calculate.click()
        self.assertEqual(self.read_rows(), [])
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertEqual(before, self.state())
        self.w_Inspect.click()
        self.w_Calculate.click()
        self.assertTrue(self.read_rows())
        previous = self.c.document.selection
        self.c.select_entities([])
        self.c.select_entities(list(previous))
        self.app.processEvents()
        self.assertEqual(self.read_rows(), [])
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertFalse(self.w_Calculate.isEnabled())
        self.assertEqual(self.c.document.selection, previous)


if __name__ == "__main__":
    unittest.main()
