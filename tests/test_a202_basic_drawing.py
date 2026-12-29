"""A-202 public synthetic definitions and registered desktop-bridge command entry points."""

import json
from math import dist
import unittest

from engraving import cam, storage
from engraving.document import WorkbenchError
from engraving.geometry import DesignPoint, Ellipse, Polyline, bounds_of
from engraving.segments import segments_of
from test_s05_drawing_batch import confirm_input, read_input
import test_s17_split_convex_line_toolpath as registered


def basic(mode, **spec):
    return {"kind": "basic", "spec": {"mode": mode, **spec}, "layer": "0"}


class BasicDrawingTests(unittest.TestCase):
    # Registered MCP schema and LocalCommandServer dispatch; not a real installed Windows stdio process.
    tool = registered.SplitConvexLineToolpathTests.tool
    setUp = registered.SplitConvexLineToolpathTests.setUp

    def add(self, *rows):
        before = self.c.document.drawing
        packet = self.tool("preview_drawing_batch", {"items": list(rows), **self.c.guard()})
        self.assertIs(self.c.document.drawing, before)
        receipt = self.tool("confirm_drawing_batch", confirm_input(packet))
        self.assertTrue(receipt["applied"])
        read = self.tool("read_drawing_batch_result", read_input(receipt))
        self.assertEqual(packet["entities"], read["entities"])
        return self.c.document.drawing.entities[-len(rows):]

    def test_point_is_not_drill_or_contour_and_r12_round_trips(self):
        e, = self.add(basic("point", position_mm=[-5.25, 7]))
        self.assertEqual(e.geometry, DesignPoint((-5.25, 7)))
        self.assertEqual(bounds_of(e.geometry).width, 0)
        self.assertEqual(segments_of(e.geometry), ())
        hit = self.c.snap_point(self.c.document.id, [-5.25, 7], 0, kinds=["endpoint"])["hit"]
        self.assertEqual(hit["entity_id"], e.id)
        with self.assertRaises(WorkbenchError) as ctx:
            cam.preview([e], {})
        self.assertEqual(ctx.exception.code, "UNSUPPORTED_GEOMETRY")
        path = self.workspace/"design-point.dxf"
        storage.export_dxf(self.c.document.drawing, path)
        self.assertEqual(storage.read_dxf(path, "mm").entities[0].geometry, e.geometry)
        self.c.move_entities([e.id], (2, -1), **self.c.guard())
        self.assertEqual(self.c.document.drawing.entities[0].geometry, DesignPoint((-3.25, 6)))
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.entities[0].geometry, e.geometry)

    def test_three_circle_definitions_share_one_native_circle_in_one_undo(self):
        es = self.add(basic("circle_diameter", center_mm=[6, 8], diameter_mm=10),
                      basic("circle_diameter_ends", first_mm=[3, 4], second_mm=[9, 12]),
                      basic("circle_three_points", first_mm=[11, 8], second_mm=[6, 13], third_mm=[1, 8]))
        for e in es:
            self.assertAlmostEqual(dist(e.geometry.center, [6, 8]), 0)
            self.assertAlmostEqual(e.geometry.radius, 5)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.entities, ())

    def test_native_and_approximated_ellipses_stay_distinct(self):
        b, a, p = self.add(basic("ellipse_box", first_mm=[3, 7], second_mm=[-3, -7]),
                           basic("ellipse_axes", center_mm=[0, 0], x_radius_mm=3, y_radius_mm=7),
                           basic("ellipse_axes", center_mm=[0, 0], x_radius_mm=3, y_radius_mm=7,
                                 tolerance_mm=.02))
        self.assertIsInstance(b.geometry, Ellipse)
        self.assertEqual(b.geometry, a.geometry)
        self.assertAlmostEqual(bounds_of(a.geometry).width, 6)
        self.assertAlmostEqual(bounds_of(a.geometry).height, 14)
        self.assertIsInstance(p.geometry, Polyline)
        self.assertTrue(p.geometry.closed)
        self.assertGreater(len(p.geometry.vertices), 4)
        for vertex in p.geometry.vertices:
            self.assertAlmostEqual((vertex.x/3)**2+(vertex.y/7)**2, 1)
        with self.assertRaises(WorkbenchError):
            storage.export_dxf(self.c.document.drawing, self.workspace/"native-ellipse.dxf")
        self.assertFalse((self.workspace/"native-ellipse.dxf").exists())
        with self.assertRaises(WorkbenchError):
            cam.preview([a], {})

    def test_directed_ellipse_rotates_and_project_preserves_parameters_and_ids(self):
        e, p = self.add(basic("ellipse_directed", center_mm=[2, -3], axis_point_mm=[6, 0], width_point_mm=[-.4, .2]),
                        basic("point", position_mm=[3, -2]))
        self.assertIsInstance(e.geometry, Ellipse)
        self.assertEqual(e.geometry.major_axis, (4, 3))
        self.assertAlmostEqual(e.geometry.ratio, .8)
        self.c.rotate_entities([e.id], (0, 0), 90, **self.c.guard())
        rotated = self.c.document.drawing.entities[0].geometry
        self.assertEqual(rotated.major_axis, (-3, 4))
        self.assertAlmostEqual(dist(rotated.center, (3, 2)), 0)
        path = self.workspace/"basic.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        raw = json.loads(path.read_text())
        self.assertEqual((raw["schema_version"], raw["base_schema_version"]), (24, 2))
        reopened = storage.read_project(path)
        self.assertEqual(reopened.entities, self.c.document.drawing.entities)
        old = self.workspace/"bad.cad.json"
        raw["schema_version"] = raw.pop("base_schema_version")
        old.write_text(json.dumps(raw))
        with self.assertRaises(WorkbenchError):
            storage.read_project(old)

    def test_mixed_layer_selection_precision_and_unsupported_contours_are_explicit(self):
        point_e, ellipse_e = self.add(basic("point", position_mm=[7, 6]),
                                     basic("ellipse_axes", center_mm=[0, 0], x_radius_mm=6, y_radius_mm=2))
        for e, closed in ((point_e, False), (ellipse_e, True)):
            report = self.tool("get_entity", {**self.c.guard(), "entity_id": e.id, "review_precision": True})
            self.assertEqual(report["geometry_review"]["closed"], closed)
            self.assertIsNone(report["geometry_review"]["physical_tolerance_mm"])
        self.assertEqual(report["geometry_review"]["major_axis_mm"], [6, 0])
        self.assertEqual(self.c.snap_point(self.c.document.id, [0, 0], 0, kinds=["center"])["hit"]["entity_id"],
                         ellipse_e.id)
        self.assertIsNone(self.c.snap_point(self.c.document.id, [0, 0], 0, kinds=["intersection"])["hit"])
        with self.assertRaises(WorkbenchError) as ctx:
            self.c.measure_geometry(self.c.document.id, [ellipse_e.id])
        self.assertEqual(ctx.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertEqual(self.c.document.revision, 1)
        self.assertEqual(segments_of(point_e.geometry), ())

    def test_rectangles_preserve_extreme_corners_and_true_fillet_arcs(self):
        edges = dict(first_mm=[17, -4], second_mm=[3, 4])
        square, rounded, full = self.add(*(basic("rectangle_corners", **edges, corner_radius_mm=r) for r in (0, 2, 4)))
        for e in (square, rounded, full):
            self.assertEqual((bounds_of(e.geometry).width, bounds_of(e.geometry).height), (14, 8))
        self.assertEqual(sum(bool(v.bulge) for v in square.geometry.vertices), 0)
        self.assertEqual(sum(bool(v.bulge) for v in rounded.geometry.vertices), 4)
        self.assertEqual(sum(abs(v.bulge) == 1 for v in full.geometry.vertices), 2)

    def test_polygon_reference_is_vertex_vs_side_contact_vs_ordered_edge(self):
        ins, circ, left, right = self.add(
            basic("polygon_inscribed", center_mm=[0, 0], radial_mm=[8, 0], sides=4),
            basic("polygon_circumscribed", center_mm=[0, 0], radial_mm=[8, 0], sides=4),
            *(basic("polygon_edge", first_mm=[2, 3], second_mm=[5, 7], sides=4, side=s) for s in ("left", "right")))
        self.assertEqual(ins.geometry.vertices[0].xy, (8, 0))
        a, b = circ.geometry.vertices[:2]
        self.assertAlmostEqual((a.x+b.x)/2, 8)
        self.assertAlmostEqual((a.y+b.y)/2, 0)
        for e, sign in ((left, 1), (right, -1)):
            vs = e.geometry.vertices
            self.assertEqual((vs[0].xy, vs[1].xy), ((2, 3), (5, 7)))
            self.assertGreater(sign*(3*(vs[2].y-3) - 4*(vs[2].x-2)), 0)
            for a, b in e.geometry.segments():
                self.assertAlmostEqual(dist(a.xy, b.xy), 5)

    def test_star_two_radii_has_no_invented_default(self):
        e, = self.add(basic("star_two_radii", center_mm=[2, 3], tip_mm=[12, 3], inner_radius_mm=4, sides=5))
        self.assertEqual(len(e.geometry.vertices), 10)
        for i, v in enumerate(e.geometry.vertices):
            self.assertAlmostEqual(dist(v.xy, (2, 3)), 4 if i % 2 else 10)

    def test_rejects_degenerate_extra_stale_unknown_and_hidden_inputs_without_undo(self):
        invalid = (
            basic("point", position_mm=[True, 1]), basic("point", position_mm=[0, 1], drill=True),
            basic("circle_three_points", first_mm=[1, 1], second_mm=[2, 2], third_mm=[3, 3]),
            basic("ellipse_box", first_mm=[1, 1], second_mm=[1, 10]),
            basic("ellipse_directed", center_mm=[0, 0], axis_point_mm=[3, 3], width_point_mm=[1, 1]),
            basic("ellipse_axes", center_mm=[1, 2], x_radius_mm=8, y_radius_mm=5, tolerance_mm=1e-30),
            basic("polygon_edge", first_mm=[0, 0], second_mm=[1, 0], sides=True, side="left"),
            basic("circle_diameter_ends", first_mm=[1e12,0], second_mm=[1e12+2**-13,0]),
        )
        for bad in invalid:
            with self.subTest(bad=bad), self.assertRaises(WorkbenchError):
                self.c.preview_drawing_batch([basic("point", position_mm=[0, 0]), bad], **self.c.guard())
            self.assertEqual(self.c.document.revision, 0)
        packet = self.c.preview_drawing_batch([basic("point", position_mm=[0, 0])], **self.c.guard())
        self.c.create_layer("off", **self.c.guard())
        self.c.update_layer("off", off=True, **self.c.guard())
        with self.assertRaises(WorkbenchError):
            self.c.confirm_drawing_batch(**confirm_input(packet))
        with self.assertRaises(WorkbenchError):
            self.c.preview_drawing_batch([basic("point", position_mm=[0, 0]) | {"layer": "off"}], **self.c.guard())
        self.assertFalse(self.c.document.drawing.entities)

    def test_named_double_line_is_real_group_and_one_atomic_edit(self):
        params = dict(points_mm=[[2, 3], [10, 3], [10, 9]], width_mm=2, group_name="paired-rails")
        initial = self.c.document.drawing
        preview = self.tool("create_double_line", params | {"preview": True, **self.c.guard()})
        self.assertIs(self.c.document.drawing, initial)
        self.assertEqual(len(preview["preview"]), 2)
        result = self.tool("create_double_line", params | self.c.guard())
        g, = self.c.document.drawing.groups
        self.assertEqual((g.name, list(g.entity_ids)), ("paired-rails", result["entity_ids"]))
        y = [e.geometry.vertices[0].y for e in self.c.document.drawing.entities]
        self.assertAlmostEqual(abs(y[0]-y[1]), 2)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing, initial)
