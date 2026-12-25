"""Explicit native convex keepout, with an independent exact finite-span oracle."""

import asyncio
from fractions import Fraction as F
from itertools import pairwise
import json
from math import inf, nextafter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, pocket_convex_island
from engraving.document import Document
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark
import test_engraving_region_recipe as recipes
from test_s18_rectangular_island_recipe import corners, in_work

MODE = "convex_linear_island_pocket"
OUTER = (0, 0, 58, 43)
TRIANGLE = ((14, 12), (38, 11), (28, 32))
PENTAGON = ((13, 16), (23, 10), (36, 13), (41, 23), (29, 34))
PREVIEW = "preview_engraving_region_toolpath"


def _line_edge_distance(left, right, y, start, end):
    """Minimize exact squared separation along the other finite edge.

    As the edge traverses the left/inner/right bands of the cut, the
    problem is three possible one-dimensional quadratics, not endpoint tests.
    """
    ax, ay = start
    dx, dy = end[0]-ax, end[1]-ay
    cuts = {F(0), F(1)}
    if dx:
        cuts.update(t for x in (left, right) if 0 < (t := (x-ax)/dx) < 1)
    ts = set(cuts)
    for u, v in pairwise(sorted(cuts)):
        midx = ax + dx*(u+v)/2
        coeff_x, const_x = (dx, ax-min(right, max(left, midx))) if not left <= midx <= right else (0, 0)
        denominator = coeff_x**2 + dy**2
        if denominator:
            nearest = -(coeff_x*const_x + dy*(ay-y))/denominator
            if u < nearest < v:
                ts.add(nearest)
    return min((ay+t*dy-y)**2 + max(left-ax-t*dx, ax+t*dx-right, 0)**2 for t in ts)


