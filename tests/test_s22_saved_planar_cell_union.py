"""Public proof rechecker and actual registered dispatch for saved cut unions."""
import asyncio
from dataclasses import replace
from fractions import Fraction as F
from itertools import combinations
import json
from math import inf, nextafter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, planar_cell_union as union, toolpath_model
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s22_engraving_region_preview_cells import corners
from test_s22_engraving_region_preview_points import distance2
import test_s22_planar_playback as planar
import test_s22_saved_planar_cells as saved

_TOOL = "inspect_planar_playback_cell_union"


class S22SavedPlanarCellUnionTests(unittest.TestCase):
    setUp = planar.S22PlanarPlaybackTests.setUp
    state = planar.S22PlanarPlaybackTests.state

    def registered(self, request):
        def dispatch(workspace, name, args):
            wire = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), wire)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as call:
                answer = await make_server(self.root).call_tool(_TOOL, request)
                call.assert_called_once()
                return answer.structured_content

        return asyncio.run(run())

    def refuse(self, code, request):
        state = self.state()
        with self.assertRaises(WorkbenchError) as error:
            self.c.inspect_planar_playback_cell_union(**request)
        self.assertEqual(error.exception.code, code)
        self.assertEqual(self.state(), state)
        mcp = self.registered(request)
        self.assertEqual(mcp["error"]["code"], code)
        self.assertNotIn("result", mcp)
        return error.exception

    def scene(self, anchor=(0., 0.), *, second_y=9.75, gap=False):
        # Work coordinates remain large in the translated case. The intended
        # single-ULP gap is made in the actual native Y before CAM translation.
        a, b = anchor
        origin = (.125, .25)
        c = self.c
        y_second = b+second_y
        if gap:
            y_second = nextafter(y_second, inf)
        ids = [c.create_line([a+4, y], [a+20, y], **c.guard())["entity_id"] for y in (b+8., y_second)]
        ox, oy = a-origin[0], b-origin[1]
        params = planar.BASE | {"work_origin_mm": list(origin), "stock_bounds_mm": [ox, oy, ox+27, oy+24],
                                "tool_diameter_mm": 2, "depth_mm": 2.625, "max_stepdown_mm": 1.125}
        oid = planar.configured(c, ids, params, "u", thickness=4.25)
        return oid, (ox, oy)

    def request(self, oid, boxes, target=-1.75):
        hook = saved.S22SavedPlanarCellsTests.request(self, oid, boxes)
        return hook | {"target_z_mm": target}

    def steps(self, req):
        c = self.c
        oid, digest = req["operation_id"], req["model_hash"]
        page = c.read_toolpath_model_steps([oid], oid, digest, **c.guard(), limit=100)
        self.assertIsNone(page["next_offset"])
        return page["steps"]

    @staticmethod
    def decode(dyadic):
        return F(int(dyadic["numerator"]), 1 << dyadic["power_of_two_denominator"])

    @staticmethod
    def overlap_area(a, b):
        x0, y0, x1, y1 = a
        q0, r0, q1, r1 = b
        return max(F(0), min(x1, q1)-max(x0, q0)) * max(F(0), min(y1, r1)-max(y0, r0))

    def recheck(self, result, steps, request):
        # Decode the returned rational certificate, not the bisection algorithm.
        target = F(request["target_z_mm"])
        self.assertEqual(self.decode(result["target_z_dyadic"]), target)
        denominator = result["dyadic_denominator"]
        self.assertGreater(denominator, 0)
        self.assertEqual(denominator & (denominator-1), 0)
        rr = (F(result["tool"]["diameter_mm"])/2)**2
        boxes = []
        for cell in result["cells"]:
            root = tuple(map(self.decode, cell["root_bounds_dyadic"]))
            self.assertEqual(root, tuple(map(F, request["cells_work_xy_mm"][cell["index"]])))
            self.assertEqual(list(map(float, root)), cell["bounds_work_xy_mm"])
            if cell["status"] == "unknown":
                self.assertIsNotNone(cell["unknown_reason"])
                self.assertEqual(cell["leaves"], [])
                continue
            self.assertEqual(cell["status"], "proven_nominal")
            self.assertIsNone(cell["unknown_reason"])
            self.assertTrue(cell["leaves"])
            x0, y0, x1, y1 = root
            leaf_boxes = []
            for leaf in cell["leaves"]:
                u0, v0, u1, v1 = leaf["dyadic_bounds"]
                self.assertTrue(all(type(n) is int for n in (u0, v0, u1, v1)))
                self.assertTrue(0 <= u0 < u1 <= denominator and 0 <= v0 < v1 <= denominator)
                a, b, c, d = (x0+(x1-x0)*F(u0, denominator), y0+(y1-y0)*F(v0, denominator),
                              x0+(x1-x0)*F(u1, denominator), y0+(y1-y0)*F(v1, denominator))
                leaf_boxes.append((a, b, c, d))
                witness = leaf["witness"]
                action = steps[witness["action_index"]]
                self.assertEqual((action["motion"], action["type"]), ("cut", "line"))
                self.assertEqual(action["start_mm"], witness["start_work_xyz_mm"])
                self.assertEqual(action["end_mm"], witness["end_work_xyz_mm"])
                self.assertEqual(action["path_ref"], witness["path_ref"])
                self.assertEqual(action["path_ref"][0], witness["layer_index"])
                self.assertEqual(action["start_mm"][2], action["end_mm"][2])
                self.assertLessEqual(F(action["start_mm"][2]), target)
                self.assertTrue(all(distance2(p, action) <= rr for p in corners((a, b, c, d))))
            self.assertTrue(all(self.overlap_area(a, b) == 0 for a, b in combinations(leaf_boxes, 2)))
            self.assertEqual(sum(self.overlap_area(leaf, root) for leaf in leaf_boxes), (x1-x0)*(y1-y0))
            boxes.append(leaf_boxes)
        return boxes

    def test_actual_overlapping_cuts_prove_union_with_nonrepresentable_leaf_edges_near_and_far(self):
        for anchor in ((0., 0.), (652_771.125, -529_071.625)):
            with self.subTest(anchor=anchor):
                self.c = c = Commands()
                oid, (x, y) = self.scene(anchor)
                boxes = [[x+9.875, y+7.875, x+10.125, nextafter(y+9.875, inf)],
                         [x+4.5, y+7.875, x+5.25, y+8.125]]
                req = self.request(oid, boxes)
                before = self.state()
                old_req = {k: v for k, v in req.items() if k != "target_z_mm"}
                old_cells = c.inspect_planar_playback_cells(**old_req)
                self.assertEqual([row["status"] for row in old_cells["cells"]], ["unknown", "proven_nominal"])
                old_points = c.inspect_planar_playback(oid, planar.SAMPLE, **c.guard())
                result = c.inspect_planar_playback_cell_union(**req)
                self.assertEqual(self.registered(req), {"ok": True, "result": result})
                self.assertEqual(result, c.inspect_planar_playback_cell_union(**req))
                self.assertEqual([cell["status"] for cell in result["cells"]], ["proven_nominal"]*2)
                self.assertEqual([len(cell["leaves"]) for cell in result["cells"]], [2, 1])
                self.assertEqual(result["source_model_hash"], old_points["source_model_hash"])
                self.assertEqual(result["frame"], old_points["frame"])
                self.assertEqual(result["stock"], old_points["stock"])
                self.assertFalse(any(result[k] for k in ("coverage_verified", "physical_verified", "machine_ready")))
                self.assertEqual(result["union_probe_hash"], cam.canonical_digest(
                    {k: v for k, v in result.items() if k != "union_probe_hash"}))
                cuts = self.steps(req)
                decoded = self.recheck(result, cuts, req)
                self.assertEqual(len({l["witness"]["action_index"] for l in result["cells"][0]["leaves"]}), 2)
                self.assertEqual(decoded[0][0][-1], decoded[0][1][1])
                self.assertNotEqual(F(float(decoded[0][0][-1])), decoded[0][0][-1])
                valid_depths = {F(l["witness"]["start_work_xyz_mm"][-1]) for l in result["cells"][0]["leaves"]}
                self.assertTrue(all(depth <= F(req["target_z_mm"]) for depth in valid_depths))
                deep = c.inspect_planar_playback_cell_union(**(req | {"target_z_mm": -2.625}))
                self.assertNotEqual(deep["union_probe_hash"], result["union_probe_hash"])
                self.assertTrue(all(l["witness"]["start_work_xyz_mm"][2] == -2.625
                                    for cell in deep["cells"] for l in cell["leaves"]))
                self.assertEqual(c.inspect_planar_playback_cells(**old_req), old_cells)
                self.assertEqual(c.inspect_planar_playback(oid, planar.SAMPLE, **c.guard()), old_points)
                self.assertEqual(self.state(), before)

    def test_exact_tangency_then_real_one_ulp_open_gap_is_not_covered_by_corner_union(self):
        for anchor, with_gap in (((0., 0.), False), ((0., 0.), True),
                                 ((-651_111.25, 553_066.625), False), ((-651_111.25, 553_066.625), True)):
            with self.subTest(anchor=anchor, gap=with_gap):
                self.c = Commands()
                oid, (x, y) = self.scene(anchor, second_y=10., gap=with_gap)
                request = self.request(oid, [[x+11.875, y+7.875, x+12.125, y+10.125]])
                steps = self.steps(request)
                result = self.registered(request)["result"]
                cuts = [s for s in steps if s["motion"] == "cut"]
                levels = sorted({F(s["start_mm"][1]) for s in cuts})
                self.assertEqual(levels[1]-levels[0] > 2, with_gap)
                self.assertTrue(all(any(distance2(p, s) <= 1 for s in cuts) for p in corners(request["cells_work_xy_mm"][0])))
                decoded = self.recheck(result, steps, request)
                if with_gap:
                    middle = (levels[0]+levels[1])/2
                    self.assertTrue(all(distance2((F(x)+12, middle), s) > 1 for s in cuts))
                    self.assertEqual(result["cells"][0]["status"], "unknown")
                    self.assertEqual(result["cells"][0]["leaves"], [])
                    self.assertEqual(decoded, [])
                else:
                    self.assertEqual(len(decoded[0]), 2)
                    self.assertEqual(decoded[0][0][-1], levels[0]+1)
                    self.assertEqual(decoded[0][1][1], levels[1]-1)

    def test_virtual_only_and_explicit_limits_never_return_partial_leaf_proof(self):
        oid, (x, y) = self.scene(second_y=10.5)
        c = self.c
        too_far = [x+11.875, y+9.1875, x+12.125, y+9.3125]
        small = [x+8.875, y+7.875, x+9.125, y+8.125]
        req = self.request(oid, [too_far, small])
        steps = self.steps(req)
        self.assertTrue(any(s["motion"] == "connect" and all(distance2(p, s) < 1 for p in corners(too_far))
                            for s in steps))
        real = c.inspect_planar_playback_cell_union(**req)
        self.assertEqual([r["status"] for r in real["cells"]], ["unknown", "proven_nominal"])
        self.assertEqual(real["cells"][0]["leaves"], [])
        self.assertEqual(c.inspect_planar_playback_cell_union(**(req | {"target_z_mm": -4.25}))["cells"][0]["unknown_reason"],
                         "NO_CUT_AT_TARGET_DEPTH")
        self.refuse("INVALID_ARGUMENT", req | {"target_z_mm": nextafter(-4.25, -inf)})
        self.refuse("INVALID_ARGUMENT", req | {"target_z_mm": 0})
        with self.assertRaises(WorkbenchError) as error:
            c.inspect_planar_playback_cell_union(**(req | {"cells_work_xy_mm": [small]*9}))
        self.assertEqual(error.exception.code, "INVALID_ARGUMENT")
        self.refuse("PLANAR_PROBE_OUTSIDE_STOCK", req | {"cells_work_xy_mm": [small, [x-1, y+.5, x+1, y+2]]})
        for name, invalid in (("target_z_mm", True), ("target_z_mm", "-2.25"), ("destination", "not_requested.dxf"),
                              ("cells_work_xy_mm", [small]*9)):
            with self.subTest(field=name), self.assertRaises(ToolError):
                self.registered(req | {name: invalid})

        # Check caps on a cell that would otherwise get TWO witnesses; no
        # successful prefix or partial leaf list is published.
        self.c = c = Commands()
        oid, (x, y) = self.scene()
        req = self.request(oid, [[x+9.875, y+7.875, x+10.125, y+10.125]])
        for key, cap, reason in (("MAX_CUT_CHECKS", 1, "CHECK_LIMIT"), ("MAX_NODES_PER_CELL", 2, "NODE_LIMIT"),
                                 ("MAX_SPLITS", 0, "SUBDIVISION_LIMIT")):
            with self.subTest(cap=key), patch.object(union, key, cap):
                row = c.inspect_planar_playback_cell_union(**req)["cells"][0]
                self.assertEqual((row["status"], row["unknown_reason"], row["leaves"]), ("unknown", reason, []))
        with patch.object(union, "MAX_REPORT_BYTES", 8):
            self.refuse("PLANAR_CELL_UNION_REPORT_LIMIT", req)

    def test_actual_source_identity_and_all_actions_before_solving_even_first_cell(self):
        c = self.c
        oid, _ = self.scene()
        request = self.request(oid, [[11.875, 7.875, 12.125, 10.125]])
        typed, context = c._offline_toolpath_model([oid], **c.guard())
        operation, = typed.operations
        end = operation.steps[-1]
        bad = replace(end, end=(*end.end[:2], 0.))
        invalid = toolpath_model.Toolpath((replace(operation, steps=(*operation.steps[:-1], bad)),))
        altered = toolpath_model.Toolpath((replace(operation, steps=(*operation.steps[:-1],
                                                                     replace(end, path_closed=not end.path_closed))),))
        with patch.object(union, "certify") as solve:
            with patch.object(c, "_offline_toolpath_model", return_value=(invalid, context)):
                error = self.refuse("INVALID_PLANAR_PLAYBACK_PATH", request)
                self.assertEqual(error.location.action_index, len(operation.steps)-1)
            with patch.object(c, "_offline_toolpath_model", return_value=(altered, context)):
                self.refuse("PREVIEW_MISMATCH", request)
            solve.assert_not_called()
        c.cam_set_enabled(oid, False, **c.guard())
        self.refuse("STALE_DOCUMENT", request)
        self.refuse("DISABLED_OPERATION", request | c.guard())
        c.cam_set_enabled(oid, True, **c.guard())
        self.refuse("PREVIEW_MISMATCH", request | c.guard())

        _, curved = planar.S22PlanarPlaybackTests.sample(self, (0., 0.))
        curved_req = self.request(curved, request["cells_work_xy_mm"])
        points = c.inspect_planar_playback(curved, planar.SAMPLE, **c.guard())
        fault = self.refuse("UNSUPPORTED_PLANAR_CELL_MOTION", curved_req)
        self.assertEqual(self.steps(curved_req)[fault.location.action_index]["type"], "arc")
        self.assertEqual(c.inspect_planar_playback(curved, planar.SAMPLE, **c.guard()), points)
