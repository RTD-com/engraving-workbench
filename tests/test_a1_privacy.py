"""A115 local acceptance: minimal bridge evidence, privacy and exact loss handling."""
import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtCore import QEvent
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from engraving import local_ipc
from engraving.bridge_diagnostics import context_report
from engraving.catalog_bridge import registered_catalog_tools
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.handoff_context import context_arguments, workspace_key
from engraving.local_ipc import LocalCommandServer, request_tool, socket_name
from engraving.mcp_bridge import make_server


PROBE = "get_bridge_status"
SECRET = "synthetic-secret-token-9841"
PRIVATE_PATH = r"D:\Private\synthetic-customer\secret-file.jdp"


def circle(c, x=0):
    return c.create_circle((x, 4), 2, **c.guard())["entity_id"]


def state(c):
    d = c.document
    return (d, d.drawing, d.revision, d.selection, d.selection_epoch, tuple(d._history),
            d._index, d._saved, d.project_path, d.source_path, d.history_status)


def step(key):
    return {"operation": "move_entities", "entity_ids": [key], "delta_mm": [2, 0]}


def trial(c, workspace, key):
    ctx = context_arguments(c.call_local("get_document", {"review_selection": True}, workspace))
    intent = c.call_local("validate_edit_intent", {"steps": [step(key)], "units": "mm", **ctx}, workspace)
    return c.call_local("preview_edit_transaction", {"steps": intent["steps"], **c.guard(),
                        "handoff": {"expected_workspace_key": ctx["expected_workspace_key"],
                                    "expected_selection_epoch": ctx["expected_selection_epoch"],
                                    "units": "mm", "intent_hash": intent["intent_hash"]}}, workspace)


def wire(tool, args):
    return json.dumps({"tool": tool, "arguments": args}).encode() + b"\n"


