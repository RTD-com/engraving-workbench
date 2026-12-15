"""Synthetic rectangular-island paths through the actual, read-only S18 recipe."""

import asyncio
from fractions import Fraction
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, engraving_recipe, pocket_rectangular_island
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark
import test_engraving_region_recipe as recipes

MODE = "rectangular_island_pocket"


def corners(box, reverse=False):
    left, bottom, right, top = box
    points = [(left, bottom), (right, bottom), (right, top), (left, top)]
    return list(reversed(points)) if reverse else points


def in_work(box, origin):
    return tuple(Fraction(v) - Fraction(o) for v, o in zip(box, (*origin, *origin), strict=True))


def segment_clearance_sq(lo, hi, y, rectangle):
    """Independent distance to the four finite edges of a closed rectangle."""
    xmin, ymin, xmax, ymax = rectangle
    if ymin <= y <= ymax and lo <= xmax and hi >= xmin:
        return Fraction(0)

    def closest(value, a, b):
        return min(max(a, value), b)

    along = 0 if lo <= xmax and hi >= xmin else min(abs(lo - xmax), abs(hi - xmin))
    return min(
        *((x - closest(x, lo, hi)) ** 2 + (y - closest(y, ymin, ymax)) ** 2 for x in (xmin, xmax)),
        *(along ** 2 + (y - edge) ** 2 for edge in (ymin, ymax)),
    )


