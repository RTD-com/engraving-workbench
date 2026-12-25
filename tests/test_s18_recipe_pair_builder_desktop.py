"""Fill the original two-operation dialog with no hand-authored JSON."""

import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import ezdxf
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QPushButton

import test_engraving_recipe_pair_desktop as desktop
import test_s18_r12_l_perimeter_pair as shared

_PREFIX = "engravingPairBuilder"
_MODE = "rectangular_island_pocket"
_PREPARE = "prepare_engraving_recipe_pair"


def authored(path, *, far=False):
    anchor = (-541_814.25, 617_382.625) if far else (1.875, -5.375)

    def p(x, y):
        return anchor[0]+x, anchor[1]+y

    dxf = ezdxf.new("R12")
    for name in ("Rim", "Keep", "Arc", "Bulge", "Line", "Guide", "Locked", "Open"):
        dxf.layers.new(name)
    dxf.layers.get("Locked").lock()
    space = dxf.modelspace()
    rim = [p(*xy) for xy in ((0, 0), (58, 0), (58, 46), (0, 46))]
    keepout = [p(*xy) for xy in ((17.25, 11), (41.75, 11), (41.75, 31.5), (17.25, 31.5))]
    space.add_polyline2d(keepout, close=True, dxfattribs={"layer": "Keep"})
    space.add_arc(p(-22.5, 17.75), 2.125, 346, 23, dxfattribs={"layer": "Arc"})
    space.add_polyline2d([(*p(-29, 8), -1), (*p(-21, 8), 0)], format="xyb", dxfattribs={"layer": "Bulge"})
    space.add_line(p(-30.25, 26.125), p(-18.75, 28.625), dxfattribs={"layer": "Line"})
    space.add_polyline2d(rim, close=True, dxfattribs={"layer": "Rim"})
    space.add_circle(p(49, 34), 1.25, dxfattribs={"layer": "Guide"})
    space.add_line(p(-28, 10), p(-23, 12), dxfattribs={"layer": "Locked"})
    space.add_polyline2d(keepout, close=False, dxfattribs={"layer": "Open"})
    dxf.saveas(path)
    return {"rim": rim, "region_origin": p(-.375, 1.125), "trace_origin": p(-23.75, 14.375)}


