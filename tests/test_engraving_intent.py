"""Synthetic R12 geometry and the actual read-only intent command/dispatcher."""

import asyncio
import json
from math import nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import engraving_intent
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server


TOOL = "preview_engraving_intent"


def mark(entity_id, role, **kwargs):
    return {"entity_id": entity_id, "role": role, **kwargs}


class EngravingIntentTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()

    def point_fixture(self, x, y, last_dx, last_dy):
        return self.c.create_polyline([[x, y, -0.25], [x + 8, y + 1], [x + 3, y + 7],
                                      [x + last_dx, y + last_dy]], **self.c.guard())["entity_id"]

    def refuse(self, code, call, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as error:
            call(*args, **kwargs)
        self.assertEqual(error.exception.code, code)

    def state(self):
        doc = self.c.document
        return (doc.drawing, doc.selection, doc.selection_epoch, doc.revision, doc._index, tuple(doc._history),
                tuple((p.name, p.read_bytes()) for p in self.workspace.iterdir()))

    def read(self, assignments, **kwargs):
        return self.c.preview_engraving_intent(assignments, **self.c.guard(), **kwargs)

    def test_real_r12_roles_scope_and_only_explicit_own_gap_review(self):
        drawing = ezdxf.new("R12")
        path = self.workspace / "合成两区.dxf"
        model = drawing.modelspace()
        for layer in ("台面", "纹饰"):
            drawing.layers.new(layer)
        line = model.add_polyline2d([], dxfattribs={"layer": "台面"})
        line.append_formatted_vertices([(1, 2, -0.125), (11, 3, 0), (4, 12, 0), (1.125, 2, 0)], "xyb")
        model.add_line((1.125, 2), (1, 2), dxfattribs={"layer": "台面"})  # exact competing endpoints
        frame = model.add_polyline2d([(50, 70), (63, 70), (61, 93)], dxfattribs={"layer": "纹饰"})
        frame.close()
        model.add_circle((55, 76), 1.5, dxfattribs={"layer": "纹饰"})
        model.add_line((48, 71), (64, 91), dxfattribs={"layer": "纹饰"})
        drawing.saveas(path)
        self.c.import_dxf(path, source_unit="mm", **self.c.guard())
        doc = self.c.document
        boundary, unassigned, stroke, preserved, auxiliary = (row.id for row in doc.drawing.entities)
        self.c.select_entities([unassigned])
        self.c.set_contour_roles([mark(boundary, "ignore")], **self.c.guard())
        selections = [mark(auxiliary, "ignore"), mark(preserved, "hold"), mark(stroke, "on_line"),
                      mark(boundary, "pocket", endpoint_intent="preview_close", max_gap_mm=0.125)]
        before = self.state()
        report = self.read(selections)
        a, b, c, d = report["rows"]
        self.assertEqual((a["intent_status"], b["intent_status"], c["intent_status"]),
                         ("excluded", "preserve_no_implicit_drill", "original_stroke_only"))
        self.assertTrue(c["source_closed"])  # Closed stroke remains on-line; never infers a pocket.
        self.assertIsNone(b["start_mm"])
        self.assertEqual(d["stored_contour_role"], "ignore")
        self.assertFalse(d["source_closed"])
        self.assertEqual(d["proposed_closure"], {"type": "line", "start_mm": [1.125, 2.0],
                                                "end_mm": [1.0, 2.0], "preview_only": True})
        self.assertEqual(self.c.get_entity(doc.id, boundary)["vertices"][0][2], -0.125)
        self.assertEqual((report["unassigned_count"], report["topology_verified"], report["toolpath_generated"]),
                         (1, False, False))
        self.assertEqual(self.state(), before)

    def test_exact_gap_floats_far_translation_and_nearby_objects_not_connected(self):
        almost = self.point_fixture(0, 0, 1, 2.0**-35)
        close = self.point_fixture(778_231, -432_201, 0.125, 0)
        coincident = self.point_fixture(-8, 10, 0, 0)
        preserved = self.point_fixture(-11, -17, 0.0625, 0)
        kept = self.point_fixture(-12, -18, 0.0625, 0)
        ordinary_line = self.c.create_line((2, 2), (2.125, 2), **self.c.guard())["entity_id"]
        args = [
            mark(almost, "pocket", endpoint_intent="preview_close", max_gap_mm=1),
            mark(close, "island", endpoint_intent="preview_close", max_gap_mm=0.125),
            mark(coincident, "pocket", endpoint_intent="preview_close", max_gap_mm=0.125),
            mark(preserved, "on_line", endpoint_intent="inspect_keep"),
            mark(kept, "frame"),
            mark(ordinary_line, "pocket", endpoint_intent="preview_close", max_gap_mm=0.125),
        ]
        before = self.state()
        first, far, zero, inspect, default, unsupported = self.read(args)["rows"]
        self.assertEqual(first["gap_mm"], 1.0)  # Float presentation rounds down; acceptance must not.
        self.assertEqual(first["endpoint_state"], "gap_exceeds_explicit_limit")
        self.assertIsNone(first["proposed_closure"])
        self.assertEqual(far["proposed_closure"]["start_mm"], [778_231.125, -432_201.0])
        self.assertEqual(far["proposed_closure"]["end_mm"], [778_231.0, -432_201.0])
        self.assertEqual(zero["endpoint_state"], "coincident_kept")
        self.assertFalse(zero["source_closed"])
        self.assertIsNone(zero["proposed_closure"])
        self.assertEqual(inspect["endpoint_state"], "inspect_open_kept")
        self.assertEqual(default["endpoint_state"], "open_kept")
        self.assertEqual(unsupported["endpoint_state"], "unsupported_preview_geometry")
        self.assertEqual(self.read([args[1] | {"max_gap_mm": nextafter(0.125, 0)}])["rows"][0]["endpoint_state"],
                         "gap_exceeds_explicit_limit")
        self.assertEqual(self.state(), before)

    def test_snapshot_order_partition_and_scope_refusal_no_persistence(self):
        a = self.point_fixture(0, 0, 0.125, 0)
        self.c.create_layer("隐锁层", **self.c.guard())
        b = self.c.create_circle((22, 18), 2.5, layer="隐锁层", **self.c.guard())["entity_id"]
        self.c.update_layer("隐锁层", off=True, locked=True, **self.c.guard())
        rows = [mark(b, "hold"), mark(a, "pocket", endpoint_intent="preview_close", max_gap_mm=0.25)]
        before = self.state()
        first = self.read(rows, limit=1)
        second = self.read(rows, offset=1, limit=1, draft_hash=first["draft_hash"])
        self.assertEqual((first["next_offset"], second["next_offset"], second["total"]), (1, None, 2))
        self.assertFalse(first["rows"][0]["layer_visible"])
        self.assertTrue(first["rows"][0]["layer_locked"])
        self.assertEqual(second["rows"][0]["entity_id"], a)
        self.assertEqual(second["draft_hash"], first["draft_hash"])
        self.refuse("INVALID_ARGUMENT", self.read, rows, offset=1)
        self.refuse("INVALID_ARGUMENT", self.read, rows, offset=3, draft_hash=first["draft_hash"])
        self.refuse("STALE_ENGRAVING_INTENT", self.read, list(reversed(rows)), offset=1, draft_hash=first["draft_hash"])
        self.refuse("UNKNOWN_ENTITY", self.read, [rows[0], mark("missing", "ignore")], limit=1)
        with patch.object(engraving_intent, "MAX_POINTS", 4):
            self.refuse("TOO_COMPLEX", self.read, rows, limit=1)
        self.assertEqual(self.state(), before)
        self.c.select_entities([a])
        self.c.select_entities([])
        self.assertEqual(self.read(rows)["draft_hash"], first["draft_hash"])  # Explicit IDs, not live selection.
        old = self.c.guard()
        self.c.move_entities([a], [0.25, 0.25], **self.c.guard())
        self.refuse("STALE_DOCUMENT", self.c.preview_engraving_intent, rows, **old, draft_hash=first["draft_hash"])
        self.refuse("STALE_ENGRAVING_INTENT", self.read, rows, draft_hash=first["draft_hash"])

    def test_no_implicit_default_or_partial_invalid_requests(self):
        a = self.point_fixture(0, 0, 0.125, 0)
        valid = mark(a, "pocket", endpoint_intent="preview_close", max_gap_mm=0.25)
        before = self.state()
        for args in (
            [], [valid, valid], [valid | {"shape": "cut"}], [valid | {"role": "drill"}],
            [valid | {"role": "on_line"}], [valid | {"max_gap_mm": None}], [valid | {"max_gap_mm": True}],
            [valid | {"max_gap_mm": float("nan")}], [valid | {"max_gap_mm": 0}],
            [valid | {"max_gap_mm": 99}], [valid | {"endpoint_intent": "keep"}],
            [mark(a, "pocket", endpoint_intent="preview_close")],
        ):
            with self.subTest(args=args):
                self.refuse("INVALID_ARGUMENT", self.read, args)
        self.assertEqual(self.state(), before)

    def test_actual_registered_mcp_and_local_dispatch_have_no_write_parameter(self):
        a = self.point_fixture(0, 0, 0.125, 0)
        b = self.c.create_circle((21, 31), 3, **self.c.guard())["entity_id"]
        before = self.state()
        args = {"assignments": [mark(b, "hold"), mark(a, "pocket", endpoint_intent="preview_close",
                                                     max_gap_mm=0.125)], "limit": 1, **self.c.guard()}

        def request(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def invoke():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                bridge = make_server(self.workspace)
                tools = {tool.name: tool.input_schema for tool in await bridge.list_tools()}
                self.assertFalse(tools[TOOL]["additionalProperties"])
                first = (await bridge.call_tool(TOOL, args)).structured_content["result"]
                self.assertEqual(first, self.c.preview_engraving_intent(**args))
                second_args = args | {"offset": 1, "draft_hash": first["draft_hash"]}
                second = (await bridge.call_tool(TOOL, second_args)).structured_content["result"]
                self.assertEqual(second, self.c.preview_engraving_intent(**second_args))
                with self.assertRaises(ToolError):
                    await bridge.call_tool(TOOL, args | {"output_path": "not-a-toolpath.eng"})
                with self.assertRaises(ToolError):
                    await bridge.call_tool(TOOL, args | {"assignments": [mark(a, "hold", force_close=True)]})
        asyncio.run(invoke())
        self.assertEqual(self.state(), before)
