"""Actual Qt menu/consent with offline suggestion transport, not a model service."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPlainTextEdit
from shiboken6 import isValid

from engraving.desktop import WorkbenchWindow
from engraving import model_suggestion
import test_s30_chinese_edit_desktop as native
import test_s30_chinese_dxf_desktop as handoff
from test_model_suggestion import CLAUDE_MODEL, CLAUDE_PROTOCOL, CLAUDE_URL, ENDPOINT, MODEL, TOKEN, completion, messages
from test_s30_chinese_edit_task import moving, role

OTHER_TOKEN = "fixture-other-credential-9754"


class ModelSuggestionDesktopTests(unittest.TestCase):
    fixture = native.ChineseEditDesktopTests.fixture
    open = native.ChineseEditDesktopTests.open
    action = native.ChineseEditDesktopTests.action
    state = native.ChineseEditDesktopTests.state
    load = native.ChineseEditDesktopTests.load
    dispose = native.ChineseEditDesktopTests.dispose

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "不触碰.txt").write_bytes(b"independent public synthetic state")
        self.transport = Mock(name="never a live provider", return_value=completion({"task": None}))
        self.window = WorkbenchWindow(self.workspace, model_suggestion_transport=self.transport)
        self.c = self.window.commands
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def wait_until(self, condition):
        cutoff = monotonic() + 2.
        while monotonic() < cutoff:
            if condition():
                return
            QTest.qWait(16)
        self.assertTrue(condition())

    @staticmethod
    def manual_prompt(entity):
        return f"把对象「{entity}」明确右移 0.125 毫米，Y 移动 -0.375 毫米。"

    def fill(self, wizard, entity, *, token=TOKEN, prompt=None):
        page = wizard.suggestion
        wizard.tabs.setCurrentWidget(page)
        page.endpoint.setText(ENDPOINT)
        page.model.setText(MODEL)
        page.prompt.setPlainText(self.manual_prompt(entity) if prompt is None else prompt)
        page.token.setText(token)
        return page

    def preview(self, wizard, entity, **kwargs):
        page = self.fill(wizard, entity, **kwargs)
        self.assertTrue(page.prepare_button.isEnabled())
        page.prepare_button.click()
        self.assertIsNotNone(page.review)
        return page

    def receive(self, page, task):
        self.transport.return_value = completion({"task": task})
        QTest.mouseClick(page.send_button, Qt.MouseButton.LeftButton)
        self.wait_until(lambda: page.response is not None)
        self.assertEqual(page.result.toPlainText(), task)
        return page.response

    def test_actual_menu_exact_body_only_explicit_send_main_finish_and_original_s30(self):
        a, b, arc, *_ = self.fixture()
        dialog, wizard = self.open()
        model_page = wizard.suggestion
        self.assertEqual(wizard.tabs.tabText(2), "3. 可选模型建议")
        self.assertIs(wizard.tabs.currentWidget(), wizard.edit_page)
        self.assertEqual((model_page.endpoint.text(), model_page.model.text(), model_page.prompt.toPlainText(),
                          model_page.token.text()), ("", "", "", ""))
        self.assertEqual(model_page.token.echoMode(), QLineEdit.EchoMode.Password)
        self.assertFalse(model_page.send_button.autoDefault())
        model_page.send_button.clicked.emit()
        before = self.state()
        desired = moving(a, ".125", "-.375")
        page = self.preview(wizard, a)
        review = page.review
        self.assertIn(ENDPOINT, page.destination.text())
        self.assertIn(MODEL, page.destination.text())
        self.assertEqual(page.body.toPlainText(), review["body_utf8"])
        self.assertEqual(json.loads(page.body.toPlainText())["messages"][1]["content"], self.manual_prompt(a))
        for cannot_be_sent in (b, arc, TOKEN, self.workspace.name, self.c.document.id):
            self.assertNotIn(cannot_be_sent, page.body.toPlainText())
        self.assertNotIn(TOKEN, page.token.displayText())
        self.assertFalse(wizard.resolve_button.isEnabled())
        self.assertFalse(wizard.confirm_button.isEnabled())
        self.transport.assert_not_called()
        QTest.keyClick(page.token, Qt.Key.Key_Return)
        self.transport.assert_not_called()
        self.assertTrue(dialog.isVisible())
        main_tid = get_ident()
        transport_threads = []
        finish_threads = []
        real_finish = self.c.finish_model_suggestion
        def fake_transfer(*_):
            transport_threads.append(get_ident())
            return completion({"task": desired})
        def record_finish(exchange):
            finish_threads.append(get_ident())
            return real_finish(exchange)
        self.transport.side_effect = fake_transfer
        with patch.object(self.c, "finish_model_suggestion", side_effect=record_finish):
            self.receive(page, desired)
        self.assertEqual(len(transport_threads), 1)
        self.assertNotEqual(transport_threads[0], main_tid)
        self.assertEqual(finish_threads, [main_tid])
        outbound, headers, _ = self.transport.call_args.args
        self.assertEqual(outbound.body.decode(), review["body_utf8"])
        self.assertEqual(headers, {"Authorization": "Bearer "+TOKEN})
        self.assertEqual(page.token.text(), "")
        self.assertEqual(self.state(), before)
        self.assertFalse(page.send_button.isEnabled())
        page.send_button.clicked.emit()
        self.transport.assert_called_once()
        page.adopt_button.click()
        self.assertIs(wizard.tabs.currentWidget(), wizard.edit_page)
        self.assertEqual(wizard.task.toPlainText(), desired)
        self.assertIsNone(page.response)
        self.assertIsNone(wizard.resolution)
        self.assertIsNone(wizard.preview)
        self.assertFalse(wizard.confirm_button.isEnabled())
        self.assertEqual(self.state(), before)
        wizard.resolve_button.click()
        self.assertEqual(wizard.resolution["clauses"][0]["candidates"][0]["entity_id"], a)
        wizard.preview_button.click()
        self.assertEqual(self.state(), before)
        wizard.confirm_button.click()
        self.assertEqual(self.c.get_entity(self.c.document.id, a)["start"], [-4.125, 8.75])
        self.assertEqual(self.c.document.selection, (arc,))
        self.assertEqual(self.state()[-1], before[-1])
        self.action("撤销").trigger()
        self.assertIs(self.c.document.drawing, before[1])

    def test_existing_s30_preview_and_manual_draft_preserved_until_confirmed_replace(self):
        a, b, *_ = self.fixture()
        _, wizard = self.open()
        original = moving(b, ".5", "0")
        prior = self.load(wizard, original)
        self.assertTrue(self.c._chinese_edit_task_preview_is_current(prior["task_preview_id"], prior["task_hash"]))
        before = self.state()
        page = self.preview(wizard, a)
        page.cancel_button.click()
        self.assertIs(wizard.preview, prior)
        self.assertEqual(wizard.task.toPlainText(), original)
        page = self.preview(wizard, a)
        desired = moving(a)
        self.receive(page, desired)
        page.adopt_button.click()
        self.assertIs(wizard.tabs.currentWidget(), page)
        self.assertEqual(page.existing.toPlainText(), original)
        self.assertEqual(wizard.task.toPlainText(), original)
        self.assertTrue(page.replace_button.isEnabled())
        page.keep_button.click()
        self.assertEqual(wizard.task.toPlainText(), original)
        self.assertEqual(self.state(), before)
        self.assertIs(wizard.preview, prior)
        wizard.tabs.setCurrentWidget(wizard.edit_page)
        self.assertEqual(wizard.task.toPlainText(), original)
        self.assertIs(wizard.preview, prior)
        self.assertTrue(wizard.confirm_button.isEnabled())

        page = self.preview(wizard, a)
        self.receive(page, desired)
        page.adopt_button.click()
        page.replace_button.click()
        self.assertEqual(wizard.task.toPlainText(), desired)
        self.assertIsNone(wizard.preview)
        self.assertFalse(self.c._chinese_edit_task_preview_is_current(prior["task_preview_id"], prior["task_hash"]))
        self.assertEqual(self.state(), before)
        self.assertEqual(self.transport.call_count, 2)

    def test_changed_manual_draft_cannot_be_replaced_by_old_inline_confirmation(self):
        a, b, *_ = self.fixture()
        _, wizard = self.open()
        original = moving(b)
        wizard.task.setPlainText(original)
        before = self.state()
        page = self.preview(wizard, a)
        self.receive(page, moving(a))
        page.adopt_button.click()
        self.assertTrue(page.replace_button.isEnabled())
        wizard.task.setPlainText(moving(b, ".375", "0"))
        wizard.task.setPlainText(original)
        self.assertIsNone(page.response)
        self.assertFalse(page.replace_button.isEnabled())
        page.replace_button.clicked.emit()
        self.assertEqual(wizard.task.toPlainText(), original)
        self.assertEqual(self.state(), before)

    def test_reentrant_hide_during_begin_prevents_worker_from_starting(self):
        a, *_ = self.fixture()
        dialog, wizard = self.open()
        page = self.preview(wizard, a)
        actual = self.c.begin_model_suggestion
        captured = []
        def begin_then_hide(*args, **kwargs):
            exchange = actual(*args, **kwargs)
            captured.append(exchange)
            dialog.hide()
            return exchange
        with patch.object(self.c, "begin_model_suggestion", side_effect=begin_then_hide):
            page.send_button.click()
        self.assertEqual(len(captured), 1)
        self.assertTrue(captured[0].done)
        self.assertIsNone(page.review)
        self.assertIsNone(page.response)
        self.assertIsNone(page._exchange)
        self.assertEqual(page.token.text(), "")
        dialog.show()
        self.app.processEvents()
        page.send_button.clicked.emit()
        self.transport.assert_not_called()

    def test_changing_any_field_even_back_and_token_echo_protection_require_fresh_review(self):
        a, *_ = self.fixture()
        dialog, wizard = self.open()
        for field, altered in (("endpoint", "https://different.vendor.example/v1/chat/completions"),
                               ("model", "other-model"),
                               ("prompt", "不同的手工文本"),
                               ("token", OTHER_TOKEN)):
            page = self.preview(wizard, a)
            ticket = page.review
            control = getattr(page, field)
            setter = control.setPlainText if field == "prompt" else control.setText
            prior = control.toPlainText() if field == "prompt" else control.text()
            setter(altered)
            setter(prior)
            self.assertIsNone(page.review)
            self.assertEqual(page.body.toPlainText(), "")
            self.assertFalse(page.send_button.isEnabled())
            page.send_button.clicked.emit()
            self.assertFalse(self.c.model_suggestion_review_is_current(ticket["review_id"], ticket["review_hash"]))
            if field == "endpoint":
                self.assertEqual(page.token.text(), "")
        page = self.fill(wizard, a, prompt=f"{self.manual_prompt(a)} 错贴 {TOKEN}")
        page.prepare_button.click()
        self.assertIsNone(page.review)
        self.assertNotIn(TOKEN, page.destination.text())
        self.assertNotIn(TOKEN, page.body.toPlainText())
        self.assertNotIn(TOKEN, page.status.text())
        self.assertEqual(page.token.text(), "")
        self.transport.assert_not_called()
        page = self.preview(wizard, a)
        self.transport.side_effect = RuntimeError("unexpected service body "+TOKEN)
        page.send_button.click()
        self.wait_until(lambda: "MODEL_NETWORK_FAILURE" in page.status.text())
        for widget in dialog.findChildren(QLabel):
            self.assertNotIn(TOKEN, widget.text())
        for widget in dialog.findChildren(QPlainTextEdit):
            self.assertNotIn(TOKEN, widget.toPlainText())
        self.assertEqual(page.result.toPlainText(), "")
        self.assertNotIn(TOKEN, page.body.toPlainText())
        self.assertEqual(page.token.text(), "")

    def test_cancel_does_not_wait_late_result_or_revoke_other_review(self):
        a, *_ = self.fixture()
        dialog, wizard = self.open()
        entered, release = Event(), Event()
        def pause(*_):
            entered.set()
            release.wait(2)
            return completion({"task": moving(a)})
        self.transport.side_effect = pause
        page = self.preview(wizard, a)
        prior = page.review
        page.send_button.click()
        self.wait_until(entered.is_set)
        exchange = page._exchange
        self.assertIsNotNone(exchange)
        # Use a new local context owner with identical content; the old page may not cancel it.
        fresh = self.c.prepare_model_suggestion(self.manual_prompt(a), endpoint=ENDPOINT, model=MODEL,
                            **self.c.guard(), expected_selection_epoch=self.c.document.selection_epoch)
        self.assertEqual(fresh["review_hash"], prior["review_hash"])
        self.assertNotEqual(fresh["review_id"], prior["review_id"])
        try:
            page.cancel_button.click()
            self.assertTrue(dialog.isVisible())
            self.assertIsNone(page.response)
            self.assertIsNone(page.review)
            self.assertEqual(page.token.text(), "")
            self.assertFalse(exchange.done)
            self.assertTrue(self.c.model_suggestion_review_is_current(fresh["review_id"], fresh["review_hash"]))
            self.assertFalse(page.adopt_button.isEnabled())
        finally:
            release.set()
        self.wait_until(lambda: exchange.done)
        QTest.qWait(page._timer.interval()*2)
        self.assertIsNone(page.response)
        self.assertTrue(self.c.model_suggestion_review_is_current(fresh["review_id"], fresh["review_hash"]))
        self.transport.assert_called_once()

    def test_leave_hide_minimize_and_native_aba_retire_late_result_and_token(self):
        a, b, arc, *_ = self.fixture()
        dialog, wizard = self.open()
        before = self.state()
        transitions = [
            (lambda: wizard.tabs.setCurrentWidget(wizard.edit_page), lambda: wizard.tabs.setCurrentWidget(wizard.suggestion)),
            (dialog.hide, dialog.show), (dialog.showMinimized, dialog.showNormal),
            (self.window.hide, self.window.show), (self.window.showMinimized, self.window.showNormal),
        ]
        for leave, restore in transitions:
            with self.subTest(transition=leave):
                page = self.preview(wizard, a)
                prior = page.review
                leave()
                self.app.processEvents()
                self.assertIsNone(page.review)
                self.assertFalse(self.c.model_suggestion_review_is_current(prior["review_id"], prior["review_hash"]))
                self.assertEqual(page.token.text(), "")
                restore()
                self.app.processEvents()
                page.send_button.clicked.emit()
        self.transport.assert_not_called()
        self.assertEqual(self.state(), before)
        entered, release = Event(), Event()
        def late(*_):
            entered.set()
            release.wait(2)
            return completion({"task": moving(a)})
        self.transport.side_effect = late
        page = self.preview(wizard, a)
        page.send_button.click()
        self.wait_until(entered.is_set)
        exchange = page._exchange
        try:
            self.c.select_entities([b])
            self.c.select_entities([arc])
            self.assertFalse(page.prepare_button.isEnabled())
            self.assertFalse(page.adopt_button.isEnabled())
            self.assertEqual(page.result.toPlainText(), "")
            self.assertEqual(page.token.text(), "")
        finally:
            release.set()
        self.wait_until(lambda: exchange.done)
        QTest.qWait(2*page._timer.interval())
        self.assertIsNone(page.response)
        self.assertIsNone(wizard.preview)
        self.assertEqual(self.c.document.selection, (arc,))

    def test_closing_or_switching_wizard_does_not_wait_for_provider_or_touch_next_form(self):
        a, *_ = self.fixture()
        for action in ("close", "switch"):
            dialog, wizard = self.open()
            page = self.preview(wizard, a)
            entered, release = Event(), Event()
            def late(*_):
                entered.set()
                release.wait(2)
                return completion({"task": moving(a)})
            self.transport.side_effect = late
            page.send_button.click()
            self.wait_until(entered.is_set)
            exchange = page._exchange
            try:
                if action == "close":
                    QTest.keyClick(dialog, Qt.Key.Key_Escape)
                    self.assertIsNone(self.window._operation_form)
                else:
                    self.action("查找和确认候选对象…").trigger()
                    self.assertIsNot(self.window._operation_form, dialog)
                expected_form = self.window._operation_form
                self.assertFalse(exchange.done)
            finally:
                release.set()
            self.wait_until(lambda: exchange.done)
            QTest.qWait(110)
            self.assertIs(self.window._operation_form, expected_form)
            if isValid(page):
                self.assertIsNone(page.response)
                self.assertEqual(page.token.text(), "")

    def test_dxf_after_model_review_cancel_retains_real_committed_result_and_own_confirmation(self):
        a, _, arc, *_ = self.fixture()
        dialog, wizard = self.open()
        self.load(wizard, moving(a, ".125", "0")+"；"+role(arc, "区域"))
        wizard.confirm_button.click()
        saved = wizard.result
        self.assertEqual(saved["readback_status"], "current")
        page = self.preview(wizard, a)
        self.receive(page, moving(a))
        page.cancel_button.click()
        self.assertIs(wizard.result, saved)
        self.assertTrue(wizard.result_is_current())
        wizard.tabs.setCurrentWidget(wizard.dxf)
        dxf = wizard.dxf
        dxf.filename.setText("木牌 复核.dxf")
        handoff.ChineseEditDxfDesktopTests.choice(dxf, a).setChecked(True)
        dxf.preview_button.click()
        self.assertIsNotNone(dxf.preview)
        self.assertFalse((self.workspace / "木牌 复核.dxf").exists())
        dxf.confirm_button.click()
        self.assertEqual(dxf.result["readback"]["entities"][0]["geometry"]["type"], "LINE")
        self.assertTrue((self.workspace / "木牌 复核.dxf").is_file())
        self.assertIs(wizard.result, saved)
        self.transport.assert_called_once()
        dialog.close()


    def claude_review(self, page, entity, token=OTHER_TOKEN):
        page.protocol.setCurrentIndex(page.protocol.findData(CLAUDE_PROTOCOL))
        page.endpoint.setText(CLAUDE_URL)
        page.model.setText(CLAUDE_MODEL)
        page.prompt.setPlainText(self.manual_prompt(entity))
        page.token.setText(token)
        self.assertTrue(page.prepare_button.isEnabled())
        page.prepare_button.click()
        self.assertIsNotNone(page.review)
        return page.review

    def test_claude_actual_menu_review_frozen_wire_and_normal_self_confirm(self):
        a, b, arc, *_ = self.fixture()
        dialog, wizard = self.open()
        page = self.preview(wizard, a)
        chat_ticket = page.review
        combo = page.findChild(QComboBox, "chineseTaskModelProtocol")
        self.assertIs(combo, page.protocol)
        self.assertEqual(combo.currentData(), "chat-completions")
        combo.setCurrentIndex(combo.findData(CLAUDE_PROTOCOL))
        self.assertEqual((page.endpoint.text(), page.model.text(), page.token.text(), page.body.toPlainText()), ("", "", "", ""))
        self.assertEqual(page.prompt.toPlainText(), self.manual_prompt(a))
        self.assertIsNone(page.review)
        self.assertFalse(page.send_button.isEnabled())
        self.assertFalse(self.c.model_suggestion_review_is_current(chat_ticket["review_id"], chat_ticket["review_hash"]))
        review = self.claude_review(page, a)
        self.assertIn("Claude Messages", page.destination.text())
        self.assertIn("anthropic-version: 2026-10-21", page.destination.text())
        self.assertIn(CLAUDE_URL, page.destination.text())
        self.assertIn(CLAUDE_MODEL, page.destination.text())
        self.assertNotIn(OTHER_TOKEN, page.destination.text() + page.body.toPlainText())
        self.assertEqual(page.body.toPlainText(), review["body_utf8"])
        self.assertEqual(json.loads(page.body.toPlainText())["messages"],
                         [{"role": "user", "content": self.manual_prompt(a)}])
        for not_sent in (b, arc, self.c.document.id, self.workspace.name):
            self.assertNotIn(not_sent, page.body.toPlainText())
        QTest.keyClick(page.token, Qt.Key.Key_Return)
        self.assertTrue(dialog.isVisible())
        self.transport.assert_not_called()
        before = self.state()
        task = moving(a, ".125", "-.375")
        self.transport.return_value = messages({"task": task})
        QTest.mouseClick(page.send_button, Qt.MouseButton.LeftButton)
        self.wait_until(lambda: page.response is not None)
        self.assertEqual(page.result.toPlainText(), task)
        self.assertEqual(page.token.text(), "")
        outbound, headers, _ = self.transport.call_args.args
        self.assertEqual(outbound.protocol, CLAUDE_PROTOCOL)
        self.assertEqual(outbound.body.decode(), review["body_utf8"])
        self.assertEqual(headers, {"Authorization": "Bearer "+OTHER_TOKEN, "anthropic-version": "2026-10-21"})
        self.assertEqual(self.state(), before)
        page.send_button.clicked.emit()
        self.transport.assert_called_once()
        page.adopt_button.click()
        self.assertEqual(wizard.task.toPlainText(), task)
        self.assertIsNone(wizard.resolution)
        self.assertIsNone(wizard.preview)
        self.assertEqual(self.state(), before)
        wizard.resolve_button.click()
        wizard.preview_button.click()
        wizard.confirm_button.click()
        self.assertEqual(self.c.get_entity(self.c.document.id, a)["start"], [-4.125, 8.75])
        self.assertEqual(self.c.document.selection, (arc,))
        self.assertEqual(self.state()[-1], before[-1])
        self.action("撤销").trigger()
        self.assertIs(self.c.document.drawing, before[1])

    def test_protocol_flip_discards_late_request_and_keeps_manual_and_external_ticket(self):
        a, b, *_ = self.fixture()
        _, wizard = self.open()
        original = moving(b, ".5", "0")
        editor_preview = self.load(wizard, original)
        before = self.state()
        page = self.preview(wizard, a)
        self.claude_review(page, a)
        ready, release = Event(), Event()
        self.addCleanup(release.set)
        task = moving(a)
        def late(*_):
            ready.set()
            release.wait(2)
            return messages({"task": task})
        self.transport.side_effect = late
        page.send_button.click()
        self.wait_until(ready.is_set)
        old = page._exchange
        self.assertIsNotNone(old)
        page.protocol.setCurrentIndex(page.protocol.findData("chat-completions"))
        page.protocol.setCurrentIndex(page.protocol.findData(CLAUDE_PROTOCOL))
        self.assertEqual(page.prompt.toPlainText(), self.manual_prompt(a))
        self.assertEqual((page.endpoint.text(), page.model.text(), page.token.text()), ("", "", ""))
        for field in ("review", "response", "_exchange"):
            self.assertIsNone(getattr(page, field))
        fresh_elsewhere = self.c.prepare_model_suggestion(self.manual_prompt(b), endpoint=ENDPOINT, model=MODEL,
                            expected_selection_epoch=self.c.document.selection_epoch, **self.c.guard())
        release.set()
        self.wait_until(lambda: old.done)
        page.poll()
        page.send_button.clicked.emit()
        page.adopt_button.clicked.emit()
        self.transport.assert_called_once()
        self.assertTrue(self.c.model_suggestion_review_is_current(fresh_elsewhere["review_id"], fresh_elsewhere["review_hash"]))
        self.assertIs(wizard.preview, editor_preview)
        self.assertEqual(wizard.task.toPlainText(), original)
        self.assertEqual(self.state(), before)

    def test_other_protocol_reply_and_secret_in_version_cannot_be_displayed(self):
        a, *_ = self.fixture()
        _, wizard = self.open()
        page = self.preview(wizard, a)
        page.protocol.setCurrentIndex(page.protocol.findData(CLAUDE_PROTOCOL))
        page.endpoint.setText(CLAUDE_URL)
        page.model.setText(CLAUDE_MODEL)
        page.token.setText("2026-10-21")
        page.prepare_button.click()
        self.assertIsNone(page.review)
        self.assertNotIn("2026-10-21", page.destination.text())
        self.transport.assert_not_called()
        self.claude_review(page, a)
        self.transport.return_value = completion({"task": moving(a)})
        page.send_button.click()
        self.wait_until(lambda: "MODEL_REPLY_INVALID" in page.status.text())
        self.assertEqual(page.result.toPlainText(), "")
        self.assertFalse(page.adopt_button.isEnabled())
        self.transport.assert_called_once()
