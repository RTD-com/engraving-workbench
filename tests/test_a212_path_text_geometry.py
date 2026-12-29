"""Synthetic arc-length and persistence checks independent of the system fonts."""
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from math import cos, pi, radians, sin
import unittest

from engraving.editable_text import EditableText
from engraving.geometry import Arc, BezierPath, Circle, CurveChain, CurveStep, Ellipse, Line, Polyline, Vertex
from engraving.path_text import MAX_BASE_EDGES, bind_text, make_path_text


BASE = Line((0, 0), (60, 0))


def master(text="春2A", **kw):
    return EditableText(**{**dict(anchor_mm=(13, 17), text=text, font_family="Synthetic Family",
                                  fallback_family=None, direction="horizontal", height_mm=4,
                                  letter_spacing_mm=1, line_spacing_mm=0), **kw})


def arranged(obj=None, path=BASE, **kw):
    layout = {**dict(distance_mm=4, offset_mm=0, reverse=False, orientation="tangent", alignment="start"), **kw}
    return bind_text(master() if obj is None else obj, "guide", path, layout)


class PathTextGeometryTests(unittest.TestCase):
    def test_linear_positions_and_bounds_do_not_assume_source_anchor(self):
        text = arranged()
        self.assertEqual(text.cell_poses(), ((6., 2., 0.), (11., 2., 0.), (16., 2., 0.)))
        self.assertEqual(text.layout_box_mm(), (4., 0., 18., 4.))
        self.assertEqual(text.anchor_mm, (13., 17.))
        self.assertEqual(text.layout_diagnostics()["possible_box_overlap_count"], 0)

    def test_alignment_reverse_side_and_projected_upright(self):
        m = master("AB", letter_spacing_mm=2)
        for key, d in (("start", 10), ("center", 15), ("end", 20)):
            self.assertEqual(arranged(m, alignment=key, distance_mm=d).cell_poses()[0], (12., 2., 0.))
        r = arranged(m, distance_mm=8, offset_mm=3, reverse=True)
        self.assertEqual(r.text, "AB")
        self.assertEqual(r.cell_poses(), ((50., -5., 180.), (44., -5., 180.)))
        self.assertEqual(arranged(m, distance_mm=8, offset_mm=3, reverse=True,
                                  orientation="upright").cell_poses()[0], (50., -1., 0.))

    def test_true_arc_and_signed_bulge_traverse_opposite_sides(self):
        arc = Arc((3, -12), 22, 90, 180)
        x, y, heading = arranged(master("中"), arc, distance_mm=0).cell_poses()[0]
        phi = pi/2 + 2/22
        self.assertAlmostEqual(x, 3+20*cos(phi)); self.assertAlmostEqual(y, -12+20*sin(phi))
        self.assertAlmostEqual(radians(heading), phi+pi/2)
        top = arranged(master("N"), Polyline((Vertex(-10, 0, -1), Vertex(10, 0))), distance_mm=0)
        bottom = arranged(master("N"), Polyline((Vertex(-10, 0, 1), Vertex(10, 0))), distance_mm=0)
        self.assertGreater(top.cell_poses()[0][1], 0)
        self.assertLess(bottom.cell_poses()[0][1], 0)

    def test_circle_wraps_at_original_seam_but_refuses_extra_laps(self):
        m = master("AB", height_mm=2., letter_spacing_mm=0.)
        circle = Circle((0,0), 10.)
        c = arranged(m, circle, distance_mm=0, alignment="center")
        self.assertLess(c.cell_poses()[0][1], 0); self.assertGreater(c.cell_poses()[1][1], 0)
        rotated = arranged(m, Arc((0,0),10,90,450), distance_mm=0, alignment="center")
        for (x,y,_), (xx,yy,_) in zip(c.cell_poses(), rotated.cell_poses(), strict=True):
            self.assertAlmostEqual(xx,-y); self.assertAlmostEqual(yy,x)
        with self.assertRaises(ValueError):
            arranged(master("A"*32, height_mm=2., letter_spacing_mm=0.), circle, distance_mm=0)
        with self.assertRaises(ValueError):
            arranged(m, circle, distance_mm=200*pi)

    def test_open_ends_no_wrap_or_shrink_and_zero_sweep(self):
        for values in (dict(distance_mm=0, alignment="center"), dict(distance_mm=-.5),
                       dict(distance_mm=60, alignment="start"), dict(distance_mm=2, alignment="end")):
            with self.subTest(values=values), self.assertRaises(ValueError):
                arranged(**values)
        self.assertEqual(arranged(master("A"), distance_mm=60, alignment="end").cell_poses(), ((58.,2.,0.),))
        with self.assertRaises(ValueError):
            arranged(path=Arc((0,0),20,15,15))

    def test_native_line_arc_snapshot_has_independent_readback(self):
        g = CurveChain((0.,0.), (CurveStep((20.,0.)), CurveStep((40.,0.), -1)), False)
        obj = arranged(master("A"), g, distance_mm=21.)
        fields = obj.as_fields()
        other = make_path_text(fields)
        self.assertEqual(other, obj)
        self.assertIsNot(other.baseline_geometry, obj.baseline_geometry)
        fields["baseline"]["steps"][0]["end"][0] = 5
        fields["layout"]["reverse"] = True
        self.assertEqual(other.baseline_geometry.steps[0].end, (20.,0.))
        self.assertFalse(other.layout_spec()["reverse"])
        with self.assertRaises(FrozenInstanceError):
            other.baseline_id = "rewritten"

    def test_curves_never_discretized_and_invalid_baselines_rejected(self):
        for g in (Ellipse((0,0),(12,0),.5), BezierPath(((0,0),(2,2),(4,3),(20,0))),
                  CurveChain((0,0), (CurveStep((20,0), 0, ((2,2),(4,3))),), False),
                  Polyline((Vertex(0,0,1e-16),Vertex(20,0))),
                  Polyline((Vertex(0,0),Vertex(0,0),Vertex(20,0))),
                  Polyline((Vertex(0,0),Vertex(20,0,1))),
                  Polyline((Vertex(0,0),Vertex(20,0),Vertex(0,0)))):
            with self.subTest(g=type(g).__name__), self.assertRaises(ValueError):
                arranged(path=g)

    def test_broken_joint_and_collapsed_offsets_rejected(self):
        g = Polyline((Vertex(0,0),Vertex(10,0),Vertex(10,20)))
        with self.assertRaises(ValueError):
            arranged(master("A"), g, distance_mm=8)
        with self.assertRaises(ValueError):
            arranged(master("A"), Circle((0,0),10.), distance_mm=0, offset_mm=10)
        with self.assertRaises(ValueError):
            arranged(master("A",height_mm=.01), Line((1e16,1e16),(1e16+80,1e16)), distance_mm=1)

    def test_exact_nested_schema_no_recursion_unknowns_or_unrepresentable_integer(self):
        row = arranged().as_fields()
        for key, v in (("baseline", {"type":"PATH_TEXT", **deepcopy(row)}),
                       ("baseline", {**row["baseline"], "curve_hint":1}),
                       ("baseline", dict(type="LINE", start=[2**56+1,0], end=[30,0])),
                       ("baseline", dict(type="POLYLINE",vertices=[[float(i),0,0] for i in range(MAX_BASE_EDGES+1)],
                                         closed=False)),
                       ("layout", {**row["layout"], "reverse":1}),
                       ("layout", {**row["layout"], "distance_mm":True}),
                       ("layout", {**row["layout"], "distance_mm":float("nan")}),
                       ("baseline_id"," ")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                make_path_text({**row,key:v})
        with self.assertRaises(ValueError):
            make_path_text({**row,"cached_paths":[]})

    def test_source_not_reversed_and_unsupported_layouts_refuse(self):
        m = master("A 7")
        c = arranged(m, reverse=True)
        self.assertEqual(c.text,m.text)
        self.assertEqual(len(c.cell_poses()), len(m.text))
        self.assertEqual(m.anchor_mm, (13,17))
        for unsupported in (replace(m, direction="vertical"), master("A\n7"), master("A"*257)):
            with self.assertRaises(ValueError):
                arranged(unsupported)

    def test_diagonal_box_overlap_is_only_a_hint(self):
        obj = arranged(master("AB", letter_spacing_mm=0), Line((0,0),(200,200)))
        self.assertEqual(obj.layout_diagnostics()["possible_box_overlap_pairs"], [[0,1]])
        self.assertFalse(obj.layout_diagnostics()["ink_collision_checked"])
        self.assertNotIn("possible_box_overlap_pairs", obj.as_fields())
