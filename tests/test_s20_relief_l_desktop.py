"""Actual S20 Qt machining entry and registered MCP agree on a purely offline L trial."""

import asyncio
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QPushButton, QWidget

from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.relief_process import plan_identity
from engraving.relief_process_panel import PAGE_SIZE
import test_s20_relief_desktop as qt
from test_s19_relief_l_boundary import box_for, heights
from test_s20_relief_l_process import spec as declared

_CORNERS = ("CutoutLeft", "CutoutBottom", "CutoutRight", "CutoutTop")
_TOOL = "preview_relief_process_l_boundary"


class S20ReliefLDesktopTests(unittest.TestCase):
    # Reuse the same real WorkbenchWindow fixture and numeric setup/table inputs
    # as the existing rectangle suite, without inheriting its test cases.
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    setUp = qt.S20ReliefDesktopTests.setUp
    close_window = qt.S20ReliefDesktopTests.close_window
    action = qt.S20ReliefDesktopTests.action
    install = qt.S20ReliefDesktopTests.install
    open = qt.S20ReliefDesktopTests.open
    control = staticmethod(qt.S20ReliefDesktopTests.control)
    entry = qt.S20ReliefDesktopTests.entry
    label = qt.S20ReliefDesktopTests.label
    preview = qt.S20ReliefDesktopTests.preview
    review = qt.S20ReliefDesktopTests.review
    error = qt.S20ReliefDesktopTests.error
    populate = qt.S20ReliefDesktopTests.populate
    populate_setup = qt.S20ReliefDesktopTests.populate_setup
    populate_stage = qt.S20ReliefDesktopTests.populate_stage
    inspect_table = qt.S20ReliefDesktopTests.inspect_table

    def state(self):
        doc = self.c.document
        workspace = {p.name: p.read_bytes() for p in self.root.iterdir()}
        return self.c.get_document(), doc.drawing, doc.selection, doc.selection_epoch, tuple(doc._history), doc._index, workspace

    def switch(self, dialog, boundary):
        mode = self.control(dialog, QComboBox, "BoundaryMode")
        self.assertGreaterEqual(mode.findData(boundary), 0)
        mode.setCurrentIndex(mode.findData(boundary))

    def corner(self, dialog, values):
        for field, value in zip(_CORNERS, values, strict=True):
            self.entry(dialog, field).setText(str(value))

    def save(self, dialog):
        return self.control(dialog, QPushButton, "Save")

    def no_result(self, dialog):
        review = self.review(dialog)
        qt.S20ReliefDesktopTests.assert_cleared(self, review)
        self.assertEqual(review.summary.toolTip(), "")
        self.assertFalse(self.save(dialog).isEnabled())

    def via_mcp(self, args, *, error=False):
        def dispatch(workspace, tool, payload):
            message = json.dumps({"tool": tool, "arguments": payload}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), message)

        async def go():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as called:
                response = await make_server(self.root).call_tool(_TOOL, args)
                called.assert_called_once()
                return response.structured_content["error" if error else "result"]
        return asyncio.run(go())

    def test_actual_action_near_far_explicit_opt_in_and_true_frozen_xyz_at_each_page(self):
        near = heights()
        far_origin = -691_327.125, 489_731.375
        far = replace(heights(anchor=far_origin), id="far-other-grid")
        self.install(near, far)
        line = self.c.create_line((8, 31), (9, 33), **self.c.guard())["entity_id"]
        self.c.select_entities([line])
        before = self.state()
        for grid, settings, corner in ((near, declared(), box_for(False, False)),
                                       (far, declared(far_origin), box_for(True, False))):
            with self.subTest(grid=grid.id):
                dialog = self.open()
                mode = self.control(dialog, QComboBox, "BoundaryMode")
                visible = self.control(dialog, QWidget, "CutoutFields")
                self.assertEqual(mode.currentData(), "rectangle")
                self.assertFalse(visible.isVisible())
                self.assertTrue(self.save(dialog).isVisible())
                self.assertFalse(self.save(dialog).isEnabled())
                self.switch(dialog, "orthogonal_l")
                self.assertTrue(visible.isVisible())
                self.assertFalse(self.save(dialog).isVisible())
                self.assertTrue(all(not self.entry(dialog, key).text() for key in _CORNERS))
                self.assertFalse(self.control(dialog, QCheckBox, "Rough").isChecked())
                self.assertFalse(self.control(dialog, QCheckBox, "Finish").isChecked())
                self.populate(dialog, grid, settings)
                preview, review = self.preview(dialog), self.review(dialog)
                with patch.object(self.c, "_relief_process_l_snapshot", wraps=self.c._relief_process_l_snapshot) as solve:
                    preview.click()
                    self.assertIn("缺角", self.error(dialog))
                    solve.assert_not_called()
                    self.corner(dialog, corner)
                    QTest.mouseClick(preview, Qt.MouseButton.LeftButton)
                    self.assertEqual(self.error(dialog), "")
                    solve.assert_called_once_with(grid.id, settings, corner, **self.c.guard())
                    frozen = review.snapshot
                    self.assertIn("两条原臂", review.summary.text())
                    self.assertIn("缺角未评估", review.summary.text())
                    self.assertIn("空气不计下切", self.label(dialog, "Scope"))
                    prime = frozen.page(0, PAGE_SIZE)
                    self.assertIn(prime["boundary_id"], review.summary.toolTip())
                    self.assertIn(prime["source_plan_hash"], review.summary.toolTip())
                    self.assertIn(prime["plan_hash"], review.summary.toolTip())
                    self.assertEqual(review.offset, 0)
                    self.inspect_table(review, prime)
                    QTest.mouseClick(review.next, Qt.MouseButton.LeftButton)
                    self.inspect_table(review, frozen.page(PAGE_SIZE, PAGE_SIZE))
                    final = prime["stages"][1]["layers"][0]["first_step_index"]
                    review.layers.setCurrentIndex(review.layers.findData(final))
                    self.assertEqual(review.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), final)
                    self.assertIs(review.snapshot, frozen)
                    solve.assert_called_once()
                args = {"grid_id": grid.id, "spec": settings, "corner_cutout_work_mm": corner,
                        **self.c.guard(), "limit": PAGE_SIZE}
                actual = self.via_mcp(args)
                self.assertEqual(actual, prime)
                paged = self.via_mcp(args | {"offset": review.offset, "plan_hash": actual["plan_hash"]})
                self.inspect_table(review, paged)
                self.assertEqual(paged, frozen.page(review.offset, PAGE_SIZE))
                source = self.c.preview_relief_finishing_l_boundary(grid.id, settings["setup"], corner, **self.c.guard(), limit=1)
                self.assertEqual(actual["source_plan_hash"], source["plan_hash"])
                self.assertEqual(actual["boundary_id"], source["boundary_id"])
                self.assertTrue(any(s.line.motion == "cut" and s.line.start_mm[2] != s.line.end_mm[2]
                                    for s in frozen.steps if s.stage.kind == "finish"))
                self.save(dialog).clicked.emit()  # Even a queued pre-switch click cannot save an L preview.
                self.assertEqual(self.state(), before)
                self.assertEqual(self.window.canvas._cam_paths, ())
                dialog.reject()

    def test_rectangle_save_disarmed_and_restored_only_by_new_rectangle_confirmation(self):
        grid, settings, corner = heights(), declared(), box_for(False, False)
        self.install(grid)
        disk_path = self.root / "original.cad.json"
        self.c.save_project_as(disk_path, **self.c.guard())
        before = self.state()
        dialog = self.open()
        self.populate(dialog, grid, settings)
        preview, save, review = self.preview(dialog), self.save(dialog), self.review(dialog)
        preview.click()
        old_rect = review.snapshot.plan_hash
        self.assertTrue(save.isEnabled() and save.isVisible())
        self.switch(dialog, "orthogonal_l")
        self.no_result(dialog)
        self.assertFalse(save.isVisible())
        self.corner(dialog, corner)
        preview.click()
        l_snapshot = review.snapshot
        self.assertNotEqual(l_snapshot.plan_hash, old_rect)
        with patch.object(self.c, "cam_commit_relief_process", side_effect=AssertionError("L save attempted")):
            save.clicked.emit()
            self.entry(dialog, "FinishStepdown").setText(".4")
            self.no_result(dialog)
            preview.click()
            self.assertIn("RELIEF_PROCESS_STEPDOWN", self.error(dialog))
            self.no_result(dialog)
            self.assertEqual(self.via_mcp({"grid_id": grid.id, "corner_cutout_work_mm": corner,
                                          "spec": settings | {"stages": [settings["stages"][0],
                                                                       settings["stages"][1] | {"max_stepdown_mm": .4}]},
                                          **self.c.guard(), "limit": 1}, error=True)["code"], "RELIEF_PROCESS_STEPDOWN")
            self.switch(dialog, "rectangle")
            self.no_result(dialog)
            self.assertTrue(save.isVisible())
            self.assertTrue(all(not self.entry(dialog, key).text() for key in _CORNERS))
            save.clicked.emit()
            self.entry(dialog, "FinishStepdown").setText(".5")
            with patch.object(self.c, "_relief_process_snapshot", return_value=l_snapshot):
                preview.click()
                self.assertIn("PREVIEW_MISMATCH", self.error(dialog))
                self.no_result(dialog)
                save.clicked.emit()
            self.assertEqual(self.state(), before)
        preview.click()
        self.assertTrue(save.isEnabled())
        self.assertEqual(review.snapshot.plan_hash, old_rect)
        clear = review.clear

        def switch_as_confirm_clears():
            clear()
            if self.control(dialog, QComboBox, "BoundaryMode").currentData() == "rectangle":
                self.switch(dialog, "orthogonal_l")

        with patch.object(review, "clear", side_effect=switch_as_confirm_clears):
            with patch.object(self.c, "cam_commit_relief_process", side_effect=AssertionError("late L save")):
                save.clicked.emit()
        self.no_result(dialog)
        self.assertFalse(save.isVisible())
        self.assertEqual(self.state(), before)
        self.switch(dialog, "rectangle")
        preview.click()
        self.assertTrue(save.isEnabled())
        self.assertEqual(review.snapshot.plan_hash, old_rect)
        with patch.object(self.c, "cam_commit_relief_process", wraps=self.c.cam_commit_relief_process) as commit:
            QTest.mouseClick(save, Qt.MouseButton.LeftButton)
            save.clicked.emit()
            commit.assert_called_once()
        self.assertEqual(len(self.c.cam_list(self.c.document.id)["operations"]), 1)
        self.assertEqual(disk_path.read_bytes(), before[-1][disk_path.name])

    def test_late_returns_bad_provenance_and_hidden_or_stale_window_leave_no_armed_result(self):
        grid, settings, corner = heights(), declared(), box_for(False, False)
        self.install(grid, replace(heights(), id="other"))
        before = self.state()
        dialog = self.open()
        self.populate(dialog, grid, settings)
        self.switch(dialog, "orthogonal_l")
        self.corner(dialog, corner)
        go, review = self.preview(dialog), self.review(dialog)
        actual = self.c._relief_process_l_snapshot(grid.id, settings, corner, **self.c.guard())
        false_source = replace(actual.source, steps=actual.source.steps[:-1])
        changed_source = replace(actual, source=false_source, plan_hash=plan_identity(false_source, actual.stages, actual.steps))
        no_finish = actual.stages[:-1]
        changed_stages = replace(actual, stages=no_finish, plan_hash=plan_identity(actual.source, no_finish, actual.steps))
        bad = (replace(actual, plan_hash="0" * 64), replace(actual, steps=actual.steps[:-1]), changed_source,
               changed_stages, self.c._relief_process_l_snapshot("other", settings, corner, **self.c.guard()),
               self.c._relief_process_l_snapshot(grid.id, settings, box_for(True, False), **self.c.guard()))
        for swapped in bad:
            with patch.object(self.c, "_relief_process_l_snapshot", return_value=swapped):
                go.click()
            self.assertIn("PREVIEW_MISMATCH", self.error(dialog))
            self.no_result(dialog)

        self.entry(dialog, "CutoutLeft").setText("1e-999")
        with patch.object(self.c, "_relief_process_l_snapshot", side_effect=AssertionError("not a representable corner")):
            go.click()
            self.assertIn("可表示", self.error(dialog))
            self.no_result(dialog)
        self.corner(dialog, corner)

        def inputs_back():
            self.entry(dialog, "FinishStepdown").setText(".4")
            self.entry(dialog, "FinishStepdown").setText(".5")

        def boundary_back():
            self.switch(dialog, "rectangle")
            self.switch(dialog, "orthogonal_l")
            self.corner(dialog, corner)

        def window_back():
            dialog.hide()
            dialog.open()
            self.application.processEvents()

        def minimize_back():
            self.window.showMinimized()
            self.application.processEvents()
            self.window.showNormal()
            dialog.showNormal()
            self.application.processEvents()

        # Each event occurs between computation and delivery of an otherwise
        # valid result for the same input. Changing back is not consent.
        for interrupt in (inputs_back, boundary_back, window_back, minimize_back):
            with self.subTest(interrupt=interrupt.__name__):
                def late(*_args, **_kwargs):
                    go.clicked.emit()
                    interrupt()
                    return actual
                with patch.object(self.c, "_relief_process_l_snapshot", side_effect=late) as called:
                    go.click()
                    called.assert_called_once()
                self.no_result(dialog)
                self.assertTrue(go.isEnabled())
                go.click()
                self.assertEqual(review.snapshot.plan_hash, actual.plan_hash)

        picker = self.control(dialog, QComboBox, "Grid")
        picker.setCurrentIndex(picker.findData("other"))
        picker.setCurrentIndex(picker.findData(grid.id))
        self.no_result(dialog)
        go.click()
        dialog.hide()
        self.no_result(dialog)
        review.next.clicked.emit()
        self.no_result(dialog)
        dialog.open()
        go.click()
        self.assertEqual(review.snapshot.plan_hash, actual.plan_hash)
        self.action("连续多段线").trigger()
        self.no_result(dialog)
        self.assertEqual(self.state(), before)

        dialog = self.open()
        self.populate(dialog, grid, settings)
        self.switch(dialog, "orthogonal_l")
        self.corner(dialog, corner)
        go = self.preview(dialog)

        def edited(*_args, **_kwargs):
            self.c.create_line((19, 31), (21, 38), **self.c.guard())
            return actual
        with patch.object(self.c, "_relief_process_l_snapshot", side_effect=edited):
            go.click()
        self.no_result(dialog)
        self.assertIn("版本", self.error(dialog))
        go.clicked.emit()
        self.no_result(dialog)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
