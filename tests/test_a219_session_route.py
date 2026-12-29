"""A-219. Optional window-scoped route memory, with an inert transport. No live service."""
import os
from dataclasses import fields
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QTest

from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.model_suggestion import PROTOCOL, SessionRoute
from test_model_suggestion import ENDPOINT, MODEL, TOKEN
import test_s30_chinese_edit_desktop as native


class SessionRoutes(unittest.TestCase):
    action = native.ChineseEditDesktopTests.action
    open = native.ChineseEditDesktopTests.open

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory()))
        self.transport = Mock()
        self.window = WorkbenchWindow(self.workspace, model_suggestion_transport=self.transport)
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)
        self.click = lambda button: QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def page(self):
        form, wizard = self.open()
        wizard.tabs.setCurrentWidget(wizard.suggestion)
        self.app.processEvents()
        return form, wizard.suggestion

    def fill(self, widget):
        widget.endpoint.setText(ENDPOINT)
        widget.model.setText(MODEL)
        widget.token.setText(TOKEN)
        widget.prompt.setPlainText("此句是假设的本地草稿，不作为服务设置。")

    def test_opt_in_route_remembers_no_consent_prompt_or_secret_across_forms(self):
        before = set(self.workspace.iterdir())
        form, widget = self.page()
        self.fill(widget)
        self.click(widget.remember_button)
        saved = self.window._a219_session_route
        self.assertEqual([key.name for key in fields(saved)], ["protocol", "destination", "model"])
        self.assertEqual((saved.protocol, saved.destination, saved.model), (PROTOCOL, ENDPOINT, MODEL))
        self.assertIsNone(widget.review)
        form.reject()
        self.app.processEvents()
        form, second = self.page()
        self.assertTrue(second.recall_button.isEnabled())
        self.assertEqual(second.endpoint.text(), "")
        self.click(second.recall_button)
        self.assertEqual((second.endpoint.text(), second.model.text()), (ENDPOINT, MODEL))
        self.assertEqual((second.prompt.toPlainText(), second.token.text()), ("", ""))
        self.assertFalse(second.send_button.isEnabled())
        self.assertIsNone(second.review)
        self.transport.assert_not_called()
        self.assertEqual(set(self.workspace.iterdir()), before)

    def test_wrong_fields_do_not_replace_a_remembered_destination_or_store_entered_key(self):
        _, widget = self.page()
        self.fill(widget)
        self.click(widget.remember_button)
        old = self.window._a219_session_route
        widget.model.setText(TOKEN)
        self.click(widget.remember_button)
        self.assertIs(self.window._a219_session_route, old)
        widget.endpoint.setText("http://localhost/chat/completions")
        widget.model.setText("unrelated")
        self.click(widget.remember_button)
        self.assertIs(self.window._a219_session_route, old)
        self.assertFalse(widget.recall_button.isEnabled())
        self.assertEqual(widget.model.text(), "unrelated")
        self.transport.assert_not_called()

    def test_forget_revokes_review_clears_key_and_does_not_contact_service(self):
        _, widget = self.page()
        self.fill(widget)
        self.click(widget.remember_button)
        self.click(widget.prepare_button)
        self.assertIsNotNone(widget.review)
        self.click(widget.forget_button)
        self.assertIsNone(self.window._a219_session_route)
        self.assertIsNone(widget.review)
        self.assertEqual(widget.token.text(), "")
        self.assertFalse(widget.send_button.isEnabled())
        self.transport.assert_not_called()

    def test_route_contract_shares_validation_with_outbound_preview(self):
        for protocol, destination, model in (("unknown", ENDPOINT, MODEL),
                                              (PROTOCOL, ENDPOINT + "?x=test", MODEL),
                                              (PROTOCOL, ENDPOINT, "model\ncontext")):
            with self.subTest(protocol=protocol), self.assertRaises(WorkbenchError):
                SessionRoute.from_fields(protocol, destination, model)
