"""Offline whole-cell evidence from one exact, current dual-L S18 preview."""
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

from engraving import cam, planar_playback, relief_playback
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_s18_orthogonal_l_perimeter_two as geometry
import test_s22_engraving_region_preview_points as shared

_TOOL = "inspect_engraving_region_preview_cells"


def corners(box):
    x0, y0, x1, y1 = box
    return ((x0, y0), (x0, y1), (x1, y0), (x1, y1))


class S22EngravingRegionPreviewCellsTests(unittest.TestCase):
    setUp = shared.S22EngravingRegionPreviewPointsTests.setUp
    polygon = shared.S22EngravingRegionPreviewPointsTests.polygon
    guard = shared.S22EngravingRegionPreviewPointsTests.guard
    state = shared.S22EngravingRegionPreviewPointsTests.state
    motions = shared.S22EngravingRegionPreviewPointsTests.motions
    drawn = geometry.S18OrthogonalLPerimeterTwoTests.drawn
    recipe = geometry.S18OrthogonalLPerimeterTwoTests.recipe

    def scene(self, anchor=(0., 0.), orient=(1., 1.), origin=(.125, -.25)):
        context, _, geometry = self.drawn(anchor, orient, reverse=orient[1] < 0)
        recipe = self.recipe(geometry[0], origin)
        checked = self.c.inspect_engraving_region_recipe(**context, recipe=recipe)
        return context | {"recipe": recipe, "recipe_hash": checked["recipe_hash"]}

    def request(self, **kwargs):
        spec = self.scene(**kwargs)
        source = self.c.preview_engraving_region_toolpath(**spec, limit=1)
        return spec | {"model_hash": source["model_hash"], "cells_work_xy_mm": [[30, 4, 31, 5]]}

    def registered(self, request):
        def dispatch(workspace, name, args):
            raw = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), raw)

        async def call():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as service:
                answer = await make_server(self.folder).call_tool(_TOOL, request)
                service.assert_called_once()
                return answer.structured_content

        return asyncio.run(call())

    def refuse(self, code, req):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            self.c.inspect_engraving_region_preview_cells(**req)
        self.assertEqual(error.exception.code, code)
        self.assertEqual(self.state(), before)
        wire = self.registered(req)
        self.assertEqual(wire["error"]["code"], code)
        self.assertNotIn("result", wire)
        return error.exception

    def test_whole_cells_use_one_deepest_finite_cut_in_near_and_far_work_frames(self):
        for a, signs in (((0., 0.), (1., 1.)), ((737_259.625, -560_834.875), (-1., -1.))):
            with self.subTest(anchor=a, orientation=signs):
                req = self.scene(a, signs)
                old_source, motions = self.motions(req)
                self.assertEqual(old_source["frame"]["origin_drawing_xy_mm"], [.125, -.25])
                depth = min(m["end_mm"][2] for m in motions if m["motion"] == "cut")
                all_cuts = [m for m in motions if m["motion"] == "cut"]
                deepest = [m for m in all_cuts if m["end_mm"][2] == depth]
                radius2 = (F(old_source["tool"]["diameter_mm"])/2)**2

                def work(x, y):
                    return a[0]+signs[0]*x-.125, a[1]+signs[1]*y+.25

                def box(x, y, half=.25):
                    xx, yy = work(x, y)
                    return [xx-half, yy-half, xx+half, yy+half]

                def covers(step, cell):
                    return all(shared.distance2(xy, step) <= radius2 for xy in corners(cell))

                # Follow a tall, ample cutting arm across adjacent scan rows.
                # All four far corners are hit in the original point probe but
                # require different spans. A narrow box in the overlap proves
                # the first witness tie on the exact same deepest layer.
                x, _ = work(5.5, 0.)
                rows = sorted({m["start_mm"][1] for m in deepest
                               if min(m["start_mm"][0], m["end_mm"][0]) < x-1
                               and max(m["start_mm"][0], m["end_mm"][0]) > x+1})
                y0, y1 = next((u, v) for u, v in pairwise(rows) if 2.125 < v-u < 3.25)
                joint = [x-.125, y0-.125, x+.125, y1+.125]
                together = [x-.125, (y0+y1)/2-.125, x+.125, (y0+y1)/2+.125]
                self.assertTrue(all(any(shared.distance2(xy, step) <= radius2 for step in deepest)
                                    for xy in corners(joint)))
                self.assertFalse(any(covers(m, joint) for m in all_cuts))
                self.assertGreaterEqual(sum(covers(m, together) for m in deepest), 2)

                # Exact exposed cutter boundary of an outermost cut row;
                # choose the work Y facing the uncut stock margin.
                extreme = min(deepest, key=lambda m: m["start_mm"][1])
                xl, xr = sorted((extreme["start_mm"][0], extreme["end_mm"][0]))
                y = extreme["start_mm"][1]
                edge_y = y-2
                self.assertEqual(F(y)-F(edge_y), 2)
                xmid = (xl+xr)/2
                tangent = [xmid-.125, edge_y, xmid+.125, edge_y+.5]
                outside = [xmid-.125, nextafter(edge_y, -inf), xmid+.125, edge_y+.5]
                self.assertTrue(covers(extreme, tangent))
                self.assertFalse(any(covers(m, outside) for m in all_cuts))

                # Outside the finite endpoint but within the infinite line's
                # radius: a too-wide L-hole-side box must stay unknown.
                endpoint = [xr+1.25, y-1.625, xr+1.375, y-1.5]
                cells = [joint, together, tangent, outside, box(17, 14), box(51, 15), box(64, 42),
                         box(10, 45), box(72, 14), box(33, 15), endpoint]
                left, low, right, high = old_source["stock"]["bounds_work_mm"]
                self.assertTrue(all(left <= x0 < x1 <= right and low <= y0 < y1 <= high
                                    for x0, y0, x1, y1 in cells))
                points_req = req | {"model_hash": old_source["model_hash"], "points_work_xy_mm": list(map(list, corners(joint)))}
                cell_req = req | {"model_hash": old_source["model_hash"], "cells_work_xy_mm": cells}
                before = self.state()
                original_points = self.c.inspect_engraving_region_preview_points(**points_req)
                self.assertTrue(all(p["status"] == "lowered" for p in original_points["frames"][-1]["samples"]))
                actual = self.c.inspect_engraving_region_preview_cells(**cell_req)
                self.assertEqual(self.registered(cell_req), {"ok": True, "result": actual})
                self.assertEqual(self.c.inspect_engraving_region_preview_points(**points_req), original_points)
                self.assertEqual(self.state(), before)
                self.assertEqual(actual["source"], old_source["source"])
                self.assertEqual(actual["source_model_hash"], old_source["model_hash"])
                self.assertEqual(actual["s14_model_hash"], old_source["s14_model_hash"])
                self.assertEqual(actual["frame"], old_source["frame"])
                self.assertEqual(actual["island_ids"], req["island_ids"])
                self.assertEqual(actual["two_sided_island_scan_verified_ids"], req["island_ids"])
                self.assertFalse(any(actual[k] for k in ("coverage_verified", "physical_verified", "machine_ready")))
                self.assertNotIn("steps", actual)
                self.assertEqual(actual["cut_action_count"], len(all_cuts))
                self.assertEqual(actual["max_corner_action_checks"], 4*len(cells)*len(all_cuts))
                for index, (cell, row) in enumerate(zip(cells, actual["cells"], strict=True)):
                    found = [m for m in all_cuts if covers(m, cell)]
                    expected = min(found, key=lambda m: (m["end_mm"][2], m["index"])) if found else None
                    self.assertEqual(row, {
                        "index": index, "bounds_work_xy_mm": cell,
                        "status": "proven_nominal" if expected else "unknown",
                        "z_mm": expected["end_mm"][2] if expected else None,
                        "witness": ({"layer_index": expected["path_ref"][0], "path_ref": expected["path_ref"],
                                     "action_index": expected["index"]} if expected else None),
                    })
                self.assertEqual([c["status"] for c in actual["cells"]],
                                 ["unknown", "proven_nominal", "proven_nominal", "unknown", "unknown", "unknown",
                                  "unknown", "proven_nominal", "proven_nominal", "proven_nominal", "unknown"])
                digest = cam.canonical_digest({k: v for k, v in actual.items() if k != "cell_probe_hash"})
                self.assertEqual(actual["cell_probe_hash"], digest)
                reversed_result = self.c.inspect_engraving_region_preview_cells(
                    **(cell_req | {"cells_work_xy_mm": cells[::-1]}))
                self.assertNotEqual(reversed_result["cell_probe_hash"], digest)
                self.assertEqual([r["witness"] for r in reversed_result["cells"]],
                                 [r["witness"] for r in actual["cells"][::-1]])

    def test_unverified_or_expired_source_and_bad_tail_never_return_partial_cells(self):
        req = self.request()
        args = {k: v for k, v in req.items() if k not in ("cells_work_xy_mm", "model_hash")}
        op, report = self.c._engraving_region_toolpath_snapshot(**args)
        for delta, code in (
            ({"region_hash": "a"*64}, "STALE_ENGRAVING_REGION"),
            ({"recipe_hash": "a"*64}, "STALE_ENGRAVING_RECIPE"),
            ({"model_hash": report["s14_model_hash"]}, "PREVIEW_MISMATCH"),
            ({"island_ids": req["island_ids"][::-1]}, "STALE_ENGRAVING_REGION"),
            ({"island_ids": req["island_ids"][:1]*2}, "INVALID_ARGUMENT"),
            ({"recipe": req["recipe"] | {"mode": "orthogonal_l_perimeter_rectangular_island_pocket"}},
             "UNSUPPORTED_PLANAR_PROBE_RECIPE"),
        ):
            with self.subTest(delta=delta):
                self.refuse(code, req | delta)
        with patch.object(self.c, "_engraving_region_toolpath_snapshot",
                          return_value=(op, report | {"two_sided_island_scan_verified_ids": req["island_ids"][::-1]})):
            self.refuse("INVALID_PLANAR_PLAYBACK_PATH", req)
        with patch.object(self.c, "_engraving_region_toolpath_snapshot",
                          return_value=(op, report | {"stock": report["stock"] | {"thickness_mm": 1.}})):
            self.refuse("PREVIEW_MISMATCH", req)
        last = op.steps[-1]
        broken = replace(op, steps=(*op.steps[:-1], replace(last, end=(*last.end[:2], 0.))))
        with patch.object(self.c, "_engraving_region_toolpath_snapshot", return_value=(broken, report)):
            with patch.object(planar_playback._Move, "depth_at") as score:
                error = self.refuse("INVALID_PLANAR_PLAYBACK_PATH", req)
                self.assertEqual(error.location.action_index, len(op.steps)-1)
                score.assert_not_called()
        altered = replace(op, steps=(*op.steps[:-1], replace(last, path_closed=not last.path_closed)))
        with patch.object(self.c, "_engraving_region_toolpath_snapshot", return_value=(altered, report)):
            self.refuse("PREVIEW_MISMATCH", req)
        self.c.move_entities([req["island_ids"][0]], (.125, 0.), **self.c.guard())
        self.refuse("STALE_DOCUMENT", req)

    def test_explicit_rectangles_stock_and_work_budget_at_real_command_boundaries(self):
        req = self.request()
        sample = req["cells_work_xy_mm"][0]
        before = self.state()
        invalid = ([], [[1, 2, 3]], [[3, 2, 1, 4]], [[1, 2, 3, 2]], [[True, 2, 3, 4]],
                   [[0, 2, inf, 4]], [[0, 2, 2**54+1, 4]], [sample, sample], [sample]*33)
        with patch.object(self.c, "_engraving_region_toolpath_snapshot") as rebuild:
            for cells in invalid:
                with self.subTest(cells=cells), self.assertRaises(WorkbenchError) as error:
                    self.c.inspect_engraving_region_preview_cells(**(req | {"cells_work_xy_mm": cells}))
                    self.fail("expected rejection")
                self.assertEqual(error.exception.code, "INVALID_ARGUMENT")
            rebuild.assert_not_called()
        for cells in ([[True, 2, 3, 4]], [[1, 2, 3]], [sample]*33):
            with self.subTest(cells=cells), self.assertRaises(ToolError):
                self.registered(req | {"cells_work_xy_mm": cells})
        with self.assertRaises(ToolError):
            self.registered(req | {"destination": "unasked.dxf"})
        self.refuse("INVALID_ARGUMENT", req | {"cells_work_xy_mm": [[0, 2, 2**54+1, 4]]})
        self.refuse("PLANAR_PROBE_OUTSIDE_STOCK", req | {"cells_work_xy_mm": [sample, [-4, 3, 0, 4]]})
        with patch.object(relief_playback, "MAX_POINT_TESTS", 3):
            self.refuse("RELIEF_PLAYBACK_LIMIT", req)
        exactly = [[30+i/8, 4, 31+i/8, 5] for i in range(32)]
        reply = self.registered(req | {"cells_work_xy_mm": exactly})
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["result"]["cell_count"], 32)
        self.assertEqual(self.state(), before)
