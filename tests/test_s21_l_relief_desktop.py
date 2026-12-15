"""Exercise L S21 through the actual Qt menus and the registered MCP tool registry."""

import asyncio
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton

from engraving import relief_job
from engraving.document import LReliefOperation
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.relief_process_panel import PAGE_SIZE, SAVED_L_TITLE
import test_s20_relief_l_desktop as qt
from test_s19_relief_l_boundary import _NX, _VALUES, box_for, heights
from test_s20_relief_l_process import spec
from test_s21_cam_state import attached

_COMMIT = "cam_commit_relief_process_l_boundary"
_READ = "cam_read_relief_process_l_boundary"
_REFRESH = "cam_refresh_relief_process_l_boundary_preview"
_APPLY = "cam_refresh_relief_process_l_boundary_commit"
_ANCHOR = (-657_931.375, 506_152.625)


class S21ReliefLDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    source = qt.S20ReliefLDesktopTests
    setUp = source.setUp
    close_window = source.close_window
    action = source.action
    install = source.install
    open = source.open
    control = staticmethod(source.control)
    entry = source.entry
    label = source.label
    error = source.error
    preview = source.preview
    review = source.review
    populate = source.populate
    populate_setup = source.populate_setup
    populate_stage = source.populate_stage
    inspect_table = source.inspect_table
    switch = source.switch
    corner = source.corner
    state = source.state
    assert_empty = source.no_result

    def button(self, dialog, name):
        return self.control(dialog, QPushButton, name)

    def menu(self, oid):
        def select(_parent, _title, _label, choices, *, editable):
            self.assertFalse(editable)
            selected = next(choice for choice in choices if oid[:8] in choice)
            self.assertIn("L 形浮雕粗精配方", selected)
            return selected, True

        with (patch("engraving.desktop.QInputDialog.getItem", side_effect=select),
              patch("engraving.desktop.open_saved_relief_process", side_effect=AssertionError("rectangle fallback"))):
            self.action("查看保存的工序…").trigger()
        self.application.processEvents()
        return next(item for item in self.window.findChildren(QDialog)
                    if item.isVisible() and item.windowTitle() == SAVED_L_TITLE)

    def via(self, tool, **args):
        def dispatch(workspace, name, arguments):
            call = json.dumps({"tool": name, "arguments": arguments}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), call)

        async def go():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as called:
                response = await make_server(self.root).call_tool(tool, args)
                called.assert_called_once()
                return response.structured_content["result"]
        return asyncio.run(go())

    def create_preview(self, grid, settings, corner):
        dialog = self.open()
        self.populate(dialog, grid, settings)
        self.switch(dialog, "orthogonal_l")
        self.corner(dialog, corner)
        self.assertTrue(self.button(dialog, "SaveL").isVisible())
        self.assertFalse(self.button(dialog, "SaveL").isEnabled())
        self.preview(dialog).click()
        self.assertEqual(self.error(dialog), "")
        return dialog

    def create_core(self, grid, settings, corner, request):
        trial = self.c.preview_relief_process_l_boundary(grid.id, settings, corner, **self.c.guard(), limit=1)
        return self.via(_COMMIT, grid_id=grid.id, spec=settings, corner_cutout_work_mm=corner,
                        **self.c.guard(), request_id=request, plan_hash=trial["plan_hash"])["operation_id"]

    def test_actual_explicit_save_and_reopened_read_show_exact_l_plan_and_do_not_write_files(self):
        grid = heights(anchor=_ANCHOR)
        self.install(grid, replace(heights(), id="unrelated"))
        line = self.c.create_line((4., 13.), (11., 16.), **self.c.guard())["entity_id"]
        planar = attached(self.c, line, "visible-planar")
        self.c.select_entities([line])
        ordinary = self.root / "existing-project.cad.json"
        self.c.save_project_as(ordinary, **self.c.guard())
        initial = self.state()
        guard = self.c.guard()
        settings, corner = spec(_ANCHOR), box_for(True, False)
        dialog = self.create_preview(grid, settings, corner)
        snapshot = self.review(dialog).snapshot
        self.assertFalse(self.button(dialog, "Save").isVisible())
        self.assertTrue(self.button(dialog, "SaveL").isEnabled())
        self.assertEqual(self.state(), initial)
        trial = self.via("preview_relief_process_l_boundary", grid_id=grid.id, spec=settings,
                         corner_cutout_work_mm=corner, **guard, limit=PAGE_SIZE)
        self.assertEqual(trial, snapshot.page(0, PAGE_SIZE))
        with (patch.object(self.c, _COMMIT, wraps=getattr(self.c, _COMMIT)) as commit,
              patch.object(self.c, "cam_commit_relief_process", side_effect=AssertionError("never rectangle"))):
            button = self.button(dialog, "SaveL")
            self.button(dialog, "Save").clicked.emit()
            commit.assert_not_called()
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            button.clicked.emit()
            commit.assert_called_once()
        self.assertEqual(commit.call_args.args, (grid.id, settings, corner))
        self.assertEqual(commit.call_args.kwargs["plan_hash"], trial["plan_hash"])
        self.assertEqual(guard, {k: commit.call_args.kwargs[k] for k in guard})
        self.assertEqual(self.c.document.selection, (line,))
        self.assertEqual(list(self.root.iterdir()), [ordinary])
        self.assertEqual(ordinary.read_bytes(), initial[-1][ordinary.name])
        self.assertEqual(self.c.document.revision, guard["expected_revision"]+1)
        rows = self.c.cam_list(self.c.document.id)["operations"]
        self.assertEqual([r["kind"] for r in rows], ["planar", relief_job.L_KIND])
        self.assertEqual(rows[0]["operation_id"], planar)
        oid = rows[1]["operation_id"]
        self.c.undo(**self.c.guard())
        self.assertEqual(len(self.c.cam_list(self.c.document.id)["operations"]), 1)
        self.c.redo(**self.c.guard())
        self.assertEqual([r["operation_id"] for r in self.c.cam_list(self.c.document.id)["operations"]], [planar, oid])
        path = self.root / "updated-project.cad.json"
        self.via("save_project_as", path=path.name, **self.c.guard())
        self.assertEqual(json.loads(path.read_bytes())["schema_version"], 12)
        self.via("open_project", path=path.name, **self.c.guard())
        before = self.state()
        with patch.object(self.c, "_read_saved_relief_snapshot", wraps=self.c._read_saved_relief_snapshot) as read:
            saved = self.menu(oid)
            kept = self.review(saved)
            read.assert_called_once()
            frozen = kept.snapshot
            self.assertEqual(frozen.scope, relief_job.L_SAVED_SCOPE)
            self.assertEqual(frozen.operation_id, oid)
            self.assertEqual(self.label(saved, "SavedCorner"), ", ".join(map(str, corner)))
            self.assertIn("已存 L 形工序", kept.summary.text())
            self.assertIn("缺角未评估", kept.summary.text())
            self.assertFalse(self.button(saved, "Refresh").isEnabled())
            self.assertFalse(self.button(saved, "Apply").isEnabled())
            self.assertEqual(frozen.page(0, PAGE_SIZE)["steps"], trial["steps"])
            QTest.mouseClick(kept.next, Qt.MouseButton.LeftButton)
            second = kept.snapshot.page(PAGE_SIZE, PAGE_SIZE)
            self.inspect_table(kept, second)
            read.assert_called_once()
        page = self.via(_READ, operation_id=oid, **self.c.guard(), limit=PAGE_SIZE)
        self.assertEqual(page, frozen.page(0, PAGE_SIZE))
        self.assertEqual(self.via(_READ, operation_id=oid, **self.c.guard(), limit=PAGE_SIZE,
                                  offset=PAGE_SIZE, plan_hash=page["plan_hash"]), second)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.window.canvas._cam_paths, ())
        saved.reject()

    def test_stale_l_requires_separate_review_and_confirm_with_exact_mcp_digest(self):
        grid, unrelated = heights(), replace(heights(anchor=_ANCHOR), id="leave-alone")
        self.install(grid, unrelated)
        settings, corner = spec(), box_for(False, False)
        oid = self.create_core(grid, settings, corner, "refresh-this")
        other = self.create_core(unrelated, spec(_ANCHOR), box_for(True, False), "unchanged-other")
        project = self.root / "refresh-project.cad.json"
        self.c.save_project_as(project, **self.c.guard())
        unmodified = project.read_bytes()
        values = list(_VALUES)
        values[7*_NX+1] += .375
        changed = heights(values=values)
        self.install(changed, unrelated)
        current = self.c.guard()
        before = self.state()
        dialog = self.menu(oid)
        refresh, review, apply = self.button(dialog, "Refresh"), self.review(dialog), self.button(dialog, "Apply")
        self.assertIn("已过期", self.label(dialog, "SavedStatus"))
        self.assertFalse(self.button(dialog, "LoadSaved").isEnabled())
        self.assertTrue(refresh.isEnabled())
        self.assertFalse(apply.isEnabled())
        self.assertIsNone(review.snapshot)
        apply.clicked.emit()
        self.assertEqual(self.state(), before)
        report = self.via(_REFRESH, operation_id=oid, **current)
        raw = self.c._refresh_saved_relief(oid, None, **current, expected_type=LReliefOperation)
        with patch.object(self.c, "_refresh_saved_relief", return_value=(*raw[:-1], "0" * 64)):
            refresh.click()
            self.assertIn("PREVIEW_MISMATCH", self.error(dialog))
            self.assertIsNone(review.snapshot)
            self.assertFalse(apply.isEnabled())
        self.assertEqual(self.state(), before)
        with patch.object(self.c, "_refresh_saved_relief", wraps=self.c._refresh_saved_relief) as call:
            QTest.mouseClick(refresh, Qt.MouseButton.LeftButton)
            call.assert_called_once()
            self.assertTrue(apply.isEnabled())
            self.assertIn("尚未更新", self.label(dialog, "SavedStatus"))
            self.assertEqual(review.snapshot.page(0, 50), report["preview"])
            QTest.mouseClick(review.next, Qt.MouseButton.LeftButton)
            call.assert_called_once()
        self.assertEqual(self.state(), before)
        dialog.hide()
        self.assertIsNone(review.snapshot)
        self.assertFalse(apply.isEnabled())
        self.assertEqual(self.control(dialog, QLabel, "SavedStatus").toolTip(), "")
        dialog.open()
        apply.clicked.emit()
        self.assertTrue(self.c.cam_get(self.c.document.id, oid)["stale"])
        refresh.click()
        self.assertTrue(apply.isEnabled())

        # Closing/reopening during the consume callback cannot submit that old ticket.
        clear = review.clear
        event_count = 0
        def conceal_during_confirm():
            nonlocal event_count
            clear()
            event_count += 1
            if event_count == 1:
                dialog.hide()
                dialog.open()

        with (patch.object(review, "clear", side_effect=conceal_during_confirm),
              patch.object(self.c, _APPLY, side_effect=AssertionError("retired L confirm"))):
            apply.clicked.emit()
        self.assertIsNone(review.snapshot)
        self.assertFalse(apply.isEnabled())
        self.assertEqual(self.state(), before)
        refresh.click()
        with (patch.object(self.c, _APPLY, wraps=getattr(self.c, _APPLY)) as apply_call,
              patch.object(self.c, "cam_refresh_relief_process_commit", side_effect=AssertionError("wrong refresh"))):
            QTest.mouseClick(apply, Qt.MouseButton.LeftButton)
            apply.clicked.emit()
            apply_call.assert_called_once_with(oid, **current, refresh_hash=report["refresh_hash"])
        self.assertEqual(project.read_bytes(), unmodified)
        self.assertFalse(self.c.cam_get(self.c.document.id, oid)["stale"])
        self.assertFalse(self.c.cam_get(self.c.document.id, other)["stale"])
        self.c.undo(**self.c.guard())
        self.assertTrue(self.c.cam_get(self.c.document.id, oid)["stale"])
        self.c.redo(**self.c.guard())
        frozen = self.menu(oid)
        actual = self.via(_READ, operation_id=oid, **self.c.guard(), limit=PAGE_SIZE)
        self.assertEqual(self.review(frozen).snapshot.page(0, PAGE_SIZE), actual)
        self.assertEqual(actual["steps"], report["preview"]["steps"][:PAGE_SIZE])
        frozen.reject()

    def test_reentry_cancel_wrong_saved_binding_late_failure_and_disabled_states(self):
        grid = heights()
        self.install(grid)
        settings, corner = spec(), box_for(False, False)
        dialog = self.create_preview(grid, settings, corner)
        save_l = self.button(dialog, "SaveL")
        self.assertTrue(save_l.isEnabled())
        self.switch(dialog, "rectangle")
        save_l.clicked.emit()
        self.switch(dialog, "orthogonal_l")
        self.corner(dialog, corner)
        self.assertFalse(save_l.isEnabled())
        self.preview(dialog).click()
        self.assertTrue(save_l.isEnabled())
        source = self.review(dialog).snapshot
        with patch.object(self.c, "_relief_process_l_snapshot", return_value=replace(source, steps=source.steps[:-1])):
            self.preview(dialog).click()
            self.assertIn("PREVIEW_MISMATCH", self.error(dialog))
            self.assertFalse(save_l.isEnabled())
        self.preview(dialog).click()
        self.assertTrue(save_l.isEnabled())
        self.entry(dialog, "CutoutLeft").setText("3")
        self.entry(dialog, "CutoutLeft").setText(str(corner[0]))
        save_l.clicked.emit()
        dialog.reject()
        self.assertEqual(self.c.cam_list(self.c.document.id)["operations"], [])

        oid = self.create_core(grid, settings, corner, "actual-typed")
        receipt = self.c._read_saved_relief_snapshot(oid, **self.c.guard(), expected_type=LReliefOperation)
        operation = self.c.document.drawing.cam_operations[0]
        different_spec = settings | {"setup": settings["setup"] | {"frame": settings["setup"]["frame"] | {
            "origin_drawing_xy_mm": [.125, .25]}}}
        wrong_frame = self.c._relief_process_l_snapshot(grid.id, different_spec, corner, **self.c.guard())
        forged = replace(receipt, preview=wrong_frame, plan_hash=relief_job.saved_plan_identity(
            operation, wrong_frame.plan_hash, relief_job.L_SAVED_SCOPE))
        with patch.object(self.c, "_read_saved_relief_snapshot", return_value=forged):
            dialog = self.menu(oid)
        self.assertIn("PREVIEW_MISMATCH", self.error(dialog))
        self.assertIsNone(self.review(dialog).snapshot)
        dialog.reject()
        dialog = self.menu(oid)
        active_review = self.review(dialog)
        def late(*_args, **_kwargs):
            dialog.hide()
            dialog.open()
            self.button(dialog, "LoadSaved").clicked.emit()
            return receipt

        with patch.object(self.c, "_read_saved_relief_snapshot", side_effect=late) as read:
            self.button(dialog, "LoadSaved").click()
            read.assert_called_once()
        self.assertIsNone(active_review.snapshot)
        self.assertFalse(self.button(dialog, "Apply").isEnabled())
        self.button(dialog, "LoadSaved").click()
        self.assertEqual(active_review.snapshot.plan_hash, receipt.plan_hash)
        # This genuine project revision retires the old view and its pending controls.
        self.c.cam_set_enabled(oid, False, **self.c.guard())
        self.assertIn("版本", self.error(dialog))
        self.assertIsNone(active_review.snapshot)
        self.assertFalse(self.button(dialog, "LoadSaved").isEnabled())
        self.button(dialog, "LoadSaved").clicked.emit()
        self.assertIsNone(active_review.snapshot)
        dialog.reject()
        with patch.object(self.c, "_relief_process_l_snapshot", side_effect=AssertionError("no disabled work")):
            disabled = self.menu(oid)
            self.assertIn("已停用", self.label(disabled, "SavedStatus"))
            for k in ("LoadSaved", "Refresh", "Apply"):
                self.assertFalse(self.button(disabled, k).isEnabled())
                self.button(disabled, k).clicked.emit()
            disabled.reject()
        self.c.cam_set_enabled(oid, True, **self.c.guard())
        self.install()
        missing = self.menu(oid)
        self.assertIn("缺失", self.label(missing, "SavedStatus"))
        self.assertFalse(self.button(missing, "Refresh").isEnabled())
        missing.reject()
        high = list(_VALUES)
        high[7*_NX+1] = 18.
        self.install(heights(values=high))
        invalid = self.menu(oid)
        self.button(invalid, "Refresh").click()
        self.assertIn("RELIEF_FINISHING_Z_RANGE", self.error(invalid))
        self.assertFalse(self.button(invalid, "Apply").isEnabled())
        self.assertIsNone(self.review(invalid).snapshot)
        invalid.reject()
        self.c.document.edit(replace(self.c.document.drawing, height_grids=(grid,), cam_operations=(
            replace(operation, corner_cutout_work_mm=tuple(box_for(True, False))),)))
        self.window.refresh()
        tampered = self.menu(oid)
        self.assertIn("不能重算", self.label(tampered, "SavedStatus"))
        for key in ("LoadSaved", "Refresh", "Apply"):
            self.assertFalse(self.button(tampered, key).isEnabled())
        tampered.reject()
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
