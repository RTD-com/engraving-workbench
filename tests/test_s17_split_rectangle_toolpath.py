"""Actual public R12 lines, explicit ordered S17 contour, and independent corner math."""

from fractions import Fraction
from math import cos, inf, nextafter, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, rectangle_contour_toolpath, toolpath_model
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark
from test_s13_machining_setup import declare
import test_s18_r12_l_recipe_pair as registered


_TOOL = "preview_rectangle_contour_toolpath"
_LAYERS = ("rail A", "rail B", "rail C", "rail D")
_RECT = ((-7.25, 4.5), (24.375, 4.5), (24.375, 21.75), (-7.25, 21.75))


class SplitRectangleToolpathTests(unittest.TestCase):
    tool = registered.S18R12LRecipePairTests.tool

    def setUp(self):
        self.c = Commands()
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.server = make_server(self.workspace)

    def state(self):
        doc = self.c.document
        return (self.c.get_document(), doc.drawing, doc.selection, doc.selection_epoch,
                tuple(doc._history), {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def fixture(self, offset=(0., 0.), *, reflect=False, gap=False, points=_RECT):
        vertices = [(-x + offset[0] if reflect else x + offset[0], y + offset[1]) for x, y in points]
        payload = ezdxf.new("R12")
        model = payload.modelspace()
        for i in (2, 0, 3, 1):
            payload.layers.new(_LAYERS[i])
            a, b = vertices[i], vertices[(i + 1) % 4]
            if i == 0 and gap:
                a = (nextafter(a[0], inf), a[1])
            if i % 2:
                a, b = b, a
            model.add_line(a, b, dxfattribs={"layer": _LAYERS[i]})
        path = self.workspace / "四条原线.dxf"
        payload.saveas(path)
        self.assertEqual(self.tool("preflight_dxf", {"path": path.name})["units"]["error"]["code"], "UNIT_REQUIRED")
        result = self.tool("import_dxf", {"path": path.name, "source_unit": "mm", **self.c.guard()})
        self.assertEqual(result["entity_count"], 4)
        by_layer = {row["layer"]: row for row in self.c.list_entities(**self.c.guard())["entities"]}
        self.assertEqual([by_layer[layer]["type"] for layer in _LAYERS], ["LINE"] * 4)
        return [dict(entity_id=by_layer[layer]["id"], reverse=bool(i % 2)) for i, layer in enumerate(_LAYERS)], vertices

    def request(self, edges, *, origin=(0., 0.), side="outside", intent="profile", **overrides):
        spec = dict(mode="closed_profile", compensation=side, tool_diameter_mm=3.75, depth_mm=2.375,
                    max_stepdown_mm=.875, safety_z_mm=4.125, stock_bounds_mm=[-65., -48., 66., 71.],
                    work_origin_mm=list(origin)) | overrides
        setup = declare(cam.parameters(spec), "split-rectangle")
        if intent == "through_cut":
            setup["stock"]["thickness_mm"] = spec["depth_mm"]
        return dict(edges=edges, spec=spec, setup=setup, intent=intent, **self.c.guard())

    def refuse(self, code, args):
        before = self.state()
        error = self.tool(_TOOL, args, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertEqual(self.state(), before)

    def pages(self, args):
        report = self.tool(_TOOL, args | {"limit": 3})
        self.assertEqual(report, self.c.preview_rectangle_contour_toolpath(**args, limit=3))
        page = report
        steps, sources = list(page["steps"]), list(page["cut_sources"])
        while page["next_offset"] is not None:
            page = self.tool(_TOOL, args | {"offset": page["next_offset"], "limit": 4,
                                           "model_hash": report["model_hash"]})
            self.assertEqual(page["model_hash"], report["model_hash"])
            steps.extend(page["steps"])
            sources.extend(page["cut_sources"])
        return report, steps, {row["action_index"]: row for row in sources}

    def prove_geometry(self, args, corners, sign):
        # Analytic reference: clamped distance to the original filled rectangle
        # for a true round outside offset; inside is intersection of four halfplanes.
        q, steps, provenance = self.pages(args)
        self.assertEqual(q["source_edges"], args["edges"])
        self.assertEqual(q["entity_ids"], [row["entity_id"] for row in args["edges"]])
        self.assertEqual(q["source"]["entity_ids"], q["entity_ids"])
        self.assertEqual(q["winding"], "clockwise" if sign < 0 else "counterclockwise")
        self.assertEqual(q["scope"], "offline_rectangle_contour_toolpath")
        self.assertEqual(q["verification"], "exact_axis_aligned_split_rectangle")
        self.assertFalse(q["machine_ready"])
        self.assertFalse(q["writes_files"])
        self.assertFalse(q["toolpath_exportable"])
        outside = args["spec"]["compensation"] == "outside"
        self.assertEqual(q["corner_policy"], "round_quarter_arc" if outside else "exact_inset_intersection")
        origin = args["spec"]["work_origin_mm"]
        poly = [(x-origin[0], y-origin[1]) for x, y in corners]
        left, right = min(p[0] for p in poly), max(p[0] for p in poly)
        low, high = min(p[1] for p in poly), max(p[1] for p in poly)
        radius = args["spec"]["tool_diameter_mm"]/2
        delta = radius if outside else -radius
        self.assertEqual(q["centerline_bounds_work_xy_mm"], [left-delta, low-delta, right+delta, high+delta])
        block = 10 if outside else 6
        self.assertEqual(len(steps), block*3)
        self.assertEqual(len(provenance), (block-2)*3)
        for layer, z in enumerate((-.875, -1.75, -args["spec"]["depth_mm"])):
            enter, *cuts, leave = steps[block*layer:block*(layer+1)]
            self.assertEqual((enter["motion"], leave["motion"]), ("approach", "retract"))
            self.assertEqual(enter["start_mm"], leave["end_mm"])
            self.assertEqual(enter["start_mm"][2], 4.125)
            self.assertEqual(enter["end_mm"], cuts[0]["start_mm"])
            self.assertEqual(leave["start_mm"], cuts[-1]["end_mm"])
            for j, motion in enumerate(cuts):
                i = j//2 if outside else j
                a, b = poly[i], poly[(i+1)%4]
                corner = outside and j % 2
                self.assertEqual(motion["motion"], "cut")
                self.assertEqual(motion["path_ref"], [layer, 0])
                self.assertEqual(motion["entity_id"], args["edges"][0]["entity_id"])  # one S14 path anchor
                self.assertTrue(motion["path_closed"])
                self.assertEqual(motion["start_mm"][2], z)
                self.assertEqual(motion["end_mm"][2], z)
                ids = [i, (i+1)%4] if corner else [i]
                self.assertEqual(provenance[motion["index"]],
                                 {"action_index": motion["index"], "edge_indices": ids,
                                  "source_kind": "rounded_corner" if corner else "parallel_edge",
                                  "entity_ids": [args["edges"][k]["entity_id"] for k in ids],
                                  "reversals": [args["edges"][k]["reverse"] for k in ids]})
                u, v = motion["start_mm"][:2], motion["end_mm"][:2]
                if corner:
                    self.assertEqual(motion["type"], "arc")
                    self.assertEqual((motion["center_mm"], motion["radius_mm"], motion["sweep_deg"]),
                                     ([*b, z], radius, sign*90.))
                    for angle, xy in ((motion["start_angle_deg"], u),
                                      (motion["start_angle_deg"]+motion["sweep_deg"], v)):
                        angle = radians(angle)
                        self.assertAlmostEqual(xy[0], b[0] + radius*cos(angle), delta=1e-12)
                        self.assertAlmostEqual(xy[1], b[1] + radius*sin(angle), delta=1e-12)
                    angle = radians(motion["start_angle_deg"]+motion["sweep_deg"]/2)
                    sample = b[0] + radius*cos(angle), b[1] + radius*sin(angle)
                    dx, dy = (max(left-sample[0], 0., sample[0]-right),
                              max(low-sample[1], 0., sample[1]-high))
                    self.assertAlmostEqual(dx*dx + dy*dy, radius**2, delta=1e-12)
                    self.assertGreater(dx, 0.)
                    self.assertGreater(dy, 0.)
                else:
                    self.assertEqual(motion["type"], "line")
                    for original, actual in ((a, u), (b, v)):
                        for k, bound in enumerate(((left, right), (low, high))):
                            edge_constant = a[k] == b[k]
                            if edge_constant or not outside:
                                self.assertEqual(actual[k], original[k] + (delta if original[k] == bound[1] else -delta))
                            else:
                                self.assertEqual(actual[k], original[k])
        self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(steps, steps[1:])))
        wire = {"scope": q["model_scope"], "schema_version": q["schema_version"], "units": q["units"],
                "operations": [{**{key: q[key] for key in ("operation_id", "tool", "frame", "source")},
                                "steps": [{key: value for key, value in row.items() if key != "index"} for row in steps]}]}
        self.assertEqual(len(toolpath_model.parse_toolpath(wire).operations[0].steps), len(steps))

    def test_actual_registered_r12_outside_and_inside_both_directions_order_and_no_mutation(self):
        offset = (614_351.375, -437_228.625)
        for translation, reflect, start, backward, side in (
            ((11.125, -3.75), False, 1, False, "outside"),
            (offset, True, 3, False, "outside"),
            (offset, True, 0, True, "inside"),
            ((0., 0.), False, 2, True, "inside"),
        ):
            with self.subTest(translation=translation, reflected=reflect, side=side):
                self.c = Commands()
                edges, corners = self.fixture(translation, reflect=reflect)
                # Explicit rotation and reversed traversal; stored file order is unrelated.
                order = [(start-i)%4 if backward else (start+i)%4 for i in range(4)]
                directed = [edges[i] | {"reverse": backward != edges[i]["reverse"]} for i in order]
                pts = [corners[(i+1)%4 if backward else i] for i in order]
                sign = -1 if reflect != backward else 1
                args = self.request(directed, origin=(translation[0]+1.125, translation[1]-4.25), side=side,
                                    direction="clockwise" if sign < 0 else "counterclockwise")
                self.c.select_entities([edges[-1]["entity_id"]])
                before = self.state()
                with patch.object(cam, "offset_contour", side_effect=AssertionError("inferred join/offset")), \
                     patch.object(self.c, "join_contours", side_effect=AssertionError("edited original CAD")):
                    self.prove_geometry(args, pts, sign)
                self.assertEqual(self.state(), before)

    def test_strict_source_chain_and_configuration_and_old_shape_paths(self):
        edges, pts = self.fixture()
        args = self.request(edges)
        legacy = {k: args[k] for k in ("spec", "setup", "intent")} | self.c.guard()
        with self.assertRaises(WorkbenchError) as failure:
            self.c.preview_design_toolpath([e["entity_id"] for e in edges], **legacy)
        self.assertEqual(failure.exception.code, "OPEN_CONTOUR")
        self.assertEqual(self.tool("preview_capsule_contour_toolpath", args, error=True)["code"],
                         "UNSUPPORTED_CAPSULE_PROFILE")
        closed = self.c.create_polyline([[*p, 0] for p in pts], True, **self.c.guard())["entity_id"]
        old = self.c.preview_design_toolpath([closed], **(legacy | self.c.guard()))
        self.assertEqual({row["type"] for row in old["steps"]}, {"arc", "line"})
        self.refuse("UNSUPPORTED_RECTANGLE_PROFILE", args | self.c.guard() |
                    {"edges": [{"entity_id": closed, "reverse": False}, *edges[1:]]})
        args |= self.c.guard()
        self.refuse("INVALID_RECTANGLE_PROFILE_CHAIN", args | {"edges": [edges[1], edges[0], *edges[2:]]})
        self.refuse("INVALID_RECTANGLE_PROFILE_CHAIN", args | {"edges": [edges[0] | {"reverse": True}, *edges[1:]]})
        self.refuse("INVALID_ARGUMENT", args | {"edges": [edges[0], edges[0], *edges[2:]]})
        self.refuse("INVALID_DIRECTION", self.request(edges, direction="clockwise"))
        for spec in (args["spec"] | {"start_near_mm": [2., 3.]},
                     args["spec"] | {"compensation": "auto"},
                     {k: v for k, v in args["spec"].items() if k != "work_origin_mm"}):
            with self.assertRaises(ToolError):
                self.tool(_TOOL, args | {"spec": spec})
        with self.assertRaises(ToolError):
            self.tool(_TOOL, args | {"intent": "trace"})
        with self.assertRaises(ToolError):
            self.tool(_TOOL, args | {"edges": [edges[0] | {"reverse": "false"}, *edges[1:]]})
        self.c.update_layer(_LAYERS[0], off=True, **self.c.guard())
        self.refuse("INVALID_RECTANGLE_PROFILE_SOURCE", args | self.c.guard())
        self.c.update_layer(_LAYERS[0], off=False, locked=True, **self.c.guard())
        self.refuse("INVALID_RECTANGLE_PROFILE_SOURCE", args | self.c.guard())
        self.c.update_layer(_LAYERS[0], locked=False, **self.c.guard())
        self.c.set_contour_roles([mark(edges[1]["entity_id"], "on_line")], **self.c.guard())
        self.refuse("INVALID_RECTANGLE_PROFILE_SOURCE", args | self.c.guard())
        for options, code in (
            ({"gap": True}, "INVALID_RECTANGLE_PROFILE_CHAIN"),
            ({"points": (_RECT[0], (23., 5.), _RECT[2], _RECT[3])}, "UNSUPPORTED_RECTANGLE_PROFILE"),
            ({"points": (_RECT[0], _RECT[2], _RECT[1], _RECT[3])}, "UNSUPPORTED_RECTANGLE_PROFILE"),
            ({"points": (_RECT[0], _RECT[0], _RECT[2], _RECT[3])}, "INVALID_RECTANGLE_PROFILE_CHAIN"),
        ):
            self.c = Commands()
            wrong, _ = self.fixture(**options)
            self.refuse(code, self.request(wrong))

    def test_exact_stock_threshold_depth_layers_collapse_and_pagination(self):
        edges, _ = self.fixture()
        width = _RECT[2][1]-_RECT[0][1]
        for diameter, code in ((width, "OFFSET_COLLAPSE"), (nextafter(width, inf), "OFFSET_COLLAPSE"),
                               (nextafter(width, 0.), "RECTANGLE_PROFILE_PRECISION")):
            self.refuse(code, self.request(edges, side="inside", tool_diameter_mm=diameter))
        self.refuse("RECTANGLE_PROFILE_PRECISION", self.request(edges, origin=(.1, 0.)))
        self.refuse("RECTANGLE_PROFILE_PRECISION", self.request(edges, tool_diameter_mm=nextafter(3.75, inf)))
        outside_box = [-9.125, 2.625, 26.25, 23.625]
        args = self.request(edges, stock_bounds_mm=outside_box)
        first = self.tool(_TOOL, args | {"limit": 1})
        self.assertEqual(first["centerline_bounds_work_xy_mm"], outside_box)
        self.refuse("OUT_OF_BOUNDS", self.request(edges,
                    stock_bounds_mm=[*outside_box[:2], nextafter(outside_box[2], 0.), outside_box[3]]))
        self.refuse("UNSUPPORTED_TOOLPATH_TOOL", args | {"setup": declare(cam.parameters(args["spec"]), kind="ball_end")})
        template = self.request(edges, side="inside", intent="through_cut", depth_mm=4.125, max_stepdown_mm=.3)
        qp = self.tool(_TOOL, template | {"limit": 100})
        levels = [row["end_mm"][2] for row in qp["steps"] if row["motion"] == "approach"]
        self.assertEqual(levels[-1], -4.125)
        self.assertTrue(all(0 < Fraction(a)-Fraction(b) <= Fraction(.3)
                            for a, b in zip([0., *levels], levels)))
        self.refuse("INVALID_CONTOUR_DEPTH", template | {"intent": "profile"})
        self.refuse("INVALID_CONTOUR_DEPTH", template | {"spec": template["spec"] | {"depth_mm": nextafter(4.125, inf)}})
        self.refuse("TOO_COMPLEX", self.request(edges, depth_mm=2., max_stepdown_mm=.01))
        stale = {"offset": 1, "model_hash": first["model_hash"], "limit": 1}
        self.refuse("PREVIEW_MISMATCH", args | stale | {"edges": edges[1:] + edges[:1]})
        self.refuse("PREVIEW_MISMATCH", args | {"offset": 1})
        end = self.tool(_TOOL, args | stale | {"offset": first["step_count"]})
        self.assertEqual((end["steps"], end["cut_sources"]), ([], []))
        self.refuse("INVALID_ARGUMENT", args | stale | {"offset": first["step_count"]+1})

    def test_late_path_corruption_or_drawing_change_never_returns_first_page(self):
        edges, _ = self.fixture()
        args = self.request(edges)
        real = rectangle_contour_toolpath.preview

        def bad_tail(*a):
            steps, labels, evidence = real(*a)
            steps[-1]["start_mm"] = (0., 0., steps[-1]["start_mm"][2])
            return steps, labels, evidence

        with patch.object(rectangle_contour_toolpath, "preview", side_effect=bad_tail):
            self.refuse("INVALID_TOOLPATH", args | {"limit": 1})

        def changed(*a):
            result = real(*a)
            self.c.update_layer(_LAYERS[3], locked=True, **self.c.guard())
            return result

        with patch.object(rectangle_contour_toolpath, "preview", side_effect=changed):
            self.assertEqual(self.tool(_TOOL, args | {"limit": 1}, error=True)["code"], "STALE_DOCUMENT")
        self.refuse("STALE_DOCUMENT", args)
        self.refuse("INVALID_RECTANGLE_PROFILE_SOURCE", args | self.c.guard())


if __name__ == "__main__":
    unittest.main()
