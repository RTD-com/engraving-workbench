"""Synthetic layout checks, not assertions about the roles of JDP curve flags."""

import asyncio
from math import copysign, pi
from pathlib import Path
from struct import pack, unpack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.jdp import inspect_jdp_curve_record, inspect_jdp_layer_blockers, preflight_jdp, read_jdp
from engraving.mcp_bridge import make_server
from test_jdp_preflight import drawing, line_record, unknown_composite


TOOL = "inspect_jdp_curve_record"
POINTS = ((-0.0, 7.125, 17), (3.125, -5.5, 65535), (-4.75, 9.25, 2), (19.875, -2.625, 4097))


def curve(points=POINTS):
    return pack("<HH", 3, len(points)) + b"".join(pack("<ffH", *point) for point in points)


def chain(*parts, closed=False):
    return pack("<II", closed, len(parts)) + b"".join(parts)


def arc():
    # Reverse traversal and unrelated endpoint coordinates deliberately show
    # that inspection does not join, move or discretize the neighboring arc.
    return pack("<H5f", 5, 21, 11, 4, pi / 2, -pi / 4)


def expected_points(points):
    return [dict(xy_mm=[x, y], flag_raw=flag) for x, y, flag in points]


class S06JdpCurveRecordTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.sample = self.root / "curve.jdp"

    def put(self, composite, *, mixed_layer=False, extra=()):
        objects = [(1, composite)]
        if mixed_layer:
            objects = [(3, pack("<5f", 3, 7, 2, 0, 6.283185307)), *objects, (1, line_record(9))]
        raw, offsets = drawing([("曲线层", objects)], extra)
        self.sample.write_bytes(raw)
        return raw, offsets

    def inspect(self, index=0):
        return inspect_jdp_curve_record(self.sample, "曲线层", index)

    def test_preserves_exact_file_order_flags_and_open_bit_under_reversal(self):
        for points, closed in ((POINTS, False), (POINTS[::-1], False), (POINTS, True)):
            with self.subTest(points=points, closed=closed):
                raw, (parent,) = self.put(chain(curve(points), closed=closed))
                report = self.inspect()
                self.assertEqual((report["jdp_version"], report["units"], report["format"]), ("0x5021", "mm", "JDP"))
                self.assertIs(report["closed"], closed)
                self.assertEqual(report["curve_semantics"], "unverified")
                self.assertIs(report["importable"], False)
                self.assertEqual((report["parent_start"], report["parent_end_exclusive"]),
                                 (parent, parent + 36 + 8 + 4 + 10 * len(points)))
                row, = report["segments"]
                expected = dict(segment_type=3, start_offset=parent + 44,
                                end_offset_exclusive=report["parent_end_exclusive"],
                                points=expected_points(points))
                if not closed:
                    expected["semantics_issue_offset"] = parent + 56
                self.assertEqual(row, expected)
                # Binary round-trip is an independent check on signed zero and the stored float precision.
                reencoded = b"".join(pack("<ffH", *p["xy_mm"], p["flag_raw"]) for p in row["points"])
                self.assertEqual(reencoded, raw[parent + 48:report["parent_end_exclusive"]])
                first = row["points"][0]["xy_mm"][0]
                self.assertEqual(copysign(1, first), copysign(1, points[0][0]))

    def test_retains_original_mixed_segment_boundaries_and_signed_arc_angles(self):
        line = line_record(13)[8:]
        raw, offsets = self.put(chain(line, curve(), arc(), curve(POINTS[::-1])),
                                mixed_layer=True, extra=[(19, 2)])
        report = self.inspect(1)
        self.assertEqual((report["layer"], report["object_index"], report["parent_start"]),
                         ("曲线层", 1, offsets[1]))
        rows = report["segments"]
        self.assertEqual([r["segment_type"] for r in rows], [1, 3, 5, 3])
        first = offsets[1] + 44
        sizes = [24, 44, 22, 44]
        for row, size in zip(rows, sizes, strict=True):
            self.assertEqual((row["start_offset"], row["end_offset_exclusive"]), (first, first + size))
            first += size
        self.assertEqual(first, offsets[2])
        self.assertEqual((rows[0]["start_mm"], rows[0]["end_mm"]), ([13, 0], [16, 4]))
        self.assertEqual((rows[2]["center_mm"], rows[2]["radius_mm"]), ([21, 11], 4))
        arc_start = rows[2]["start_offset"]
        self.assertEqual(rows[2]["angles_rad"], list(unpack("<ff", raw[arc_start + 14:arc_start + 22])))
        self.assertGreater(rows[2]["angles_rad"][0], rows[2]["angles_rad"][1])
        self.assertEqual(rows[3]["points"], expected_points(POINTS[::-1]))
        # A top-level object with the same numeric kind is still distinct.
        with self.assertRaisesRegex(WorkbenchError, "不是包含类型 3"):
            self.inspect(0)
        with self.assertRaisesRegex(WorkbenchError, "不含类型 3"):
            self.inspect(2)

    def test_standard_preflight_blocks_curve_but_keeps_legacy_object_count(self):
        raw, offsets = self.put(chain(curve()), mixed_layer=True)
        report = preflight_jdp(self.sample)
        self.assertEqual((report["readable_count"], report["blocked_count"], report["importable"]), (2, 1, False))
        issue, = report["issues"]
        self.assertEqual((issue["object_type"], issue["segment_type"], issue["offset"]),
                         (1, 3, offsets[1] + 56))
        blocker, = inspect_jdp_layer_blockers(self.sample, "曲线层")["blockers"]
        self.assertEqual((blocker["object_index"], blocker["segment_type"], blocker["issue_offset"]),
                         (1, 3, issue["offset"]))
        with self.assertRaisesRegex(WorkbenchError, "控制点角色未确认"):
            read_jdp(self.sample)
        self.assertEqual(self.sample.read_bytes(), raw)

    def test_damaged_children_have_localized_errors_with_no_partial_curve(self):
        hits = [
            (chain(pack("<H", 3)), 2, "INVALID_FILE"),
            (chain(pack("<HH", 3, 0)), 2, "INVALID_FILE"),
            (chain(curve()[:-1]), 2, "INVALID_FILE"),
            (chain(curve(((float("nan"), 1, 17),))), 4, "INVALID_FILE"),
            (chain(curve(((1, float("inf"), 17),))), 4, "INVALID_FILE"),
            (chain(curve(), unknown_composite(91)[8:]), len(curve()), "UNSUPPORTED_GEOMETRY"),
            (chain(curve()) + b"extra", len(curve()), "UNSUPPORTED_GEOMETRY"),
            (chain(curve(), pack("<H", 5)), len(curve()) + 2, "INVALID_FILE"),
        ]
        for composite, offset, code in hits:
            with self.subTest(offset=offset, code=code):
                raw, (parent,) = self.put(composite)
                location = f"0x{parent + 44 + offset:X}"
                for read in (self.inspect, lambda: read_jdp(self.sample)):
                    with self.assertRaisesRegex(WorkbenchError, location) as error:
                        read()
                    self.assertEqual(error.exception.code, code)
                self.assertEqual(self.sample.read_bytes(), raw)

    def test_limits_bound_data_before_allocating_or_returning_a_partial_parent(self):
        curve_a = curve(((1, 2, 0),) * 4094)
        self.put(chain(curve_a, curve(POINTS[:2])))
        self.assertEqual([len(row["points"]) for row in self.inspect()["segments"]], [4094, 2])
        _, (parent,) = self.put(chain(curve_a, curve(POINTS[:3])))
        with self.assertRaisesRegex(WorkbenchError, f"0x{parent + 44 + len(curve_a) + 2:X}"):
            self.inspect()
        _, (parent,) = self.put(chain(curve(), *([line_record()[8:]] * 512)))
        with self.assertRaisesRegex(WorkbenchError, f"0x{parent + 44:X}.*512"):
            self.inspect()

    def test_selects_exact_layer_and_index_and_validates_later_container(self):
        raw, offsets = self.put(chain(curve()), mixed_layer=True)
        for layer, index, code in (("曲线层 ", 1, "LAYER_NOT_FOUND"), ("曲线层", 99, "OBJECT_NOT_FOUND"),
                                   ("曲线层", True, "INVALID_ARGUMENT"), ("坏\0层", 1, "INVALID_ARGUMENT")):
            with self.subTest(layer=layer, index=index), self.assertRaises(WorkbenchError) as fail:
                inspect_jdp_curve_record(self.sample, layer, index)
            self.assertEqual(fail.exception.code, code)
        damaged = bytearray(raw)
        damaged[offsets[-1] + 4:offsets[-1] + 8] = pack("<I", len(raw) + 10)
        self.sample.write_bytes(damaged)
        with self.assertRaisesRegex(WorkbenchError, f"0x{offsets[-1]:X}"):
            self.inspect(1)

    def test_mcp_uses_shared_workspace_guard_and_keeps_document_disk_and_history(self):
        raw, _ = self.put(chain(curve()), mixed_layer=True)
        command = Commands()
        changes = []
        command.create_line([2, 1], [5, 7], **command.guard())
        project = self.root / "current.cad.json"
        command.save_project_as(project, **command.guard())
        before = command.get_document()
        saved = project.read_bytes()
        command.on_change = lambda: changes.append(True)
        fields = dict(path=self.sample.name, layer="曲线层", object_index=1)
        pure = self.inspect(1)

        async def through_mcp():
            server = make_server(self.root)
            schema = next(t.input_schema for t in await server.list_tools() if t.name == TOOL)
            self.assertEqual(set(schema["required"]), set(fields))
            self.assertFalse(schema["additionalProperties"])
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda workspace, tool, data:
                       {"ok": True, "result": command.call_local(tool, data, workspace)}) as bridge:
                response = await server.call_tool(TOOL, fields)
                self.assertEqual(response.structured_content["result"], pure)
                for invalid in ({"object_index": "1"}, {"object_index": 1.0}, {"object_index": True},
                                {"object_index": -1}, {"object_index": 2**32}, {"output_path": "bad"}):
                    with self.subTest(invalid=invalid), self.assertRaises(ToolError):
                        await server.call_tool(TOOL, fields | invalid)
                self.assertEqual(bridge.call_count, 1)

        asyncio.run(through_mcp())
        with self.assertRaises(WorkbenchError) as fail:
            command.call_local(TOOL, fields | {"path": "../outside.jdp"}, self.root)
        self.assertEqual(fail.exception.code, "PATH_OUTSIDE_WORKSPACE")
        with self.assertRaises(WorkbenchError):
            command.import_jdp(self.sample, **command.guard())
        self.assertEqual(command.get_document(), before)
        self.assertEqual(project.read_bytes(), saved)
        self.assertEqual(self.sample.read_bytes(), raw)
        self.assertEqual(changes, [])
        self.assertEqual(set(self.root.iterdir()), {self.sample, project})

    def test_legacy_mixed_geometry_keeps_true_arc_and_reopens_without_new_schema(self):
        # Explicit connected quarter arc and tangent line; expected line length
        # and bulge are outside the parser, and native storage must not change either.
        bend = pack("<H5f", 5, 0, 0, 4, 0, pi / 2)
        line = pack("<HHffHffH", 1, 2, 0, 4, 0, -9, 4, 0)
        self.put(chain(bend, line), mixed_layer=True)
        commands = Commands()
        self.assertTrue(preflight_jdp(self.sample)["importable"])
        commands.import_jdp(self.sample, **commands.guard())
        geom = commands.document.drawing.entities[1].geometry
        self.assertFalse(geom.closed)
        self.assertAlmostEqual(geom.vertices[0].bulge, 2**0.5 - 1, places=7)
        self.assertEqual(geom.vertices[1].xy, (0, 4))
        self.assertEqual(geom.vertices[-1].xy, (-9, 4))
        self.assertEqual(geom.vertices[-1].x - geom.vertices[1].x, -9)
        native = self.root / "legacy.cad.json"
        commands.save_project_as(native, **commands.guard())
        reopened = Commands()
        reopened.open_project(native, **reopened.guard())
        self.assertEqual(reopened.document.drawing.entities, commands.document.drawing.entities)
