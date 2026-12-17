"""Opt-in cubic DXF interoperability without native spline or machine output."""
import asyncio
from math import hypot, inf, nan
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Polyline
from engraving.mcp_bridge import make_server

CONTROLS = ((1.0, -0.5), (-1.0, 3.0), (5.0, 2.0), (4.0, -0.5))
KNOTS = (2,) * 4 + (5,) * 4


def cubic_at(controls, t, scale):
    u = 1 - t
    weights = (u**3, 3 * u**2 * t, 3 * u * t**2, t**3)
    return tuple(scale * sum(w * p[axis] for w, p in zip(weights, controls)) for axis in (0, 1))


def distance_to_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx**2 + dy**2)))
    return hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


class DxfSplineTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "curves.dxf"
        self.c = Commands()

    def drawing(self, controls=CONTROLS, *, units=1, knots=KNOTS):
        d = ezdxf.new("R2000", units=units)
        d.layers.new("CURVES")
        model = d.modelspace()
        model.add_line((0, 0), (1, 0))
        spline = model.add_open_spline(controls, knots=knots, dxfattribs={"layer": "CURVES", "color": 3})
        return d, spline

    def test_default_unchanged_and_opt_in_preserves_inches_endpoints_and_r12(self):
        d, _ = self.drawing()
        d.saveas(self.path)
        original = self.path.read_bytes()
        before = self.c.get_document()
        default = self.c.preflight_dxf(self.path)
        self.assertFalse(default["ready_to_import"])
        self.assertNotIn("spline_approximation", default)
        self.assertEqual(default["issues"][0]["reason"], "UNSUPPORTED_TYPE")
        with self.assertRaises(WorkbenchError) as exc:
            self.c.import_dxf(self.path, **self.c.guard())
        self.assertEqual(exc.exception.code, "UNSUPPORTED_GEOMETRY")
        predicted = self.c.preflight_dxf(self.path, spline_tolerance_mm=0.08)
        self.assertTrue(predicted["ready_to_import"])
        self.assertEqual(predicted["accepted_count"], 2)
        self.assertEqual(self.c.get_document(), before)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [self.path])

        result = self.c.import_dxf(self.path, spline_tolerance_mm=0.08, **self.c.guard())
        self.assertEqual(result["entity_counts"], {"LINE": 1, "POLYLINE": 1})
        item = self.c.document.drawing.entities[1]
        self.assertEqual((item.layer, item.color), ("CURVES", 3))
        self.assertIsInstance(item.geometry, Polyline)
        self.assertFalse(item.geometry.closed)
        self.assertTrue(all(v.bulge == 0 for v in item.geometry.vertices))
        points = [(v.x, v.y) for v in item.geometry.vertices]
        for actual, expected in zip((*points[0], *points[-1]), (25.4, -12.7, 101.6, -12.7)):
            self.assertAlmostEqual(actual, expected, places=8)
        self.assertEqual(predicted["spline_approximation"], {
            "output_type": "POLYLINE", "tolerance_mm": 0.08, "count": 1, "vertex_count": len(points),
            "examples": [{"modelspace_index": 2, "layer": "CURVES", "vertex_count": len(points)}],
            "unlisted_count": 0,
        })
        for i in range(513):
            p = cubic_at(CONTROLS, i / 512, 25.4)
            self.assertLessEqual(min(distance_to_segment(p, a, b) for a, b in zip(points, points[1:])), 0.08)
        looser = self.c.preflight_dxf(self.path, spline_tolerance_mm=0.8)
        self.assertLess(looser["spline_approximation"]["vertex_count"], len(points))

        target = self.root / "flattened.dxf"
        self.c.export_dxf(target, **self.c.guard())
        r12 = ezdxf.readfile(target)
        self.assertEqual(r12.dxfversion, "AC1009")
        line, poly = r12.modelspace()
        self.assertEqual(line.dxftype(), "LINE")
        self.assertFalse(poly.is_closed)
        self.assertEqual((poly.dxftype(), poly.dxf.layer, poly.dxf.color), ("POLYLINE", "CURVES", 3))
        self.assertEqual([tuple(v.dxf.location) for v in poly.vertices], [(x, y, 0) for x, y in points])

    def test_finite_chord_does_not_flatten_a_collinear_overshoot_to_the_endpoint_chord(self):
        controls = ((0, 0), (-6, 0), (10, 0), (1, 0))
        d, _ = self.drawing(controls, units=4)
        d.saveas(self.path)
        self.c.import_dxf(self.path, spline_tolerance_mm=0.02, **self.c.guard())
        xs = [v.x for v in self.c.document.drawing.entities[1].geometry.vertices]
        self.assertLess(min(xs), -1)
        self.assertGreater(max(xs), 3)

    def test_incompatible_splines_refuse_entire_mixed_file_without_changes(self):
        from engraving.document import Document
        self.c.create_line((0, 0), (3, 1), **self.c.guard())
        # Supply a clean existing drawing so the failure is from the new file.
        self.c.document = Document(self.c.document.drawing)
        before = self.c.get_document()
        for case in ("nonzero_z", "closed", "periodic", "weights", "knots", "missing_controls", "fits"):
            with self.subTest(case=case):
                controls = ((1, -0.5, 1e-10), *CONTROLS[1:]) if case == "nonzero_z" else CONTROLS
                d, bad = self.drawing(controls, units=4)
                d.modelspace().add_open_spline(CONTROLS, knots=KNOTS)
                if case == "closed":
                    bad.dxf.flags = 1
                elif case == "periodic":
                    bad.dxf.flags = 2
                elif case == "weights":
                    bad.weights = (1, 2, 1, 1)
                elif case == "knots":
                    bad.knots = (2, 2, 2, 3, 4, 5, 5, 5)
                elif case == "missing_controls":
                    bad.control_points = CONTROLS[:3]
                elif case == "fits":
                    bad.fit_points = CONTROLS
                d.saveas(self.path)
                original = self.path.read_bytes()
                predicted = self.c.preflight_dxf(self.path, spline_tolerance_mm=0.08)
                self.assertEqual((predicted["accepted_count"], predicted["rejected_count"]), (2, 1))
                self.assertEqual(predicted["issues"][0]["modelspace_index"], 2)
                self.assertEqual(predicted["issues"][0]["reason"], "NOT_IMPORTABLE")
                self.assertFalse(predicted["ready_to_import"])
                with self.assertRaises(WorkbenchError) as exc:
                    self.c.import_dxf(self.path, spline_tolerance_mm=0.08, **self.c.guard())
                self.assertEqual(exc.exception.code, "UNSUPPORTED_GEOMETRY")
                self.assertEqual(self.c.get_document(), before)
                self.assertEqual(original, self.path.read_bytes())

    def test_tolerance_and_vertex_limits_match_preflight_and_import(self):
        d, _ = self.drawing(units=4)
        d.modelspace().add_open_spline(CONTROLS, knots=KNOTS)
        d.saveas(self.path)
        for tolerance in (0, -0.1, inf, nan, "0.1", True):
            with self.subTest(tolerance=tolerance), self.assertRaises(WorkbenchError) as exc:
                self.c.preflight_dxf(self.path, spline_tolerance_mm=tolerance)
            self.assertEqual(exc.exception.code, "INVALID_ARGUMENT")
        for scope in ("engraving.dxf_spline.MAX_SPLINE_VERTICES", "engraving.storage.MAX_FILE_SPLINE_VERTICES"):
            with self.subTest(scope=scope), patch(scope, 4):
                report = self.c.preflight_dxf(self.path, spline_tolerance_mm=0.01)
                self.assertEqual(report["rejected_count"], 2)
                self.assertIn("顶点数超过", report["issues"][0]["message"])
                with self.assertRaises(WorkbenchError) as exc:
                    self.c.import_dxf(self.path, spline_tolerance_mm=0.01, **self.c.guard())
                self.assertEqual(exc.exception.code, "UNSUPPORTED_GEOMETRY")
        count = self.c.preflight_dxf(self.path, spline_tolerance_mm=0.08)["spline_approximation"]["examples"][0]["vertex_count"]
        with patch("engraving.storage.MAX_FILE_SPLINE_VERTICES", count):
            capped = self.c.preflight_dxf(self.path, spline_tolerance_mm=0.08)
            self.assertEqual((capped["accepted_count"], capped["rejected_count"]), (2, 1))
            self.assertEqual(capped["spline_approximation"]["vertex_count"], count)
        imprecise = self.c.preflight_dxf(self.path, spline_tolerance_mm=1e-15)
        self.assertEqual(imprecise["rejected_count"], 2)
        self.assertIn("坐标精度", imprecise["issues"][0]["message"])

    def test_typed_mcp_validates_opt_in_and_runs_same_import_path(self):
        d, _ = self.drawing(units=0)
        d.saveas(self.path)

        async def run():
            from mcp.server.mcpserver.exceptions import ToolError
            server = make_server(self.root)
            arguments = {"path": self.path.name, "spline_tolerance_mm": 0.1}
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                       {"ok": True, "result": self.c.call_local(tool, args, ws)}) as dispatch:
                for bad in (True, "0.1", 0):
                    with self.assertRaises(ToolError):
                        await server.call_tool("preflight_dxf", {**arguments, "spline_tolerance_mm": bad})
                    with self.assertRaises(ToolError):
                        await server.call_tool("import_dxf",
                                               {**arguments, **self.c.guard(), "spline_tolerance_mm": bad})
                dispatch.assert_not_called()
                pending = (await server.call_tool("preflight_dxf", arguments)).structured_content["result"]
                self.assertEqual(pending["unchecked_count"], 2)
                self.assertEqual(pending["spline_approximation"]["count"], 0)
                arguments["source_unit"] = "mm"
                report = (await server.call_tool("preflight_dxf", arguments)).structured_content["result"]
                self.assertTrue(report["ready_to_import"])
                self.assertEqual(self.c.get_document()["entity_count"], 0)
                imported = await server.call_tool("import_dxf", {**arguments, **self.c.guard()})
                self.assertEqual(imported.structured_content["result"]["entity_count"], 2)

        asyncio.run(run())
