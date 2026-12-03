from math import acos, pi
import unittest

from engraving.geometry import Arc, Circle, Line, bounds_of, make_polyline
import engraving

try:
    from engraving.regions import boolean_contours, net_area, offset_contour
except ImportError as error:
    if error.name != f"{engraving.__name__}.regions":
        raise
    boolean_contours = net_area = offset_contour = None


def rectangle(x, y, width, height):
    return make_polyline(((x, y), (x + width, y), (x + width, y + height), (x, y + height)), True)


class RegionTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(callable(boolean_contours) and callable(net_area) and callable(offset_contour),
                        "The shared region operations must be available")

    def test_boolean_areas_of_overlapping_rectangles(self):
        first, second = rectangle(0, 0, 10, 10), rectangle(5, 0, 10, 10)
        for operation, expected in (("union", 150), ("intersection", 50), ("difference", 50)):
            with self.subTest(operation=operation):
                result = boolean_contours([first], [second], operation)
                self.assertEqual(len(result), 1)
                self.assertAlmostEqual(net_area(result), expected, places=8)

    def test_difference_keeps_an_internal_hole(self):
        result = boolean_contours([rectangle(0, 0, 10, 10)], [Circle((5, 5), 2)], "difference")
        self.assertEqual(len(result), 2)
        self.assertAlmostEqual(net_area(result), 100 - 4 * pi, places=8)

    def test_circle_intersection_retains_the_two_analytic_arcs(self):
        result = boolean_contours([Circle((0, 0), 5)], [Circle((6, 0), 5)], "intersection")
        self.assertEqual(len(result), 1)
        self.assertTrue(all(vertex.bulge for vertex in result[0].vertices))
        self.assertAlmostEqual(net_area(result), 50 * acos(0.6) - 24, places=8)

    def test_tangent_circles_have_two_simple_union_boundaries(self):
        first, second = Circle((0, 0), 5), Circle((10, 0), 5)
        self.assertEqual(boolean_contours([first], [second], "intersection"), ())
        result = boolean_contours([first], [second], "union")
        self.assertEqual(len(result), 2)
        self.assertAlmostEqual(net_area(result), 50 * pi, places=8)

    def test_shared_edge_disappears_from_the_union(self):
        result = boolean_contours([rectangle(0, 0, 2, 2)], [rectangle(2, 0, 2, 2)], "union")
        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(net_area(result), 8, places=8)

    def test_matching_operands_have_empty_difference_in_either_orientation(self):
        first = rectangle(0, 0, 2, 3)
        reverse = make_polyline(tuple(vertex.xy for vertex in reversed(first.vertices)), True)
        self.assertEqual(boolean_contours([first], [reverse], "difference"), ())

    def test_disconnected_operands_preserve_separate_components(self):
        result = boolean_contours([rectangle(0, 0, 2, 3)], [rectangle(5, 5, 2, 2)], "union")
        self.assertEqual(len(result), 2)
        self.assertAlmostEqual(net_area(result), 10, places=8)

    def test_self_crossing_loop_is_rejected(self):
        crossing = make_polyline(((0, 0), (5, 5), (0, 5), (2, 0)), True)
        with self.assertRaises(ValueError):
            boolean_contours([crossing], [rectangle(0, 0, 10, 10)], "union")

    def test_circle_offset_changes_radius_and_rejects_collapse(self):
        circle = Circle((3, -2), 5)
        self.assertEqual(offset_contour(circle, distance_mm=2, side="outside"), (Circle((3, -2), 7),))
        with self.assertRaises(ValueError):
            offset_contour(circle, distance_mm=5, side="inside")

    def test_open_line_offset_uses_the_picked_side(self):
        result = offset_contour(Line((0, 0), (10, 0)), distance_mm=3,
                                side="point", side_point_mm=(4, -5))
        self.assertEqual(result, (Line((0, -3), (10, -3)),))

    def test_open_arc_offset_preserves_angular_interval(self):
        result = offset_contour(Arc((0, 0), 5, 350, 20), distance_mm=1, side="left")
        self.assertEqual(len(result), 1)
        self.assertIsInstance(result[0], Arc)
        self.assertEqual(result[0].radius, 4)
        self.assertAlmostEqual(result[0].start_angle % 360, 350)
        self.assertAlmostEqual(result[0].end_angle % 360, 20)

    def test_outward_miter_keeps_a_concave_corner(self):
        shape = make_polyline(((0, 0), (10, 0), (10, 4), (4, 4), (4, 10), (0, 10)), True)
        result = offset_contour(shape, distance_mm=1, side="outside", join="miter")
        self.assertEqual(len(result), 1)
        self.assertAlmostEqual(net_area(result), 108, places=8)

    def test_round_offset_keeps_radius_and_rectangle_extents(self):
        result = offset_contour(rectangle(0, 0, 2, 3), distance_mm=1, side="outside", join="round")
        self.assertEqual(len(result), 1)
        bounds = bounds_of(result[0])
        self.assertAlmostEqual(bounds.width, 4, places=8)
        self.assertAlmostEqual(bounds.height, 5, places=8)
        self.assertAlmostEqual(net_area(result), 16 + pi, places=8)


if __name__ == "__main__":
    unittest.main()
