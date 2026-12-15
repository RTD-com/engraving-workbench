"""Explicit L perimeter with a rectangular keepout through the actual offline route."""

from fractions import Fraction as F
from itertools import pairwise
from math import inf, nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import pocket_l_perimeter as kernel
from test_engraving_intent import mark
import test_engraving_region_recipe as recipes
import test_s18_r12_l_recipe_pair as registered

MODE = "orthogonal_l_perimeter_rectangular_island_pocket"
PREVIEW = "preview_engraving_region_toolpath"
RIM = ((0., 0.), (72., 0.), (72., 26.5), (31.25, 26.5), (31.25, 57.), (0., 57.))
ISLAND = ((10.625, 35.25), (21.75, 35.25), (21.75, 45.875), (10.625, 45.875))
NOTCH = ((31.25, 26.5), (72., 57.))
VERTICAL_ARM_END = ((0., 26.5), (31.25, 57.))
HORIZONTAL_ARM_END = ((31.25, 0.), (72., 26.5))


def box(points):
    x, y = zip(*points, strict=True)
    return min(x), min(y), max(x), max(y)


def near_interval(x, y, left, right):
    return min(y, right) - max(x, left)


def witness(a, b, extents):
    lo, hi = sorted((a[0], b[0]))
    x0, y0, x1, y1 = extents
    return y0 < a[1] < y1 and near_interval(lo, hi, x0, x1) > 0


def independent_distance_sq(a, b, c, d):
    # All geometry is horizontal cut versus an actual vertical/horizontal
    # finite edge. Independent interval separation suffices in both axes.
    lo, y, hi, _ = box((a, b))
    u, v, w, z = box((c, d))
    return max(u - hi, lo - w, 0)**2 + max(v-y, y-z, 0)**2


class S18OrthogonalLPerimeterTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    polygon = recipes.EngravingRegionRecipeTests.polygon
    circle = recipes.EngravingRegionRecipeTests.circle
    state = registered.S18R12LRecipePairTests.state
    guard = recipes.EngravingRegionRecipeTests.guard
    steps = recipes.EngravingRegionRecipeTests.steps
    read = recipes.EngravingRegionRecipeTests.read
    refuse = recipes.EngravingRegionRecipeTests.refuse

    def placed(self, anchor, signs, *, winding=False, child=ISLAND):
        def pos(p):
            return tuple(t+s*x for t, s, x in zip(anchor, signs, p, strict=True))
        rim, island = tuple(map(pos, RIM)), tuple(map(pos, child))
        perimeter = self.polygon(rim[::-1] if winding else rim)
        keepout = self.polygon(island if winding else island[::-1])
        context, region = self.guard(perimeter, [keepout])
        self.assertEqual((region["status"], region["s18_candidate_mode"]), ("verified", MODE))
        return context, region, rim, island, tuple(map(pos, NOTCH)), tuple(map(pos, VERTICAL_ARM_END)), tuple(
            map(pos, HORIZONTAL_ARM_END))

    def recipe(self, rim=RIM, origin=(0., 0.), diameter=3.5):
        spec = recipes.EngravingRegionRecipeTests.recipe(MODE, *origin, diameter=diameter)
        left, bottom, right, top = box(rim)
        spec["stock"]["bounds_work_mm"] = [left-origin[0]-2, bottom-origin[1]-2,
                                          right-origin[0]+2, top-origin[1]+2]
        return spec | {"stepover_mm": 3.125, "depth_mm": 1.875, "max_stepdown_mm": .75}

    def verify_segment(self, a, b, rim, island, notch, radius):
        left, right = sorted((a[0], b[0]))
        y = a[1]
        self.assertEqual(y, b[1])
        self.assertLess(left, right)
        x0, y0, x1, y1 = box(rim)
        self.assertGreater(min(left-x0, x1-right, y-y0, y1-y), radius)
        x0, y0, x1, y1 = box(notch)
        if y0 <= y <= y1:
            self.assertTrue(right < x0 or x1 < left, "cannot scan the removed corner inside the bounding box")
        x0, y0, x1, y1 = box(island)
        if y0 <= y <= y1:
            self.assertTrue(right < x0 or x1 < left)
        for ring in (rim, island):
            for p, q in zip(ring, ring[1:] + ring[:1], strict=True):
                self.assertGreater(independent_distance_sq(a, b, p, q), radius**2)

    def test_both_arms_each_layer_and_every_finite_segment_in_three_frames(self):
        cases = (((0., 0.), (+1, +1), (2.125, -3.25), False),
                 ((-619_735.625, 529_181.375), (-1, +1), (-619_736.3, 529_181.7), True),
                 ((0., 0.), (+1, -1), (621_519.125, -511_717.375), True),
                 ((621_527.25, -563_291.125), (-1, -1), (621_523.1, -563_289.3), False))
        for anchor, signs, origin, winding in cases:
            with self.subTest(origin=origin, signs=signs):
                context, region, rim, island, notch, vertical, horizontal = self.placed(anchor, signs, winding=winding)
                self.assertTrue(region["topology_valid"])
                self.assertEqual(region["islands"][0]["relation"], "strict_inside")
                self.c.select_entities(context["island_ids"])
                before = self.state()
                recipe = self.recipe(rim, origin)
                summary, motions = self.steps(recipe, context)
                self.assertEqual(summary["verification"], "analytic_2d_l_perimeter_rectangular_island_square_clearance")
                self.assertTrue(summary["both_outer_arms_scanned"] and summary["residual_material_possible"])
                self.assertFalse(summary["coverage_verified"] or summary["machine_ready"])
                self.assertEqual(summary["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
                self.assertEqual(summary["source"]["kind"], "offline_recipe_preview")
                self.assertEqual(summary["source"]["entity_ids"], [context["pocket_id"], *context["island_ids"]])
                self.assertEqual([action["index"] for action in motions], list(range(summary["step_count"])))
                self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in pairwise(motions)))
                frames = []
                for frame in ("draw", "work-exact", "work-float"):
                    def map_points(seq):
                        points = tuple(tuple(map(F, p)) for p in seq)
                        if frame != "draw":
                            points = tuple(tuple(x-F(t) for x, t in zip(p, origin, strict=True)) for p in points)
                        if frame == "work-float":
                            points = tuple(tuple(F(float(x)) for x in p) for p in points)
                        return points
                    frames.append(tuple(map_points(p) for p in (rim, island, notch, vertical, horizontal)))
                levels = {}
                witnesses = set()
                for action in motions:
                    a, b = action["start_mm"], action["end_mm"]
                    self.assertEqual(action["type"], "line")
                    if action["motion"] == "connect":
                        self.assertEqual((a[2], b[2]), (recipe["safety_z_mm"],)*2)
                    elif action["motion"] != "cut":
                        self.assertEqual(a[:2], b[:2])
                        self.assertIn(recipe["safety_z_mm"], (a[2], b[2]))
                    else:
                        self.assertEqual(a[2], b[2])
                        wa, wb = (tuple(map(F, p[:2])) for p in (a, b))
                        da, db = (tuple(F(x+t) for x, t in zip(p[:2], origin, strict=True)) for p in (a, b))
                        levels.setdefault(a[2], {}).setdefault((wa[1], da[1]), []).append((wa[0], wb[0]))
                        for frame, endpoints in zip(frames, ((da, db), (wa, wb), (wa, wb)), strict=True):
                            self.verify_segment(*endpoints, *frame[:3], F(1.75))
                        for index in (3, 4):
                            if witness(da, db, box(frames[0][index])) and witness(wa, wb, box(frames[1][index])):
                                witnesses.add((a[2], index))
                self.assertEqual(tuple(levels), (-.75, -1.5, -1.875))
                self.assertEqual(witnesses, {(level, arm) for level in levels for arm in (3, 4)})
                for rows in levels.values():
                    self.assertTrue(any(len(spans) == 2 for spans in rows.values()))
                    self.assertTrue(any(len(spans) == 1 for spans in rows.values()))
                    self.assertTrue(all(0 < b-a <= F(3.125) for u, v in pairwise(rows) for a, b in zip(u, v, strict=True)))
                    for i, spans in enumerate(rows.values()):
                        self.assertTrue(all((lo < hi) == (i % 2 == 0) for lo, hi in spans))
                self.assertEqual(self.state(), before)

    def test_exact_topology_and_millimeter_narrowness_and_roundtrip_lost_row(self):
        rim = self.polygon(RIM)
        invalid = (
            ((39., 33.), (51., 33.), (51., 44.), (39., 44.)),  # wholly within the missing corner
            ((18., 35.), (31.25, 35.), (31.25, 43.), (18., 43.)),  # shares original concave edge
            ((22., 34.), (40., 34.), (40., 43.), (22., 43.)),  # actually crosses original edge
        )
        for points, relation in zip(invalid, ("outside", "boundary_contact", "crosses_boundary"), strict=True):
            child = self.polygon(points)
            context, region = self.guard(rim, [child])
            self.assertEqual(region["islands"][0]["relation"], relation)
            self.assertIsNone(region["s18_candidate_mode"])
            self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.recipe(), context, limit=1)
        rounded = self.polygon([(10, 35), (22, 35, .075), (22, 45), (10, 45)])
        args, region = self.guard(rim, [rounded])
        self.assertIsNone(region["s18_candidate_mode"])
        self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.recipe(), args)
        with self.subTest("explicit order and keepout count"):
            open_rim = self.polygon(RIM, closed=False)
            rect = self.polygon(ISLAND)
            args, region = self.guard(open_rim, [rect], [mark(open_rim, "pocket", endpoint_intent="preview_close",
                                                              max_gap_mm=10.), mark(rect, "island")])
            self.assertFalse(region["perimeter"]["preview_closure_applied"])
            self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.recipe(), args)
            circle = self.circle(16, 20, 3.)
            args, region = self.guard(rim, [rect, circle])
            self.assertIsNone(region["s18_candidate_mode"])
            self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.recipe(), args)
            self.c.update_layer("0", locked=True, **self.c.guard())
            self.refuse("ENGRAVING_REGION_TARGET", self.guard, rim, [rect])
            self.c.update_layer("0", locked=False, **self.c.guard())

        for end in (nextafter(27.25, inf), 27.25, nextafter(27.25, 0.), 27.249):
            child = ((11., 35.), (end, 35.), (end, 45.), (11., 45.))
            ctx, _, *_ = self.placed((0, 0), (1, 1), child=child)
            with self.subTest(end=end):
                if end > 27.249:
                    self.refuse("POCKET_ISLAND_CLEARANCE", self.read, self.recipe(diameter=4.), ctx, limit=1)
                else:
                    self.assertTrue(self.read(self.recipe(diameter=4.), ctx, limit=1)["both_outer_arms_scanned"])

        far_y = 642_217.25
        child = ((10., 43.500001), (21., 43.500001), (21., 47.), (10., 47.))
        ctx, _, outer, *_ = self.placed((0, far_y), (1, 1), child=child)
        # The mandatory vertical-arm row and the lower protected-island event
        # are distinct in exact work terms but round to the same drawing Y.
        self.refuse("DEGENERATE_GEOMETRY", self.read, self.recipe(outer, (0, far_y)), ctx, limit=1)

    def test_registered_preview_and_stale_guards_and_no_promotion_or_partial_result(self):
        context, region, *_ = self.placed((0, 0), (1, 1))
        recipe = self.recipe()
        self.assertEqual(self.tool("inspect_engraving_region", {k: v for k, v in context.items() if k != "region_hash"}),
                         region)
        check = self.tool("inspect_engraving_region_recipe", context | {"recipe": recipe})
        args = context | {"recipe": recipe, "recipe_hash": check["recipe_hash"], "limit": 3}
        before = self.state()
        preview = self.tool(PREVIEW, args)
        self.assertEqual(preview, self.c.preview_engraving_region_toolpath(**args))
        page = args | {"offset": preview["next_offset"], "model_hash": preview["model_hash"]}
        self.assertEqual(self.tool(PREVIEW, page), self.c.preview_engraving_region_toolpath(**page))
        for values, code in (
            ({"region_hash": "c"*64}, "STALE_ENGRAVING_REGION"),
            ({"recipe_hash": "e"*64}, "STALE_ENGRAVING_RECIPE"),
            ({"offset": 3, "model_hash": "b"*64}, "PREVIEW_MISMATCH"),
            ({"recipe": recipe | {"mode": "orthogonal_l_island_pocket"}}, "ENGRAVING_REGION_MODE_MISMATCH"),
        ):
            self.assertEqual(self.tool(PREVIEW, args | values, error=True)["code"], code)
        with self.assertRaises(ToolError):
            self.tool(PREVIEW, args | {"destination": "not-an-output.txt"})
        direct = dict(mode=MODE, tool_diameter_mm=3.5, stock_bounds_mm=[-2, -2, 74, 59], depth_mm=1.,
                      max_stepdown_mm=.75, stepover_mm=3.125, safety_z_mm=3.125)
        self.refuse("INVALID_ARGUMENT", self.c.cam_preview, [context["pocket_id"], *context["island_ids"]],
                    direct, **self.c.guard())
        pair = self.c.prepare_engraving_recipe_pair(context["assignments"], [
            {"kind": "on_line", "recipe": {}},
            {"kind": MODE, "pocket_id": context["pocket_id"], "island_id": context["island_ids"][0], "recipe": recipe},
        ], **self.c.guard())
        self.assertEqual(pair["status"], "incomplete")
        self.assertIsNone(pair["handoff"])
        self.assertIn("entity_ids", pair["operations"][0]["missing_fields"])
        probe = {key: value for key, value in args.items() if key != "limit"}
        self.refuse("UNSUPPORTED_PLANAR_PROBE_RECIPE", self.c.inspect_engraving_region_preview_points,
                    **probe, model_hash=preview["model_hash"], points_work_xy_mm=[[13., 16.]])
        with patch.object(kernel, "_contains_cut", return_value=False):
            self.assertEqual(self.tool(PREVIEW, args, error=True)["code"], "POCKET_CLEARANCE")
        self.refuse("TOO_COMPLEX", self.read, recipe | {"stepover_mm": .001}, context, limit=1)
        self.assertEqual(self.state(), before)
        self.c.move_entities(context["island_ids"], (0, .125), **self.c.guard())
        self.assertEqual(self.tool(PREVIEW, page, error=True)["code"], "STALE_DOCUMENT")
