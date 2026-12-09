"""Read-only, depth-by-depth audit of vertical drilling motions."""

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
from test_drill import SPEC


async def exercise_drill_audit(test, call, workspace, initial):
    guard = {"document_id": initial["document_id"], "expected_revision": initial["revision"]}
    ids = []
    for xy in ([45, 25], [20, 15]):  # deliberately reverse the expected cutting order
        created = await call("create_circle", center_mm=xy, radius_mm=2, **guard)
        ids.append(created["entity_id"])
        guard["expected_revision"] = created["revision"]
    query = {"entity_ids": ids, "spec": SPEC, **guard}
    before = await call("get_document")
    plan = await call("cam_preview", **query)
    test.assertEqual([layer["z_mm"] for layer in plan["levels"]], [-1, -2, -2.5])
    query["plan_hash"] = plan["plan_hash"]

    last = None
    for i, z in enumerate((-1, -2, -2.5)):
        for j, (x, y) in enumerate(((10, 10), (35, 20))):
            args = query | dict(level_index=i, path_index=j)
            one = await call("cam_audit", **args, limit=1)
            rest = await call("cam_audit", **args, offset=one["next_offset"])
            test.assertIsNone(rest["next_offset"])
            test.assertEqual((one["level_count"], one["path_count"], one["z_mm"]), (3, 2, z))
            test.assertEqual(one["plan_hash"], plan["plan_hash"])
            test.assertEqual((one["entity_id"], one["role"], one["closed"], one["side"]),
                             (ids[1-j], "drill_target", False, "none"))
            test.assertEqual(one["drill_xy_mm"], [x, y])
            test.assertEqual(one["footprint"], {"type": "CIRCLE", "center": [x, y], "radius": 2})
            test.assertEqual(one["cut_length_mm"], 0.0)

            above = [x, y, 6]
            bottom = [x, y, z]
            expected = ([] if last is None else [("travel", last, above)]) + [
                ("drill", above, bottom), ("retract", bottom, above)]
            rows = one["rows"] + rest["rows"]
            test.assertEqual(one["total_rows"], len(expected))
            test.assertTrue(all(r["geometry"] == "line" for r in rows))
            test.assertEqual([row["row_index"] for row in rows], list(range(len(expected))))
            test.assertEqual([(r["motion"], r["start_mm"], r["end_mm"]) for r in rows], expected)
            test.assertEqual(
                [{"kind": kind, "from_mm": a, "to_mm": b} for kind, a, b in expected],
                plan["levels"][i]["paths"][j]["motions"])
            sweep = one["stock_sweep"]
            test.assertEqual(sweep, rest["stock_sweep"])
            test.assertEqual(sweep["basis"], "ideal_circular_xy_drill_footprint")
            test.assertEqual(sweep["swept_bounds_mm"], [x-2, y-2, x+2, y+2])
            test.assertEqual(sweep["edge_margins_mm"],
                             {"left": x-2, "bottom": y-2, "right": 58-x, "top": 38-y})
            last = above

    test.assertFalse((workspace / "drilling.cam-audit.json").exists())
    test.assertEqual(await call("get_document"), before)
    test.assertEqual((await call("cam_list", document_id=guard["document_id"]))["operations"], [])


class DrillAuditTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.c = Commands()

    def set_up_hole(self, xy=(20, 15)):
        eid = self.c.create_circle(xy, 2, **self.c.guard())["entity_id"]
        return eid

    def assert_refuses(self, code, call, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as raises:
            call(*args, **kwargs)
        self.assertEqual(raises.exception.code, code)

    def test_typed_mcp_uses_same_project_and_paginates_vertical_rows(self):
        server = make_server(self.root)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda folder, name, params:
                       {"ok": True, "result": self.c.call_local(name, params, folder)}):
                async def call(name, **params):
                    reply = await server.call_tool(name, params)
                    return reply.structured_content["result"]

                await exercise_drill_audit(self, call, self.root, self.c.get_document())
                self.assertEqual(list(self.root.iterdir()), [])

        asyncio.run(run())

    def test_single_hole_has_no_artificial_travel_and_footprint_can_touch_stock(self):
        eid = self.set_up_hole((12, 15))
        query = {"entity_ids": [eid], "spec": SPEC, **self.c.guard()}
        query["plan_hash"] = self.c.cam_preview(**query)["plan_hash"]
        for i in (0, 1, 2):
            page = self.c.cam_audit(**query, level_index=i, path_index=0)
            self.assertEqual([r["motion"] for r in page["rows"]], ["drill", "retract"])
            self.assertEqual(page["stock_sweep"]["status"], "at_boundary")
            self.assertEqual(page["stock_sweep"]["edge_margins_mm"]["left"], 0)

    def test_guard_unsupported_archive_and_bad_targets_leave_no_output(self):
        eid = self.set_up_hole()
        duplicate = self.set_up_hole()
        mismatch = self.c.create_circle([25, 10], 3, **self.c.guard())["entity_id"]
        args = {"entity_ids": [eid], "spec": SPEC, **self.c.guard()}
        plan = self.c.cam_preview(**args)
        args["plan_hash"] = plan["plan_hash"]
        before = self.c.get_document()
        self.c.on_change = lambda: self.fail("read-only drill audit modified the project")
        for overrides, code in (
            ({"entity_ids": [eid, duplicate]}, "DRILL_DUPLICATE_CENTER"),
            ({"entity_ids": [mismatch]}, "DRILL_DIAMETER_MISMATCH"),
            ({"spec": SPEC | {"safety_z_mm": 4}}, "PREVIEW_MISMATCH"),
            ({"plan_hash": "0" * 64}, "PREVIEW_MISMATCH"),
            ({"expected_revision": args["expected_revision"] - 1}, "STALE_DOCUMENT"),
            ({"level_index": 3}, "AUDIT_RANGE"),
            ({"path_index": 1}, "AUDIT_RANGE"),
            ({"offset": 2}, "AUDIT_RANGE"),
        ):
            with self.subTest(code=code):
                self.assert_refuses(code, self.c.cam_audit,
                                    **(args | dict(level_index=0, path_index=0) | overrides))
        path = self.root / "drilling.cam-audit.json"
        self.assert_refuses("AUDIT_UNSUPPORTED", self.c.cam_export_audit_json, path, **args)
        self.assert_refuses("AUDIT_UNSUPPORTED", cam_audit.audit_report, plan)
        self.assertEqual(list(self.root.iterdir()), [])

        forged = {"schema_version": 1, "scope": "offline_preview_only", "units": "mm",
                  "document_id": args["document_id"], "revision": args["expected_revision"],
                  "plan_hash": plan["plan_hash"], "mode": "drill_points",
                  "work_origin_mm": SPEC["work_origin_mm"], "row_count": 2, "levels": []}
        raw = json.dumps(forged).encode()
        path.write_bytes(raw)
        with self.assertRaisesRegex(WorkbenchError, "刀路模式"):
            self.c.cam_verify_audit_json(path)
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(self.c.get_document(), before)

    def test_paging_rejects_unsafe_or_malformed_virtual_motions_instead_of_repairing(self):
        ids = [self.set_up_hole(xy) for xy in ((20, 15), (45, 25))]
        plan = self.c.cam_preview(ids, SPEC, **self.c.guard())

        def change_travel(path):
            path["motions"][0]["from_mm"][2] = 5

        def change_drill(path):
            path["motions"][1]["to_mm"][0] += 1

        def change_footprint(path):
            path["footprint"]["radius"] = 3

        for fn, code in ((change_travel, "AUDIT_DISCONTINUITY"), (change_drill, "AUDIT_DISCONTINUITY"),
                         (change_footprint, "AUDIT_GEOMETRY")):
            copy = deepcopy(plan)
            fn(copy["levels"][1]["paths"][0])
            self.assert_refuses(code, cam_audit.audit_page, copy, 1, 0, 0, 1)
        copy = deepcopy(plan)
        copy["levels"][0]["paths"][1]["motions"][-1]["to_mm"] = [35, 20, 2]
        self.assert_refuses("AUDIT_DISCONTINUITY", cam_audit.audit_page, copy, 1, 0, 0, 1)
