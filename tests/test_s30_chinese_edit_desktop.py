"""Real Qt S30 Chinese task authoring, meaningful choice and readback lifecycle."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from engraving.chinese_edit_panel import DIALOG_TITLE, MENU_TITLE
from engraving.desktop import WorkbenchWindow
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s13_machining_setup import SPEC, attach_existing
from test_s30_chinese_edit_task import confirmed, moving, receipt, role


class ChineseEditDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "保持.txt").write_bytes(b"public test sentinel")
        self.window = WorkbenchWindow(self.workspace)
        self.c = self.window.commands
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def action(self, caption):
        return next(action for action in self.window.actions() if action.text() == caption)

    def open(self):
        self.action(MENU_TITLE).trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), DIALOG_TITLE)
        panel = next(child for child in dialog.children() if child.objectName() == "chineseTaskPanel")
        return dialog, panel

    def fixture(self):
        c = self.c
        c.create_layer("同形线", **c.guard())
        c.create_layer("远区轮廓", **c.guard())
        c.create_layer("冻结层", **c.guard())
        a, b = [c.create_line((-4.25, 9.125), (16.75, 2.5), layer="同形线", **c.guard())["entity_id"] for _ in range(2)]
        x, y = 641_000.25, -488_000.5
        arc = c.create_arc((x-3, y+5), (x+1, y+9), (x+5, y+5), layer="远区轮廓", **c.guard())["entity_id"]
        ice = c.create_circle((x+9.25, y+7), 1.25, layer="冻结层", **c.guard())["entity_id"]
        c.update_layer("冻结层", frozen=True, **c.guard())
        c.set_contour_roles([{"entity_id": arc, "role": "on_line"}], **c.guard())
        op = attach_existing(c, [b], SPEC | {"work_origin_mm": [-10., -2.]}, request_id="desktop-near")
        far = attach_existing(c, [arc], SPEC | {"work_origin_mm": [x-5., y+1.]}, request_id="desktop-far")
        c.select_entities([arc])
        return a, b, arc, ice, op, far

    def state(self):
        d = self.c.document
        return (self.c.get_document(), d.drawing, tuple(d._history), d._index, d.selection, d.selection_epoch,
                {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def mcp(self, name, args):
        c = self.c
        def request(ws, name, arguments):
            refresher = c.on_change
            c.on_change = None  # Never drive Qt from the local tool's worker thread.
            try:
                return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                                   json.dumps({"tool": name, "arguments": arguments}).encode())
            finally:
                c.on_change = refresher
        async def query():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                return (await make_server(self.workspace).call_tool(name, args)).structured_content
        return asyncio.run(query())

    def load(self, panel, task, *, choose=None):
        panel.task.setPlainText(task)
        panel.resolve_button.click()
        if choose is not None:
            for index in range(panel.candidates.rowCount()):
                box = panel.candidates.cellWidget(index, 0)
                if box is not None and box.property("entity_id") == choose:
                    box.click()
        panel.preview_button.click()
        return panel.preview

    def test_real_action_same_mcp_candidates_preview_and_once_native_edit_adopts_own_revision(self):
        a, b, arc, ice, op, far = self.fixture()
        c = self.c
        before = self.state()
        text = f"把图层「同形线」的直线平移X.125毫米，Y-.375毫米；{role(arc, '外框')}"
        dialog, panel = self.open()
        self.assertFalse(dialog.isModal())
        self.assertEqual(panel.task.toPlainText(), "")
        self.assertFalse(panel.resolve_button.isEnabled())
        self.assertFalse(panel.preview_button.isEnabled())
        self.assertFalse(panel.confirm_button.isEnabled())
        self.assertIsNone(panel.result)
        mcp_resolution = self.mcp("resolve_chinese_edit_task", dict(task=text, **c.guard()))["result"]
        panel.task.setPlainText(text)
        panel.resolve_button.click()
        self.assertEqual(panel.resolution, mcp_resolution)
        self.assertEqual(panel.candidates.rowCount(), 3)
        self.assertEqual([panel.candidates.item(i, 2).text() for i in range(3)], [a, b, arc])
        candidate = panel.candidates.cellWidget(1, 0)
        self.assertFalse(panel.candidates.cellWidget(0, 0).isChecked())
        self.assertFalse(candidate.isChecked())
        self.assertIsNone(panel.candidates.cellWidget(2, 0))
        self.assertIn("需明确选择", panel.candidates.item(1, 1).text())
        self.assertFalse(panel.preview_button.isEnabled())
        panel.preview_button.clicked.emit()
        self.assertIsNone(panel.preview)
        self.assertEqual(self.state(), before)
        QTest.mouseClick(candidate, Qt.MouseButton.LeftButton, pos=QPoint(8, candidate.height()//2))
        self.assertTrue(panel.preview_button.isEnabled())
        args = dict(task=text, **c.guard(), expected_selection_epoch=panel.resolution["selection_epoch"],
                    resolution_hash=panel.resolution["resolution_hash"], choices=[{"clause_index": 0, "entity_id": b}])
        mcp_preview = self.mcp("preview_chinese_edit_task", args)["result"]
        panel.preview_button.click()
        written_preview = panel.preview
        self.assertEqual({k: v for k, v in mcp_preview.items() if k != "task_preview_id"},
                         {k: v for k, v in written_preview.items() if k != "task_preview_id"})
        self.assertEqual(panel.edit_review.snapshot, written_preview["edit_preview"])
        view = panel.edit_review.details.toPlainText()
        for piece in ("步骤 1", "步骤 2", b, arc, op, far, "OPERATION_GEOMETRY_CHANGED", "OPERATION_DEPENDENCIES_CHANGED", "拟改几何"):
            self.assertIn(piece, view)
        self.assertEqual(self.state(), before)
        with patch.object(c, "confirm_chinese_edit_task", wraps=c.confirm_chinese_edit_task) as do, patch.object(
                c.document, "edit", wraps=c.document.edit) as native:
            QTest.mouseClick(panel.confirm_button, Qt.MouseButton.LeftButton)
            panel.confirm_button.clicked.emit()
            do.assert_called_once_with(**confirmed(written_preview))
            native.assert_called_once()
        self.assertIs(self.window._operation_form, dialog)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self.window._operation_context, self.window._context_stamp())
        self.assertEqual(c.document.revision, before[0]["revision"]+1)
        self.assertEqual(self.state()[4:], before[4:])
        self.assertEqual(panel.result["readback_status"], "current")
        self.assertIn(f"定稿版本 {c.document.revision}", panel.result_text.toPlainText())
        self.assertIn(op, panel.result_text.toPlainText())
        self.assertIn(far, panel.result_text.toPlainText())
        self.assertNotIn(a, panel.result_text.toPlainText())
        self.assertTrue(panel.read_button.isEnabled())
        self.assertIsNone(panel.preview)
        checked = self.mcp("read_chinese_edit_result", receipt(panel.result))["result"]
        self.assertEqual(checked, panel.result)
        with patch.object(c, "read_chinese_edit_result", wraps=c.read_chinese_edit_result) as read:
            panel.read_button.click()
            read.assert_called_once_with(**receipt(checked))
        final = c.document.drawing
        self.action("撤销").trigger()
        self.assertIs(c.document.drawing, before[1])
        self.action("重做").trigger()
        self.assertIs(c.document.drawing, final)
        self.assertEqual(self.state()[4:], before[4:])

    def test_missing_hidden_late_precision_failure_and_text_or_choice_ABA_never_write(self):
        a, b, arc, ice, *_ = self.fixture()
        dialog, panel = self.open()
        before = self.state()
        text = f"把图层「同形线」的直线平移X0.125毫米，Y0毫米；{moving(ice)}"
        self.assertIsNone(self.load(panel, text))
        self.assertEqual(panel.resolution["status"], "blocked")
        self.assertIn("隐藏或冻结", panel.candidates.item(2, 1).text())
        self.assertFalse(panel.confirm_button.isEnabled())
        self.assertIsNone(self.load(panel, moving(a)+"；"+moving(arc, "0.000000000001", "0")))
        self.assertIn("UNREPRESENTABLE_EDIT", panel.error.text())
        self.assertIn("步骤 2", panel.error.text())
        self.assertEqual(self.state(), before)
        task = "把图层「同形线」的直线平移X0.125毫米，Y0毫米"
        first = self.load(panel, task, choose=a)
        self.assertIsNotNone(first)
        old_button = panel.candidates.cellWidget(0, 0)
        panel.candidates.cellWidget(1, 0).click()
        self.assertIsNone(panel.preview)
        self.assertFalse(self.c._chinese_edit_task_preview_is_current(first["task_preview_id"], first["task_hash"]))
        panel.candidates.cellWidget(0, 0).click()
        self.assertIsNone(panel.preview)
        panel.preview_button.click()
        second = panel.preview
        self.assertEqual(second["task_hash"], first["task_hash"])
        self.assertNotEqual(second["task_preview_id"], first["task_preview_id"])
        panel.task.setPlainText(moving(a))
        panel.task.setPlainText(task)
        old_button.toggled.emit(True)
        panel.preview_button.clicked.emit()
        panel.confirm_button.clicked.emit()
        self.assertIsNone(panel.resolution)
        self.assertIsNone(panel.preview)
        self.assertEqual(panel.candidates.rowCount(), 0)
        self.assertEqual(self.state(), before)

    def test_other_S30_same_hash_and_S29_newer_ticket_are_never_withdrawn_by_old_window(self):
        a, b, arc, *_ = self.fixture()
        c = self.c
        before = self.state()
        dialog, panel = self.open()
        old = self.load(panel, moving(a))
        resolution = panel.resolution
        next_preview = self.mcp("preview_chinese_edit_task", dict(task=resolution["task"], **c.guard(),
                    expected_selection_epoch=resolution["selection_epoch"], resolution_hash=resolution["resolution_hash"], choices=[]))["result"]
        self.assertEqual(next_preview["task_hash"], old["task_hash"])
        self.assertNotEqual(next_preview["task_preview_id"], old["task_preview_id"])
        QTest.qWait(panel._watch.interval()+150)
        self.assertIsNone(panel.preview)
        self.assertIn("被替换", panel.error.text())
        panel.confirm_button.clicked.emit()
        dialog.close()
        self.assertTrue(c._chinese_edit_task_preview_is_current(next_preview["task_preview_id"], next_preview["task_hash"]))
        self.assertEqual(self.state(), before)
        actual = c.confirm_chinese_edit_task(**confirmed(next_preview))
        self.assertEqual(actual["affected_entity_ids"], [a])
        dialog, panel = self.open()
        self.load(panel, moving(b))
        external = c.preview_edit_transaction([{"operation": "move_entities", "entity_ids": [b], "delta_mm": [.5, 0]}], **c.guard())
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertTrue(c._edit_transaction_preview_is_current(external["preview_id"], external["plan_hash"],
                        external["document_id"], external["revision"], external["selection_epoch"]))

    def test_stale_selection_ABA_minimize_and_hidden_reentrant_commit_revoke_only_own(self):
        a, b, arc, *_ = self.fixture()
        c = self.c
        before = self.state()
        dialog, panel = self.open()
        for hide, restore in ((dialog.hide, dialog.show), (dialog.showMinimized, dialog.showNormal),
                              (self.window.hide, self.window.show), (self.window.showMinimized, self.window.showNormal)):
            if not dialog.isVisible():
                dialog.show()
            p = self.load(panel, moving(a))
            self.assertIsNotNone(p)
            hide()
            self.app.processEvents()
            self.assertIsNone(panel.preview)
            self.assertFalse(c._chinese_edit_task_preview_is_current(p["task_preview_id"], p["task_hash"]))
            panel.confirm_button.clicked.emit()
            restore()
            self.app.processEvents()
            self.assertIsNone(panel.preview)
        original = c._build_edit_transaction
        p = self.load(panel, moving(a))
        def hide_inside_staging(*args, **kwargs):
            reply = original(*args, **kwargs)
            dialog.hide()
            return reply
        with patch.object(c, "_build_edit_transaction", side_effect=hide_inside_staging):
            panel.confirm_button.click()
        self.assertEqual(self.state(), before)
        self.assertIsNone(panel.result)
        self.assertFalse(c._chinese_edit_task_preview_is_current(p["task_preview_id"], p["task_hash"]))
        dialog.show()
        self.load(panel, moving(a))
        c.select_entities([b])
        c.select_entities([arc])
        self.assertIsNone(panel.preview)
        self.assertFalse(panel.resolve_button.isEnabled())
        panel.confirm_button.clicked.emit()
        self.assertEqual(self.state()[:5], before[:5])
        self.assertEqual(self.state()[-1], before[-1])

    def test_after_true_commit_late_observer_never_rebinds_wrong_revision_but_retains_history(self):
        a, b, arc, *_ = self.fixture()
        c = self.c
        dialog, panel = self.open()
        before = self.state()
        p = self.load(panel, moving(a))
        native_refresh = c.on_change
        def observer():
            native_refresh()
            c.on_change = native_refresh
            c.move_entities([b], [.25, 0.], **c.guard())
        c.on_change = observer
        panel.confirm_button.click()
        self.assertEqual(c.document.revision, p["revision"]+2)
        self.assertEqual(panel.result["status"], "applied")
        self.assertEqual(panel.result["revision"], p["revision"]+1)
        self.assertEqual(panel.result["readback_status"], "unavailable")
        self.assertIsNone(self.window._operation_context)
        self.assertIn("历史提交状态", panel.result_text.toPlainText())
        self.assertIn("STALE_DOCUMENT", panel.result_text.toPlainText())
        self.assertFalse(panel.read_button.isEnabled())
        self.assertFalse(panel.confirm_button.isEnabled())
        self.assertEqual(c.get_entity(c.document.id, a)["start"], [-4.125, 8.75])
        self.assertEqual(c.get_entity(c.document.id, b)["start"], [-4., 9.125])
        self.assertEqual(self.state()[4:], before[4:])

    def test_noop_result_survives_hide_and_workbench_refuses_reuse_after_foreign_result(self):
        a, b, arc, *_ = self.fixture()
        c = self.c
        dialog, panel = self.open()
        before = self.state()
        self.load(panel, moving(a, "0", "0"))
        panel.confirm_button.click()
        no_change = panel.result
        self.assertEqual(no_change["status"], "no_change")
        self.assertEqual(self.state(), before)
        dialog.hide()
        self.app.processEvents()
        self.assertEqual(panel.result, no_change)
        remote = self.mcp("resolve_chinese_edit_task", dict(task=moving(b, "0", "0"), **c.guard()))["result"]
        second = self.mcp("preview_chinese_edit_task", dict(task=remote["task"], resolution_hash=remote["resolution_hash"],
                    expected_selection_epoch=remote["selection_epoch"], choices=[], **c.guard()))["result"]
        actual = self.mcp("confirm_chinese_edit_task", confirmed(second))["result"]
        self.assertEqual(actual["revision"], no_change["revision"])
        self.assertNotEqual(actual["result_id"], no_change["result_id"])
        dialog.show()
        QTest.qWait(30)
        self.assertEqual(panel.result, no_change)
        self.assertIn("历史提交状态", panel.result_text.toPlainText())
        self.assertFalse(panel.read_button.isEnabled())
        self.assertFalse(panel.confirm_button.isEnabled())
        self.assertEqual(self.state(), before)