class S18ConvexLinearIslandRecipeTests(unittest.TestCase):
    setUp = recipes.EngravingRegionRecipeTests.setUp
    polygon = recipes.EngravingRegionRecipeTests.polygon
    guard = recipes.EngravingRegionRecipeTests.guard
    read = recipes.EngravingRegionRecipeTests.read
    steps = recipes.EngravingRegionRecipeTests.steps
    state = recipes.EngravingRegionRecipeTests.state
    refuse = recipes.EngravingRegionRecipeTests.refuse

    def recipe(self, outer=OUTER, origin=(0, 0), diameter=3.25):
        result = recipes.EngravingRegionRecipeTests.recipe(MODE, *origin, diameter=diameter)
        left, bottom, right, top = map(float, in_work(outer, origin))
        result["stock"]["bounds_work_mm"] = [left-2, bottom-1, right+2, top+1]
        return result | {"stepover_mm": 2.5, "depth_mm": 1.75, "max_stepdown_mm": .625}

    def build(self, island=PENTAGON, outer=OUTER, *, closed=True):
        rim = self.polygon(corners(outer))
        keep = self.polygon(island, closed=closed)
        return self.guard(rim, [keep])

    def validate_span(self, a, b, outer, island, radius):
        left, right = sorted((a[0], b[0]))
        y = a[1]
        self.assertEqual(y, b[1])
        self.assertGreater(right, left)
        self.assertGreater(min(left-outer[0], outer[2]-right, y-outer[1], outer[3]-y), radius)
        for start, end in zip(island, island[1:] + island[:1], strict=True):
            self.assertGreater(_line_edge_distance(left, right, y, start, end), radius**2)
        # Intersect the original (not buffered) strictly convex island at this Y.
        xs = []
        for (ax, ay), (bx, by) in zip(island, island[1:] + island[:1], strict=True):
            if min(ay, by) <= y <= max(ay, by):
                xs.extend([ax, bx] if ay == by else [ax+(bx-ax)*(y-ay)/(by-ay)])
        if xs:
            self.assertTrue(right < min(xs) or left > max(xs))

    def test_all_spans_independent_exact_clearance_not_a_bounding_box_in_three_frames(self):
        cases = ((TRIANGLE, (0, 0), (2.125, -3.25), 1),
                 (PENTAGON, (-681_504.25, 452_718.125), (-681_497.875, 452_716.25), -1),
                 (TRIANGLE, (0, 0), (-559_003.875, 625_493.25), 1))
        for shape, (ox, oy), origin, side in cases:
            with self.subTest(origin=origin, side=side):
                def across(p):
                    return ox+side*p[0], oy+p[1]

                draw_points = tuple(map(across, shape))
                outer = (min(ox, ox+side*58), oy, max(ox, ox+side*58), oy+43)
                ctx, verified = self.build(draw_points, outer)
                self.assertEqual((verified["status"], verified["s18_candidate_mode"]), ("verified", MODE))
                self.c.select_entities(ctx["island_ids"])  # No automatic use of canvas selection.
                recipe = self.recipe(outer, origin)
                before = self.state()
                summary, rows = self.steps(recipe, ctx)
                self.assertEqual(summary["verification"], "analytic_2d_convex_linear_island_square_buffer")
                self.assertEqual(summary["keepout_buffer"], "convex_polygon_minkowski_square")
                self.assertFalse(summary["machine_ready"] or summary["coverage_verified"])
                self.assertTrue(summary["residual_material_possible"])
                self.assertEqual(summary["source"]["kind"], "offline_recipe_preview")
                self.assertEqual(summary["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
                self.assertEqual(summary["source"]["entity_ids"], [ctx["pocket_id"], *ctx["island_ids"]])
                self.assertEqual([item["index"] for item in rows], list(range(summary["step_count"])))
                self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in pairwise(rows)))
                draw_outer, original = tuple(map(F, outer)), tuple(tuple(map(F, p)) for p in draw_points)
                work_outer = in_work(outer, origin)
                work = tuple(tuple(x-F(shift) for x, shift in zip(p, origin, strict=True)) for p in original)
                represented = tuple(tuple(F(float(v)) for v in p) for p in work)
                represented_outer = tuple(F(float(v)) for v in work_outer)
                by_layer = {}
                in_old_box = False
                radius = F(recipe["tool"]["diameter_mm"])/2
                for item in rows:
                    start, end = item["start_mm"], item["end_mm"]
                    self.assertEqual(item["type"], "line")
                    if item["motion"] == "connect":
                        self.assertEqual((start[2], end[2]), (recipe["safety_z_mm"],)*2)
                    elif item["motion"] != "cut":
                        self.assertEqual(start[:2], end[:2])
                        self.assertIn(recipe["safety_z_mm"], (start[2], end[2]))
                    else:
                        self.assertEqual(start[2], end[2])
                        self.assertEqual(item["entity_id"], ctx["pocket_id"])
                        a, b = (tuple(F(x) for x in item[:2]) for item in (start, end))
                        self.validate_span(a, b, work_outer, work, radius)
                        self.validate_span(a, b, represented_outer, represented, radius)
                        da, db = (tuple(F(x+shift) for x, shift in zip(p[:2], origin, strict=True)) for p in (start, end))
                        self.validate_span(da, db, draw_outer, original, radius)
                        by_layer.setdefault(start[2], {}).setdefault((a[1], da[1]), []).append((a[0], b[0]))
                        xs, ys = zip(*original)
                        left, right = sorted((da[0], db[0]))
                        in_old_box |= min(ys) < da[1] < max(ys) and max(left, min(xs)) < min(right, max(xs))
                self.assertTrue(in_old_box, "a bounding-box keepout would omit these safe cuts")
                self.assertEqual(tuple(by_layer), (-.625, -1.25, -1.75))
                for level in by_layer.values():
                    self.assertTrue(any(len(spans) == 2 for spans in level.values()))
                    self.assertTrue(any(len(spans) == 1 for spans in level.values()))
                    self.assertTrue(all(0 < v-u <= F(2.5) for a, b in pairwise(level) for u, v in zip(a, b, strict=True)))
                    for i, spans in enumerate(level.values()):
                        self.assertTrue(all((u < v) == (i % 2 == 0) for u, v in spans))
                self.assertEqual(self.state(), before)

    def test_whole_trial_refuses_topology_narrow_stock_precision_and_late_fault(self):
        rim = self.polygon(corners(OUTER))
        rect = self.polygon(corners((12, 11, 36, 34)))
        rect_context, rect_report = self.guard(rim, [rect])
        self.assertEqual(rect_report["s18_candidate_mode"], "rectangular_island_pocket")
        self.refuse("ENGRAVING_REGION_MODE_MISMATCH", self.read, self.recipe(), rect_context)
        for contour, closed in (
            (((12, 9), (39, 10), (27, 17), (37, 29), (15, 31)), True),  # Concave.
            (((12, 9), (39, 10), (15, 31), (39, 27)), True),  # Self crossing.
            (((12, 9, .125), (39, 10), (15, 31)), True),
            (((12, 9), (39, 10), (15, 31), (12, 9.125)), False),
            (((0, 9), (39, 10), (15, 31)), True),
            (((-1, 9), (39, 10), (15, 31)), True),
        ):
            keep = self.polygon(contour, closed=closed)
            ann = [mark(rim, "pocket"), mark(keep, "island", **({} if closed else
                                                            {"endpoint_intent": "preview_close", "max_gap_mm": .25}))]
            wrong, report = self.guard(rim, [keep], ann)
            self.assertIsNone(report["s18_candidate_mode"])
            self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.read, self.recipe(), wrong, limit=1)

        for edge in (nextafter(4., 0), 4., nextafter(4., inf), 4.0002):
            # Topology is fine in all four; the buffered channel is only viable in the last.
            ctx, report = self.build(((edge, 14), (35, 10), (20, 32)))
            self.assertEqual(report["s18_candidate_mode"], MODE)
            if edge < 4.0002:
                self.refuse("POCKET_ISLAND_CLEARANCE", self.read, self.recipe(diameter=4.), ctx, limit=1)
            else:
                self.assertGreater(self.read(self.recipe(diameter=4.), ctx, limit=1)["step_count"], 10)

        ctx, _ = self.build(((12.125, 11), (36, 14), (22, 31)))
        before = self.state()
        bad = self.recipe()
        bad["stock"]["bounds_work_mm"][0] = .125
        self.refuse("SETUP_OUT_OF_STOCK", self.read, bad, ctx)
        self.refuse("SETUP_PRECISION", self.read, self.recipe(origin=(2.**51, 0)), ctx)
        self.refuse("TOO_COMPLEX", self.read, self.recipe() | {"stepover_mm": .05}, ctx, limit=1)
        # Deliberately bad clipping after some earlier good rows: validation must reject even page one.
        section = pocket_convex_island._section

        def missing_polygon(edges, y):
            return [] if y > 23 else section(edges, y)

        with patch.object(pocket_convex_island, "_section", side_effect=missing_polygon):
            self.refuse("DEGENERATE_GEOMETRY", self.read, self.recipe(), ctx, limit=1)
        original = self.c.document
        replacement = Document(original.drawing)
        replacement.id, replacement.revision = original.id, original.revision
        compute = cam.preview_convex_linear_island_recipe

        def swapped(*args):
            result = compute(*args)
            self.c.document = replacement
            return result

        try:
            with patch.object(cam, "preview_convex_linear_island_recipe", side_effect=swapped):
                self.refuse("STALE_DOCUMENT", self.read, self.recipe(), ctx, limit=1)
        finally:
            self.c.document = original
        self.assertEqual(self.state(), before)

    def test_registered_mcp_current_explicit_recipe_old_pages_and_other_scopes(self):
        ctx, _ = self.build()
        recipe = self.recipe()
        initial = self.c.inspect_engraving_region_recipe(recipe=recipe, **ctx)
        args = ctx | {"recipe": recipe, "recipe_hash": initial["recipe_hash"], "limit": 1}
        before = self.state()
        expected = self.c.preview_engraving_region_toolpath(**args)
        next_page = args | {"offset": 1, "model_hash": expected["model_hash"]}
        wanted = self.c.preview_engraving_region_toolpath(**next_page)
        source_ids = [ctx["pocket_id"], *ctx["island_ids"]]
        spec = {"mode": MODE, "tool_diameter_mm": 3.25, "depth_mm": 1, "max_stepdown_mm": 1,
                "safety_z_mm": 3.125, "stock_bounds_mm": [-2, -2, 60, 45], "stepover_mm": 2.5}
        guarded = self.c.guard()
        self.refuse("INVALID_ARGUMENT", self.c.cam_preview, source_ids, spec, **guarded)
        self.refuse("INVALID_ARGUMENT", self.c.cam_commit, source_ids, spec, **guarded,
                    plan_hash=expected["model_hash"], request_id="synthetic-offline-no-save")
        self.refuse("INVALID_ARGUMENT", self.c.preview_design_toolpath, source_ids, spec, {}, "clear_reviewed_region",
                    **guarded)
        self.refuse("UNSUPPORTED_PLANAR_PROBE_RECIPE", self.c.inspect_engraving_region_preview_points, **(
            {key: value for key, value in args.items() if key != "limit"}
            | {"model_hash": expected["model_hash"], "points_work_xy_mm": [[18, 15]]}))
        self.refuse("INVALID_ARGUMENT", self.c.preview_engraving_recipe_pair, ctx["assignments"], ctx["draft_hash"],
                    [{"kind": MODE, "recipe": recipe, "recipe_hash": initial["recipe_hash"]}]*2, **guarded)

        def dispatch(workspace, name, inputs):
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c),
                                               json.dumps({"tool": name, "arguments": inputs}).encode())

        async def checks():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                server = make_server(self.folder)
                inspected = await server.call_tool("inspect_engraving_region_recipe", ctx | {"recipe": recipe})
                self.assertEqual(inspected.structured_content["result"], initial)
                for request, page in ((args, expected), (next_page, wanted)):
                    reply = await server.call_tool(PREVIEW, request)
                    self.assertEqual(reply.structured_content["result"], page)
                for changes, code in (({"region_hash": "a"*64}, "STALE_ENGRAVING_REGION"),
                                      ({"recipe_hash": "b"*64}, "STALE_ENGRAVING_RECIPE"),
                                      ({"offset": 1, "model_hash": "c"*64}, "PREVIEW_MISMATCH")):
                    denied = await server.call_tool(PREVIEW, args | changes)
                    self.assertEqual(denied.structured_content["error"]["code"], code)
                with self.assertRaises(ToolError):
                    await server.call_tool(PREVIEW, args | {"output_path": "unrequested.txt"})

        asyncio.run(checks())
        self.assertEqual(self.state(), before)
        missing = recipe | {"stepover_mm": None, "frame": recipe["frame"] | {"origin_drawing_xy_mm": None}}
        self.assertEqual(self.c.inspect_engraving_region_recipe(recipe=missing, **ctx)["missing_fields"],
                         ["stepover_mm", "frame.origin_drawing_xy_mm"])
        with patch.object(pocket_convex_island, "raster_lines") as kernel:
            self.refuse("ENGRAVING_RECIPE_INCOMPLETE", self.read, missing, ctx)
            kernel.assert_not_called()
        self.c.move_entities(ctx["island_ids"], (.125, 0), **guarded)
        self.refuse("STALE_DOCUMENT", self.c.preview_engraving_region_toolpath, **args)
