"""Public synthetic exact-shape and real MCP tests, without any machining."""

import asyncio
import json
from math import nextafter
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, engraving_region
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_engraving_region as region_tests
from test_engraving_intent import mark


class EngravingLinearIslandTests(unittest.TestCase):
    setUp = region_tests.EngravingRegionTests.setUp
    state = region_tests.EngravingRegionTests.state
    polygon = region_tests.EngravingRegionTests.polygon
    circle = region_tests.EngravingRegionTests.circle
    inputs = region_tests.EngravingRegionTests.inputs
    inspect = region_tests.EngravingRegionTests.inspect
    refuse = region_tests.EngravingRegionTests.refuse

    def test_strict_concave_rings_winding_and_reversed_native_vertices(self):
        rim = [(0, 0), (62, 0), (62, 48), (43, 48), (43, 24), (17, 24), (17, 48), (0, 48)]
        keepout = [(4, 29), (13, 29), (13, 35), (9, 35), (9, 41), (4, 41)]
        for ox, oy, sign in ((0, 0, 1), (-732_111.5, 524_725.125, -1)):
            def transform(shape, reverse):
                points = [(ox + sign*x, oy + y) for x, y in shape]
                return list(reversed(points)) if reverse else points
            for reverse_outer, reverse_inner in ((False, False), (True, False), (False, True), (True, True)):
                with self.subTest(origin=(ox, oy), reversed=(reverse_outer, reverse_inner)):
                    outer = self.polygon(transform(rim, reverse_outer))
                    island = self.polygon(transform(keepout, reverse_inner))
                    before = self.state()
                    out = self.inspect(outer, [island])
                    self.assertTrue(out["topology_checked"])
                    self.assertTrue(out["topology_valid"])
                    self.assertEqual(out["status"], "verified")
                    self.assertEqual(out["islands"][0]["relation"], "strict_inside")
                    self.assertIsNone(out["islands"][0]["perimeter_edge_index"])
                    self.assertIsNone(out["islands"][0]["island_edge_index"])
                    self.assertEqual(out["pairs"], [])
                    self.assertIsNone(out["s18_candidate_mode"])
                    self.assertFalse(out["machine_ready"])
                    self.assertFalse(out["toolpath_generated"])
                    self.assertEqual(self.state(), before)

    def test_notch_crossing_despite_all_vertices_inside_vs_separate_and_surrounds(self):
        outer = self.polygon([(0, 0), (62, 0), (62, 48), (43, 48), (43, 24), (17, 24), (17, 48), (0, 48)])
        cross = self.polygon([(12, 28), (48, 28), (48, 37), (12, 37)])
        outside = self.polygon([(26, 30), (37, 30), (37, 38), (26, 38)])
        surrounds = self.polygon([(-3, -4), (65, -4), (65, 52), (-3, 52)])
        before = self.state()
        for island, label, edges in (
            (cross, "crosses_boundary", (3, 0)), (outside, "outside", (None, None)),
            (surrounds, "encloses_perimeter", (None, None)),
        ):
            with self.subTest(label=label):
                out = self.inspect(outer, [island])
                row, = out["islands"]
                self.assertTrue(out["topology_checked"])
                self.assertFalse(out["topology_valid"])
                self.assertEqual(out["status"], "invalid")
                self.assertEqual(out["diagnostics"], [{"code": "ISLAND_" + label.upper(), "entity_ids": [outer, island]}])
                self.assertEqual(row["relation"], label)
                self.assertEqual((row["perimeter_edge_index"], row["island_edge_index"]), edges)
                self.assertIsNone(out["s18_candidate_mode"])
        self.assertEqual(self.state(), before)

    def test_contact_including_shared_edge_point_and_one_ulp_strict_lip(self):
        for x0, y0 in ((0.0, 0.0), (2.0**18, -2.0**19)):
            wall = x0+32.0
            outer = self.polygon([(x0, y0), (wall, y0), (wall, y0+41), (x0, y0+41)])
            point = self.polygon([(x0, y0), (x0+9, y0+3), (x0+6, y0+11)])
            self.assertEqual(self.inspect(outer, [point])["islands"][0]["relation"], "boundary_contact")
            for edge, relation, valid in (
                (nextafter(wall, -float("inf")), "strict_inside", True),
                (wall, "boundary_contact", False),
                (nextafter(wall, +float("inf")), "crosses_boundary", False),
            ):
                island = self.polygon([(x0+12, y0+8), (edge, y0+8), (edge, y0+15), (x0+12, y0+15)])
                checked = self.inspect(outer, [island])
                row, = checked["islands"]
                self.assertEqual((row["relation"], checked["topology_valid"]), (relation, valid))
                if not valid:
                    self.assertEqual(row["perimeter_edge_index"], 1)
                    self.assertEqual(row["island_edge_index"], 0)

    def test_unsupported_curved_open_and_mixed_keep_original_and_invalid_native_island_detected(self):
        outer = self.polygon([(0, 0), (48, 0), (48, 35), (0, 35)])
        bow = self.polygon([(6, 6), (12, 12), (6, 12), (12, 6)])
        backtrack = self.polygon([(6, 6), (13, 6), (11, 6), (11, 12), (6, 12)])
        open_island = self.polygon([(6, 6), (12, 6), (12, 12), (6, 12), (6, 6.125)], False)
        curved = self.polygon([(6, 6, -.25), (12, 6), (12, 12), (6, 12)])
        linear = self.polygon([(6, 6), (12, 6), (12, 12), (8, 13), (6, 12)])
        circle = self.circle(18, 20, 2)
        before = self.state()
        for island, problem in ((bow, "ISLAND_SELF_CONTACT_OR_CROSSING"), (backtrack, "ISLAND_ADJACENT_BACKTRACK")):
            result = self.inspect(outer, [island])
            self.assertEqual((result["status"], result["topology_valid"]), ("invalid", False))
            self.assertEqual(result["diagnostics"], [{"code": problem, "entity_ids": [island]}])
        virtual_opts = dict(endpoint_intent="preview_close", max_gap_mm=.25)
        report = self.inspect(outer, [open_island], [mark(outer, "pocket"), mark(open_island, "island", **virtual_opts)])
        self.assertEqual(report["islands"][0]["endpoint_state"], "closure_proposed_only")
        self.assertFalse(report["islands"][0]["preview_closure_applied"])
        self.assertEqual(report["status"], "unsupported")
        for rejected in ([curved], [linear, circle]):
            result = self.inspect(outer, rejected)
            self.assertEqual(result["status"], "unsupported")
            self.assertIsNone(result["topology_valid"])
            self.assertTrue(all(row["relation"] == "not_checked" for row in result["islands"]))
            self.assertIsNone(result["s18_candidate_mode"])
        circular_baseline = self.inspect(outer, [circle])
        self.assertEqual(circular_baseline["s18_candidate_mode"], "pocket_raster")
        self.assertEqual(circular_baseline["islands"][0]["relation"], "strict_inside")
        self.assertNotIn("perimeter_edge_index", circular_baseline["islands"][0])
        with patch.object(engraving_region, "MAX_VERTICES", 4):
            self.refuse("TOO_COMPLEX", self.inspect, outer, [linear])
        self.assertEqual(self.state(), before)

    def test_actual_mcp_strictly_read_only_and_no_recipe_for_unsupported_concave_island(self):
        outer = self.polygon([(0, 0), (48, 0), (48, 35), (0, 35)])
        # A native simple concave island with slanted edges, not the now
        # supported convex oblique or axis-aligned orthogonal L recipe.
        island = self.polygon([(6, 6), (14, 7), (13, 13), (9, 10), (6, 12)])
        params = self.inputs(outer, [island])
        before = self.state()
        expected = self.c.inspect_engraving_region(**params)
        self.assertTrue(expected["topology_valid"])
        self.assertIsNone(expected["s18_candidate_mode"])

        def invoke(ws, name, args):
            payload = json.dumps({"tool": name, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=ws), payload)

        async def checks():
            with (patch("engraving.mcp_bridge.request_tool", side_effect=invoke),
                  patch.object(cam, "preview", side_effect=AssertionError("unexpected calculation")) as generate):
                server = make_server(self.root)
                found = (await server.call_tool("inspect_engraving_region", params)).structured_content["result"]
                self.assertEqual(found, expected)
                for route, extra in (("inspect_engraving_region_recipe", {}), ("preview_engraving_region_toolpath",
                                                                             {"recipe_hash": "a"*64})):
                    denied = await server.call_tool(route, params | {
                        "recipe": {"mode": "pocket_raster"}, "region_hash": found["region_hash"], **extra,
                    })
                    self.assertEqual(denied.structured_content["error"]["code"], "ENGRAVING_REGION_NOT_ELIGIBLE")
                with self.assertRaises(ToolError):
                    await server.call_tool("inspect_engraving_region", params | {"path": "no-file.eng"})
                generate.assert_not_called()
        asyncio.run(checks())
        self.assertEqual(self.state(), before)
