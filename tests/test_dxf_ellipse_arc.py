"""Exercise strict open ellipse DXF interop against an independent formula."""
import asyncio
from math import atan2, cos, dist, pi, sin, tau
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_dxf_spline import distance_to_segment


C, U, V = (8, -2), (12, 5), (-2.5, 6)
START, END, TOL = 0.2, 4.7, 0.04


def location(a, scale=1):
    return tuple(scale * (c + u * cos(a) + v * sin(a)) for c, u, v in zip(C, U, V))


class DxfEllipseArcTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "arcs.dxf"
        self.commands = Commands()

    def write(self, *, start=START, end=END, units=4, full=False, center=C,
              major=U, extrusion=(0, 0, 1)):
        doc = ezdxf.new("R2000", units=units)
        doc.layers.new("ARCS", dxfattribs={"color": 2})
        space = doc.modelspace()
        space.add_line((20, 0), (30, 0))
        space.add_ellipse(center, major_axis=major, ratio=0.5, start_param=start, end_param=end,
                          dxfattribs={"layer": "ARCS", "color": 4, "extrusion": extrusion})
        if full:
            space.add_ellipse((40, 0), major_axis=(2, 0), ratio=0.5)
        doc.saveas(self.source)

    def expect_refusal(self, message, before, **arguments):
        content = self.source.read_bytes()
        report = self.commands.preflight_dxf(self.source, **arguments)
        self.assertFalse(report["ready_to_import"])
        self.assertEqual(report["issues"][0]["type"], "ELLIPSE")
        self.assertIn(message, report["issues"][0]["message"])
        with self.assertRaises(WorkbenchError) as error:
            self.commands.import_dxf(self.source, **arguments, **self.commands.guard())
        self.assertEqual(error.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertEqual(self.commands.get_document(), before)
        self.assertEqual(self.source.read_bytes(), content)

    def test_rotated_arc_error_order_endpoints_and_open_r12(self):
        self.write()
        before = self.commands.get_document()
        self.expect_refusal("不在", before)
        self.expect_refusal("不补椭圆弧", before, ellipse_tolerance_mm=TOL)
        args = dict(ellipse_arc_tolerance_mm=TOL)
        report = self.commands.preflight_dxf(self.source, **args)
        self.assertTrue(report["ready_to_import"])
        self.assertEqual(report["types"], [{"type": "LINE", "count": 1}, {"type": "ELLIPSE", "count": 1}])
        self.assertEqual(report["ellipse_arc_approximation"], {
            "output_type": "POLYLINE", "tolerance_mm": TOL, "count": 1, "vertex_count": 48,
            "examples": [{"modelspace_index": 2, "layer": "ARCS", "vertex_count": 48}],
            "unlisted_count": 0,
        })
        self.assertNotIn("ellipse_approximation", report)
        finer = self.commands.preflight_dxf(self.source, ellipse_arc_tolerance_mm=0.01)
        self.assertGreater(finer["ellipse_arc_approximation"]["vertex_count"], 48)
        source_content = self.source.read_bytes()
        self.assertEqual(self.commands.get_document(), before)
        self.commands.import_dxf(self.source, **args, **self.commands.guard())
        arc = self.commands.document.drawing.entities[1]
        points = [v.xy for v in arc.geometry.vertices]
        self.assertEqual((arc.layer, arc.color, arc.geometry.closed), ("ARCS", 4, False))
        self.assertEqual(len(points), 48)
        self.assertAlmostEqual(dist(points[0], location(START)), 0, places=10)
        self.assertAlmostEqual(dist(points[-1], location(END)), 0, places=10)
        angles = []
        for x, y in points:
            dx, dy = x - C[0], y - C[1]
            angles.append(atan2((dx * V[0] + dy * V[1]) / 42.25,
                                (dx * U[0] + dy * U[1]) / 169) % tau)
        self.assertTrue(all(a < b for a, b in zip(angles, angles[1:])))
        for i in range(701):
            p = location(START + (END - START) * i / 700)
            self.assertLessEqual(min(distance_to_segment(p, a, b) for a, b in zip(points, points[1:])), TOL)
        output = self.root / "arc-r12.dxf"
        self.commands.export_dxf(output, **self.commands.guard())
        exported = ezdxf.readfile(output)
        polyline = exported.modelspace()[1]
        self.assertEqual((exported.dxfversion, polyline.dxftype(), polyline.is_closed,
                          polyline.dxf.layer, polyline.dxf.color), ("AC1009", "POLYLINE", False, "ARCS", 4))
        self.assertEqual([tuple(v.dxf.location) for v in polyline.vertices], [(*p, 0) for p in points])
        self.assertEqual(self.source.read_bytes(), source_content)

    def test_typed_inches_and_independent_arc_and_full_ellipse_options(self):
        self.write(units=1, full=True)
        server = make_server(self.root)
        args = {"path": self.source.name, "ellipse_arc_tolerance_mm": 1.0}
        async def execute():
            def dispatch(ws, name, opts):
                return {"ok": True, "result": self.commands.call_local(name, opts, ws)}
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                partial = (await server.call_tool("preflight_dxf", args)).structured_content["result"]
                self.assertFalse(partial["ready_to_import"])
                self.assertEqual(partial["issues"][0]["modelspace_index"], 3)
                both = args | {"ellipse_tolerance_mm": 1.0}
                report = (await server.call_tool("preflight_dxf", both)).structured_content["result"]
                self.assertTrue(report["ready_to_import"])
                self.assertEqual(report["types"][1], {"type": "ELLIPSE", "count": 2})
                self.assertEqual((report["ellipse_arc_approximation"]["count"],
                                  report["ellipse_approximation"]["count"]), (1, 1))
                self.assertEqual(report["ellipse_arc_approximation"]["vertex_count"], 48)
                self.assertAlmostEqual(report["units"]["scale_to_mm"], 25.4, places=8)
                with self.assertRaises(ToolError):
                    await server.call_tool("preflight_dxf", args | {"ellipse_arc_tolerance_mm": "1"})
                await server.call_tool("import_dxf", both | self.commands.guard())

        asyncio.run(execute())
        _, arc, full = self.commands.document.drawing.entities
        self.assertFalse(arc.geometry.closed)
        self.assertTrue(full.geometry.closed)
        self.assertAlmostEqual(dist(arc.geometry.vertices[0].xy, location(START, 25.4)), 0, places=8)
        self.assertAlmostEqual(dist(arc.geometry.vertices[-1].xy, location(END, 25.4)), 0, places=8)

    def test_invalid_and_nearly_closed_values_are_never_repaired(self):
        self.write(start=0, end=tau - 0.001)
        args = {"ellipse_arc_tolerance_mm": 0.2}
        self.commands.import_dxf(self.source, **args, **self.commands.guard())
        open_arc = self.commands.document.drawing.entities[1].geometry
        self.assertFalse(open_arc.closed)
        self.assertGreater(dist(open_arc.vertices[0].xy, open_arc.vertices[-1].xy), 0.005)
        before = self.commands.get_document()
        for attrs, message in (
            ({"start": 1, "end": 1}, "非绕回"),
            ({"start": 4.5, "end": 0.1}, "非绕回"),
            ({"start": -0.1}, "非绕回"),
            ({"end": 2 * pi + 0.01}, "非绕回"),
            ({"center": (8, -2, 1e-12)}, "非零 Z"),
            ({"major": (12, 5, 1e-12)}, "非零 Z"),
            ({"extrusion": (0, 0, -1)}, "平面法向"),
            ({"start": 0, "end": tau - 1e-14}, "不自动闭合"),
            ({"center": (1e17, 0)}, "舍入"),
        ):
            with self.subTest(attrs=attrs):
                self.write(**attrs)
                self.expect_refusal(message, before, **args)

    def test_limits_include_both_ellipse_kinds_and_tolerance_validation(self):
        self.write(full=True)
        args = {"ellipse_arc_tolerance_mm": TOL, "ellipse_tolerance_mm": TOL}
        report = self.commands.preflight_dxf(self.source, **args)
        full_count = report["ellipse_approximation"]["vertex_count"]
        with patch("engraving.dxf_ellipse.MAX_ELLIPSE_VERTICES", 47):
            self.expect_refusal("超出", self.commands.get_document(), **args)
        with patch("engraving.storage.MAX_FILE_ELLIPSE_VERTICES", 48 + full_count - 1):
            self.expect_refusal("超出", self.commands.get_document(), **args)
        with patch("engraving.storage.MAX_FILE_ELLIPSE_VERTICES", 48 + full_count):
            self.assertTrue(self.commands.preflight_dxf(self.source, **args)["ready_to_import"])
        with self.assertRaises(WorkbenchError) as error:
            self.commands.preflight_dxf(self.source, ellipse_arc_tolerance_mm=float("inf"))
        self.assertEqual(error.exception.code, "INVALID_ARGUMENT")