class S18RectangularIslandRecipeTests(unittest.TestCase):
    setUp = recipes.EngravingRegionRecipeTests.setUp
    circle = recipes.EngravingRegionRecipeTests.circle
    polygon = recipes.EngravingRegionRecipeTests.polygon
    guard = recipes.EngravingRegionRecipeTests.guard
    read = recipes.EngravingRegionRecipeTests.read
    steps = recipes.EngravingRegionRecipeTests.steps
    state = recipes.EngravingRegionRecipeTests.state
    refuse = recipes.EngravingRegionRecipeTests.refuse

    def build(self, perimeter, island, *, reversed_order=False):
        outer = self.polygon(corners(perimeter, reversed_order))
        protected = self.polygon(corners(island, not reversed_order))
        args, report = self.guard(outer, [protected])
        self.assertEqual((report["status"], report["s18_candidate_mode"]), ("verified", MODE))
        return args

    def recipe(self, bounds=(0, 0, 52, 48), origin=(0, 0), *, diameter=4.0):
        recipe = recipes.EngravingRegionRecipeTests.recipe(MODE, *origin, diameter=diameter)
        left, bottom, right, top = map(float, in_work(bounds, origin))
        recipe["stock"]["bounds_work_mm"] = [left-1, bottom-2, right+3, top+1]
        recipe.update(stepover_mm=2.25, depth_mm=2.125, max_stepdown_mm=.75)
        return recipe

    def verify_cut(self, x1, x2, y, perimeter, island, radius):
        lo, hi = sorted((x1, x2))
        left, bottom, right, top = perimeter
        self.assertGreater(hi, lo)
        self.assertGreaterEqual(min(lo-left, y-bottom, right-hi, top-y), radius)
        self.assertGreaterEqual(segment_clearance_sq(lo, hi, y, island), radius**2)

    def test_real_independent_full_segments_in_both_frames_sides_and_layers(self):
        for ox, oy, shift, reverse in ((0, 0, (2.125, -3.5), False),
                                       (627_119.5, -371_850.25, (627_111.25, -371_869.125), True),
                                       (0, 0, (-539_421.5, 391_803.125), False)):
            with self.subTest(origin=shift):
                perimeter = (ox, oy, ox+52, oy+48)
                island = (ox+11.375, oy+13.75, ox+35.625, oy+32.5)
                args = self.build(perimeter, island, reversed_order=reverse)
                self.c.select_entities(args["island_ids"])  # No inference from the canvas selection.
                recipe = self.recipe(perimeter, shift)
                before = self.state()
                summary, steps = self.steps(recipe, args)
                self.assertEqual(summary["verification"], "analytic_2d_rectangular_island_conservative_square_keepout")
                self.assertEqual(summary["source"]["kind"], "offline_recipe_preview")
                self.assertEqual(summary["source"]["entity_ids"], [args["pocket_id"], *args["island_ids"]])
                self.assertEqual(summary["region_hash"], args["region_hash"])
                self.assertFalse(summary["machine_ready"])
                self.assertEqual(summary["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
                self.assertEqual([row["index"] for row in steps], list(range(summary["step_count"])))
                self.assertEqual([row["motion"] for row in steps[:3]], ["approach", "cut", "retract"])
                self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(steps, steps[1:])))
                x0, y0 = map(Fraction, shift)
                p_work, i_work = in_work(perimeter, shift), in_work(island, shift)
                p_represented = tuple(Fraction(float(v)) for v in p_work)
                i_represented = tuple(Fraction(float(v)) for v in i_work)
                by_depth = {}
                for step in steps:
                    start, end = step["start_mm"], step["end_mm"]
                    self.assertEqual(step["type"], "line")
                    if step["motion"] == "connect":
                        self.assertEqual((start[2], end[2]), (3.125, 3.125))
                    elif step["motion"] != "cut":
                        self.assertEqual(start[:2], end[:2])
                        self.assertIn(3.125, (start[2], end[2]))
                    else:
                        self.assertEqual((start[1], start[2]), (end[1], end[2]))
                        self.assertEqual(step["entity_id"], args["pocket_id"])
                        xm, ym, xn = map(Fraction, (start[0], start[1], end[0]))
                        self.verify_cut(xm, xn, ym, p_work, i_work, Fraction(2))
                        self.verify_cut(xm, xn, ym, p_represented, i_represented, Fraction(2))
                        draw = (Fraction(start[0] + shift[0]), Fraction(end[0] + shift[0]),
                                Fraction(start[1] + shift[1]))
                        self.verify_cut(*draw, tuple(map(Fraction, perimeter)), tuple(map(Fraction, island)), Fraction(2))
                        self.assertGreaterEqual(min(draw[0], draw[1]), Fraction(perimeter[0])+2)
                        by_depth.setdefault(start[2], {}).setdefault(ym, []).append((xm, xn))
                self.assertEqual(list(by_depth), [-.75, -1.5, -2.125])
                for level in by_depth.values():
                    yy = list(level)
                    self.assertTrue(all(0 < b-a <= Fraction(2.25) for a, b in zip(yy, yy[1:])))
                    self.assertTrue(any(y < i_work[1]-2 and len(level[y]) == 1 for y in yy))
                    self.assertTrue(any(y > i_work[3]+2 and len(level[y]) == 1 for y in yy))
                    self.assertTrue(any(i_work[1] < y < i_work[3] and len(level[y]) == 2 for y in yy))
                    for i, (y, intervals) in enumerate(level.items()):
                        self.assertTrue(all((a < b) == (i % 2 == 0) for a, b in intervals))
                        if i_work[1] <= y <= i_work[3]:
                            self.assertEqual(len(intervals), 2)
                            xs = sorted(sorted(pair) for pair in intervals)
                            self.assertLessEqual(xs[0][1], i_work[0]-2)
                            self.assertGreaterEqual(xs[1][0], i_work[2]+2)
                self.assertEqual(self.state(), before)

    def test_four_strict_corridors_stock_and_precision_fail_before_any_page(self):
        outer = (0, 0, 52, 48)
        for near in ((3.999999, 10, 36, 29), (10, 4.0, 36, 29), (10, 10, 48, 29), (10, 10, 36, 44.0)):
            with self.subTest(near=near):
                args = self.build(outer, near)
                before = self.state()
                self.refuse("POCKET_ISLAND_CLEARANCE", self.read, self.recipe(), args, limit=1)
                self.assertEqual(self.state(), before)
        args = self.build(outer, (4.00002, 10, 36, 29))
        before = self.state()
        self.assertGreater(self.read(self.recipe(), args)["step_count"], 10)
        wrong_stock = self.recipe()
        wrong_stock["stock"]["bounds_work_mm"][1] = .25
        self.refuse("SETUP_OUT_OF_STOCK", self.read, wrong_stock, args)
        thick = self.recipe()
        thick["stock"]["thickness_mm"] = thick["depth_mm"]
        self.refuse("INVALID_CONTOUR_DEPTH", self.read, thick, args)
        self.refuse("TOO_COMPLEX", self.read, self.recipe() | {"stepover_mm": .001}, args, limit=1)
        bad_precision = self.recipe(outer, (2.0**51, 0))
        self.refuse("SETUP_PRECISION", self.read, bad_precision, args)
        self.refuse("TOO_COMPLEX", self.read, self.recipe(outer, (1_003_000, 0)), args)
        self.assertEqual(self.state(), before)

    def test_ineligible_shapes_and_incomplete_or_stale_never_invoke_the_new_kernel(self):
        outer = self.polygon(corners((0, 0, 52, 48)))
        inward = self.polygon(corners((13, 9, 36, 29)))
        touching = self.polygon(corners((0, 9, 36, 29)))
        concave = self.polygon([(11, 13), (27, 15), (19, 20), (28, 34), (13, 32)])
        curved = self.polygon([(13, 9, .125), (36, 9), (36, 29), (13, 29)])
        unclosed = self.polygon([(13, 9), (36, 9), (36, 29), (13, 29), (13, 9.125)], closed=False)
        round_island = self.circle(25, 24, 4)
        args, _ = self.guard(outer, [inward])
        before = self.state()
        with patch.object(pocket_rectangular_island, "raster_lines",
                          side_effect=AssertionError("missing or stale input must not generate a path")) as kernel:
            for children, annotations in (([touching], None), ([concave], None), ([curved], None),
                                          ([inward, round_island], None),
                                          ([unclosed], [mark(outer, "pocket"),
                                            mark(unclosed, "island", endpoint_intent="preview_close", max_gap_mm=.25)])):
                ctx, topo = self.guard(outer, children, annotations)
                self.assertIsNone(topo["s18_candidate_mode"])
                self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.recipe(), ctx)
            draft = self.recipe()
            del draft["frame"]["origin_drawing_xy_mm"]
            del draft["stepover_mm"]
            info = self.c.inspect_engraving_region_recipe(recipe=draft, **args)
            self.assertEqual(info["missing_fields"], ["stepover_mm", "frame.origin_drawing_xy_mm"])
            self.refuse("ENGRAVING_RECIPE_INCOMPLETE", self.read, draft, args)
            self.refuse("ENGRAVING_REGION_MODE_MISMATCH", self.read, self.recipe() | {"mode": "pocket_raster"}, args)
            self.refuse("STALE_ENGRAVING_REGION", self.read, self.recipe(), args | {"region_hash": "f"*64})
            self.refuse("STALE_ENGRAVING_RECIPE", self.read, self.recipe(), args, recipe_hash="f"*64)
            kernel.assert_not_called()
        self.assertEqual(self.state(), before)

    def test_real_mcp_pagination_current_scope_and_no_save_on_ordinary_cam(self):
        recipe = self.recipe()
        args = self.build((0, 0, 52, 48), (13, 9, 36, 29))
        before = self.state()
        direct = {k: args[k] for k in ("assignments", "draft_hash", "pocket_id", "island_ids", "region_hash")}
        _, raw, _ = engraving_recipe.review_region(self.c.document, **direct, recipe=recipe)
        ids = [args["pocket_id"], *args["island_ids"]]
        self.refuse("INVALID_ARGUMENT", self.c.cam_preview, ids, raw, **self.c.guard())
        same_result = self.read(recipe, args)
        self.refuse("INVALID_ARGUMENT", self.c.cam_commit, ids, raw, **self.c.guard(),
                    plan_hash=same_result["model_hash"], request_id="offline-is-not-saveable")
        self.refuse("INVALID_ARGUMENT", cam.parameters, raw)

        def invoke(workspace, name, args):
            payload = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), payload)

        async def verify():
            with patch("engraving.mcp_bridge.request_tool", side_effect=invoke):
                server = make_server(self.folder)
                request = args | {"recipe": recipe}
                check = await server.call_tool("inspect_engraving_region_recipe", request)
                info = check.structured_content["result"]
                name = "preview_engraving_region_toolpath"
                payload = request | {"recipe_hash": info["recipe_hash"], "limit": 8}
                reply = (await server.call_tool(name, payload)).structured_content["result"]
                self.assertEqual(reply, self.read(recipe, args, limit=8))
                continuation = payload | {"offset": reply["next_offset"], "model_hash": reply["model_hash"]}
                follow = (await server.call_tool(name, continuation)).structured_content["result"]
                self.assertEqual(follow, self.read(recipe, args, offset=8, model_hash=reply["model_hash"], limit=8))
                updated = recipe | {"feed_mm_min": 123.5}
                changed_info = self.c.inspect_engraving_region_recipe(recipe=updated, **args)
                denied = await server.call_tool(name, continuation | {
                    "recipe": updated, "recipe_hash": changed_info["recipe_hash"],
                })
                self.assertEqual(denied.structured_content["error"]["code"], "PREVIEW_MISMATCH")
                with self.assertRaises(ToolError):
                    await server.call_tool(name, payload | {"path": "unexpected.eng"})

        asyncio.run(verify())
        self.assertEqual(self.state(), before)
        self.c.create_line([4, 5], [9, 10], **self.c.guard())
        self.refuse("STALE_DOCUMENT", self.read, recipe, args)
