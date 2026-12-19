"""Actual no-JSON form on authored R12, using the original two independent lanes."""

from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QPushButton

from engraving.mcp_bridge import make_server
import test_engraving_recipe_pair_desktop as desktop
import test_s18_mixed_linear_islands_recipe as regional
import test_s18_r12_l_recipe_pair as registered
import test_s18_r12_mixed_island_pair as mixed
import test_s18_recipe_pair_builder_desktop as form


class MixedIslandPairBuilderTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    open = desktop.EngravingRecipePairDesktopTests.open
    state = regional.S18MixedLinearIslandsRecipeTests.state
    read_rows = desktop.EngravingRecipePairDesktopTests.read_rows
    tool = registered.S18R12LRecipePairTests.tool
    builder = form.S18PairBuilderDesktopTests.builder
    widget = form.S18PairBuilderDesktopTests.widget
    click = form.S18PairBuilderDesktopTests.click
    targets = form.S18PairBuilderDesktopTests.targets
    params = form.S18PairBuilderDesktopTests.params

    def import_drawing(self, *, far=False):
        self.server = make_server(self.workspace)
        raw, _, (l_id, rect_id) = mixed.fixture(self, far=far)
        trace = next(row["recipe"]["entity_ids"] for row in raw["operations"] if row["kind"] == "on_line")
        rim = raw["operations"][int(not far)]["pocket_id"]
        ids = {"Rim": rim, "L": l_id, "Rectangle": rect_id, **dict(zip(("Arc", "Bulge", "Line"), trace, strict=True))}
        order = ("L", "Rectangle") if far else ("Rectangle", "L")
        self.c.select_entities([ids["Rim"], ids["L"]])
        return raw, ids, order

    def test_native_two_shape_source_and_frozen_layer_evidence_match_mcp_both_orders(self):
        for far in (False, True):
            with self.subTest(far=far):
                raw, ids, order = self.import_drawing(far=far)
                ready = self.tool(mixed._PREPARE, raw)
                lane = int(not far)
                handoff = ready["handoff"]
                self.assertEqual(ready["operations"][lane]["mixed_island_source"], {
                    "region_hash": handoff["operations"][lane]["region_hash"],
                    "islands": [{"entity_id": ids[key], "shape": "rectangle" if key == "Rectangle" else "orthogonal_l"}
                                for key in order],
                })
                self.assertNotIn("mixed_island_source", handoff["operations"][lane])
                self.assertNotIn("mixed_island_source", ready["operations"][1-lane])
                before = self.state()
                self.builder()
                for name in ("Order", "Mode", "Outer", "Island", "Island2"):
                    self.assertFalse(self.widget(name, QComboBox).currentText())
                self.assertEqual(self.widget("TraceList", QListWidget).count(), 0)
                self.assertFalse(self.widget("RegionTrialSource", QCheckBox).isChecked())
                self.assertFalse(self.widget("TraceDiameter", QLineEdit).text())
                self.targets(ids, reverse=far, mode=mixed._MODE, islands=order)
                self.assertTrue(self.widget("Island2", QComboBox).isVisible())
                self.assertIn("不会重排", self.widget("ModeNote", QLabel).text())
                self.params(raw)
                with (patch.object(self.c, mixed._PREPARE, wraps=self.c.prepare_engraving_recipe_pair) as prepare,
                      patch.object(self.c, "_engraving_recipe_pair_snapshot",
                                   wraps=self.c._engraving_recipe_pair_snapshot) as calculate):
                    self.click("Prepare")
                    prepare.assert_called_once_with(raw["assignments"], raw["operations"], **self.c.guard())
                    report = self.widget("Report", QPlainTextEdit).toPlainText()
                    for i, key in enumerate(order, 1):
                        shape = "原矩形岛" if key == "Rectangle" else "原正交 L 岛"
                        self.assertIn(f'保留岛 {i} 原 ID "{ids[key]}"（{shape}）', report)
                    self.assertEqual(self.w_Input.toPlainText(), "")
                    clipboard = Mock()
                    with patch("engraving.engraving_recipe_pair_builder.QApplication",
                               SimpleNamespace(clipboard=lambda: clipboard)):
                        self.click("Copy")
                    clipboard.setText.assert_called_once()
                    self.assertEqual(json.loads(clipboard.setText.call_args.args[0]), handoff)
                    self.click("Use")
                    self.assertEqual(json.loads(self.w_Input.toPlainText()), handoff)
                    self.assertFalse(self.w_Calculate.isEnabled())
                    self.w_Inspect.click()
                    self.assertTrue(self.w_Calculate.isEnabled())
                    self.assertFalse(self.dialog.findChild(QPushButton, "engravingRecipePairCopyPreset").isEnabled())
                    calculate.assert_not_called()
                    self.w_Calculate.click()
                    calculate.assert_called_once_with(**handoff)
                first = self.tool(mixed._PAIR, handoff | {"limit": desktop.PAGE_SIZE})
                batch = first["batch_hash"]
                self.assertIn(batch, self.w_Summary.toPlainText())
                self.assertEqual(self.read_rows(), first["page"]["steps"])
                self.assertFalse(self.w_EngInspect.isEnabled())
                self.w_Operation.setCurrentIndex(lane)
                clearing = self.tool(mixed._PAIR, handoff | {"operation_index": lane, "batch_hash": batch,
                                                             "limit": desktop.PAGE_SIZE})
                self.assertEqual(self.read_rows(), clearing["page"]["steps"])
                self.assertEqual(clearing["same_declared_context"], {"stock": False, "tool": False, "frame": False})
                witness = clearing["operations"][lane]["mixed_island_pair_witnesses"]["layers"][0]
                self.w_Table.selectRow(0)
                detail = self.w_Detail.toPlainText()
                self.assertIn(f"同排 Y={witness['work_y_mm']} mm", detail)
                self.assertIn("道内动作 " + "、".join(str(i+1) for i in witness["cut_action_indices"]), detail)
                self.assertIn(f"原 L 凹角切段为动作 {witness['concavity_action_index']+1}", detail)
                self.w_Operation.setCurrentIndex(1-lane)
                self.assertEqual(self.w_Detail.toPlainText(), "")
                self.w_Table.selectRow(0)
                self.assertNotIn("混合岛几何见证", self.w_Detail.toPlainText())
                trace = self.tool(mixed._PAIR, handoff | {"operation_index": 1-lane, "batch_hash": batch, "limit":100})
                self.assertEqual({row["sweep_deg"] for row in trace["page"]["steps"] if row["type"] == "arc"},
                                 {-180., 53.})
                for suffix in ("DraftStore", "PlanStageSave"):
                    self.assertFalse(self.dialog.findChild(QPushButton, "engravingRecipePair" + suffix).isEnabled())
                self.assertEqual(self.state(), before)

    def test_distinct_source_roles_shape_errors_reordered_response_and_input_aba_fail_closed(self):
        raw, ids, order = self.import_drawing(far=True)
        circle = self.c.create_circle((1., 1.), 1., **self.c.guard())["entity_id"]
        before = self.state()
        self.builder()
        self.targets(ids, reverse=True, mode=mixed._MODE, islands=order[:1])
        self.params(raw)
        second = self.widget("Island2", QComboBox)
        with patch.object(self.c, mixed._PREPARE) as prepare:
            self.click("Prepare")
            self.assertIn("保留岛 2 原 ID", self.widget("Status", QLabel).text())
            second.setEditText(ids[order[0]])
            self.click("Prepare")
            self.assertIn("同一原对象", self.widget("Status", QLabel).text())
            prepare.assert_not_called()
        second.setEditText(circle)
        self.click("Prepare")
        self.assertIn("受阻", self.widget("Report", QPlainTextEdit).toPlainText())
        self.assertFalse(self.widget("Use").isEnabled())
        second.setEditText(ids[order[1]])
        actual = self.c.prepare_engraving_recipe_pair

        def bad_order(*args, **kwargs):
            result = deepcopy(actual(*args, **kwargs))
            result["operations"][0]["mixed_island_source"]["islands"].reverse()
            return result

        with patch.object(self.c, mixed._PREPARE, side_effect=bad_order):
            self.click("Prepare")
        self.assertIn("PREVIEW_MISMATCH", self.widget("Status", QLabel).text())
        self.assertFalse(self.widget("Copy").isEnabled())
        self.widget("Use").clicked.emit()
        self.assertEqual(self.w_Input.toPlainText(), "")

        def late(*args, **kwargs):
            result = actual(*args, **kwargs)
            second.setEditText(circle)
            second.setEditText(ids[order[1]])
            return result

        with patch.object(self.c, mixed._PREPARE, side_effect=late):
            self.click("Prepare")
        self.assertEqual(self.widget("Report", QPlainTextEdit).toPlainText(), "")
        self.assertFalse(self.widget("Copy").isEnabled())
        self.assertEqual(self.state(), before)
        self.click("Prepare")
        self.assertTrue(self.widget("Use").isEnabled())
        mode = self.widget("Mode", QComboBox)
        mode.setCurrentIndex(mode.findData("rectangular_island_pocket"))
        mode.setCurrentIndex(mode.findData(mixed._MODE))
        self.assertTrue(all(not self.widget(name, QComboBox).currentText() for name in ("Outer", "Island", "Island2")))
        self.assertFalse(self.widget("RegionDepth", QLineEdit).text())
        self.assertFalse(self.widget("RegionTrialSource", QCheckBox).isChecked())
        self.assertEqual(self.widget("TraceDepth", QLineEdit).text(), "1.25")
        self.assertFalse(self.widget("Copy").isEnabled())
        self.assertFalse(self.widget("Use").isEnabled())
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.assertEqual(self.state(), before)


if __name__ == "__main__":
    unittest.main()
