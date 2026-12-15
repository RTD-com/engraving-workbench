"""Dual rectangles inside an exact native L perimeter through its scoped public command."""

from fractions import Fraction as F
from itertools import pairwise
from math import inf, nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import pocket_l_perimeter as kernel
import test_engraving_region_recipe as recipes
import test_s18_orthogonal_l_perimeter as one
import test_s18_r12_l_recipe_pair as registered

_MODE = "orthogonal_l_perimeter_two_rectangular_islands_pocket"
_PREVIEW = "preview_engraving_region_toolpath"
_RIM = ((0., 0.), (78.5, 0.), (78.5, 27.25), (31.625, 27.25), (31.625, 65.5), (0., 65.5))
_NOTCH = ((31.625, 27.25), (78.5, 65.5))
_ARMS = (((0., 27.25), (31.625, 65.5)), ((31.625, 0.), (78.5, 27.25)))
_SAME_ROW = ((10.25, 8.125, 22.875, 19.5), (44.25, 11.875, 61.125, 20.625))
_SEPARATE_ARMS = ((9.375, 40.25, 21.125, 51.875), (46.75, 8.625, 61.125, 17.875))


def rect(box):
    a, b, c, d = box
    return ((a, b), (c, b), (c, d), (a, d))


class S18OrthogonalLPerimeterTwoTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    polygon = recipes.EngravingRegionRecipeTests.polygon
    circle = recipes.EngravingRegionRecipeTests.circle
    guard = recipes.EngravingRegionRecipeTests.guard
    steps = recipes.EngravingRegionRecipeTests.steps
    read = recipes.EngravingRegionRecipeTests.read
    refuse = recipes.EngravingRegionRecipeTests.refuse
    state = registered.S18R12LRecipePairTests.state
    verify_segment = one.S18OrthogonalLPerimeterTests.verify_segment

    def drawn(self, anchor=(0., 0.), orient=(1, 1), boxes=_SAME_ROW, *, reverse=False):
        def transform(p):
            return tuple(a+s*x for a, s, x in zip(anchor, orient, p, strict=True))

        rim = tuple(map(transform, _RIM))
        island_rings = tuple(tuple(map(transform, rect(box))) for box in boxes)
        rim_id = self.polygon(rim[::-1] if reverse else rim)
        island_ids = [self.polygon(points if reverse else points[::-1]) for points in island_rings]
        context, region = self.guard(rim_id, island_ids)
        notch, *arms = [tuple(map(transform, points)) for points in (_NOTCH, *_ARMS)]
        return context, region, (rim, island_rings, notch, *arms)

    def recipe(self, outline, origin, *, diameter=4.):
        result = recipes.EngravingRegionRecipeTests.recipe(_MODE, *origin, diameter=diameter)
        a, b, c, d = one.box(outline)
        result["stock"]["bounds_work_mm"] = [a-origin[0]-2, b-origin[1]-2, c-origin[0]+2, d-origin[1]+2]
        return result | {"stepover_mm": 3.125, "depth_mm": 1.875, "max_stepdown_mm": .75}

    def frames(self, geometry, origin):
        rim, islands, notch, vertical, horizontal = geometry
        frames = []
        for mode in ("drawing", "work-exact", "work-repr"):
            def coords(points):
                data = tuple(tuple(map(F, p)) for p in points)
                if mode != "drawing":
                    data = tuple(tuple(x-F(t) for x, t in zip(p, origin, strict=True)) for p in data)
                if mode == "work-repr":
                    data = tuple(tuple(F(float(x)) for x in p) for p in data)
                return data
            frames.append((coords(rim), tuple(map(coords, islands)), coords(notch), coords(vertical), coords(horizontal)))
        return frames

    def independent_witnesses(self, steps, geometry, origin, recipe, *, both_same_row):
        frames = self.frames(geometry, origin)
        self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in pairwise(steps)))
        levels, arms = {}, set()
        for action in steps:
            start, end = action["start_mm"], action["end_mm"]
            self.assertEqual(action["type"], "line")
            if action["motion"] == "connect":
                self.assertEqual((start[2], end[2]), (recipe["safety_z_mm"],)*2)
            elif action["motion"] != "cut":
                self.assertEqual(start[:2], end[:2])
                self.assertIn(recipe["safety_z_mm"], (start[2], end[2]))
            else:
                self.assertEqual(start[2], end[2])
                wa, wb = (tuple(map(F, p[:2])) for p in (start, end))
                da, db = (tuple(F(x+t) for x, t in zip(p[:2], origin, strict=True)) for p in (start, end))
                levels.setdefault(start[2], {}).setdefault((wa[1], da[1]), []).append(((wa, wb), (da, db)))
                for (rim, islands, notch, _, _), endpoints in zip(frames, ((da, db), (wa, wb), (wa, wb)), strict=True):
                    for island in islands:
                        self.verify_segment(*endpoints, rim, island, notch, F(2))
                for i in (3, 4):
                    if one.witness(da, db, one.box(frames[0][i])) and one.witness(wa, wb, one.box(frames[1][i])):
                        arms.add((start[2], i))
        self.assertEqual(tuple(levels), (-.75, -1.5, -1.875))
        self.assertEqual(arms, {(level, arm) for level in levels for arm in (3, 4)})
        for rows in levels.values():
            self.assertEqual(any(len(spans) == 3 for spans in rows.values()), both_same_row)
            self.assertTrue(all(0 < b-a <= F(recipe["stepover_mm"])
                                for u, v in pairwise(rows) for a, b in zip(u, v, strict=True)))
            both_sides = set()
            for row_num, ((work_y, drawing_y), spans) in enumerate(rows.items()):
                self.assertTrue(all((p[0] < q[0]) == (row_num % 2 == 0) for (p, q), _ in spans))
                for i, (draw_island, work_island) in enumerate(zip(frames[0][1], frames[1][1], strict=True)):
                    draw_box, work_box = one.box(draw_island), one.box(work_island)
                    if not (draw_box[1] < drawing_y < draw_box[3] and work_box[1] < work_y < work_box[3]):
                        continue
                    left = any(max(wa[0], wb[0]) < work_box[0] and max(da[0], db[0]) < draw_box[0]
                               for (wa, wb), (da, db) in spans)
                    right = any(min(wa[0], wb[0]) > work_box[2] and min(da[0], db[0]) > draw_box[2]
                                for (wa, wb), (da, db) in spans)
                    if left and right:
                        both_sides.add(i)
            self.assertEqual(both_sides, {0, 1})

    def test_both_islands_and_arms_whole_segment_proof_and_same_row_three_way_split(self):
        for anchor, orient, offset, boxes, reverse in (
            ((0., 0.), (1, 1), (2.125, -3.25), _SAME_ROW, False),
            ((-598_234.375, 657_154.75), (-1, -1), (.375, -.125), _SAME_ROW, True),
            ((-529_825.125, -641_113.5), (1, -1), (-.2, .3), _SEPARATE_ARMS, True),
        ):
            with self.subTest(anchor=anchor, orient=orient):
                req, region, geom = self.drawn(anchor, orient, boxes, reverse=reverse)
                self.assertEqual((region["status"], region["s18_candidate_mode"]), ("verified", _MODE))
                self.assertEqual([s["relation"] for s in region["islands"]], ["strict_inside", "strict_inside"])
                self.assertEqual(region["pairs"], [{"island_ids": req["island_ids"], "relation": "separate"}])
                extra = self.circle(anchor[0]+orient[0]*36, anchor[1]+orient[1]*7, 1.)
                self.c.select_entities([extra])
                # The additional selected geometry is not inferred. Refresh only the explicitly chosen IDs.
                req, region = self.guard(req["pocket_id"], req["island_ids"])
                origin = tuple(a+b for a, b in zip(anchor, offset, strict=True))
                recipe = self.recipe(geom[0], origin)
                before = self.state()
                summary, typed = self.steps(recipe, req)
                self.assertEqual(summary["verification"], "analytic_2d_l_perimeter_two_rectangular_islands_square_clearance")
                self.assertEqual(summary["two_sided_island_scan_verified_ids"], req["island_ids"])
                self.assertTrue(summary["both_outer_arms_scanned"] and summary["residual_material_possible"])
                self.assertFalse(summary["coverage_verified"] or summary["machine_ready"])
                self.assertEqual(summary["source"]["entity_ids"], [req["pocket_id"], *req["island_ids"]])
                self.assertEqual(summary["source"]["kind"], "offline_recipe_preview")
                self.assertEqual(summary["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
                self.assertEqual([step["index"] for step in typed], list(range(summary["step_count"])))
                self.independent_witnesses(typed, geom, origin, recipe, both_same_row=boxes == _SAME_ROW)
                self.assertEqual(self.state(), before)

    def test_registered_mcp_reversed_order_rebind_and_no_promotion_to_other_workflows(self):
        req, region, geom = self.drawn()
        self.assertEqual(region["s18_candidate_mode"], _MODE)
        recipe = self.recipe(geom[0], (0., 0.))
        c = self.c
        check = self.tool("inspect_engraving_region_recipe", req | {"recipe": recipe})
        args = req | {"recipe": recipe, "recipe_hash": check["recipe_hash"], "limit": 2}
        first = self.tool(_PREVIEW, args)
        self.assertEqual(first, c.preview_engraving_region_toolpath(**args))
        continuation = args | {"offset": first["next_offset"], "model_hash": first["model_hash"]}
        self.assertEqual(self.tool(_PREVIEW, continuation), c.preview_engraving_region_toolpath(**continuation))
        review_args = {k: v for k, v in req.items() if k != "region_hash"}
        self.assertEqual(self.tool("inspect_engraving_region", review_args), region)
        self.assertEqual(self.tool("inspect_engraving_region", review_args | {"island_ids": [req["island_ids"][0]]*2},
                                   error=True)["code"], "INVALID_ARGUMENT")
        before = self.state()
        reverse = {k: v for k, v in req.items() if k != "region_hash"} | {"island_ids": req["island_ids"][::-1]}
        reverse_report = self.tool("inspect_engraving_region", reverse)
        self.assertNotEqual(reverse_report["region_hash"], req["region_hash"])
        reverse |= {"region_hash": reverse_report["region_hash"]}
        summary, steps = self.steps(recipe, req)
        revised, reversed_steps = self.steps(recipe, reverse)
        self.assertEqual(steps, reversed_steps)
        self.assertNotEqual(summary["model_hash"], revised["model_hash"])
        self.assertEqual(revised["two_sided_island_scan_verified_ids"], req["island_ids"][::-1])
        reversed_args = reverse | {"recipe": recipe, "recipe_hash": revised["recipe_hash"], "limit": 2}
        for arguments, code in ((args | {"island_ids": reverse["island_ids"]}, "STALE_ENGRAVING_REGION"),
                                (reversed_args | {"model_hash": first["model_hash"]}, "PREVIEW_MISMATCH"),
                                (args | {"recipe_hash": "a"*64}, "STALE_ENGRAVING_RECIPE")):
            self.assertEqual(self.tool(_PREVIEW, arguments, error=True)["code"], code)
        with self.assertRaises(ToolError):
            self.tool(_PREVIEW, args | {"destination": "unasked.txt"})
        probe = {k: v for k, v in args.items() if k != "limit"} | {
            "model_hash": first["model_hash"], "points_work_xy_mm": [[10, 10]],
        }
        point_report = self.tool("inspect_engraving_region_preview_points", probe)
        self.assertEqual(point_report["source_model_hash"], first["model_hash"])
        self.assertEqual(point_report["two_sided_island_scan_verified_ids"], req["island_ids"])
        self.assertFalse(point_report["machine_ready"])
        declarations = [{"kind": "on_line", "recipe": {}},
                        {"kind": _MODE, "pocket_id": req["pocket_id"], "island_ids": req["island_ids"], "recipe": recipe}]
        prepared = self.tool("prepare_engraving_recipe_pair", {
            "assignments": req["assignments"], "operations": declarations, **c.guard(),
        })
        self.assertEqual(prepared["status"], "incomplete")
        self.assertIsNone(prepared["handoff"])
        self.assertFalse(prepared["toolpath_generated"])
        self.assertEqual([row["status"] for row in prepared["operations"]], ["incomplete", "ready_for_preview"])
        plain = dict(mode=_MODE, tool_diameter_mm=4., stock_bounds_mm=[-2, -2, 81, 68], depth_mm=1.,
                     max_stepdown_mm=.75, stepover_mm=3.125, safety_z_mm=3.125)
        self.refuse("INVALID_ARGUMENT", c.cam_preview, [req["pocket_id"], *req["island_ids"]], plain, **c.guard())
        with patch.object(kernel, "_both_sides_in_original_row", return_value=False):
            self.assertEqual(self.tool(_PREVIEW, args, error=True)["code"], "POCKET_ISLAND_CLEARANCE")
        self.assertEqual(self.state(), before)
        c.move_entities(req["island_ids"], (.125, 0), **c.guard())
        self.assertEqual(self.tool(_PREVIEW, continuation, error=True)["code"], "STALE_DOCUMENT")

    def test_exact_topology_near_clearance_and_returned_float_collapse_fail_without_any_preview(self):
        for boxes, relation in [
            (((11., 9., 23., 18.), (23., 10., 42., 19.)), "touching"),
            (((11., 9., 27., 19.), (23., 10., 42., 19.)), "overlap_or_nested"),
        ]:
            req, region, geom = self.drawn(boxes=boxes)
            self.assertFalse(region["topology_valid"])
            self.assertEqual(region["pairs"][0]["relation"], relation)
            self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.recipe(geom[0], (0., 0.)), req, limit=1)
        for y, relation in ((27.25, "boundary_contact"), (28., "crosses_boundary")):
            req, region, geom = self.drawn(boxes=(_SAME_ROW[0], (44., 17., 61., y)))
            self.assertEqual(region["islands"][1]["relation"], relation)
            self.assertIsNone(region["s18_candidate_mode"])
            self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.recipe(geom[0], (0., 0.)), req, limit=1)
        for x2 in (nextafter(29., inf), 29., nextafter(29., 0.), 29.002):
            with self.subTest(min_second_x=x2):
                req, region, geom = self.drawn(boxes=((10., 9., 25., 18.), (x2, 10., 45., 19.)))
                self.assertEqual(region["s18_candidate_mode"], _MODE)
                recipe = self.recipe(geom[0], (0., 0.))
                if x2 != 29.002:
                    self.refuse("POCKET_ISLAND_CLEARANCE", self.read, recipe, req, limit=1)
                else:
                    self.assertTrue(self.read(recipe, req, limit=1)["both_outer_arms_scanned"])
        req, _, geom = self.drawn(boxes=(_SAME_ROW[0], (45., 19., 60., 24.75)))
        self.refuse("POCKET_ISLAND_CLEARANCE", self.read, self.recipe(geom[0], (0., 0.)), req, limit=1)
        self.c.update_layer("0", locked=True, **self.c.guard())
        self.refuse("ENGRAVING_REGION_TARGET", self.guard, req["pocket_id"], req["island_ids"])
        self.c.update_layer("0", locked=False, **self.c.guard())

        # This upper-island pre-buffer Y lies within one final original-sheet ULP
        # of the distinct vertical-arm witness level after the true transform.
        origin = (0., 627_154.25)
        req, region, geom = self.drawn(origin, boxes=((9.375, 48.375001, 21.125, 53.25), _SEPARATE_ARMS[1]))
        self.assertEqual(region["s18_candidate_mode"], _MODE)
        self.refuse("DEGENERATE_GEOMETRY", self.read, self.recipe(geom[0], origin), req, limit=1)
