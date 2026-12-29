"""Local regressions for editable grid boundaries. Synthetic inputs only."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from engraving.document import WorkbenchError
from engraving.image_trace import TraceSettings, trace_centerlines
from engraving.raster_outline import trace_outlines


def source(gray):
    h, w = gray.shape
    return SimpleNamespace(width=w, height=h, gray=gray.tobytes())


def settings(mode="both", roi=None, invert=False, threshold=127):
    return SimpleNamespace(mode=mode, roi=roi, invert=invert, threshold=threshold)


def trace(gray, **kwargs):
    return trace_outlines(source(gray), settings(**kwargs))


def blank(h=13, w=17):
    return np.full((h, w), 255, np.uint8)


def ring_area(path):
    pts = path.points_px
    return sum(a[0]*b[1] - b[0]*a[1] for a, b in zip(pts, pts[1:]+pts[:1])) / 2


class RasterOutlineTests(unittest.TestCase):
    def test_asymmetric_frame_half_pixel_edges_and_sides(self):
        im = blank()
        im[3:6, 4:11] = 0
        result = trace(im)
        path, = result.paths
        self.assertEqual(set(path.points_px), {(3.5, 2.5), (10.5, 2.5),
                                              (10.5, 5.5), (3.5, 5.5)})
        self.assertTrue(path.closed)
        self.assertTrue(path.id.startswith("outer:"))
        self.assertEqual(ring_area(path), 21)
        self.assertEqual(result.issues, ())

    def test_nested_rings_hole_island_and_direction(self):
        im = blank()
        im[2:11, 2:13] = 0
        im[4:9, 4:11] = 255
        im[6, 7] = 0
        paths = trace(im).paths
        self.assertCountEqual(map(ring_area, paths), (99, -35, 1))
        self.assertEqual(sum(map(ring_area, paths)), np.count_nonzero(im == 0))
        for mode in ("outer", "inner"):
            selected = trace(im, mode=mode)
            self.assertEqual(selected.paths, tuple(p for p in paths if p.id.startswith(mode + ":")))
            self.assertTrue(all(p.start_node is None and p.end_node is None for p in selected.paths))
        self.assertEqual(trace(im), trace(im))

    def test_roi_is_in_source_coordinates_not_local_origin(self):
        im = blank()
        im[6:9, 7:11] = 0
        self.assertEqual(trace(im), trace(im, roi=(4, 4, 15, 11)))

    def test_boundary_cut_is_not_a_generated_closed_object(self):
        im = blank()
        im[3:6, 2:9] = 0
        im[8, 12] = 0
        cut = trace(im, roi=(4, 1, 16, 12))
        self.assertEqual([ring_area(p) for p in cut.paths], [1])
        warning, = cut.issues
        self.assertEqual(warning.code, "clipped")
        self.assertEqual(warning.location_px[0], 3.5)
        self.assertEqual(warning.path_ids, ())

    def test_source_edge_also_cannot_supply_observed_closure(self):
        im = blank()
        im[:5, 4:8] = 0
        result = trace(im)
        self.assertEqual(result.paths, ())
        self.assertEqual([issue.code for issue in result.issues], ["clipped"])

    def test_diagonals_are_not_connected_by_an_invented_neck(self):
        im = blank()
        im[4, 4] = im[5, 5] = 0
        result = trace(im)
        self.assertEqual([ring_area(p) for p in result.paths], [1, 1])
        self.assertEqual({issue.path_ids[0] for issue in result.issues}, {p.id for p in result.paths})
        self.assertTrue(all(i.code == "diagonal_contact" and i.location_px == (4.5,4.5)
                            for i in result.issues))

    def test_pinch_touching_exterior_is_not_an_unambiguous_hole(self):
        im = blank()
        im[4:7, 4:7] = 0
        im[4, 4] = im[5, 5] = 255
        result = trace(im)
        self.assertFalse(result.paths)
        self.assertTrue(any(i.code == "non_simple" for i in result.issues))

    def test_foreground_threshold_equality_and_inverse(self):
        im = blank()
        im[2:4, 8:11] = 126
        im[5:7, 8:11] = 127
        dark = trace(im, threshold=126)
        light = trace(255 - im, threshold=128, invert=True)
        self.assertEqual(dark.paths, light.paths)
        self.assertEqual(len(dark.paths), 1)
        self.assertEqual(len(trace(im, threshold=127).paths), 2)
        self.assertIsInstance(trace(im, threshold=None).threshold, int)

    def test_thick_open_stroke_skeleton_is_not_its_perimeter(self):
        im = blank(25, 45)
        im[10:15, 6:37] = 0
        center, = trace_centerlines(source(im), TraceSettings(threshold=127)).paths
        outline, = trace(im, mode="outer").paths
        self.assertFalse(center.closed)
        self.assertTrue(outline.closed)
        self.assertEqual(ring_area(outline), 155)

    def test_immediate_and_midscan_cancellation_no_partial_result(self):
        im = blank(100, 90)
        im[20:50, 10:45] = 0
        for stop in (1, 24):
            calls = 0
            def cancelled():
                nonlocal calls
                calls += 1
                return calls >= stop
            with self.assertRaises(WorkbenchError) as raised:
                trace_outlines(source(im), settings(), cancelled)
            self.assertEqual(raised.exception.code, "TRACE_CANCELLED")

    def test_area_edges_and_island_budgets_reject_whole_result(self):
        im = blank()
        im[2:5, 2:5] = im[8:11, 8:11] = 0
        for limit, value in (("MAX_AREA", 90), ("MAX_EDGES", 18), ("MAX_RINGS", 1)):
            with self.subTest(limit=limit), patch("engraving.raster_outline."+limit, value):
                with self.assertRaises(WorkbenchError) as raised:
                    trace(im)
                self.assertEqual(raised.exception.code, "TRACE_LIMIT")

    def test_malformed_buffer_and_parameters_do_not_emit_geometry(self):
        im = blank()
        for options in (settings(mode="automatic"), settings(threshold=True), settings(invert=1),
                        settings(roi=[0, 0, 0, 2]), settings(roi=[True, 0, 3, 3])):
            with self.assertRaises(WorkbenchError) as raised:
                trace_outlines(source(im), options)
            self.assertEqual(raised.exception.code, "INVALID_TRACE")
        with self.assertRaises(WorkbenchError):
            trace_outlines(SimpleNamespace(width=5, height=5, gray=bytes(24)), settings())