class PrivacyCommandsTests(unittest.TestCase):
    def setUp(self):
        self.w = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.other = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.c = Commands()

    def raw(self, name, arguments):
        return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=self.w), wire(name, arguments))

    def test_minimal_probe_does_not_read_document_or_modify_state_or_infer_identity(self):
        c = self.c
        key = circle(c)
        name = "private-synthetic-project.cad.json"
        c.save_project_as(self.w / name, **c.guard())
        before = state(c)
        expected = context_report(workspace_key(self.w))
        with patch.object(c, "get_document", side_effect=AssertionError("probe reads project")), \
             patch.object(c, "read_handoff_context", side_effect=AssertionError("probe reads selected geometry")):
            raw = self.raw(PROBE, {})
            self.assertTrue(raw["ok"], raw)
            self.assertEqual(raw["result"], expected)
            self.assertEqual(self.raw(PROBE, {"expected_workspace_key": workspace_key(self.w)})["result"], expected)
        self.assertEqual(expected["local_transport"], "not_observed")
        self.assertEqual(expected["persistent_client"], "unknown")
        self.assertEqual(expected["authorization"], "unchanged")
        for value in (str(self.w), name, key, c.document.id, "project_path", "entity_count"):
            self.assertNotIn(value, json.dumps(expected))
        wrong = self.raw(PROBE, {"expected_workspace_key": workspace_key(self.other)})
        self.assertEqual(wrong["error"]["code"], "WORKSPACE_MISMATCH")
        self.assertEqual(state(c), before)
        self.assertEqual(c.get_document()["project_path"], str(self.w / name))  # unchanged legacy business API

    def test_unexpected_raw_fields_generic_errors_and_exception_logs_do_not_reflect_secrets(self):
        for args in ({SECRET: PRIVATE_PATH}, {"workspace": PRIVATE_PATH},
                     {"expected_workspace_key": SECRET}, {"expected_workspace_key": 123}):
            reply = self.raw(PROBE, args)
            self.assertFalse(reply["ok"])
            self.assertNotIn(SECRET, json.dumps(reply))
            self.assertNotIn(PRIVATE_PATH, str(reply))
        target = SimpleNamespace(commands=self.c, workspace=self.w)
        raw = LocalCommandServer._execute(target, ("{" + SECRET).encode())
        self.assertEqual(raw["error"]["code"], "INVALID_ARGUMENT")
        self.assertNotIn(SECRET, str(raw))
        raw = LocalCommandServer._execute(target, json.dumps(
            {"tool": PROBE, "arguments": {}, SECRET: PRIVATE_PATH}).encode())
        self.assertEqual(raw["error"]["code"], "INVALID_ARGUMENT")
        self.assertNotIn(SECRET, str(raw))
        self.assertNotIn("secret-file.jdp", str(raw))
        with patch.object(self.c, "call_local", side_effect=RuntimeError(SECRET + PRIVATE_PATH)):
            with self.assertLogs("engraving.local_ipc", level="ERROR") as records:
                reply = self.raw(PROBE, {})
            self.assertEqual(reply["error"]["code"], "INTERNAL_ERROR")
            self.assertNotIn(SECRET, str(reply) + "".join(records.output))
            self.assertNotIn(PRIVATE_PATH, str(reply) + "".join(records.output))
            self.assertIsNone(records.records[0].exc_info)
        with patch.object(self.c, "call_local", side_effect=ValueError(SECRET + PRIVATE_PATH)):
            reply = self.raw(PROBE, {})
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")
            self.assertNotIn(SECRET, str(reply))
            self.assertNotIn(PRIVATE_PATH, str(reply))

    def test_registered_mcp_probe_strict_fields_safe_error_and_bound_response(self):
        c = self.c
        transport = Mock(side_effect=lambda ws, name, args:
                         LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws), wire(name, args)))
        before = state(c)

        async def exercise():
            api = make_server(self.w)
            registered = {row.name: row.input_schema for row in await api.list_tools()}
            self.assertEqual(set(registered), PUBLIC_TOOLS)
            self.assertEqual(set(registered[PROBE]["properties"]), {"expected_workspace_key"})
            self.assertFalse(registered[PROBE]["additionalProperties"])
            cat = registered_catalog_tools(self.w)[PROBE]
            self.assertTrue(cat.admitted)
            self.assertTrue(cat.strict)
            self.assertEqual(cat.effect, "read")
            with patch("engraving.mcp_bridge.request_tool", transport):
                for args in ({SECRET: PRIVATE_PATH}, {"expected_workspace_key": SECRET}):
                    with self.assertRaises(ToolError) as error:
                        await api.call_tool(PROBE, args)
                    self.assertNotIn(SECRET, str(error.exception))
                    self.assertNotIn(PRIVATE_PATH, str(error.exception))
                transport.assert_not_called()
                refused = (await api.call_tool(PROBE, {
                    "expected_workspace_key": workspace_key(self.other)})).structured_content
                self.assertEqual(refused["error"]["code"], "WORKSPACE_MISMATCH")
                transport.assert_not_called()
                valid = (await api.call_tool(PROBE, {})).structured_content
                expected = context_report(workspace_key(self.w)) | {"local_transport": "response_received"}
                self.assertEqual(valid["result"], expected)
                transport.assert_called_once_with(self.w, PROBE, {"expected_workspace_key": workspace_key(self.w)})
            base = context_report(workspace_key(self.w))
            for response, code in (
                ({"ok": True, "result": base | {"workspace_key": workspace_key(self.other)}}, "WORKSPACE_MISMATCH"),
                ({"ok": True, "result": base | {"path": PRIVATE_PATH}}, "INVALID_RESPONSE"),
                ({"ok": True, "result": base | {"schema_version": True}}, "INVALID_RESPONSE"),
                ({"ok": False, "error": {"code": "APP_TIMEOUT", "message": SECRET + PRIVATE_PATH}}, "APP_TIMEOUT"),
                ({"ok": False, "error": {"code": SECRET, "message": PRIVATE_PATH}}, "INVALID_RESPONSE"),
            ):
                with patch("engraving.mcp_bridge.request_tool", return_value=response) as send:
                    rejected = (await api.call_tool(PROBE, {})).structured_content
                    self.assertEqual(rejected["error"]["code"], code)
                    self.assertNotIn(SECRET, str(rejected))
                    self.assertNotIn(PRIVATE_PATH, str(rejected))
                    send.assert_called_once()

        asyncio.run(exercise())
        self.assertEqual(state(c), before)

    def test_existing_optional_model_review_neither_authorized_nor_replaced_by_probe(self):
        transport = Mock(side_effect=AssertionError("no real model request"))
        self.c = c = Commands(model_suggestion_transport=transport)
        a = circle(c)
        prompt = f"对象「{a}」右移 2 毫米，Y 轴不移动。"
        review = c.prepare_model_suggestion(prompt, endpoint="https://assistant.vendor.example/v1/chat/completions",
                                            model="synthetic-model", **c.guard(),
                                            expected_selection_epoch=c.document.selection_epoch)
        self.assertTrue(c.model_suggestion_review_is_current(review["review_id"], review["review_hash"]))
        before = state(c)
        report = self.raw(PROBE, {})
        self.assertTrue(report["ok"])
        for value in (prompt, "assistant.vendor.example", "synthetic-model", review["review_id"], review["review_hash"]):
            self.assertNotIn(value, str(report))
        for tool in ("prepare_model_suggestion", "send_model_suggestion", "begin_model_suggestion",
                     "finish_model_suggestion", "cancel_model_suggestion"):
            self.assertNotIn(tool, PUBLIC_TOOLS)
            self.assertEqual(self.raw(tool, {"api_token": SECRET})["error"]["code"], "UNKNOWN_TOOL")
        self.assertEqual(state(c), before)
        self.assertTrue(c.model_suggestion_review_is_current(review["review_id"], review["review_hash"]))
        transport.assert_not_called()
        c.cancel_model_suggestion(review["review_id"], review["review_hash"])
        transport.assert_not_called()


