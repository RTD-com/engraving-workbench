"""Synthetic desktop-to-Commands/registered-MCP checkpoints for S30 blank creation."""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest

from engraving import drawing_batch
from engraving.chinese_drawing_panel import DIALOG_TITLE, MENU_TITLE, ChineseDrawingPanel
from engraving.chinese_edit_panel import MENU_TITLE as EDIT
from engraving.document import WorkbenchError
import test_s05_drawing_batch as batch
import test_s30_chinese_edit_desktop as desktop
from test_s30_chinese_drawing_task import circle, line


class ChineseDrawingDesktopTests(unittest.TestCase):
    setUpClass = classmethod(desktop.ChineseEditDesktopTests.setUpClass.__func__)
    setUp = desktop.ChineseEditDesktopTests.setUp
    dispose = desktop.ChineseEditDesktopTests.dispose
    action = desktop.ChineseEditDesktopTests.action
    state = desktop.ChineseEditDesktopTests.state
    mcp = desktop.ChineseEditDesktopTests.mcp

    def open(self):
        self.action(MENU_TITLE).trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), DIALOG_TITLE)
        self.assertFalse(dialog.isModal())
        return dialog, dialog.findChild(ChineseDrawingPanel)

    def stage(self, panel, text):
        panel.task.setPlainText(text)
        panel.preview_button.click()
        return panel.preview

    def unavailable(self, preview):
        with self.assertRaises(WorkbenchError):
            self.c.confirm_chinese_drawing_task(**batch.confirm_input(preview))

    def test_actual_menu_review_explicit_one_commit_and_registered_mcp_readback(self):
        c = self.c
        c.create_layer("内孔", **c.guard())
        start, end = [-453120.875, 312000.125], [-453110.75, 312004.5]
        text = "；".join([line(start, end), circle((1.125, 2.25), .625, "内孔")])
        before = self.state()
        dialog, ui = self.open()
        self.assertEqual(ui.task.toPlainText(), "")
        self.assertFalse(ui.confirm_button.isEnabled())
        self.assertFalse(ui.confirm_button.autoDefault())
        self.assertFalse(ui.read_button.isEnabled())
        external = self.mcp("preview_chinese_drawing_task", dict(task=text, **c.guard()))["result"]
        p = self.stage(ui, text)
        self.assertTrue(ui.confirm_button.isEnabled())
        self.assertEqual(self.state(), before)
        self.assertEqual([{k: v for k, v in e.items() if k != "id"} for e in p["entities"]],
                         [{k: v for k, v in e.items() if k != "id"} for e in external["entities"]])
        shown = ui.details.toPlainText()
        for v in (text, "待建图元 2", p["document_id"], "版本", "选区代数", "毫米", *map(str, start + end),
                  "内孔", "0.625", "外框", *[e["id"] for e in p["entities"]]):
            self.assertIn(v, shown)
        self.unavailable(external)
        with patch.object(c, "confirm_chinese_drawing_task", wraps=c.confirm_chinese_drawing_task) as apply, \
             patch.object(c, "read_chinese_drawing_result", wraps=c.read_chinese_drawing_result) as read, \
             patch.object(c.document, "edit", wraps=c.document.edit) as edit:
            QTest.mouseClick(ui.confirm_button, Qt.MouseButton.LeftButton)
            ui.confirm_button.clicked.emit()
            apply.assert_called_once_with(**batch.confirm_input(p))
            read.assert_called_once_with(**batch.read_input(ui.result))
            edit.assert_called_once()
            ui.read_button.click()
            self.assertEqual(read.call_count, 2)
        self.assertIs(self.window._operation_form, dialog)
        r = ui.result
        self.assertIn("实际图元 2", ui.details.toPlainText())
        self.assertEqual(self.mcp("read_chinese_drawing_result", batch.read_input(r))["result"], r)
        self.assertEqual(r["entities"], p["entities"])
        ids = [e["id"] for e in r["entities"]]
        self.assertEqual([e.id for e in c.document.drawing.entities], ids)
        self.assertEqual(self.state()[-1], before[-1])  # Sentinel unchanged; no new file.
        self.assertEqual(c.document.selection, ())
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing.entities, ())
        self.assertIsNone(ui.result)
        self.assertFalse(ui.read_button.isEnabled())
        c.redo(**c.guard())
        self.assertEqual([e.id for e in c.document.drawing.entities], ids)

    def test_all_or_none_no_existing_edits_implicit_layers_or_fallback(self):
        c = self.c
        c.create_layer("锁定", **c.guard())
        c.update_layer("锁定", locked=True, **c.guard())
        _, ui = self.open()
        text = line((0, 0), (4.125, 2))
        before = self.state()
        for bad, code in (("随便画一个圈", "INVALID_CHINESE_DRAWING_TASK"),
                          (text + "；" + circle((2, 4), 1, "锁定"), "LAYER_NOT_EDITABLE"),
                          (text + "；" + circle((2, 4), 1, "缺图层"), "UNKNOWN_LAYER"),
                          (text + "；把对象「某某」平移X1毫米，Y0毫米", "INVALID_CHINESE_DRAWING_TASK"),
                          ("；".join([text] * 13), "INVALID_CHINESE_DRAWING_TASK")):
            self.assertIsNone(self.stage(ui, bad))
            self.assertIn(code, ui.error.text())
            self.assertFalse(ui.confirm_button.isEnabled())
            self.assertEqual(self.state(), before)
        c.create_circle((2, 2), 1, **c.guard())
        _, ui = self.open()
        before = self.state()
        self.assertIsNone(self.stage(ui, text))
        self.assertIn("CHINESE_DRAWING_NEEDS_BLANK_DOCUMENT", ui.error.text())
        self.assertEqual(self.state(), before)
        self.action(EDIT).trigger()
        self.assertNotEqual(self.window._operation_form.windowTitle(), DIALOG_TITLE)

    def test_cancel_input_hidden_close_reopen_and_cross_caller_tickets(self):
        c = self.c
        text = circle((1, 2), .75)
        dialog, ui = self.open()
        for action in ("edit", "decline", "hide", "minimize"):
            p = self.stage(ui, text)
            self.assertIsNotNone(p)
            if action == "edit":
                ui.task.setPlainText(text + "。")
                ui.task.setPlainText(text)  # text ABA must not resurrect p
            elif action == "decline":
                ui.revoke_button.click()
            elif action == "hide":
                dialog.hide()
                dialog.show()
            else:
                self.window.showMinimized()
                self.app.processEvents()
                self.window.showNormal()
            self.app.processEvents()
            self.assertIsNone(ui.preview)
            self.assertFalse(ui.confirm_button.isEnabled())
            self.unavailable(p)
        p = self.stage(ui, text)
        self.assertIsNotNone(p)
        other = c.preview_chinese_drawing_task(text + "。", **c.guard())
        # Refreshing controls must not push the pending poll back every time.
        self.assertTrue(ui.timer.isActive())
        pending = ui.timer.timerId()
        ui.update_controls()
        self.assertEqual(ui.timer.timerId(), pending)
        self.assertTrue(QSignalSpy(ui.timer.timeout).wait(3000))
        self.assertIsNone(ui.preview)
        self.assertFalse(ui.confirm_button.isEnabled())
        self.unavailable(p)
        dialog.reject()
        self.app.processEvents()
        self.assertTrue(c._chinese_drawing_preview_current(other))
        _, ui = self.open()
        self.assertEqual(ui.task.toPlainText(), "")
        self.assertFalse(ui.confirm_button.isEnabled())
        self.assertEqual(c.confirm_chinese_drawing_task(**batch.confirm_input(other))["entity_count"], 1)

    def test_undo_aba_and_document_context_do_not_silently_rebind(self):
        c = self.c
        dialog, ui = self.open()
        text = circle((3, 2), 1.125)
        p = self.stage(ui, text)
        c.create_line((0, 0), (3, 1), **c.guard())
        c.undo(**c.guard())
        self.assertFalse(c.document.drawing.entities)
        self.assertIsNone(ui.preview)
        self.unavailable(p)
        self.assertFalse(ui.preview_button.isEnabled())
        self.assertIn("工程", ui.error.text())
        dialog.reject()
        dialog, ui = self.open()
        p = self.stage(ui, text)
        path = self.workspace / "重开的空图.cad.json"
        c.save_project_as(path, **c.guard())
        c.open_project(path, **c.guard())
        self.assertIsNone(ui.preview)
        self.unavailable(p)
        self.assertEqual(c.document.drawing.entities, ())

    def test_reentrant_hide_during_final_check_vetoes_commit_and_preserves_newer_ticket(self):
        text = circle((-4, 5), 1.25)
        for replace in (False, True):
            dialog, ui = self.open()
            p = self.stage(ui, text)
            before = self.state()
            real = self.c._target_layer
            newer = []
            def retire_or_replace(*args):
                if not newer:
                    newer.append(None)  # guard the nested command
                    if replace:
                        newer[0] = self.c.preview_chinese_drawing_task(text + "。", **self.c.guard())
                    dialog.hide()
                return real(*args)
            with patch.object(self.c, "_target_layer", side_effect=retire_or_replace):
                ui.confirm_button.click()
            self.assertEqual(self.state(), before)
            self.assertIsNone(ui.result)
            self.unavailable(p)
            if replace:
                self.assertTrue(self.c._chinese_drawing_preview_current(newer[0]))
            dialog.reject()

    def test_unreviewed_text_tampering_and_unavailable_current_result(self):
        c = self.c
        _, ui = self.open()
        text = circle((7, 3), .5)
        p = self.stage(ui, text)
        ui.details.setPlainText("不是刚才的审阅")
        ui.confirm_button.click()
        self.assertIsNone(ui.preview)
        self.assertFalse(c.document.drawing.entities)
        self.unavailable(p)
        p = self.stage(ui, text)
        with patch.object(c, "read_chinese_drawing_result", side_effect=WorkbenchError("TEST_NO_READ", "没有当前定稿")):
            ui.confirm_button.click()
        self.assertIsNone(ui.result)
        self.assertNotIn("实际图元", ui.details.toPlainText())
        self.assertIn("已提交，但当前无法复核", ui.error.text())
        self.assertFalse(ui.confirm_button.isEnabled())
        self.assertEqual(len(c.document.drawing.entities), 1)
        self.unavailable(p)

    def test_expiration_and_selection_only_change_after_current_read(self):
        c = self.c
        _, ui = self.open()
        text = circle((.875, .625), .125)
        p = self.stage(ui, text)
        with patch.object(drawing_batch, "monotonic", return_value=10**20):
            ui.poll()
            ui.confirm_button.clicked.emit()
        self.assertIsNone(ui.preview)
        self.assertFalse(c.document.drawing.entities)
        self.unavailable(p)
        self.stage(ui, text)
        ui.confirm_button.click()
        r = ui.result
        revision = c.document.revision
        c.select_entities([r["entities"][0]["id"]])
        c.select_entities([])
        self.assertEqual(c.document.revision, revision)
        self.assertIsNone(ui.result)
        self.assertFalse(ui.read_button.isEnabled())
        self.assertEqual(ui.details.toPlainText(), "")
        with self.assertRaises(WorkbenchError):
            c.read_chinese_drawing_result(**batch.read_input(r))


    def test_returning_preview_with_mismatched_geometry_or_withdrawn_window_is_not_displayed(self):
        text = line((-3.5, 2), (11, 7))
        for mode in ("geometry", "hide"):
            dialog, ui = self.open()
            raw = self.c.preview_chinese_drawing_task
            ticket = {}

            def interrupted(*args, **kwargs):
                answer = raw(*args, **kwargs)
                ticket.update(answer)
                if mode == "geometry":
                    answer["entities"][0]["end"][0] += 9
                else:
                    dialog.hide()
                return answer

            with patch.object(self.c, "preview_chinese_drawing_task", side_effect=interrupted):
                self.assertIsNone(self.stage(ui, text))
            self.assertFalse(ui.confirm_button.isEnabled())
            self.assertEqual(ui.details.toPlainText(), "")
            self.unavailable(ticket)
            self.assertEqual(self.c.document.drawing.entities, ())
            dialog.reject()
