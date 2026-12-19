"""Read complete ellipses via the typed tool and independently check the output."""
import asyncio
from math import cos, nan, nextafter, sin, tau
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server
from test_dxf_spline import CONTROLS, KNOTS, distance_to_segment


class DxfEllipseTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "ellipse.dxf"
        self.c = Commands()

    def write(self, *, units=4, center=(8, -2, 0), major=(12, 5, 0), ratio=0.5,
              start=0, end=tau, extrusion=(0, 0, 1), count=1, spline=False):
        drawing = ezdxf.new("R2000", units=units)
        drawing.layers.new("OUTLINE", dxfattribs={"color": 2})
        model = drawing.modelspace()
        model.add_line((20, 0), (30, 0))
        for _ in range(count):
            model.add_ellipse(center, major_axis=major, ratio=ratio, start_param=start, end_param=end,
                              dxfattribs={"extrusion": extrusion, "layer": "OUTLINE", "color": 4})
        if spline:
            model.add_open_spline(CONTROLS, knots=KNOTS)
        drawing.saveas(self.path)

    def replace_tag(self, code, value=None):
        # Mutate the stored tag, since ezdxf may normalize invalid values when writing.
        tags = self.path.read_text(encoding="utf-8").splitlines()
        start = tags.index("AcDbEllipse") + 1
        idx = next(i for i in range(start, len(tags), 2) if int(tags[i]) == code)
        if value is None:
            del tags[idx:idx + 2]
        else:
            tags[idx + 1] = str(value)
        self.path.write_text("\n".join(tags) + "\n", encoding="utf-8")

    def test_rotated_full_ellipse_keeps_axes_color_and_r12_closure(self):
        self.write()
        before = self.c.get_document()
        raw = self.path.read_bytes()
        default = self.c.preflight_dxf(self.path)
        self.assertNotIn("ellipse_approximation", default)
        self.assertEqual(default["issues"][0]["reason"], "UNSUPPORTED_TYPE")
        tol = 0.04
        report = self.c.preflight_dxf(self.path, ellipse_tolerance_mm=tol)
        approx = report["ellipse_approximation"]
        self.assertEqual(self.c.get_document(), before)
        self.assertTrue(report["ready_to_import"])
        self.assertEqual((report["accepted_count"], approx["count"], approx["vertex_count"]), (2, 1, 84))
        self.assertNotIn("spline_approximation", report)
        self.assertEqual(approx["examples"], [{"modelspace_index": 2, "layer": "OUTLINE", "vertex_count": 84}])
        tighter = self.c.preflight_dxf(self.path, ellipse_tolerance_mm=0.02)
        self.assertGreater(tighter["ellipse_approximation"]["vertex_count"], approx["vertex_count"])
        self.c.import_dxf(self.path, ellipse_tolerance_mm=tol, **self.c.guard())
        entity = self.c.document.drawing.entities[1]
        points = [v.xy for v in entity.geometry.vertices]
        self.assertTrue(entity.geometry.closed)
        self.assertTrue(all(v.bulge == 0 for v in entity.geometry.vertices))
        self.assertEqual(len(points), len(set(points)))
        self.assertEqual(points[::21], [(20, 3), (5.5, 4), (-4, -7), (10.5, -8)])
        self.assertEqual((entity.layer, entity.color), ("OUTLINE", 4))

        segments = list(zip(points, points[1:] + points[:1]))
        for i in range(721):
            a = tau * i / 720
            pt = (8 + 12 * cos(a) - 2.5 * sin(a), -2 + 5 * cos(a) + 6 * sin(a))
            self.assertLessEqual(min(distance_to_segment(pt, p, q) for p, q in segments), tol)

        out = self.root / "polygon.dxf"
        self.c.export_dxf(out, **self.c.guard())
        independent = ezdxf.readfile(out)
        line, ring = independent.modelspace()
        self.assertEqual((independent.dxfversion, line.dxftype(), ring.dxftype()), ("AC1009", "LINE", "POLYLINE"))
        self.assertTrue(ring.is_closed)
        self.assertEqual((ring.dxf.layer, ring.dxf.color), ("OUTLINE", 4))
        self.assertEqual([tuple(v.dxf.location) for v in ring.vertices], [(*v, 0) for v in points])
        self.assertEqual(self.path.read_bytes(), raw)

    def test_inches_use_mm_tolerance_and_spline_has_its_own_switch(self):
        self.write(units=1, center=(1, -2), major=(0.5, -0.25), ratio=0.5, spline=True)
        server = make_server(self.root)
        args = {"path": self.path.name, "ellipse_tolerance_mm": 0.05, "spline_tolerance_mm": 0.08}

        async def execute():
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, opts:
                       {"ok": True, "result": self.c.call_local(name, opts, ws)}):
                for omitted, expected in (("ellipse_tolerance_mm", "ELLIPSE"), ("spline_tolerance_mm", "SPLINE")):
                    preview = (await server.call_tool("preflight_dxf", {k: v for k, v in args.items() if k != omitted})
                               ).structured_content["result"]
                    self.assertFalse(preview["ready_to_import"])
                    self.assertEqual(preview["issues"][0]["type"], expected)
                preview = (await server.call_tool("preflight_dxf", args)).structured_content["result"]
                self.assertAlmostEqual(preview["units"]["scale_to_mm"], 25.4, places=8)
                self.assertEqual((preview["ellipse_approximation"]["count"], preview["spline_approximation"]["count"],
                                  preview["accepted_count"]), (1, 1, 3))
                self.assertEqual(preview["ellipse_approximation"]["vertex_count"], 80)
                invalid = args | {"ellipse_tolerance_mm": "0.05"}
                with self.assertRaises(ToolError):
                    await server.call_tool("preflight_dxf", invalid)
                await server.call_tool("import_dxf", args | self.c.guard())

        asyncio.run(execute())
        ring = self.c.document.drawing.entities[1].geometry
        self.assertTrue(ring.closed)
        self.assertAlmostEqual(ring.vertices[0].x, 38.1, places=8)
        self.assertAlmostEqual(ring.vertices[0].y, -57.15, places=8)
        self.assertFalse(self.c.document.drawing.entities[2].geometry.closed)

    def test_invalid_entities_reject_entire_source_and_keep_old_drawing(self):
        self.write()
        self.c.import_dxf(self.path, ellipse_tolerance_mm=0.04, **self.c.guard())
        before = self.c.get_document()
        variants = (
            ({"end": tau / 2}, None, "不补椭圆弧"),
            ({"end": nextafter(tau, 0)}, None, "不补椭圆弧"),
            ({"start": tau, "end": 2 * tau}, None, "不补椭圆弧"),
            ({"center": (8, -2, 1e-12)}, None, "非零 Z"),
            ({"major": (12, 5, 1e-12)}, None, "非零 Z"),
            ({"extrusion": (0, 0, -1)}, None, "平面法向"),
            ({}, (40, -0.5), "轴比"),
            ({}, (40, 0), "轴比"),
            ({}, (40, 1.0000001), "轴比"),
            ({}, (40, nan), "有限"),
            ({}, (42, None), "缺少"),
            ({"major": (3e-9, 4e-9)}, None, "退化"),
            ({"center": (1e18, 0)}, None, "舍入"),
        )
        for opts, tag, message in variants:
            with self.subTest(opts=opts, tag=tag):
                self.write(**opts)
                if tag is not None:
                    self.replace_tag(*tag)
                raw = self.path.read_bytes()
                report = self.c.preflight_dxf(self.path, ellipse_tolerance_mm=0.04)
                self.assertFalse(report["ready_to_import"])
                self.assertEqual((report["accepted_count"], report["rejected_count"]), (1, 1))
                self.assertIn(message, report["issues"][0]["message"])
                with self.assertRaises(WorkbenchError) as exc:
                    self.c.import_dxf(self.path, ellipse_tolerance_mm=0.04, **self.c.guard())
                self.assertEqual(exc.exception.code, "UNSUPPORTED_GEOMETRY")
                self.assertEqual(self.c.get_document(), before)
                self.assertEqual(self.path.read_bytes(), raw)

    def test_per_entity_and_file_budgets_and_unit_guard(self):
        self.write(units=0, count=2, ratio=1)
        args = {"ellipse_tolerance_mm": 0.04}
        preview = self.c.preflight_dxf(self.path, **args)
        self.assertTrue(preview["units"]["needs_source_unit"])
        self.assertEqual(preview["unchecked_count"], 3)
        args["source_unit"] = "mm"
        with patch("engraving.dxf_ellipse.MAX_ELLIPSE_VERTICES", 83):
            preview = self.c.preflight_dxf(self.path, **args)
            self.assertEqual((preview["accepted_count"], preview["rejected_count"]), (1, 2))
        with patch("engraving.storage.MAX_FILE_ELLIPSE_VERTICES", 167):
            preview = self.c.preflight_dxf(self.path, **args)
            self.assertEqual((preview["accepted_count"], preview["rejected_count"]), (2, 1))
            self.assertEqual(preview["ellipse_approximation"]["vertex_count"], 84)
            with self.assertRaises(WorkbenchError):
                self.c.import_dxf(self.path, **args, **self.c.guard())
        with patch("engraving.storage.MAX_FILE_ELLIPSE_VERTICES", 168):
            self.assertTrue(self.c.preflight_dxf(self.path, **args)["ready_to_import"])

    def test_tolerance_must_be_positive_and_finite(self):
        self.write()
        for value in (0, -1, float("inf"), nan, True, "0.04"):
            with self.subTest(value=value), self.assertRaises(WorkbenchError) as exc:
                self.c.preflight_dxf(self.path, ellipse_tolerance_mm=value)
            self.assertEqual(exc.exception.code, "INVALID_ARGUMENT")
