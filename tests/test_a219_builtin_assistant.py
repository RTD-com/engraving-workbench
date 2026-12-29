"""Synthetic mouse paths from the built-in dock. No provider, credentials, IPC listener or device."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest import TestCase
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDockWidget, QLineEdit, QPlainTextEdit, QPushButton

from engraving.chinese_edit_panel import ChineseTaskPanel
from engraving.chinese_edit_task import MAX_CLAUSES, parse
from engraving.commands import PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_model_suggestion import ENDPOINT, MODEL, TOKEN, completion
import test_s30_chinese_edit_desktop as native
from test_s30_chinese_edit_task import moving, receipt


class BuiltinAssistantTests(TestCase):
    # The same registered MCP declaration/dispatcher as in the original S30 tests.
    # Its wire adapter is in-process; this is NOT a live Codex or stdio test.
    mcp = native.ChineseEditDesktopTests.mcp

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.prefs = self.workspace / "preferences.json"
        self.transport = Mock(name="offline provider double", return_value=completion({"task": None}))
        self.window = WorkbenchWindow(self.workspace, model_suggestion_transport=self.transport,
                                      layout_path=self.prefs)
        self.c = self.window.commands
        self.doc = self.c.document
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def dispose(self):
        if self.window._operation_form is not None:
            self.window._operation_form.reject()
        self.window.hide()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def line(self, y):
        return self.c.create_line((2., y), (12., y), **self.c.guard())["entity_id"]

    def unchanged(self):
        d = self.doc
        return (d.drawing, d.revision, tuple(d._history), d._index, d.selection, d.selection_epoch)

    def click(self, widget):
        self.assertIsNotNone(widget)
        self.assertTrue(widget.isVisible(), widget.objectName())
        self.assertTrue(widget.isEnabled(), widget.objectName())
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=widget.rect().center())
        self.app.processEvents()

    def menu(self, key):
        bar = self.window.menuBar()
        top, action = next((top, action) for top in bar.actions() if top.menu() is not None
                           for action in top.menu().actions() if action.property("catalogEntryId") == key)
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(top).center())
        self.app.processEvents()
        menu = top.menu()
        self.assertTrue(menu.isVisible())
        self.assertTrue(action.isEnabled())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()

    def toggle(self):
        self.menu("view.builtin_assistant")
        self.dock = self.window.findChild(QDockWidget, "a219AssistantDock")
        self.assertIsNotNone(self.dock)

    def control(self, suffix, cls=QPushButton):
        widget = self.dock.findChild(cls, "a219Assistant" + suffix)
        self.assertIsNotNone(widget, suffix)
        return widget

    def wizard(self):
        form = self.window._operation_form
        self.assertIsNotNone(form)
        self.assertTrue(form.isVisible())
        panel = form.findChild(ChineseTaskPanel, "chineseTaskPanel")
        self.assertIsNotNone(panel)
        return panel

    def model_page(self):
        self.click(self.control("Model"))
        panel = self.wizard()
        self.assertIs(panel.tabs.currentWidget(), panel.suggestion)
        return panel, panel.suggestion

    def model_inputs(self, page, target):
        prompt = f"只移动对象「{target}」：X 0.125 毫米、Y -0.375 毫米。"
        page.endpoint.setText(ENDPOINT)
        page.model.setText(MODEL)
        page.prompt.setPlainText(prompt)
        page.token.setText(TOKEN)
        return prompt

    def wait_for(self, condition):
        deadline = monotonic() + 3
        while not condition() and monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(condition())

    def test_retractable_mouse_menu_and_native_selection_are_offline_and_passive(self):
        a = self.line(3)
        self.line(17)
        self.c.select_entities([])
        dock = self.window.findChild(QDockWidget, "a219AssistantDock")
        self.assertTrue(dock is None or not dock.isVisible())
        self.toggle()
        self.assertTrue(self.dock.isVisible())
        view = self.window.canvas
        view.fit_all()
        # Mouse on the isolated horizontal segment (drawing +Y maps to scene -Y).
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.mapFromScene(QPointF(7., -3.)))
        self.app.processEvents()
        self.assertEqual(self.doc.selection, (a,))
        before = self.unchanged()
        self.click(self.control("Refresh"))
        self.assertIn(a, self.control("Snapshot", QPlainTextEdit).toPlainText())
        self.control("DX", QLineEdit).setText("5")
        self.toggle()
        self.assertFalse(self.dock.isVisible())
        self.toggle()
        self.assertTrue(self.dock.isVisible())
        self.assertEqual(self.control("DX", QLineEdit).text(), "")
        self.assertEqual(self.unchanged(), before)
        self.assertIsNone(self.window._operation_form)
        self.transport.assert_not_called()

    def test_local_move_drafts_ordered_ids_then_original_s29_commit_readback_and_undo(self):
        a, b = self.line(3), self.line(17)
        self.c.select_entities([b, a])
        before = self.unchanged()
        steps = self.doc.history_status["undo_steps"]
        self.toggle()
        self.click(self.control("Refresh"))
        snapshot = self.control("Snapshot", QPlainTextEdit).toPlainText()
        self.assertLess(snapshot.index(b), snapshot.index(a))
        self.control("DX", QLineEdit).setText("2.5")
        self.control("DY", QLineEdit).setText("0")
        self.click(self.control("Move"))
        panel = self.wizard()
        self.assertIs(panel.tabs.currentWidget(), panel.edit_page)
        clauses = parse(panel.task.toPlainText())
        self.assertEqual([c.query()["entity_id"] for c in clauses], [b, a])
        self.assertEqual([c.argument for c in clauses], [(2.5, 0.), (2.5, 0.)])
        self.assertIsNone(panel.resolution)
        self.assertIsNone(panel.preview)
        self.assertFalse(panel.confirm_button.isEnabled())
        self.click(panel.resolve_button)
        with patch.object(self.c, "preview_edit_transaction", wraps=self.c.preview_edit_transaction) as shared:
            self.click(panel.preview_button)
            shared.assert_called_once()
        self.assertEqual(self.unchanged(), before)
        self.click(panel.confirm_button)
        self.assertEqual(self.doc.history_status["undo_steps"], steps + 1)
        self.assertEqual(self.doc.revision, before[1] + 1)
        self.assertEqual(self.doc.selection, (b, a))
        for key, y in ((a, 3), (b, 17)):
            self.assertEqual(self.c.get_entity(self.doc.id, key)["start"], [4.5, y])
        self.click(panel.read_button)
        self.assertEqual(panel.result["readback_status"], "current")
        self.assertEqual(self.mcp("read_chinese_edit_result", receipt(panel.result))["result"], panel.result)
        self.menu("history.undo")
        self.assertIs(self.doc.drawing, before[0])
        self.transport.assert_not_called()

    def test_local_role_drafts_complete_ordered_selection_then_separate_commit_and_undo(self):
        a, b = [self.c.create_circle((x, 7.), 3., **self.c.guard())["entity_id"] for x in (2., 15.)]
        self.c.select_entities([b, a])
        before = self.unchanged()
        steps = self.doc.history_status["undo_steps"]
        self.toggle()
        self.click(self.control("Refresh"))
        combo, button = self.control("Role", QComboBox), self.control("RoleDraft")
        self.assertIsNone(combo.currentData())
        self.assertFalse(button.isEnabled())
        combo.setCurrentIndex(combo.findData("region"))
        self.assertTrue(button.isEnabled())
        self.click(button)
        panel = self.wizard()
        self.assertIs(panel.tabs.currentWidget(), panel.edit_page)
        clauses = parse(panel.task.toPlainText())
        self.assertEqual([clause.query()["entity_id"] for clause in clauses], [b, a])
        self.assertEqual([(clause.operation, clause.argument) for clause in clauses],
                         [("set_contour_roles", "region")] * 2)
        self.assertIsNone(panel.resolution)
        self.assertIsNone(panel.preview)
        self.assertFalse(panel.confirm_button.isEnabled())
        self.assertEqual(self.unchanged(), before)
        self.click(panel.resolve_button)
        self.click(panel.preview_button)
        self.assertEqual(self.unchanged(), before)
        self.click(panel.confirm_button)
        self.assertEqual(self.doc.revision, before[1] + 1)
        self.assertEqual(self.doc.history_status["undo_steps"], steps + 1)
        self.assertEqual(self.doc.drawing.entities, before[0].entities)
        self.assertEqual(dict(self.doc.drawing.contour_roles), {a: "region", b: "region"})
        self.assertEqual(self.doc.selection, (b, a))
        self.click(panel.read_button)
        self.assertEqual(panel.result["readback_status"], "current")
        self.menu("history.undo")
        self.assertIs(self.doc.drawing, before[0])
        self.transport.assert_not_called()

    def test_default_role_is_not_clear_and_explicit_clear_requires_confirmation(self):
        a, b, unrelated = self.line(3), self.line(17), self.line(29)
        self.c.set_contour_roles([{"entity_id": key, "role": "on_line"}
                                  for key in (a, b, unrelated)], **self.c.guard())
        self.c.select_entities([b, a])
        before = self.unchanged()
        self.toggle()
        self.click(self.control("Refresh"))
        combo, button = self.control("Role", QComboBox), self.control("RoleDraft")
        self.assertFalse(button.isEnabled())
        button.clicked.emit()  # Even a queued stale signal cannot clear existing roles.
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(self.unchanged(), before)
        clear = combo.findData("clear")
        self.assertGreaterEqual(clear, 0)
        combo.setCurrentIndex(clear)
        self.toggle()
        self.toggle()
        self.click(self.control("Refresh"))
        self.assertIsNone(combo.currentData())
        self.assertFalse(button.isEnabled())
        combo.setCurrentIndex(clear)
        self.click(button)
        panel = self.wizard()
        clauses = parse(panel.task.toPlainText())
        self.assertEqual([clause.query()["entity_id"] for clause in clauses], [b, a])
        self.assertEqual([(clause.operation, clause.argument) for clause in clauses],
                         [("set_contour_roles", None)] * 2)
        self.assertIsNone(panel.preview)
        self.assertEqual(self.unchanged(), before)
        self.click(panel.resolve_button)
        self.click(panel.preview_button)
        self.assertEqual(self.unchanged(), before)
        self.click(panel.confirm_button)
        self.assertEqual(dict(self.doc.drawing.contour_roles), {unrelated: "on_line"})
        self.assertEqual(self.doc.drawing.entities, before[0].entities)
        self.assertEqual(self.doc.revision, before[1] + 1)
        self.menu("history.undo")
        self.assertIs(self.doc.drawing, before[0])
        self.transport.assert_not_called()

    def test_model_send_only_exact_manually_reviewed_bytes_and_separate_edit_approval(self):
        target, selected = self.line(3), self.line(17)
        self.c.select_entities([selected])
        before = self.unchanged()
        self.toggle()
        self.click(self.control("Refresh"))
        panel, page = self.model_page()
        self.assertEqual((page.endpoint.text(), page.model.text(), page.token.text(), page.prompt.toPlainText()),
                         ("", "", "", ""))
        self.assertEqual(page.token.echoMode(), QLineEdit.EchoMode.Password)
        prompt = self.model_inputs(page, target)
        self.click(page.prepare_button)
        body = page.body.toPlainText()
        self.assertEqual(body, page.review["body_utf8"])
        self.assertIn(ENDPOINT, page.destination.text())
        self.assertEqual(json.loads(body)["messages"][-1], {"role": "user", "content": prompt})
        for excluded in (selected, self.doc.id, self.workspace.name, TOKEN):
            self.assertNotIn(excluded, body)
        QTest.keyClick(page.token, Qt.Key.Key_Return)
        self.transport.assert_not_called()
        desired = moving(target, ".125", "-.375")
        self.transport.return_value = completion({"task": desired})
        self.click(page.send_button)
        self.wait_for(lambda: page.response is not None)
        page.send_button.clicked.emit()  # stale signal is not a fresh consent
        self.transport.assert_called_once()
        outbound, headers, _ = self.transport.call_args.args
        self.assertEqual(outbound.body, body.encode("utf-8"))
        self.assertEqual(headers, {"Authorization": "Bearer " + TOKEN})
        self.assertEqual(page.token.text(), "")
        self.click(page.adopt_button)
        self.assertIs(panel.tabs.currentWidget(), panel.edit_page)
        self.assertEqual(panel.task.toPlainText(), desired)
        self.assertIsNone(panel.resolution)
        self.assertIsNone(panel.preview)
        self.assertFalse(panel.confirm_button.isEnabled())
        self.click(panel.resolve_button)
        self.click(panel.preview_button)
        self.assertEqual(self.unchanged(), before)
        self.click(panel.confirm_button)
        self.click(panel.read_button)
        self.assertEqual(panel.result["affected_entity_ids"], [target])
        self.assertEqual(self.c.get_entity(self.doc.id, target)["start"], [2.125, 2.625])
        self.assertEqual(self.c.get_entity(self.doc.id, selected)["start"], [2., 17.])
        self.menu("history.undo")
        self.assertIs(self.doc.drawing, before[0])
        self.assertEqual(self.doc.selection, (selected,))
        self.transport.assert_called_once()

    def test_selection_aba_and_over_limit_must_not_prepare_a_partial_move(self):
        ids = [self.line(y) for y in range(MAX_CLAUSES + 1)]
        self.c.select_entities(ids[:1])
        self.toggle()
        self.click(self.control("Refresh"))
        self.control("DX", QLineEdit).setText("3")
        self.control("DY", QLineEdit).setText("0")
        self.assertTrue(self.control("Move").isEnabled())
        old = self.doc.drawing
        self.c.select_entities(ids[1:2])
        self.c.select_entities(ids[:1])
        self.control("Move").clicked.emit()
        self.assertIsNone(self.window._operation_form)
        self.c.select_entities(ids)
        self.click(self.control("Refresh"))
        self.control("DX", QLineEdit).setText("3")
        self.control("DY", QLineEdit).setText("0")
        self.control("Move").clicked.emit()
        self.assertIsNone(self.window._operation_form)
        self.assertIs(self.doc.drawing, old)
        self.assertEqual(self.doc.selection, tuple(ids))
        self.transport.assert_not_called()

    def test_dock_hide_retires_owned_review_but_preserves_unrelated_manual_preview(self):
        target = self.line(3)
        self.toggle()
        _, page = self.model_page()
        self.model_inputs(page, target)
        self.click(page.prepare_button)
        approved = page.review
        before = self.unchanged()
        self.toggle()
        self.assertFalse(self.dock.isVisible())
        self.assertFalse(self.c.model_suggestion_review_is_current(approved["review_id"], approved["review_hash"]))
        self.assertIsNone(self.window._operation_form)
        self.menu("edit.chinese")  # Existing manual window is NOT owned by the dock.
        manual = self.wizard()
        manual.task.setPlainText(moving(target))
        self.click(manual.resolve_button)
        self.click(manual.preview_button)
        ticket = manual.preview
        self.assertIsNotNone(ticket)
        self.toggle()
        self.click(self.control("Model"))
        self.assertIs(self.wizard(), manual)
        self.toggle()
        self.assertIs(self.wizard(), manual)
        self.assertTrue(self.c._chinese_edit_task_preview_is_current(ticket["task_preview_id"], ticket["task_hash"]))
        self.assertTrue(manual.confirm_button.isEnabled())
        self.assertEqual(self.unchanged(), before)
        self.transport.assert_not_called()

    def test_delayed_response_cannot_cross_retract_and_reopen(self):
        key = self.line(3)
        self.toggle()
        _, page = self.model_page()
        self.model_inputs(page, key)
        self.click(page.prepare_button)
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def delayed(*_):
            entered.set()
            release.wait(5)
            return completion({"task": moving(key)})

        self.transport.side_effect = delayed
        before = self.unchanged()
        self.click(page.send_button)
        self.wait_for(entered.is_set)
        exchange = page._exchange
        self.assertIsNotNone(exchange)
        try:
            self.toggle()
            self.toggle()
            self.click(self.control("Edit"))
            fresh = self.wizard()
            fresh.task.setPlainText("手工草稿：不应被迟来的回复覆盖。")
        finally:
            release.set()
        self.wait_for(lambda: exchange.done)
        QTest.qWait(2 * fresh.suggestion._timer.interval())
        self.assertIs(self.wizard(), fresh)
        self.assertEqual(fresh.task.toPlainText(), "手工草稿：不应被迟来的回复覆盖。")
        self.assertIsNone(fresh.suggestion.response)
        self.assertFalse(fresh.confirm_button.isEnabled())
        self.assertEqual(self.unchanged(), before)
        self.transport.assert_called_once()

    def test_active_dock_inputs_and_model_review_never_enter_saved_project_or_layout(self):
        key = self.line(3)
        self.c.select_entities([key])
        self.toggle()
        self.click(self.control("Refresh"))
        self.control("DX", QLineEdit).setText("73.918642")
        _, page = self.model_page()
        # Capture real persisted files while the password field still holds its input.
        draft = self.model_inputs(page, key)
        self.click(page.prepare_button)
        review = page.review
        self.assertIsNotNone(review)
        self.assertEqual(page.token.text(), TOKEN)
        self.assertTrue(self.window.workspace_layout.save())
        project = self.workspace / "synthetic.cad.json"
        self.c.save_project_as(project, **self.c.guard())
        for path in (self.prefs, project):
            # Decode JSON so escaping the draft or encoding Chinese cannot mask a leak.
            contents = json.dumps(json.loads(path.read_text(encoding="utf-8")), ensure_ascii=False)
            for local_input in (TOKEN, ENDPOINT, MODEL, draft, "73.918642", review["review_id"]):
                self.assertNotIn(local_input, contents)
        self.assertEqual(set(self.workspace.iterdir()), {project, self.prefs})
        self.transport.assert_not_called()

    def test_model_and_builtin_controls_are_not_mcp_or_local_dispatch_commands(self):
        tools = {tool.name for tool in asyncio.run(make_server(self.workspace).list_tools())}
        self.assertTrue({"get_document", "preview_chinese_edit_task", "read_chinese_edit_result"} <= tools)
        self.assertFalse(any("model_suggestion" in name or "builtin_assistant" in name
                             for name in tools | set(PUBLIC_TOOLS)))
        for name in ("view.builtin_assistant", "begin_model_suggestion", "send_model_suggestion"):
            with self.assertRaises(WorkbenchError) as denied:
                self.c.call_local(name, {}, self.workspace)
            self.assertEqual(denied.exception.code, "UNKNOWN_TOOL")
        self.transport.assert_not_called()
