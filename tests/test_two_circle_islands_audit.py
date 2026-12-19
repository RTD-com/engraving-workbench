"""Both original circles independently constrain every returned ideal XY cut."""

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
from test_circle_island_audit import BORDER, DEPTHS, SPEC
from test_mixed_wood_sample_roundtrip import guard

ROWS = [row for row in range(13) for _ in range(3 if 4 <= row <= 8 else 1)]
CIRCLES = (([30, 20], 6), ([47, 20], 4))


async def exercise_two_circle_islands(test, request, workspace):
    async def ok(tool, **fields):
        reply = await request(tool, **fields)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def rejects(code, tool, **fields):
        reply = await request(tool, **fields)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)

    async def current():
        return guard(await ok("get_document"))

    existing = {p.name for p in workspace.iterdir()}
    border = await ok("create_polyline", vertices_mm=BORDER, closed=True, **await current())

    async def circle(point, radius):
        return (await ok("create_circle", center_mm=point, radius_mm=radius, **await current()))["entity_id"]

    outer = border["entity_id"]
    left = await circle(*CIRCLES[0])
    right = await circle(*CIRCLES[1])
    third = await circle([18, 9], 2)
    crowding = await circle([41, 20], 4)
    work = {left: ([20, 15], 8), right: ([37, 15], 6)}
    project = workspace / "two-islands.cad.json"
    await ok("save_project_as", path=project.name, **await current())
    raw = project.read_bytes()
    doc = await ok("get_document")
    query = {"entity_ids": [right, outer, left], "spec": SPEC, **guard(doc)}
    plan = await ok("cam_preview", **query)
    test.assertEqual(plan["verification"], "analytic_2d_multiple_circle_island_clearance")
    test.assertEqual([level["z_mm"] for level in plan["levels"]], DEPTHS)
    bound = query | {"plan_hash": plan["plan_hash"]}
    previous_end, total = None, 0
    for i, level in enumerate(plan["levels"]):
        seen = Counter()
        for j, path in enumerate(level["paths"]):
            opts = bound | {"level_index": i, "path_index": j}
            page = await ok("cam_audit", **opts, limit=2 if (i, j) == (0, 11) else 32)
            actions = page["rows"]
            if page["next_offset"] is not None:
                rest = await ok("cam_audit", **opts, offset=page["next_offset"])
                test.assertIsNone(rest["next_offset"])
                test.assertEqual(rest["island_clearances"], page["island_clearances"])
                actions += rest["rows"]
            row = ROWS[j]
            test.assertEqual((page["entity_id"], page["path_count"], page["scan_row"], page["path_index"]),
                             (outer, 23, row, j))
            test.assertEqual((page["plan_hash"], page["work_origin_mm"], page["side"]),
                             (plan["plan_hash"], [10, 5], "keep_island"))
            test.assertEqual(page["island_entity_ids"], sorted(work))
            test.assertNotIn("island_entity_id", page)
            test.assertNotIn("island_clearance", page)
            test.assertEqual([m["kind"] for m in path["motions"]], [r["motion"] for r in actions])
            approach, cut, retract = actions[-3:]
            a, b = cut["start_mm"], cut["end_mm"]
            test.assertEqual((a, b), ([*path["centerline"]["start"], DEPTHS[i]],
                                      [*path["centerline"]["end"], DEPTHS[i]]))
            test.assertEqual((a[1], a[0] < b[0]), (b[1], row % 2 == 0))
            ids = [x["island_entity_id"] for x in page["island_clearances"]]
            test.assertEqual(ids, sorted(work))
            lo, hi = sorted((a[0], b[0]))
            for info in page["island_clearances"]:
                center, required = work[info["island_entity_id"]]
                distance = hypot(min(max(center[0], lo), hi) - center[0], a[1] - center[1])
                test.assertGreaterEqual(distance, required)
                test.assertEqual((info["basis"], info["island_center_mm"], info["required_center_distance_mm"]),
                                 ("ideal_circular_xy_cut_only", center, required))
                test.assertAlmostEqual(info["clearance_mm"], distance - required, places=10)
            test.assertEqual(retract["end_mm"], [*b[:2], 6])
            if previous_end is not None:
                travel = actions[0]
                test.assertEqual((travel["motion"], travel["start_mm"], travel["end_mm"]),
                                 ("travel", previous_end, approach["start_mm"]))
                test.assertEqual((travel["start_mm"][2], travel["end_mm"][2]), (6, 6))
            if seen[row]:
                gap_circle_x = ([20, 37] if row % 2 == 0 else [37, 20])[seen[row] - 1]
                test.assertLess((actions[0]["start_mm"][0] - gap_circle_x) * (a[0] - gap_circle_x), 0)
            seen[row] += 1
            previous_end = retract["end_mm"]
            total += len(actions)
        test.assertEqual(seen, Counter(ROWS))
    test.assertEqual(total, 275)

    sample = {"level_index": 0, "path_index": 11}
    reversed_input = query | {"entity_ids": [left, outer, right]}
    reordered = await ok("cam_preview", **reversed_input)
    test.assertEqual(reordered["levels"], plan["levels"])
    await rejects("PREVIEW_MISMATCH", "cam_audit", **reversed_input, **sample, plan_hash=plan["plan_hash"])
    again = await ok("cam_audit", **reversed_input, **sample, plan_hash=reordered["plan_hash"])
    test.assertEqual((again["scan_row"], again["island_entity_ids"]), (6, sorted(work)))

    triplet = query | {"entity_ids": [right, third, outer, left]}
    three = await ok("cam_preview", **triplet)
    await rejects("AUDIT_UNSUPPORTED", "cam_audit", **triplet, **sample, plan_hash=three["plan_hash"])
    await rejects("POCKET_ISLAND_CLEARANCE", "cam_preview", **(query | {"entity_ids": [left, outer, crowding]}))
    await rejects("AUDIT_UNSUPPORTED", "cam_export_audit_json", **triplet, plan_hash=three["plan_hash"],
                  output_path="three-islands.cam-audit.json")
    test.assertEqual(await ok("get_document"), doc)
    moved = await ok("move_entities", entity_ids=[left], delta_mm=[1, 0], **guard(doc))
    await rejects("STALE_DOCUMENT", "cam_audit", **bound, **sample)
    await rejects("PREVIEW_MISMATCH", "cam_audit", **(bound | guard(moved)), **sample)
    revised = await ok("cam_preview", **(query | guard(moved)))
    assert_reply = await ok("cam_audit", **(query | guard(moved)), **sample, plan_hash=revised["plan_hash"])
    test.assertEqual({r["island_entity_id"]: r["island_center_mm"] for r in assert_reply["island_clearances"]},
                     {left: [21, 15], right: [37, 15]})
    test.assertEqual(await ok("get_document"), moved)
    # Different Y centres produce all three group sizes, not just 1 and 3.
    shifted = await ok("move_entities", entity_ids=[right], delta_mm=[0, 6], **guard(moved))
    fresh = query | guard(shifted)
    variant = await ok("cam_preview", **fresh)
    counts = Counter()
    for j, path in enumerate(variant["levels"][0]["paths"]):
        page = await ok("cam_audit", **fresh, plan_hash=variant["plan_hash"], level_index=0, path_index=j)
        test.assertEqual(page["scan_row"], path["scan_row"])
        counts[page["scan_row"]] += 1
    test.assertEqual((counts[0], counts[4], counts[7]), (1, 2, 3))
    test.assertEqual(await ok("get_document"), shifted)
    test.assertEqual(project.read_bytes(), raw)
    test.assertEqual({x.name for x in workspace.iterdir()}, existing | {project.name})


