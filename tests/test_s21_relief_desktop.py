"""Synthetic Qt workflow for confirming, reading and refreshing saved relief recipes."""

import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
from struct import pack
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
from engraving.relief_process_panel import DIALOG_TITLE, MENU_TITLE, PAGE_SIZE, SAVED_TITLE, ProcessReview
from test_s19_residual_desktop import field_values
from test_s20_relief_process import grid_at, specification
from test_s21_saved_relief import bumped, other_grid, other_spec


class S21ReliefDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.window = WorkbenchWindow(self.root)
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.Type.DeferredDelete)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.show()
        self.app.processEvents()
        self.c = self.window.commands

    def install(self, *grids):
        doc = self.c.document
        doc.edit(replace(doc.drawing, height_grids=grids))
        self.window.refresh()

    def action(self, text):
        return next(item for item in self.window.actions() if item.text() == text)

    def dialog(self, title):
        self.app.processEvents()
        return next(item for item in self.window.findChildren(QDialog)
                    if item.isVisible() and item.windowTitle() == title)

    def draft(self):
        self.action(MENU_TITLE).trigger()
        return self.dialog(DIALOG_TITLE)

    def saved(self, oid):
        def choose(_parent, _title, _caption, choices, *, editable):
            self.assertFalse(editable)
            return next(label for label in choices if oid[:8] in label), True
        with patch("engraving.desktop.QInputDialog.getItem", side_effect=choose):
            self.action("查看保存的工序…").trigger()
        return self.dialog(SAVED_TITLE)

    def create(self, grid, spec, request):
        guard = self.c.guard()
        peek = self.c.preview_relief_process(grid.id, spec, **guard, limit=1)
        return self.c.cam_commit_relief_process(grid.id, spec, **guard, plan_hash=peek["plan_hash"],
                                                request_id=request)["operation_id"]

    @staticmethod
    def control(dialog, widget, field):
        return dialog.findChild(widget, f"reliefProcess{field}")

    def review(self, dialog):
        return self.control(dialog, ProcessReview, "Review")

    def button(self, dialog, name):
        return self.control(dialog, QPushButton, name)

    def populate(self, dialog, grid_id, spec):
        picker = self.control(dialog, QComboBox, "Grid")
        picker.setCurrentIndex(picker.findData(grid_id))
        for key, value in field_values(spec["setup"]).items():
            self.control(dialog, QLineEdit, key).setText(str(value))
        for stage in spec["stages"]:
            side = stage["kind"].title()
            self.control(dialog, QCheckBox, side).setChecked(True)
            self.control(dialog, QLineEdit, side + "StageId").setText(stage["stage_id"])
            self.control(dialog, QLineEdit, side + "Stepdown").setText(str(stage["max_stepdown_mm"]))
            if side == "Rough":
                self.control(dialog, QLineEdit, "Allowance").setText(str(stage["allowance_mm"]))

    def operations(self):
        return self.c.cam_list(self.c.document.id)["operations"]

    def state(self):
        return self.c.get_document(), self.c.document.drawing, self.c.document.selection, {
            item.name: item.read_bytes() for item in self.root.iterdir() if item.is_file()}

    def assert_clear(self, dialog, button):
        review = self.review(dialog)
        self.assertIsNone(review.snapshot)
        self.assertEqual(review.table.rowCount(), 0)
        self.assertFalse(review.next.isEnabled())
        self.assertFalse(self.button(dialog, button).isEnabled())

    def test_current_frozen_preview_saves_once_in_memory_and_saved_view_matches_registered_mcp(self):
        shift = 590_000.125, -475_000.125
        grid, spec = grid_at(shift), specification(shift)
        self.install(grid, other_grid())
        path = self.root / "memory-boundary.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        unchanged = path.read_bytes()
        guard = self.c.guard()
        dlg = self.draft()
        self.assertFalse(self.button(dlg, "Save").isEnabled())
        self.populate(dlg, grid.id, spec)
        QTest.mouseClick(self.button(dlg, "Preview"), Qt.MouseButton.LeftButton)
        review = self.review(dlg)
        snapshot = review.snapshot
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.source.grid_id, grid.id)
        save = self.button(dlg, "Save")
        self.assertTrue(save.isEnabled())
        with patch.object(self.c, "cam_commit_relief_process", wraps=self.c.cam_commit_relief_process) as commit:
            QTest.mouseClick(save, Qt.MouseButton.LeftButton)
            save.click()
        commit.assert_called_once()
        self.assertEqual(commit.call_args.args, (grid.id, spec))
        self.assertEqual(commit.call_args.kwargs | {"request_id": None},
                         guard | {"plan_hash": snapshot.plan_hash, "request_id": None})
        self.assertTrue(commit.call_args.kwargs["request_id"])
        self.assertEqual(path.read_bytes(), unchanged)
        self.assertEqual(self.c.document.revision, guard["expected_revision"] + 1)
        self.assertEqual(len(self.operations()), 1)
        oid = self.operations()[0]["operation_id"]
        self.c.undo(**self.c.guard())
        self.assertEqual(self.operations(), [])
        self.c.redo(**self.c.guard())
        dlg = self.saved(oid)
        visible = self.review(dlg)
        self.assertEqual(visible.snapshot.operation_id, oid)
        self.assertFalse(self.button(dlg, "Refresh").isEnabled())
        self.assertFalse(self.button(dlg, "Apply").isEnabled())
        self.assertEqual(visible.snapshot.page(0, PAGE_SIZE)["steps"], snapshot.page(0, PAGE_SIZE)["steps"])
        before = self.state()

        def request(ws, tool, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=ws),
                                               json.dumps({"tool": tool, "arguments": args}).encode())

        async def compare():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                mcp = make_server(self.root)
                args = dict(operation_id=oid, **self.c.guard(), limit=PAGE_SIZE)
                reply = await mcp.call_tool("cam_read_relief_process", args)
                return reply.structured_content["result"]

        first = asyncio.run(compare())
        self.assertEqual(first, visible.snapshot.page(0, PAGE_SIZE))
        self.assertEqual(visible.table.item(1, 3).text(), ", ".join(map(str, first["steps"][1]["start_mm"])))
        with patch.object(self.c, "_read_saved_relief_snapshot", side_effect=AssertionError("recomputed on flip")):
            QTest.mouseClick(visible.next, Qt.MouseButton.LeftButton)
            self.assertEqual(visible.offset, PAGE_SIZE)
        second = self.c.cam_read_relief_process(oid, **self.c.guard(), offset=visible.offset,
                                                plan_hash=first["plan_hash"], limit=PAGE_SIZE)
        self.assertEqual(visible.table.item(0, 4).text(), ", ".join(map(str, second["steps"][0]["end_mm"])))
        self.assertEqual(before, self.state())

    def test_unsaved_inputs_switch_hide_minimize_cancel_and_external_revision_clear_save(self):
        grid, spec = grid_at(), specification()
        secondary = other_grid()
        self.install(grid, secondary)
        dlg = self.draft()
        self.populate(dlg, grid.id, spec)
        go, save = self.button(dlg, "Preview"), self.button(dlg, "Save")
        go.click()
        self.assertTrue(save.isEnabled())
        self.control(dlg, QLineEdit, "SafetyZ").setText("0")
        self.assert_clear(dlg, "Save")
        go.click()
        self.assertIn("INVALID_RELIEF_FINISHING_SETUP", dlg.findChild(QLabel, "error").text())
        save.click()
        self.assertEqual(self.operations(), [])
        self.populate(dlg, grid.id, spec)
        go.click()
        picker = self.control(dlg, QComboBox, "Grid")
        picker.setCurrentIndex(picker.findData(secondary.id))
        self.assert_clear(dlg, "Save")
        self.populate(dlg, grid.id, spec)
        go.click()
        self.window.showMinimized()
        self.app.processEvents()
        self.assert_clear(dlg, "Save")
        self.window.showNormal()
        dlg.showNormal()
        self.app.processEvents()
        save.click()
        self.assert_clear(dlg, "Save")
        go.click()
        self.assertTrue(save.isEnabled())
        dlg.hide()
        self.assert_clear(dlg, "Save")
        dlg.open()
        self.assert_clear(dlg, "Save")
        go.click()
        self.c.create_circle((40, 40), 1, **self.c.guard())
        self.assert_clear(dlg, "Save")
        self.assertIn("版本", dlg.findChild(QLabel, "error").text())
        save.click()
        self.assertEqual(self.operations(), [])
        cancelled = self.draft()
        self.populate(cancelled, grid.id, spec)
        self.button(cancelled, "Preview").click()
        cancelled.reject()
        self.assert_clear(cancelled, "Save")
        self.button(cancelled, "Save").click()
        self.assertEqual(self.operations(), [])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_saved_stale_refresh_guard_disabled_missing_and_failed_no_partial_result(self):
        grid, second = grid_at(), other_grid()
        self.install(grid, second)
        oid = self.create(grid, specification(), "verify-one")
        intact = self.create(second, other_spec(), "verify-two")
        editing = bumped(grid)
        self.install(editing, second)
        self.c.cam_set_enabled(oid, False, **self.c.guard())
        with patch.object(self.c, "_relief_process_snapshot", side_effect=AssertionError("not a preview target")):
            stopped = self.saved(oid)
            self.assertIn("已停用", self.control(stopped, QLabel, "SavedStatus").text())
            self.assertFalse(self.button(stopped, "Refresh").isEnabled())
            self.assert_clear(stopped, "Apply")
            stopped.reject()
            self.c.cam_set_enabled(oid, True, **self.c.guard())
            dlg = self.saved(oid)
            self.assertIn("已过期", self.control(dlg, QLabel, "SavedStatus").text())
            self.assertTrue(self.button(dlg, "Refresh").isEnabled())
            self.assert_clear(dlg, "Apply")
        old = self.state()
        refresh, apply = self.button(dlg, "Refresh"), self.button(dlg, "Apply")
        refresh.click()
        planned = self.c.cam_refresh_relief_process_preview(oid, **self.c.guard())
        self.assertEqual(self.review(dlg).snapshot.page(0, 50), planned["preview"])
        self.assertTrue(apply.isEnabled())
        self.assertEqual(self.state(), old)
        dlg.hide()
        self.assert_clear(dlg, "Apply")
        dlg.open()
        apply.click()
        self.assertEqual(self.state(), old)
        refresh.click()
        self.c.create_line([26, 21], [28, 23], **self.c.guard())
        self.assert_clear(dlg, "Apply")
        apply.click()
        self.assertTrue(self.c.cam_get(self.c.document.id, oid)["stale"])
        dlg.reject()

        invalid = replace(grid, elevations=pack(f"<{grid.count}f", *([18] * grid.count)))
        self.install(invalid, second)
        dlg = self.saved(oid)
        self.button(dlg, "Refresh").click()
        self.assertIn("RELIEF_FINISHING_Z_RANGE", dlg.findChild(QLabel, "error").text())
        self.assert_clear(dlg, "Apply")
        dlg.reject()

        self.install(editing, second)
        dlg = self.saved(oid)
        self.button(dlg, "Refresh").click()
        apply = self.button(dlg, "Apply")
        QTest.mouseClick(apply, Qt.MouseButton.LeftButton)
        self.assertFalse(dlg.isVisible())
        self.assertFalse(self.c.cam_get(self.c.document.id, oid)["stale"])
        self.assertFalse(self.c.cam_get(self.c.document.id, intact)["stale"])
        reloaded = self.saved(oid)
        self.assertEqual(self.review(reloaded).snapshot.operation_id, oid)
        self.assertNotEqual(self.review(reloaded).snapshot.plan_hash, planned["preview"]["plan_hash"])
        reloaded.reject()
        self.install(second)
        with patch.object(self.c, "_relief_process_snapshot", side_effect=AssertionError("missing previous grid")):
            missing = self.saved(oid)
            self.assertIn("原高度网格缺失", self.control(missing, QLabel, "SavedStatus").text())
            self.assertFalse(self.button(missing, "Refresh").isEnabled())
            self.assertFalse(self.button(missing, "LoadSaved").isEnabled())
            self.assert_clear(missing, "Apply")
        self.assertEqual(list(self.root.iterdir()), [])
