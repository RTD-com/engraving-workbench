from types import SimpleNamespace
import unittest

from engraving.geometry import Polyline
from engraving.image_trace import TracePath, trace_centerlines
from engraving.raster import build_calibration
from engraving.trace_session import fit_reviewed_paths


class TraceIntegrityTests(unittest.TestCase):
    def test_shared_node_survives_approximating_the_body_layer(self):
        paths = (
            TracePath("left", ((0, 0), (5, 0.5)), start_node="left", end_node="joint"),
            TracePath("right", ((5, 0.5), (10, 0)), start_node="joint", end_node="right"),
            TracePath("note", ((5, 0.5), (5, 4)), start_node="joint", end_node="tip"),
        )
        calibration = build_calibration((0, 0), (10, 0), 10)
        items, _, _ = fit_reviewed_paths(
            paths, {"left": "body", "right": "body", "note": "annotation"},
            calibration, 0.85, cancelled=lambda: False,
        )
        body = [item for role, item in items if role == "body"]
        self.assertEqual(len(body), 1)
        self.assertIsInstance(body[0], Polyline)
        self.assertIn((5.0, -0.5), tuple(vertex.xy for vertex in body[0].vertices))

    def test_isolated_two_by_two_ink_has_a_visible_issue(self):
        pixels = bytearray([255] * 80)
        for y in (3, 4):
            for x in (6, 7):
                pixels[y * 10 + x] = 0
        result = trace_centerlines(SimpleNamespace(width=10, height=8, gray=bytes(pixels)))
        self.assertFalse(result.paths)
        self.assertEqual(len(result.issues), 1)
        self.assertIn(result.issues[0].location_px, ((6, 3), (7, 3), (6, 4), (7, 4)))