class TwoCircleIslandsAuditTests(unittest.TestCase):
    def test_typed_mcp_checks_both_original_circles_and_three_segments(self):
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
                asyncio.run(exercise_two_circle_islands(self, request, workspace))

    def test_rejects_missing_evidence_or_relabelled_preview(self):
        c, preview, proof = self.fixture()
        choices = list(c.document.drawing.entities)
        self.refuses("AUDIT_UNSUPPORTED", cam_audit.two_island_evidence, preview, choices)
        self.refuses("AUDIT_UNSUPPORTED", cam_audit.audit_page, preview, 0, 0, 0, 2)
        self.refuses("AUDIT_UNSUPPORTED", cam_audit.audit_page,
                     preview | {"verification": "unknown"}, 0, 0, 0, 2, two_islands=proof)
        self.refuses("AUDIT_UNSUPPORTED", cam_audit.audit_report, preview)

    def test_rejects_missing_split_segment_wrong_plane_and_exact_intrusion(self):
        _, preview, proof = self.fixture()
        index = ROWS.index(6)
        forged = deepcopy(preview)
        path = forged["levels"][0]["paths"][index]
        end = nextafter(12., inf)
        path["centerline"]["end"][0] = end  # barely penetrates the left island's ideal cutter boundary
        path["bounds_mm"] = bounds_of(geometry_from_dict("LINE", path["centerline"])).as_dict()
        for key in ("from_mm", "to_mm"):
            path["motions"][-1][key][0] = end
        self.refuses("AUDIT_CLEARANCE", cam_audit.audit_page, forged, 0, index, 0, 2, two_islands=proof)

        broken = deepcopy(preview)
        broken["levels"][0]["paths"][index + 1]["motions"][0]["to_mm"][2] = 5
        self.refuses("AUDIT_DISCONTINUITY", cam_audit.audit_page, broken, 0, index + 1, 0, 2, two_islands=proof)
        missing = deepcopy(preview)
        missing["levels"][0]["paths"].pop(index + 1)
        self.refuses("AUDIT_GEOMETRY", cam_audit.audit_page, missing, 0, index, 0, 2, two_islands=proof)

    def fixture(self):
        c = Commands()
        e = c.create_polyline(BORDER, True, **c.guard())["entity_id"]
        i, j = [c.create_circle(center, radius, **c.guard())["entity_id"] for center, radius in CIRCLES]
        preview = c.cam_preview([j, e, i], SPEC, **c.guard())
        lookup = {e.id: e for e in c.document.drawing.entities}
        return c, preview, cam_audit.two_island_evidence(preview, [lookup[k] for k in preview["entity_ids"]])

    def refuses(self, code, entry, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as caught:
            entry(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
