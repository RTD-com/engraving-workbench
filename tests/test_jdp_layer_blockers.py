"""Layer-scoped paged diagnostics, using only synthetic JDP framing."""

import asyncio
from math import tau
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.jdp import inspect_jdp_layer_blockers, preflight_jdp, read_jdp
from engraving.mcp_bridge import make_server
from test_jdp_preflight import drawing, line_record, unknown_composite


TOOL = "inspect_jdp_layer_blockers"


def fixture():
    # A known straight segment precedes the first unknown segment. The following
    # bytes resemble a known segment with NaN, but its boundary is not established.
    opaque_child = (pack("<II", 0, 3) + line_record()[8:] + unknown_composite(91)[8:]
                    + line_record(float("nan"))[8:])
    flagged_line = bytearray(line_record())
    pack_into("<H", flagged_line, 8 + 12, 1)
    target = ([(1, line_record()), (1, opaque_child), (1, line_record(10))]
              + [(1, unknown_composite(91))] * 20
              + [(48, b"opaque object"), (1, flagged_line),
                 (3, pack("<5f", 5, 5, 2, 0, tau))])
    rows = [("Other", [(1, unknown_composite(91))]),
            ("源图", target), ("Clear", [(1, line_record())]), ("空层", []),
            ("", []), ("", [(1, line_record())])]
    raw, offsets = drawing(rows, [(91, 9)])
    return raw, offsets, target


async def exercise_layer_blockers(test, reply, workspace):
    raw, offsets, target = fixture()
    source = workspace / "layer-fixture.jdp"
    source.write_bytes(raw)

    async def ok(tool=TOOL, **args):
        response = await reply(tool, **args)
        test.assertTrue(response["ok"], response)
        return response["result"]

    before = await ok("get_document")
    info = await ok(path=source.name, layer="源图")
    test.assertEqual((info["object_count"], info["readable_count"], info["blocked_count"]), (26, 3, 23))
    test.assertEqual((info["offset"], info["limit"], info["next_offset"]), (0, 20, 20))
    last = await ok(path=source.name, layer="源图", offset=info["next_offset"], limit=4)
    test.assertIsNone(last["next_offset"])
    test.assertEqual([x["object_index"] for x in last["blockers"]], [22, 23, 24])

    all_rows = info["blockers"] + last["blockers"]
    test.assertEqual([row["object_index"] for row in all_rows], [1, *range(3, 25)])
    for item in all_rows:
        index = item["object_index"]
        start = offsets[index + 1]  # One object in Other before the selected layer.
        length = 36 + len(target[index][1])
        test.assertEqual((item["parent_start"], item["parent_end_exclusive"], item["parent_length"]),
                         (start, start + length, length))
        test.assertEqual(item["code"], "UNSUPPORTED_GEOMETRY")
        test.assertLess(item["issue_offset"], item["parent_end_exclusive"])

    first = all_rows[0]
    test.assertEqual(first["issue_offset"], offsets[2] + 36 + 8 + 24)
    test.assertEqual((first["object_type"], first["segment_type"]), (1, None))
    test.assertIn("子段类型 91", first["message"])
    test.assertEqual((all_rows[-2]["object_type"], all_rows[-2]["segment_type"]), (None, None))
    test.assertEqual(all_rows[-2]["issue_offset"], offsets[24])
    test.assertEqual((all_rows[-1]["object_type"], all_rows[-1]["segment_type"]), (1, 1))

    other = await ok(path=source.name, layer="Other")
    test.assertEqual([row["parent_start"] for row in other["blockers"]], offsets[:1])
    test.assertEqual((other["object_count"], other["blocked_count"]), (1, 1))
    for layer, count in (("空层", 0), ("Clear", 1)):
        empty = await ok(path=source.name, layer=layer)
        test.assertEqual((empty["object_count"], empty["readable_count"], empty["blocked_count"]),
                         (count, count, 0))
        test.assertEqual(empty["blockers"], [])
        test.assertIsNone(empty["next_offset"])
    for index in (23, 24, 0xFFFFFFFF):
        past = await ok(path=source.name, layer="源图", offset=index)
        test.assertEqual((past["offset"], past["blockers"], past["next_offset"]), (index, [], None))

    for params, code in (({"layer": "other"}, "LAYER_NOT_FOUND"),
                         ({"layer": "图层5"}, "LAYER_NOT_FOUND"),
                         ({"layer": "源图", "path": "../out.jdp"}, "PATH_OUTSIDE_WORKSPACE")):
        failure = await reply(TOOL, **({"path": source.name} | params))
        test.assertFalse(failure["ok"])
        test.assertEqual(failure["error"]["code"], code)
    test.assertEqual(await ok("get_document"), before)
    test.assertEqual(source.read_bytes(), raw)


class JdpLayerBlockersTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "fixture.jdp"

    def test_pagination_workspace_and_current_document(self):
        command = Commands()
        command.create_line([1, 2], [3, 4], **command.guard())
        saved = self.root / "existing.cad.json"
        command.save_project_as(saved, **command.guard())
        before = saved.read_bytes()
        changes = []
        command.on_change = lambda: changes.append(True)

        async def reply(name, **fields):
            try:
                return dict(ok=True, result=command.call_local(name, fields, self.root))
            except WorkbenchError as error:
                return dict(ok=False, error=dict(code=error.code))

        asyncio.run(exercise_layer_blockers(self, reply, self.root))
        input_file = self.root / "layer-fixture.jdp"
        baseline = preflight_jdp(input_file)
        self.assertEqual(baseline["blocked_count"], 24)
        self.assertEqual(baseline["issue_count"], 25)
        self.assertEqual(baseline["issues"][0]["category"], "declared_extra_objects")
        with self.assertRaises(WorkbenchError) as fail:
            read_jdp(input_file)
        self.assertEqual(fail.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertEqual(saved.read_bytes(), before)
        self.assertEqual(changes, [])
        self.assertEqual({p.name for p in self.root.iterdir()}, {"existing.cad.json", "layer-fixture.jdp"})

    def test_checks_framing_even_outside_selected_layer_or_page(self):
        valid, offsets, _ = fixture()
        version = bytearray(valid)
        pack_into("<I", version, 0x14, 0x5020)
        late_boundary = bytearray(valid)
        pack_into("<I", late_boundary, offsets[25] + 4, len(valid) + 1)
        other_boundary = bytearray(valid)
        pack_into("<I", other_boundary, offsets[0] + 4, offsets[0])
        invalid_child = bytearray(valid)
        pack_into("<f", invalid_child, offsets[-1] + 36 + 8 + 4, float("nan"))
        signature = bytearray(valid)
        signature[0] = 0
        for content, code in ((version, "UNSUPPORTED_JDP_VERSION"), (signature, "INVALID_FILE"),
                              (valid[:-1], "INVALID_FILE"), (late_boundary, "INVALID_FILE"),
                              (other_boundary, "INVALID_FILE"), (invalid_child, "INVALID_FILE")):
            with self.subTest(code=code, content_type=type(content)):
                self.source.write_bytes(content)
                with self.assertRaises(WorkbenchError) as fail:
                    inspect_jdp_layer_blockers(self.source, "源图", limit=1)
                self.assertEqual(fail.exception.code, code)
                self.assertEqual(self.source.read_bytes(), content)

    def test_pagination_is_not_limited_by_preflight_caps(self):
        raw, offsets = drawing(
            [(f"L{i}", [(1, unknown_composite())]) for i in range(65)]
            + [("Target", [(1, unknown_composite())] * 65)]
        )
        self.source.write_bytes(raw)
        self.assertNotIn("Target", [row["name"] for row in preflight_jdp(self.source)["layers"]])
        first = inspect_jdp_layer_blockers(self.source, "Target", limit=64)
        self.assertEqual((first["blocked_count"], first["next_offset"], len(first["blockers"])), (65, 64, 64))
        second = inspect_jdp_layer_blockers(self.source, "Target", offset=first["next_offset"])
        self.assertEqual([r["parent_start"] for r in first["blockers"] + second["blockers"]], offsets[65:])
        self.assertIsNone(second["next_offset"])

    def test_strict_local_and_mcp_bounds(self):
        raw, _, _ = fixture()
        self.source.write_bytes(raw)
        bad = ({"offset": -1}, {"offset": 1.0}, {"offset": "1"}, {"offset": True},
               {"offset": 2**32}, {"limit": 0}, {"limit": 65}, {"limit": False},
               {"layer": ""}, {"layer": "x" * 33}, {"layer": 2}, {"layer": "源\0图"},
               {"output_path": "bad"}, {"expected_revision": 0})
        defaults = dict(path=self.source.name, layer="源图")
        command = Commands()
        for fields in bad:
            with self.subTest(fields=fields), self.assertRaises(WorkbenchError) as fail:
                command.call_local(TOOL, defaults | fields, self.root)
            self.assertEqual(fail.exception.code, "INVALID_ARGUMENT")

        async def via_mcp():
            server = make_server(self.root)
            schema = next(t.input_schema for t in await server.list_tools() if t.name == TOOL)
            self.assertEqual(set(schema["required"]), {"path", "layer"})
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(schema["properties"]["limit"]["maximum"], 64)
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, fields:
                       {"ok": True, "result": command.call_local(name, fields, ws)}) as bridge:
                result = await server.call_tool(TOOL, defaults | {"offset": 20, "limit": 3})
                self.assertEqual(result.structured_content["result"]["blocked_count"], 23)
                self.assertEqual(len(result.structured_content["result"]["blockers"]), 3)
                for fields in (*bad, {"path": 17}):
                    with self.subTest(fields=fields), self.assertRaises(ToolError):
                        await server.call_tool(TOOL, defaults | fields)
                self.assertEqual(bridge.call_count, 2)  # Good request and NUL rejected by core.

        asyncio.run(via_mcp())
