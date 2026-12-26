"""Synthetic JDP framing fixtures for the read-only import diagnostic."""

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
from engraving.jdp import preflight_jdp, read_jdp
from engraving.mcp_bridge import make_server


def line_record(x=0):
    return pack("<IIHHffHffH", 0, 1, 1, 2, x, 0, 0, x + 3, 4, 0)


def unknown_composite(segment_type=91):
    # Intentionally opaque: the test validates the parent boundary, not a curve encoding.
    return pack("<IIH", 0, 1, segment_type) + b"\xDA" * 20


def drawing(rows, extra=()):
    """Build minimal framed data, independent of the reader's constants and records."""
    data = bytearray(0x118)
    data[:8] = b"JDPAINT\0"
    pack_into("<I", data, 0x14, 0x5021)
    data += pack("<III", 0, 0x120, len(rows))
    pointers = []
    for i, (name, objects) in enumerate(rows):
        data += pack("<H6IHI32sI", 0, 0, 4, 0, 1, 1, 0, i, 0, name.encode("gbk"), len(objects))
        for kind, body in objects:
            start = len(data)
            pointers.append(start)
            data += pack("<9I", kind, start + 36 + len(body), 0, 4, 0, 1, 1, 0, 0)
            data += body
    count_offset = len(data)
    data += pack("<II", len(extra), 0)
    for kind, count in extra:
        data += pack("<II", count, kind)
    pack_into("<II", data, 0x24, 0x118, count_offset)
    pack_into("<II", data, 0xE4, count_offset, 0x120)
    return data, pointers


class JdpPreflightTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "test.jdp"

    def put(self, rows, extra=()):
        data, offsets = drawing(rows, extra)
        self.source.write_bytes(data)
        return data, offsets

    def test_all_readable_matches_strict_import(self):
        self.put([("轮廓", [(1, line_record()), (3, pack("<5f", 10, 5, 2, 0, tau))]), ("", [])])
        old = self.source.read_bytes()
        result = preflight_jdp(self.source, "mm")
        strict = read_jdp(self.source, "mm")
        self.assertTrue(result["importable"])
        self.assertEqual(result["jdp_version"], "0x5021")
        self.assertEqual(result["units"], "mm")
        self.assertEqual(result["declared_layer_count"], 2)
        self.assertEqual(result["layer_count"], 1)
        self.assertEqual(result["layers"], [dict(name="轮廓", object_count=2, readable_count=2, blocked_count=0)])
        self.assertEqual(result["readable_count"], len(strict.entities))
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["issue_type_first_examples"], [])
        self.assertEqual(self.source.read_bytes(), old)

    def test_unknown_child_bounded_object_and_tail_table_are_distinct(self):
        _, offsets = self.put([
            ("源图", [(1, line_record()), (1, unknown_composite()), (1, line_record(8))]),
            ("未知记录", [(19, b"opaque framed record")]),
        ], [(17, 3)])
        info = preflight_jdp(self.source)
        self.assertFalse(info["importable"])
        self.assertEqual((info["object_count"], info["readable_count"], info["blocked_count"]), (4, 2, 2))
        self.assertEqual([(r["name"], r["readable_count"], r["blocked_count"]) for r in info["layers"]],
                         [("源图", 2, 1), ("未知记录", 0, 1)])
        tail, child, opaque = info["issues"]
        self.assertEqual(tail["category"], "declared_extra_objects")
        self.assertEqual((tail["object_type"], tail["declared_count"]), (17, 3))
        self.assertEqual((child["category"], child["object_type"], child["segment_type"], child["offset"]),
                         ("blocked_object", 1, 91, offsets[1] + 36 + 8))
        self.assertEqual((opaque["object_type"], opaque["offset"]), (19, offsets[3]))
        self.assertNotIn("segment_type", opaque)
        with self.assertRaises(WorkbenchError) as exc:
            read_jdp(self.source)
        self.assertEqual(exc.exception.code, "UNSUPPORTED_GEOMETRY")

    def test_stops_without_result_on_invalid_structure_or_version(self):
        original, offsets = self.put([("隔离", [(1, unknown_composite()), (1, line_record())])])
        version = bytearray(original)
        pack_into("<I", version, 0x14, 0x5020)
        invalid_end = bytearray(original)
        pack_into("<I", invalid_end, offsets[0] + 4, len(invalid_end) + 1)
        corrupt_following = bytearray(original)
        pack_into("<H", corrupt_following, offsets[1] + 36 + 8 + 2, 2)
        pack_into("<I", corrupt_following, offsets[1] + 36 + 8 + 4, 0x7FC00000)
        for raw, code in (
            (version, "UNSUPPORTED_JDP_VERSION"), (invalid_end, "INVALID_FILE"),
            (original[:-1], "INVALID_FILE"), (corrupt_following, "INVALID_FILE"),
        ):
            with self.subTest(code=code):
                self.source.write_bytes(raw)
                with self.assertRaises(WorkbenchError) as exc:
                    preflight_jdp(self.source)
                self.assertEqual(exc.exception.code, code)
        with self.assertRaises(WorkbenchError) as exc:
            preflight_jdp(self.source, "inch")
        self.assertEqual(exc.exception.code, "UNIT_MISMATCH")

    def test_first_by_type_locates_repeated_and_later_issues_through_mcp_core(self):
        raw, offsets = self.put([
            ("重复", [(1, unknown_composite())] * 25),
            ("较晚", [(1, unknown_composite(92)), (19, b"x"), (1, unknown_composite())]),
        ], [(19, 3), (19, 2)])
        commands = Commands()
        commands.create_line([1, 2], [3, 4], **commands.guard())
        saved = self.root / "prior.cad.json"
        commands.save_project_as(saved, **commands.guard())
        saved_bytes = saved.read_bytes()
        before = commands.get_document()
        info = commands.call_local("preflight_jdp", {"path": self.source.name}, self.root)
        self.assertFalse(info["importable"])
        self.assertEqual((info["object_count"], info["blocked_count"], info["issue_count"]), (28, 28, 30))
        self.assertEqual((len(info["issues"]), info["omitted_issue_count"], info["unlisted_type_issue_count"]),
                         (20, 10, 0))
        self.assertEqual([row["segment_type"] for row in info["issues"][2:]], [91] * 18)
        self.assertEqual(info["issue_type_counts"], [
            dict(category="declared_extra_objects", object_type=19, segment_type=None, issue_count=2),
            dict(category="blocked_object", object_type=1, segment_type=91, issue_count=26),
            dict(category="blocked_object", object_type=1, segment_type=92, issue_count=1),
            dict(category="blocked_object", object_type=19, segment_type=None, issue_count=1),
        ])
        self.assertEqual(info["issue_type_first_examples"], [
            dict(category="declared_extra_objects", object_type=19, segment_type=None, declared_count=3,
                 offset=len(raw) - 16),
            dict(category="blocked_object", object_type=1, segment_type=91, layer="重复", offset=offsets[0] + 44),
            dict(category="blocked_object", object_type=1, segment_type=92, layer="较晚", offset=offsets[25] + 44),
            dict(category="blocked_object", object_type=19, segment_type=None, layer="较晚", offset=offsets[26]),
        ])
        with self.assertRaises(WorkbenchError) as problem:
            commands.import_jdp(self.source, **commands.guard())
        self.assertEqual(problem.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertEqual(commands.get_document(), before)
        self.assertEqual(saved.read_bytes(), saved_bytes)
        self.assertEqual(self.source.read_bytes(), raw)
        self.assertEqual(set(self.root.iterdir()), {self.source, saved})

        broken = bytearray(raw)
        pack_into("<I", broken, offsets[-1] + 4, len(raw) + 1)
        self.source.write_bytes(broken)
        with self.assertRaises(WorkbenchError) as malformed:
            commands.preflight_jdp(self.source)
        self.assertEqual(malformed.exception.code, "INVALID_FILE")
        self.assertEqual(commands.get_document(), before)
        self.assertEqual(self.source.read_bytes(), broken)

    def test_limits_the_returned_list_without_under_counting(self):
        self.put([(f"L{i:02d}", [(91, b"x")]) for i in range(70)])
        r = preflight_jdp(self.source)
        self.assertEqual((r["layer_count"], r["object_count"], r["blocked_count"], r["issue_count"]), (70, 70, 70, 70))
        self.assertEqual((len(r["layers"]), r["omitted_layer_count"]), (64, 6))
        self.assertEqual((len(r["issues"]), r["omitted_issue_count"]), (20, 50))
        self.assertEqual(r["issue_type_counts"], [
            dict(category="blocked_object", object_type=91, segment_type=None, issue_count=70)])
        self.put([("MANY", [(90 + i, b"x") for i in range(35)] + [(90, b"y")])])
        r = preflight_jdp(self.source)
        self.assertEqual(len(r["issue_type_counts"]), 32)
        self.assertEqual((r["issue_type_counts"][0]["issue_count"], r["unlisted_type_issue_count"]), (2, 3))
        self.assertEqual([row["object_type"] for row in r["issue_type_first_examples"]], list(range(90, 122)))

    def test_mcp_checks_workspace_and_keeps_document_and_source_bytes(self):
        self.put([("PLAN", [(1, line_record()), (1, unknown_composite())])])
        command = Commands()
        applied = []
        command.on_change = lambda: applied.append(True)
        command.create_line([1, 2], [3, 4], **command.guard())
        project = self.root / "work.cad.json"
        command.save_project_as(project, **command.guard())
        applied.clear()
        before = command.get_document()
        original = self.source.read_bytes()
        saved = project.read_bytes()

        async def via_mcp():
            server = make_server(self.root)
            schema = next(t.input_schema for t in await server.list_tools() if t.name == "preflight_jdp")
            self.assertFalse(schema["additionalProperties"])
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, fields:
                       {"ok": True, "result": command.call_local(name, fields, ws)}) as bridge:
                answer = await server.call_tool("preflight_jdp", {"path": self.source.name})
                data = answer.structured_content["result"]
                self.assertFalse(data["importable"])
                row, = data["issue_type_first_examples"]
                self.assertEqual((row["category"], row["layer"], row["segment_type"], row["offset"]),
                                 ("blocked_object", "PLAN", 91, data["issues"][0]["offset"]))
                for invalid in ({"source_unit": "in"}, {"output_path": "something"}):
                    with self.assertRaises(ToolError):
                        await server.call_tool("preflight_jdp", {"path": self.source.name} | invalid)
                self.assertEqual(bridge.call_count, 1)

        asyncio.run(via_mcp())
        with self.assertRaises(WorkbenchError) as exc:
            command.call_local("preflight_jdp", {"path": "../outside.jdp"}, self.root)
        self.assertEqual(exc.exception.code, "PATH_OUTSIDE_WORKSPACE")
        with self.assertRaises(WorkbenchError) as exc:
            command.import_jdp(self.source, **command.guard())
        self.assertEqual(exc.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertEqual(command.get_document(), before)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(project.read_bytes(), saved)
        self.assertEqual(applied, [])
