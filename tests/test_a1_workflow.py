"""A118 synthetic ordinary woodworking drawings: actual Qt + actual MCP stdio.

The transport client is the SDK, not a simulated response or a claim of real
Codex acceptance. No device, machining, or sample-dependent operations.
"""

import asyncio
from contextlib import asynccontextmanager, suppress
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mcp import Client, StdioServerParameters
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLabel, QPushButton
from shiboken6 import isValid

from engraving import storage
from engraving.commands import PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.handoff_context import context_arguments, workspace_key
from engraving.local_ipc import LocalCommandServer


ROOT = Path(__file__).resolve().parents[1]


def guard(page):
    return {"document_id": page["document_id"], "expected_revision": page["revision"]}


def approval(trial):
    return {"preview_id": trial["preview_id"], "plan_hash": trial["plan_hash"],
            "document_id": trial["document_id"], "expected_revision": trial["revision"],
            "expected_selection_epoch": trial["selection_epoch"], "confirmed": True}


def proposal(page, target, dx=2.):
    return {"steps": [{"operation": "move_entities", "entity_ids": [target], "delta_mm": [dx, 0.]}],
            "units": "mm", **context_arguments(page)}


def snapshot(window):
    """Actual live drawing, history and durable project bytes, not a second model."""
    doc = window.commands.document
    return (doc, doc.id, doc.revision, doc.drawing, doc.selection, doc.selection_epoch,
            doc.project_path, doc.source_path, doc.dirty, tuple(doc._history),
            doc._saved, doc.history_status,
            tuple((p.name, p.read_bytes()) for p in sorted(window.workspace.glob("*.cad.json"))))


@asynccontextmanager
async def qt_events():
    app = QApplication.instance() or QApplication([])

    async def pump():
        # QLocalServer lives on the GUI thread. Do not call the blocking client
        # on that thread without processing events, or it would wait on itself.
        while True:
            app.processEvents()
            await asyncio.sleep(.01)

    task = asyncio.create_task(pump())
    try:
        yield app
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        app.processEvents()


