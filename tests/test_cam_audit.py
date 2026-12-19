"""Check a paged analytical view against independent synthetic geometry."""

import asyncio
from copy import deepcopy
from math import atan2, degrees, dist, fsum, pi, radians
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.cam_audit import audit_page
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_cam_direction import SPEC, shape


class CamAuditTests(unittest.TestCase):
    def test_round_rect_and_hole_keep_original_depth_and_order(self):
        c = Commands()
        ids = shape(c)
        c.on_change = lambda: self.fail("query changed the document")
        before = c.get_document()
        for direction, sign in (("clockwise", -1), ("counterclockwise", 1)):
            spec = SPEC | {"direction": direction, "start_near_mm": [0, 8]}
            args = dict(entity_ids=ids, spec=spec, **c.guard())
            preview = c.cam_preview(**args)
            previous = None
            for level, z in enumerate((-1, -2, -2.5)):
                for path, (entity, start, role, radius, sweep, cut_length) in enumerate((
                    (ids[1], [17, 20], "hole", 3, 180, 6 * pi),
                    (ids[0], [-2, 6], "outer", 8, 90, 2 * (68 + 28) + 16 * pi),
                )):
                    query = args | dict(plan_hash=preview["plan_hash"], level_index=level, path_index=path)
                    a = c.cam_audit(**query, limit=3)
                    b = c.cam_audit(**query, offset=a["next_offset"], limit=64)
                    combined = a["rows"] + b["rows"]
                    self.assertIsNone(b["next_offset"])
                    self.assertEqual(c.cam_audit(**query)["rows"], combined)
                    self.assertEqual([row["row_index"] for row in combined], list(range(a["total_rows"])))
                    self.assertEqual((a["entity_id"], a["z_mm"], a["role"], a["work_origin_mm"]),
                                     (entity, z, role, [10, -5]))
                    self.assertEqual((a["level_count"], a["path_count"]), (3, 2))
                    self.assertEqual(a["plan_hash"], preview["plan_hash"])
                    self.assertEqual(a["scope"], "offline_preview_only")
                    self.assertEqual(b["cut_length_mm"], a["cut_length_mm"])
                    moves = [row for row in combined if row["motion"] != "cut"]
                    self.assertEqual(
                        [{"kind": r["motion"], "from_mm": r["start_mm"], "to_mm": r["end_mm"]} for r in moves],
                        [r for r in preview["levels"][level]["paths"][path]["motions"] if r["kind"] != "cut"])
                    self.assertEqual([r["motion"] for r in moves],
                                     (["travel"] if previous else []) + ["approach", "retract"])
                    self.assertEqual(moves[0]["start_mm"], previous or [*start, 5])
                    previous = moves[-1]["end_mm"]
                    self.assertEqual(moves[-2]["end_mm"], [*start, z])
                    self.assertEqual(moves[-1]["start_mm"], [*start, z])
                    self.assertEqual(previous, [*start, 5])
                    for first, second in zip(combined, combined[1:]):
                        self.assertEqual(first["end_mm"], second["start_mm"])
                    cuts = [r for r in combined if r["motion"] == "cut"]
                    arcs = [r for r in cuts if r["geometry"] == "arc"]
                    self.assertEqual(len(cuts), 2 if path == 0 else 8)
                    self.assertEqual(len(arcs), 2 if path == 0 else 4)
                    self.assertTrue(all(r["start_mm"][2] == r["end_mm"][2] == z for r in cuts))
                    lengths = []
                    for r in cuts:
                        if r["geometry"] == "line":
                            lengths.append(dist(r["start_mm"], r["end_mm"]))
                            continue
                        center = r["center_mm"]
                        self.assertAlmostEqual(r["radius_mm"], radius)
                        self.assertAlmostEqual(r["sweep_deg"], sign * sweep)
                        self.assertAlmostEqual(dist(center, r["start_mm"]), radius)
                        self.assertAlmostEqual(dist(center, r["end_mm"]), radius)
                        angle = lambda p: atan2(p[1] - center[1], p[0] - center[0])
                        delta = (sign * degrees(angle(r["end_mm"]) - angle(r["start_mm"]))) % 360
                        self.assertAlmostEqual(delta, sweep)
                        lengths.append(radius * radians(delta))
                    self.assertAlmostEqual(fsum(lengths), cut_length)
                    self.assertAlmostEqual(a["cut_length_mm"], cut_length)
            self.assertEqual(c.cam_preview(**args), preview)
        self.assertEqual(c.get_document(), before)
        self.assertEqual(c.cam_list(c.document.id)["operations"], [])

    def test_on_line_with_wrap_arc_and_legacy_circle(self):
        c = Commands()
        key = c.create_arc([40, 5], [46, 7], [50, 15], **c.guard())["entity_id"]
        line = c.create_line([15, 5], [18, 9], **c.guard())["entity_id"]
        circle = c.create_circle([30, 15], 5, **c.guard())["entity_id"]
        args = dict(entity_ids=[key, line, circle], spec=SPEC | {"mode": "on_line"}, **c.guard())
        preview = c.cam_preview(**args)
        arc, straight, full = [c.cam_audit(**args, plan_hash=preview["plan_hash"], level_index=0,
                                           path_index=i) for i in range(3)]
        self.assertFalse(arc["closed"])
        for observed, wanted in zip(arc["rows"][1]["center_mm"], [30, 20, -1]):
            self.assertAlmostEqual(observed, wanted)
        self.assertAlmostEqual(arc["rows"][1]["sweep_deg"], 90)
        self.assertAlmostEqual(arc["cut_length_mm"], 5 * pi)
        self.assertEqual(straight["rows"][2], {"motion": "cut", "geometry": "line", "row_index": 2,
                                              "start_mm": [5, 10, -1], "end_mm": [8, 14, -1]})
        self.assertEqual(straight["cut_length_mm"], 5)
        self.assertTrue(full["closed"])
        self.assertEqual(full["role"], "centerline")
        self.assertEqual([r["sweep_deg"] for r in full["rows"] if r["geometry"] == "arc"], [180, 180])
        self.assertAlmostEqual(full["cut_length_mm"], 10 * pi)

    def test_invalid_range_unsupported_mode_stale_and_mismatched_plan_reject(self):
        c = Commands()
        args = dict(entity_ids=shape(c), spec=SPEC, **c.guard())
        preview = c.cam_preview(**args)
        query = args | dict(plan_hash=preview["plan_hash"], level_index=0, path_index=0)
        before = c.get_document()
        for fields, reason in (
            (dict(level_index=3), "AUDIT_RANGE"), (dict(path_index=2), "AUDIT_RANGE"),
            (dict(offset=4), "AUDIT_RANGE"), (dict(level_index=True), "INVALID_ARGUMENT"),
            (dict(path_index=0.0), "INVALID_ARGUMENT"), (dict(offset=-1), "INVALID_ARGUMENT"),
            (dict(limit=65), "INVALID_ARGUMENT"), (dict(limit=0), "INVALID_ARGUMENT"),
            (dict(plan_hash="z" * 64), "INVALID_ARGUMENT"), (dict(plan_hash="0" * 64), "PREVIEW_MISMATCH"),
            (dict(spec=SPEC | {"depth_mm": 2}), "PREVIEW_MISMATCH"),
            # Drill and round-pocket audits now exist, but a profile and hole
            # together are not a valid target selection for either one.
            (dict(spec=SPEC | {"mode": "drill_points"}), "DRILL_CIRCLE_REQUIRED"),
            (dict(spec=SPEC | {"mode": "round_pocket", "stepover_mm": 2}), "ROUND_POCKET_SELECTION"),
            (dict(spec=SPEC | {"mode": "annular_pocket", "stepover_mm": 2}), "AUDIT_UNSUPPORTED"),
            (dict(expected_revision=c.document.revision - 1), "STALE_DOCUMENT"),
        ):
            with self.subTest(fields=fields):
                with self.assertRaises(WorkbenchError) as exc:
                    c.cam_audit(**(query | fields))
                self.assertEqual(exc.exception.code, reason)
        self.assertEqual(c.get_document(), before)

    def test_a_discontinuous_preview_is_not_silently_joined(self):
        c = Commands()
        result = deepcopy(c.cam_preview(shape(c), SPEC, **c.guard()))
        result["levels"][0]["paths"][0]["motions"][-1]["from_mm"][0] += 0.001
        with self.assertRaises(WorkbenchError) as exc:
            audit_page(result, 0, 0, 0, 1)
        self.assertEqual(exc.exception.code, "AUDIT_DISCONTINUITY")

    def test_strict_mcp_read_and_local_file_unchanged(self):
        with TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            project = workspace / "test.cad.json"
            c = Commands()
            ids = shape(c)
            c.save_project_as(project, **c.guard())
            before_bytes, before = project.read_bytes(), c.get_document()
            args = dict(entity_ids=ids, spec=SPEC, **c.guard())
            query = args | dict(plan_hash=c.cam_preview(**args)["plan_hash"], level_index=1, path_index=1, limit=2)

            async def read_mcp():
                server = make_server(workspace)
                schema = next(t.input_schema for t in await server.list_tools() if t.name == "cam_audit")
                self.assertFalse(schema["additionalProperties"])
                self.assertEqual(schema["properties"]["limit"]["maximum"], 64)
                route = lambda ws, name, fields: {"ok": True, "result": c.call_local(name, fields, ws)}
                with patch("engraving.mcp_bridge.request_tool", side_effect=route) as request:
                    reply = await server.call_tool("cam_audit", query)
                    self.assertEqual(reply.structured_content["result"], c.cam_audit(**query))
                    for invalid in (dict(level_index=True), dict(limit=65), dict(unknown=1)):
                        with self.assertRaises(ToolError):
                            await server.call_tool("cam_audit", query | invalid)
                    self.assertEqual(request.call_count, 1)

            asyncio.run(read_mcp())
            self.assertEqual(project.read_bytes(), before_bytes)
            self.assertEqual(c.get_document(), before)
