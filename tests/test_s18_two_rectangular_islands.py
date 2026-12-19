"""Bounded two-keepout trials through the real read-only Commands/MCP workflow."""

import asyncio
from copy import deepcopy
from fractions import Fraction
import json
from math import inf, nextafter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, engraving_recipe, pocket_rectangular_island, toolpath_model
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.segments import EPSILON
from test_engraving_intent import mark
import test_engraving_region_recipe as recipes
from test_s18_rectangular_island_recipe import corners, in_work, segment_clearance_sq


MODE = "two_rectangular_islands_pocket"
OUTER = (0, 0, 81.75, 57.125)
LEFT = (11.125, 10.25, 28.75, 30.125)
RIGHT = (46.875, 19.375, 65.5, 44.875)


class S18TwoRectangularIslandsTests(unittest.TestCase):
    setUp = recipes.EngravingRegionRecipeTests.setUp
    circle = recipes.EngravingRegionRecipeTests.circle
    polygon = recipes.EngravingRegionRecipeTests.polygon
    guard = recipes.EngravingRegionRecipeTests.guard
    read = recipes.EngravingRegionRecipeTests.read
    steps = recipes.EngravingRegionRecipeTests.steps
    state = recipes.EngravingRegionRecipeTests.state
    refuse = recipes.EngravingRegionRecipeTests.refuse

    def declaration(self, outer=OUTER, origin=(0, 0), *, diameter=4., **changes):
        spec = recipes.EngravingRegionRecipeTests.recipe(MODE, *origin, diameter=diameter)
        left, bottom, right, top = map(float, in_work(outer, origin))
        spec["stock"]["bounds_work_mm"] = [left-3, bottom-4, right+3, top+2]
        return spec | {"depth_mm": 2.3125, "max_stepdown_mm": .875, "stepover_mm": 2.5} | changes

    def pictures(self, outer=OUTER, boxes=(LEFT, RIGHT), *, reversed_order=False):
        border = self.polygon(corners(outer, reversed_order))
        islands = [self.polygon(corners(geometry, (i % 2 == 0) != reversed_order))
                   for i, geometry in enumerate(boxes)]
        return border, islands

    def verify_segment(self, x1, x2, y, outer, islands):
        lo, hi = sorted((x1, x2))
        self.assertGreater(hi, lo)
        left, bottom, right, top = outer
        self.assertGreater(min(lo-left, right-hi, y-bottom, top-y), 2)
        self.assertTrue(all(segment_clearance_sq(lo, hi, y, island) > 4 for island in islands))
        return lo, hi

    def test_all_segments_clear_both_real_islands_at_each_depth_in_both_frames(self):
        for offset, mirror, vertical in (((0, 0), False, False), ((625_125.25, -473_627.625), True, False),
                                          ((-581_258.75, 532_421.5), False, True)):
            with self.subTest(offset=offset, mirror=mirror, vertical=vertical):
                u, v = offset

                def position(box):
                    a, b, c, d = box
                    return ((u+OUTER[2]-c, v+b, u+OUTER[2]-a, v+d) if mirror else (u+a, v+b, u+c, v+d))

                local = ((11.125, 9.25, 28.75, 20.125), (14.625, 32.875, 32.75, 43.625)) if vertical else (LEFT, RIGHT)
                outer = position(OUTER)
                keepouts = tuple(map(position, local))
                origin = (u+3.625, v-7.875)
                border, ids = self.pictures(outer, keepouts, reversed_order=mirror)
                untouched = self.circle(u+40, v+45, 2)
                self.c.select_entities([untouched])  # Neither canvas selection nor nearby shapes are inferred.
                args, region = self.guard(border, ids)
                self.assertEqual((region["status"], region["s18_candidate_mode"]), ("verified", MODE))
                self.assertEqual(region["pairs"], [{"island_ids": ids, "relation": "separate"}])
                self.assertEqual([row["relation"] for row in region["islands"]], ["strict_inside"]*2)
                self.assertFalse(region["toolpath_generated"])
                before = self.state()
                report, motions = self.steps(self.declaration(outer, origin), args)
                self.assertEqual(report["verification"], "analytic_2d_two_rectangular_islands_conservative_square_keepouts")
                self.assertEqual(report["island_ids"], ids)
                self.assertEqual(report["source"]["entity_ids"], [border, *ids])
                self.assertEqual(report["source"]["kind"], "offline_recipe_preview")
                self.assertEqual(report["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
                self.assertFalse(report["machine_ready"])
                self.assertEqual([row["index"] for row in motions], list(range(report["step_count"])))
                self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(motions, motions[1:])))

                work_outer, work_islands = in_work(outer, origin), tuple(in_work(box, origin) for box in keepouts)
                rounded_outer = tuple(Fraction(float(n)) for n in work_outer)
                rounded_islands = tuple(tuple(Fraction(float(n)) for n in box) for box in work_islands)
                draw_outer = tuple(map(Fraction, outer))
                draw_islands = tuple(tuple(map(Fraction, island)) for island in keepouts)
                depths = {}
                for move in motions:
                    start, end = move["start_mm"], move["end_mm"]
                    self.assertEqual(move["type"], "line")
                    if move["motion"] == "connect":
                        self.assertEqual((start[2], end[2]), (3.125, 3.125))
                    elif move["motion"] in ("approach", "retract"):
                        self.assertEqual(start[:2], end[:2])
                        self.assertIn(3.125, (start[2], end[2]))
                    else:
                        self.assertEqual(move["motion"], "cut")
                        self.assertEqual(move["entity_id"], border)
                        self.assertEqual((start[1], start[2]), (end[1], end[2]))
                        a, b, y = map(Fraction, (start[0], end[0], start[1]))
                        self.verify_segment(a, b, y, work_outer, work_islands)
                        self.verify_segment(a, b, y, rounded_outer, rounded_islands)
                        ra, rb, ry = (Fraction(start[0]+origin[0]), Fraction(end[0]+origin[0]), Fraction(start[1]+origin[1]))
                        self.verify_segment(ra, rb, ry, draw_outer, draw_islands)
                        entry = depths.setdefault(start[2], {}).setdefault(y, (ry, []))
                        entry[1].append((a, b))

                self.assertEqual(list(depths), [-.875, -1.75, -2.3125])
                for levels in depths.values():
                    rows, draw_rows = list(levels), [point for point, _ in levels.values()]
                    for ys in (rows, draw_rows):
                        self.assertTrue(all(0 < b-a <= Fraction(2.5) for a, b in zip(ys, ys[1:])))
                    max_pieces = max(len(pieces) for _, pieces in levels.values())
                    self.assertEqual(max_pieces, 2 if vertical else 3)
                    self.assertTrue(any(len(pieces) == 1 for _, pieces in levels.values()))
                    for index, (y, (_, pieces)) in enumerate(levels.items()):
                        self.assertTrue(all((a < b) == (index % 2 == 0) for a, b in pieces))
                        intervals = [tuple(sorted(piece)) for piece in pieces]
                        self.assertEqual(intervals, sorted(intervals, reverse=bool(index % 2)))
                        active = [box for box in work_islands if box[1] <= y <= box[3]]
                        if len(active) == 2:
                            self.assertEqual(len(intervals), 3)
                            wall_left, central, wall_right = sorted(intervals)
                            aisle_left, aisle_right = sorted(active)
                            self.assertLess(wall_left[1], aisle_left[0] - 2)
                            self.assertGreater(central[0], aisle_left[2] + 2)
                            self.assertLess(central[1], aisle_right[0] - 2)
                            self.assertGreater(wall_right[0], aisle_right[2] + 2)
                self.assertEqual(self.state(), before)

    def test_topology_contact_overlap_nested_open_and_mixed_never_turn_into_trial_modes(self):
        a = (10, 10, 27, 33)
        for b, relation in (((27, 12, 44, 33), "touching"), ((27, 33, 44, 47), "touching"),
                            ((19, 12, 44, 40), "overlap_or_nested"), ((12, 12, 20, 19), "overlap_or_nested")):
            with self.subTest(relation=relation, b=b):
                border, ids = self.pictures(boxes=(a, b))
                context, result = self.guard(border, ids)
                self.assertEqual((result["status"], result["topology_valid"], result["s18_candidate_mode"]),
                                 ("invalid", False, None))
                self.assertEqual(result["pairs"], [{"island_ids": ids, "relation": relation}])
                self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.declaration(), context, limit=1)
        border, ids = self.pictures()
        touch_wall = self.polygon(corners((0, 12, 27, 34)))
        outside = self.polygon(corners((-2, 12, 27, 34)))
        open_box = self.polygon(corners(RIGHT) + [(RIGHT[0], RIGHT[1]+.125)], closed=False)
        arc_corner = self.polygon([(39, 12, .125), (48, 12), (48, 32), (39, 32)])
        slant = self.polygon([(39, 12), (49, 13), (49, 32), (39, 33)])
        round_id = self.circle(51, 42, 2)
        for a_id, b_id in ((ids[0], touch_wall), (ids[0], outside), (ids[0], open_box),
                           (ids[0], arc_corner), (ids[0], slant), (ids[0], round_id)):
            with self.subTest(island=b_id):
                annotations = [mark(border, "pocket"), mark(a_id, "island"), mark(b_id, "island")]
                if b_id == open_box:
                    annotations[-1] = mark(open_box, "island", endpoint_intent="preview_close", max_gap_mm=.2)
                context, result = self.guard(border, [a_id, b_id], annotations)
                self.assertNotEqual(result["status"], "verified")
                self.assertIsNone(result["s18_candidate_mode"])
                self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.declaration(), context)
        third = self.polygon(corners((52, 6.5, 64, 13)))
        context, report = self.guard(border, [*ids, third])
        self.assertEqual(report["status"], "unsupported")
        self.assertIsNone(report["s18_candidate_mode"])
        self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.declaration(), context)

    def test_guarded_tool_buffers_fail_before_first_page_and_never_promote_preview(self):
        a = (10, 10, 28, 32)
        limit = Fraction(28+4) + 2*Fraction(0.000001) + Fraction(EPSILON)
        middle = float(limit)
        below = nextafter(middle, -inf) if Fraction(middle) > limit else middle
        for boxes in ((a, (below, 16, 56, 43)), (a, (31.99, 35.99, 56, 49)),
                      ((3.99999, 10, 22, 32), RIGHT)):
            with self.subTest(boxes=boxes):
                border, ids = self.pictures(boxes=boxes)
                ctx, topo = self.guard(border, ids)
                self.assertEqual((topo["status"], topo["s18_candidate_mode"]), ("verified", MODE))
                before = self.state()
                self.refuse("POCKET_ISLAND_CLEARANCE", self.read, self.declaration(), ctx, limit=1)
                self.assertEqual(self.state(), before)
        border, ids = self.pictures(boxes=(a, (32.00003, 16, 56, 43)))
        ctx, _ = self.guard(border, ids)
        before = self.state()
        close = self.read(self.declaration(), ctx, limit=1)
        self.assertGreater(close["step_count"], 1)
        wrong_stock = self.declaration()
        wrong_stock["stock"]["bounds_work_mm"][0] = .001
        self.refuse("SETUP_OUT_OF_STOCK", self.read, wrong_stock, ctx, limit=1)
        thick = self.declaration()
        thick["stock"]["thickness_mm"] = thick["depth_mm"]
        self.refuse("INVALID_CONTOUR_DEPTH", self.read, thick, ctx, limit=1)
        self.refuse("TOO_COMPLEX", self.read, self.declaration(stepover_mm=.004), ctx, limit=1)
        wrong = self.declaration() | {"mode": "rectangular_island_pocket"}
        self.refuse("ENGRAVING_REGION_MODE_MISMATCH", self.read, wrong, ctx)
        self.refuse("STALE_ENGRAVING_REGION", self.read, self.declaration(), ctx | {"region_hash": "f"*64})
        self.refuse("STALE_ENGRAVING_RECIPE", self.read, self.declaration(), ctx, recipe_hash="e"*64)
        args = {k: ctx[k] for k in ("assignments", "draft_hash", "pocket_id", "island_ids", "region_hash")}
        _, spec, _ = engraving_recipe.review_region(self.c.document, recipe=self.declaration(), **args)
        self.refuse("INVALID_ARGUMENT", cam.parameters, spec)
        self.refuse("INVALID_ARGUMENT", self.c.cam_preview, [border, *ids], spec, **self.c.guard())
        self.refuse("INVALID_ARGUMENT", self.c.cam_commit, [border, *ids], spec, plan_hash=close["model_hash"],
                    request_id="cannot-save-trial", **self.c.guard())
        self.refuse("UNKNOWN_OPERATION", self.c.inspect_eng_write_preflight, [close["operation_id"]], **self.c.guard())
        self.assertEqual(close["source"]["kind"], toolpath_model.OFFLINE_RECIPE_SOURCE)
        self.assertEqual(self.state(), before)

        # Distinct exact row anchors that round to the same work-coordinate value
        # must not be combined into a confidence claim at extreme translation.
        border, ids = self.pictures(boxes=((10, 10, 25, 33), (43, nextafter(10., -inf), 60, 43)))
        ctx, _ = self.guard(border, ids)
        self.refuse("DEGENERATE_GEOMETRY", self.read, self.declaration(origin=(0, 900_000)), ctx, limit=1)

    def test_registered_pagination_binds_both_ids_order_and_the_full_recipe(self):
        border, ids = self.pictures()
        ctx, _ = self.guard(border, ids)
        recipe = self.declaration()
        before = self.state()

        def dispatch(workspace, name, args):
            data = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), data)

        async def verify():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                server = make_server(self.folder)

                async def call(name, sample):
                    return (await server.call_tool(name, sample)).structured_content

                region = await call("inspect_engraving_region", {k: v for k, v in ctx.items() if k != "region_hash"})
                self.assertEqual(region["result"]["region_hash"], ctx["region_hash"])
                prep = await call("inspect_engraving_region_recipe", ctx | {"recipe": recipe})
                args = ctx | {"recipe": recipe, "recipe_hash": prep["result"]["recipe_hash"], "limit": 8}
                first = (await call("preview_engraving_region_toolpath", args))["result"]
                self.assertEqual(first, self.read(recipe, ctx, limit=8))
                follow = args | dict(offset=first["next_offset"], model_hash=first["model_hash"])
                tail = (await call("preview_engraving_region_toolpath", follow))["result"]
                self.assertEqual(tail, self.read(recipe, ctx, offset=8, model_hash=first["model_hash"], limit=8))
                then = ctx | {"island_ids": ids[::-1]}
                changed = await call("inspect_engraving_region", {k: v for k, v in then.items() if k != "region_hash"})
                then["region_hash"] = changed["result"]["region_hash"]
                other_recipe = await call("inspect_engraving_region_recipe", then | {"recipe": recipe})
                new_tail = await call("preview_engraving_region_toolpath", follow | then | {
                    "recipe_hash": other_recipe["result"]["recipe_hash"]})
                self.assertEqual(new_tail["error"]["code"], "PREVIEW_MISMATCH")
                new_first = (await call("preview_engraving_region_toolpath", args | then | {
                    "recipe_hash": other_recipe["result"]["recipe_hash"]}))["result"]
                self.assertEqual(new_first["island_ids"], ids[::-1])
                self.assertEqual(new_first["steps"], first["steps"])
                self.assertNotEqual(new_first["model_hash"], first["model_hash"])
                updated = deepcopy(recipe)
                del updated["frame"]["origin_drawing_xy_mm"]
                review = (await call("inspect_engraving_region_recipe", ctx | {"recipe": updated}))["result"]
                self.assertEqual(review["missing_fields"], ["frame.origin_drawing_xy_mm"])
                with patch.object(pocket_rectangular_island, "raster_pair_lines",
                                  side_effect=AssertionError("missing fields cannot calculate")) as draft_calc:
                    error = await call("preview_engraving_region_toolpath",
                                       args | {"recipe": updated, "recipe_hash": review["recipe_hash"]})
                    self.assertEqual(error["error"]["code"], "ENGRAVING_RECIPE_INCOMPLETE")
                    self.assertNotIn("result", error)
                    draft_calc.assert_not_called()
                with self.assertRaises(ToolError):
                    await call("preview_engraving_region_toolpath", args | {"output_path": "unasked.eng"})

        asyncio.run(verify())
        self.assertEqual(self.state(), before)
