"""Nonuniform multi-span DXF, verified with an independent B-spline basis."""
from functools import lru_cache
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_dxf_spline import distance_to_segment

CONTROL = ((2, -2), (4, 7), (8, 17), (15, -10), (18, 29), (25, 5), (30, 6))
KNOTS = (3,) * 4 + (4, 7, 9) + (15,) * 4


def reference_xy(t, controls=CONTROL, knots=KNOTS):
    """Evaluate via Cox–de Boor basis functions, not control-polygon recursion."""
    if t == knots[-1]:
        return controls[-1]

    @lru_cache(maxsize=None)
    def basis(i, p):
        if not p:
            return int(knots[i] <= t < knots[i + 1])
        left, right = knots[i + p] - knots[i], knots[i + p + 1] - knots[i + 1]
        return ((t - knots[i]) * basis(i, p - 1) / left if left else 0) + (
            (knots[i + p + 1] - t) * basis(i + 1, p - 1) / right if right else 0
        )

    return tuple(sum(basis(i, 3) * q[axis] for i, q in enumerate(controls)) for axis in (0, 1))


class DxfSplineSpanTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "spline.dxf"
        self.c = Commands()

    def write(self, knots=KNOTS, control=CONTROL):
        drawing = ezdxf.new("R2000", units=4)
        drawing.layers.new("EDGE", dxfattribs={"color": 2})
        space = drawing.modelspace()
        space.add_line((0, 0), (1, 0))
        edge = space.add_spline(dxfattribs={"layer": "EDGE", "color": 4})
        edge.control_points = control
        edge.knots = knots
        drawing.saveas(self.path)

    def vertices(self, tolerance):
        self.c.import_dxf(self.path, spline_tolerance_mm=tolerance, **self.c.guard())
        item = self.c.document.drawing.entities[1]
        self.assertEqual((item.layer, item.color, item.geometry.closed), ("EDGE", 4, False))
        return [(v.x, v.y) for v in item.geometry.vertices]

    def test_nonuniform_curve_and_each_knot_boundary_in_order(self):
        self.write()
        default = self.c.preflight_dxf(self.path)
        self.assertEqual(default["issues"][0]["reason"], "UNSUPPORTED_TYPE")
        before, file_bytes = self.c.get_document(), self.path.read_bytes()
        tight = self.c.preflight_dxf(self.path, spline_tolerance_mm=0.035)
        loose = self.c.preflight_dxf(self.path, spline_tolerance_mm=0.30)
        self.assertTrue(tight["ready_to_import"])
        self.assertEqual(tight["spline_approximation"]["count"], 1)
        self.assertGreater(tight["spline_approximation"]["vertex_count"], loose["spline_approximation"]["vertex_count"])
        self.assertEqual(self.c.get_document(), before)
        self.assertEqual(self.path.read_bytes(), file_bytes)
        points = self.vertices(0.035)
        self.assertEqual((points[0], points[-1]), (CONTROL[0], CONTROL[-1]))
        self.assertEqual(tight["spline_approximation"]["vertex_count"], len(points))

        previous = 0
        for knot in (4, 7, 9):
            x, y = reference_xy(knot)
            found = [i for i, (a, b) in enumerate(points) if abs(x - a) < 1e-12 and abs(y - b) < 1e-12]
            self.assertEqual(len(found), 1)
            self.assertGreater(found[0], previous)
            previous = found[0]
        for i in range(601):
            p = reference_xy(3 + i / 50)
            self.assertLessEqual(min(distance_to_segment(p, a, b) for a, b in zip(points, points[1:])), 0.035)

    def test_parameter_shift_and_scale_do_not_change_the_folded_result(self):
        self.write()
        unshifted = self.vertices(0.05)
        self.write(knots=tuple(10**15 + 4 * t for t in KNOTS))
        self.assertEqual(unshifted, self.vertices(0.05))

    def test_refuses_repeated_ambiguous_and_unclamped_knots_and_excess_controls(self):
        self.write()
        self.vertices(0.035)
        before = self.c.get_document()
        rows = (
            ((3,) * 4 + (4, 4, 9) + (15,) * 4, CONTROL, "内部节点"),
            ((3,) * 4 + (4, 4 + 1e-13, 9) + (15,) * 4, CONTROL, "内部节点"),
            ((3,) * 4 + (4, 9, 7) + (15,) * 4, CONTROL, "内部节点"),
            ((3,) * 4 + (4, 7, 9) + (14, 15, 15, 15), CONTROL, "夹持节点"),
            ((0,) * 4 + tuple(range(1, 62)) + (62,) * 4, tuple((i, i % 2) for i in range(65)), "控制点"),
        )
        for knots, points, problem in rows:
            with self.subTest(problem=problem, start=knots[:8]):
                self.write(knots, points)
                report = self.c.preflight_dxf(self.path, spline_tolerance_mm=0.035)
                self.assertFalse(report["ready_to_import"])
                self.assertEqual((report["accepted_count"], report["rejected_count"]), (1, 1))
                self.assertIn(problem, report["issues"][0]["message"])
                with self.assertRaises(WorkbenchError) as exc:
                    self.c.import_dxf(self.path, spline_tolerance_mm=0.035, **self.c.guard())
                self.assertEqual(exc.exception.code, "UNSUPPORTED_GEOMETRY")
                self.assertEqual(self.c.get_document(), before)

    def test_simple_straight_input_retains_all_span_boundaries(self):
        points = tuple((i, 2 * i) for i in range(7))
        self.write(control=points)
        flat = self.vertices(0.5)
        self.assertEqual(len(flat), 5)
        for actual, u in zip(flat, (3, 4, 7, 9, 15)):
            for a, b in zip(actual, reference_xy(u, points)):
                self.assertAlmostEqual(a, b, places=12)
