"""A-111 local acceptance of read-only handoff, target identity and real IPC."""

import asyncio
from contextlib import asynccontextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mcp import Client, StdioServerParameters
from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtCore import QEvent
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.geometry import bounds_of
from engraving.handoff_context import context_arguments, workspace_key
from engraving.local_ipc import LocalCommandServer, socket_name
from engraving.mcp_bridge import make_server


def circle(c, x, y=4, layer="0"):
    return c.create_circle((x, y), 2, layer=layer, **c.guard())["entity_id"]


def pair(c):
    a = circle(c, -7)
    c.create_layer("reference", **c.guard())
    b = circle(c, 11, layer="reference")
    c.update_layer("reference", locked=True, **c.guard())
    c.create_layer("hidden", **c.guard())
    hidden = circle(c, 21, layer="hidden")
    c.update_layer("hidden", off=True, **c.guard())
    c.select_entities([b, a, hidden, b])
    return a, b


def state(c):
    d = c.document
    return (d, d.drawing, c.get_document(), d.selection, d.selection_epoch, tuple(d._history),
            d._index, d._saved, c._edit_transaction_ticket, c._edit_transaction_generation)


class HandoffContextTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.c = Commands()

    def read(self, **arguments):
        return self.c.call_local("get_document", {"review_selection": True, **arguments}, self.workspace)

    def refuse(self, code, call):
        before = state(self.c)
        with self.assertRaises(WorkbenchError) as error:
            call()
        self.assertEqual(error.exception.code, code)
        self.assertEqual(state(self.c), before)

    def test_no_selection_distinct_legacy_shapes_and_ordered_pages(self):
        c = self.c
        legacy = c.get_document()
        empty = self.read()
        self.assertEqual(empty["count"], 0)
        self.assertEqual(empty["entities"], [])
        self.assertIsNone(empty["next_offset"])
        self.assertEqual(empty["document_id"], legacy["document_id"])
        self.assertEqual(empty["units"], "mm")
        self.assertEqual(empty["project_location"], "unsaved")
        self.assertEqual(c.call_local("get_document", {}, self.workspace), legacy)
        self.assertEqual(c.call_local("get_document", {"review_selection": False}, self.workspace), legacy)
        self.assertEqual(c.get_selection(c.document.id),
                         dict(document_id=c.document.id, revision=0, count=0, entities=[]))
        a, b = pair(c)
        before = state(c)
        recent = self.read(limit=1)
        self.assertEqual(recent["count"], 2)
        self.assertEqual(recent["next_offset"], 1)
        self.assertEqual(recent["entities"], [
            {"id": b, "selection_index": 0, "type": "CIRCLE", "layer": "reference", "editable": False,
             "blocked_reasons": ["LAYER_LOCKED"],
             "bounds_mm": {"min_x": 9, "min_y": 2, "max_x": 13, "max_y": 6, "width": 4, "height": 4}}])
        next_page = self.read(**context_arguments(recent), offset=1, limit=1)
        self.assertIsNone(next_page["next_offset"])
        self.assertEqual(next_page["entities"][0]["id"], a)
        self.assertEqual(next_page["entities"][0]["selection_index"], 1)
        self.assertTrue(next_page["entities"][0]["editable"])
        self.assertEqual(c.get_selection(c.document.id)["entities"],
                         [{"id": b, "type": "CIRCLE"}, {"id": a, "type": "CIRCLE"}])
        self.assertEqual(state(c), before)

    def test_wrong_workspaces_paths_and_strict_parameters(self):
        c = self.c
        first, second = self.workspace / "a" / "same", self.workspace / "b" / "same"
        first.mkdir(parents=True)
        second.mkdir(parents=True)
        original = hashlib.sha256(os.path.normcase(str(first.resolve())).encode("utf-8")).hexdigest()[:24]
        self.assertEqual(workspace_key(first), "engraving-" + original)
        self.assertEqual(socket_name(first), workspace_key(first))
        self.assertEqual(workspace_key(first / "."), workspace_key(first))
        self.assertNotEqual(workspace_key(first), workspace_key(second))
        initial = self.read()
        guard = context_arguments(initial)
        self.refuse("WORKSPACE_MISMATCH", lambda: self.read(**(guard | {"expected_workspace_key": workspace_key(second)})))
        for arguments in ({"offset": 1}, {"offset": True}, {"limit": 0}, {"limit": 101},
                          {"expected_document_id": c.document.id}, {"workspace": str(second)},
                          guard | {"expected_selection_epoch": False}):
            with self.subTest(arguments=arguments):
                self.refuse("INVALID_ARGUMENT", lambda: self.read(**arguments))
        for arguments in ({"review_selection": 1}, {"limit": 1}, {"expected_revision": 0}, {"arbitrary": True}):
            self.refuse("INVALID_ARGUMENT", lambda: c.call_local("get_document", arguments, self.workspace))
        a = circle(c, 3)
        c.select_entities([a])
        outside = self.workspace.parent / (self.workspace.name + "-other")
        outside.mkdir()
        self.addCleanup(outside.rmdir)
        path = outside / "unshared.cad.json"
        c.save_project_as(path, **c.guard())
        self.addCleanup(path.unlink)
        self.refuse("WORKSPACE_MISMATCH", self.read)
        inside = self.workspace / "generic.cad.json"
        c.save_project_as(inside, **c.guard())
        report = self.read()
        self.assertEqual(report["document_label"], "generic.cad.json")
        self.assertNotIn(str(self.workspace), json.dumps(report))
        self.assertNotIn("path", report)
        self.assertEqual(report["project_location"], "within_workspace")

    def test_aba_revision_and_same_revision_reopen_reject_continuation(self):
        c = self.c
        a, b = pair(c)
        initial = self.read(limit=1)
        c.select_entities([a])
        c.select_entities([b, a])
        self.assertEqual(c.document.revision, initial["revision"])
        self.refuse("STALE_SELECTION", lambda: self.read(**context_arguments(initial), offset=1, limit=1))
        before = self.read(limit=1)
        c.move_entities([a], [2, 0], **c.guard())
        c.undo(**c.guard())
        self.refuse("STALE_DOCUMENT", lambda: self.read(**context_arguments(before), offset=1, limit=1))
        c.save_project_as(self.workspace / "fixture.cad.json", **c.guard())
        c.open_project(self.workspace / "fixture.cad.json", **c.guard())
        c.select_entities([b, a])
        before = self.read(limit=1)
        c.open_project(self.workspace / "fixture.cad.json", **c.guard())
        c.select_entities([b, a])
        self.assertEqual(c.document.revision, before["revision"])
        self.refuse("STALE_DOCUMENT", lambda: self.read(**context_arguments(before), offset=1, limit=1))

    def test_read_reentry_discards_entire_page_and_remains_nonmutating(self):
        c = self.c
        a, b = pair(c)
        plan = c.preview_edit_transaction([{"operation": "move_entities", "entity_ids": [a], "delta_mm": [2, 0]}],
                                          **c.guard())
        before = state(c)
        with patch.object(c, "_changed", side_effect=AssertionError("read triggered mutation")):
            self.read()
        self.assertEqual(state(c), before)
        self.assertIsNotNone(c._edit_transaction_ticket)
        self.assertEqual(c._edit_transaction_ticket.id, plan["preview_id"])

        def interrupt(geometry):
            c.select_entities([a])
            c.select_entities([b, a])
            return bounds_of(geometry)

        with patch("engraving.handoff_context.bounds_of", side_effect=interrupt):
            with self.assertRaises(WorkbenchError) as error:
                self.read()
            self.assertEqual(error.exception.code, "STALE_SELECTION")
        self.assertEqual(c.document.selection, (b, a))
        self.assertIs(c.document.drawing, before[1])

        def edit_during_read(geometry):
            c.move_entities([a], [2, 0], **c.guard())
            return bounds_of(geometry)

        with patch("engraving.handoff_context.bounds_of", side_effect=edit_during_read):
            with self.assertRaises(WorkbenchError) as error:
                self.read()
            self.assertEqual(error.exception.code, "STALE_DOCUMENT")

    def test_registered_mcp_strict_opt_in_and_bad_workspace_response(self):
        c = self.c
        a, b = pair(c)
        before = state(c)
        def request(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def exercise():
            api = make_server(self.workspace)
            tools = {tool.name: tool.input_schema for tool in await api.list_tools()}
            self.assertEqual(set(tools), PUBLIC_TOOLS)
            self.assertFalse(tools["get_document"]["additionalProperties"])
            self.assertEqual(set(tools["get_document"]["properties"]),
                             {"review_selection", "expected_workspace_key", "expected_document_id",
                              "expected_revision", "expected_selection_epoch", "offset", "limit"})
            with patch("engraving.mcp_bridge.request_tool", side_effect=request) as transport:
                old = (await api.call_tool("get_document", {})).structured_content
                self.assertEqual(old["result"], c.get_document())
                transport.assert_called_once_with(self.workspace, "get_document", {})
                read = (await api.call_tool("get_document", {"review_selection": True})).structured_content
                self.assertEqual(read["result"], self.read())
                self.assertEqual([row["id"] for row in read["result"]["entities"]], [b, a])
                with self.assertRaises(ToolError):
                    await api.call_tool("get_document", {"review_selection": True, "workspace": "not-allowed"})
                with self.assertRaises(ToolError):
                    await api.call_tool("get_document", {"review_selection": "true"})
            with patch("engraving.mcp_bridge.request_tool", return_value={"ok": True, "result": {"workspace_key": "wrong"}}):
                refused = (await api.call_tool("get_document", {"review_selection": True})).structured_content
                self.assertEqual(refused["error"]["code"], "WORKSPACE_MISMATCH")

        asyncio.run(exercise())
        self.assertEqual(state(c), before)


class HandoffDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.w = WorkbenchWindow(self.workspace)
        self.w.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)
        self.c = self.w.commands

    def dispose(self):
        if self.w._handoff_review is not None:
            self.w._handoff_review.close()
        self.w.hide()
        self.w.deleteLater()
        self.app.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def open_review(self):
        action = next(a for a in self.w.actions() if a.property("catalogEntryId") == "view.handoff_review")
        action.trigger()
        self.app.processEvents()
        return self.w._handoff_review

    def test_review_highlights_exact_id_without_changes_and_retires_on_aba(self):
        c, canvas = self.c, self.w.canvas
        a, b = pair(c)
        before = state(c)
        canvas.set_selection_candidate_marks([(a, 0, (-9, 2, -5, 6))])
        marks = canvas.selection_candidate_marks
        geometry = c._entities(c.document, [a])[0].geometry
        canvas.set_preview((geometry,))
        canvas.set_cam_preview((geometry,))
        overlays = (canvas._preview, canvas._cam_paths)
        serial = self.w._command_serial
        view = canvas.view_summary()
        panel = self.open_review()
        self.assertEqual(panel.page, c.read_handoff_context(self.workspace, limit=12))
        self.assertEqual(self.w._command_serial, serial)
        self.assertIsNone(canvas.handoff_mark)
        target = panel.rows.cellWidget(1, 0)
        self.assertEqual(target.property("entity_id"), a)
        target.click()
        self.assertEqual(canvas.handoff_mark[:2], (a, 1))
        self.assertEqual(canvas.selection_candidate_marks, marks)
        self.assertEqual((canvas._preview, canvas._cam_paths), overlays)
        self.assertEqual(canvas.view_summary(), view)
        self.assertEqual(state(c), before)
        generation = panel._generation
        c.select_entities([a])
        c.select_entities([b, a])
        self.assertIsNone(canvas.handoff_mark)
        self.assertIsNone(panel.page)
        panel.refresh()
        panel.highlight(a, generation)
        self.assertIsNone(canvas.handoff_mark)
        panel.rows.cellWidget(0, 0).click()
        self.assertEqual(canvas.handoff_mark[:2], (b, 0))
        panel.hide()
        self.assertIsNone(canvas.handoff_mark)
        self.assertEqual(c.document.selection, (b, a))
        self.assertEqual(self.w.command_catalog()["desktop"]["view.handoff_review"]["effect"], "read")

    def test_page_change_command_switch_and_close_clear_mark(self):
        c, canvas = self.c, self.w.canvas
        ids = [circle(c, i * 5) for i in range(14)]
        c.select_entities(ids[::-1])
        panel = self.open_review()
        panel.rows.cellWidget(0, 0).click()
        self.assertEqual(canvas.handoff_mark[:2], (ids[-1], 0))
        stale = panel._generation
        panel.next.click()
        self.assertEqual(panel.page["offset"], 12)
        self.assertIsNone(canvas.handoff_mark)
        panel.highlight(ids[-1], stale)
        self.assertIsNone(canvas.handoff_mark)
        panel.rows.cellWidget(0, 0).click()
        self.assertEqual(canvas.handoff_mark[:2], (ids[1], 12))
        self.w._switch_command()
        self.assertIsNone(panel.page)
        self.assertIsNone(canvas.handoff_mark)
        panel.refresh()
        panel.rows.cellWidget(0, 0).click()
        panel.showMinimized()
        self.app.processEvents()
        self.assertIsNone(canvas.handoff_mark)
        self.assertIsNone(panel.page)
        panel.showNormal()
        panel.refresh()
        panel.rows.cellWidget(0, 0).click()
        panel.close()
        self.assertIsNone(canvas.handoff_mark)
        self.assertEqual(c.document.selection, tuple(ids[::-1]))

    def test_listener_is_not_a_session_and_real_request_updates_feedback(self):
        bridge = LocalCommandServer(self.c, self.workspace, parent=self.w)
        self.addCleanup(bridge.close)
        bridge.listening_changed.connect(self.w.set_bridge_ready)
        bridge.activity_changed.connect(self.w.set_bridge_activity)
        self.w.set_bridge_ready(bridge.server.isListening())
        panel = self.open_review()
        self.assertIn("尚无本次监听处理记录", panel.connection.text())
        self.assertIn("没有确认外部客户端连接", panel.connection.text())
        received = []

        def call(arguments):
            socket = QLocalSocket()
            socket.connectToServer(socket_name(self.workspace))
            # Process Qt events in main thread; never synchronously block the in-process server.
            for _ in range(100):
                if socket.state() == QLocalSocket.LocalSocketState.ConnectedState:
                    break
                QTest.qWait(20)
            self.assertEqual(socket.state(), QLocalSocket.LocalSocketState.ConnectedState)
            socket.write(json.dumps({"tool": "get_document", "arguments": arguments}).encode() + b"\n")
            socket.readyRead.connect(lambda: received.append(bytes(socket.readAll())))
            for _ in range(100):
                if b"".join(received).endswith(b"\n"):
                    break
                QTest.qWait(20)
            self.assertTrue(b"".join(received).endswith(b"\n"))
            response = json.loads(b"".join(received))
            received.clear()
            socket.abort()
            self.app.processEvents()
            return response

        self.assertTrue(call({"review_selection": True})["ok"])
        self.assertIn("最近一次本地请求已处理", panel.connection.text())
        self.assertIn("没有确认外部客户端连接", panel.connection.text())
        self.assertFalse(call({"review_selection": True, "offset": 1})["ok"])
        self.assertIn("INVALID_ARGUMENT", panel.connection.text())
        bridge.close()
        self.assertIn("本地监听未启动", panel.connection.text())
        self.assertNotIn("INVALID_ARGUMENT", panel.connection.text())


