import math
import unittest
from types import SimpleNamespace

import numpy as np

from engraving.document import WorkbenchError
from engraving.geometry import Arc, Circle, Line, Polyline, arc_span
from engraving.image_trace import (
    TracePath, TraceSettings, fit_paths, reconnect_paths, trace_centerlines,
)


def trace(image, **kwargs):
    h, w = image.shape
    source = SimpleNamespace(gray=image.tobytes(), width=w, height=h)
    return trace_centerlines(source, TraceSettings(**kwargs))


class Identity:
    mm_per_px = 1.0

    def to_world(self, p):
        return p[0], -p[1]


class TraceTests(unittest.TestCase):
    def test_thick_strokes_preserve_single_paths_and_junctions(self):
        im = np.full((61, 61), 255, np.uint8)
        im[28:33, 5:56] = 0
        result = trace(im)
        self.assertEqual(len(result.paths), 1)
        self.assertLess(max(abs(y - 30) for x, y in result.paths[0].points_px), 1)
        im[8:30, 28:33] = 0
        self.assertEqual(len(trace(im).paths), 3)
        im[:] = 255
        for i in range(7, 54):
            im[i, i-1:i+2] = im[i, 59-i:62-i] = 0
        paths = trace(im).paths
        self.assertEqual(len(paths), 4)
        nodes = [n for p in paths for n in (p.start_node, p.end_node)]
        self.assertEqual(max(nodes.count(n) for n in set(nodes)), 4)

    def test_centerline_keeps_holes_and_real_gaps(self):
        im = np.full((51, 61), 255, np.uint8)
        yy, xx = np.indices(im.shape)
        d = np.hypot(xx - 25, yy - 25)
        im[(abs(d - 18) < 1.7) | (abs(d - 8) < 1.5)] = 0
        self.assertEqual([p.closed for p in trace(im).paths], [True, True])
        im[24:27, 25:] = 255
        paths = trace(im).paths
        self.assertEqual([p.closed for p in paths], [False, False])
        self.assertEqual(len(reconnect_paths(paths)), 2)

    def test_threshold_preview_reports_weak_or_clipped_parts(self):
        im = np.zeros((20, 30), np.uint8)
        im[10, 5:22] = 21
        result = trace(im, roi=(9, 3, 25, 18), invert=True)
        self.assertEqual(result, trace(im, roi=(9, 3, 25, 18), invert=True))
        self.assertEqual(min(x for x,y in result.paths[0].points_px), 9)
        self.assertTrue({'low_contrast', 'clipped'} <= {i.code for i in result.issues})
        self.assertTrue(all(i.location_px is not None for i in result.issues))

    def test_reconnect_role_filtered_loop_at_shared_nodes(self):
        a = TracePath("a", ((0,0),(3,0),(3,3)), False, "j", "k")
        b = TracePath("b", ((0,0),(0,3),(3,3)), False, "j", "k")
        branch = TracePath("c", ((3,3),(5,5)), False, "k", "end")
        loop, = reconnect_paths((a,b))
        self.assertTrue(loop.closed)
        self.assertEqual(len(loop.points_px), 4)
        self.assertEqual(len(reconnect_paths((a,b,branch))), 2)

    def test_fit_recovers_lines_circles_and_arcs_with_correct_direction(self):
        line = TracePath('l', ((0,0),(1,1),(2,2)))
        pts = tuple((10*math.cos(i*math.pi/90),10*math.sin(i*math.pi/90)) for i in range(180))
        circle = TracePath('c', pts, True)
        arc = TracePath('a', pts[:46])
        results = fit_paths((line,circle,arc),Identity(),0.01).paths
        l,c,a = [r.geometries[0] for r in results]
        self.assertEqual(l, Line((0,0),(2,-2)))
        self.assertIsInstance(c, Circle)
        self.assertAlmostEqual(c.radius, 10)
        self.assertIsInstance(a, Arc)
        self.assertAlmostEqual(arc_span(a).sweep, 90)
        self.assertAlmostEqual(a.start_angle % 360,270)
        for r in results:
            self.assertLessEqual(r.max_deviation_mm,0.01)
            self.assertLessEqual(r.p95_deviation_mm,r.max_deviation_mm)

    def test_fit_preserves_corners_open_paths_and_last_arc(self):
        square = ((0,0),(4,0),(4,4),(0,4))
        pts = ((0,0),(2,0),(2,1),(3,1),(3,0),(5,0))
        results = fit_paths((TracePath('s',square,True),TracePath('k',pts)),Identity(),0.02).paths
        for r, points, closed in zip(results,(square,pts),(True,False)):
            g = r.geometries[0]
            self.assertIsInstance(g,Polyline)
            self.assertEqual(g.closed,closed)
            self.assertEqual([v.xy for v in g.vertices], [(x,-y) for x,y in points])

    def test_cancellation_and_invalid_input(self):
        source = SimpleNamespace(width=5,height=5,gray=bytes(25))
        with self.assertRaises(WorkbenchError) as e:
            trace_centerlines(source,cancelled=lambda: True)
        self.assertEqual(e.exception.code,'TRACE_CANCELLED')
        with self.assertRaises(WorkbenchError):
            trace_centerlines(source,TraceSettings(roi=(-1,0,2,4)))
        with self.assertRaises(WorkbenchError):
            fit_paths((),Identity(),0)


    def test_antialias_subpixel_refinement_retains_nodes_and_reduces_phase_error(self):
        target = 10.35
        y = np.arange(24)
        coverage = np.clip(2.0 - abs(y-target),0.,1.)
        im = np.full((24,80),255,np.uint8)
        im[:,4:75] = np.round(255*(1-coverage[:,None])).astype(np.uint8)
        unrefined, = trace(im).paths
        refined, = trace(im,refine=True).paths
        for index in (0,-1):
            self.assertEqual(refined.points_px[index],unrefined.points_px[index])
        raw_y = np.asarray(unrefined.points_px)[5:-5,1]
        fine_y = np.asarray(refined.points_px)[5:-5,1]
        self.assertLess(np.mean(abs(fine_y-target)), np.mean(abs(raw_y-target))*.4)

    def test_clipped_thick_stroke_and_isolated_weak_point_are_locatable(self):
        im = np.full((40,80),255,np.uint8)
        im[18:23,:68] = 0
        im[7,39] = 202
        result = trace(im)
        clipped = [issue for issue in result.issues if issue.code == 'clipped']
        self.assertTrue(any(i.location_px[0] == 0 and i.path_ids for i in clipped))
        weak = [i for i in result.issues if i.code == 'weak']
        self.assertIn((39,7),[i.location_px for i in weak])