class S18PairBuilderDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    open = desktop.EngravingRecipePairDesktopTests.open
    state = desktop.EngravingRecipePairDesktopTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp
    read_rows = desktop.EngravingRecipePairDesktopTests.read_rows

    def setup_drawing(self, *, far=False, reverse=False):
        source = self.workspace / "合成表单原图.dxf"
        geometry = authored(source, far=far)
        self.c.import_dxf(source, source_unit="mm", preserve_layer_state=True, **self.c.guard())
        raw, ids = shared.draft(self.c, geometry, reverse=reverse)
        clearing = next(r for r in raw["operations"] if r["kind"] != "on_line")
        clearing["kind"] = clearing["recipe"]["mode"] = _MODE
        self.c.select_entities([ids["Guide"], ids["Rim"]])
        return raw, ids

    def builder(self):
        self.open()
        self.assertEqual(self.w_Tabs.tabText(5), "表单准备交接")
        self.w_Tabs.setCurrentIndex(5)
        self.app.processEvents()
        self.assertEqual(self.w_Input.toPlainText(), "")

    def widget(self, name, kind=QPushButton):
        value = self.dialog.findChild(kind, _PREFIX + name)
        self.assertIsNotNone(value, name)
        return value

    def click(self, name):
        QTest.mouseClick(self.widget(name), Qt.MouseButton.LeftButton)

    def targets(self, ids, *, reverse=False, trace=("Arc", "Bulge", "Line"), mode=_MODE, islands=("Keep",)):
        shape = self.widget("Mode", QComboBox)
        index = shape.findData(mode)
        self.assertGreaterEqual(index, 0)
        shape.setCurrentIndex(index)
        self.widget("Order", QComboBox).setCurrentIndex(int(reverse))
        for key in trace:
            picker = self.widget("TracePicker", QComboBox)
            index = picker.findData(ids[key])
            if index >= 0:
                picker.setCurrentIndex(index)
            else:
                picker.setEditText(ids[key])
            self.click("TraceAdd")
        self.widget("Outer", QComboBox).setCurrentIndex(self.widget("Outer", QComboBox).findData(ids["Rim"]))
        for slot, key in zip(("Island", "Island2"), islands, strict=False):
            self.widget(slot, QComboBox).setEditText(ids[key])

    def params(self, raw):
        for operation in raw["operations"]:
            prefix = "Trace" if operation["kind"] == "on_line" else "Region"
            recipe = operation["recipe"]
            stock, tool, frame = (recipe[k] for k in ("stock", "tool", "frame"))
            fields = dict(zip(("Left", "Bottom", "Right", "Top"), stock["bounds_work_mm"], strict=True))
            fields |= dict(zip(("OriginX", "OriginY"), frame["origin_drawing_xy_mm"], strict=True))
            fields |= {"StockId": stock["stock_id"], "Thickness": stock["thickness_mm"],
                       "ToolId": tool["tool_id"], "FrameId": frame["frame_id"], "Diameter": tool["diameter_mm"],
                       "Depth": recipe["depth_mm"], "Stepdown": recipe["max_stepdown_mm"], "SafeZ": recipe["safety_z_mm"]}
            if prefix == "Region":
                fields["Stepover"] = recipe["stepover_mm"]
            for label, value in fields.items():
                self.widget(prefix + label, QLineEdit).setText(str(value))
            self.widget(prefix + "TrialSource", QCheckBox).setChecked(True)

    def _assert_full_flow(self, *, far, reverse):
        raw, ids = self.setup_drawing(far=far, reverse=reverse)
        expected = self.read_mcp(raw, tool=_PREPARE)
        expected_text = expected["handoff_json"]
        self.assertTrue(expected_text)
        view, initial = self.window.canvas.transform(), self.state()
        self.builder()
        self.assertEqual(self.widget("Order", QComboBox).currentIndex(), -1)
        self.assertEqual(self.widget("Mode", QComboBox).currentIndex(), -1)
        self.assertTrue(all(not self.widget(key, QComboBox).currentText() for key in ("TracePicker", "Outer", "Island")))
        self.assertEqual(self.widget("TraceList", QListWidget).count(), 0)
        self.assertEqual(self.widget("TracePicker", QComboBox).findData(ids["Locked"]), -1)
        for prefix in ("Trace", "Region"):
            self.assertFalse(self.widget(prefix + "TrialSource", QCheckBox).isChecked())
            for name in ("StockId", "ToolId", "FrameId", "Depth", "Left", "OriginX", "Diameter", "SafeZ"):
                self.assertEqual(self.widget(prefix + name, QLineEdit).text(), "")
        copy = Mock()
        with (patch.object(self.c, _PREPARE, wraps=self.c.prepare_engraving_recipe_pair) as prepare,
              patch.object(self.c, "_engraving_recipe_pair_snapshot", wraps=self.c._engraving_recipe_pair_snapshot) as trial,
              patch("engraving.engraving_recipe_pair_builder.QApplication", SimpleNamespace(clipboard=lambda: copy))):
            self.click("Prepare")
            self.assertIn("配方组合顺序", self.widget("Status", QLabel).text())
            prepare.assert_not_called()
            self.targets(ids, reverse=reverse)
            self.click("Prepare")
            prepare.assert_called_once()
            short = self.widget("Report", QPlainTextEdit).toPlainText()
            self.assertIn("毛坯 ID", short)
            self.assertIn("扫描步距", short)
            self.assertIn("离线试算值声明", short)
            self.assertFalse(self.widget("Use").isEnabled())
            self.params(raw)
            prepare.reset_mock()
            self.click("Prepare")
            prepare.assert_called_once_with(raw["assignments"], raw["operations"], **self.c.guard())
            self.assertTrue(self.widget("Use").isEnabled())
            self.assertIn("尚未计算刀路", self.widget("Status", QLabel).text())
            self.assertEqual(self.w_Input.toPlainText(), "")
            copy.setText.assert_not_called()
            trial.assert_not_called()
            self.click("Copy")
            copy.setText.assert_called_once()
            copied, = copy.setText.call_args.args
            self.assertEqual(json.loads(copied), expected["handoff"])
            self.click("Use")
            self.assertEqual(self.w_Tabs.currentIndex(), 0)
            self.assertEqual(self.w_Input.toPlainText(), copied)
            self.assertFalse(self.w_Calculate.isEnabled())
            trial.assert_not_called()
            self.w_Inspect.click()
            self.assertTrue(self.w_Calculate.isEnabled())
            trial.assert_not_called()
            self.w_Calculate.click()
            trial.assert_called_once_with(**expected["handoff"])
            self.assertEqual(self.w_Tabs.currentIndex(), 1)
        preview = self.read_mcp(expected["handoff"], limit=desktop.PAGE_SIZE)
        self.assertEqual(self.read_rows(), preview["page"]["steps"])
        trace = self.read_mcp(expected["handoff"], batch_hash=preview["batch_hash"],
                              operation_index=int(reverse), limit=100)
        self.assertEqual({row["sweep_deg"] for row in trace["page"]["steps"] if row["type"] == "arc"}, {37., -180.})
        self.assertEqual(self.window.canvas.transform(), view)
        self.assertEqual(self.state(), initial)

    def test_near_form_to_actual_mcp_handoff_and_manual_trial(self):
        self._assert_full_flow(far=False, reverse=False)

    def test_far_form_same_r12_reverse_order_and_independent_frames(self):
        self._assert_full_flow(far=True, reverse=True)

    def test_duplicate_incompatible_role_missing_and_bad_geometry_never_load(self):
        raw, ids = self.setup_drawing()
        before = self.state()
        self.builder()
        self.targets(ids)
        self.params(raw)
        keep = self.widget("Island", QComboBox)
        self.widget("Island", QComboBox).setEditText(ids["Rim"])
        with patch.object(self.c, _PREPARE) as prepare:
            self.click("Prepare")
            prepare.assert_not_called()
        self.assertIn("同一原对象", self.widget("Status", QLabel).text())
        keep.setEditText(ids["Open"])
        self.click("Prepare")
        self.assertIn("受阻", self.widget("Status", QLabel).text())
        self.assertIn("第 2 道", self.widget("Report", QPlainTextEdit).toPlainText())
        self.assertFalse(self.widget("Copy").isEnabled())
        self.assertFalse(self.widget("Use").isEnabled())
        keep.setEditText(ids["Keep"])
        bucket = self.widget("TraceList", QListWidget)
        bucket.setCurrentRow(2)
        self.click("TraceRemove")
        self.widget("TracePicker", QComboBox).setEditText(ids["Guide"])
        self.click("TraceAdd")
        self.click("Prepare")
        self.assertIn("须为原直线", self.widget("Status", QLabel).text())
        bucket.setCurrentRow(2)
        self.click("TraceRemove")
        self.widget("TracePicker", QComboBox).setEditText(ids["Locked"])
        self.click("TraceAdd")
        self.click("Prepare")
        self.assertIn("ENGRAVING_RECIPE_TARGET", self.widget("Report", QPlainTextEdit).toPlainText())
        self.assertFalse(self.widget("Use").isEnabled())
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.assertEqual(self.state(), before)

    def test_input_aba_hide_context_and_tab_lose_old_prepared_results(self):
        raw, ids = self.setup_drawing()
        self.builder()
        self.targets(ids)
        self.params(raw)
        actual = self.c.prepare_engraving_recipe_pair
        before = self.state()

        def edited(*args, **kwargs):
            result = actual(*args, **kwargs)
            field = self.widget("TraceDepth", QLineEdit)
            value = field.text()
            field.setText(".25")
            field.setText(value)
            self.widget("Prepare").clicked.emit()
            return result

        with patch.object(self.c, _PREPARE, side_effect=edited) as prepare:
            self.click("Prepare")
            prepare.assert_called_once()
        self.assertFalse(self.widget("Use").isEnabled())
        self.assertEqual(self.widget("Report", QPlainTextEdit).toPlainText(), "")

        def late_hide(*args, **kwargs):
            result = actual(*args, **kwargs)
            self.dialog.hide()
            self.app.processEvents()
            self.dialog.show()
            self.app.processEvents()
            return result

        with patch.object(self.c, _PREPARE, side_effect=late_hide):
            self.click("Prepare")
        self.assertFalse(self.widget("Use").isEnabled())
        self.assertEqual(self.widget("Report", QPlainTextEdit).toPlainText(), "")
        self.click("Prepare")
        self.assertTrue(self.widget("Use").isEnabled())
        self.w_Tabs.setCurrentIndex(0)
        self.w_Tabs.setCurrentIndex(5)
        self.assertFalse(self.widget("Use").isEnabled())
        self.assertFalse(self.widget("Copy").isEnabled())
        self.click("Prepare")
        self.assertTrue(self.widget("Use").isEnabled())
        self.dialog.hide()
        self.app.processEvents()
        self.dialog.show()
        self.app.processEvents()
        self.assertFalse(self.widget("Use").isEnabled())
        self.widget("Use").clicked.emit()
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.assertEqual(self.state(), before)
        self.click("Prepare")
        self.assertTrue(self.widget("Use").isEnabled())
        self.c.select_entities([ids["Arc"]])
        self.c.select_entities(list(before[2]))
        self.assertFalse(self.widget("Use").isEnabled())
        self.assertFalse(self.widget("Prepare").isEnabled())
        self.widget("Use").clicked.emit()
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.assertEqual(self.state()[-1], before[-1])
