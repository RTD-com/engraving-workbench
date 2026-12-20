"""Bounded read-only live audit of explicit island-free rectangular previews."""

import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving import cam_audit
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_pocket import SETTINGS

BORDER = [(100, -30), (160, -30), (160, 10), (100, 10)]
SPEC = SETTINGS | {"work_origin_mm": [110, -25], "stock_bounds_mm": [-10, -5, 50, 35]}


async def exercise_rectangle_audit(test, call, workspace, initial):
    guard = {"document_id": initial["document_id"], "expected_revision": initial["revision"]}
    outline = await call("create_polyline", vertices_mm=BORDER, closed=True, **guard)
    guard["expected_revision"] = outline["revision"]
    # A geometrically valid island on the same layer is not implicitly selected.
    island = await call("create_circle", center_mm=[130, -10], radius_mm=6, **guard)
    guard["expected_revision"] = island["revision"]
    before = await call("get_document")
    query = {"entity_ids": [outline["entity_id"]], "spec": SPEC, **guard}
    plan = await call("cam_preview", **query)
    test.assertEqual(plan["verification"], "analytic_2d_rectangular_clearance")
    test.assertEqual([lev["z_mm"] for lev in plan["levels"]], [-1, -2, -2.5])
    query["plan_hash"] = plan["plan_hash"]
    last = None
    for i, z in enumerate((-1, -2, -2.5)):
        for j in range(13):
            opts = query | {"level_index": i, "path_index": j}
            page = await call("cam_audit", **opts, limit=2)
            rest = await call("cam_audit", **opts, offset=page["next_offset"])
            test.assertIsNone(rest["next_offset"])
            test.assertEqual((page["path_count"], page["scan_row"], page["z_mm"]), (13, j, z))
            test.assertEqual((page["entity_id"], page["role"], page["side"], page["closed"]),
                             (outline["entity_id"], "pocket_scan", "inside", False))
            test.assertEqual(page["plan_hash"], plan["plan_hash"])
            rows = page["rows"] + rest["rows"]
            test.assertEqual([r["row_index"] for r in rows], list(range(len(rows))))
            test.assertTrue(all(r["geometry"] == "line" for r in rows))
            approach, cut, retract = rows[-3:]
            test.assertEqual([r["motion"] for r in rows[-3:]], ["approach", "cut", "retract"])
            a, b = cut["start_mm"], cut["end_mm"]
            start_x, end_x = (48, -8) if j % 2 else (-8, 48)
            test.assertAlmostEqual(a[0], start_x, places=5)
            test.assertAlmostEqual(b[0], end_x, places=5)
            test.assertAlmostEqual(a[1], -3 + j * 3, places=5)
            test.assertEqual((a[1:], b[1:]), ([a[1], z], [a[1], z]))
            test.assertAlmostEqual(page["cut_length_mm"], 56, places=5)
            test.assertEqual(approach["start_mm"], [*a[:2], 6])
            test.assertEqual(approach["end_mm"], a)
            test.assertEqual(retract["start_mm"], b)
            test.assertEqual(retract["end_mm"], [*b[:2], 6])
            if last is None:
                test.assertEqual(len(rows), 3)
            else:
                test.assertEqual(len(rows), 4)
                travel = rows[0]
                test.assertEqual((travel["motion"], travel["start_mm"], travel["end_mm"]),
                                 ("travel", last, approach["start_mm"]))
            sweep = page["stock_sweep"]
            test.assertTrue(all(value >= 0 for value in sweep["edge_margins_mm"].values()))
            test.assertAlmostEqual(sweep["swept_bounds_mm"][0], -10, places=5)
            test.assertAlmostEqual(sweep["swept_bounds_mm"][2], 50, places=5)
            last = retract["end_mm"]
    test.assertEqual(before, await call("get_document"))
    test.assertEqual((await call("cam_list", document_id=guard["document_id"]))["operations"], [])
    test.assertFalse((workspace / "pocket.cam-audit.json").exists())


class RectangleAuditTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.c = Commands()

    def assert_code(self, code, entry, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as exc:
            entry(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)

    def test_strict_mcp_reports_same_order_and_geometry_without_implicit_island(self):
        server = make_server(self.root)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, payload:
                       {"ok": True, "result": self.c.call_local(name, payload, ws)}):
                async def call(name, **options):
                    response = await server.call_tool(name, options)
                    return response.structured_content["result"]

                await exercise_rectangle_audit(self, call, self.root, self.c.get_document())
                self.assertEqual(list(self.root.iterdir()), [])

        asyncio.run(run())

    def test_only_explicit_no_island_preview(self):
        c = self.c
        eid = c.create_polyline(BORDER, True, **c.guard())["entity_id"]
        island = c.create_circle([130, -10], 6, **c.guard())["entity_id"]
        too_narrow = c.create_polyline([(100,-30),(104,-30),(104,10),(100,10)], True,
                                       **c.guard())["entity_id"]
        args = {"entity_ids": [eid], "spec": SPEC, **c.guard()}
        plan = c.cam_preview(**args)
        args["plan_hash"] = plan["plan_hash"]
        extra = {"entity_ids": [eid, island], "spec": SPEC, **c.guard()}
        island_plan = c.cam_preview(**extra)
        self.assertEqual(island_plan["verification"], "analytic_2d_circle_island_clearance")
        before = c.get_document()
        c.on_change = lambda: self.fail("audit changed the project")
        for overrides, reason in (
            ({"entity_ids": [eid, island], "plan_hash": island_plan["plan_hash"]}, "AUDIT_UNSUPPORTED"),
            ({"entity_ids": [too_narrow]}, "POCKET_CLEARANCE"),
            ({"plan_hash": "0" * 64}, "PREVIEW_MISMATCH"),
            ({"spec": SPEC | {"work_origin_mm": [110.5, -25]}}, "PREVIEW_MISMATCH"),
            ({"expected_revision": args["expected_revision"] - 1}, "STALE_DOCUMENT"),
            ({"path_index": 13}, "AUDIT_RANGE"),
            ({"offset": 3}, "AUDIT_RANGE"),
        ):
            with self.subTest(reason=reason):
                self.assert_code(reason, c.cam_audit,
                                 **(args | {"level_index": 0, "path_index": 0} | overrides))
        path = self.root / "pocket.cam-audit.json"
        self.assert_code("AUDIT_UNSUPPORTED", c.cam_export_audit_json, path,
                         **(extra | {"plan_hash": island_plan["plan_hash"]}))
        self.assert_code("AUDIT_UNSUPPORTED", cam_audit.audit_report, island_plan)
        self.assertEqual(list(self.root.iterdir()), [])
        forged = {"schema_version": 1, "scope": "offline_preview_only", "units": "mm",
                  "document_id": args["document_id"], "revision": args["expected_revision"],
                  "plan_hash": plan["plan_hash"], "mode": "pocket_raster",
                  "work_origin_mm": SPEC["work_origin_mm"], "row_count": 1, "levels": []}
        raw = json.dumps(forged).encode()
        path.write_bytes(raw)
        self.assert_code("INVALID_AUDIT_REPORT", c.cam_verify_audit_json, path)
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(c.get_document(), before)

    def test_fails_closed_on_unclear_rectangle_and_discontinuous_motions(self):
        eid = self.c.create_polyline(BORDER, True, **self.c.guard())["entity_id"]
        plan = self.c.cam_preview([eid], SPEC, **self.c.guard())
        for overrides in ({"verification": None}, {"entity_ids": None}, {"entity_ids": []}, {"entity_ids": [eid, "other"]}):
            self.assert_code("AUDIT_UNSUPPORTED", cam_audit.audit_page, plan | overrides, 0, 0, 0, 1)
            self.assert_code("AUDIT_UNSUPPORTED", cam_audit.audit_report, plan | overrides)
        copied = deepcopy(plan)
        copied["levels"][0]["paths"][0]["island_entity_ids"] = ["unexpected"]
        self.assert_code("AUDIT_GEOMETRY", cam_audit.audit_page, copied, 0, 0, 0, 1)
        copied = deepcopy(plan)
        copied["levels"][1]["paths"][0]["motions"][0]["from_mm"][2] = 5
        self.assert_code("AUDIT_DISCONTINUITY", cam_audit.audit_page, copied, 1, 0, 0, 1)
