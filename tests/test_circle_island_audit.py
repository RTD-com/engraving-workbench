"""Read-only paged verification of one original circle inside a rectangle."""

import asyncio
from collections import Counter
from copy import deepcopy
from math import hypot, inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving import cam_audit
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import bounds_of, geometry_from_dict
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_mixed_wood_sample_roundtrip import guard
from test_pocket import SETTINGS

BORDER = [[0, 0], [60, 0], [60, 40], [0, 40]]
SPEC = SETTINGS | {"work_origin_mm": [10, 5], "stock_bounds_mm": [-15, -10, 55, 40]}
DEPTHS = [-1, -2, -2.5]
SPLIT = {4, 5, 6, 7, 8}
ROWS = [row for row in range(13) for _ in range(2 if row in SPLIT else 1)]


async def exercise_circle_island_audit(test, request, workspace):
    async def ok(tool, **fields):
        reply = await request(tool, **fields)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def rejects(code, tool, **fields):
        reply = await request(tool, **fields)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)

    existing = {p.name for p in workspace.iterdir()}
    border = await ok("create_polyline", vertices_mm=BORDER, closed=True, **guard(await ok("get_document")))
    island = await ok("create_circle", center_mm=[30, 20], radius_mm=6, **guard(await ok("get_document")))
    other = await ok("create_circle", center_mm=[47, 20], radius_mm=4, **guard(await ok("get_document")))
    border_id, island_id, other_id = (item["entity_id"] for item in (border, island, other))
    project = workspace / "single-island.cad.json"
    await ok("save_project_as", path=project.name, **guard(await ok("get_document")))
    original = project.read_bytes()
    before = await ok("get_document")
    query = {"entity_ids": [island_id, border_id], "spec": SPEC, **guard(before)}
    plan = await ok("cam_preview", **query)
    test.assertEqual(plan["verification"], "analytic_2d_circle_island_clearance")
    test.assertEqual([level["z_mm"] for level in plan["levels"]], DEPTHS)
    bound = query | {"plan_hash": plan["plan_hash"]}
    previous_end, total = None, 0
    for i, layer in enumerate(plan["levels"]):
        seen = Counter()
        for j, path in enumerate(layer["paths"]):
            opts = bound | {"level_index": i, "path_index": j}
            is_paged = (i, j) == (1, 9)
            page = await ok("cam_audit", **opts, limit=2 if is_paged else 32)
            rows = page["rows"]
            if is_paged:
                test.assertEqual(page["next_offset"], 2)
                rest = await ok("cam_audit", **opts, offset=page["next_offset"])
                test.assertEqual(rest["island_clearance"], page["island_clearance"])
                test.assertIsNone(rest["next_offset"])
                rows += rest["rows"]
            else:
                test.assertIsNone(page["next_offset"])
            test.assertEqual((page["entity_id"], page["island_entity_id"]), (border_id, island_id))
            test.assertEqual((page["path_count"], page["scan_row"], page["z_mm"], page["side"]),
                             (18, ROWS[j], DEPTHS[i], "keep_island"))
            test.assertEqual((page["plan_hash"], page["work_origin_mm"]), (plan["plan_hash"], [10, 5]))
            test.assertEqual([r["row_index"] for r in rows], list(range(len(rows))))
            test.assertEqual([r["motion"] for r in rows], [m["kind"] for m in path["motions"]])
            approach, cut, retract = rows[-3:]
            a, b = cut["start_mm"], cut["end_mm"]
            lo, hi = sorted((a[0], b[0]))
            y = a[1]
            test.assertEqual((a, b), ([*path["centerline"]["start"], DEPTHS[i]],
                                      [*path["centerline"]["end"], DEPTHS[i]]))
            test.assertEqual((y, a[0] < b[0]), (b[1], ROWS[j] % 2 == 0))
            test.assertLessEqual(-8, lo)
            test.assertLessEqual(hi, 48)
            # Independent point-to-segment projection in workpiece coordinates.
            distance = hypot(min(max(20, lo), hi) - 20, y - 15)
            test.assertGreaterEqual(distance, 8)
            info = page["island_clearance"]
            test.assertEqual((info["basis"], info["island_center_mm"], info["required_center_distance_mm"]),
                             ("ideal_circular_xy_cut_only", [20, 15], 8))
            test.assertAlmostEqual(info["clearance_mm"], distance - 8, places=10)
            test.assertEqual(retract["start_mm"], b)
            test.assertEqual(retract["end_mm"], [*b[:2], 6])
            if previous_end is not None:
                travel = rows[0]
                test.assertEqual((travel["motion"], travel["start_mm"], travel["end_mm"]),
                                 ("travel", previous_end, approach["start_mm"]))
                test.assertEqual((travel["start_mm"][2], travel["end_mm"][2]), (6, 6))
            if seen[ROWS[j]]:
                test.assertIn(ROWS[j], SPLIT)
                test.assertEqual((a[1], rows[0]["start_mm"][1]), (y, y))
                test.assertLess((rows[0]["start_mm"][0] - 20) * (a[0] - 20), 0)
            seen[ROWS[j]] += 1
            previous_end = retract["end_mm"]
            total += len(rows)
        test.assertEqual(seen, Counter(ROWS))
    test.assertEqual(total, 215)

    reversed_query = query | {"entity_ids": [border_id, island_id]}
    reversed_plan = await ok("cam_preview", **reversed_query)
    test.assertEqual(reversed_plan["levels"], plan["levels"])
    opts = {"level_index": 0, "path_index": 9}
    await rejects("PREVIEW_MISMATCH", "cam_audit", **reversed_query, **opts, plan_hash=plan["plan_hash"])
    checked = await ok("cam_audit", **reversed_query, **opts, plan_hash=reversed_plan["plan_hash"])
    test.assertEqual((checked["scan_row"], checked["island_entity_id"]), (6, island_id))

    dual = query | {"entity_ids": [other_id, border_id, island_id]}
    dual_plan = await ok("cam_preview", **dual)
    test.assertEqual(dual_plan["verification"], "analytic_2d_multiple_circle_island_clearance")
    double_page = await ok("cam_audit", **dual, plan_hash=dual_plan["plan_hash"], **opts)
    test.assertNotIn("island_clearance", double_page)
    test.assertEqual(double_page["island_entity_ids"], sorted([island_id, other_id]))
    await rejects("AUDIT_UNSUPPORTED", "cam_export_audit_json", **dual, plan_hash=dual_plan["plan_hash"],
                  output_path="unsupported.cam-audit.json")
    test.assertEqual(await ok("get_document"), before)
    moved = await ok("move_entities", entity_ids=[island_id], delta_mm=[1, 0], **guard(before))
    await rejects("STALE_DOCUMENT", "cam_audit", **bound, **opts)
    await rejects("PREVIEW_MISMATCH", "cam_audit", **(bound | guard(moved)), **opts)
    after = await ok("cam_preview", **(query | guard(moved)))
    page = await ok("cam_audit", **(query | guard(moved)), plan_hash=after["plan_hash"], **opts)
    test.assertEqual(page["island_clearance"]["island_center_mm"], [21, 15])
    test.assertEqual(await ok("get_document"), moved)
    test.assertEqual({p.name for p in workspace.iterdir()}, existing | {project.name})
    test.assertEqual(project.read_bytes(), original)