class HandoffTransportTests(unittest.TestCase):
    @asynccontextmanager
    async def desktop(self, workspace, client):
        process = subprocess.Popen([sys.executable, "-B", "-X", "utf8", "-m", "engraving.desktop",
                                    "--workspace", str(workspace)], cwd=workspace,
                                   env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            for _ in range(60):
                reply = (await client.call_tool("get_document", {"review_selection": True})).structured_content
                if reply and reply["ok"]:
                    break
                if process.poll() is not None:
                    self.fail(process.stderr.read().decode("utf-8", errors="replace"))
                await asyncio.sleep(0.12)
            else:
                self.fail("Desktop did not accept local IPC")
            yield reply["result"]
        finally:
            if process.poll() is None:
                process.terminate()
            process.communicate(timeout=10)

    def client(self, workspace):
        source = str(Path(__file__).resolve().parents[1] / "src")
        return Client(StdioServerParameters(command=sys.executable,
                                            args=["-B", "-X", "utf8", "-m", "engraving.mcp_bridge",
                                                  "--workspace", str(workspace)],
                                            cwd=str(workspace),
                                            env={"PYTHONPATH": source}), mode="legacy", read_timeout_seconds=30)

    def test_two_real_workspaces_and_same_workspace_restart(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        a, b = root / "a" / "same", root / "b" / "same"
        a.mkdir(parents=True)
        b.mkdir(parents=True)

        async def read(client, **context):
            return (await client.call_tool("get_document", {"review_selection": True,
                                                            **context})).structured_content

        async def exercise():
            async with self.client(a) as first, self.client(b) as second:
                self.assertEqual((await read(first))["error"]["code"], "APP_OFFLINE")
                async with self.desktop(a, first) as original:
                    async with self.desktop(b, second) as other:
                        self.assertEqual(original["workspace_key"], workspace_key(a))
                        self.assertEqual(other["workspace_key"], workspace_key(b))
                        self.assertNotEqual(original["document_id"], other["document_id"])
                        refusal = await read(first, **context_arguments(other))
                        self.assertEqual(refusal["error"]["code"], "WORKSPACE_MISMATCH")
                        self.assertEqual((await read(first))["result"], original)
                self.assertEqual((await read(first))["error"]["code"], "APP_OFFLINE")
                async with self.desktop(a, first) as reopened:
                    self.assertEqual(reopened["workspace_key"], original["workspace_key"])
                    self.assertNotEqual(reopened["document_id"], original["document_id"])
                    refusal = await read(first, **context_arguments(original))
                    self.assertEqual(refusal["error"]["code"], "STALE_DOCUMENT")
        asyncio.run(exercise())


if __name__ == "__main__":
    unittest.main()
