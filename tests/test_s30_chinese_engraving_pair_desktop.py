"""Real Chinese task QAction → edited receipt rows → read-only pair together."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QPushButton, QScrollArea

from engraving.chinese_edit_engraving_pair_panel import PREFIX, TAB_TITLE
from engraving.engraving_recipe_pair_panel import PAGE_SIZE
from engraving.machining_setup import OFFLINE_TRIAL_SOURCE
import test_s18_r12_split_convex_pair as r12
import test_s18_recipe_pair_builder_desktop as builder
import test_s30_chinese_edit_desktop as s30
from test_s30_chinese_edit_task import confirmed, moving, receipt, role

_PREPARE = "prepare_chinese_edit_engraving_pair"
_PREVIEW = "preview_chinese_edit_engraving_pair"


class ChineseEngravingPairDesktopTests(unittest.TestCase):
    setUpClass = classmethod(s30.ChineseEditDesktopTests.setUpClass.__func__)
    setUp, dispose, open, action, mcp, load, state = (
        s30.ChineseEditDesktopTests.__dict__[name] for name in ("setUp", "dispose", "open", "action", "mcp", "load", "state"))
    fixture = r12.R12SplitConvexPairTests.fixture
    params = builder.S18PairBuilderDesktopTests.params

    def tool(self, name, args):
        if name == "import_dxf":
            return self.c.import_dxf(**(args | {"path": self.workspace / args["path"]}))
        return self.mcp(name, args)["result"]

    def widget(self, suffix, kind):
        found = self.pair.findChild(kind, PREFIX + suffix)
        self.assertIsNotNone(found, suffix)
        return found

    def edited(self, far):
        raw, _, unused_circle = self.fixture(mirror=far)
        also = next(row for row in raw["operations"] if row["kind"] == "on_line")["recipe"]["entity_ids"]
        self.arc, supplement = also
        region = next(row for row in raw["operations"] if row["kind"] == r12._KIND)
        keys = [edge["entity_id"] for edge in region["edges"]]
        self.c.select_entities([keys[-1], unused_circle])
        for row in raw["operations"]:
            recipe = row["recipe"]
            recipe["sources"] = dict.fromkeys(recipe["sources"], OFFLINE_TRIAL_SOURCE)
            recipe.pop("feed_mm_min", None)
        text = "；".join([moving(self.arc, "+.25", "-.5"), role(self.arc, "沿线"),
                        *(moving(key, "-.5", "+.75") for key in keys)])
        self.dialog, self.panel = self.open()
        self.dialog.resize(975, 570)
        self.pair = self.panel.engraving
        self.assertFalse(self.panel.engraving_button.isEnabled())
        self.load(self.panel, text)
        self.assertIsNotNone(self.panel.preview)
        self.assertFalse(self.panel.engraving_button.isEnabled())  # Not a preview or candidate.
        self.panel.confirm_button.click()
        result = self.panel.result
        self.assertTrue(result["changed"])
        self.assertEqual(self.c.document.selection, (keys[-1], unused_circle))
        self.assertTrue(self.panel.engraving_button.isEnabled())
        self.panel.engraving_button.click()
        self.app.processEvents()
        self.assertEqual(self.panel.tabs.tabText(self.panel.tabs.currentIndex()), TAB_TITLE)
        self.assertIs(self.panel.tabs.currentWidget(), self.pair)
        self.assertEqual(self.pair.order.currentIndex(), -1)
        self.assertEqual(self.pair.edge_count.currentIndex(), -1)
        self.assertEqual(self.pair.trace_picker.currentIndex(), -1)
        self.assertFalse(self.pair.trace_picker.currentText())
        self.assertFalse(self.pair.calculate.isEnabled())
        self.assertTrue(all(not field.text() for recipe in self.pair.recipes.values() for field in recipe.fields.values()))
        self.assertTrue(all(not recipe.source.isChecked() for recipe in self.pair.recipes.values()))
        actual_rows = {row["entity_id"]: i for i, row in enumerate(result["entities"])}
        self.pair.order.setCurrentIndex(int(far))
        self.pair.edge_count.setCurrentIndex(self.pair.edge_count.findData(len(keys)))
        self.pair.trace_picker.setCurrentIndex(self.pair.trace_picker.findData({"result_entity_index": actual_rows[self.arc]}))
        self.assertIn("实际变化", self.pair.trace_picker.currentText())
        self.widget("TraceAdd", QPushButton).click()
        self.pair.trace_picker.setEditText(supplement)
        self.widget("TraceAdd", QPushButton).click()
        self.assertEqual(self.pair.tracing.count(), 2)
        for i, edge in enumerate(region["edges"], 1):
            pick, reverse = (self.widget(f"{kind}{i}", QComboBox) for kind in ("Edge", "Reverse"))
            row = {"result_entity_index": actual_rows[edge["entity_id"]]}
            self.assertGreaterEqual(pick.findData(row), 0)
            self.assertEqual(reverse.currentIndex(), -1)
            pick.setCurrentIndex(pick.findData(row))
            reverse.setCurrentIndex(reverse.findData(edge["reverse"]))
        self.params(raw)
        ops = []
        for lane in raw["operations"]:
            if lane["kind"] == "on_line":
                ops.append(dict(kind="on_line", sources=[{"result_entity_index": actual_rows[self.arc]},
                                                        {"entity_id": supplement}],
                                recipe={k: v for k, v in lane["recipe"].items() if k != "entity_ids"}))
            else:
                ops.append(dict(kind=r12._KIND, recipe=lane["recipe"], edges=[
                    {"result_entity_index": actual_rows[edge["entity_id"]], "reverse": edge["reverse"]}
                    for edge in lane["edges"]]))
        return receipt(result) | {"spec": {"operations": ops}}

    def check_parity(self, far):
        args = self.edited(far)
        before = self.state()
        review = self.pair.review
        prepared = self.tool(_PREPARE, args)
        self.assertEqual(prepared["status"], "ready_for_preview")
        query = args | {"handoff_hash": prepared["handoff_hash"], "limit": PAGE_SIZE}
        expected = self.tool(_PREVIEW, query)
        first, second = expected["operations"]
        self.assertNotEqual(first["frame"]["frame_id"], second["frame"]["frame_id"])
        self.assertNotEqual(first["tool"]["diameter_mm"], second["tool"]["diameter_mm"])
        with (patch.object(self.c, _PREPARE, wraps=self.c.prepare_chinese_edit_engraving_pair) as inspect,
              patch.object(self.c, "_engraving_recipe_pair_snapshot", wraps=self.c._engraving_recipe_pair_snapshot) as run):
            self.pair.prepare.click()
            inspect.assert_called_once_with(**args)
            run.assert_not_called()
            self.assertIn("实际变化", self.pair.report.toPlainText())
            self.assertIn("补充原 ID", self.pair.report.toPlainText())
            self.assertIn("尚未计算刀路", self.pair.report.toPlainText())
            self.assertEqual(review.table.rowCount(), 0)
            self.pair.calculate.click()
            run.assert_called_once()
            self.assertEqual(review.snapshot[1], {k: v for k, v in expected.items() if k != "page"})
            self.assert_page(expected)
            rim_index, trace_index = ((0, 1) if far else (1, 0))
            next_page = self.tool(_PREVIEW, query | {"operation_index": rim_index, "offset": PAGE_SIZE,
                                                    "review_hash": expected["review_hash"]})
            # The independent registered request computes once; the two UI moves do not.
            before_paging = run.call_count
            review.operation.setCurrentIndex(rim_index)
            review.next.click()
            self.assert_page(next_page)
            cut = next(i for i, row in enumerate(next_page["page"]["steps"]) if row["motion"] == "cut")
            review.table.selectRow(cut)
            self.assertIn("起点限制原边", review.detail.toPlainText())
            self.assertIn("末点限制原边", review.detail.toPlainText())
            self.assertGreater(review.layer.count(), 1)
            review.layer.activated.emit(1)
            self.assertIn("清料第 2 层", review.detail.toPlainText())
            review.operation.setCurrentIndex(trace_index)
            angles = {self.page_row(i)["sweep_deg"] < 0 for i in range(review.table.rowCount())
                      if self.page_row(i)["motion"] == "cut" and self.page_row(i)["type"] == "arc"}
            self.assertEqual(angles, {True, False})
            self.assertEqual(run.call_count, before_paging)
        self.assertEqual(self.state(), before)

    def test_actual_qt_near_real_receipt_and_independent_mcp_layers(self):
        self.check_parity(False)

    def test_actual_qt_mirrored_far_reversed_lane_order_and_compact_scroll(self):
        self.check_parity(True)
        self.pair.invalidate()
        self.pair.edge_count.setCurrentIndex(self.pair.edge_count.findData(16))
        last = self.widget("Reverse16", QComboBox)
        scroll = self.widget("Scroll", QScrollArea)
        self.app.processEvents()
        scroll.ensureWidgetVisible(last, 8, 8)
        self.app.processEvents()
        self.assertTrue(scroll.viewport().rect().contains(last.mapTo(scroll.viewport(), last.rect().center())))

    def page_row(self, index):
        return self.pair.review.table.item(index, 0).data(Qt.ItemDataRole.UserRole)

    def assert_page(self, expected):
        self.assertEqual([self.page_row(i) for i in range(self.pair.review.table.rowCount())], expected["page"]["steps"])

    def assert_empty(self):
        self.assertIsNone(self.pair.review.snapshot)
        self.assertEqual(self.pair.review.table.rowCount(), 0)
        self.assertFalse(self.pair.views.isTabEnabled(2))
        self.assertFalse(self.pair.calculate.isEnabled())

    def test_missing_and_wrong_id_still_no_calc_then_late_bad_tail_never_first_lane(self):
        self.edited(False)
        before = self.state()
        dia = self.pair.recipes[r12._KIND].fields["Diameter"]
        value = dia.text()
        dia.clear()
        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=AssertionError("no path")):
            self.pair.prepare.click()
            self.assertIn("刀径", self.pair.report.toPlainText())
            self.assert_empty()
            self.pair.calculate.clicked.emit()
            pick = self.widget("Edge1", QComboBox)
            original = pick.currentIndex()
            pick.setEditText(self.panel.result["entities"][pick.itemData(original)["result_entity_index"]]["entity_id"])
            self.pair.prepare.click()
            self.assertIn("请用其结果行号", self.pair.status.text())
            pick.setCurrentIndex(-1)
            pick.setCurrentIndex(original)
        dia.setText(value)
        self.pair.prepare.click()
        original = self.c._engraving_recipe_pair_snapshot

        def bad_tail(*a, **kw):
            (first, second), summary = original(*a, **kw)
            final = second.steps[-1]
            corrupted = replace(final, end=(final.end[0]+.125, *final.end[1:]))
            return (first, replace(second, steps=(*second.steps[:-1], corrupted))), summary

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=bad_tail):
            self.pair.calculate.click()
        self.assertIn("PREVIEW_MISMATCH", self.pair.status.text())
        self.assert_empty()
        self.assertEqual(self.state(), before)

    def test_bad_page_hide_and_control_aba_do_not_restore_old_results(self):
        self.edited(False)
        before = self.state()
        self.pair.prepare.click()
        self.pair.calculate.click()
        self.pair.review.operation.setCurrentIndex(1)
        pager = self.c._page_engraving_recipe_pair

        def bad_page(*a, **kw):
            report = pager(*a, **kw)
            report["page"]["steps"][-1]["start_mm"][0] += .5
            return report

        with patch.object(self.c, "_page_engraving_recipe_pair", side_effect=bad_page):
            self.pair.review.next.click()
        self.assertIn("PREVIEW_MISMATCH", self.pair.status.text())
        self.assert_empty()

        self.pair.prepare.click()
        original = self.c._engraving_recipe_pair_snapshot

        def edit_and_return(*a, **kw):
            report = original(*a, **kw)
            field = self.pair.recipes["on_line"].fields["Depth"]
            value = field.text()
            field.setText(".125")
            field.setText(value)
            return report

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=edit_and_return):
            self.pair.calculate.click()
        self.assert_empty()
        self.pair.prepare.click()

        def hide_and_return(*a, **kw):
            outcome = original(*a, **kw)
            self.dialog.hide()
            self.dialog.show()
            return outcome

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=hide_and_return):
            self.pair.calculate.click()
        self.assert_empty()
        self.pair.prepare.click()
        self.pair.calculate.click()
        self.panel.tabs.setCurrentWidget(self.panel.edit_page)
        self.panel.engraving_button.click()
        self.assert_empty()
        self.assertEqual(self.state(), before)

    def test_other_receipt_at_same_revision_retires_old_pair(self):
        self.edited(True)
        self.pair.prepare.click()
        self.pair.calculate.click()
        before = self.c.document.revision, self.c.document.selection_epoch
        self.panel.tabs.setCurrentWidget(self.panel.edit_page)
        self.panel.engraving_button.click()
        self.pair.prepare.click()
        self.pair.calculate.click()

        # A no-op from another real caller replaces the receipt without any new revision or selection.
        text = role(self.arc, "沿线")
        found = self.c.resolve_chinese_edit_task(text, **self.c.guard())
        requested = self.c.preview_chinese_edit_task(text, found["resolution_hash"], **self.c.guard(),
                                                     expected_selection_epoch=found["selection_epoch"], choices=[])
        self.assertFalse(self.c.confirm_chinese_edit_task(**confirmed(requested))["changed"])
        self.assertEqual((self.c.document.revision, self.c.document.selection_epoch), before)
        self.pair.review.operation.setCurrentIndex(1)
        self.panel._poll()
        self.assert_empty()
        self.assertFalse(self.panel.engraving_button.isEnabled())
        self.assertIs(self.panel.tabs.currentWidget(), self.panel.edit_page)

    def test_real_native_selection_aba_never_recovers_receipt_or_queued_page(self):
        self.edited(False)
        self.pair.prepare.click()
        self.pair.calculate.click()
        selected = list(self.c.document.selection)
        self.c.select_entities([self.arc])
        self.c.select_entities(selected)
        self.app.processEvents()
        self.pair.review.next.clicked.emit()
        self.assert_empty()
        self.assertFalse(self.panel.engraving_button.isEnabled())
        self.assertEqual(list(self.c.document.selection), selected)
