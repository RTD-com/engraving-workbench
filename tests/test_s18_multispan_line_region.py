"""Registered MCP, public R12 and independent finite-distance multispan witnesses."""

from fractions import Fraction as F
from math import inf, nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, pocket_multispan
from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_s13_machining_setup import declare
import test_s17_split_convex_line_toolpath as support

_TOOL = "preview_multispan_line_region_toolpath"
_FORK = ((0., 0.), (65., 0.), (68., 54.), (50., 54.), (46., 24.), (24., 24.), (20., 54.), (0., 54.))
_COMB = ((0., 0.), (105., 4.), (103., 61.), (84., 61.), (79., 30.), (68., 30.),
         (63., 66.), (47., 66.), (43., 42.), (31., 45.), (26., 65.), (1., 61.))


def _throat(width, drawing_y=0.):
    p = ((0., 0.), (20., 0.), (20., 9.), (40., 9.), (40., 0.), (60., 0.),
         (60., 25.), (40., 25.), (40., 9.+width), (20., 9.+width), (20., 25.), (0., 25.))
    return tuple((x+y/8, y+drawing_y) for x, y in p)


def _edges(vertices):
    return zip(vertices, vertices[1:] + vertices[:1], strict=True)


def _intersections(vertices, y):
    return sorted(ax+(bx-ax)*(y-ay)/(by-ay) for (ax, ay), (bx, by) in _edges(vertices)
                  if min(ay, by) <= y < max(ay, by))


