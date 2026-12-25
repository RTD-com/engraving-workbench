"""Independently constructed round-island distance cases at the real API boundaries."""

import asyncio
from decimal import Context, Decimal
from fractions import Fraction
import json
from math import hypot, inf, nextafter, ulp
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, engraving_region
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_engraving_region as region_tests
from test_engraving_intent import mark


TOOL = "inspect_engraving_round_island_clearance"


def ratio(value):
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


class EngravingRoundIslandClearanceTests(unittest.TestCase):
    setUp = region_tests.EngravingRegionTests.setUp
    state = region_tests.EngravingRegionTests.state
    polygon = region_tests.EngravingRegionTests.polygon
    circle = region_tests.EngravingRegionTests.circle
    inputs = region_tests.EngravingRegionTests.inputs
    refuse = region_tests.EngravingRegionTests.refuse

    def bind(self, perimeter, island, annotations=None):
        original = self.inputs(perimeter, [island], annotations)
        review = self.c.inspect_engraving_region(**original)
        args = {key: value for key, value in original.items() if key != "island_ids"} | {
            "island_id": island, "region_hash": review["region_hash"],
        }
        return args, review

    def gap(self, values, **changed):
        return self.c.inspect_engraving_round_island_clearance(**(values | changed))

    def test_real_slanted_finite_edge_and_exact_threshold_near_and_far(self):
        for ox, oy, sign in ((0, 0, 1), (-417_196.25, 682_370.5, -1)):
            def frame(x, y):
                return ox + sign*x, oy+y
            outer = self.polygon([frame(0, 0), frame(80, 0), frame(80, 60)])
            island = self.circle(*frame(30, 15), 2)
            params, topology = self.bind(outer, island)
            before = self.state()
            for diameter, relation in ((None, None), (nextafter(4.0, 0), "greater"), (4.0, "equal"),
                                       (nextafter(4.0, inf), "less")):
                out = self.gap(params, cutter_diameter_mm=diameter)
                self.assertEqual((out["perimeter_kind"], out["perimeter_edge_index"]), ("straight_ring", 2))
                # Projection onto 3x-4y=0 lies inside the diagonal, exactly six mm from the centre.
                self.assertEqual(out["gap_expression"], {
                    "offset_mm": ratio(Fraction(-2)), "radical_sign": 1, "radicand_mm2": ratio(Fraction(36)),
                })
                self.assertEqual(Decimal(out["minimum_gap_mm_approx"]), Decimal(4))
                self.assertEqual((out["cutter_diameter_mm"], out["gap_vs_cutter"]), (diameter, relation))
                self.assertEqual(out["region_hash"], topology["region_hash"])
                self.assertFalse(out["cutter_reach_verified"] or out["toolpath_generated"] or out["machine_ready"])
            self.assertEqual(self.bind(outer, island)[1], topology)
            self.assertEqual(self.state(), before)

    def test_circle_threshold_handles_negative_residual_and_concentric_equality(self):
        for ox, oy, sign in ((0, 0, 1), (552_839.625, -745_361.125, -1)):
            outer = self.circle(ox, oy, 15)
            shifted = self.circle(ox + sign*3, oy + 4, 2)
            concentric = self.circle(ox, oy, 2)
            e, shifted_basis = self.bind(outer, shifted)
            c, center_basis = self.bind(outer, concentric)
            before = self.state()
            for diameter, relation in ((None, None), (nextafter(8.0, 0), "greater"), (8.0, "equal"),
                                       (nextafter(8.0, inf), "less"), (13.0, "less"), (18.0, "less")):
                got = self.gap(e, cutter_diameter_mm=diameter)
                self.assertEqual((got["perimeter_kind"], got["perimeter_edge_index"]), ("circle", None))
                self.assertEqual(got["gap_expression"], {
                    "offset_mm": ratio(Fraction(13)), "radical_sign": -1, "radicand_mm2": ratio(Fraction(25)),
                })
                self.assertEqual(Decimal(got["minimum_gap_mm_approx"]), Decimal(8))
                self.assertEqual(got["gap_vs_cutter"], relation)
            center = self.gap(c, cutter_diameter_mm=13)
            self.assertEqual(center["gap_expression"]["radicand_mm2"], ratio(Fraction(0)))
            self.assertEqual((Decimal(center["minimum_gap_mm_approx"]), center["gap_vs_cutter"]),
                             (Decimal(13), "equal"))
            self.assertEqual(shifted_basis["s18_candidate_mode"], "eccentric_pocket")
            self.assertEqual(center_basis["s18_candidate_mode"], "annular_pocket")
            self.assertEqual(self.state(), before)

    def test_exact_endpoint_witness_and_positive_clearance_smaller_than_binary64(self):
        rectangle_with_cutout = self.polygon([(0, -30), (50, -30), (50, 30), (-30, 30), (-30, 0), (0, 0)])
        tiny = ulp(0.0)
        island = self.circle(1, tiny, 1)
        touching = self.circle(1, 0, 1)
        params, top = self.bind(rectangle_with_cutout, island)
        bad, _ = self.bind(rectangle_with_cutout, touching)
        result = self.gap(params, cutter_diameter_mm=tiny)
        self.assertEqual(result["gap_expression"]["radicand_mm2"], ratio(1 + Fraction(tiny)**2))
        self.assertEqual(result["gap_expression"]["offset_mm"], ratio(Fraction(-1)))
        self.assertEqual(result["perimeter_edge_index"], 4)  # Both original edges at (0,0); first index wins.
        self.assertEqual(top["islands"][0]["nearest_edge_index"], 4)
        self.assertEqual(result["gap_vs_cutter"], "less")
        gap = Decimal(result["minimum_gap_mm_approx"])
        self.assertGreater(gap, Decimal(0))
        self.assertEqual(float(gap), 0.0)
        # For this tiny epsilon, gap/(epsilon²/2) differs from one by less than 10^-600.
        expect = Context(prec=60).divide(Decimal(1), Decimal((2 * (Fraction(tiny)**2).denominator)))
        self.assertLess(abs(gap / expect - 1), Decimal("1e-17"))
        self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.gap, bad)

    def test_circle_cancellation_and_nonfinite_or_missing_cutter(self):
        outer = self.circle(0, 0, 6)
        x = nextafter(3.0, 0)
        child = self.circle(x, 4, 1)
        params, _ = self.bind(outer, child)
        self.assertEqual(hypot(x, 4.0), 5.0)  # A subtract-after-binary-sqrt implementation reports zero.
        display = self.gap(params)
        self.assertGreater(float(display["minimum_gap_mm_approx"]), 0)
        self.assertEqual(display["gap_expression"]["radicand_mm2"], ratio(Fraction(x)**2 + 16))
        self.assertIsNone(display["gap_vs_cutter"])
        for bad in (0, -1, True, inf, float("nan"), "1.25", 10**700):
            self.refuse("INVALID_ARGUMENT", self.gap, params, cutter_diameter_mm=bad)

    def test_current_topology_guards_and_ineligible_shapes(self):
        outer = self.polygon([(0, 0), (40, 0), (40, 40), (0, 40)])
        inner = self.circle(7, 7, 2)
        second = self.circle(20, 20, 3)
        straight = self.polygon([(11, 10), (17, 10), (17, 19), (11, 19)])
        tangent = self.circle(2, 23, 2)
        crosses = self.circle(1, 23, 2)
        open_rim = self.polygon([(0, 0), (40, 0), (40, 40), (0, 40), (0, .125)], False)
        curved_rim = self.polygon([(0, 0, .125), (40, 0), (40, 40), (0, 40)])
        coincident_rim = self.circle(7, 7, 2)
        params, _ = self.bind(outer, inner)
        before = self.state()
        for a, b in ((outer, straight), (outer, tangent), (outer, crosses), (open_rim, inner),
                     (curved_rim, inner), (coincident_rim, inner)):
            rejected, _ = self.bind(a, b)
            self.refuse("ENGRAVING_REGION_NOT_ELIGIBLE", self.gap, rejected)

        wrong = [mark(outer, "pocket"), mark(inner, "hold")]
        hash_for_wrong = self.c.preview_engraving_intent(wrong, **self.c.guard())["draft_hash"]
        self.refuse("ENGRAVING_REGION_TARGET", self.gap, params, assignments=wrong, draft_hash=hash_for_wrong)
        self.refuse("STALE_ENGRAVING_REGION", self.gap, params, region_hash="f"*64)
        multiple = self.inputs(outer, [inner, second])
        multi_hash = self.c.inspect_engraving_region(**multiple)["region_hash"]
        single_from_multi = {key: value for key, value in multiple.items() if key != "island_ids"}
        self.refuse("STALE_ENGRAVING_REGION", self.gap, single_from_multi, region_hash=multi_hash, island_id=inner)
        with patch.object(engraving_region, "MAX_VERTICES", 3):
            self.refuse("TOO_COMPLEX", self.gap, params)
        with patch.object(engraving_region, "XY_LIMIT_MM", 39):
            self.refuse("INVALID_ENGRAVING_REGION", self.gap, params)
        self.assertEqual(self.state(), before)
        self.c.select_entities([second])
        self.assertEqual(self.gap(params)["region_hash"], params["region_hash"])
        self.c.create_line([3, 3], [4, 4], **self.c.guard())
        self.refuse("STALE_DOCUMENT", self.gap, params)
        self.refuse("STALE_ENGRAVING_INTENT", self.gap, params, **self.c.guard())

    def test_real_mcp_offline_dispatch_preserves_scope_and_has_no_write_parameter(self):
        outer = self.polygon([(0, 0), (60, 0), (60, 45), (0, 45)])
        island = self.circle(10, 5, 2.5)
        params, old = self.bind(outer, island)
        before = self.state()

        def invoke(workspace, name, args):
            payload = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), payload)

        async def verify():
            with (patch("engraving.mcp_bridge.request_tool", side_effect=invoke),
                  patch.object(cam, "preview", side_effect=AssertionError("no calculation of toolpath permitted")) as tool):
                server = make_server(self.root)
                for extra in ({}, {"cutter_diameter_mm": None}, {"cutter_diameter_mm": 3}):
                    payload = params | extra
                    reply = await server.call_tool(TOOL, payload)
                    self.assertEqual(reply.structured_content["result"], self.gap(payload))
                stale = await server.call_tool(TOOL, params | {"region_hash": "e"*64})
                self.assertEqual(stale.structured_content["error"]["code"], "STALE_ENGRAVING_REGION")
                for invalid in ({"path": "not-a-report.eng"}, {"island_ids": [island]}, {"cutter_diameter_mm": True},
                                {"cutter_diameter_mm": "3"}, {"cutter_diameter_mm": 0}):
                    with self.assertRaises(ToolError):
                        await server.call_tool(TOOL, params | invalid)
                ordinary = await server.call_tool("inspect_engraving_region", self.inputs(outer, [island]))
                self.assertEqual(ordinary.structured_content["result"], old)
                tool.assert_not_called()

        asyncio.run(verify())
        self.assertEqual(self.state(), before)
