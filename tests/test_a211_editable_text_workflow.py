"""Read/write boundaries for native lettering. All fixtures and typeface names are synthetic."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from queue import Empty, Queue
from unittest import TestCase
from unittest.mock import patch

from engraving.commands import PUBLIC_TOOLS
from engraving.document import Document, DrawingGroup, DrawingSource, IDENTITY_XY, WorkbenchError
from engraving.geometry import EditableText
import test_s17_split_convex_line_toolpath as registration
import test_a1_privacy as transport


def spec(**overrides):
    return dict(text="标牌 A\nB", anchor_mm=[-8.75, 22.5], font_family="A211 explicitly absent face",
                fallback_family=None, direction="horizontal", height_mm=4,
                letter_spacing_mm=0.125, line_spacing_mm=1.5) | overrides


class TextWorkflowTests(TestCase):
    setUp = registration.SplitConvexLineToolpathTests.setUp

    def tool(self, name, arguments):
        # FastMCP runs sync tool handlers in an anyio worker thread; dispatch
        # Commands.call_local on the test's main thread (matching real
        # LocalCommandServer on Qt's GUI thread) so QGuiApplication font checks
        # stay consistent across preview and confirm when discovered with Qt tests.
        calls = Queue()

        def forward(workspace, tool_name, tool_args):
            reply = Queue(maxsize=1)
            calls.put((workspace, tool_name, tool_args, reply))
            return reply.get()

        def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=forward):
                return asyncio.run(self.server.call_tool(name, arguments)).structured_content

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(run)
            while not future.done():
                try:
                    workspace, tool_name, tool_args, reply = calls.get(timeout=0.01)
                except Empty:
                    continue
                try:
                    result = self.c.call_local(tool_name, tool_args, workspace)
                    reply.put({"ok": True, "result": result})
                except WorkbenchError as err:
                    reply.put({"ok": False, "error": {"code": err.code, "message": str(err)}})
                except Exception as exc:
                    reply.put({"ok": False, "error": {"code": "INTERNAL_ERROR", "message": str(exc)}})
            envelope = future.result()
        self.assertTrue(envelope["ok"], envelope.get("error"))
        return envelope["result"]

    def request(self, ids=(), fields=None, **extra):
        return self.tool("preview_editable_text", {"entity_ids": list(ids), "specification": spec() if fields is None else fields,
                         "selection_epoch": self.c.document.selection_epoch, **self.c.guard(), **extra})

    def test_mcp_is_preview_only_then_local_commits_and_undo_uses_one_history(self):
        c, d = self.c, self.c.document
        original = d.drawing
        report = self.request()
        self.assertIs(d.drawing, original)
        self.assertEqual(d.revision, 0)
        self.assertTrue(report["requires_local_confirmation"])
        self.assertFalse(report["text_review"]["machining_geometry"])
        self.assertNotIn("_confirm_editable_text", PUBLIC_TOOLS)
        key, = c._confirm_editable_text(report["text_preview_id"])["entity_ids"]
        self.assertEqual(d.selection, (key,))
        self.assertEqual(c.get_entity(d.id, key)["text"], spec()["text"])
        self.assertEqual(c.get_document()["entity_counts"], {"EDITABLE_TEXT": 1})
        self.assertEqual(d.history_status["undo_steps"], 1)
        with self.assertRaises(WorkbenchError):
            c._confirm_editable_text(report["text_preview_id"])
        saved = d.drawing
        c.undo(**c.guard())
        self.assertEqual(d.drawing, original)
        c.redo(**c.guard())
        self.assertEqual(d.drawing, saved)

    def test_edit_retains_explicit_layer_identity_group_source_original_and_utf8(self):
        c = self.c
        c.create_layer("lettering", **c.guard())
        r = self.request(layer="lettering")
        key, = c._confirm_editable_text(r["text_preview_id"])["entity_ids"]
        group = DrawingGroup("g", "caption", (key,))
        source = DrawingSource("s", "workbench", "mm", "explicit", IDENTITY_XY, (key,))
        d = c.document = Document(replace(c.document.drawing, groups=(group,), sources=(source,)))
        c.select_entities([key])
        old = d.drawing
        new = spec(text="AΩ\n\n南", direction="vertical", height_mm=7.75, font_family="Unknown One",
                   fallback_family="Chosen Two", letter_spacing_mm=0.25)
        r = self.request([key], new)
        self.assertEqual(r["before"][0], old.entities[0].as_dict())
        self.assertEqual(r["result_ids"], [key])
        c._confirm_editable_text(r["text_preview_id"])
        self.assertEqual((d.drawing.groups, d.drawing.sources), ((group,), (source,)))
        self.assertEqual((d.drawing.entities[0].id, d.drawing.entities[0].layer), (key, "lettering"))
        self.assertEqual(d.drawing.entities[0].geometry.as_fields(), new)
        self.assertEqual(old.entities[0].geometry.text, spec()["text"])
        c.undo(**c.guard())
        self.assertIs(d.drawing, old)

    def test_geometry_operations_cannot_assume_text_is_a_cuttable_path(self):
        c = self.c
        key, = c._confirm_editable_text(self.request()["text_preview_id"])["entity_ids"]
        d = c.document
        start = d.drawing
        x = self.tool("review_file_exchange", c.guard())["r12"]
        self.assertFalse(x["representable"])
        self.assertIn("EDITABLE_TEXT", [row["code"] for row in x["blockers"]])
        path = self.workspace / "not-an-outline.dxf"
        for action in (lambda: c.export_dxf(path, **c.guard()), lambda: c.cam_preview([key], {}, **c.guard()),
                       lambda: c.set_contour_roles([{"entity_id":key,"role":"outline"}], **c.guard())):
            with self.assertRaises(WorkbenchError) as ctx:
                action()
            self.assertEqual(ctx.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertFalse(path.exists())
        self.assertIs(d.drawing, start)
        self.assertIsInstance(d.drawing.entities[0].geometry, EditableText)

    def test_no_silent_edits_to_non_text_locked_layer_or_lost_selection(self):
        c = self.c
        key = c.create_line([1, 2], [5, 3], **c.guard())["entity_id"]
        with self.assertRaises(WorkbenchError) as ctx:
            c.preview_editable_text([key], spec(), c.document.selection_epoch, **c.guard())
        self.assertEqual(ctx.exception.code, "UNSUPPORTED_GEOMETRY")
        with self.assertRaises(WorkbenchError) as ctx:
            c.preview_editable_text([], spec(), c.document.selection_epoch, **c.guard())
        self.assertEqual(ctx.exception.code, "STALE_SELECTION")
        c.create_layer("locked", **c.guard())
        c.update_layer("locked", locked=True, **c.guard())
        c.select_entities([])
        with self.assertRaises(WorkbenchError) as ctx:
            c.preview_editable_text([], spec(), c.document.selection_epoch, layer="locked", **c.guard())
        self.assertEqual(ctx.exception.code, "LAYER_NOT_EDITABLE")
        old = c.document.drawing
        t = self.request()["text_preview_id"]
        c.select_entities([key])
        c.select_entities([])
        with self.assertRaises(WorkbenchError):
            c._confirm_editable_text(t)
        self.assertIs(c.document.drawing, old)

    def test_duplicated_proposal_is_superseded_and_noop_or_changed_font_never_appends_history(self):
        c = self.c
        old = self.request()["text_preview_id"]
        r = self.request()
        with self.assertRaises(WorkbenchError):
            c._confirm_editable_text(old)
        snapshot = c.document.drawing
        with patch("engraving.editable_text_display.font_report", return_value=r["text_review"] | {"status":"different"}):
            with self.assertRaises(WorkbenchError) as ctx:
                c._confirm_editable_text(r["text_preview_id"])
            self.assertEqual(ctx.exception.code, "STALE_PREVIEW")
        self.assertIs(c.document.drawing, snapshot)
        t = self.request()
        key, = c._confirm_editable_text(t["text_preview_id"])["entity_ids"]
        rev = c.document.revision
        with self.assertRaises(WorkbenchError):
            c.preview_editable_text([key], spec(), c.document.selection_epoch, **c.guard())
        self.assertEqual(c.document.revision, rev)


class TextTransportTests(TestCase):
    setUpClass = classmethod(transport.PrivacyTransportTests.setUpClass.__func__)
    setUp = transport.PrivacyTransportTests.setUp
    dispatch = transport.PrivacyTransportTests.dispatch

    def test_failed_reply_drops_only_its_text_proposal_and_cannot_authorize_confirm(self):
        c = self.c
        c.select_entities([])
        def trial():
            return c.preview_editable_text([], spec(), c.document.selection_epoch, **c.guard())
        old, current = trial(), trial()
        before = transport.state(c)
        self.dispatch({"ok": True, "result": old}, short=True)
        self.assertEqual(c.review_editable_text_preview(), current)
        self.dispatch({"ok": True, "result": current}, fail=True)
        self.assertEqual(transport.state(c), before)
        with self.assertRaises(WorkbenchError):
            c._confirm_editable_text(current["text_preview_id"])