class FakeResponseSocket:
    def __init__(self, *, short=False, fail=False):
        self.raw = b""
        self.short, self.fail = short, fail
        self.disconnected = False

    def readAll(self):
        return b"{}\n"

    def write(self, data):
        if self.fail:
            raise RuntimeError(SECRET + PRIVATE_PATH)
        self.raw = data
        return len(data) - int(self.short)

    def disconnectFromServer(self):
        self.disconnected = True

    def deleteLater(self):
        pass

    def abort(self):
        pass


class FakeClientSocket:
    def __init__(self, response=b"", *, disconnected=False, timeout=False):
        self.response = response
        self.disconnected = disconnected
        self.timeout = timeout
        self.connects = self.writes = self.aborts = 0

    def connectToServer(self, _):
        self.connects += 1

    def waitForConnected(self, _):
        return True

    def write(self, frame):
        self.writes += 1
        return len(frame)

    def bytesToWrite(self):
        return 0

    def canReadLine(self):
        return bool(self.response)

    def bytesAvailable(self):
        return 0

    def waitForReadyRead(self, _):
        return not self.timeout and not self.disconnected

    def state(self):
        return (QLocalSocket.LocalSocketState.UnconnectedState if self.disconnected
                else QLocalSocket.LocalSocketState.ConnectedState)

    def readLine(self, _):
        return self.response

    def abort(self):
        self.aborts += 1


class PrivacyTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.c = Commands()
        self.a = circle(self.c)
        self.server = LocalCommandServer(self.c, self.workspace)
        self.addCleanup(self.server.close)

    def dispatch(self, result, *, short=False, fail=False, limit=None):
        fake = FakeResponseSocket(short=short, fail=fail)
        self.server.buffers[fake] = bytearray()
        events, activities = [], []
        on_session, on_activity = events.append, activities.append
        self.server.session_changed.connect(on_session)
        self.server.activity_changed.connect(on_activity)
        try:
            with patch.object(self.server, "_execute", return_value=result) as execute:
                if limit is None:
                    self.server._read(fake)
                else:
                    with patch("engraving.local_ipc._FRAME_LIMIT", limit):
                        self.server._read(fake)
                execute.assert_called_once()
        finally:
            self.server.session_changed.disconnect(on_session)
            self.server.activity_changed.disconnect(on_activity)
        return fake, events, activities

    def test_exact_managed_ticket_withdrawn_after_encoding_overflow_short_write_or_socket_failure(self):
        c = self.c
        for reason in ("encoding", "oversize", "short", "socket"):
            with self.subTest(reason=reason):
                report = trial(c, self.workspace, self.a)
                original = state(c)
                response = {"ok": True, "result": report}
                if reason == "encoding":
                    response["result"] = report | {"invalid": object()}
                if reason == "oversize":
                    response["result"] = report | {"large": "x" * 4096}
                if reason in {"encoding", "socket"}:
                    with self.assertLogs("engraving.local_ipc", level="WARNING") as logs:
                        fake, events, activities = self.dispatch(response, fail=reason == "socket")
                    self.assertNotIn(SECRET, "".join(logs.output))
                    self.assertNotIn(PRIVATE_PATH, "".join(logs.output))
                    self.assertTrue(all(record.exc_info is None for record in logs.records))
                else:
                    fake, events, activities = self.dispatch(response, short=reason == "short",
                                                             limit=256 if reason == "oversize" else None)
                self.assertIsNone(c._edit_transaction_ticket)
                self.assertEqual(state(c), original)
                self.assertIn("REQUEST_ACTIVE", events)
                if reason in {"encoding", "oversize"}:
                    self.assertIn("INVALID_RESPONSE" if reason == "encoding" else "RESULT_TOO_LARGE", activities)
                    self.assertFalse(json.loads(fake.raw)["ok"])
                else:
                    self.assertIn("RESPONSE_UNSENT", activities)
                    self.assertIn("REQUEST_INTERRUPTED", events)

    def test_old_response_failure_wrong_workspace_and_ordinary_ticket_never_revoke_new_owner(self):
        c = self.c
        old = trial(c, self.workspace, self.a)
        new = trial(c, self.workspace, self.a)
        new_ticket = c._edit_transaction_ticket
        before = state(c)
        self.dispatch({"ok": True, "result": old}, short=True)
        self.assertIs(c._edit_transaction_ticket, new_ticket)
        other = Path(self.enterContext(TemporaryDirectory())).resolve()
        wrong = new | {"workspace_key": workspace_key(other)}
        fake, _, _ = self.dispatch({"ok": True, "result": wrong})
        self.assertEqual(json.loads(fake.raw)["error"]["code"], "INVALID_RESPONSE")
        self.assertIs(c._edit_transaction_ticket, new_ticket)
        self.assertEqual(state(c), before)
        plain = c.preview_edit_transaction([step(self.a)], **c.guard())
        ordinary = c._edit_transaction_ticket
        self.dispatch({"ok": True, "result": plain}, short=True)
        self.assertIs(c._edit_transaction_ticket, ordinary)

    def test_normal_response_does_not_revoke_ticket_and_reentrant_readyread_does_not_replay(self):
        c = self.c
        report = trial(c, self.workspace, self.a)
        ticket = c._edit_transaction_ticket
        fake = FakeResponseSocket()
        self.server.buffers[fake] = bytearray()

        def execute(_):
            self.server._read(fake)  # already handling the same frame
            return {"ok": True, "result": report}

        before = state(c)
        with patch.object(self.server, "_execute", side_effect=execute) as call:
            self.server._read(fake)
            call.assert_called_once()
        self.assertEqual(json.loads(fake.raw)["result"], report)
        self.assertTrue(fake.disconnected)
        self.server._disconnect(fake)
        self.assertIs(c._edit_transaction_ticket, ticket)
        self.assertEqual(state(c), before)

    def test_known_inflight_disconnect_withdraws_only_its_exact_trial(self):
        report = trial(self.c, self.workspace, self.a)
        fake = FakeResponseSocket()
        self.server.buffers[fake] = bytearray()
        before = state(self.c)

        def interrupt(_):
            self.server._disconnect(fake)
            return {"ok": True, "result": report}

        with patch.object(self.server, "_execute", side_effect=interrupt) as call:
            self.server._read(fake)
            call.assert_called_once()
        self.assertEqual(fake.raw, b"")
        self.assertIsNone(self.c._edit_transaction_ticket)
        self.assertEqual(state(self.c), before)

    def test_client_timeout_known_loss_invalid_or_oversized_response_never_replays(self):
        for fake, code in (
            (FakeClientSocket(timeout=True), "APP_TIMEOUT"),
            (FakeClientSocket(disconnected=True), "CONNECTION_LOST"),
            (FakeClientSocket(response=b"[]\n"), "INVALID_RESPONSE"),
            (FakeClientSocket(response=(SECRET + "\n").encode()), "INVALID_RESPONSE"),
            (FakeClientSocket(response=b"{" + b"x" * 300 + b"\n"), "RESULT_TOO_LARGE"),
        ):
            with self.subTest(code=code):
                with patch("engraving.local_ipc.QLocalSocket", side_effect=lambda: fake) as constructor:
                    # Preserve enum access while replacing instances for the transport double.
                    constructor.LocalSocketState = QLocalSocket.LocalSocketState
                    with patch("engraving.local_ipc._FRAME_LIMIT", 256):
                        result = request_tool(self.workspace, "move_entities", {"fixture": SECRET})
                self.assertEqual(result["error"]["code"], code)
                self.assertNotIn(SECRET, str(result))
                self.assertEqual((fake.connects, fake.writes, fake.aborts), (1, 1, 1))


class PrivacyDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.window = WorkbenchWindow(self.workspace, model_suggestion_transport=None)
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def wait_for(self, predicate):
        for _ in range(100):
            if predicate():
                return
            QTest.qWait(20)
        self.assertTrue(predicate())

    def test_standalone_and_actual_short_session_states_without_identity_or_secrets(self):
        w, c = self.window, self.window.commands
        self.assertIn("工作台窗口已启动", w.bridge.toolTip())
        self.assertIn("本地监听未启动", w.bridge.toolTip())
        self.assertNotIn(str(self.workspace), w.bridge.toolTip())
        a = circle(c)
        c.undo(**c.guard())
        self.assertTrue(c.document.can_redo)
        c.redo(**c.guard())
        c.select_entities([a])
        before = state(c)
        bridge = LocalCommandServer(c, self.workspace, parent=w)
        self.addCleanup(bridge.close)
        bridge.listening_changed.connect(w.set_bridge_ready)
        bridge.activity_changed.connect(w.set_bridge_activity)
        bridge.session_changed.connect(w.set_bridge_session)
        w.set_bridge_ready(bridge.server.isListening())
        self.assertIn("尚未观察本地请求会话", w.bridge.toolTip())
        p = trial(c, self.workspace, a)
        ticket = c._edit_transaction_ticket

        # Real partial frame then EOF proves only a short local request was interrupted.
        partial = QLocalSocket()
        partial.connectToServer(socket_name(self.workspace))
        self.wait_for(lambda: partial.state() == QLocalSocket.LocalSocketState.ConnectedState)
        partial.write(b'{"tool":')
        self.wait_for(lambda: "实际本地请求会话处理中" in w.bridge.toolTip())
        partial.abort()
        self.wait_for(lambda: "观察到本地请求中断" in w.bridge.toolTip())
        self.assertIs(c._edit_transaction_ticket, ticket)

        # Real complete request then normal close must not revoke the earlier valid trial.
        socket = QLocalSocket()
        received = bytearray()
        socket.readyRead.connect(lambda: received.extend(bytes(socket.readAll())))
        socket.connectToServer(socket_name(self.workspace))
        self.wait_for(lambda: socket.state() == QLocalSocket.LocalSocketState.ConnectedState)
        socket.write(wire(PROBE, {"expected_workspace_key": workspace_key(self.workspace)}))
        self.wait_for(lambda: received.endswith(b"\n"))
        answer = json.loads(received)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["result"], context_report(workspace_key(self.workspace)))
        socket.abort()
        self.app.processEvents()
        self.assertIn("实际本地请求已处理并排队回应", w.bridge.toolTip())
        self.assertIn("持久会话状态未知", w.bridge.toolTip())
        self.assertNotIn("观察到本地请求中断", w.bridge.toolTip())
        self.assertIs(c._edit_transaction_ticket, ticket)
        self.assertEqual(ticket.id, p["preview_id"])
        w.set_bridge_activity(SECRET + PRIVATE_PATH)
        w.set_bridge_session(SECRET + PRIVATE_PATH)
        self.assertNotIn(SECRET, w.bridge.toolTip())
        self.assertNotIn(PRIVATE_PATH, w.bridge.toolTip())
        bridge.close()
        self.assertIn("本地监听未启动", w.bridge.toolTip())
        self.assertIsNone(c._edit_transaction_ticket)
        self.assertEqual(state(c), before)
