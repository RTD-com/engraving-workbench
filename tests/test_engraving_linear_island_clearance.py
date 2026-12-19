"""Exact original-boundary spacing through the registered read-only workbench tool."""

import asyncio
from decimal import Decimal
from fractions import Fraction
import json
from math import inf, nextafter, ulp
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, engraving_region
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_engraving_region as region_tests
from test_engraving_intent import mark


TOOL = "inspect_engraving_linear_island_clearance"


class EngravingLinearIslandClearanceTests(unittest.TestCase):
    setUp = region_tests.EngravingRegionTests.setUp
    state = region_tests.EngravingRegionTests.state
    polygon = region_tests.EngravingRegionTests.polygon
    circle = region_tests.EngravingRegionTests.circle
    inputs = region_tests.EngravingRegionTests.inputs
    refuse = region_tests.EngravingRegionTests.refuse

    def bind(self, perimeter, island, annotations=None):
        old = self.inputs(perimeter, [island], annotations)
        region = self.c.inspect_engraving_region(**old)
        return {k: v for k, v in old.items() if k != "island_ids"} | {
            "island_id": island, "region_hash": region["region_hash"],
        }, region

    def gap(self, params, **changes):
        return self.c.inspect_engraving_linear_island_clearance(**(params | changes))

    def test_analytic_slanted_finite_edge_projection_in_near_and_mirrored_far_frames(self):
        for ox, oy, sx in ((0, 0, 1), (-588_702.25, 729_849.5, -1)):
            transform = lambda points: [(ox + sx*x, oy + y) for x, y in points]
            outer = self.polygon(transform([(0, 0), (60, 0), (60, 60)]))
            island = self.polygon(transform([(20, 17), (30, 16), (29, 23), (23, 18)]))
            params, old = self.bind(outer, island)
            before = self.state()
            gap = self.gap(params)
            # (20,17) projects to (18.5,18.5) on the *interior* of the finite diagonal.
            self.assertEqual(gap["minimum_gap_squared_mm2"], {"numerator": "9", "denominator": "2"})
            self.assertLess(abs(Decimal(gap["minimum_gap_mm_approx"]) - Decimal("2.1213203435596425732")),
                            Decimal("1e-17"))
            self.assertEqual((gap["perimeter_edge_index"], gap["island_edge_index"]), (2, 0))
            self.assertEqual((gap["cutter_diameter_mm"], gap["gap_vs_cutter"]), (None, None))
            self.assertEqual(gap["region_hash"], old["region_hash"])
            self.assertIsNone(old["s18_candidate_mode"])
            self.assertFalse(gap["cutter_reach_verified"] or gap["toolpath_generated"] or gap["machine_ready"])
            self.assertEqual(self.bind(outer, island)[1], old)
            self.assertEqual(self.state(), before)

    def test_exact_less_equal_greater_at_one_ulp_and_first_tied_edge(self):
        outer = self.polygon([(0, 0), (64, 0), (64, 55), (0, 55)])
        island = self.polygon([(20, 1.25), (45, 1.25), (45, 18), (20, 18)])
        params, _ = self.bind(outer, island)
        before = self.state()
        for diameter, expected in ((nextafter(1.25, 0), "greater"), (1.25, "equal"),
                                   (nextafter(1.25, inf), "less"), (None, None)):
            result = self.gap(params, cutter_diameter_mm=diameter)
            self.assertEqual(result["minimum_gap_mm_approx"], "1.25")
            self.assertEqual(result["minimum_gap_squared_mm2"], {"numerator": "25", "denominator": "16"})
            # Parallel edges tie with both adjacent island edges; lowest original pair wins.
            self.assertEqual((result["perimeter_edge_index"], result["island_edge_index"]), (0, 0))
            self.assertEqual((result["cutter_diameter_mm"], result["gap_vs_cutter"]), (diameter, expected))
        self.assertEqual(self.state(), before)

    def test_exact_positive_subnormal_gap_without_binary_squaring(self):
        tiny = ulp(0.0)
        outer = self.polygon([(0, 0), (40, 0), (40, 40), (0, 40)])
        island = self.polygon([(tiny, 8), (8, 8), (8, 20), (tiny, 20)])
        params, _ = self.bind(outer, island)
        result = self.gap(params, cutter_diameter_mm=tiny)
        actual = result["minimum_gap_squared_mm2"]
        self.assertEqual(Fraction(int(actual["numerator"]), int(actual["denominator"])), Fraction(tiny)**2)
        self.assertEqual(float(Fraction(tiny)**2), 0.0)
        approx = Decimal(result["minimum_gap_mm_approx"])
        self.assertGreater(approx, Decimal(0))
        self.assertEqual(float(approx), tiny)
        self.assertEqual(result["gap_vs_cutter"], "equal")

    def test_contact_crossing_invalid_open_and_nonlinear_pairs_refused(self):
        outer = self.polygon([(0, 0), (40, 0), (40, 40), (0, 40)])
        proposed = self.polygon([(4, 4), (11, 4), (11, 13), (4, 4.125)], False)
        for island, role_opts in [
            (self.polygon([(0, 3), (14, 3), (14, 10), (0, 10)]), {}),
            (self.polygon([(-1, 3), (14, 3), (14, 10), (-1, 10)]), {}),
            (self.polygon([(-11, 3), (-4, 3), (-4, 10), (-11, 10)]), {}),
            (self.polygon([(4, 4), (11, 11), (4, 11), (11, 4)]), {}),
            (self.polygon([(4, 4, .125), (11, 4), (11, 13), (4, 13)]), {}),
            (proposed, {"endpoint_intent": "preview_close", "max_gap_mm": .25}),
            (self.circle(10, 10, 3), {}),
        ]:
            before = self.state()
            params, review = self.bind(outer, island, [mark(outer, "pocket"), mark(island, "island", **role_opts)])
            if island == proposed:
                self.assertEqual(review["islands"][0]["endpoint_state"], "closure_proposed_only")
            self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.gap, params)
            self.assertEqual(self.state(), before)

    def test_current_roles_revision_bound_hash_and_coordinate_budget(self):
        outer = self.polygon([(0, 0), (40, 0), (40, 40), (0, 40)])
        island = self.polygon([(3, 4), (10, 5), (10, 12), (3, 11)])
        another = self.polygon([(20, 22), (30, 22), (30, 30), (20, 30)])
        params, _ = self.bind(outer, island)
        other, _ = self.bind(outer, another)
        self.refuse("STALE_ENGRAVING_REGION", self.gap, params, region_hash=other["region_hash"])
        bad_roles = [mark(outer, "pocket"), mark(island, "hold")]
        intent = self.c.preview_engraving_intent(bad_roles, **self.c.guard())
        self.refuse("STALE_ENGRAVING_INTENT", self.gap, params, assignments=bad_roles)
        self.refuse("ENGRAVING_REGION_TARGET", self.gap, params, assignments=bad_roles,
                    draft_hash=intent["draft_hash"])
        self.refuse("INVALID_ARGUMENT", self.gap, params, island_id=outer)
        with patch.object(engraving_region, "MAX_VERTICES", 3):
            self.refuse("TOO_COMPLEX", self.gap, params)
        with patch.object(engraving_region, "XY_LIMIT_MM", 39):
            self.refuse("INVALID_ENGRAVING_REGION", self.gap, params)
        for bad in (0, -1, True, inf, float("nan"), "1.25", 10**700):
            self.refuse("INVALID_ARGUMENT", self.gap, params, cutter_diameter_mm=bad)
        self.c.select_entities([another])
        self.assertEqual(self.gap(params)["region_hash"], params["region_hash"])
        self.c.set_contour_roles([mark(island, "ignore")], **self.c.guard())
        self.refuse("STALE_DOCUMENT", self.gap, params)
        self.refuse("STALE_ENGRAVING_INTENT", self.gap, params, **self.c.guard())
        new_intent = self.c.preview_engraving_intent(params["assignments"], **self.c.guard())
        self.refuse("ENGRAVING_REGION_TARGET", self.gap, params,
                    draft_hash=new_intent["draft_hash"], **self.c.guard())

    def test_real_mcp_registration_dispatch_and_recipe_guard_without_writes(self):
        outer = self.polygon([(0, 0), (57, 0), (57, 44), (0, 44)])
        island = self.polygon([(7, 3), (13, 5), (11, 14), (8, 12)])
        params, _ = self.bind(outer, island)
        before = self.state()

        def invoke(ws, name, args):
            payload = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=ws), payload)

        async def checks():
            with (patch("engraving.mcp_bridge.request_tool", side_effect=invoke),
                  patch.object(cam, "preview", side_effect=AssertionError("unexpected toolpath generation")) as path):
                server = make_server(self.root)
                for extra in ({}, {"cutter_diameter_mm": 3}):
                    payload = params | extra
                    reply = await server.call_tool(TOOL, payload)
                    self.assertEqual(reply.structured_content["result"], self.gap(payload))
                stale = await server.call_tool(TOOL, params | {"region_hash": "f"*64})
                self.assertEqual(stale.structured_content["error"]["code"], "STALE_ENGRAVING_REGION")
                for bad in ({"path": "unrequested.eng"}, {"island_ids": [island]}, {"cutter_diameter_mm": True},
                            {"cutter_diameter_mm": "3"}, {"cutter_diameter_mm": 0}):
                    with self.assertRaises(ToolError):
                        await server.call_tool(TOOL, params | bad)
                recipe = {k: v for k, v in params.items() if k != "island_id"} | {
                    "island_ids": [island], "recipe": {"mode": "pocket_raster"},
                }
                denied = await server.call_tool("inspect_engraving_region_recipe", recipe)
                # The convex shape has its own opt-in offline mode, never circular or inferred.
                self.assertEqual(denied.structured_content["error"]["code"], "ENGRAVING_REGION_MODE_MISMATCH")
                path.assert_not_called()

        asyncio.run(checks())
        self.assertEqual(self.state(), before)
