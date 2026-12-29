"""Synthetic design-space examples; no reference drawing, font, CAM or machine."""
from fractions import Fraction
import unittest

from engraving.document import Entity
from engraving.geometry import Circle, Ellipse, Line, Polyline, Vertex
from engraving.industry_circle import MAX_PATTERN_CIRCLES, circle_pattern


def rect(x0, y0, x1, y1):
    return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def outline(coords, closed=True):
    return Polyline(tuple(Vertex(*xy) for xy in coords), closed)


def boundary(shape):
    return Entity("edge", shape, "装饰图形", 3)


def circles(source, **overrides):
    args = dict(radius_mm=1, pitch_mm=[3, 2], anchor_mm=[-1, 0], edge_gap_mm=1)
    return circle_pattern(source, **(args | overrides))


def centers(result):
    return tuple(e.geometry.center for e in result)


class IndustryCircleTests(unittest.TestCase):
    def test_explicit_world_grid_and_new_drawing_objects(self):
        source = boundary(outline(rect(0, 0, 10, 8)))
        out = circles(source)
        self.assertEqual(centers(out), tuple((x, y) for y in (2, 4, 6) for x in (2, 5, 8)))
        self.assertEqual(len({source.id, *(e.id for e in out)}), 10)
        self.assertTrue(all(type(e.geometry) is Circle and e.geometry.radius == 1
                            and (e.layer, e.color) == (source.layer, source.color) for e in out))
        again = circles(source)
        self.assertEqual(centers(out), centers(again))
        self.assertTrue({e.id for e in out}.isdisjoint(e.id for e in again))
        self.assertEqual(source, boundary(outline(rect(0, 0, 10, 8))))

    def test_winding_and_polygon_seam_do_not_change_locations(self):
        points = rect(-6, -9, 8, 3)
        a = circles(boundary(outline(points)), anchor_mm=[-3, -4])
        backwards = tuple(reversed(points[2:] + points[:2]))
        b = circles(boundary(outline(backwards)), anchor_mm=[-3, -4])
        self.assertEqual(centers(a), centers(b))
        self.assertTrue(any(x < 0 and y < 0 for x, y in centers(a)))
        shifted = circles(boundary(outline(points)), anchor_mm=[-2, -4])
        self.assertNotEqual(centers(a), centers(shifted))

    def test_circle_support_discards_bounding_box_corners(self):
        source = boundary(Circle((12, -2), 5.5))
        out = circles(source, radius_mm=.5, anchor_mm=(12, -2), pitch_mm=(3, 4))
        self.assertEqual(centers(out), ((12, -6), (9, -2), (12, -2), (15, -2), (12, 2)))
        for x, y in centers(out):
            self.assertLessEqual((Fraction(x)-12)**2 + (Fraction(y)+2)**2, 4**2)

    def test_single_center_when_gap_exhausts_radius_and_tangent_when_zero(self):
        out = circles(boundary(Circle((0, 0), 2)), radius_mm=1, edge_gap_mm=1,
                      anchor_mm=(0, 0), pitch_mm=(2, 2))
        self.assertEqual(centers(out), ((0, 0),))
        tangent = circles(boundary(outline(rect(0, 0, 4, 2))), edge_gap_mm=0,
                          anchor_mm=(1, 1), pitch_mm=(2, 2))
        self.assertEqual(centers(tangent), ((1, 1), (3, 1)))

    def test_no_automatic_fallback_or_duplicate_copy(self):
        source = boundary(Circle((1, 1), 2))
        cases = (dict(radius_mm=2, edge_gap_mm=0, pitch_mm=(4, 4), anchor_mm=(1, 1)),
                 dict(radius_mm=1.1, edge_gap_mm=1, pitch_mm=(3, 3)),
                 dict(radius_mm=1, edge_gap_mm=1, pitch_mm=(3, 3), anchor_mm=(0, 0)),
                 # Each coordinate lies in the centre box, none in its disk.
                 dict(radius_mm=1, edge_gap_mm=0, pitch_mm=(2, 2), anchor_mm=(0, 0)))
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                circles(source, **case)

    def test_unsupported_shapes_do_not_become_rectangular_envelopes(self):
        p = rect(0, 0, 12, 10)
        shapes = (outline(p, False), outline((p[0], p[2], p[1], p[3])),
                  outline((p[0], p[1], p[1], p[3])), outline((*p, p[0])),
                  outline(((0, 3), (3, 0), (6, 3), (3, 6))),
                  outline(((*p[0], 1e-19), *p[1:])), Line(p[0], p[2]), Ellipse((4, 4), (6, 0), .5))
        for shape in shapes:
            with self.subTest(shape=shape), self.assertRaises(ValueError):
                circles(boundary(shape))

    def test_reject_input_type_nonfinite_and_imprecise_integers(self):
        source = boundary(outline(rect(0, 0, 20, 8)))
        for case in (dict(radius_mm=True), dict(radius_mm=float("nan")), dict(radius_mm=0),
                     dict(edge_gap_mm=-.5), dict(pitch_mm=(2, 1.99)), dict(pitch_mm=(2, "3")),
                     dict(anchor_mm=(float("inf"), 0)), dict(anchor_mm=(2**54+1, 0)),
                     dict(anchor_mm=(10**400, 0)), dict(anchor_mm=(0, 0, 0))):
            with self.subTest(case=case), self.assertRaises(ValueError):
                circles(source, **case)

    def test_limits_reject_all_rather_than_clip_or_do_unbounded_work(self):
        args = dict(radius_mm=.5, pitch_mm=(1, 1), anchor_mm=(.5, .5), edge_gap_mm=0)
        out = circles(boundary(outline(rect(0, 0, 16, 16))), **args)
        self.assertEqual(len(out), MAX_PATTERN_CIRCLES)
        with self.assertRaisesRegex(ValueError, "不截断"):
            circles(boundary(outline(rect(0, 0, 17, 16))), **args)
        with self.assertRaisesRegex(ValueError, "候选格位"):
            circles(boundary(outline(rect(0, 0, 2, 4))), radius_mm=5e-324,
                    pitch_mm=(1e-323, 1e-323), edge_gap_mm=0, anchor_mm=(0, 0))

    def test_rounding_cannot_turn_near_tangencies_into_overlapping_output(self):
        base = 2**50  # binary64 spacing above base = 0.25
        source = boundary(outline(rect(base-.5, 0, base+1.25, 1)))
        # The second nominal centre base+.625 rounds to base+.5. Actual
        # centres would be only 0.5 mm apart, less than the 0.6 mm diameter.
        with self.assertRaisesRegex(ValueError, "相交或重合"):
            circles(source, radius_mm=.3, pitch_mm=(.625, 1), edge_gap_mm=0,
                    anchor_mm=(base, .5))

    def test_recheck_stored_center_against_real_wall(self):
        base = 2**50
        # base-.25+.89 rounds to base+.75, outside the real upper
        # centre limit base+1-.35, although the nominal centre is inside.
        source = boundary(outline(rect(base-1, 0, base+1, 1)))
        with self.assertRaisesRegex(ValueError, "不能保持网格位置或边界净距"):
            circles(source, radius_mm=.35, pitch_mm=(.89, 1), edge_gap_mm=0,
                    anchor_mm=(base-.25, .5))

    def test_far_origin_swallowed_radius_is_not_a_valid_design_circle(self):
        base = 2**52
        source = boundary(Circle((base, base), 6))
        with self.assertRaises(ValueError):
            circles(source, radius_mm=.125, pitch_mm=(4, 4), anchor_mm=(base, base), edge_gap_mm=0)
