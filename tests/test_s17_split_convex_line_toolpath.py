"""Original split LINE contours, true oblique compensation, and unchanged S17 separation."""

from decimal import Decimal as D, localcontext
from math import cos, inf, nextafter, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, convex_line_contour_toolpath
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark
from test_s13_machining_setup import declare
import test_s18_r12_l_recipe_pair as registered

_TOOL = "preview_convex_line_contour_toolpath"
_TRIANGLE = ((0., 0.), (20., 0.), (7., 17.))
_PENTAGON = ((0., 0.), (20., 1.), (26., 17.), (8., 23.), (-3., 10.))


class SplitConvexLineToolpathTests(unittest.TestCase):
    tool = registered.S18R12LRecipePairTests.tool

    def setUp(self):
        self.c = Commands()
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.server = make_server(self.workspace)

    def state(self):
        doc = self.c.document
        return (self.c.get_document(), doc.drawing, doc.selection, doc.selection_epoch,
                tuple(doc._history), {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def native(self, points):
        return [dict(entity_id=self.c.create_line(a, b, **self.c.guard())["entity_id"], reverse=False)
                for a, b in zip(points, points[1:] + points[:1], strict=True)]

    def fixture(self, points, origin=(0., 0.), *, mirror=False, gap=False):
        X, Y = origin
        vertices = tuple((X-x if mirror else X+x, Y+y) for x, y in points)
        payload = ezdxf.new("R12")
        model = payload.modelspace()
        layers = [f"original rail {i}" for i in range(len(vertices))]
        for i in reversed(range(len(vertices))):
            payload.layers.new(layers[i])
            a, b = vertices[i], vertices[(i+1) % len(vertices)]
            if gap and i == 0:
                a = nextafter(a[0], inf), a[1]
            if i % 2:
                a, b = b, a
            model.add_line(a, b, dxfattribs={"layer": layers[i]})
        path = self.workspace / f"原始各边{len(vertices)}.dxf"
        payload.saveas(path)
        self.assertEqual(self.tool("preflight_dxf", {"path": path.name})["units"]["error"]["code"], "UNIT_REQUIRED")
        result = self.tool("import_dxf", {"path": path.name, "source_unit": "mm", **self.c.guard()})
        self.assertEqual(result["entity_count"], len(vertices))
        by_layer = {row["layer"]: row for row in self.c.list_entities(**self.c.guard())["entities"]}
        edges = []
        for i, layer in enumerate(layers):
            self.assertEqual(by_layer[layer]["type"], "LINE")
            edges.append(dict(entity_id=by_layer[layer]["id"], reverse=bool(i % 2)))
        return edges, vertices

    def request(self, edges, origin=(0., 0.), side="outside", intent="profile", **options):
        spec = dict(mode="closed_profile", compensation=side, tool_diameter_mm=3.75, depth_mm=2.375,
                    max_stepdown_mm=.875, safety_z_mm=4.125, stock_bounds_mm=[-55., -40., 64., 67.],
                    work_origin_mm=list(origin)) | options
        setup = declare(cam.parameters(spec), "split-convex-native")
        if intent == "through_cut":
            setup["stock"]["thickness_mm"] = spec["depth_mm"]
        return dict(edges=edges, spec=spec, setup=setup, intent=intent, **self.c.guard())

    def refused(self, args, code):
        prior = self.state()
        with self.assertRaises(WorkbenchError) as err:
            getattr(self.c, _TOOL)(**args)
        self.assertEqual(err.exception.code, code, err)
        reply = self.tool(_TOOL, args, error=True)
        self.assertEqual(reply["code"], code, reply)
        self.assertFalse(set(reply) & {"steps", "cut_sources", "model_hash"})
        self.assertEqual(self.state(), prior)

    def pages(self, args):
        first = self.tool(_TOOL, args | {"limit": 5})
        self.assertEqual(first, getattr(self.c, _TOOL)(**args, limit=5))
        page, steps, sources = first, [], []
        while True:
            self.assertEqual(page["model_hash"], first["model_hash"])
            steps.extend(page["steps"])
            sources.extend(page["cut_sources"])
            if page["next_offset"] is None:
                break
            page = self.tool(_TOOL, args | {"offset": page["next_offset"], "limit": 7,
                                           "model_hash": first["model_hash"]})
        return first, steps, {src["action_index"]: src for src in sources}

    @staticmethod
    def _work_draw(point, origin):
        p = tuple(map(D.from_float, point[:2]))
        rounded = tuple(D.from_float(v+o) - D.from_float(o) for v, o in zip(point[:2], origin, strict=True))
        return p, rounded

    def prove(self, args, vertices, sign):
        report, steps, sources = self.pages(args)
        n = len(vertices)
        side = args["spec"]["compensation"]
        outside = side == "outside"
        self.assertEqual(report["scope"], convex_line_contour_toolpath.SCOPE)
        self.assertEqual(report["source_edges"], args["edges"])
        self.assertEqual(report["entity_ids"], report["source"]["entity_ids"])
        self.assertEqual(report["entity_ids"], [row["entity_id"] for row in args["edges"]])
        self.assertEqual(report["winding"], "counterclockwise" if sign == 1 else "clockwise")
        self.assertEqual(report["intent"], args["intent"])
        self.assertEqual(report["corner_policy"], "rounded_convex_vertex" if outside else "inset_line_intersection")
        self.assertEqual(report["stock_verification"], "bounded_cutter_center_xy_including_directed_arc_extrema")
        self.assertFalse(report["machine_ready"] or report["toolpath_exportable"] or report["writes_files"])
        origin = args["spec"]["work_origin_mm"]
        points = tuple(tuple(D.from_float(v)-D.from_float(o) for v, o in zip(p, origin, strict=True)) for p in vertices)
        bounds = report["centerline_bounds_work_xy_mm"]
        count = n*(2 if outside else 1) + 2
        self.assertEqual(len(steps), count*3)
        self.assertEqual(len(sources), (count-2)*3)
        with localcontext() as ctx:
            ctx.prec = 85
            radius = D.from_float(args["spec"]["tool_diameter_mm"]) / 2
            threshold = D("1e-9")*2
            for layer, depth in enumerate((-.875, -1.75, -args["spec"]["depth_mm"])):
                entry, *cuts, leave = steps[count*layer:count*(layer+1)]
                self.assertEqual([entry["motion"], leave["motion"]], ["approach", "retract"])
                self.assertEqual(entry["start_mm"], leave["end_mm"])
                self.assertEqual(entry["start_mm"][2], args["spec"]["safety_z_mm"])
                self.assertEqual(len([row for row in cuts if row["type"] == "arc"]), n if outside else 0)
                self.assertEqual(entry["end_mm"], cuts[0]["start_mm"])
                self.assertEqual(leave["start_mm"], cuts[-1]["end_mm"])
                self.assertNotIn(entry["index"], sources)
                self.assertNotIn(leave["index"], sources)
                self.assertEqual(cuts[-1]["end_mm"], cuts[0]["start_mm"])
                for before, after in zip(cuts, cuts[1:]):
                    self.assertEqual(before["end_mm"], after["start_mm"])
                for j, cut in enumerate(cuts):
                    i = j//2 if outside else j
                    arc = outside and bool(j % 2)
                    idx = (i+1) % n
                    a, b = points[i], points[idx]
                    x, y = b[0]-a[0], b[1]-a[1]
                    unit = (x*x + y*y).sqrt()
                    self.assertEqual(cut["path_ref"], [layer, 0])
                    self.assertEqual(cut["entity_id"], args["edges"][0]["entity_id"])
                    self.assertEqual(cut["start_mm"][2], depth)
                    self.assertEqual(cut["end_mm"][2], depth)
                    self.assertTrue(cut["path_closed"])
                    provenance = sources[cut["index"]]
                    indices = [i, idx] if arc else [i]
                    self.assertEqual(provenance["edge_indices"], indices)
                    self.assertEqual(provenance["entity_ids"], [args["edges"][k]["entity_id"] for k in indices])
                    self.assertEqual(provenance["reversals"], [args["edges"][k]["reverse"] for k in indices])
                    if arc:
                        self.assertEqual(provenance["source_kind"], "rounded_corner")
                        self.assertEqual(cut["type"], "arc")
                        self.assertGreater(sign*cut["sweep_deg"], 0)
                        self.assertLess(abs(cut["sweep_deg"]), 180)
                        self.assertAlmostEqual(cut["radius_mm"], float(radius), delta=0)
                        for center in self._work_draw(cut["center_mm"], origin):
                            self.assertEqual(center, b)
                        for key in ("start_mm", "end_mm"):
                            for px, py in self._work_draw(cut[key], origin):
                                distance = ((px-b[0])**2 + (py-b[1])**2).sqrt()
                                self.assertLess(abs(distance-radius), threshold)
                        begin, sweep = cut["start_angle_deg"], cut["sweep_deg"]
                        probes = [begin+sweep*i/31 for i in range(32)]
                        probes.extend(k for k in range(-360, 721, 90)
                                      if min(begin, begin+sweep) <= k <= max(begin, begin+sweep))
                        for angle in probes:
                            cx, cy, _ = cut["center_mm"]
                            px, py = cx+float(radius)*cos(radians(angle)), cy+float(radius)*sin(radians(angle))
                            self.assertTrue(bounds[0]-1e-12 <= px <= bounds[2]+1e-12)
                            self.assertTrue(bounds[1]-1e-12 <= py <= bounds[3]+1e-12)
                    else:
                        self.assertEqual(cut["type"], "line")
                        self.assertEqual(provenance["source_kind"], "parallel_edge")
                        for u, v in zip(self._work_draw(cut["start_mm"], origin), self._work_draw(cut["end_mm"], origin),
                                        strict=True):
                            for px, py in (u, v, ((u[0]+v[0])/2, (u[1]+v[1])/2)):
                                distance = sign*(x*(py-a[1])-y*(px-a[0]))/unit
                                self.assertLess(abs(distance-(-radius if outside else radius)), threshold)
                                if not outside:
                                    for q, r in zip(points, points[1:] + points[:1], strict=True):
                                        dx, dy = r[0]-q[0], r[1]-q[1]
                                        actual = sign*(dx*(py-q[1])-dy*(px-q[0]))/(dx*dx+dy*dy).sqrt()
                                        self.assertGreaterEqual(actual, radius-threshold)
                            dx, dy = v[0]-u[0], v[1]-u[1]
                            self.assertGreater(dx*x+dy*y, 0)
        return report

    def test_real_near_triangle_and_mirrored_far_pentagon_mcp_nontrivial_slopes_in_and_out(self):
        for points, origin, mirror in ((_TRIANGLE, (0., 0.), False),
                                       (_PENTAGON, (498_632.125, -594_592.375), True)):
            with self.subTest(points=len(points), origin=origin):
                self.c = Commands()
                edges, vertices = self.fixture(points, origin, mirror=mirror)
                marker = self.c.create_line([-3., 2.], [2., 3.], **self.c.guard())["entity_id"]
                self.c.select_entities([marker])
                before = self.state()
                direction = "clockwise" if mirror else "counterclockwise"
                signed = -1 if mirror else 1
                report = self.prove(self.request(edges, origin, "outside", direction=direction), vertices, signed)
                inner = self.prove(self.request(edges, origin, "inside", "through_cut", direction=direction),
                                   vertices, signed)
                self.assertNotEqual(inner["model_hash"], report["model_hash"])
                self.assertEqual(inner["stock"]["thickness_mm"], inner["parameters"]["depth_mm"])
                reverse = [{"entity_id": row["entity_id"], "reverse": not row["reverse"]} for row in reversed(edges)]
                self.prove(self.request(reverse, origin, "outside"), vertices[:1] + tuple(reversed(vertices[1:])), -signed)
                self.assertEqual(self.state(), before)

    def test_extreme_beyond_rails_one_ulp_or_dropped_edge_never_return_prefix(self):
        edges = self.native(_TRIANGLE)
        tight = self.request(edges, stock_bounds_mm=[-5., -5., 21.75, 21.75])
        self.refused(tight | {"limit": 1}, "OUT_OF_BOUNDS")
        limit_x = 20.+tight["spec"]["tool_diameter_mm"]/2
        snug = self.request(edges, stock_bounds_mm=[-5., -5., limit_x, 21.75])
        valid = self.tool(_TOOL, snug | {"limit": 1})
        self.assertEqual(valid["centerline_bounds_work_xy_mm"][2], limit_x)
        early = self.request(edges, stock_bounds_mm=[-5., -5., nextafter(limit_x, -inf), 21.75])
        self.refused(early | {"limit": 1}, "OUT_OF_BOUNDS")
        self.refused(self.request(edges, side="inside", tool_diameter_mm=16.) | {"limit": 1}, "OFFSET_COLLAPSE")

        # The intersected polygon would still have a positive region at R4,
        # but this chamfer is erased. This route cannot silently drop it.
        chamfer = self.native(((0., 0.), (22., 0.), (24., 2.), (24., 16.), (0., 16.)))
        self.assertEqual(self.tool(_TOOL, self.request(chamfer, side="inside", tool_diameter_mm=6.))["step_count"], 21)
        self.refused(self.request(chamfer, side="inside", tool_diameter_mm=8.) | {"limit": 1}, "OFFSET_COLLAPSE")

    def test_input_and_provenance_guards_and_suspect_precision(self):
        edges, _ = self.fixture(_TRIANGLE, gap=True)
        self.refused(self.request(edges), "INVALID_CONVEX_LINE_CHAIN")
        edges = self.native(_TRIANGLE)
        args = self.request(edges)
        self.refused(args | {"edges": [edges[0], edges[2], edges[1]]}, "INVALID_CONVEX_LINE_CHAIN")
        self.refused(args | {"edges": [edges[0], edges[1], edges[1]]}, "INVALID_ARGUMENT")
        self.refused(self.request(edges, direction="clockwise"), "INVALID_DIRECTION")
        self.refused(args | {"intent": "through_cut"}, "INVALID_CONTOUR_DEPTH")
        with self.assertRaises(WorkbenchError) as outcome:
            getattr(self.c, _TOOL)(**(args | {"intent": "trace"}))
        self.assertEqual(outcome.exception.code, "INVALID_CONTOUR_INTENT")
        with self.assertRaises(ToolError):
            self.tool(_TOOL, args | {"intent": "trace"})
        with self.assertRaises(ToolError):
            self.tool(_TOOL, args | {"edges": edges+[dict(edges[0], guess=True)]})
        before = self.state()
        manual = {key: value for key, value in args.items() if key != "edges"}
        error = self.tool("preview_design_toolpath", manual | {"entity_ids": [e["entity_id"] for e in edges]}, error=True)
        self.assertEqual(error["code"], "OPEN_CONTOUR")
        self.assertEqual(self.state(), before)
        plan = self.tool(_TOOL, args | {"limit": 1})
        self.refused(args | {"offset": 1}, "PREVIEW_MISMATCH")
        altered = self.request(edges[1:] + edges[:1])
        self.refused(altered | {"offset": 1, "model_hash": plan["model_hash"]}, "PREVIEW_MISMATCH")
        self.c.set_contour_roles([mark(edges[0]["entity_id"], "on_line")], **self.c.guard())
        self.refused(args | {"offset": 1, "model_hash": plan["model_hash"]}, "STALE_DOCUMENT")
        self.refused(args | self.c.guard(), "INVALID_CONVEX_LINE_PROFILE_SOURCE")
        self.c.undo(**self.c.guard())
        self.refused(args | self.c.guard() | {"offset": 1, "model_hash": plan["model_hash"]}, "PREVIEW_MISMATCH")
        self.c.update_layer("0", locked=True, **self.c.guard())
        self.refused(args | self.c.guard(), "INVALID_CONVEX_LINE_PROFILE_SOURCE")
        self.c.update_layer("0", locked=False, off=True, **self.c.guard())
        self.refused(args | self.c.guard(), "INVALID_CONVEX_LINE_PROFILE_SOURCE")
        self.c.update_layer("0", off=False, **self.c.guard())

        crossing = self.native(((0., 0.), (17., 13.), (0., 13.), (17., 0.)))
        self.refused(self.request(crossing), "UNSUPPORTED_CONVEX_LINE_PROFILE")
        almost_straight = self.native(((0., 0.), (20., 0.), (10., 1e-12)))
        self.refused(self.request(almost_straight) | {"limit": 1}, "CONVEX_LINE_PROFILE_PRECISION")
        almost_concave = self.native(((0., 0.), (20., 0.), (20., 12.), (10., nextafter(12., -inf)), (0., 12.)))
        self.refused(self.request(almost_concave), "UNSUPPORTED_CONVEX_LINE_PROFILE")
        origin = (594_721.375, -398_313.125)
        self.c = Commands()
        far, _ = self.fixture(_PENTAGON, origin)
        self.refused(self.request(far, origin, tool_diameter_mm=4e-8) | {"limit": 1}, "CONVEX_LINE_PROFILE_PRECISION")

    def test_sixteen_native_sides_budget_and_revision_change_during_page_are_atomic(self):
        outer = tuple((2.*i, i*i/4.) for i in range(-7, 8)) + ((0., 51.),)
        self.assertEqual(len(outer), 16)
        edges = self.native(outer)
        args = self.request(edges, tool_diameter_mm=1.25, depth_mm=.625)
        report = self.tool(_TOOL, args)
        self.assertEqual(report["step_count"], 34)
        self.assertEqual(len(report["cut_sources"]), 32)
        too_many = self.native(outer + ((-12., 62.),))
        with self.assertRaises(ToolError):
            self.tool(_TOOL, self.request(too_many))
        before = self.state()
        page = self.c._page_split_contour_toolpath

        def revise(*values):
            result = page(*values)
            self.c.create_line([0., -8.], [2., -7.], **self.c.guard())
            return result

        with patch.object(self.c, "_page_split_contour_toolpath", side_effect=revise):
            reply = self.tool(_TOOL, args | {"limit": 1}, error=True)
        self.assertEqual(reply["code"], "STALE_DOCUMENT")
        self.assertNotIn("steps", reply)
        self.assertEqual(self.state()[-1], before[-1])
        self.assertFalse(self.c.document.drawing.cam_operations)


if __name__ == "__main__":
    unittest.main()
