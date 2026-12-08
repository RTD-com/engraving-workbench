"""Closed clamped single-span DXF import, checked against an independent cubic."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_dxf_spline import cubic_at, distance_to_segment


CONTROL = ((0, 0), (8, 10), (-8, 10), (0, 0))
KNOTS = (2,) * 4 + (5,) * 4


class ClosedDxfSplineTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "loop.dxf"
        self.c = Commands()

    def write(self, controls=CONTROL, *, flags=9, units=4, knots=KNOTS, weights=()):
        drawing = ezdxf.new("R2000", units=units)
        drawing.layers.new("CURVE", dxfattribs={"color": 2})
        model = drawing.modelspace()
        model.add_line((20, 0), (30, 0))
        curve = model.add_spline(dxfattribs={"layer": "CURVE", "color": 4, "flags": flags})
        curve.control_points = controls
        curve.knots = knots
        if weights:
            curve.weights = weights
        drawing.saveas(self.path)

    def test_opt_in_keeps_one_closed_ring_in_mm_after_r12_readback(self):
        self.write()
        original = self.path.read_bytes()
        before = self.c.get_document()
        default = self.c.preflight_dxf(self.path)
        self.assertEqual(default["issues"][0]["reason"], "UNSUPPORTED_TYPE")
        tol = 0.025
        expected = self.c.preflight_dxf(self.path, spline_tolerance_mm=tol)
        self.assertEqual((expected["accepted_count"], expected["spline_approximation"]["count"]), (2, 1))
        self.assertTrue(expected["ready_to_import"])
        self.assertEqual(self.c.get_document(), before)
        self.c.import_dxf(self.path, spline_tolerance_mm=tol, **self.c.guard())
        item = self.c.document.drawing.entities[1]
        points = [(v.x, v.y) for v in item.geometry.vertices]
        self.assertTrue(item.geometry.closed)
        self.assertEqual(len(set(points)), len(points))
        self.assertEqual(points[0], (0, 0))
        self.assertEqual(len(points), expected["spline_approximation"]["vertex_count"])
        self.assertEqual(max(p[1] for p in points), 7.5)
        self.assertEqual((item.layer, item.color), ("CURVE", 4))
        segments = list(zip(points, points[1:] + points[:1]))
        for i in range(601):
            point = cubic_at(CONTROL, i / 600, 1)
            self.assertLessEqual(min(distance_to_segment(point, p, q) for p, q in segments), tol)
        out = self.root / "result.dxf"
        self.c.export_dxf(out, **self.c.guard())
        independent = ezdxf.readfile(out)
        line, ring = independent.modelspace()
        self.assertEqual((independent.dxfversion, line.dxftype(), ring.dxftype()), ("AC1009", "LINE", "POLYLINE"))
        self.assertTrue(ring.is_closed)
        self.assertEqual((ring.dxf.layer, ring.dxf.color), ("CURVE", 4))
        self.assertEqual([tuple(v.dxf.location) for v in ring.vertices], [(*v, 0) for v in points])
        self.assertEqual(self.path.read_bytes(), original)

    def test_bad_closure_and_degenerate_geometry_are_never_repaired(self):
        rows = (
            (dict(controls=(*CONTROL[:3], (0, 0.0001))), "精确同点"),
            (dict(controls=(*CONTROL[:3], (1, 1))), "精确同点"),
            (dict(flags=8), "开放折线"),
            (dict(flags=3), "非周期"),
            (dict(flags=5, weights=(1, 1, 1, 1)), "无权重"),
            (dict(controls=((0, 0), (2, 4), (-2, -4), (0, 0))), "共线"),
            (dict(controls=((0, 0), (0, 0), (-2, -4), (0, 0))), "共线"),
            (dict(controls=((0, 0), (8, 10, 1e-10), *CONTROL[2:])), "非零 Z"),
            (dict(knots=(2, 2, 2, 3, 4, 5, 5, 5)), "夹持"),
            (dict(controls=(*CONTROL[:3], (-4, 3), (0, 0)), knots=(2,) * 4 + (3,) + (5,) * 4), "单跨度"),
        )
        self.write()
        self.c.import_dxf(self.path, spline_tolerance_mm=0.035, **self.c.guard())
        before = self.c.get_document()
        for opts, reason in rows:
            with self.subTest(reason=reason, opts=opts):
                self.write(**opts)
                raw = self.path.read_bytes()
                args = {"spline_tolerance_mm": 0.035}
                preflight = self.c.preflight_dxf(self.path, **args)
                self.assertFalse(preflight["ready_to_import"])
                self.assertEqual((preflight["accepted_count"], preflight["rejected_count"]), (1, 1))
                self.assertIn(reason, preflight["issues"][0]["message"])
                with self.assertRaises(WorkbenchError) as exc:
                    self.c.import_dxf(self.path, **args, **self.c.guard())
                self.assertEqual(exc.exception.code, "UNSUPPORTED_GEOMETRY")
                self.assertEqual(self.c.get_document(), before)
                self.assertEqual(self.path.read_bytes(), raw)

    def test_not_enough_points_and_point_limit_use_post_closure_vertex_count(self):
        self.write(flags=1)
        coarse = self.c.preflight_dxf(self.path, spline_tolerance_mm=100)
        self.assertIn("顶点不足", coarse["issues"][0]["message"])
        self.assertFalse(coarse["ready_to_import"])
        n = self.c.preflight_dxf(self.path, spline_tolerance_mm=0.1)["spline_approximation"]["vertex_count"]
        with patch("engraving.dxf_spline.MAX_SPLINE_VERTICES", n):
            self.assertTrue(self.c.preflight_dxf(self.path, spline_tolerance_mm=0.1)["ready_to_import"])
        with patch("engraving.dxf_spline.MAX_SPLINE_VERTICES", n - 1):
            self.assertFalse(self.c.preflight_dxf(self.path, spline_tolerance_mm=0.1)["ready_to_import"])

    def test_explicit_mcp_import_applies_inch_scale_before_approximation(self):
        self.write(units=1)
        server = make_server(self.root)
        args = {"path": self.path.name, "spline_tolerance_mm": 0.08}

        async def execute():
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, opts:
                       {"ok": True, "result": self.c.call_local(name, opts, ws)}):
                preview = (await server.call_tool("preflight_dxf", args)).structured_content["result"]
                self.assertTrue(preview["ready_to_import"])
                self.assertAlmostEqual(preview["units"]["scale_to_mm"], 25.4, places=8)
                await server.call_tool("import_dxf", args | self.c.guard())

        asyncio.run(execute())
        ring = self.c.document.drawing.entities[1].geometry
        self.assertTrue(ring.closed)
        self.assertAlmostEqual(max(v.y for v in ring.vertices), 190.5, places=8)
