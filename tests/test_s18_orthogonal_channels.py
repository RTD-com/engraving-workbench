"""Prove original finite walls and independent exact nominal distance through registered MCP."""

from fractions import Fraction as F
from itertools import pairwise
from math import inf, nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, pocket_channel_review
from engraving.mcp_bridge import make_server
import test_engraving_region as topology
import test_s18_r12_l_recipe_pair as registered


_TOOL = "inspect_engraving_orthogonal_channels"
_RIM = [(0, 0), (51, 0), (51, 39), (0, 39)]
_U = [(9, 7), (33, 7), (33, 29), (24.25, 29), (24.25, 14), (18, 14), (18, 29), (9, 29)]


def ratio(encoded):
    return F(int(encoded["numerator"]), int(encoded["denominator"]))


def values(sequence):
    return tuple(ratio(v) for v in sequence)


def clamp(v, a, b):
    return min(max(v, min(a, b)), max(a, b))


def distance_sq(p, edge):
    a, b = edge
    return sum((v - clamp(v, x, y))**2 for v, x, y in zip(p, a, b, strict=True))


def edges(vertices):
    return tuple(pairwise((*vertices, vertices[0])))


class OrthogonalChannelTests(unittest.TestCase):
    polygon = topology.EngravingRegionTests.polygon
    circle = topology.EngravingRegionTests.circle
    state = topology.EngravingRegionTests.state
    inputs = topology.EngravingRegionTests.inputs
    tool = registered.S18R12LRecipePairTests.tool

    def setUp(self):
        topology.EngravingRegionTests.setUp(self)
        self.workspace = self.root
        self.server = make_server(self.root)

    def prepare(self, rim, island_ids, origin, diameter, *, axis="x"):
        scope = self.inputs(rim, island_ids)
        region = self.tool("inspect_engraving_region", scope)
        return scope | dict(region_hash=region["region_hash"], units="mm", width_axis=axis,
                            frame_id="显式 工件 XY", origin_drawing_xy_mm=list(origin), cutter_diameter_mm=diameter), region

    def read(self, request):
        before = self.state()
        report = self.tool(_TOOL, request)
        self.assertEqual(report, self.c.inspect_engraving_orthogonal_channels(**request))
        self.assertEqual(self.state(), before)
        self.assertEqual(report["channel_hash"], cam.canonical_digest({k: v for k, v in report.items() if k != "channel_hash"}))
        self.assertEqual(report["band_count"], len(report["bands"]))
        for name in ("global_accessibility_verified", "material_removal_verified", "machine_ready",
                     "toolpath_generated", "writes_files"):
            self.assertIs(report[name], False)
        for content in ("actions", "steps", "cuts", "geometry"):
            self.assertNotIn(content, report)
        return report

    def refuse(self, request, code):
        before = self.state()
        error = self.tool(_TOOL, request, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertEqual(self.state(), before)

    def check_finite_provenance(self, report, known):
        axis = 0 if report["width_axis"] == "x" else 1
        t = 1 - axis
        band_boxes = []
        for row in report["bands"]:
            original = values(row["open_bounds_xy_mm"]["drawing"])
            for previous in band_boxes:
                self.assertTrue(previous[2] <= original[0] or original[2] <= previous[0]
                                or previous[3] <= original[1] or original[3] <= previous[1])
            band_boxes.append(original)
            for j, wall in enumerate(row["walls"]):
                a, b = edges(known[wall["entity_id"]])[wall["edge_index"]]
                self.assertEqual((a[axis], b[axis]), (original[axis + 2*j],)*2)
                self.assertLessEqual(min(a[t], b[t]), original[t])
                self.assertGreaterEqual(max(a[t], b[t]), original[t+2])
            self.assertGreater(ratio(row["width_mm"]["drawing"]), 0)
            if row["status"] == "locally_closed":
                self.assertLessEqual(max(map(ratio, row["width_mm"].values())), F(report["cutter_diameter_mm"]))
                self.assertIsNone(row["nominal_center_witness"])
            if row["status"] == "candidate":
                witness = row["nominal_center_witness"]
                actual = values(witness["work_xy_mm"])
                drawing = values(witness["drawing_roundtrip_xy_mm"])
                origin = tuple(map(F, report["origin_drawing_xy_mm"]))
                exact_drawing = tuple(v+o for v, o in zip(actual, origin, strict=True))
                distances = [distance_sq(p, edge) for p in (exact_drawing, drawing)
                             for points in known.values() for edge in edges(points)]
                self.assertGreater(min(distances), (F(report["cutter_diameter_mm"])/2)**2)
                self.assertGreater(ratio(witness["smallest_checked_clearance_squared_mm2"]),
                                   (F(report["cutter_diameter_mm"])/2)**2)
        # Independent shoelace check that the disjoint open strips account for
        # the original geometric interior up to event lines (not cutter coverage).
        areas = [abs(sum(F(a[0])*F(b[1])-F(a[1])*F(b[0]) for a, b in edges(ring)))/2 for ring in known.values()]
        self.assertEqual(sum((x1-x0)*(y1-y0) for x0, y0, x1, y1 in band_boxes), areas[0]-sum(areas[1:]))

    def test_u_internal_narrow_channel_exact_threshold_near_far_winding_and_existing_gap(self):
        for x, y, sign in ((16.5, -12.375, 1), (682_193.125, -532_710.75, -1)):
            with self.subTest(x=x, sign=sign):
                def placed(points):
                    return [(x+sign*a, y+b) for a, b in (points if sign > 0 else points[::-1])]

                outer, island = placed(_RIM), placed(_U)
                rim = self.polygon(outer)
                keep = self.polygon(island)
                unrelated = self.circle(x+sign*4, y+3, .625)
                self.c.select_entities([unrelated])
                source = (x-sign*2.375, y+1.125)
                token, region = self.prepare(rim, [keep], source, 6.25)
                self.assertEqual(region["s18_candidate_mode"], "orthogonal_u_island_pocket")
                gap_request = {k: v for k, v in token.items() if k in {
                    "assignments", "draft_hash", "document_id", "expected_revision", "region_hash",
                    "pocket_id", "cutter_diameter_mm"}}
                gap = self.tool("inspect_engraving_linear_island_clearance", gap_request | {"island_id": keep})
                self.assertEqual(gap["gap_vs_cutter"], "greater")  # The old outer→island scalar misses the U throat.
                expected = (*sorted([x+sign*18, x+sign*24.25]), y+14, y+29)
                box = (expected[0], expected[2], expected[1], expected[3])
                for d, status, relation in ((nextafter(6.25, 0), "candidate", "greater"),
                                             (6.25, "locally_closed", "equal"),
                                             (nextafter(6.25, inf), "locally_closed", "less")):
                    with patch.object(cam, "preview", side_effect=AssertionError("diagnostic ran CAM")):
                        report = self.read(token | {"cutter_diameter_mm": d})
                    self.check_finite_provenance(report, {rim: outer, keep: island})
                    row, = [r for r in report["bands"] if values(r["open_bounds_xy_mm"]["drawing"]) == box]
                    self.assertEqual(row["status"], status)
                    self.assertEqual(row["width_vs_diameter"], dict.fromkeys(row["width_vs_diameter"], relation))
                    self.assertEqual({w["entity_id"] for w in row["walls"]}, {keep})
                self.assertEqual(self.tool("inspect_engraving_linear_island_clearance",
                                           gap_request | {"island_id": keep}), gap)
                self.assertEqual(self.tool("inspect_engraving_region",
                                           {k: v for k, v in token.items() if k in {
                                            "assignments", "draft_hash", "pocket_id", "island_ids", "document_id",
                                            "expected_revision"}}), region)

    def test_two_genuine_keepout_edges_in_l_rim_and_both_width_axes(self):
        def rectangle(a, b, c, d):
            return [(a, b), (c, b), (c, d), (a, d)]
        outer = [(0, 0), (72, 0), (72, 22), (47, 22), (47, 55), (0, 55)]
        left, right = rectangle(8, 7, 21.125, 18), rectangle(24.875, 10, 35, 17)
        rim, a, b = [self.polygon(boundary) for boundary in (outer, left, right)]
        original, original_topology = self.prepare(rim, [a, b], [2.125, -.75], 4.125)
        self.assertEqual(original_topology["s18_candidate_mode"], "orthogonal_l_perimeter_two_rectangular_islands_pocket")
        for order in ([a, b], [b, a]):
            token, _ = self.prepare(rim, order, [2.125, -.75], 4.125)
            report = self.read(token)
            target, = [row for row in report["bands"] if values(row["open_bounds_xy_mm"]["drawing"])
                       == (21.125, 10, 24.875, 17)]
            self.assertEqual(report["island_ids"], order)
            self.assertEqual(target["walls"], [{"entity_id": a, "edge_index": 1}, {"entity_id": b, "edge_index": 3}])
            self.assertEqual(target["status"], "locally_closed")
            self.check_finite_provenance(report, {rim: outer, a: left, b: right})
            flipped = self.read(token | {"width_axis": "y"})
            self.assertNotEqual(flipped["channel_hash"], report["channel_hash"])
            self.check_finite_provenance(flipped, {rim: outer, a: left, b: right})
            for row in flipped["bands"]:
                xmin, ymin, xmax, ymax = values(row["open_bounds_xy_mm"]["drawing"])
                self.assertFalse((xmin+xmax)/2 > 47 and (ymin+ymax)/2 > 22)
        self.refuse(original | {"island_ids": [b, a]}, "STALE_ENGRAVING_REGION")

    def test_u_rim_excludes_actual_open_notch_without_new_cam_shape_eligibility(self):
        rim_outline = [(0, 0), (45, 0), (45, 38), (26, 38), (26, 16), (15, 16), (15, 38), (0, 38)]
        island_outline = [(3, 21), (13, 21), (13, 32), (3, 32)]
        rim, island = self.polygon(rim_outline), self.polygon(island_outline[::-1])
        args, verified = self.prepare(rim, [island], [4.125, -3.875], 3.)
        self.assertTrue(verified["topology_valid"])
        self.assertIsNone(verified["s18_candidate_mode"])
        review = self.read(args)
        cell, = [band for band in review["bands"] if values(band["open_bounds_xy_mm"]["drawing"])
                 == (13, 21, 15, 32)]
        self.assertEqual(cell["status"], "locally_closed")
        self.assertEqual(cell["walls"], [{"entity_id": island, "edge_index": 1}, {"entity_id": rim, "edge_index": 5}])
        for band in review["bands"]:
            left, low, right, top = values(band["open_bounds_xy_mm"]["drawing"])
            self.assertFalse(15 < (left + right)/2 < 26 and (low + top)/2 > 16)

    def test_unknown_if_width_threshold_rounds_or_strip_point_is_near_end_wall(self):
        # Three positive drawing passages: rounding crosses a width threshold;
        # distinct original coordinates merge; a wide band has no tested safe
        # midpoint because of its real short backwall distance.
        rim = self.polygon(_RIM)
        right = nextafter(22., inf)
        u = [(9,7), (33,7), (33,29), (right,29), (right,14), (18,14), (18,29), (9,29)]
        island = self.polygon(u)
        token, _ = self.prepare(rim, [island], [-621_315.25, 413_110.125], 4.)
        report = self.read(token)
        row, = [r for r in report["bands"] if values(r["open_bounds_xy_mm"]["drawing"]) == (18,14,right,29)]
        self.assertTrue(report["frame_preserves_coordinate_order"])
        self.assertEqual(row["width_vs_diameter"], {"drawing": "greater", "work_exact": "greater",
                                                    "work_represented": "equal", "drawing_roundtrip": "equal"})
        self.assertEqual((row["status"], row["reason"]), ("unknown", "represented_width_crosses_diameter_threshold"))
        tiny = 2**-50
        keep = self.polygon([(tiny, 6), (11, 6), (11, 13), (tiny, 13)])
        lost, topology_report = self.prepare(rim, [keep], [-650_000, 300_000], 1.)
        self.assertTrue(topology_report["topology_valid"])
        report = self.read(lost)
        self.assertFalse(report["frame_preserves_coordinate_order"])
        self.assertEqual(report["counts"], {"unknown": report["band_count"]})
        self.assertTrue(all(r["reason"] == "frame_coordinate_order_lost" for r in report["bands"]))
        row, = [r for r in report["bands"] if values(r["open_bounds_xy_mm"]["drawing"]) == (0,6,tiny,13)]
        self.assertEqual(ratio(row["width_mm"]["drawing"]), F(tiny))
        self.assertEqual(ratio(row["width_mm"]["work_represented"]), 0)
        u = self.polygon([(9,7),(33,7),(33,24),(24,24),(24,22),(16,22),(16,24),(9,24)])
        shallow, _ = self.prepare(rim, [u], [0., 0.], 4.)
        band, = [r for r in self.read(shallow)["bands"]
                 if values(r["open_bounds_xy_mm"]["drawing"]) == (16,22,24,24)]
        self.assertEqual(band["reason"], "midpoint_clearance_not_proven")
        self.assertIsNone(band["nominal_center_witness"])
        self.assertEqual(band["status"], "unknown")
        self.assertEqual(band["width_vs_diameter"]["drawing"], "greater")

    def test_unsupported_unreviewed_late_change_and_registered_strict_input(self):
        rim = self.polygon(_RIM)
        regular = self.polygon([(6,6),(17,6),(17,15),(6,15)])
        oblique = self.polygon([(8,9),(11,6),(15,12),(12,14)])
        contact = self.polygon([(0,9),(11,9),(11,14),(0,14)])
        arc = self.circle(13, 17, 3.)
        for unusable in (oblique, contact, arc):
            bad, _ = self.prepare(rim, [unusable], [0., 0.], 3.)
            self.refuse(bad, "ENGRAVING_REGION_NOT_ELIGIBLE")
        checked, _ = self.prepare(rim, [regular], [0., 0.], 3.)
        self.refuse(checked | {"region_hash": "0"*64}, "STALE_ENGRAVING_REGION")
        self.refuse(checked | {"frame_id": " "}, "INVALID_ARGUMENT")
        self.refuse(checked | {"origin_drawing_xy_mm": [-999_999., 0.]}, "TOO_COMPLEX")
        with self.assertRaises(ToolError):
            self.tool(_TOOL, checked | {"depth_mm": 1.})
        with self.assertRaises(ToolError):
            self.tool(_TOOL, {k: v for k, v in checked.items() if k != "cutter_diameter_mm"})

        original = pocket_channel_review.inspect

        def moves_after_compute(*a, **kw):
            result = original(*a, **kw)
            self.c.move_entities([regular], [0.125, 0.], **self.c.guard())
            return result

        with patch.object(pocket_channel_review, "inspect", side_effect=moves_after_compute):
            response = self.tool(_TOOL, checked, error=True)
            self.assertEqual(response["code"], "STALE_DOCUMENT")
        self.refuse(checked, "STALE_DOCUMENT")
        self.refuse(checked | self.c.guard(), "STALE_ENGRAVING_INTENT")
