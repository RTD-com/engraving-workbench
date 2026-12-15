"""Four untouched LINE/ARC objects yield one genuine independently computed S17 contour."""

from copy import deepcopy
from math import inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, capsule_contour_toolpath, toolpath_model
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark
from test_s13_machining_setup import declare
import test_s18_r12_l_recipe_pair as registered


_TOOL = "preview_capsule_contour_toolpath"
_RADIUS = 6.25
_CENTERS = ((9.5, 8.25), (35.625, 8.25))
_POINTS = ((9.5, 2.), (35.625, 2.), (35.625, 14.5), (9.5, 14.5))
_ANGLES = {(0, 1): 90, (0, -1): 270, (1, 0): 0, (-1, 0): 180}


def azimuth(point, center):
    return _ANGLES[tuple(0 if a == b else 1 if a > b else -1 for a, b in zip(point, center, strict=True))]


class SplitCapsuleToolpathTests(unittest.TestCase):
    tool = registered.S18R12LRecipePairTests.tool

    def setUp(self):
        self.c = Commands()
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.server = make_server(self.workspace)

    def state(self):
        c = self.c
        return (c.get_document(), c.document.drawing, c.document.selection, c.document.selection_epoch,
                tuple(c.document._history), {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def spec(self, origin, side="outside", **overrides):
        return dict(mode="closed_profile", compensation=side, tool_diameter_mm=3.75, depth_mm=2.375,
                    max_stepdown_mm=.875, safety_z_mm=4.125, stock_bounds_mm=[-80., -75., 91., 86.],
                    work_origin_mm=list(origin)) | overrides

    def request(self, edges, spec, intent="profile", **more):
        declared = declare(cam.parameters(spec), "explicit-four-pieces")
        return dict(edges=edges, spec=spec, setup=declared, intent=intent, **self.c.guard(), **more)

    def fixture(self, anchor, matrix, *, mirrored, join_gap=False, inward=False, almost_half=False):
        def placed(xy):
            return tuple(axis[0]*xy[0]+axis[1]*xy[1]+shift for axis, shift in zip(matrix, anchor, strict=True))

        # Author separate R12 LINEs and ARC records. Their layer names allow
        # explicit identification only; file order is deliberately not the chain.
        doc = ezdxf.new("R12")
        m = doc.modelspace()
        points = [placed(xy) for xy in _POINTS]
        centers = [None, placed(_CENTERS[1]), None, placed(_CENTERS[0])]
        reversed_source = [True, mirrored, False, mirrored]
        tags = ["Original bottom", "Original right half", "Original top", "Original left half"]
        for i in (3, 2, 0, 1):
            doc.layers.new(tags[i])
            a, b = points[i], points[(i+1) % 4]
            if join_gap and i == 0:
                a = (nextafter(a[0], inf), a[1])
            if reversed_source[i] != (inward and i == 1):
                a, b = b, a
            if centers[i] is None:
                m.add_line(a, b, dxfattribs={"layer": tags[i]})
            else:
                center = centers[i]
                start, end = azimuth(a, center), azimuth(b, center)
                if almost_half and i == 1:
                    end = nextafter(float(end), inf)
                    self.assertEqual((end-start) % 360, 180.)  # Float subtraction alone hides this deviation.
                m.add_arc(center, _RADIUS, start, end, dxfattribs={"layer": tags[i]})
        path = self.workspace / "独立 LINE ARC.dxf"
        doc.saveas(path)
        preflight = self.tool("preflight_dxf", {"path": path.name})
        self.assertEqual(preflight["units"]["error"]["code"], "UNIT_REQUIRED")
        imported = self.tool("import_dxf", dict(path=path.name, source_unit="mm", **self.c.guard()))
        self.assertEqual(imported["entity_count"], 4)
        by_layer = {row["layer"]: row for row in self.c.list_entities(**self.c.guard())["entities"]}
        self.assertEqual([by_layer[k]["type"] for k in tags], ["LINE", "ARC"]*2)
        edges = [dict(entity_id=by_layer[k]["id"], reverse=rev) for k, rev in zip(tags, reversed_source, strict=True)]
        if inward:
            edges[1]["reverse"] = not edges[1]["reverse"]
        return edges, placed, centers

    def refuse(self, code, request):
        before = self.state()
        error = self.tool(_TOOL, request, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertEqual(before, self.state())

    def turns(self, report, spec, placed, source_centers, order, sign, actions, labels):
        # Independent closed analytic orbit. Offset only the two original tangent
        # rails perpendicular to the major axis; verify original circle centers.
        origin = spec["work_origin_mm"]
        radius = _RADIUS + (spec["tool_diameter_mm"]/2 if spec["compensation"] == "outside" else
                            -spec["tool_diameter_mm"]/2)
        self.assertEqual(report["centerline_radius_mm"], radius)
        pts = [placed((x, 8.25+(radius if y > 8.25 else -radius))) for x, y in _POINTS]

        def moved(p, z):
            return [p[0]-origin[0], p[1]-origin[1], z]

        self.assertEqual([s["index"] for s in actions], list(range(6*3)))
        self.assertEqual(len(labels), 12)
        for layer, depth in enumerate((-.875, -1.75, -2.375)):
            approach, *cuts, leave = actions[6*layer:6*layer+6]
            self.assertEqual([s["motion"] for s in (approach, *cuts, leave)], ["approach", *["cut"]*4, "retract"])
            for i, (s, (old, backward)) in enumerate(zip(cuts, order, strict=True)):
                a, b = (pts[(old+1)%4], pts[old]) if backward else (pts[old], pts[(old+1)%4])
                self.assertEqual((s["start_mm"], s["end_mm"]), (moved(a, depth), moved(b, depth)))
                self.assertEqual(s["path_ref"], [layer, 0])
                self.assertTrue(s["path_closed"])
                self.assertEqual(s["entity_id"], report["source_edges"][0]["entity_id"])
                self.assertEqual(labels[4*layer+i], dict(action_index=s["index"], edge_index=i,
                                                       **report["source_edges"][i]))
                if old % 2:
                    center = source_centers[old]
                    self.assertEqual(s["type"], "arc")
                    self.assertEqual((s["center_mm"], s["radius_mm"], s["start_angle_deg"], s["sweep_deg"]),
                                     (moved(center, depth), radius, azimuth(a, center), sign*180))
                else:
                    self.assertEqual(s["type"], "line")
            self.assertEqual((approach["end_mm"], leave["start_mm"]), (cuts[0]["start_mm"], cuts[-1]["end_mm"]))
            self.assertEqual(approach["start_mm"], leave["end_mm"])
            self.assertEqual(approach["start_mm"][2], 4.125)
        self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(actions, actions[1:])))
        wire = {"schema_version": report["schema_version"], "scope": report["model_scope"], "units": "mm", "operations": [
            {**{k: report[k] for k in ("operation_id", "frame", "tool", "source")},
             "steps": [{k: v for k, v in s.items() if k != "index"} for s in actions]}]}
        self.assertEqual(len(toolpath_model.parse_toolpath(wire).operations[0].steps), 18)

    def test_registered_r12_orbit_near_far_mirror_and_vertical_ordered_arc_first(self):
        cases = [
            ((16.375, -22.125), ((1, 0), (0, 1)), False, "outside", [(1,False),(2,False),(3,False),(0,False)], 1),
            ((718_443.125, -514_712.875), ((-1, 0), (0, 1)), True, "inside",
             [(0,False),(1,False),(2,False),(3,False)], -1),
            ((-664_422.5, 631_273.25), ((0, 1), (1, 0)), True, "outside",
             [(3,True),(2,True),(1,True),(0,True)], 1),
        ]
        for anchor, matrix, mirrored, side, order, sign in cases:
            with self.subTest(anchor=anchor, side=side):
                self.c = Commands()
                source, placed, centers = self.fixture(anchor, matrix, mirrored=mirrored)
                edges = [source[i] | {"reverse": not source[i]["reverse"] if reverse else source[i]["reverse"]}
                         for i, reverse in order]
                spec = self.spec((anchor[0]-3.125, anchor[1]+1.875), side,
                                 direction="counterclockwise" if sign > 0 else "clockwise")
                params = self.request(edges, spec, limit=5)
                c = self.c
                c.select_entities([source[-1]["entity_id"]])
                before = self.state()
                with patch.object(cam, "offset_contour", side_effect=AssertionError("generic offset/repair used")):
                    report = self.tool(_TOOL, params)
                self.assertEqual(report, c.preview_capsule_contour_toolpath(**params))
                self.assertEqual(report["scope"], capsule_contour_toolpath.SCOPE)
                self.assertEqual(report["source_edges"], edges)
                self.assertEqual(report["entity_ids"], [e["entity_id"] for e in edges])
                self.assertFalse(report["writes_files"])
                self.assertFalse(report["machine_ready"])
                self.assertFalse(report["toolpath_exportable"])
                actions, sources, page = list(report["steps"]), list(report["cut_sources"]), report
                while page["next_offset"] is not None:
                    page = self.tool(_TOOL, params | {"offset": page["next_offset"], "model_hash": report["model_hash"]})
                    self.assertEqual(page["model_hash"], report["model_hash"])
                    actions.extend(page["steps"])
                    sources.extend(page["cut_sources"])
                self.turns(report, spec, placed, centers, order, sign, actions, sources)
                self.assertEqual(self.state(), before)

    def test_successful_closed_polyline_old_route_but_no_inferred_join_or_trace_intent(self):
        source, _, _ = self.fixture((0., 0.), ((1, 0),(0, 1)), mirrored=False)
        spec = self.spec((0., 0.))
        request = self.request(source, spec)
        c = self.c
        ids = [row["entity_id"] for row in source]
        with self.assertRaises(WorkbenchError) as exception:
            c.preview_design_toolpath(ids, spec, request["setup"], "profile", **c.guard())
        self.assertEqual(exception.exception.code, "OPEN_CONTOUR")
        native = c.create_capsule_outline([3.25, 2], 38.625, 12.5, **c.guard())["entity_id"]
        baseline = c.preview_design_toolpath([native], spec, request["setup"], "profile", **c.guard())
        self.assertEqual({r["radius_mm"] for r in baseline["steps"] if r["type"] == "arc"}, {8.125})
        good = request | c.guard()
        first = self.tool(_TOOL, good)
        self.assertEqual(first["centerline_radius_mm"], 8.125)
        self.refuse("INVALID_CAPSULE_PROFILE_CHAIN", good | {"edges": [source[1], source[0], *source[2:]]})
        self.refuse("INVALID_ARGUMENT", good | {"edges": [source[0], source[0], *source[2:]]})
        with self.assertRaises(ToolError):
            self.tool(_TOOL, good | {"spec": spec | {"start_near_mm": [0., 0.]}})
        with self.assertRaises(WorkbenchError) as error:
            c.preview_capsule_contour_toolpath(**(good | {"spec": spec | {"start_near_mm": [0., 0.]}}))
        self.assertEqual(error.exception.code, "INVALID_START_HINT")
        reverse = self.request(source[1:] + source[:1], spec)
        self.refuse("PREVIEW_MISMATCH", reverse | {"offset": 1, "limit": 1, "model_hash": first["model_hash"]})
        ordinary_stroke = spec | {"mode": "on_line", "compensation": "none"}
        trace = c.preview_design_toolpath(ids, ordinary_stroke, declare(cam.parameters(ordinary_stroke)), "trace", **c.guard())
        self.assertEqual(trace["intent"], "trace")
        self.assertTrue(all(not s["path_closed"] for s in trace["steps"]))
        with self.assertRaises(ToolError):
            self.tool(_TOOL, good | {"intent": "trace"})
        with self.assertRaises(ToolError):
            self.tool(_TOOL, good | {"spec": spec | {"compensation": "auto"}})
        with self.assertRaises(ToolError):
            self.tool(_TOOL, good | {"spec": {k: v for k, v in spec.items() if k != "work_origin_mm"}})

    def test_one_ulp_join_collapse_stock_setup_and_late_revision_are_atomic(self):
        transform = ((1, 0), (0, 1))
        broken, _, _ = self.fixture((0.,0.), transform, mirrored=False, join_gap=True)
        self.refuse("INVALID_CAPSULE_PROFILE_CHAIN", self.request(broken, self.spec([0.,0.])))
        self.c = Commands()
        wrong, _, _ = self.fixture((0., 0.), transform, mirrored=False, inward=True)
        self.refuse("UNSUPPORTED_CAPSULE_PROFILE", self.request(wrong, self.spec([0., 0.])))
        self.c = Commands()
        almost, _, _ = self.fixture((0., 0.), transform, mirrored=False, almost_half=True)
        self.refuse("UNSUPPORTED_CAPSULE_PROFILE", self.request(almost, self.spec([0., 0.])))
        self.c = Commands()
        honest, _, _ = self.fixture((0., 0.), transform, mirrored=False)
        for diameter, code in ((12.5, "OFFSET_COLLAPSE"), (nextafter(12.5, inf), "OFFSET_COLLAPSE"),
                               (nextafter(12.5, 0), "CAPSULE_PROFILE_PRECISION")):
            self.refuse(code, self.request(honest, self.spec([0.,0.], "inside", tool_diameter_mm=diameter)))
        self.refuse("CAPSULE_PROFILE_PRECISION", self.request(honest, self.spec([.1,0.])))
        # Source fits; the true outside arc extremum exceeds the workpiece by one ULP.
        self.refuse("OUT_OF_BOUNDS", self.request(honest, self.spec([0.,0.],
                    stock_bounds_mm=[-4.,-4.,nextafter(43.75,0),23.])))
        good = self.request(honest, self.spec([0.,0.], "inside"))
        conflict = self.request(honest, good["spec"] | {"direction": "clockwise"})
        self.refuse("INVALID_DIRECTION", conflict)
        ball = good | {"setup": declare(cam.parameters(good["spec"]), kind="ball_end")}
        self.refuse("UNSUPPORTED_TOOLPATH_TOOL", ball)
        through = self.request(honest, self.spec([0.,0.], "inside", depth_mm=4.), intent="through_cut")
        through["setup"]["stock"]["thickness_mm"] = 4.
        out = self.tool(_TOOL, through)
        self.assertEqual(min(row["end_mm"][2] for row in out["steps"]), -4.)
        too_deep = deepcopy(through)
        too_deep["spec"]["depth_mm"] = nextafter(4., inf)
        self.refuse("INVALID_CONTOUR_DEPTH", too_deep)

        real = capsule_contour_toolpath.cut_sources
        def changed_after_compute(*a, **kw):
            result = real(*a, **kw)
            self.c.update_layer("Original right half", locked=True, **self.c.guard())
            return result

        with patch.object(capsule_contour_toolpath, "cut_sources", side_effect=changed_after_compute):
            self.assertEqual(self.tool(_TOOL, good | {"limit": 1}, error=True)["code"], "STALE_DOCUMENT")
        self.refuse("STALE_DOCUMENT", good)
        self.refuse("INVALID_CAPSULE_PROFILE_SOURCE", good | self.c.guard())
        self.c.update_layer("Original right half", locked=False, **self.c.guard())
        self.c.set_contour_roles([mark(honest[1]["entity_id"], "on_line")], **self.c.guard())
        self.refuse("INVALID_CAPSULE_PROFILE_SOURCE", good | self.c.guard())
