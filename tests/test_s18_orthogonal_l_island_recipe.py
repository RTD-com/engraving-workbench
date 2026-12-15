"""Exact simple native L keepout checked through the real registered preview."""

import asyncio
from fractions import Fraction as F
from itertools import pairwise
import json
from math import inf, nextafter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import pocket_l_island
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark
import test_engraving_region_recipe as recipes
from test_s18_rectangular_island_recipe import corners, in_work

MODE = "orthogonal_l_island_pocket"
PREVIEW = "preview_engraving_region_toolpath"
RIM = (0., 0., 60., 47.)
ISLAND = ((12.125, 11.), (41., 11.), (41., 20.5), (27.25, 20.5), (27.25, 34.625), (12.125, 34.625))
CUTOUT = (27.25, 20.5, 41., 34.625)


def bounds(points):
    x, y = zip(*points)
    return min(x), min(y), max(x), max(y)


def distance_sq(left, right, y, a, b):
    """Exact finite-edge horizontal cut distance, independent of winding and Minkowski union."""
    u, v, s, t = bounds((a, b))
    dx = max(u-right, left-s, 0)
    dy = max(v-y, y-t, 0)
    return dx**2 + dy**2


class S18OrthogonalLIslandRecipeTests(unittest.TestCase):
    setUp = recipes.EngravingRegionRecipeTests.setUp
    polygon = recipes.EngravingRegionRecipeTests.polygon
    circle = recipes.EngravingRegionRecipeTests.circle
    state = recipes.EngravingRegionRecipeTests.state
    guard = recipes.EngravingRegionRecipeTests.guard
    steps = recipes.EngravingRegionRecipeTests.steps
    read = recipes.EngravingRegionRecipeTests.read
    refuse = recipes.EngravingRegionRecipeTests.refuse

    def recipe(self, rim=RIM, origin=(0., 0.), diameter=3.5):
        recipe = recipes.EngravingRegionRecipeTests.recipe(MODE, *origin, diameter=diameter)
        a, b, c, d = map(float, in_work(rim, origin))
        recipe["stock"]["bounds_work_mm"] = [a-1, b-2, c+2, d+1]
        return recipe | {"stepover_mm": 2.75, "depth_mm": 1.875, "max_stepdown_mm": .75}

    def build(self, shape, origin, transform, *, reversed_order=False):
        tx, ty = origin

        def shifted(p):
            x, y = transform(*p)
            return tx+x, ty+y

        outline = tuple(map(shifted, corners(RIM)))
        island = tuple(map(shifted, shape))
        cutout = bounds(tuple(map(shifted, corners(CUTOUT))))
        rim_id = self.polygon(outline)
        keep = self.polygon(list(reversed(island)) if reversed_order else island)
        request, region = self.guard(rim_id, [keep])
        self.assertEqual((region["status"], region["s18_candidate_mode"]), ("verified", MODE))
        return request, bounds(outline), island, cutout

    def verify(self, a, b, rim, island, cutout, radius):
        left, right = sorted((a[0], b[0]))
        y = a[1]
        self.assertEqual(y, b[1])
        self.assertGreater(right, left)
        self.assertGreater(min(left-rim[0], rim[2]-right, y-rim[1], rim[3]-y), radius)
        for u, v in zip(island, island[1:] + island[:1], strict=True):
            self.assertGreater(distance_sq(left, right, y, u, v), radius**2)
        x0, y0, x1, y1 = bounds(island)
        # Where the cut overlaps the unbuffered bounding box it really enters its missing corner.
        cl, cb, cr, ct = cutout
        if y0 < y < y1 and max(x0, left) < min(x1, right):
            self.assertTrue(cb < y < ct)
            self.assertGreaterEqual(max(x0, left), cl)
            self.assertLessEqual(min(x1, right), cr)
            return True
        return False

    def test_independent_all_segment_clearance_and_proven_recess_near_far_and_reflected(self):
        cases = (((0., 0.), (4.125, -3.25), lambda x, y: (x, y), False),
                 ((-604_977.25, 517_351.875), (-604_980.5, 517_352.625), lambda x, y: (-y, -x), True),
                 ((0., 0.), (551_824.125, -641_503.25), lambda x, y: (x, -y), True))
        for anchor, origin, convert, reverse in cases:
            with self.subTest(origin=origin, reverse=reverse):
                ctx, rim, island, notch = self.build(ISLAND, anchor, convert, reversed_order=reverse)
                self.c.select_entities(ctx["island_ids"])
                recipe = self.recipe(rim, origin)
                before = self.state()
                summary, motions = self.steps(recipe, ctx)
                self.assertEqual(summary["verification"], "analytic_2d_orthogonal_l_island_square_buffer_union")
                self.assertEqual(summary["keepout_buffer"], "orthogonal_l_rectangle_union_square_buffer")
                self.assertTrue(summary["residual_material_possible"] and summary["concavity_scan_verified"])
                self.assertFalse(summary["coverage_verified"] or summary["machine_ready"])
                self.assertEqual(summary["source"]["kind"], "offline_recipe_preview")
                self.assertEqual(summary["source"]["entity_ids"], [ctx["pocket_id"], *ctx["island_ids"]])
                self.assertEqual(summary["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
                self.assertEqual([row["index"] for row in motions], list(range(summary["step_count"])))
                self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in pairwise(motions)))
                work_rim, work_notch = in_work(rim, origin), in_work(notch, origin)
                draw_rim, draw_notch = tuple(map(F, rim)), tuple(map(F, notch))
                draw_island = tuple(tuple(map(F, p)) for p in island)
                work_island = tuple(tuple(x-F(o) for x, o in zip(p, origin, strict=True)) for p in draw_island)
                represented_island = tuple(tuple(F(float(x)) for x in p) for p in work_island)
                represented_rim, represented_notch = (tuple(F(float(x)) for x in b) for b in (work_rim, work_notch))
                rows, witnessed = {}, set()
                for step in motions:
                    a, b = step["start_mm"], step["end_mm"]
                    self.assertEqual(step["type"], "line")
                    if step["motion"] == "connect":
                        self.assertEqual((a[2], b[2]), (recipe["safety_z_mm"],)*2)
                    elif step["motion"] != "cut":
                        self.assertEqual(a[:2], b[:2])
                        self.assertIn(recipe["safety_z_mm"], (a[2], b[2]))
                    else:
                        self.assertEqual(a[2], b[2])
                        wa, wb = (tuple(map(F, p[:2])) for p in (a, b))
                        da, db = (tuple(F(x+o) for x, o in zip(p[:2], origin, strict=True)) for p in (a, b))
                        w = self.verify(wa, wb, work_rim, work_island, work_notch, F(1.75))
                        r = self.verify(wa, wb, represented_rim, represented_island, represented_notch, F(1.75))
                        d = self.verify(da, db, draw_rim, draw_island, draw_notch, F(1.75))
                        if w and r and d:
                            witnessed.add(a[2])
                        rows.setdefault(a[2], {}).setdefault((wa[1], da[1]), []).append((wa[0], wb[0]))
                self.assertEqual(tuple(rows), (-.75, -1.5, -1.875))
                self.assertEqual(set(rows), witnessed, "bbox or convex-hull avoidance loses the verified recess")
                for layer in rows.values():
                    self.assertTrue(any(len(spans) == 2 for spans in layer.values()))
                    self.assertTrue(any(len(spans) == 1 for spans in layer.values()))
                    self.assertTrue(all(0 < b-a <= F(2.75) for u, v in pairwise(layer) for a, b in zip(u, v, strict=True)))
                    for i, spans in enumerate(layer.values()):
                        self.assertTrue(all((a < b) == (i % 2 == 0) for a, b in spans))
                self.assertEqual(self.state(), before)

    def test_exact_narrow_recess_clearance_refusal_and_late_internal_guard(self):
        for axis, tangent in (("width", 38.), ("height", 31.)):
            # Construct adjacent *represented original coordinates*, not a difference
            # that could round away when placing the edge back into the drawing.
            for gap_edge in (nextafter(tangent, inf), tangent, nextafter(tangent, 0), tangent-.0005):
                with self.subTest(gap_edge=gap_edge, axis=axis):
                    x = gap_edge if axis == "width" else 26
                    y = gap_edge if axis == "height" else 22
                    outline = [(12, 11), (40, 11), (40, y), (x, y), (x, 33), (12, 33)]
                    ctx, rim, _, _ = self.build(outline, (0, 0), lambda a, b: (a, b))
                    recipe = self.recipe(rim, diameter=4.)
                    if gap_edge > tangent-.0005:
                        self.refuse("POCKET_ISLAND_CLEARANCE", self.read, recipe, ctx, limit=1)
                    else:
                        self.assertTrue(self.read(recipe, ctx, limit=1)["concavity_scan_verified"])

        shape = ((4, 11), *ISLAND[1:-1], (4, 34.625))
        ctx, rim, _, _ = self.build(shape, (0, 0), lambda a, b: (a, b))
        self.refuse("POCKET_ISLAND_CLEARANCE", self.read, self.recipe(rim, diameter=4.), ctx, limit=1)
        ctx, rim, _, _ = self.build(ISLAND, (0, 0), lambda a, b: (a, b))
        before = self.state()
        recipe = self.recipe(rim)
        with patch.object(pocket_l_island, "_enters_notch", return_value=False):
            self.refuse("DEGENERATE_GEOMETRY", self.read, recipe, ctx, limit=1)
        real = pocket_l_island._blocked_sections
        with patch.object(pocket_l_island, "_blocked_sections", side_effect=lambda y, s: [] if y > 25 else real(y,s)):
            self.refuse("DEGENERATE_GEOMETRY", self.read, recipe, ctx, limit=1)
        self.refuse("TOO_COMPLEX", self.read, recipe | {"stepover_mm": .001}, ctx, limit=1)
        self.assertEqual(self.state(), before)

    def test_only_native_shape_and_live_mcp_recipe_page_no_promotion(self):
        rim = self.polygon(corners(RIM))
        for points, closed in (
            (ISLAND[:-1] + ((12.125, 34.75),), True),  # Nonorthogonal upper edge.
            (ISLAND[:-1] + ((12.5, 34.625),), True),
            (ISLAND[:2] + (ISLAND[2] + (.125,),) + ISLAND[3:], True),
            (ISLAND, False),
            (ISLAND[:2] + ((41, 34.625), (12.125, 34.625)), True),
        ):
            # The extra nonparallel edge, bulge and open shapes remain unsupported; a rectangle uses its own mode.
            key = self.polygon(points, closed=closed)
            annotations = [mark(rim, "pocket"), mark(key, "island")]
            ctx, reviewed = self.guard(rim, [key], annotations)
            if reviewed["s18_candidate_mode"] is None:
                self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.recipe(), ctx)
            else:
                self.assertEqual(reviewed["s18_candidate_mode"], "rectangular_island_pocket")
                self.refuse("ENGRAVING_REGION_MODE_MISMATCH", self.read, self.recipe(), ctx)
        island = self.polygon(ISLAND)
        ctx, region = self.guard(rim, [island])
        recipe = self.recipe()
        info = self.c.inspect_engraving_region_recipe(recipe=recipe, **ctx)
        args = ctx | {"recipe": recipe, "recipe_hash": info["recipe_hash"], "limit": 1}
        before = self.state()
        page = self.c.preview_engraving_region_toolpath(**args)
        successor = args | {"offset": 1, "model_hash": page["model_hash"]}
        next_page = self.c.preview_engraving_region_toolpath(**successor)
        guards = self.c.guard()
        source = [rim, island]
        spec = {"mode": MODE, "tool_diameter_mm": 3.5, "depth_mm": 1., "max_stepdown_mm": 1.,
                "safety_z_mm": 3.125, "stock_bounds_mm": [-2, -2, 62, 50], "stepover_mm": 2.75}
        self.refuse("INVALID_ARGUMENT", self.c.cam_commit, source, spec, **guards,
                    plan_hash=page["model_hash"], request_id="synthetic-s18-ephemeral")
        self.refuse("INVALID_ARGUMENT", self.c.preview_engraving_recipe_pair, ctx["assignments"], ctx["draft_hash"],
                    [{"kind": MODE, "recipe": recipe, "recipe_hash": info["recipe_hash"]}]*2, **guards)
        probe = {key: value for key, value in args.items() if key != "limit"}
        self.refuse("UNSUPPORTED_PLANAR_PROBE_RECIPE", self.c.inspect_engraving_region_preview_points,
                    **probe, model_hash=page["model_hash"], points_work_xy_mm=[[31, 29]])

        def dispatch(workspace, name, inputs):
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c),
                                               json.dumps({"tool": name, "arguments": inputs}).encode())

        async def checks():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                server = make_server(self.folder)
                region_read = await server.call_tool("inspect_engraving_region", {k: v for k, v in ctx.items()
                                                                               if k != "region_hash"})
                self.assertEqual(region_read.structured_content["result"], region)
                for request, result in ((args, page), (successor, next_page)):
                    reply = await server.call_tool(PREVIEW, request)
                    self.assertEqual(reply.structured_content["result"], result)
                for changes, code in (({"region_hash": "f"*64}, "STALE_ENGRAVING_REGION"),
                                      ({"recipe_hash": "a"*64}, "STALE_ENGRAVING_RECIPE"),
                                      ({"offset": 1, "model_hash": "c"*64}, "PREVIEW_MISMATCH")):
                    denied = await server.call_tool(PREVIEW, args | changes)
                    self.assertEqual(denied.structured_content["error"]["code"], code)
                with self.assertRaises(ToolError):
                    await server.call_tool(PREVIEW, args | {"destination": "unrequested.txt"})

        asyncio.run(checks())
        self.assertEqual(self.state(), before)
        self.c.move_entities([island], (0, .125), **guards)
        self.refuse("STALE_DOCUMENT", self.c.preview_engraving_region_toolpath, **successor)
