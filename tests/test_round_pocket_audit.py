"""Hash-bound read-only audit of a single island-free circular pocket."""

import asyncio
from copy import deepcopy
from math import hypot
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving import cam_audit
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_round_pocket import SPEC


async def exercise_round_pocket_audit(test, call, workspace, initial):
    guard = {"document_id": initial["document_id"], "expected_revision": initial["revision"]}
    outer = await call("create_circle", center_mm=[30, 20], radius_mm=10, **guard)
    # A second circle on the same layer is not an implicit island.
    island = await call("create_circle", center_mm=[30, 20], radius_mm=3,
                        **(guard | {"expected_revision": outer["revision"]}))
    guard["expected_revision"] = island["revision"]
    before = await call("get_document")
    query = {"entity_ids": [outer["entity_id"]], "spec": SPEC, **guard}
    plan = await call("cam_preview", **query)
    test.assertEqual(plan["verification"], "analytic_2d_round_pocket_clearance")
    test.assertEqual([level["z_mm"] for level in plan["levels"]], [-1, -2, -2.5])
    bound = query | {"plan_hash": plan["plan_hash"]}
    previous = None
    first_layer = None
    for i, z in enumerate((-1, -2, -2.5)):
        cuts = []
        for j in range(6):
            opts = bound | {"level_index": i, "path_index": j}
            page = await call("cam_audit", **opts, limit=2)
            test.assertEqual((page["scope"], page["mode"], page["work_origin_mm"]),
                             ("offline_preview_only", "round_pocket", [10, 5]))
            test.assertEqual((page["plan_hash"], page["z_mm"], page["path_count"], page["scan_row"]),
                             (plan["plan_hash"], z, 6, j))
            test.assertEqual((page["entity_id"], page["side"], page["role"], page["closed"]),
                             (outer["entity_id"], "inside", "pocket_scan", False))
            rest = await call("cam_audit", **opts, offset=page["next_offset"])
            test.assertIsNone(rest["next_offset"])
            rows = page["rows"] + rest["rows"]
            test.assertTrue(all(r["geometry"] == "line" for r in rows))
            test.assertEqual([r["row_index"] for r in rows], list(range(len(rows))))
            test.assertEqual([r["motion"] for r in rows],
                             ([] if previous is None else ["travel"]) + ["approach", "cut", "retract"])
            approach, cut, retract = rows[-3:]
            a, b = cut["start_mm"], cut["end_mm"]
            test.assertEqual((approach["start_mm"], approach["end_mm"]), ([*a[:2], 6], a))
            test.assertEqual((retract["start_mm"], retract["end_mm"]), (b, [*b[:2], 6]))
            if previous is not None:
                test.assertEqual((rows[0]["start_mm"], rows[0]["end_mm"]),
                                 (previous, approach["start_mm"]))
            previous = retract["end_mm"]
            test.assertEqual(a[1:], b[1:])
            test.assertEqual(a[2], z)
            test.assertEqual(a[0] < b[0], j % 2 == 0)
            test.assertAlmostEqual((a[0] + b[0]) / 2, 20)
            test.assertAlmostEqual(a[1], 15 + 8 * ((2*j+1)/6 - 1), places=5)
            for x, y, _ in (a, b):
                test.assertAlmostEqual(hypot(x - 20, y - 15), 8, places=5)
                test.assertLess(hypot(x - 20, y - 15) + 2, 10)
            test.assertAlmostEqual(page["cut_length_mm"], abs(a[0] - b[0]))
            low, high = sorted((a[0], b[0]))
            stock = page["stock_sweep"]
            test.assertEqual((stock["basis"], stock["status"], stock["cutter_radius_mm"]),
                             ("ideal_circular_xy_cut_only", "inside", 2))
            test.assertEqual(stock["swept_bounds_mm"], [low - 2, a[1] - 2, high + 2, a[1] + 2])
            if cuts:
                test.assertGreater(a[1], cuts[-1][0][1])
            cuts.append((a[:2], b[:2], page["cut_length_mm"]))
        test.assertGreater(cuts[2][2], cuts[0][2])
        if first_layer is None:
            first_layer = cuts
        test.assertEqual(cuts, first_layer)
    test.assertEqual(await call("get_document"), before)
    test.assertEqual((await call("cam_list", document_id=guard["document_id"]))["operations"], [])
    test.assertFalse((workspace / "round.cam-audit.json").exists())


class RoundPocketAuditTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name).resolve()
        self.c = Commands()

    def assert_code(self, code, entry, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as exc:
            entry(*args, **kwargs)
        self.assertEqual(exc.exception.code, code)

    def test_typed_mcp_checks_chord_lengths_order_depth_and_clearance(self):
        server = make_server(self.workspace)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda workspace, name, payload:
                       {"ok": True, "result": self.c.call_local(name, payload, workspace)}):
                async def call(name, **options):
                    r = await server.call_tool(name, options)
                    return r.structured_content["result"]

                await exercise_round_pocket_audit(self, call, self.workspace, self.c.get_document())

        asyncio.run(run())

    def test_only_single_round_selection(self):
        c = self.c
        outer = c.create_circle([30, 20], 10, **c.guard())["entity_id"]
        inner = c.create_circle([30, 20], 3, **c.guard())["entity_id"]
        offset = c.create_circle([31, 20], 3, **c.guard())["entity_id"]
        line = c.create_line([10, 5], [45, 20], **c.guard())["entity_id"]
        args = {"entity_ids": [outer], "spec": SPEC, **c.guard()}
        plan = c.cam_preview(**args)
        bound = args | {"plan_hash": plan["plan_hash"]}
        before = c.get_document()
        for overrides, reason in (
            ({"plan_hash": "0" * 64}, "PREVIEW_MISMATCH"),
            ({"spec": SPEC | {"work_origin_mm": [10.5, 5]}}, "PREVIEW_MISMATCH"),
            ({"entity_ids": [outer, inner]}, "ROUND_POCKET_SELECTION"),
            ({"entity_ids": [line]}, "ROUND_POCKET_SELECTION"),
            ({"path_index": 6}, "AUDIT_RANGE"),
            ({"offset": 3}, "AUDIT_RANGE"),
        ):
            with self.subTest(overrides=overrides):
                self.assert_code(reason, c.cam_audit,
                                 **(bound | {"level_index": 0, "path_index": 0} | overrides))
        for mode, island_id in (("annular_pocket", inner), ("eccentric_pocket", offset)):
            opts = args | {"entity_ids": [outer, island_id], "spec": SPEC | {"mode": mode}}
            with self.subTest(mode=mode):
                island_plan = c.cam_preview(**opts)
                self.assertEqual(island_plan["verification"], f"analytic_2d_{mode}_clearance")
                self.assert_code("AUDIT_UNSUPPORTED", c.cam_audit, **opts, plan_hash=island_plan["plan_hash"],
                                 level_index=0, path_index=0)
                self.assert_code("AUDIT_UNSUPPORTED", cam_audit.audit_report, island_plan)
                self.assert_code("AUDIT_UNSUPPORTED", c.cam_export_audit_json,
                                 self.workspace / "round.cam-audit.json",
                                 **opts, plan_hash=island_plan["plan_hash"])
        self.assertEqual(c.get_document(), before)
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_wrong_proof_mislabeled_segment_and_broken_motion_are_rejected(self):
        c = self.c
        eid = c.create_circle([30, 20], 10, **c.guard())["entity_id"]
        plan = c.cam_preview([eid], SPEC, **c.guard())
        for change in ({"verification": "analytic_2d_annular_pocket_clearance"}, {"entity_ids": []},
                       {"entity_ids": [eid, "other"]}):
            self.assert_code("AUDIT_UNSUPPORTED", cam_audit.audit_page, plan | change, 0, 0, 0, 32)
        for change in ({"entity_id": "wrong"}, {"scan_row": 7}, {"side": "keep_island"},
                       {"island_entity_id": "unexpected"}, {"closed": True}):
            copied = deepcopy(plan)
            copied["levels"][0]["paths"][0].update(change)
            self.assert_code("AUDIT_GEOMETRY", cam_audit.audit_page, copied, 0, 0, 0, 32)
        copied = deepcopy(plan)
        centerline = copied["levels"][0]["paths"][0]["centerline"]
        centerline["start"], centerline["end"] = centerline["end"], centerline["start"]
        self.assert_code("AUDIT_GEOMETRY", cam_audit.audit_page, copied, 0, 0, 0, 32)
        copied = deepcopy(plan)
        copied["levels"][1]["paths"][0]["motions"][0]["from_mm"][2] = 5
        self.assert_code("AUDIT_DISCONTINUITY", cam_audit.audit_page, copied, 1, 0, 0, 32)

    def test_small_single_chord_remains_valid_at_each_depth(self):
        c = self.c
        eid = c.create_circle([30, 20], 3, **c.guard())["entity_id"]
        opts = {"entity_ids": [eid], "spec": SPEC, **c.guard()}
        p = c.cam_preview(**opts)
        for i in range(3):
            page = c.cam_audit(**opts, plan_hash=p["plan_hash"], level_index=i, path_index=0)
            self.assertEqual((page["path_count"], page["scan_row"], page["total_rows"]), (1, 0, 3 + bool(i)))
            cut = page["rows"][-2]
            self.assertEqual((cut["start_mm"][1], cut["end_mm"][1]), (15, 15))
            self.assertAlmostEqual(page["cut_length_mm"], 2, places=5)