def _distance(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    t = max(0, min(1, ((p[0]-a[0])*dx+(p[1]-a[1])*dy)/(dx*dx+dy*dy)))
    return (p[0]-a[0]-t*dx)**2 + (p[1]-a[1]-t*dy)**2


def _finite_distance(a, b, lo, hi, y):
    # With intersection ruled out separately, the four endpoint projections
    # give an independent exact minimum between the two finite segments.
    return min(_distance((lo, y), a, b), _distance((hi, y), a, b),
               (a[0]-min(hi, max(lo, a[0])))**2+(a[1]-y)**2,
               (b[0]-min(hi, max(lo, b[0])))**2+(b[1]-y)**2)


class MultispanLineRegionTests(unittest.TestCase):
    Support = support.SplitConvexLineToolpathTests
    setUp, tool, state, fixture, native = Support.setUp, Support.tool, Support.state, Support.fixture, Support.native

    def request(self, edges, origin=(0., 0.), mode=pocket_multispan.MODE, **overrides):
        spec = dict(mode="slanted_pocket", tool_diameter_mm=4., stepover_mm=3.5, depth_mm=2.375,
                    max_stepdown_mm=.875, safety_z_mm=4.25, stock_bounds_mm=[-140., -32., 140., 100.],
                    work_origin_mm=list(origin)) | overrides
        setup = declare(cam.parameters(spec), "multispan-native")
        return dict(edges=edges, spec=spec | {"mode": mode}, setup=setup, **self.c.guard())

    def refuse(self, args, code, tool=_TOOL, *, both=True, message_parts=()):
        before = self.state()
        failure = self.tool(tool, args, error=True)
        self.assertEqual(failure["code"], code, failure)
        self.assertTrue({"steps", "model_hash", "scan_spans", "scan_rows", "scan_witness_hash"}.isdisjoint(failure))
        for part in message_parts:
            self.assertIn(part, failure["message"])
        if both:
            with self.assertRaises(WorkbenchError) as problem:
                getattr(self.c, tool)(**args)
            self.assertEqual(problem.exception.code, code)
            self.assertEqual(str(problem.exception), failure["message"])
        self.assertEqual(self.state(), before)

    def _pages(self, args):
        first = self.tool(_TOOL, args | {"limit": 100})
        self.assertEqual(first, self.c.preview_multispan_line_region_toolpath(**args, limit=100))
        page, steps = first, []
        while True:
            self.assertEqual(page["scan_witness_hash"], first["scan_witness_hash"])
            self.assertEqual(page["scan_spans"], first["scan_spans"])
            steps.extend(page["steps"])
            if page["next_offset"] is None:
                return first, steps
            page = self.tool(_TOOL, args | {"limit": 100, "offset": page["next_offset"], "model_hash": first["model_hash"]})

    def _prove(self, args, vertices, max_spans, winding):
        state = self.state()
        report, steps = self._pages(args)
        self.assertEqual(report["scope"], pocket_multispan.SCOPE)
        self.assertEqual(report["outer_winding"], winding)
        self.assertEqual(report["source_edges"], args["edges"])
        self.assertEqual(report["source"]["entity_ids"], [e["entity_id"] for e in args["edges"]])
        self.assertEqual(report["island_ids"], [])
        self.assertTrue(report["residual_material_possible"])
        self.assertTrue(all(report[k] is False for k in ("coverage_verified", "machine_ready", "supports_save",
                                                         "supports_export", "toolpath_exportable", "writes_files")))
        self.assertEqual(report["all_nonadjacent_pairs_checked_per_frame"], (len(vertices)*(len(vertices)-3))//2)
        self.assertEqual(report["depths_mm"], [-.875, -1.75, -2.375])
        self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(steps, steps[1:])))
        ox, oy = args["spec"]["work_origin_mm"]
        drawing = tuple(tuple(map(F, p)) for p in vertices)
        ideal = tuple((x-F(ox), y-F(oy)) for x, y in drawing)
        native_frames = (tuple(tuple(F(float(x)) for x in p) for p in ideal), ideal,
                         tuple((F(x-ox), F(y-oy)) for x, y in vertices))

        def maps(p):
            x, y = p
            return (F(x), F(y)), (F(x+ox)-F(ox), F(y+oy)-F(oy)), (F((x+ox)-ox), F((y+oy)-oy))

        witnesses = report["scan_spans"]
        counts = {}
        for src in witnesses:
            row = src["scan_row"]
            self.assertEqual(src["span_in_travel_order"], counts.get(row, 0))
            counts[row] = counts.get(row, 0)+1
            p, q = src["start_work_xy_mm"], src["end_work_xy_mm"]
            self.assertEqual(p[0] < q[0], not row % 2)
            for key, bound in (("start_edge_indices", p), ("end_edge_indices", q)):
                self.assertTrue(src[key] and set(src[key]) <= set(range(len(vertices))))
                ring = native_frames[0]
                self.assertLess(min(_distance(tuple(map(F, bound)), ring[i], ring[(i+1) % len(ring)]) for i in src[key]),
                                F("2.000003")**2)
            for (a, y), (b, ey), ring in zip(maps(p), maps(q), native_frames, strict=True):
                lo, hi = sorted((a, b))
                self.assertEqual(y, ey)
                xs = _intersections(ring, y)
                self.assertTrue(any(left < lo < hi < right for left, right in zip(xs[::2], xs[1::2], strict=True)))
                self.assertTrue(all(_finite_distance(u, v, lo, hi, y) > 4 for u, v in _edges(ring)))
        self.assertEqual(max(counts.values()), max_spans)
        self.assertEqual({r["scan_row"]: r["span_count"] for r in report["scan_rows"]}, counts)
        self.assertEqual(sorted(list(counts)+report["empty_scan_rows"]), list(range(report["sampled_row_count"])))
        found, same_row_crosses = set(), 0
        for i, act in enumerate(steps):
            layer, path = act["path_ref"]
            self.assertEqual(act["index"], i)
            self.assertEqual(act["type"], "line")
            self.assertIs(act["path_closed"], False)
            self.assertEqual(act["entity_id"], args["edges"][0]["entity_id"])
            p, q = act["start_mm"], act["end_mm"]
            if act["motion"] == "connect":
                self.assertEqual(p[2], q[2])
                self.assertEqual(p[2], args["spec"]["safety_z_mm"])
                self.assertEqual(steps[i-1]["motion"], "retract")
                self.assertEqual(steps[i+1]["motion"], "approach")
                if p[1] == q[1]:
                    lo, hi = sorted((F(p[0]), F(q[0])))
                    same_row_crosses += any(lo < x < hi for x in _intersections(ideal, F(p[1])))
            elif act["motion"] == "cut":
                self.assertNotIn((layer, path), found)
                found.add((layer, path))
                src = witnesses[path]
                self.assertEqual((p[:2], q[:2]), (src["start_work_xy_mm"], src["end_work_xy_mm"]))
                self.assertTrue(p[2] == q[2] == report["depths_mm"][layer])
            else:
                self.assertIn(act["motion"], ("approach", "retract"))
                self.assertEqual(p[:2], q[:2])
        self.assertGreater(same_row_crosses, 8)
        self.assertEqual(len(found), len(witnesses)*3)
        self.assertEqual(state, self.state())
        return report

    def test_registered_r12_fork_and_nonhomomorphic_comb_multiple_real_spans_near_and_far(self):
        for outline, datum, reverse, count in ((_FORK, (0., 0.), False, 2), (_COMB, (-850001.125, 765071.25), True, 3)):
            with self.subTest(mirror=reverse):
                self.setUp()
                edges, vertices = self.fixture(outline, datum, mirror=reverse)
                extra = self.c.create_circle((17., 14.), 1.125, **self.c.guard())["entity_id"]
                self.c.select_entities([extra])
                args = self.request(edges, datum)
                report = self._prove(args, vertices, count, "clockwise" if reverse else "counterclockwise")
                self.assertNotIn(extra, report["source"]["entity_ids"])
                self.refuse(self.request(edges, datum, mode="slanted_pocket"), "SLANTED_POCKET_TOPOLOGY",
                            "preview_slanted_line_region_toolpath")
                self.refuse(args | {"offset": 1, "model_hash": "0"*64}, "PREVIEW_MISMATCH")

    def test_unsampled_narrow_and_tangent_nonadjacent_edges_reject_before_any_row(self):
        # The first failed pair at 3.875 is not the globally closest pair.
        for width, first, relation in ((3.875, (1, 8), "<"), (4., (2, 8), "="), (4.000001, (2, 8), ">")):
            with self.subTest(width=width):
                self.c = Commands()
                edges = self.native(_throat(width))
                args = self.request(edges, stepover_mm=4.)
                parts = ("首个未通过的有限边对（实际工件坐标）",
                         *(f"第 {i+1} 条原 LINE {edges[i]['entity_id']}" for i in first),
                         f"有限净距平方 {relation} 声明刀径平方（精确比较）")
                if relation == ">":
                    parts += ("保守余量未获证明", "不判定区域可达或不可达")
                with patch.object(pocket_multispan, "_row", side_effect=AssertionError("pair check skipped")):
                    self.refuse(args | {"limit": 1}, "POCKET_CLEARANCE", message_parts=parts)

    def test_clearance_failure_names_the_first_failing_representation(self):
        datum = (0., 8.16)
        vertices = _throat(4.125, 510.)
        diameter = float.fromhex("0x1.07fff791c76a3p+2")
        y0, y1 = vertices[2][1], vertices[8][1]
        exact_gap = F(y1)-F(y0)
        represented_gap = F(y1-datum[1])-F(y0-datum[1])
        guard = F(diameter)+2*F(pocket_multispan.pocket._CLEARANCE_MM)+pocket_multispan.exact._MIN_FEATURE
        # The one-ULP wider represented gap passes; the exact work gap is retained by drawing roundtrip.
        self.assertLessEqual(exact_gap, guard)
        self.assertGreater(represented_gap, guard)
        edges = self.native(vertices)
        args = self.request(edges, datum, tool_diameter_mm=diameter, stock_bounds_mm=[-140., -32., 140., 600.])
        parts = ("首个未通过的有限边对（回映图纸后的精确工件坐标）",
                 f"第 3 条原 LINE {edges[2]['entity_id']}", f"第 9 条原 LINE {edges[8]['entity_id']}",
                 "有限净距平方 > 声明刀径平方（精确比较）", "保守余量未获证明")
        with patch.object(pocket_multispan, "_row", side_effect=AssertionError("pair check skipped")):
            self.refuse(args | {"limit": 1}, "POCKET_CLEARANCE", message_parts=parts)

    def test_original_chain_role_topology_input_schema_and_budget_fail_closed(self):
        args = self.request(self.native(_FORK))
        edges = args["edges"]
        self.refuse(args | {"edges": [*edges[:-1], edges[-1] | {"reverse": True}]}, "INVALID_SPLIT_SLANTED_LINE_CHAIN")
        self.c.update_layer("0", locked=True, **self.c.guard())
        self.refuse(args | self.c.guard(), "INVALID_MULTISPAN_POCKET_SOURCE")
        self.c.undo(**self.c.guard())
        self.c.set_contour_roles([{"entity_id": edges[-1]["entity_id"], "role": "ignore"}], **self.c.guard())
        self.refuse(args | self.c.guard(), "INVALID_MULTISPAN_POCKET_SOURCE")
        self.c = Commands()
        p = list(_FORK)
        p[2], p[4] = p[4], p[2]
        self.refuse(self.request(self.native(tuple(p))), pocket_multispan.TOPOLOGY)
        self.c = Commands()
        args = self.request(self.native(_FORK), stepover_mm=.005)
        self.refuse(args, "TOO_COMPLEX")
        with self.assertRaises(ToolError):
            self.tool(_TOOL, args | {"island_id": "not-considered"})
        with self.assertRaises(ToolError):
            self.tool(_TOOL, args | {"spec": {k: v for k, v in args["spec"].items() if k != "work_origin_mm"}})
        with self.assertRaises(WorkbenchError):
            self.c.cam_preview([e["entity_id"] for e in args["edges"]], args["spec"], **self.c.guard())

    def test_late_witness_mismatch_and_project_change_never_return_first_page(self):
        args = self.request(self.native(_FORK))
        base = pocket_multispan.preview

        def broken(*a):
            model, evidence = base(*a)
            end = evidence["scan_spans"][-1]["end_work_xy_mm"]
            end[0] = nextafter(end[0], inf)
            return model, evidence

        with patch.object(pocket_multispan, "preview", side_effect=broken):
            self.refuse(args | {"limit": 1}, "INVALID_TOOLPATH")
        package = self.c._package_design_toolpath

        def changed(*a, **kw):
            result = package(*a, **kw)
            self.c.move_entities([args["edges"][-1]["entity_id"]], (.125, 0.), **self.c.guard())
            return result

        with patch.object(self.c, "_package_design_toolpath", side_effect=changed):
            error = self.tool(_TOOL, args | {"limit": 1}, error=True)
        self.assertEqual(error["code"], "STALE_DOCUMENT")
        self.assertNotIn("steps", error)

    def test_late_frame_ambiguity_and_span_budget_never_return_partial_rows(self):
        args = self.request(self.native(_COMB))
        original = pocket_multispan._row
        count = 0

        def late(*a):
            nonlocal count
            count += 1
            return () if count == 24 else original(*a)

        with patch.object(pocket_multispan, "_row", side_effect=late):
            self.refuse(args | {"limit": 1}, pocket_multispan.PRECISION, both=False)
        with patch.object(pocket_multispan, "MAX_SPANS", 5):
            self.refuse(args | {"limit": 1}, "TOO_COMPLEX")

        def unresolvable_gap(*a):
            values = original(*a)
            if len(values) != 1:
                return values
            span, = values
            middle = (span.lo+span.hi)/2
            return (pocket_multispan.Interval(span.lo, middle, span.left, span.right),
                    pocket_multispan.Interval(middle+F("0.000000001"), span.hi, span.left, span.right))

        with patch.object(pocket_multispan, "_row", side_effect=unresolvable_gap):
            self.refuse(args | {"limit": 1}, pocket_multispan.PRECISION)


if __name__ == "__main__":
    unittest.main()
