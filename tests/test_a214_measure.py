"""Public synthetic 2D design measurements. No external samples or machine data."""
from math import asinh, nextafter, pi, sqrt
import unittest
from unittest.mock import patch

from engraving.design_transform import checked_mirror
from engraving.dimension_measure import measure
from engraving.document import Entity
from engraving.geometry import (Arc, BezierPath, Circle, CurveChain, CurveStep, DesignPoint,
                                Ellipse, Line, Polyline, Vertex, rotate, scale_uniform, translate)


def entities(*shapes):
    return [Entity(str(i), shape) for i, shape in enumerate(shapes)]


class DimensionMeasureTests(unittest.TestCase):
    def test_oblique_and_projected_dimensions_are_distinct_without_screen_rounding(self):
        p = DesignPoint((12.125, -7.25))
        line = Line((15.125, -3.25), (24.2, 10.4))
        items = entities(p, line)
        for kind, expected in (("distance", 5), ("horizontal", 3), ("vertical", 4)):
            r = measure(items, kind, ["point", "start"])
            self.assertEqual(r["value"], expected)
            self.assertEqual(r["unit"], "mm")
            self.assertEqual(r["points_mm"], [[12.125, -7.25], [15.125, -3.25]])
        self.assertEqual(measure(entities(line), "coordinate", ["midpoint"])["anchors"], ["midpoint"])
        with self.assertRaises(ValueError):
            measure(items, "distance")  # no undocumented choice of a LINE's start

    def test_coordinate_defaults_are_explicit_semantic_features_not_nearest_vertices(self):
        a = measure(entities(DesignPoint((0.125001, -7.25))), "coordinate")
        b = measure(entities(Ellipse((9, 1), (3, 1), 0.5)), "coordinate")
        self.assertEqual((a["anchors"], a["value"]), (["point"], [0.125001, -7.25]))
        self.assertEqual((b["anchors"], b["value"]), (["center"], [9, 1]))
        with self.assertRaises(ValueError):
            measure(entities(Polyline((Vertex(0, 0), Vertex(3, 7)))), "coordinate", ["start"])

    def test_line_angles_are_model_angles_including_opposite_and_parallel_directions(self):
        a = Line((0, 0), (3, 4))
        b = Line((12, 20), (8, 23))
        r = measure(entities(a, b), "line_angle")
        self.assertEqual((r["value"], r["unit"]), (90, "deg"))
        self.assertEqual(len(r["points_mm"]), 4)
        self.assertEqual(measure(entities(a, Line(a.end, a.start)), "line_angle")["value"], 180)
        self.assertEqual(measure(entities(a, translate(a, (2, 4))), "line_angle")["value"], 0)
        # A direct unscaled floating dot product can overflow here; it is still a right angle.
        huge = entities(Line((0, 0), (1e255, 1e255)), Line((0, 0), (-1e255, 1e255)))
        self.assertEqual(measure(huge, "line_angle")["value"], 90)

    def test_three_point_angle_uses_second_vertex_not_first_and_denies_zero_arm(self):
        a, b, c = (DesignPoint(p) for p in ((1, 0), (0, 0), (0, 3)))
        self.assertEqual(measure(entities(a, b, c), "three_point_angle")["value"], 90)
        self.assertAlmostEqual(measure(entities(b, a, c), "three_point_angle")["value"],
                               71.56505117707799)
        with self.assertRaises(ValueError):
            measure(entities(a, b, b), "three_point_angle")

    def test_cross_zero_full_turn_and_degenerate_arcs_are_not_conflated(self):
        for start, end, value in ((345, 25, 40), (-10, 350, 360), (100, -260, 360),
                                  (30, 10, 340)):
            arc = Arc((6, -9), 2.5, start, end)
            r = measure(entities(arc), "arc_sweep")
            self.assertEqual((r["value"], r["unit"], r["center_mm"], r["radius_mm"]),
                             (value, "deg", [6, -9], 2.5))
            self.assertAlmostEqual(measure(entities(arc), "length")["value"], 5*pi*value/360)
        for g in (Arc((0, 0), 1, 90, 90), Arc((0, 0), 1, 15, 735), Circle((0, 0), 1)):
            with self.assertRaises(ValueError):
                measure(entities(g), "arc_sweep")

    def test_circle_radius_and_diameter_guides_recompute_at_live_model_origin(self):
        c = Circle((-5, 7), 2.375)
        self.assertEqual(measure(entities(c), "diameter")["points_mm"], [[-7.375, 7], [-2.625, 7]])
        moved = scale_uniform(translate(c, (11, 2)), (0, 0), 2)
        d = measure(entities(moved), "radius")
        self.assertEqual((d["value"], d["center_mm"], d["points_mm"]),
                         (4.75, [12, 18], [[12, 18], [16.75, 18]]))
        with self.assertRaises(ValueError):
            measure(entities(Ellipse((0, 0), (4, 0), 0.5)), "radius")

    def test_length_after_a209_mirror_measures_real_signed_arc_not_chord(self):
        original = Arc((4, 0), 2, 0, 90)
        flipped = checked_mirror(original, (0, 0), (0, 4))
        self.assertIsInstance(flipped, Polyline)
        self.assertLess(flipped.vertices[0].bulge, 0)
        for shape in (original, flipped):
            self.assertAlmostEqual(measure(entities(shape), "length")["value"], pi)
        joined = CurveChain((0, 0), (CurveStep((2, 0), 1), CurveStep((2, 4))), False)
        self.assertAlmostEqual(measure(entities(joined), "length")["value"], pi + 4)
        with self.assertRaises(ValueError):
            measure(entities(flipped), "arc_sweep")  # kind changed; never guessed from fit

    def test_closed_edge_adds_seam_and_group_bounds_follow_model_not_camera(self):
        ring = Polyline(tuple(Vertex(*p) for p in ((0, 0), (3, 0), (3, 4))), True)
        self.assertEqual(measure(entities(ring), "length")["value"], 12)
        line = rotate(Line((0, 0), (4, 3)), (0, 0), 90)
        r = measure(entities(line, Circle((6, 7), 2)), "bounds")
        self.assertEqual((r["value"], r["width_mm"], r["height_mm"]), ([-3, 0, 8, 9], 11, 9))
        self.assertEqual(measure(entities(line), "length")["value"], 5)

    def test_midpoint_handles_large_same_sign_and_adjacent_float_is_not_aliased(self):
        line = Line((1e308, 0), (1.2e308, 2))
        mid_x, mid_y = measure(entities(line), "coordinate", ["midpoint"])["value"]
        self.assertAlmostEqual(mid_x / 1e308, 1.1)
        self.assertEqual(mid_y, 1)
        tiny = Line((1., 0), (nextafter(1., 2.), 0))
        with self.assertRaises(ValueError):
            measure(entities(tiny), "coordinate", ["midpoint"])

    def test_reject_unsupported_or_lost_curves_rather_than_use_control_polygons(self):
        cubic = BezierPath(((0, 0), (1, 4), (3, 9), (7, 2)))
        mixed = CurveChain((0, 0), (CurveStep((7, 2), 0, ((1, 4), (3, 9))),), False)
        flat_but_nonzero = Polyline((Vertex(0, 0, 1e-16), Vertex(1, 0)))
        for g in (cubic, mixed, Ellipse((0, 0), (2, 1), 0.25), flat_but_nonzero):
            with self.assertRaises(ValueError):
                measure(entities(g), "length")
        curved = measure(entities(cubic), "bounds")
        self.assertLess(curved["value"][3], 9)  # derivative extrema, not max of handles

    def test_refuse_unrepresentable_measurement_or_stale_cardinality_and_extra_selectors(self):
        with self.assertRaises(ValueError):
            measure(entities(Line((-1e308, 0), (1e308, 0))), "length")
        items = entities(Line((1, 2), (4, 8)))
        for selection, kind, selectors in ((items, "distance", ()), (items, "length", ["end"]),
                                          (items*2, "line_angle", ()), (items, "area", ()),
                                          ([], "bounds", ()), (items, "coordinate", "start"),
                                          (items, "coordinate", ["bogus"])):
            with self.assertRaises(ValueError):
                measure(selection, kind, selectors)

    def test_native_cubic_estimate_against_analytic_parabola_length(self):
        # x=3t, y=3t²: the cubic controls below are a degree-elevated quadratic.
        expected = 1.5*sqrt(5) + 0.75*asinh(2)
        shape = BezierPath(((0, 0), (1, 0), (2, 1), (3, 3)))
        r = measure(entities(shape), "curve_length_estimate")
        self.assertTrue(r["estimated"])
        self.assertFalse(r["certified"])
        self.assertEqual(r["method"], "cubic_de_casteljau_chord_control_polygon")
        self.assertLessEqual(r["lower_estimate_mm"], expected)
        self.assertGreaterEqual(r["upper_estimate_mm"], expected)
        self.assertLessEqual(r["observed_interval_width_mm"],
                             r["absolute_gap_target_mm"] + r["relative_gap_target"]*r["lower_estimate_mm"])
        self.assertAlmostEqual(r["value"], expected, places=3)
        with self.assertRaises(ValueError):
            measure(entities(shape), "length")  # estimate never replaces analytic measurement

    def test_estimate_large_origin_does_not_subdivide_in_global_coordinates(self):
        path = BezierPath(((0, 0), (1, 0), (2, 1), (3, 3)))
        first = measure(entities(path), "curve_length_estimate")
        second = measure(entities(translate(path, (2**40, -2**40))), "curve_length_estimate")
        self.assertEqual(first["value"], second["value"])
        self.assertEqual(first["observed_interval_width_mm"], second["observed_interval_width_mm"])
        self.assertNotEqual(first["points_mm"], second["points_mm"])

    def test_mixed_curve_estimate_keeps_real_line_and_signed_arc_length(self):
        path = BezierPath(((0, 0), (1, 0), (2, 1), (3, 3)))
        chain = CurveChain((0, 0), (CurveStep((3, 3), 0, ((1, 0), (2, 1))),
                                   CurveStep((3, 7)), CurveStep((7, 7), -1)), False)
        one = measure(entities(path), "curve_length_estimate")
        mixed = measure(entities(chain), "curve_length_estimate")
        self.assertEqual(mixed["cubic_span_count"], 1)
        self.assertAlmostEqual(mixed["value"] - one["value"], 4 + 2*pi)

    def test_cubic_estimate_over_multiple_spans_and_bounded_failure(self):
        two = BezierPath(((0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (5, 1), (6, 3)))
        r = measure(entities(two), "curve_length_estimate")
        self.assertEqual(r["cubic_span_count"], 2)
        self.assertAlmostEqual(r["value"], 3 + 1.5*sqrt(5) + 0.75*asinh(2), places=3)
        with patch("engraving.dimension_measure.CURVE_MAX_VISITS", 1):
            with self.assertRaisesRegex(ValueError, "工作量上限"):
                measure(entities(two), "curve_length_estimate")
        with patch("engraving.dimension_measure.CURVE_MAX_DEPTH", 0):
            with self.assertRaisesRegex(ValueError, "深度上限"):
                measure(entities(two), "curve_length_estimate")
        for g in (Line((0, 0), (1, 2)), Arc((0, 0), 1, 30, 60), Ellipse((0, 0), (2, 1), 0.5),
                  CurveChain((1, 1), (CurveStep((2, 2)),), False)):
            with self.assertRaises(ValueError):
                measure(entities(g), "curve_length_estimate")
