"""Actual Machining menu and frozen two-tool phase view against registered MCP."""

import unittest
from unittest.mock import patch

from menu_test_support import entries
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QMenu, QPushButton, QScrollArea, QTabWidget

from engraving.mcp_bridge import make_server
from engraving.relief_process_panel import PAGE_SIZE, ProcessReview
from engraving.relief_two_tool_panel import DIALOG_TITLE, MENU_TITLE
from engraving.relief_two_tools import TwoToolPreview
from test_s19_residual_desktop import field_values
import test_s19_relief_rectangular_keepout as geometry
import test_s20_relief_desktop as qt
import test_s20_two_tool_relief as core
import test_s21_saved_rectangular_keepout_relief as archive

_PREFIX = "reliefTwoTool"


class TwoToolDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt.S20ReliefDesktopTests.setUpClass()
        cls.application = qt.S20ReliefDesktopTests.application

    def setUp(self):
        qt.S20ReliefDesktopTests.setUp(self)
        self.workspace = self.root
        self.server = make_server(self.workspace)
        (self.workspace / "有效工程旁文件.txt").write_bytes(b"untouched")

    close_window = qt.S20ReliefDesktopTests.close_window
    action = qt.S20ReliefDesktopTests.action
    install = qt.S20ReliefDesktopTests.install
    inspect_table = qt.S20ReliefDesktopTests.inspect_table
    assert_cleared = qt.S20ReliefDesktopTests.assert_cleared
    tool = archive.SavedRectangularKeepoutTests.tool
    state = archive.SavedRectangularKeepoutTests.state

    def open(self):
        action = self.action(MENU_TITLE)
        self.assertTrue(any(path[0].text() == "刀具路径" and path[-1] is action
                            for path in entries(self.window.menuBar())))
        action.trigger()
        self.application.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), DIALOG_TITLE)
        return dialog

    @staticmethod
    def control(dialog, cls, suffix):
        return dialog.findChild(cls, _PREFIX + suffix)

    def input(self, dialog, key):
        return self.control(dialog, QLineEdit, key)

    def label(self, dialog, key):
        return self.control(dialog, QLabel, key).text()

    def prepare(self, dialog):
        return self.control(dialog, QPushButton, "Prepare")

    def tabs(self, dialog):
        return self.control(dialog, QTabWidget, "Tabs")

    def phase(self, dialog):
        return self.control(dialog, QComboBox, "Phase")

    @staticmethod
    def review(dialog):
        return dialog.findChild(ProcessReview, "reliefProcessReview")

    def select_phase(self, dialog, phase):
        combo = self.phase(dialog)
        combo.setCurrentIndex(combo.findData(phase))

    def fill(self, dialog, grid, spec):
        self.input(dialog, "StockId").setText(spec["stock_id"])
        self.input(dialog, "MaterialId").setText(spec["material_id"])
        phase_keys = {"ToolId", "Diameter", "Stepover", "MaxSpan", "SafetyZ"}
        for key, val in field_values(spec["phases"][0]["setup"]).items():
            if key not in phase_keys:
                self.input(dialog, key).setText(str(val))
        for declared in spec["phases"]:
            stage = declared["stage"]
            prefix = stage["kind"].title()
            self.input(dialog, prefix + "StageId").setText(stage["stage_id"])
            self.input(dialog, prefix + "Stepdown").setText(str(stage["max_stepdown_mm"]))
            if "allowance_mm" in stage:
                self.input(dialog, prefix + "Allowance").setText(str(stage["allowance_mm"]))
            for key, val in field_values(declared["setup"]).items():
                if key in phase_keys:
                    self.input(dialog, prefix + key).setText(str(val))
        grid_picker = self.control(dialog, QComboBox, "Grid")
        grid_picker.setCurrentIndex(grid_picker.findData(grid.id))

    def check_empty(self, dialog):
        self.assert_cleared(self.review(dialog))
        self.assertFalse(self.tabs(dialog).isTabEnabled(1))
        self.assertFalse(self.phase(dialog).isEnabled())
        self.assertFalse(self.control(dialog, QPushButton, "Save").isEnabled())
        self.assertEqual(self.label(dialog, "RoughSummary"), "")
        self.assertEqual(self.label(dialog, "FinishSummary"), "")

    def test_actual_menu_offscreen_two_explicit_tools_frozen_phases_and_registered_page_parity(self):
        visible = self.c.create_line([2., 5.], [8., 7.], **self.c.guard())["entity_id"]
        self.c.select_entities([visible])
        for anchor, mirrored in core._CASES:
            with self.subTest(anchor=anchor):
                grid, setup, _, _ = geometry.fixture(anchor, mirrored=mirrored, inside_high=False)
                self.install(grid)
                spec = core.two_tools(setup)
                before = self.state()
                dialog = self.open()
                self.assertTrue(self.control(dialog, QScrollArea, "SetupScroll").widgetResizable())
                self.assertEqual(self.tabs(dialog).currentIndex(), 0)
                self.assertIsNone(self.control(dialog, QComboBox, "Grid").currentData())
                self.assertEqual([f.text() for f in dialog.findChildren(QLineEdit)], [""] * 26)
                self.assertFalse(any("输出" in b.text() for b in dialog.findChildren(QPushButton)))
                confirm = self.control(dialog, QPushButton, "Save")
                self.assertFalse(confirm.isEnabled())
                self.check_empty(dialog)
                with patch.object(self.c, "_relief_two_tool_snapshot", wraps=self.c._relief_two_tool_snapshot) as compute:
                    self.prepare(dialog).click()
                    self.assertIn("原生高度网格", dialog.findChild(QLabel, "error").text())
                    compute.assert_not_called()
                    self.fill(dialog, grid, spec)
                    with patch.object(self.c, "_relief_finishing_snapshot",
                                      wraps=self.c._relief_finishing_snapshot) as actual_s19:
                        QTest.mouseClick(self.prepare(dialog), Qt.MouseButton.LeftButton)
                        self.assertEqual(dialog.findChild(QLabel, "error").text(), "")
                        self.assertEqual(actual_s19.call_count, 2)
                    compute.assert_called_once_with(grid.id, spec, **self.c.guard())
                    self.assertEqual(self.tabs(dialog).currentIndex(), 1)
                    self.assertTrue(confirm.isEnabled())
                    self.assertIsNone(self.phase(dialog).currentData())
                    review = self.review(dialog)
                    self.assert_cleared(review)
                    rough = self.label(dialog, "RoughSummary")
                    finish = self.label(dialog, "FinishSummary")
                    for case, part in zip(spec["phases"], (rough, finish), strict=True):
                        self.assertIn(case["setup"]["tool"]["tool_id"], part)
                        self.assertIn(f"直径 {case['setup']['tool']['diameter_mm']} mm", part)
                        self.assertIn(f"行距 ≤ {case['setup']['stepover_mm']} mm", part)
                        self.assertIn("实际切削刀心 X", part)
                        self.assertIn("层下切", part)
                    self.assertIn("下切从原料顶核对", finish)

                    pages = []
                    for phase in ("rough", "finish", "rough"):
                        self.select_phase(dialog, phase)
                        self.assertEqual(review.offset, 0)
                        lane = review.snapshot
                        group = lane.group
                        self.assertEqual(lane.phase, phase)
                        first = group.page(phase, 0, PAGE_SIZE)
                        self.inspect_table(review, first | {"stages": lane.page(0, PAGE_SIZE)["stages"]})
                        self.assertEqual(first["steps"][0]["motion"], "approach")
                        tool = spec["phases"][("rough", "finish").index(phase)]["setup"]["tool"]
                        self.assertEqual(lane.source.parameters["tool"], tool)
                        review.next.click()
                        self.assertEqual(review.offset, PAGE_SIZE)
                        self.inspect_table(review, lane.page(PAGE_SIZE, PAGE_SIZE))
                        exact_start = group.phases[("rough", "finish").index(phase)].snapshot.stages[0].layers[-1].first_step_index
                        review.layers.setCurrentIndex(review.layers.findData(exact_start))
                        self.assertEqual(review.offset, exact_start // PAGE_SIZE * PAGE_SIZE)
                        self.assertEqual(review.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), exact_start)
                        pages.append(first)
                    self.assertEqual(pages[0], pages[2])
                    self.assertNotEqual(pages[0]["steps"][0]["start_mm"], pages[1]["steps"][0]["start_mm"])
                    compute.assert_called_once()
                for first in pages[:2]:
                    args = dict(grid_id=grid.id, spec=spec, phase=first["phase"], **self.c.guard(), limit=PAGE_SIZE)
                    self.assertEqual(self.tool(core._TOOL, args), first)
                    self.assertEqual(self.tool(core._TOOL, args | {"offset": PAGE_SIZE, "plan_hash": first["plan_hash"]}),
                                     review.snapshot.group.page(first["phase"], PAGE_SIZE, PAGE_SIZE))
                self.assertEqual(self.state(), before)
                self.assertEqual(self.c.document.selection, (visible,))
                self.assertEqual(self.window.canvas._cam_paths, ())
                dialog.reject()

    def test_late_finish_failure_bad_page_and_input_or_visibility_aba_retire_the_whole_group(self):
        grid, setup, _, _ = geometry.fixture(inside_high=False)
        self.install(grid)
        spec = core.two_tools(setup)
        before = self.state()
        dialog = self.open()
        self.fill(dialog, grid, spec)
        finish = self.input(dialog, "FinishStepdown")
        finish.setText(".125")
        with patch.object(self.c, "_relief_finishing_snapshot", wraps=self.c._relief_finishing_snapshot) as both:
            self.prepare(dialog).click()
            self.assertEqual(both.call_count, 2)
        self.assertIn("finish", dialog.findChild(QLabel, "error").text())
        self.assertIn("RELIEF_PROCESS_STEPDOWN", dialog.findChild(QLabel, "error").text())
        self.check_empty(dialog)

        finish.setText(str(spec["phases"][1]["stage"]["max_stepdown_mm"]))
        real = self.c._relief_two_tool_snapshot
        width = self.input(dialog, "RoughDiameter")

        def late(*args, **kwargs):
            ready = real(*args, **kwargs)
            old = width.text()
            width.setText("2.5")
            width.setText(old)
            self.prepare(dialog).clicked.emit()
            return ready

        with patch.object(self.c, "_relief_two_tool_snapshot", side_effect=late) as attempt:
            self.prepare(dialog).click()
            attempt.assert_called_once()
        self.check_empty(dialog)

        self.prepare(dialog).click()
        self.select_phase(dialog, "rough")
        review = self.review(dialog)
        good = TwoToolPreview.page

        def wrong_lane(group, phase, offset, limit):
            result = good(group, phase, offset, limit)
            return result | {"phase": "finish" if phase == "rough" else "rough"}

        with patch.object(TwoToolPreview, "page", wrong_lane):
            review.next.click()
        self.assertIn("PREVIEW_MISMATCH", dialog.findChild(QLabel, "error").text())
        self.check_empty(dialog)

        self.prepare(dialog).click()
        self.select_phase(dialog, "finish")
        self.tabs(dialog).setCurrentIndex(0)
        self.tabs(dialog).setCurrentIndex(1)
        self.assertIsNone(self.phase(dialog).currentData())
        self.assert_cleared(review)
        self.select_phase(dialog, "rough")
        dialog.hide()
        dialog.open()
        self.check_empty(dialog)
        self.assertEqual(self.state(), before)

        self.prepare(dialog).click()
        self.select_phase(dialog, "finish")
        self.c.create_line([4., 8.], [12., 9.], **self.c.guard())
        self.check_empty(dialog)
        self.assertFalse(self.prepare(dialog).isEnabled())
        self.assertEqual(self.state()[-1], before[-1])
        self.assertEqual(len(self.c.document.drawing.cam_operations), 0)
        dialog.reject()


if __name__ == "__main__":
    unittest.main()
