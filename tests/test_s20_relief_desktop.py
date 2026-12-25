"""Run the actual S20 machining action, never a native device or controller."""

import asyncio
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialog, QLabel, QLineEdit, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.relief_process_panel import DIALOG_TITLE, MENU_TITLE, PAGE_SIZE, ProcessReview
from test_s19_residual_desktop import field_values
from test_s20_relief_process import grid_at, specification


class S20ReliefDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.window = WorkbenchWindow(self.root)
        self.addCleanup(self.close_window)
        self.window.show()
        self.application.processEvents()
        self.c = self.window.commands

    def close_window(self):
        self.window.hide()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def action(self, text=MENU_TITLE):
        return next(item for item in self.window.actions() if item.text() == text)

    def install(self, *grids):
        self.c.document.edit(replace(self.c.document.drawing, height_grids=grids))
        self.window.refresh()

    def open(self):
        self.action().trigger()
        self.application.processEvents()
        return next(dialog for dialog in self.window.findChildren(QDialog)
                    if dialog.windowTitle() == DIALOG_TITLE and dialog.isVisible())

    @staticmethod
    def control(dialog, cls, field):
        return dialog.findChild(cls, f"reliefProcess{field}")

    def entry(self, dialog, field):
        return self.control(dialog, QLineEdit, field)

    def label(self, dialog, field):
        return self.control(dialog, QLabel, field).text()

    def preview(self, dialog):
        return self.control(dialog, QPushButton, "Preview")

    def review(self, dialog):
        return self.control(dialog, ProcessReview, "Review")

    def error(self, dialog):
        return dialog.findChild(QLabel, "error").text()

    def populate_setup(self, dialog, grid_id, data):
        picker = self.control(dialog, QComboBox, "Grid")
        picker.setCurrentIndex(picker.findData(grid_id))
        for key, value in field_values(data["setup"]).items():
            self.entry(dialog, key).setText(str(value))

    def populate_stage(self, dialog, stage):
        prefix = stage["kind"].title()
        self.control(dialog, QCheckBox, prefix).setChecked(True)
        self.entry(dialog, f"{prefix}StageId").setText(stage["stage_id"])
        self.entry(dialog, f"{prefix}Stepdown").setText(str(stage["max_stepdown_mm"]))
        if prefix == "Rough":
            self.entry(dialog, "Allowance").setText(str(stage["allowance_mm"]))

    def populate(self, dialog, grid, spec):
        self.populate_setup(dialog, grid.id, spec)
        # Enable in reverse to exercise the canonical rough-before-finish order.
        for stage in reversed(spec["stages"]):
            self.populate_stage(dialog, stage)

    def document_state(self):
        return deepcopy((self.c.get_document(), self.c.document.drawing, self.c.document.selection))

    def assert_cleared(self, review):
        self.assertIsNone(review.snapshot)
        self.assertIsNone(review.offset)
        self.assertEqual(review.table.rowCount(), 0)
        self.assertFalse(review.previous.isEnabled())
        self.assertFalse(review.next.isEnabled())
        self.assertFalse(review.layers.isEnabled())
        self.assertEqual(review.summary.text(), "")
        self.assertEqual(review.page_text.text(), "")

    def test_offscreen_action_and_table_reuse_one_snapshot_then_registered_mcp_exactly(self):
        shift = 634000.25, -573000.5
        grid, spec = grid_at(shift), specification(shift)
        self.install(grid)
        line = self.c.create_line([2, 7], [9, 3], **self.c.guard())["entity_id"]
        self.c.select_entities([line])
        before = self.document_state()
        dialog = self.open()
        self.populate(dialog, grid, spec)
        review = self.review(dialog)
        with patch.object(self.c, "_relief_process_snapshot", wraps=self.c._relief_process_snapshot) as composed:
            QTest.mouseClick(self.preview(dialog), Qt.MouseButton.LeftButton)
            composed.assert_called_once_with(grid.id, spec, **self.c.guard())
            snapshot = review.snapshot
            self.assertIsNotNone(snapshot)
            self.assertIn("粗加工", review.summary.text())
            self.assertIn("精加工", review.summary.text())
            self.assertEqual(review.offset, 0)
            self.assertEqual(review.table.rowCount(), PAGE_SIZE)
            p0 = snapshot.page(0, PAGE_SIZE)
            self.inspect_table(review, p0)
            first = p0["steps"][0]
            self.assertGreater(first["start_mm"][2] - first["end_mm"][2], first["nominal_engaged_drop_upper_mm"])
            self.assertIn("空气不计下切", self.label(dialog, "Scope"))

            QTest.mouseClick(review.next, Qt.MouseButton.LeftButton)
            self.assertEqual(review.offset, PAGE_SIZE)
            self.inspect_table(review, snapshot.page(PAGE_SIZE, PAGE_SIZE))
            QTest.mouseClick(review.previous, Qt.MouseButton.LeftButton)
            self.assertEqual(review.offset, 0)
            final_layer = p0["stages"][1]["layers"][0]["first_step_index"]
            target_index = review.layers.findData(final_layer)
            self.assertGreater(target_index, 0)
            review.layers.setCurrentIndex(target_index)
            expected_offset = final_layer // PAGE_SIZE * PAGE_SIZE
            self.assertEqual(review.offset, expected_offset)
            target_row = final_layer - review.offset
            self.assertTrue(review.table.item(target_row, 0).isSelected())
            self.assertIn("虚拟横移", review.table.item(target_row, 0).text())
            self.assertEqual(review.table.item(target_row, 6).text(), "虚拟空行程（不计下切）")
            self.assertIn("final-surface", review.table.item(target_row, 1).text())
            composed.assert_called_once()

        def request(workspace, tool, args):
            line = json.dumps({"tool": tool, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), line)

        async def compare():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                app = make_server(self.root)
                opts = {"grid_id": grid.id, "spec": spec, **self.c.guard(), "limit": PAGE_SIZE}
                first = await app.call_tool("preview_relief_process", opts)
                page = first.structured_content["result"]
                self.assertEqual(page, p0)
                next_page = await app.call_tool("preview_relief_process",
                                                opts | {"offset": review.offset, "plan_hash": page["plan_hash"]})
                self.assertEqual(next_page.structured_content["result"], snapshot.page(review.offset, PAGE_SIZE))

        asyncio.run(compare())
        self.assertEqual(before, self.document_state())
        self.assertEqual(self.window.canvas._cam_paths, ())
        self.assertEqual(list(self.root.iterdir()), [])

    def inspect_table(self, review, report):
        limits = {stage["stage_id"]: stage["max_stepdown_mm"] for stage in report["stages"]}
        for i, step in enumerate(report["steps"]):
            item = lambda col: review.table.item(i, col)
            self.assertEqual(item(0).data(Qt.ItemDataRole.UserRole), step["index"])
            self.assertEqual(item(3).text(), ", ".join(map(str, step["start_mm"])))
            self.assertEqual(item(4).text(), ", ".join(map(str, step["end_mm"])))
            if step["motion"] in ("approach", "cut"):
                self.assertEqual(item(5).text(), ", ".join(map(str, step["previous_nominal_z_mm"])))
                self.assertEqual(item(6).text(),
                                 f"{step['nominal_engaged_drop_upper_mm']} / {limits[step['stage_id']]}")
            else:
                self.assertEqual(item(5).text(), "—")
                self.assertEqual(item(6).text(), "虚拟空行程（不计下切）")

    def test_no_default_stages_or_values_and_exclude_even_bad_unselected_stage(self):
        self.action().trigger()
        self.assertIn("请先", self.window.status.text())
        grid, spec = grid_at(), specification()
        self.install(grid)
        before = self.document_state()
        dialog = self.open()
        review = self.review(dialog)
        rough = self.control(dialog, QCheckBox, "Rough")
        finish = self.control(dialog, QCheckBox, "Finish")
        for flag, prefix in ((rough, "Rough"), (finish, "Finish")):
            self.assertFalse(flag.isChecked())
            for key in ("StageId", "Stepdown"):
                field = self.entry(dialog, prefix + key)
                self.assertFalse(field.isEnabled())
                self.assertEqual(field.text(), "")
        self.assertFalse(self.entry(dialog, "Allowance").isEnabled())
        click = self.preview(dialog).click
        click()
        self.assertIn("明确选择", self.error(dialog))
        self.populate_setup(dialog, grid.id, spec)
        click()
        self.assertIn("明确勾选", self.error(dialog))
        self.assert_cleared(review)
        rough.setChecked(True)
        self.assertTrue(self.entry(dialog, "Allowance").isEnabled())
        click()
        self.assertIn("粗加工工序标识", self.error(dialog))
        self.populate_stage(dialog, spec["stages"][0])
        self.entry(dialog, "FinishStepdown").setText("not a number")
        click()
        self.assertEqual([plan.stage.kind for plan in review.snapshot.stages], ["rough"])
        rough.setChecked(False)
        self.assert_cleared(review)
        self.populate_stage(dialog, spec["stages"][1])
        click()  # Finish alone cannot borrow nominal results from a disabled rough stage.
        self.assertIn("RELIEF_PROCESS_STEPDOWN", self.error(dialog))
        self.assert_cleared(review)
        self.entry(dialog, "FinishStepdown").setText("9")
        click()
        self.assertEqual([plan.stage.kind for plan in review.snapshot.stages], ["finish"])
        self.assertEqual(review.snapshot.steps[0].previous_nominal_z_mm, (0., 0.))
        self.assertEqual(before, self.document_state())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_parameters_grid_failed_finalize_and_window_states_retire_old_results(self):
        grid, spec = grid_at(), specification()
        unknown = replace(grid_at(known=False), id="unconfirmed-relief")
        self.install(grid, unknown)
        before = self.document_state()
        dialog = self.open()
        self.populate(dialog, grid, spec)
        picker = self.control(dialog, QComboBox, "Grid")
        go, review = self.preview(dialog), self.review(dialog)
        go.click()
        good = review.snapshot.plan_hash
        picker.setCurrentIndex(picker.findData(unknown.id))
        self.assert_cleared(review)
        go.click()
        self.assertIn("RELIEF_DESIGN_DATUM_REQUIRED", self.error(dialog))
        self.assert_cleared(review)
        self.populate(dialog, grid, spec)
        go.click()
        self.assertEqual(review.snapshot.plan_hash, good)
        self.entry(dialog, "FinishStepdown").setText(".4")
        self.assert_cleared(review)
        go.click()
        self.assertIn("RELIEF_PROCESS_STEPDOWN", self.error(dialog))
        self.assert_cleared(review)  # No partial rough result leaks after a late-stage failure.
        self.entry(dialog, "FinishStepdown").setText(".5")
        go.click()
        self.assertIsNotNone(review.snapshot)
        dialog.hide()
        self.assert_cleared(review)
        go.click()
        self.assert_cleared(review)
        dialog.open()
        go.click()
        self.assertIsNotNone(review.snapshot)

        self.window.showMinimized()
        self.application.processEvents()
        self.assert_cleared(review)
        go.click()
        self.assert_cleared(review)
        self.window.showNormal()
        dialog.showNormal()
        self.application.processEvents()
        self.assert_cleared(review)
        go.click()
        self.assertEqual(review.snapshot.plan_hash, good)
        dialog.reject()
        self.assert_cleared(review)
        go.click()
        self.assert_cleared(review)
        self.assertEqual(before, self.document_state())

        dialog = self.open()
        self.populate(dialog, grid, spec)
        go, review = self.preview(dialog), self.review(dialog)
        go.click()
        self.c.create_line([5, 13], [10, 17], **self.c.guard())
        self.assert_cleared(review)
        self.assertIn("版本", self.error(dialog))
        go.click()
        self.assert_cleared(review)

        dialog = self.open()
        self.populate(dialog, grid, spec)
        go, review = self.preview(dialog), self.review(dialog)
        go.click()
        self.assertIsNotNone(review.snapshot)
        self.action("连续多段线").trigger()
        self.assert_cleared(review)
        go.click()
        self.assert_cleared(review)
        self.assertEqual(list(self.root.iterdir()), [])
