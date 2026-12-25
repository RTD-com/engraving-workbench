"""Every existing paired shape can be declared from the single desktop form."""

from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QTabWidget

import test_engraving_recipe_pair_desktop as desktop
import test_s18_r12_l_perimeter_two_pair as dual
import test_s18_r12_u_island_pair as u
import test_s18_recipe_pair_builder_desktop as form

_PREPARE = "prepare_engraving_recipe_pair"
_SPLIT_CONVEX = "split_convex_line_pocket"
_COUNTS = {
    "rectangular_island_pocket": 1,
    "two_rectangular_islands_pocket": 2,
    "orthogonal_l_island_pocket": 1,
    "orthogonal_u_island_pocket": 1,
    "orthogonal_l_perimeter_rectangular_island_pocket": 1,
    "orthogonal_l_perimeter_two_rectangular_islands_pocket": 2,
    "mixed_rectangular_l_islands_pocket": 2,
}


class S18PairBuilderModeTests(unittest.TestCase):
    setUp = form.S18PairBuilderDesktopTests.setUp
    close_window = form.S18PairBuilderDesktopTests.close_window
    open = form.S18PairBuilderDesktopTests.open
    state = form.S18PairBuilderDesktopTests.state
    read_mcp = form.S18PairBuilderDesktopTests.read_mcp
    read_rows = form.S18PairBuilderDesktopTests.read_rows
    builder = form.S18PairBuilderDesktopTests.builder
    widget = form.S18PairBuilderDesktopTests.widget
    click = form.S18PairBuilderDesktopTests.click
    targets = form.S18PairBuilderDesktopTests.targets
    params = form.S18PairBuilderDesktopTests.params
    setup_drawing = form.S18PairBuilderDesktopTests.setup_drawing

    def load(self, *, clear_u):
        source = self.workspace / "合成两道多模式.dxf"
        geo = (u.authored_r12(source, (-535_945.125, 621_011.75), mirror=True) if clear_u else
               dual.authored_r12(source, (33.125, -22.875)))
        self.c.import_dxf(source, source_unit="mm", preserve_layer_state=True, **self.c.guard())
        raw, ids = (u.declaration(self.c, geo, region_first=True) if clear_u else dual.declaration(self.c, geo))
        return raw, ids, geo

    def test_all_existing_modes_no_default_exact_island_count_and_discriminator(self):
        _, ids = self.setup_drawing()
        self.builder()
        mode = self.widget("Mode", QComboBox)
        second = self.widget("Island2", QComboBox)
        self.assertEqual(mode.currentIndex(), -1)
        kinds = [mode.itemData(i) for i in range(mode.count())]
        self.assertEqual(kinds, [*_COUNTS, _SPLIT_CONVEX])
        self.assertFalse(self.widget("Outer", QComboBox).isEnabled())
        self.assertTrue(second.isHidden())
        self.click("Prepare")
        self.assertIn("清料模式", self.widget("Status", QLabel).text())
        self.targets(ids)
        for kind, count in _COUNTS.items():
            with self.subTest(kind=kind):
                mode.setCurrentIndex(mode.findData(kind))
                self.assertTrue(self.widget("EdgeCount", QComboBox).isHidden())
                self.assertEqual(second.isHidden(), count == 1)
                self.assertEqual(second.isEnabled(), count == 2)
                self.widget("Outer", QComboBox).setEditText(ids["Rim"])
                self.widget("Island", QComboBox).setEditText(ids["Keep"])
                if count == 2:
                    self.widget("Island2", QComboBox).setEditText(ids["Open"])
                with patch.object(self.c, _PREPARE, wraps=self.c.prepare_engraving_recipe_pair) as seen:
                    self.click("Prepare")
                    seen.assert_called_once()
                    _, operations = seen.call_args.args
                    region = operations[1]
                self.assertEqual((region["kind"], region["recipe"]["mode"]), (kind, kind))
                if count == 2:
                    self.assertEqual(region["island_ids"], [ids["Keep"], ids["Open"]])
                    self.assertNotIn("island_id", region)
                else:
                    self.assertEqual(region["island_id"], ids["Keep"])
                    self.assertNotIn("island_ids", region)
                # A topology mismatch or missing trial inputs never offers a partially prepared pair.
                self.assertFalse(self.widget("Use").isEnabled())

        mode.setCurrentIndex(mode.findData(_SPLIT_CONVEX))
        for name in ("Outer", "Island", "Island2"):
            control = self.widget(name, QComboBox)
            self.assertTrue(control.isHidden())
            self.assertFalse(control.isEnabled())
            self.assertEqual(control.currentText(), "")
        edge_count = self.widget("EdgeCount", QComboBox)
        self.assertTrue(edge_count.isVisible())
        self.assertEqual(edge_count.currentIndex(), -1)
        self.assertEqual([edge_count.itemData(i) for i in range(edge_count.count())], list(range(3, 17)))
        self.click("Prepare")
        self.assertIn("口袋原线数量", self.widget("Status", QLabel).text())
        edge_count.setCurrentIndex(edge_count.findData(3))
        for index in range(1, 4):
            self.assertEqual(self.widget(f"Edge{index}", QComboBox).currentIndex(), -1)
            self.assertEqual(self.widget(f"Reverse{index}", QComboBox).currentIndex(), -1)

    def test_far_native_u_and_signed_arcs_remain_actual_after_form_and_preset_rebind(self):
        raw, ids, geo = self.load(clear_u=True)
        first_prep = self.read_mcp(raw, tool=_PREPARE)
        preset = self.read_mcp({"handoff": first_prep["handoff"], **self.c.guard()}, tool=u._CAPTURE)
        rebound = self.read_mcp({"preset_json": preset["preset_json"], **self.c.guard()}, tool=u._REBIND)
        before = self.state()
        self.builder()
        self.targets(ids, reverse=True, mode=u._MODE)
        self.params(raw)
        with patch.object(self.c, "_engraving_recipe_pair_snapshot", wraps=self.c._engraving_recipe_pair_snapshot) as compute:
            self.click("Prepare")
            self.assertIn("正交 U 岛", self.widget("Report", QPlainTextEdit).toPlainText())
            self.assertEqual(self.w_Input.toPlainText(), "")
            compute.assert_not_called()
            self.click("Use")
            self.assertEqual(json.loads(self.w_Input.toPlainText()), rebound["handoff"])
            self.assertFalse(self.w_Calculate.isEnabled())
            self.w_Inspect.click()
            compute.assert_not_called()
            self.w_Calculate.click()
            compute.assert_called_once_with(**rebound["handoff"])
        summary = self.read_mcp(rebound["handoff"], limit=desktop.PAGE_SIZE)
        self.assertEqual(self.read_rows(), summary["page"]["steps"])
        self.assertIn("原凹道", self.w_OperationInfo.text())
        self.assertTrue(summary["operations"][0]["channel_scan_verified"])
        self.assertEqual(summary["operations"][0]["frame"]["origin_drawing_xy_mm"], list(geo["region_origin"]))
        trace = self.read_mcp(rebound["handoff"], operation_index=1, batch_hash=summary["batch_hash"], limit=100)
        self.assertEqual({row["sweep_deg"] for row in trace["page"]["steps"] if row["type"] == "arc"}, {-180., 35.})
        self.assertFalse(summary["supports_save"] or summary["supports_export"])
        self.assertEqual(self.state(), before)

    def test_l_outer_two_ids_have_deliberate_order_required_count_and_no_partial(self):
        raw, ids, _ = self.load(clear_u=False)
        baseline = self.read_mcp(raw, tool=_PREPARE)["handoff"]
        before = self.state()
        self.builder()
        self.targets(ids, mode=dual._MODE, islands=("Retain",))
        self.params(raw)
        second = self.widget("Island2", QComboBox)
        self.assertTrue(second.isVisible())
        with patch.object(self.c, _PREPARE) as prepare:
            self.click("Prepare")
            self.assertIn("保留岛 2 原 ID", self.widget("Status", QLabel).text())
            second.setEditText(ids["Retain"])
            self.click("Prepare")
            self.assertIn("同一原对象", self.widget("Status", QLabel).text())
            prepare.assert_not_called()
        second.setEditText(ids["Keep"])
        self.click("Prepare")
        self.assertTrue(self.widget("Copy").isEnabled())
        report = self.widget("Report", QPlainTextEdit).toPlainText()
        self.assertIn(f'保留岛 1 原 ID "{ids["Retain"]}"', report)
        self.assertIn(f'保留岛 2 原 ID "{ids["Keep"]}"', report)
        # A deliberate reverse selects a new current handoff, not the old successful result.
        self.widget("Island", QComboBox).setEditText(ids["Keep"])
        second.setEditText(ids["Retain"])
        self.assertFalse(self.widget("Copy").isEnabled())
        self.widget("Use").clicked.emit()
        self.assertEqual(self.w_Input.toPlainText(), "")
        swapped = deepcopy(raw)
        swapped["operations"][1]["island_ids"].reverse()
        swapped["assignments"][1:3] = [{"entity_id": ids[key], "role": "island"} for key in ("Keep", "Retain")]
        ready = self.read_mcp(swapped, tool=_PREPARE)["handoff"]
        self.assertNotEqual(ready["operations"][1]["region_hash"], baseline["operations"][1]["region_hash"])
        self.click("Prepare")
        clip = Mock()
        with patch("engraving.engraving_recipe_pair_builder.QApplication", SimpleNamespace(clipboard=lambda: clip)):
            self.click("Copy")
            clip.setText.assert_called_once()
            self.assertEqual(json.loads(clip.setText.call_args.args[0]), ready)
        self.click("Use")
        self.assertEqual(json.loads(self.w_Input.toPlainText()), ready)
        self.assertFalse(self.w_Calculate.isEnabled())
        self.w_Inspect.click()
        self.w_Calculate.click()
        self.w_Operation.setCurrentIndex(1)
        self.assertLess(self.w_OperationInfo.text().index(ids["Keep"]), self.w_OperationInfo.text().index(ids["Retain"]))
        result = self.read_mcp(ready, limit=desktop.PAGE_SIZE)
        later = self.read_mcp(ready, operation_index=1, batch_hash=result["batch_hash"], limit=desktop.PAGE_SIZE)
        self.assertEqual(self.read_rows(), later["page"]["steps"])
        self.assertTrue(later["operations"][1]["both_outer_arms_scanned"])
        self.assertEqual(later["operations"][1]["two_sided_island_scan_verified_ids"], [ids["Keep"], ids["Retain"]])
        self.assertEqual(self.state(), before)

    def test_wrong_shape_late_mode_change_and_revised_source_cannot_restore_preparation(self):
        raw, ids, _ = self.load(clear_u=True)
        old = self.state()
        self.builder()
        self.targets(ids, reverse=True, mode="rectangular_island_pocket")
        self.params(raw)
        self.click("Prepare")
        self.assertIn("ENGRAVING_REGION_MODE_MISMATCH", self.widget("Report", QPlainTextEdit).toPlainText())
        self.assertFalse(self.widget("Use").isEnabled())
        mode = self.widget("Mode", QComboBox)
        trace_depth = self.widget("TraceDepth", QLineEdit).text()
        mode.setCurrentIndex(mode.findData(u._MODE))
        for key in ("Outer", "Island", "Island2"):
            self.assertEqual(self.widget(key, QComboBox).currentText(), "")
        self.assertEqual(self.widget("RegionDepth", QLineEdit).text(), "")
        self.assertFalse(self.widget("RegionTrialSource", QCheckBox).isChecked())
        self.assertEqual(self.widget("TraceDepth", QLineEdit).text(), trace_depth)
        self.assertEqual(self.widget("TraceList", QListWidget).count(), 3)
        self.assertTrue(self.widget("ParameterTabs", QTabWidget).isTabEnabled(1))
        self.widget("Outer", QComboBox).setEditText(ids["Rim"])
        self.widget("Island", QComboBox).setEditText(ids["Keep"])
        self.params(raw)
        actual = self.c.prepare_engraving_recipe_pair

        def late(*args, **kwargs):
            result = actual(*args, **kwargs)
            mode.setCurrentIndex(mode.findData(dual._MODE))
            self.assertFalse(self.widget("Island2", QComboBox).isHidden())
            mode.setCurrentIndex(mode.findData(u._MODE))
            self.assertTrue(self.widget("Island2", QComboBox).isHidden())
            return result

        with patch.object(self.c, _PREPARE, side_effect=late) as compute:
            self.click("Prepare")
            compute.assert_called_once()
        self.assertEqual(self.widget("Report", QPlainTextEdit).toPlainText(), "")
        self.assertFalse(self.widget("Use").isEnabled())
        self.assertFalse(self.widget("Copy").isEnabled())
        self.assertEqual(self.state(), old)
        self.widget("Outer", QComboBox).setEditText(ids["Rim"])
        self.widget("Island", QComboBox).setEditText(ids["Keep"])
        self.params(raw)
        self.click("Prepare")
        self.assertTrue(self.widget("Use").isEnabled())
        self.c.move_entities([ids["Keep"]], (.125, 0), **self.c.guard())
        self.assertFalse(self.widget("Use").isEnabled())
        self.assertFalse(self.widget("Prepare").isEnabled())
        self.widget("Use").clicked.emit()
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.assertEqual(self.state()[-1], old[-1])