class Peer:
    """One real window and its real external stdio client, no mocked transport."""

    def __init__(self, test, app, window, client):
        self.t, self.app, self.w, self.client = test, app, window, client
        self.c = window.commands

    async def reply(self, tool, **args):
        result = await self.client.call_tool(tool, args)
        self.t.assertIsNotNone(result.structured_content, tool)
        return result.structured_content

    async def ok(self, tool, **args):
        result = await self.reply(tool, **args)
        self.t.assertIs(result["ok"], True, (tool, result))
        return result["result"]

    async def denied(self, code, tool, **args):
        before = snapshot(self.w)
        reply = await self.reply(tool, **args)
        self.t.assertFalse(reply["ok"], (tool, reply))
        self.t.assertEqual(reply["error"]["code"], code, (tool, reply))
        self.t.assertNotIn("result", reply)
        self.t.assertEqual(snapshot(self.w), before, tool)
        return reply

    async def page(self, **context):
        result = await self.ok("get_document", review_selection=True, **context)
        doc = self.c.document
        self.t.assertEqual(result["workspace_key"], workspace_key(self.w.workspace))
        self.t.assertEqual(result["document_id"], doc.id)
        self.t.assertEqual(result["revision"], doc.revision)
        self.t.assertEqual(result["selection_epoch"], doc.selection_epoch)
        self.t.assertEqual(result["units"], "mm")
        self.t.assertEqual(result["entity_count"], len(doc.drawing.entities))
        self.t.assertEqual(result["dirty"], doc.dirty)
        self.t.assertEqual(result["count"], len(doc.selection))
        self.t.assertEqual([row["id"] for row in result["entities"]],
                           list(doc.selection[result["offset"]:result["offset"] + result["limit"]]))
        return result

    async def readback(self):
        """Read exact IDs across pages, real geometry, layers, selection and history flags."""
        value = await self.page()
        self.t.assertIsNone(value["next_offset"])  # our tiny public drawings fit one page
        cursor, listed = 0, []
        while cursor is not None:
            part = await self.ok("list_entities", **guard(value), offset=cursor, limit=2)
            self.t.assertEqual(part["document_id"], value["document_id"])
            self.t.assertEqual(part["revision"], value["revision"])
            listed.extend(part["entities"])
            cursor = part["next_offset"]
        actual = []
        for item in listed:
            entity = await self.ok("get_entity", document_id=value["document_id"], entity_id=item["id"])
            self.t.assertEqual({key: entity[key] for key in ("id", "type", "layer")}, item)
            actual.append(entity)
        layers = await self.ok("list_layers", document_id=value["document_id"])
        self.t.assertEqual(layers["revision"], value["revision"])
        self.t.assertEqual(layers["layers"], [layer.as_dict() for layer in self.c.document.drawing.layers])
        self.t.assertEqual(actual, [entity.as_dict() for entity in self.c.document.drawing.entities])
        # get_entity itself is a legacy ID-only read. Recheck the whole bound
        # snapshot after these independent queries before using the results.
        self.t.assertEqual(await self.page(**context_arguments(value)), value)
        legacy = await self.ok("get_document")
        self.t.assertEqual(legacy, self.c.get_document())
        self.t.assertEqual(legacy["can_undo"], self.c.document.can_undo)
        self.t.assertEqual(legacy["can_redo"], self.c.document.can_redo)
        visible = {layer.name.casefold() for layer in self.c.document.drawing.layers if layer.visible}
        self.t.assertEqual(set(self.w.canvas.items_by_id), {item["id"] for item in actual
                                                           if item["layer"].casefold() in visible})
        self.t.assertEqual({item.entity_id for item in self.w.canvas.scene().selectedItems()},
                           set(self.c.document.selection))
        return value, {item["id"]: item for item in actual}

    def action(self, entry):
        actions = [a for a in self.w.actions() if a.property("catalogEntryId") == entry]
        self.t.assertEqual(len(actions), 1, entry)
        return actions[0]

    def trigger(self, entry):
        action = self.action(entry)
        self.t.assertTrue(action.isEnabled(), entry)
        action.trigger()  # Real QAction dispatch, not a direct Commands edit.
        self.app.processEvents()

    def bring_forward(self):
        self.w.raise_()
        self.w.activateWindow()
        self.app.processEvents()

    def frame(self):
        self.bring_forward()
        self.w.canvas.resetTransform()
        self.w.canvas.scale(8, 8)
        self.w.canvas.centerOn(QPointF(0, 0))
        self.app.processEvents()

    def point(self, xy, *, hover=False):
        viewport = self.w.canvas.viewport()
        pos = self.w.canvas.mapFromScene(QPointF(xy[0], -xy[1]))
        self.t.assertTrue(viewport.rect().contains(pos), (xy, pos, viewport.rect()))
        if hover:
            event = QMouseEvent(QEvent.Type.MouseMove, QPointF(pos), QPointF(viewport.mapToGlobal(pos)),
                                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
            self.app.sendEvent(viewport, event)
        else:
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=pos)
        self.app.processEvents()

    def layer(self, name):
        combo = self.w.active_layer_box
        index = combo.findText(name)
        self.t.assertGreaterEqual(index, 0, name)
        combo.setCurrentIndex(index)
        self.app.processEvents()
        self.t.assertEqual(self.w.active_layer(), name)

    async def draw(self, layer, action, points, *, closed=False):
        self.layer(layer)
        before = await self.page()
        old_ids = {e.id for e in self.c.document.drawing.entities}
        history = self.c.document.history_status["undo_steps"]
        self.trigger(action)
        if closed:
            for xy in points:
                self.point(xy)
        else:
            for xy in points[:-1]:
                self.point(xy)
            self.point(points[-1], hover=True)
        self.t.assertTrue(self.w.canvas.picking)
        self.t.assertTrue(self.w.canvas._preview)
        self.t.assertEqual((await self.page())["revision"], before["revision"])
        self.t.assertEqual(set(e.id for e in self.c.document.drawing.entities), old_ids)
        self.t.assertEqual(self.c.document.history_status["undo_steps"], history)
        if closed:
            finish = self.w.findChild(QPushButton, "finishCanvasDrawing")
            self.t.assertIsNotNone(finish)
            self.t.assertTrue(finish.isEnabled())
            QTest.mouseClick(finish, Qt.MouseButton.LeftButton)
        else:
            self.point(points[-1])
        self.app.processEvents()
        now, all_items = await self.readback()
        self.t.assertFalse(self.w.canvas.picking)
        self.t.assertFalse(self.w.canvas._preview)
        self.t.assertEqual(now["revision"], before["revision"] + 1)
        self.t.assertEqual(self.c.document.history_status["undo_steps"], history + 1)
        key, = set(all_items) - old_ids
        self.t.assertEqual(all_items[key]["layer"], layer)
        return all_items[key]

    async def pick_circle(self, item):
        self.bring_forward()
        self.point((item["center"][0] + item["radius"], item["center"][1]))
        page = await self.page()
        self.t.assertEqual([row["id"] for row in page["entities"]], [item["id"]])
        return page

    async def select_explicit_pair(self, first, target, layer):
        initial = await self.pick_circle(target)
        query = {"scope": "drawing", "layer_state": "visible", "entity_type": "CIRCLE", "layer": layer}
        candidate = await self.ok("query_selection_candidates", query=query, **guard(initial))
        found = {row["entity_id"] for row in candidate["candidates"]}
        self.t.assertTrue({first["id"], target["id"]} <= found)
        before_drawing = self.c.document.drawing
        before_history = self.c.document.history_status
        chosen = [first["id"], target["id"]]
        result = await self.ok("confirm_selection_candidates", query=query, entity_ids=chosen,
                               candidate_hash=candidate["candidate_hash"], **guard(initial),
                               expected_selection_epoch=initial["selection_epoch"])
        self.t.assertEqual(result["entity_ids"], chosen)
        self.t.assertEqual(result["revision"], initial["revision"])
        self.t.assertGreater(result["selection_epoch"], initial["selection_epoch"])
        self.t.assertIs(self.c.document.drawing, before_drawing)
        self.t.assertEqual(self.c.document.history_status, before_history)
        page = await self.page()
        self.t.assertEqual([row["id"] for row in page["entities"]], chosen)
        self.t.assertEqual(self.w.command_catalog()["desktop"]["transform.move"]["availability"]["state"], "ready")
        return page

    async def trial(self, page, target):
        before = snapshot(self.w)
        intent = await self.ok("validate_edit_intent", **proposal(page, target))
        self.t.assertEqual(intent["status"], "validated")
        self.t.assertEqual(intent["targeted_entity_ids"], [target])
        self.t.assertEqual(intent["steps"][0]["delta_mm"], [2., 0.])
        self.t.assertIs(intent["applied"], False)
        self.t.assertNotIn("preview_id", intent)
        self.t.assertEqual(snapshot(self.w), before)
        trial = await self.ok("preview_edit_transaction", steps=intent["steps"], **guard(page),
                              handoff={"expected_workspace_key": page["workspace_key"],
                                       "expected_selection_epoch": page["selection_epoch"],
                                       "units": "mm", "intent_hash": intent["intent_hash"]})
        self.t.assertTrue(trial["local_confirmation_required"])
        self.t.assertEqual(trial["intent_hash"], intent["intent_hash"])
        self.t.assertIs(trial["applied"], False)
        self.t.assertEqual(trial["targeted_entity_ids"], [target])
        self.t.assertEqual(snapshot(self.w), before)
        return trial

    def takeback(self, trial):
        self.bring_forward()
        self.trigger("view.handoff_review")
        panel = self.w._handoff_review
        self.t.assertTrue(panel.takeback.isEnabled())
        QTest.mouseClick(panel.takeback, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        dialog = self.w._operation_form
        self.t.assertIsNotNone(dialog)
        self.t.assertEqual(dialog.objectName(), "editTransactionHandoffDialog")
        self.t.assertIn(trial["preview_id"], dialog.findChild(QLabel, "editTransactionIntro").text())
        self.t.assertIn(trial["plan_hash"], dialog.findChild(QLabel, "editTransactionSummary").text())
        confirm = dialog.findChild(QPushButton, "editTransactionConfirm")
        self.t.assertTrue(confirm.isEnabled())
        return dialog, confirm

    async def create_circle(self, layer, center, radius):
        page = await self.page()
        result = await self.ok("create_circle", center_mm=list(center), radius_mm=radius,
                               layer=layer, **guard(page))
        self.t.assertEqual(result["revision"], page["revision"] + 1)
        _, items = await self.readback()
        row = items[result["entity_id"]]
        self.t.assertEqual(row["center"], list(center))
        self.t.assertEqual(row["radius"], radius)
        return row

    async def variant(self, label, *, polygon):
        """Two deliberately different, entirely ordinary decorative wood drawings."""
        frame, decoration, reference = f"{label}轮廓", f"{label}圆饰", f"{label}参考"
        for name, color in ((frame, 4), (decoration, 6), (reference, 3)):
            await self.ok("create_layer", name=name, color=color, **guard(await self.page()))
        self.frame()
        if polygon:
            vertices = [(-21, -11), (11, -11), (20, 1), (10, 13), (-17, 13)]
            outline = await self.draw(frame, "draw.closed_polyline.mouse", vertices, closed=True)
            self.t.assertEqual(len(outline["vertices"]), 5)
            target = await self.draw(decoration, "draw.circle.mouse", [(7, 3), (10, 3)])
            other = await self.create_circle(decoration, (-10, 4), 2.5)
            extra = await self.create_circle(decoration, (3, -6), 1.5)
            self.t.assertNotEqual(extra["id"], other["id"])
        else:
            outline = await self.draw(frame, "draw.rectangle.mouse", [(-18, -12), (18, 12)])
            self.t.assertEqual(len(outline["vertices"]), 4)
            target = await self.draw(decoration, "draw.circle.mouse", [(-8, 0), (-5, 0)])
            other = await self.create_circle(decoration, (8, 3), 2.)
        self.t.assertEqual(outline["type"], "POLYLINE")
        self.t.assertIs(outline["closed"], True)
        self.t.assertEqual(target["type"], "CIRCLE")
        self.t.assertAlmostEqual(target["radius"], 3., delta=.25)  # pixel input, not the 2 mm edit tolerance
        ref = await self.ok("create_line", start_mm=[-13., 9.], end_mm=[3., 9.],
                            layer=reference, **guard(await self.page()))
        await self.ok("update_layer", name=reference, locked=True, **guard(await self.page()))
        # Test actual reference-only selection and real business guard. The
        # existing workspace permits visible locked references, never their edit.
        self.bring_forward()
        self.point((-5, 9))
        locked = await self.page()
        self.t.assertEqual([row["id"] for row in locked["entities"]], [ref["entity_id"]])
        self.t.assertFalse(locked["entities"][0]["editable"])
        self.t.assertEqual(locked["entities"][0]["blocked_reasons"], ["LAYER_LOCKED"])
        self.t.assertEqual(self.w.command_catalog()["desktop"]["transform.move"]["availability"]["code"],
                           "LAYER_NOT_EDITABLE")
        await self.denied("LAYER_NOT_EDITABLE", "validate_edit_intent", **proposal(locked, ref["entity_id"]))
        # A hidden reference must disappear from the real selection and view.
        await self.ok("update_layer", name=reference, off=True, **guard(await self.page()))
        hidden, items = await self.readback()
        self.t.assertEqual(hidden["count"], 0)
        self.t.assertIn(ref["entity_id"], items)  # not deleted
        self.t.assertNotIn(ref["entity_id"], self.w.canvas.items_by_id)
        return target, other, decoration, len(outline["vertices"])


@asynccontextmanager
async def linked_window(test, app, workspace):
    window = WorkbenchWindow(workspace, model_suggestion_transport=None)
    window.resize(1150, 760)
    server = None
    try:
        server = LocalCommandServer(window.commands, workspace, parent=window)
        server.listening_changed.connect(window.set_bridge_ready)
        server.activity_changed.connect(window.set_bridge_activity)
        server.session_changed.connect(window.set_bridge_session)
        window.set_bridge_ready(server.server.isListening())
        window.show()
        app.processEvents()
        if window.snap_enabled.isChecked():
            QTest.mouseClick(window.snap_enabled, Qt.MouseButton.LeftButton)
        test.assertFalse(window.snap_enabled.isChecked())
        params = StdioServerParameters(command=sys.executable, cwd=str(ROOT),
                                       args=["-B", "-X", "utf8", "-m", "engraving.mcp_bridge",
                                             "--workspace", str(workspace)],
                                       env={"PYTHONPATH": str(ROOT / "src")})
        async with Client(params, mode="legacy", read_timeout_seconds=30) as client:
            peer = Peer(test, app, window, client)
            tools = await client.list_tools()
            test.assertEqual({tool.name for tool in tools.tools}, PUBLIC_TOOLS)
            probe = await peer.ok("get_bridge_status", expected_workspace_key=workspace_key(workspace))
            test.assertEqual(probe["local_transport"], "response_received")
            test.assertEqual(probe["persistent_client"], "unknown")
            test.assertEqual(probe["authorization"], "unchanged")
            yield peer
    finally:
        if server is not None:
            server.close()
        # Dirty synthetic drawings are deliberately discarded only at test
        # teardown, not through an actual user-facing close/save action.
        window.hide()
        window.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


async def ordinary_smoke(test):
    """Small separate test_bridge case, no production files or machining fixtures."""
    async with qt_events() as app:
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            async with linked_window(test, app, workspace) as peer:
                peer.frame()
                before = await peer.page()
                test.assertEqual(before["entity_count"], 0)
                test.assertEqual(peer.w.command_catalog()["desktop"]["transform.move"]["availability"]["code"],
                                 "NO_SELECTION")
                circle = await peer.draw("0", "draw.circle.mouse", [(2, -4), (5, -4)])
                selected = await peer.pick_circle(circle)
                test.assertEqual(selected["entities"][0]["id"], circle["id"])
                test.assertEqual(peer.w.command_catalog()["desktop"]["transform.move"]["availability"]["state"], "ready")
                await peer.ok("undo", **guard(selected))
                state, items = await peer.readback()
                test.assertEqual(items, {})
                test.assertEqual(state["revision"], selected["revision"] + 1)
                peer.trigger("history.redo")
                _, items = await peer.readback()
                test.assertEqual(items, {circle["id"]: circle})


class OrdinaryWorkflowTests(unittest.TestCase):
    async def apply_and_roundtrip(self, peer, target, other, layer):
        c = peer.c
        page = await peer.select_explicit_pair(other, target, layer)
        page, initial = await peer.readback()
        before = snapshot(peer.w)
        history = c.document.history_status["undo_steps"]
        trial = await peer.trial(page, target["id"])
        await peer.denied("LOCAL_CONFIRMATION_REQUIRED", "confirm_edit_transaction", **approval(trial))

        # A117 passive help is an actual separate Qt window; it cannot approve
        # the managed preview or run a command. Then explicitly take it back.
        ticket = c._edit_transaction_ticket
        peer.trigger("view.help")
        help_dialog = peer.w.findChild(QDialog, "workbenchHelpDialog")
        self.assertTrue(help_dialog.isVisible())
        self.assertIs(c._edit_transaction_ticket, ticket)
        self.assertEqual(snapshot(peer.w), before)
        help_dialog.close()
        peer.app.processEvents()

        _, confirm = peer.takeback(trial)
        QTest.mouseClick(confirm, Qt.MouseButton.LeftButton)
        peer.app.processEvents()
        post, actual = await peer.readback()
        expected = {key: dict(item) for key, item in initial.items()}
        original = expected[target["id"]]
        original["center"] = [original["center"][0] + 2., original["center"][1]]
        self.assertEqual(actual, expected)
        self.assertEqual(post["document_id"], page["document_id"])
        self.assertEqual(post["revision"], page["revision"] + 1)
        self.assertEqual(post["selection_epoch"], page["selection_epoch"])
        self.assertEqual(c.document.selection, (other["id"], target["id"]))
        self.assertEqual(c.document.history_status["undo_steps"], history + 1)
        self.assertEqual(peer.w.command_catalog()["desktop"]["history.undo"]["availability"]["state"], "ready")
        self.assertTrue(c.document.dirty)
        await peer.denied("STALE_DOCUMENT", "confirm_edit_transaction", **approval(trial))

        peer.trigger("history.undo")
        undo, restored = await peer.readback()
        self.assertEqual(restored, initial)
        self.assertEqual(undo["revision"], post["revision"] + 1)
        self.assertEqual(c.document.history_status["undo_steps"], history)
        self.assertTrue(c.document.can_redo)
        await peer.ok("redo", **guard(undo))
        redone, moved = await peer.readback()
        self.assertEqual(moved, expected)
        self.assertEqual(c.document.history_status["undo_steps"], history + 1)
        # Explicit save of a new, different local synthetic workbench file.
        await peer.ok("save_project_as", path="ordinary-copy.cad.json", **guard(redone))
        saved = peer.w.workspace / "ordinary-copy.cad.json"
        bytes_before = saved.read_bytes()
        self.assertEqual(storage.read_project(saved), c.document.drawing)
        self.assertFalse(c.document.dirty)
        self.assertEqual(c.document.history_status["undo_steps"], history + 1)
        old_context = await peer.page()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(saved), "")):
            peer.trigger("file.open")
        reopened, rows = await peer.readback()
        self.assertNotEqual(reopened["document_id"], old_context["document_id"])
        self.assertEqual((reopened["revision"], reopened["count"]), (0, 0))
        self.assertEqual(rows, expected)
        self.assertEqual(c.document.history_status, {"undo_steps": 0, "redo_steps": 0, "dirty": False})
        self.assertFalse(peer.action("history.undo").isEnabled())
        self.assertEqual(saved.read_bytes(), bytes_before)
        await peer.denied("STALE_DOCUMENT", "get_document", review_selection=True,
                          **context_arguments(old_context))

    def test_two_nonisomorphic_drawings_and_real_stdio_same_window_roundtrip(self):
        async def exercise(app, a, b):
            async with linked_window(self, app, a) as left, linked_window(self, app, b) as right:
                pa = await left.page()
                pb = await right.page()
                self.assertNotEqual(pa["document_id"], pb["document_id"])
                await left.denied("WORKSPACE_MISMATCH", "get_bridge_status", expected_workspace_key=pb["workspace_key"])
                await right.denied("WORKSPACE_MISMATCH", "get_document", review_selection=True,
                                   **context_arguments(pa))
                target_a, other_a, layer_a, vertices_a = await left.variant("甲", polygon=False)
                target_b, other_b, layer_b, vertices_b = await right.variant("乙", polygon=True)
                self.assertNotEqual(vertices_a, vertices_b)
                self.assertNotEqual(layer_a, layer_b)
                self.assertNotEqual(len(left.c.document.drawing.entities), len(right.c.document.drawing.entities))
                unchanged = snapshot(right.w)
                await self.apply_and_roundtrip(left, target_a, other_a, layer_a)
                self.assertEqual(snapshot(right.w), unchanged)
                unchanged = snapshot(left.w)
                await self.apply_and_roundtrip(right, target_b, other_b, layer_b)
                self.assertEqual(snapshot(left.w), unchanged)

        async def run():
            async with qt_events() as app:
                with TemporaryDirectory() as folder:
                    root = Path(folder).resolve()
                    a, b = root / "left" / "same", root / "right" / "same"
                    a.mkdir(parents=True)
                    b.mkdir(parents=True)
                    await exercise(app, a, b)

        asyncio.run(run())

    def test_real_selection_aba_and_new_manual_revision_protect_current_drawing(self):
        async def run():
            async with qt_events() as app:
                with TemporaryDirectory() as folder:
                    workspace = Path(folder).resolve()
                    async with linked_window(self, app, workspace) as peer:
                        target, other, layer, _ = await peer.variant("复核", polygon=True)
                        old = await peer.pick_circle(target)
                        query = {"scope": "drawing", "layer_state": "visible", "layer": layer,
                                 "entity_type": "CIRCLE"}
                        stale_candidate = await peer.ok("query_selection_candidates", query=query, **guard(old))
                        trial = await peer.trial(old, target["id"])
                        dialog, confirm = peer.takeback(trial)
                        # Real viewport choices, not hand-edited revision counters.
                        await peer.pick_circle(other)
                        returned = await peer.pick_circle(target)
                        self.assertEqual(returned["revision"], old["revision"])
                        self.assertGreater(returned["selection_epoch"], old["selection_epoch"])
                        before = snapshot(peer.w)
                        if (isValid(dialog) and isValid(confirm)
                                and peer.w._operation_form is dialog):
                            self.assertFalse(confirm.isEnabled())
                            confirm.click()  # old disabled control cannot apply
                        self.assertEqual(snapshot(peer.w), before)
                        await peer.denied("STALE_SELECTION", "get_document", review_selection=True,
                                          **context_arguments(old))
                        await peer.denied("STALE_SELECTION", "confirm_selection_candidates", query=query,
                                          entity_ids=[target["id"]], candidate_hash=stale_candidate["candidate_hash"],
                                          **guard(old), expected_selection_epoch=old["selection_epoch"])
                        await peer.denied("STALE_SELECTION", "validate_edit_intent", **proposal(old, target["id"]))
                        await peer.denied("STALE_SELECTION", "confirm_edit_transaction", **approval(trial))
                        if isValid(dialog) and peer.w._operation_form is dialog:
                            dialog.reject()
                            peer.app.processEvents()

                        # Build a genuine fresh review; a new manual edit and its
                        # undo keep original geometry but cannot resurrect the old revision.
                        returned = await peer.pick_circle(target)
                        trial = await peer.trial(returned, target["id"])
                        unchanged = peer.c.document.drawing
                        peer.frame()
                        await peer.draw(layer, "draw.line.mouse", [(-4, -8), (4, -8)])
                        peer.trigger("history.undo")
                        revived, items = await peer.readback()
                        self.assertEqual(peer.c.document.drawing, unchanged)
                        self.assertGreater(revived["revision"], returned["revision"])
                        await peer.denied("STALE_DOCUMENT", "confirm_edit_transaction", **approval(trial))
                        await peer.denied("STALE_DOCUMENT", "validate_edit_intent", **proposal(returned, target["id"]))
                        self.assertEqual(items[target["id"]], target)

                        # New explicit trial succeeds in reaching a real cancel button;
                        # neither cancellation nor subsequent query executes an edit.
                        fresh = await peer.pick_circle(target)
                        proposal_before = snapshot(peer.w)
                        fresh_trial = await peer.trial(fresh, target["id"])
                        cancel_dialog, _ = peer.takeback(fresh_trial)
                        cancel = cancel_dialog.findChild(QPushButton, "editTransactionCancel")
                        QTest.mouseClick(cancel, Qt.MouseButton.LeftButton)
                        peer.app.processEvents()
                        self.assertEqual(snapshot(peer.w), proposal_before)
                        await peer.denied("EDIT_PREVIEW_UNAVAILABLE", "confirm_edit_transaction",
                                          **approval(fresh_trial))
                        self.assertEqual((await peer.readback())[1][target["id"]], target)

        asyncio.run(run())
