"""Explicit nominal probes against the exact temporary double-island S18 snapshot."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as F
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam
from engraving.document import Document, WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_engraving_region_recipe as recipes


_TOOL = "inspect_engraving_region_preview_points"
_MODE = "two_rectangular_islands_pocket"


def distance2(point, motion):
    """Independent rational projection; cap to the finite path's segment."""
    x, y = map(F, point)
    a, b = (tuple(map(F, motion[key][:2])) for key in ("start_mm", "end_mm"))
    dx, dy = b[0]-a[0], b[1]-a[1]
    dd = dx*dx + dy*dy
    t = min(F(1), max(F(0), ((x-a[0])*dx + (y-a[1])*dy)/dd)) if dd else F(0)
    return (x-(a[0]+dx*t))**2 + (y-(a[1]+dy*t))**2


class S22EngravingRegionPreviewPointsTests(unittest.TestCase):
    setUp = recipes.EngravingRegionRecipeTests.setUp
    polygon = recipes.EngravingRegionRecipeTests.polygon
    guard = recipes.EngravingRegionRecipeTests.guard
    state = recipes.EngravingRegionRecipeTests.state

    def scene(self, base=(0, 0)):
        u, v = base
        offset = (u+3.375, v-4.125)
        bounds = (0., 0., 61.5, 42.125)
        boxes = ((9.125, 9.875, 21.625, 30.5), (36.75, 16.25, 50.125, 34.625))

        def box(coords, reverse=False):
            a, b, c, d = coords
            pts = [(u+a, v+b), (u+c, v+b), (u+c, v+d), (u+a, v+d)]
            return self.polygon(pts[::-1] if reverse else pts)

        pocket = box(bounds)
        first, second = box(boxes[0], True), box(boxes[1])
        ctx, _ = self.guard(pocket, [second, first])
        recipe = recipes.EngravingRegionRecipeTests.recipe(_MODE, *offset, diameter=3.5)
        recipe["stock"]["bounds_work_mm"] = [-6, 2, 60, 50]
        recipe["stock"]["thickness_mm"] = 6.25
        recipe.update(depth_mm=1.875, max_stepdown_mm=.75, stepover_mm=2.125, safety_z_mm=4.75)
        checked = self.c.inspect_engraving_region_recipe(**ctx, recipe=recipe)
        req = ctx | {"recipe": recipe, "recipe_hash": checked["recipe_hash"]}
        return req, boxes, offset

    def motions(self, req):
        first = self.c.preview_engraving_region_toolpath(**req, limit=100)
        p = first
        rows = list(first["steps"])
        while p["next_offset"] is not None:
            p = self.c.preview_engraving_region_toolpath(**req, model_hash=first["model_hash"],
                                                        offset=p["next_offset"], limit=100)
            rows.extend(p["steps"])
        return first, rows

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
        with self.assertRaises(WorkbenchError) as ex:
            self.c.inspect_engraving_region_preview_points(**req)
        self.assertEqual(ex.exception.code, code)
        self.assertEqual(self.state(), before)
        return ex.exception

    def test_near_and_far_explicit_points_compare_every_layer_to_independent_exact_segments(self):
        for base in ((0, 0), (685125.25, -572775.125)):
            with self.subTest(base=base):
                req, boxes, (ox, oy) = self.scene(base)
                before = self.state()
                source, motions = self.motions(req)
                # Select the very horizontal virtual transfers that cross both closed
                # keepouts on an overlapping cut row. Those swept XY coordinates alone
                # cannot produce any cut report inside the protected regions.
                radius2 = F(7, 4)**2
                y = next(step["start_mm"][1] for step in motions if step["motion"] == "connect"
                         and step["start_mm"][1] == step["end_mm"][1]
                         and 16.25 < step["start_mm"][1] + oy - base[1] < 30.5)
                points = [[base[0] + x - ox, y] for x in (15., 43., 29., 5.25, 56.)]
                # Also probe the closed left island edge and a point on the outside
                # stock margin not within the original cut boundary.
                points += [[base[0]+boxes[0][2]-ox, y], [-6., 2.], [base[0]+29.-ox, y+.34375]]
                self.assertFalse(any(m["motion"] == "cut" and m["start_mm"][1] == points[-1][1] for m in motions))
                payload = req | {"model_hash": source["model_hash"], "points_work_xy_mm": points}
                report = self.c.inspect_engraving_region_preview_points(**payload)
                self.assertEqual(self.registered(payload), {"ok": True, "result": report})
                self.assertEqual(report["scope"], "offline_engraving_region_point_probe")
                self.assertEqual(report["source_model_hash"], source["model_hash"])
                self.assertEqual(report["operation_id"], source["operation_id"])
                self.assertEqual(report["verification"], source["verification"])
                self.assertEqual(report["source"]["entity_ids"], [req["pocket_id"], *req["island_ids"]])
                self.assertEqual(report["source"]["kind"], "offline_recipe_preview")
                self.assertEqual((report["stock"], report["frame"]), (source["stock"], source["frame"]))
                self.assertEqual(report["point_action_checks"], len(points)*sum(
                    m["motion"] in ("approach", "cut") for m in motions))
                self.assertEqual(report["probe_hash"], cam.canonical_digest(
                    {k: v for k, v in report.items() if k != "probe_hash"}))
                self.assertFalse(any(report[k] for k in ("coverage_verified", "physical_verified", "machine_ready")))
                self.assertNotIn("steps", report)
                self.assertEqual((report["frame_count"], len(report["frames"])), (4, 4))
                for point in points[:2]:
                    self.assertTrue(any(m["motion"] == "connect" and distance2(point, m) <= radius2
                                        for m in motions))
                for number, frame in enumerate(report["frames"]):
                    cuts = [m for m in motions[:frame["completed_action_count"]] if m["motion"] in ("approach", "cut")]
                    self.assertEqual([r["xy_mm"] for r in frame["samples"]], points)
                    self.assertEqual([r["index"] for r in frame["samples"]], list(range(len(points))))
                    actual_layer = [m for m in motions if m["path_ref"][0] == number - 1]
                    self.assertEqual((frame["layer_index"], frame["first_action_index"], frame["last_action_index"]),
                                     (number-1, actual_layer[0]["index"], actual_layer[-1]["index"])
                                     if number else (None, None, None))
                    for point, row in zip(points, frame["samples"], strict=True):
                        hits = [m for m in cuts if distance2(point, m) <= radius2]
                        if not hits:
                            want = ("unreached", 0., None, None)
                        else:
                            level = min(m["end_mm"][2] for m in hits)
                            want = ("lowered", level, hits[0]["index"],
                                    next(m["index"] for m in hits if m["end_mm"][2] == level))
                        self.assertEqual((row["status"], row["z_mm"], row["first_contact_action_index"],
                                          row["last_lowering_action_index"]), want)
                    self.assertTrue(all(frame["samples"][i]["status"] == "unreached" for i in (0, 1, 5, 6)))
                    if number:
                        self.assertTrue(all(frame["samples"][i]["status"] == "lowered" for i in (2, 3, 4, 7)))
                        self.assertEqual(frame["min_z_mm"], (-.75, -1.5, -1.875)[number-1])
                reverse = self.c.inspect_engraving_region_preview_points(
                    **(payload | {"points_work_xy_mm": points[::-1]}))
                self.assertNotEqual(reverse["probe_hash"], report["probe_hash"])
                self.assertEqual(reverse["source_model_hash"], report["source_model_hash"])
                self.assertEqual(self.state(), before)

    def test_scope_stale_source_missing_points_and_budget_never_return_partial_frames(self):
        req, *_ = self.scene()
        source = self.c.preview_engraving_region_toolpath(**req, limit=1)
        args = req | {"model_hash": source["model_hash"], "points_work_xy_mm": [[20., 10.]]}
        for change in ([], [[0, 3], [-0., 3.]], [[0, True]], [[0, float("inf")]], [[0, 1, 2]],
                       [[0, i] for i in range(65)]):
            with self.subTest(change=change), patch.object(self.c, "_engraving_region_toolpath_snapshot") as build:
                self.refuse("INVALID_ARGUMENT", args | {"points_work_xy_mm": change})
                build.assert_not_called()
        self.refuse("PLANAR_PROBE_OUTSIDE_STOCK", args | {"points_work_xy_mm": [[-6.001, 2.]]})
        self.refuse("INVALID_ARGUMENT", args | {"model_hash": None})
        with patch("engraving.planar_playback.probe_recipe") as sample:
            self.refuse("PREVIEW_MISMATCH", args | {"model_hash": "b"*64})
            sample.assert_not_called()
        self.refuse("STALE_ENGRAVING_REGION", args | {"island_ids": args["island_ids"][::-1]})
        self.refuse("UNSUPPORTED_PLANAR_PROBE_RECIPE", args | {"recipe": req["recipe"] |
                                                              {"mode": "rectangular_island_pocket"}})
        with self.assertRaises(ToolError):
            self.registered(args | {"output_path": "unasked.eng"})
        with self.assertRaises(ToolError):
            self.registered(args | {"points_work_xy_mm": [[True, 2.]]})
        with patch("engraving.relief_playback.MAX_POINT_TESTS", 1):
            denied = self.registered(args)
            self.assertEqual(denied["error"]["code"], "RELIEF_PLAYBACK_LIMIT")
            self.assertNotIn("result", denied)

        changed = deepcopy(args)
        changed["recipe"]["feed_mm_min"] = 444.25
        ctx = {k: v for k, v in changed.items() if k not in {"recipe_hash", "model_hash", "points_work_xy_mm"}}
        changed["recipe_hash"] = self.c.inspect_engraving_region_recipe(**ctx)["recipe_hash"]
        self.refuse("PREVIEW_MISMATCH", changed)  # Even an observational setting binds the preview digest.
        self.c.move_entities([req["island_ids"][0]], [0, .125], **self.c.guard())
        self.refuse("STALE_DOCUMENT", args)

    def test_complete_plan_validation_and_no_promotion_to_a_saved_operation(self):
        req, *_ = self.scene()
        plan, report = self.c._engraving_region_toolpath_snapshot(**req)
        args = req | {"model_hash": report["model_hash"], "points_work_xy_mm": [[20., 10.]]}
        final = plan.steps[-1]
        malformed = replace(plan, steps=(*plan.steps[:-1], replace(final, end=(*final.end[:2], 0.0))))
        with patch.object(self.c, "_engraving_region_toolpath_snapshot", return_value=(malformed, report)):
            error = self.refuse("INVALID_PLANAR_PLAYBACK_PATH", args)
        self.assertEqual(error.location.action_index, len(plan.steps)-1)
        self.assertIn("抬到", error.reason)
        self.assertFalse(self.c.document.drawing.cam_operations)
        with self.assertRaises(WorkbenchError) as ex:
            self.c.inspect_planar_playback(plan.operation_id, {"sample_spacing_mm": [2, 2]}, **self.c.guard())
        self.assertEqual(ex.exception.code, "UNKNOWN_OPERATION")

        original = self.c.document
        replacement = Document(original.drawing)
        replacement.id, replacement.revision = original.id, original.revision
        from engraving import planar_playback
        probe = planar_playback.probe_recipe

        def late(source, points):
            answer = probe(source, points)
            self.c.document = replacement
            return answer

        with patch.object(planar_playback, "probe_recipe", side_effect=late), self.assertRaises(WorkbenchError) as ex:
            self.c.inspect_engraving_region_preview_points(**args)
        self.assertEqual(ex.exception.code, "STALE_DOCUMENT")
        self.assertIs(self.c.document, replacement)
        self.c.document = original
