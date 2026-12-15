"""Exact union certificates for one current temporary dual-island L path."""
import asyncio
from dataclasses import replace
from fractions import Fraction as F
from itertools import pairwise
import json
from math import inf, nextafter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, planar_cell_union as union
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_s18_orthogonal_l_perimeter_two as geometry
from test_s22_engraving_region_preview_cells import corners
import test_s22_engraving_region_preview_points as point_checks
import test_s22_saved_planar_cell_union as saved

_TOOL = "inspect_engraving_region_preview_cell_union"


class S22TrialRegionCellUnionTests(unittest.TestCase):
    setUp = point_checks.S22EngravingRegionPreviewPointsTests.setUp
    polygon = point_checks.S22EngravingRegionPreviewPointsTests.polygon
    guard = point_checks.S22EngravingRegionPreviewPointsTests.guard
    state = point_checks.S22EngravingRegionPreviewPointsTests.state
    motions = point_checks.S22EngravingRegionPreviewPointsTests.motions
    drawn = geometry.S18OrthogonalLPerimeterTwoTests.drawn
    recipe = geometry.S18OrthogonalLPerimeterTwoTests.recipe
    decode = staticmethod(saved.S22SavedPlanarCellUnionTests.decode)
    overlap_area = staticmethod(saved.S22SavedPlanarCellUnionTests.overlap_area)
    recheck = saved.S22SavedPlanarCellUnionTests.recheck

    def scene(self, anchor=(0., 0.), signs=(1., 1.)):
        request, topology, geom = self.drawn(anchor, signs, reverse=signs[1] < 0)
        self.assertEqual(topology["s18_candidate_mode"], "orthogonal_l_perimeter_two_rectangular_islands_pocket")
        recipe = self.recipe(geom[0], (.125, -.25))
        checked = self.c.inspect_engraving_region_recipe(**request, recipe=recipe)
        return request | {"recipe": recipe, "recipe_hash": checked["recipe_hash"]}

    def registered(self, request):
        def dispatch(workspace, name, args):
            wire = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), wire)

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as call:
                answer = await make_server(self.folder).call_tool(_TOOL, request)
                call.assert_called_once()
                return answer.structured_content

        return asyncio.run(run())

    def refuse(self, code, request):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            self.c.inspect_engraving_region_preview_cell_union(**request)
        self.assertEqual(error.exception.code, code)
        wire = self.registered(request)
        self.assertEqual(wire["error"]["code"], code)
        self.assertNotIn("result", wire)
        self.assertEqual(self.state(), before)
        return error.exception

    @staticmethod
    def protected_box(samples, x, y):
        return [x-samples, y-samples, x+samples, y+samples]

    def test_actual_work_near_far_joint_proof_whole_keepouts_virtual_notch_and_thin_rim_gap(self):
        for anchor, signs in (((0., 0.), (-1., 1.)), ((731_575.625, -552_387.875), (-1., -1.))):
            with self.subTest(anchor=anchor, signs=signs):
                req = self.scene(anchor, signs)
                before = self.state()
                preview, steps = self.motions(req)
                cuts = [m for m in steps if m["motion"] == "cut"]
                safe = [m for m in steps if m["motion"] == "connect"]
                target = -1.625
                deep = [m for m in cuts if m["start_mm"][2] <= target]
                r = F(preview["tool"]["diameter_mm"])/2
                rr = r*r

                def work(x, y):
                    return anchor[0]+signs[0]*x-.125, anchor[1]+signs[1]*y+.25

                def original(x, y):
                    return (x+.125-anchor[0])*signs[0], (y-.25-anchor[1])*signs[1]

                def covers(m, cell, *, threshold=rr):
                    return all(point_checks.distance2(p, m) <= threshold for p in corners(cell))

                x, _ = work(5.5, 0.)
                rows = sorted({m["start_mm"][1] for m in deep
                               if min(m["start_mm"][0], m["end_mm"][0]) < x-1
                               and max(m["start_mm"][0], m["end_mm"][0]) > x+1})
                y0, y1 = next((u, v) for u, v in pairwise(rows) if 2.125 < v-u < 3.25)
                overlap = [x-.125, y0-.125, x+.125, y1+.125]
                self.assertFalse(any(covers(m, overlap) for m in cuts))

                protected = []
                for lx in (15.125, 52.875):
                    wx, _ = work(lx, 0.)
                    # Choose the original native strip where the real virtual
                    # connection crosses the corresponding rectangle interior.
                    y = next(m["start_mm"][1] for m in safe if m["start_mm"][1] == m["end_mm"][1]
                             and 11.875 < original(*m["start_mm"][:2])[1] < 19.5
                             and min(m["start_mm"][0], m["end_mm"][0]) < wx < max(m["start_mm"][0], m["end_mm"][0]))
                    protected.append(self.protected_box(.125, wx, y))
                self.assertEqual(protected[0][1], protected[1][1])
                self.assertTrue(all(any(covers(m, cell, threshold=F(1, 16)) for m in safe) for cell in protected))

                notch = None
                for m in safe:
                    point = [float((F(a)+F(b))/2) for a, b in zip(m["start_mm"][:2], m["end_mm"][:2], strict=True)]
                    u, v = original(*point)
                    if 33 < u < 76 and 29 < v < 62:
                        notch = self.protected_box(.125, *point)
                        self.assertTrue(covers(m, notch, threshold=F(1, 16)))
                        break
                self.assertIsNotNone(notch, "the generated moves actually cross the original omitted corner virtually")
                for cell in (*protected, notch):
                    self.assertTrue(all(point_checks.distance2(p, m) > rr for p in corners(cell) for m in cuts))

                edge_move = min(deep, key=lambda m: m["start_mm"][1])
                y = F(edge_move["start_mm"][1])
                exact_edge = y-r
                edge = float(exact_edge)
                self.assertEqual(F(edge), exact_edge)
                prior = nextafter(edge, -inf)
                xl, xr = sorted((edge_move["start_mm"][0], edge_move["end_mm"][0]))
                midx = (xl+xr)/2
                t = original(midx, prior)
                self.assertTrue(0 < t[0] < 78.5 and 0 < t[1] < 65.5
                                and (t[0] < 31.625 or t[1] < 27.25))  # Actual pocket, not its bounding box.
                thin = [midx-.125, prior, midx+.125, edge]
                tangent = [midx-.125, edge, midx+.125, edge+.25]
                self.assertTrue(covers(edge_move, tangent))
                self.assertTrue(all(point_checks.distance2((midx, prior), m) > rr for m in cuts))

                boxes = [overlap, *protected, notch, thin, tangent]
                exact_req = req | {"model_hash": preview["model_hash"], "cells_work_xy_mm": boxes, "target_z_mm": target}
                single_req = {k: v for k, v in exact_req.items() if k != "target_z_mm"}
                originals = self.c.inspect_engraving_region_preview_cells(**single_req)
                self.assertEqual(originals["cells"][0]["status"], "unknown")
                point_req = req | {"model_hash": preview["model_hash"], "points_work_xy_mm": [[midx, edge]]}
                points = self.c.inspect_engraving_region_preview_points(**point_req)
                result = self.c.inspect_engraving_region_preview_cell_union(**exact_req)
                self.assertEqual(self.registered(exact_req), {"ok": True, "result": result})
                self.assertEqual(result["scope"], "offline_engraving_region_cell_union")
                self.assertEqual([row["status"] for row in result["cells"]],
                                 ["proven_nominal", "unknown", "unknown", "unknown", "unknown", "proven_nominal"])
                self.assertGreaterEqual(len(result["cells"][0]["leaves"]), 2)
                self.assertTrue(all(leaf["witness"]["end_work_xyz_mm"][2] == -1.875
                                    for row in result["cells"] for leaf in row["leaves"]))
                self.assertFalse(any(result[k] for k in ("coverage_verified", "physical_verified", "machine_ready")))
                self.assertTrue(result["both_outer_arms_scanned"] and result["residual_material_possible"])
                self.assertEqual(result["two_sided_island_scan_verified_ids"], req["island_ids"])
                for key in ("operation_id", "island_ids", "pocket_id", "source", "frame", "stock", "tool", "verification",
                            "s14_model_hash", "region_hash", "recipe_hash", "draft_hash"):
                    self.assertEqual(result[key], preview[key], key)
                self.assertEqual(result["source_model_hash"], preview["model_hash"])
                self.assertEqual(result["union_probe_hash"], cam.canonical_digest(
                    {k: v for k, v in result.items() if k != "union_probe_hash"}))
                self.assertNotIn("steps", result)
                self.assertNotIn("frames", result)
                self.assertEqual(len(self.recheck(result, steps, exact_req)), 2)
                self.assertEqual(self.c.inspect_engraving_region_preview_cells(**single_req), originals)
                self.assertEqual(self.c.inspect_engraving_region_preview_points(**point_req), points)
                not_at_depth = self.c.inspect_engraving_region_preview_cell_union(**(exact_req | {"target_z_mm": -2.5}))
                self.assertEqual([row["unknown_reason"] for row in not_at_depth["cells"]], ["NO_CUT_AT_TARGET_DEPTH"]*6)
                self.assertEqual(self.state(), before)

    def test_invalid_source_both_region_evidence_and_bad_tail_before_scoring(self):
        req = self.scene()
        c = self.c
        operation, actual = c._engraving_region_toolpath_snapshot(**req)
        request = req | {"model_hash": actual["model_hash"], "target_z_mm": -1.25, "cells_work_xy_mm": [[30, 4, 31, 5]]}
        for change, code in (
            ({"island_ids": req["island_ids"][::-1]}, "STALE_ENGRAVING_REGION"),
            ({"island_ids": req["island_ids"][:1]*2}, "INVALID_ARGUMENT"),
            ({"region_hash": "a"*64}, "STALE_ENGRAVING_REGION"),
            ({"recipe_hash": "a"*64}, "STALE_ENGRAVING_RECIPE"),
            ({"model_hash": actual["s14_model_hash"]}, "PREVIEW_MISMATCH"),
            ({"recipe": req["recipe"] | {"mode": "orthogonal_l_perimeter_rectangular_island_pocket"}},
             "UNSUPPORTED_PLANAR_PROBE_RECIPE"),
            ({"target_z_mm": nextafter(-actual["stock"]["thickness_mm"], -inf)}, "INVALID_ARGUMENT"),
        ):
            with self.subTest(change=change):
                self.refuse(code, request | change)
        new_recipe = req["recipe"] | {"feed_mm_min": 430.}
        changed = self.c.inspect_engraving_region_recipe(
            **{k: v for k, v in req.items() if k not in ("recipe", "recipe_hash")}, recipe=new_recipe,
        )
        self.refuse("PREVIEW_MISMATCH", request | {"recipe": new_recipe, "recipe_hash": changed["recipe_hash"]})

        with patch.object(union, "certify") as solve:
            for change, code in (
                ({"both_outer_arms_scanned": False}, "INVALID_PLANAR_PLAYBACK_PATH"),
                ({"two_sided_island_scan_verified_ids": req["island_ids"][::-1]}, "INVALID_PLANAR_PLAYBACK_PATH"),
                ({"verification": "generic_cut"}, "INVALID_PLANAR_PLAYBACK_PATH"),
                ({"stock": actual["stock"] | {"thickness_mm": 1.}}, "PREVIEW_MISMATCH"),
                ({"source": actual["source"] | {"kind": "computed_offline_preview"}}, "PREVIEW_MISMATCH"),
            ):
                with (self.subTest(change=change),
                      patch.object(c, "_engraving_region_toolpath_snapshot", return_value=(operation, actual | change))):
                    self.refuse(code, request)
            last = operation.steps[-1]
            malformed = replace(operation, steps=(*operation.steps[:-1], replace(last, end=(*last.end[:2], 0.))))
            with patch.object(c, "_engraving_region_toolpath_snapshot", return_value=(malformed, actual)):
                fault = self.refuse("INVALID_PLANAR_PLAYBACK_PATH", request)
                self.assertEqual(fault.location.action_index, len(operation.steps)-1)
            modified = replace(operation, steps=(*operation.steps[:-1], replace(last, path_closed=not last.path_closed)))
            with patch.object(c, "_engraving_region_toolpath_snapshot", return_value=(modified, actual)):
                self.refuse("PREVIEW_MISMATCH", request)
            solve.assert_not_called()
        for fields in ({"destination": "not_requested.dxf"}, {"target_z_mm": True}, {"island_ids": req["island_ids"][:1]}):
            with self.subTest(fields=fields), self.assertRaises(ToolError):
                self.registered(request | fields)
        self.assertEqual(c.cam_list(c.document.id)["operations"], [])
        with self.assertRaises(WorkbenchError) as wrong_scope:
            c.inspect_planar_playback_cell_union(operation.operation_id, actual["s14_model_hash"], -1.25,
                                                request["cells_work_xy_mm"], **c.guard())
        self.assertEqual(wrong_scope.exception.code, "UNKNOWN_OPERATION")
        c.move_entities([req["island_ids"][1]], (.125, 0.), **c.guard())
        self.refuse("STALE_DOCUMENT", request)
