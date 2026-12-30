import math
import unittest

from engraving.geometry import Arc, Circle, Line, Polyline, Vertex, arc_span, bounds_of, mirror, rotate, scale_uniform, translate


class GeometryTests(unittest.TestCase):
    def test_whole_arc_transforms_preserve_seam_and_exact_turn(self):
        arc = Arc((0, 0), 3, 90, 450)
        reflected = mirror(arc, (0, 0), (1, 0))
        self.assertEqual((reflected.start_angle, reflected.end_angle), (270, 630))
        for angle in (0.1, -45.5, 240.125, -90):
            result = rotate(arc, (0, 0), angle)
            self.assertAlmostEqual(result.start_angle, (90 + angle) % 360)
            self.assertEqual(arc_span(result).sweep, 360)
        with self.assertRaises(ValueError):
            rotate(Arc((0, 0), 3, 0, 360), (0, 0), 1e-16)

    def test_positive_and_negative_bulges_have_correct_extrema(self):
        for bulge, lower, upper in [(1, -5, 0), (-1, 0, 5)]:
            with self.subTest(bulge=bulge):
                shape = Polyline((Vertex(0, 0, bulge), Vertex(10, 0)))
                bounds = bounds_of(shape)
                self.assertAlmostEqual(bounds.min_x, 0)
                self.assertAlmostEqual(bounds.max_x, 10)
                self.assertAlmostEqual(bounds.min_y, lower)
                self.assertAlmostEqual(bounds.max_y, upper)

    def test_arc_crossing_zero_contains_rightmost_point(self):
        bounds = bounds_of(Arc((0, 0), 10, 350, 10))
        self.assertAlmostEqual(bounds.max_x, 10)
        self.assertAlmostEqual(bounds.min_x, 10 * math.cos(math.radians(10)))
        self.assertAlmostEqual(bounds.max_y, 10 * math.sin(math.radians(10)))
        self.assertAlmostEqual(bounds.min_y, -10 * math.sin(math.radians(10)))

    def test_closed_polyline_uses_last_bulge_and_preserves_repeated_points(self):
        polyline = Polyline((Vertex(0, 0), Vertex(10, 0), Vertex(10, 0, -1)), closed=True)
        bounds = bounds_of(polyline)
        self.assertAlmostEqual(bounds.min_y, -5)
        self.assertAlmostEqual(bounds.max_y, 0)
        self.assertEqual(len(polyline.vertices), 3)

    def test_circle_and_line_translation(self):
        self.assertEqual(translate(Line((0, 0), (1, 2)), (2, -3)), Line((2, -3), (3, -1)))
        circle = translate(Circle((1, 1), 5), (2, -3))
        self.assertEqual(circle, Circle((3, -2), 5))
        self.assertEqual(bounds_of(circle).width, 10)

    def test_identity_transforms_do_not_lose_precision_with_a_distant_pivot(self):
        shape = Line((1, 1), (2, 2))
        pivot = (1e16, 1e16)
        self.assertEqual(rotate(shape, pivot, 360), shape)
        self.assertEqual(scale_uniform(shape, pivot, 1), shape)

