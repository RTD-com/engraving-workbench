"""Copy and rebind two recipe declarations at the actual read-only machining window."""

from copy import deepcopy
import json
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton
from shiboken6 import isValid

from engraving import cam
from engraving.engraving_recipe_pair_panel import PAGE_SIZE
import test_engraving_recipe_pair_desktop as desktop
import test_s18_r12_l_recipe_pair as r12

_CAPTURE = "capture_engraving_recipe_pair_preset"
_REBIND = "rebind_engraving_recipe_pair_preset"
_CLIPBOARD = "engraving.engraving_recipe_pair_panel.QApplication.clipboard"


def _retag(payload):
    body = {key: value for key, value in payload.items() if key != "preset_hash"}
    return json.dumps(body | {"preset_hash": cam.canonical_digest(body)}, ensure_ascii=False)


class S21PairPresetDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    state = desktop.EngravingRecipePairDesktopTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp
    read_rows = desktop.EngravingRecipePairDesktopTests.read_rows
    fixture = desktop.EngravingRecipePairDesktopTests.fixture

    def tool(self, name, args):
        return self.read_mcp(args, tool=name)

    def open(self):
        desktop.EngravingRecipePairDesktopTests.open(self)
        for name, kind in (("CopyPreset", QPushButton), ("PresetInput", QPlainTextEdit), ("RebindPreset", QPushButton),
                           ("LoadRebound", QPushButton), ("PresetStatus", QLabel), ("PresetReport", QPlainTextEdit)):
            widget = self.dialog.findChild(kind, "engravingRecipePair" + name)
            self.assertIsNotNone(widget, name)
            setattr(self, "w_" + name, widget)

    def checked(self, handoff):
        self.w_Input.setPlainText(json.dumps(handoff, ensure_ascii=False))
        self.w_Inspect.click()
        self.assertIn("尚未计算刀路", self.w_Status.text())
        self.assertTrue(self.w_CopyPreset.isEnabled())
        self.assertFalse(self.w_Tabs.isTabEnabled(1))

    def paste(self, text):
        self.assertEqual(self.w_Tabs.tabText(3), "配方预设")
        self.w_Tabs.setCurrentIndex(3)
        self.w_PresetInput.setPlainText(text)
        self.app.processEvents()

    def test_actual_r12_checked_copy_reopen_paste_rebind_load_and_independent_preview(self):
        self.path = self.workspace / "public-drawing.dxf"
        geometry = r12.synthetic_input(self.path, base=(64.125, -32.5))
        c = self.c
        c.import_dxf(self.path, source_unit="mm", preserve_layer_state=True, **c.guard())
        rows = self.tool("list_entities", c.guard())["entities"]
        handoff, _, _ = r12.declared(c.guard(), rows, geometry, reverse=True, run=self.tool)
        expected = self.read_mcp({"handoff": handoff, **c.guard()}, tool=_CAPTURE)
        snapshot = self.state()
        clipboard = Mock(spec=["setText"])
        self.open()
        with (patch(_CLIPBOARD, return_value=clipboard) as get_clipboard,
              patch.object(c, _CAPTURE, wraps=getattr(c, _CAPTURE)) as capture,
              patch.object(c, "_engraving_recipe_pair_snapshot") as preview):
            self.assertEqual(self.w_PresetInput.toPlainText(), "")
            self.assertFalse(self.w_CopyPreset.isEnabled())
            self.assertFalse(self.w_RebindPreset.isEnabled())
            self.w_CopyPreset.clicked.emit()
            capture.assert_not_called()
            get_clipboard.assert_not_called()
            self.checked(handoff)
            capture.assert_not_called()
            get_clipboard.assert_not_called()
            self.w_CopyPreset.click()
            capture.assert_called_once_with(handoff, **c.guard())
            get_clipboard.assert_called_once_with()
            clipboard.setText.assert_called_once_with(expected["preset_json"])
            preview.assert_not_called()
            self.assertIn("不包含刀路、进给或转速", self.w_Status.text())
        self.assertEqual(self.state(), snapshot)
        self.dialog.reject()

        c.save_project_as(self.workspace / "public-drawing.cad.json", **c.guard())
        c.open_project(self.workspace / "public-drawing.cad.json", **c.guard())
        new_guard = c.guard()
        self.assertNotEqual(new_guard["document_id"], handoff["document_id"])
        mcp = self.read_mcp({"preset_json": expected["preset_json"], **new_guard}, tool=_REBIND)
        before = self.state()
        self.open()
        with (patch(_CLIPBOARD) as get_clipboard, patch.object(c, _REBIND, wraps=getattr(c, _REBIND)) as rebind,
              patch.object(c, "_engraving_recipe_pair_snapshot",
                           wraps=c._engraving_recipe_pair_snapshot) as preview):
            # The draft to replace stays available until the separate load click.
            self.w_Input.setPlainText("未核对的手工内容")
            self.paste(expected["preset_json"])
            rebind.assert_not_called()
            self.assertFalse(self.w_LoadRebound.isEnabled())
            self.w_LoadRebound.clicked.emit()
            self.assertEqual(self.w_Input.toPlainText(), "未核对的手工内容")
            self.w_RebindPreset.click()
            rebind.assert_called_once_with(expected["preset_json"], **new_guard)
            self.assertTrue(self.w_LoadRebound.isEnabled())
            self.assertIn("第 2 道（沿线）", self.w_PresetReport.toPlainText())
            self.assertEqual(self.w_Input.toPlainText(), "未核对的手工内容")
            self.w_LoadRebound.click()
            self.app.processEvents()
            self.assertEqual(self.w_Tabs.currentIndex(), 0)
            self.assertTrue(self.w_Input.hasFocus())
            self.assertEqual(self.w_Input.toPlainText(), mcp["handoff_json"])
            self.assertIn("请先点「核对交接」", self.w_Status.text())
            self.assertFalse(self.w_Calculate.isEnabled())
            self.assertFalse(self.w_CopyPreset.isEnabled())
            self.assertFalse(self.w_Tabs.isTabEnabled(1))
            self.assertFalse(self.w_Tabs.isTabEnabled(2))
            self.assertFalse(self.w_EngInspect.isEnabled())
            self.w_Calculate.clicked.emit()
            self.w_Inspect.click()
            self.assertTrue(self.w_Calculate.isEnabled())
            preview.assert_not_called()
            self.w_Calculate.click()
            preview.assert_called_once_with(**mcp["handoff"])
            get_clipboard.assert_not_called()
        page = self.read_mcp(mcp["handoff"], limit=PAGE_SIZE)
        self.assertTrue(page["operations"][0]["concavity_scan_verified"])
        self.assertEqual(self.read_rows(), page["page"]["steps"])
        self.w_EngInspect.click()
        self.assertEqual(self.w_Tabs.currentIndex(), 2)
        self.assertIn("ENG 写出仍受阻", self.w_EngStatus.text())
        self.paste("另一个尚未绑定的预设")
        self.assertFalse(self.w_Tabs.isTabEnabled(1))
        self.assertFalse(self.w_Tabs.isTabEnabled(2))
        self.assertEqual(self.w_EngReport.toPlainText(), "")
        self.assertEqual(self.state(), before)

    def test_actual_rebind_reports_both_missing_fields_literal_errors_and_no_premature_replacement(self):
        handoff = self.fixture(base=(-518_210, 524_090), two=True, reverse=True)
        c = self.c
        expected = self.read_mcp({"handoff": handoff, **c.guard()}, tool=_CAPTURE)
        tweaked = deepcopy(expected["preset"])
        del tweaked["operations"][0]["recipe"]["stepover_mm"]
        del tweaked["operations"][1]["recipe"]["depth_mm"]
        text = _retag(tweaked)
        self.open()
        self.checked(handoff)
        original_text = self.w_Input.toPlainText()
        before = self.state()
        with patch(_CLIPBOARD) as get_clipboard, patch.object(c, "_engraving_recipe_pair_snapshot") as preview:
            self.paste(text)
            self.w_RebindPreset.click()
            self.assertIn("未生成可载入", self.w_PresetStatus.text())
            report = self.w_PresetReport.toPlainText()
            self.assertIn("第 1 道（双矩形岛清料）缺少：stepover_mm", report)
            self.assertIn("第 2 道（沿线）缺少：depth_mm", report)
            self.w_LoadRebound.clicked.emit()
            self.assertEqual(self.w_Input.toPlainText(), original_text)
            self.paste("<p>不是预设，也不是路径</p>")
            self.assertFalse(self.w_PresetReport.isVisible())
            self.w_RebindPreset.click()
            self.assertEqual(self.w_PresetStatus.textFormat(), Qt.TextFormat.PlainText)
            self.assertIn("INVALID_ENGRAVING_PAIR_PRESET", self.w_PresetStatus.text())
            self.assertNotIn("不是路径", self.w_PresetStatus.text())
            self.assertFalse(self.w_LoadRebound.isEnabled())
            get_clipboard.assert_not_called()
            preview.assert_not_called()
        self.assertEqual(self.state(), before)

        self.dialog.reject()
        island = handoff["operations"][0]["island_ids"][0]
        c.move_entities([island], (.125, 0), **c.guard())
        self.open()
        self.paste(expected["preset_json"])
        self.w_RebindPreset.click()
        self.assertIn("ENGRAVING_PAIR_PRESET_SOURCE_MISMATCH", self.w_PresetStatus.text())
        self.assertIn(island, self.w_PresetStatus.text())
        self.assertFalse(self.w_LoadRebound.isEnabled())
        self.assertEqual(self.w_Input.toPlainText(), "")

    def test_late_rebind_or_copy_cannot_reappear_after_aba_or_hide(self):
        handoff = self.fixture()
        c = self.c
        initial = self.read_mcp({"handoff": handoff, **c.guard()}, tool=_CAPTURE)
        preset_text = initial["preset_json"]
        self.open()
        self.paste(preset_text)
        real = getattr(c, _REBIND)

        def renew(text, **guard):
            result = real(text, **guard)
            self.w_PresetInput.setPlainText("changed")
            self.w_PresetInput.setPlainText(text)
            self.w_RebindPreset.clicked.emit()  # reentrancy cannot bind while the original is running
            return result

        with patch.object(c, _REBIND, side_effect=renew) as call:
            self.w_RebindPreset.click()
            call.assert_called_once()
        self.assertFalse(self.w_LoadRebound.isEnabled())
        self.assertEqual(self.w_PresetStatus.text(), "")
        self.assertEqual(self.w_PresetReport.toPlainText(), "")

        def tab_aba(text, **guard):
            result = real(text, **guard)
            self.w_Tabs.setCurrentIndex(0)
            self.w_Tabs.setCurrentIndex(3)
            return result

        with patch.object(c, _REBIND, side_effect=tab_aba):
            self.w_RebindPreset.click()
        self.assertFalse(self.w_LoadRebound.isEnabled())
        self.w_RebindPreset.click()
        self.assertTrue(self.w_LoadRebound.isEnabled())
        self.dialog.hide()
        self.dialog.show()
        self.app.processEvents()
        self.assertFalse(self.w_LoadRebound.isEnabled())
        self.assertFalse(self.w_PresetReport.isVisible())
        self.w_LoadRebound.clicked.emit()
        self.assertEqual(self.w_Input.toPlainText(), "")
        self.w_Tabs.setCurrentIndex(0)
        self.checked(handoff)
        original_capture = getattr(c, _CAPTURE)

        def late_copy(*args, **kwargs):
            result = original_capture(*args, **kwargs)
            self.dialog.showMinimized()
            self.dialog.showNormal()
            self.app.processEvents()
            return result

        with patch.object(c, _CAPTURE, side_effect=late_copy), patch(_CLIPBOARD) as get_clipboard:
            self.w_CopyPreset.click()
            get_clipboard.assert_not_called()
        self.assertFalse(self.w_CopyPreset.isEnabled())
        self.assertNotIn("已复制", self.w_Status.text())

        self.checked(handoff)
        clipboard = Mock(spec=["setText"])

        def clipboard_after_hide():
            self.dialog.hide()
            self.dialog.show()
            return clipboard

        with patch(_CLIPBOARD, side_effect=clipboard_after_hide) as get_clipboard:
            self.w_CopyPreset.click()
            get_clipboard.assert_called_once()
            clipboard.setText.assert_not_called()

        self.checked(handoff)
        # The actual selection returns to its old IDs, but its epoch does not.
        entity_id = handoff["operations"][0]["recipe"]["entity_ids"][0]
        old_selection = list(c.document.selection)
        c.select_entities([entity_id])
        c.select_entities(old_selection)
        with patch(_CLIPBOARD) as get_clipboard, patch.object(c, _CAPTURE) as capture:
            if isValid(self.w_CopyPreset):
                self.w_CopyPreset.clicked.emit()
            capture.assert_not_called()
            get_clipboard.assert_not_called()