class CircleIslandAuditTests(unittest.TestCase):
    def test_typed_mcp_projects_original_circle_and_leaves_drawing_unchanged(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            commands, server = Commands(), make_server(workspace)

            def dispatch(root, name, payload):
                try:
                    return {"ok": True, "result": commands.call_local(name, payload, root)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(name, **payload):
                return (await server.call_tool(name, payload)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_circle_island_audit(self, request, workspace))

    def test_payload_alone_cannot_supply_evidence_or_archive_an_island(self):
        commands, plan = self.fixture()
        source = commands.document.drawing.entities
        evidence = cam_audit.circle_island_evidence(plan, list(reversed(source)))
        for preview, proof in (
            (plan, None),
            (plan | {"verification": "unknown"}, evidence),
            (plan | {"entity_ids": [plan["entity_ids"][0]] * 2}, evidence),
        ):
            with self.subTest(preview=preview is plan, proof=proof is not None):
                self.refuses("AUDIT_UNSUPPORTED", cam_audit.audit_page, preview, 0, 0, 0, 2,
                             circle_island=proof)
        self.refuses("AUDIT_UNSUPPORTED", cam_audit.circle_island_evidence, plan, list(source))
        self.refuses("AUDIT_UNSUPPORTED", cam_audit.audit_report, plan)

    def test_exact_threshold_rejects_epsilon_intrusion_and_motion_discontinuity(self):
        commands, source = self.fixture()
        proof = cam_audit.circle_island_evidence(source, list(reversed(commands.document.drawing.entities)))
        level, index = 0, ROWS.index(6)
        tangent = deepcopy(source)
        path = tangent["levels"][level]["paths"][index]

        def retarget(end_x):
            path["centerline"]["end"][0] = end_x
            line = geometry_from_dict("LINE", path["centerline"])
            path["bounds_mm"] = bounds_of(line).as_dict()
            for endpoint in ("from_mm", "to_mm"):
                path["motions"][-1][endpoint][0] = end_x

        retarget(12.0)  # exactly 8 mm from the centre at this row
        page = cam_audit.audit_page(tangent, level, index, 0, 1, circle_island=proof)
        self.assertEqual(page["island_clearance"]["clearance_mm"], 0)
        retarget(nextafter(12.0, inf))
        self.refuses("AUDIT_CLEARANCE", cam_audit.audit_page, tangent, level, index, 0, 1, circle_island=proof)
        bad_air = deepcopy(source)
        bad_air["levels"][0]["paths"][index + 1]["motions"][0]["to_mm"][2] = 5
        self.refuses("AUDIT_DISCONTINUITY", cam_audit.audit_page, bad_air, level, index + 1, 0, 1,
                     circle_island=proof)
        bad_row = deepcopy(source)
        bad_row["levels"][0]["paths"][index + 1]["scan_row"] = 8
        self.refuses("AUDIT_GEOMETRY", cam_audit.audit_page, bad_row, level, index, 0, 1, circle_island=proof)

    def fixture(self):
        c = Commands()
        border = c.create_polyline(BORDER, True, **c.guard())["entity_id"]
        island = c.create_circle([30, 20], 6, **c.guard())["entity_id"]
        return c, c.cam_preview([island, border], SPEC, **c.guard())

    def refuses(self, code, entry, *a, **kw):
        with self.assertRaises(WorkbenchError) as caught:
            entry(*a, **kw)
        self.assertEqual(caught.exception.code, code)
