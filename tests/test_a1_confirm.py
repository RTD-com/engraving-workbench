"""A113 local-only regression: exact external trial, human confirmation and loss boundaries."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtCore import QEvent
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTabWidget

from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.handoff_context import context_arguments, workspace_key
from engraving.local_ipc import LocalCommandServer, socket_name
from engraving.mcp_bridge import make_server


TRIAL = "preview_edit_transaction"


def circle(c, x, y=3):
    return c.create_circle((x, y), 1.5, **c.guard())["entity_id"]


def move(key, dx=2, dy=0):
    return {"operation": "move_entities", "entity_ids": [key], "delta_mm": [dx, dy]}


def state(c):
    d = c.document
    return (d, d.drawing, d.revision, d.selection, d.selection_epoch, tuple(d._history),
            d._index, d.history_status, d.project_path)


def context(c, workspace):
    return context_arguments(c.call_local("get_document", {"review_selection": True}, workspace))


def args(c, workspace, steps):
    ctx = context(c, workspace)
    v = c.call_local("validate_edit_intent", {"steps": steps, "units": "mm", **ctx}, workspace)
    return {"steps": v["steps"], **c.guard(),
            "handoff": {"expected_workspace_key": ctx["expected_workspace_key"],
                        "expected_selection_epoch": ctx["expected_selection_epoch"],
                        "units": "mm", "intent_hash": v["intent_hash"]}}


def approval(p):
    return {"preview_id": p["preview_id"], "plan_hash": p["plan_hash"], "document_id": p["document_id"],
            "expected_revision": p["revision"], "expected_selection_epoch": p["selection_epoch"],
            "confirmed": True}


def refuse(test, code, call):
    with test.assertRaises(WorkbenchError) as issue:
        call()
    test.assertEqual(issue.exception.code, code, str(issue.exception))


class ManagedCommandsTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.c = Commands()
        self.a, self.b = circle(self.c, -3), circle(self.c, 9)
        self.c.select_entities([self.a])

    def trial(self, steps=None):
        return self.c.call_local(TRIAL, args(self.c, self.workspace, steps or [move(self.a)]), self.workspace)

    def take(self):
        return self.c._read_managed_edit_handoff(self.workspace, context(self.c, self.workspace))

    def test_exact_report_local_ticket_one_commit_undo_and_no_remote_approval(self):
        c = self.c
        original = state(c)
        p = self.trial()
        self.assertEqual(state(c), original)
        self.assertTrue(p["local_confirmation_required"])
        self.assertFalse(p["applied"])
        self.assertFalse(p["writes_files"])
        ticket = self.take()
        self.assertEqual(json.loads(ticket.report_json), p)
        self.assertIs(c._edit_transaction_ticket, ticket)
        refuse(self, "LOCAL_CONFIRMATION_REQUIRED", lambda: c.call_local(
            "confirm_edit_transaction", approval(p), self.workspace))
        refuse(self, "INVALID_ARGUMENT", lambda: c.call_local(
            "confirm_edit_transaction", approval(p) | {"local_ticket": p["preview_id"]}, self.workspace))
        refuse(self, "UNKNOWN_TOOL", lambda: c.call_local("_confirm_managed_edit_handoff", {}, self.workspace))
        self.assertEqual(state(c), original)
        self.assertIs(c._edit_transaction_ticket, ticket)
        p["steps"][0]["parameters"]["delta_mm"][0] = 77  # caller cannot change the frozen display or actual edit
        self.assertEqual(json.loads(ticket.report_json)["steps"][0]["parameters"]["delta_mm"], [2, 0])
        answer = c._confirm_managed_edit_handoff(ticket, self.workspace)
        self.assertEqual(answer["affected_entity_ids"], [self.a])
        self.assertEqual(c.document.selection, (self.a,))
        self.assertEqual([e.geometry.center for e in c.document.drawing.entities], [(-1, 3), (9, 3)])
        self.assertEqual(c.document.history_status["undo_steps"], original[7]["undo_steps"] + 1)
        refuse(self, "STALE_DOCUMENT", lambda: c._confirm_managed_edit_handoff(ticket, self.workspace))
        c.undo(**c.guard())
        self.assertEqual(c.document.drawing, original[1])

    def test_new_parameters_and_failed_hash_revoke_only_matching_managed_trial(self):
        c = self.c
        p = self.trial()
        old = self.take()
        orig = state(c)
        request = args(c, self.workspace, [move(self.a, 8)])
        self.assertIs(c._edit_transaction_ticket, old)  # A112 alone is read-only.
        conflicting = request | {"handoff": request["handoff"] | {"intent_hash": p["intent_hash"]}}
        refuse(self, "INTENT_MISMATCH", lambda: c.call_local(TRIAL, conflicting, self.workspace))
        self.assertIsNone(c._edit_transaction_ticket)
        refuse(self, "EDIT_PREVIEW_UNAVAILABLE", lambda: c._confirm_managed_edit_handoff(old, self.workspace))
        newer = self.trial()
        second = self.take()
        self.assertEqual(newer["plan_hash"], p["plan_hash"])
        self.assertNotEqual(newer["preview_id"], p["preview_id"])
        c._dismiss_edit_transaction_preview(p["preview_id"], p["plan_hash"])
        self.assertIs(c._edit_transaction_ticket, second)
        self.assertEqual(state(c), orig)

    def test_wrong_workspace_unselected_context_aba_and_save_as(self):
        c = self.c
        original = state(c)
        valid = args(c, self.workspace, [move(self.a)])
        other = Path(self.enterContext(TemporaryDirectory())).resolve()
        bad_workspace = valid | {"handoff": valid["handoff"] | {"expected_workspace_key": workspace_key(other)}}
        refuse(self, "WORKSPACE_MISMATCH", lambda: c.call_local(TRIAL, bad_workspace, self.workspace))
        refuse(self, "TARGET_NOT_SELECTED", lambda: c.call_local(
            TRIAL, valid | {"steps": [move(self.b)]}, self.workspace))
        refuse(self, "INVALID_ARGUMENT", lambda: c.call_local(
            TRIAL, valid | {"handoff": valid["handoff"] | {"confirmed": True}}, self.workspace))
        self.assertEqual(state(c), original)
        self.trial()
        prior = self.take()
        c.select_entities([self.b])
        c.select_entities([self.a])
        refuse(self, "STALE_SELECTION", lambda: c.call_local(TRIAL, valid, self.workspace))
        refuse(self, "STALE_SELECTION", lambda: c._confirm_managed_edit_handoff(prior, self.workspace))
        self.trial()
        prior = self.take()
        c.save_project_as(self.workspace / "independent.cad.json", **c.guard())
        refuse(self, "EDIT_PREVIEW_UNAVAILABLE", lambda: c._confirm_managed_edit_handoff(prior, self.workspace))

    def test_expiration_and_cancel_while_rebuilding_never_apply(self):
        c = self.c
        self.trial()
        prior = self.take()
        orig = state(c)
        with patch("engraving.commands.monotonic", return_value=prior.expires_at):
            refuse(self, "EDIT_PREVIEW_UNAVAILABLE", lambda: c._confirm_managed_edit_handoff(prior, self.workspace))
        self.assertEqual(state(c), orig)
        self.trial()
        prior = self.take()
        real = c._build_edit_transaction

        def interrupted(*a):
            result = real(*a)
            c._cancel_managed_edit_handoff(self.workspace)
            return result

        with patch.object(c, "_build_edit_transaction", side_effect=interrupted):
            refuse(self, "EDIT_PREVIEW_UNAVAILABLE", lambda: c._confirm_managed_edit_handoff(prior, self.workspace))
        self.assertEqual(state(c), orig)
        self.assertIsNone(c._edit_transaction_ticket)
        self.assertIsNone(c._edit_transaction_confirming)
        self.trial()
        prior = self.take()
        with patch("engraving.commands.monotonic", side_effect=[prior.expires_at - 1, prior.expires_at + 1]):
            refuse(self, "EDIT_PREVIEW_UNAVAILABLE", lambda: c._confirm_managed_edit_handoff(prior, self.workspace))
        self.assertEqual(state(c), orig)

    def test_legacy_preview_confirm_and_noop_managed_do_not_create_second_history(self):
        c = self.c
        ordinary = c.preview_edit_transaction([move(self.a)], **c.guard())
        self.assertNotIn("local_confirmation_required", ordinary)
        self.assertFalse(self.c._edit_transaction_ticket.handoff)
        c._cancel_managed_edit_handoff(self.workspace)
        self.assertTrue(c.confirm_edit_transaction(**approval(ordinary))["changed"])
        c.undo(**c.guard())
        before = state(c)
        self.trial([move(self.a, 2), move(self.a, -2)])
        report = c._confirm_managed_edit_handoff(self.take(), self.workspace)
        self.assertFalse(report["changed"])
        self.assertEqual(state(c), before)

    def test_wrong_listener_close_and_old_delivery_failure_preserve_new_trial(self):
        c = self.c
        old = self.trial()
        new = self.trial()
        other = Path(self.enterContext(TemporaryDirectory())).resolve()
        ticket = self.take()
        before = state(c)
        c._cancel_managed_edit_handoff(other)
        c._cancel_managed_edit_handoff(self.workspace, preview_id=old["preview_id"], plan_hash=old["plan_hash"])
        self.assertIs(c._edit_transaction_ticket, ticket)
        self.assertEqual(ticket.id, new["preview_id"])
        c._cancel_managed_edit_handoff(self.workspace, preview_id=new["preview_id"], plan_hash=new["plan_hash"])
        self.assertIsNone(c._edit_transaction_ticket)
        self.assertEqual(state(c), before)

    def test_selection_change_during_second_trial_stage_rejects_whole_report(self):
        c = self.c
        request = args(c, self.workspace, [move(self.a)])
        before = state(c)
        stage = c._build_edit_transaction
        calls = 0

        def reenter(*a):
            nonlocal calls
            report = stage(*a)
            calls += 1
            if calls == 2:
                c.select_entities([self.b])
                c.select_entities([self.a])
            return report

        with patch.object(c, "_build_edit_transaction", side_effect=reenter):
            refuse(self, "STALE_SELECTION", lambda: c.call_local(TRIAL, request, self.workspace))
        self.assertEqual(calls, 2)
        self.assertEqual(c.document.drawing, before[1])
        self.assertEqual(c.document.selection, before[3])
        self.assertIsNone(c._edit_transaction_ticket)

    def test_mcp_schema_real_dispatch_return_binding_and_no_retry_on_timeout(self):
        c = self.c
        proposal = args(c, self.workspace, [move(self.a)])
        before = state(c)

        def request(workspace, name, arguments):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=workspace),
                                               json.dumps({"tool": name, "arguments": arguments}).encode())

        async def exercise():
            api = make_server(self.workspace)
            listed = {row.name: row.input_schema for row in await api.list_tools()}
            self.assertEqual(set(listed), PUBLIC_TOOLS)
            self.assertIn("handoff", listed[TRIAL]["properties"])
            self.assertNotIn("local_ticket", listed["confirm_edit_transaction"]["properties"])
            with patch("engraving.mcp_bridge.request_tool", side_effect=request) as transport:
                for bad in ({"units": "cm"}, {"expected_selection_epoch": True}, {"confirm": True}):
                    with self.assertRaises(ToolError):
                        await api.call_tool(TRIAL, proposal | {"handoff": proposal["handoff"] | bad})
                transport.assert_not_called()
                p = (await api.call_tool(TRIAL, proposal)).structured_content["result"]
                self.assertTrue(p["local_confirmation_required"])
                refused = (await api.call_tool("confirm_edit_transaction", approval(p))).structured_content
                self.assertEqual(refused["error"]["code"], "LOCAL_CONFIRMATION_REQUIRED")
                transport.assert_called()
            for altered, code in (
                    ({"intent_hash": "0"*64}, "INVALID_HANDOFF_RESPONSE"),
                    ({"plan_hash": "0"*64}, "INVALID_HANDOFF_RESPONSE"),
                    ({"workspace_key": "engraving-" + "0"*24}, "WORKSPACE_MISMATCH"),
                    ({"selection_epoch": p["selection_epoch"]+1}, "STALE_SELECTION"),
                    ({"applied": True}, "INVALID_HANDOFF_RESPONSE")):
                with patch("engraving.mcp_bridge.request_tool", return_value={"ok": True, "result": p | altered}):
                    reply = (await api.call_tool(TRIAL, proposal)).structured_content
                    self.assertEqual(reply["error"]["code"], code)
            with patch("engraving.mcp_bridge.request_tool",
                       return_value={"ok": False, "error": {"code": "APP_TIMEOUT", "message": "read state"}}) as transport:
                result = (await api.call_tool(TRIAL, proposal)).structured_content
                self.assertEqual(result["error"]["code"], "APP_TIMEOUT")
                transport.assert_called_once()
            self.assertEqual(state(c), before)
        asyncio.run(exercise())


class ManagedDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.w = WorkbenchWindow(self.workspace)
        self.c = self.w.commands
        self.w.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)
        self.a, self.b = circle(self.c, 5), circle(self.c, -12)
        self.c.select_entities([self.a])
        self.bridge = self.listen()

    def listen(self):
        server = LocalCommandServer(self.c, self.workspace, parent=self.w)
        server.listening_changed.connect(self.w.set_bridge_ready)
        server.activity_changed.connect(self.w.set_bridge_activity)
        self.w.set_bridge_ready(server.server.isListening())
        self.addCleanup(server.close)
        return server

    def dispose(self):
        self.w.hide()
        self.w.deleteLater()
        self.app.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def request(self, tool, arguments):
        socket = QLocalSocket()
        received = bytearray()
        socket.readyRead.connect(lambda: received.extend(bytes(socket.readAll())))
        socket.connectToServer(socket_name(self.workspace))
        for _ in range(100):
            if socket.state() == QLocalSocket.LocalSocketState.ConnectedState:
                break
            QTest.qWait(20)
        self.assertEqual(socket.state(), QLocalSocket.LocalSocketState.ConnectedState)
        raw = json.dumps({"tool": tool, "arguments": arguments}).encode() + b"\n"
        socket.write(raw)
        for _ in range(100):
            if received.endswith(b"\n"):
                break
            QTest.qWait(20)
        self.assertTrue(received.endswith(b"\n"))
        reply = json.loads(received)
        socket.abort()
        self.app.processEvents()
        return reply

    def trial(self):
        proposal = args(self.c, self.workspace, [move(self.a)])
        reply = self.request(TRIAL, proposal)
        self.assertTrue(reply["ok"], reply)
        return reply["result"]

    def form(self):
        action = next(a for a in self.w.actions() if a.property("catalogEntryId") == "view.handoff_review")
        action.trigger()
        self.app.processEvents()
        self.w._handoff_review.takeback.click()
        self.app.processEvents()
        dialog = self.w._operation_form
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.objectName(), "editTransactionHandoffDialog")
        self.assertIsNone(dialog.findChild(QTabWidget, "editTransactionSteps"))
        review = dialog.findChild(QPushButton, "editTransactionConfirm")
        self.assertTrue(review.isEnabled())
        return dialog, review, dialog.findChild(QPushButton, "editTransactionCancel")

    def test_real_ipc_local_form_matches_trial_and_click_refreshes_once(self):
        c = self.c
        p = self.trial()
        self.assertIsNone(self.w._operation_form)  # no surprise popup
        self.assertTrue(self.request("get_document", {"review_selection": True})["ok"])
        before = state(c)
        blocked = self.request("confirm_edit_transaction", approval(p))
        self.assertEqual(blocked["error"]["code"], "LOCAL_CONFIRMATION_REQUIRED")
        self.assertEqual(state(c), before)
        dialog, confirm, _ = self.form()
        self.assertIn(p["preview_id"], dialog.findChild(QLabel, "editTransactionIntro").text())
        self.assertIn(p["plan_hash"], dialog.findChild(QLabel, "editTransactionSummary").text())
        confirm.click()
        # Old remote replay below and the core identity test cover duplicate submission.
        self.app.processEvents()
        self.assertEqual(c.document.revision, p["revision"] + 1)
        self.assertEqual(c.document.selection, (self.a,))
        self.assertEqual([e.geometry.center for e in c.document.drawing.entities], [(7, 3), (-12, 3)])
        after = self.request("get_document", {"review_selection": True})["result"]
        self.assertEqual(after["revision"], p["revision"] + 1)
        self.assertEqual(after["entities"][0]["bounds_mm"]["min_x"], 5.5)
        self.assertFalse(self.request("confirm_edit_transaction", approval(p))["ok"])

    def test_cancel_old_form_does_not_cancel_new_identical_ticket_and_aba_invalidates(self):
        c = self.c
        before = state(c)
        p = self.trial()
        _, confirm, cancel = self.form()
        second = self.trial()
        self.assertEqual(second["plan_hash"], p["plan_hash"])
        self.assertNotEqual(second["preview_id"], p["preview_id"])
        cancel.click()
        self.app.processEvents()
        self.assertEqual(c._edit_transaction_ticket.id, second["preview_id"])
        self.assertEqual(state(c), before)
        _, confirm, _ = self.form()
        c.select_entities([self.b])
        c.select_entities([self.a])
        self.app.processEvents()
        # The local mainline may invalidate or retire the entire dialog.
        if self.w._operation_form is not None:
            self.assertFalse(confirm.isEnabled())
            confirm.click()
        self.assertEqual(c.document.drawing, before[1])

    def test_listener_close_restart_and_ui_timeout_no_stale_confirmation(self):
        c = self.c
        before = state(c)
        p = self.trial()
        dialog, confirm, _ = self.form()
        self.bridge.close()
        self.bridge = self.listen()
        QTest.qWait(300)
        self.assertFalse(confirm.isEnabled())
        confirm.click()
        self.assertEqual(state(c), before)
        self.assertFalse(self.request("confirm_edit_transaction", approval(p))["ok"])
        dialog.reject()
        self.app.processEvents()
        p = self.trial()
        _, confirm, _ = self.form()
        with patch("engraving.commands.monotonic", return_value=c._edit_transaction_ticket.expires_at):
            QTest.qWait(300)
            self.assertFalse(confirm.isEnabled())
            confirm.click()
        self.assertEqual(state(c), before)
        self.assertIsNone(c._edit_transaction_ticket)
