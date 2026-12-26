"""Exact quarter-circle profiles through CAD, DXF, CAM preview, and MCP."""
import asyncio
from math import hypot, pi, radians
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from ezdxf.math import bulge_to_arc

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import geometry_from_dict
from engraving.segments import segments_of


SHAPE = {"lower_left_mm": [10, -5], "width_mm": 80, "height_mm": 40, "radius_mm": 6}
CENTERS = [(84, 1), (84, 29), (16, 29), (16, 1)]
VERTICES = [(16, -5), (84, -5), (90, 1), (90, 29), (84, 35), (16, 35), (10, 29), (10, 1)]
LINE_DIRECTIONS = [(1, 0), (0, 1), (-1, 0), (0, -1)]


class RoundedRectangleTests(unittest.TestCase):
    def assert_arcs(self, entity, radius):
        edges = segments_of(geometry_from_dict(entity["type"], entity))
        self.assertTrue(entity["closed"])
        self.assertEqual(len(edges), 8)
        self.assertEqual(sum(e.arc is not None for e in edges), 4)
        for i, edge in enumerate(edges):
            self.assertAlmostEqual(edge.end[0], edges[(i + 1) % 8].start[0])
            self.assertAlmostEqual(edge.end[1], edges[(i + 1) % 8].start[1])
            if edge.arc:
                self.assertAlmostEqual(edge.arc.radius, radius)
                self.assertAlmostEqual(edge.arc.sweep, 90)
        return edges

    def test_exact_geometry_tangency_history_and_r12_readback(self):
        c = Commands()
        before = c.get_document()
        proposed = c.create_rounded_rectangle(**SHAPE, **c.guard(), preview=True)["preview"][0]
        self.assertEqual(c.get_document(), before)
        e = self.assert_arcs(proposed, 6)
        self.assertEqual([piece.start for piece in e], VERTICES)
        for i, arcsegment in enumerate(e[1::2]):
            arc = arcsegment.arc
            for actual, expected in zip(arc.center, CENTERS[i]):
                self.assertAlmostEqual(actual, expected)
            for pt, direction in ((arcsegment.start, LINE_DIRECTIONS[i]),
                                  (arcsegment.end, LINE_DIRECTIONS[(i + 1) % 4])):
                dx, dy = pt[0] - arc.center[0], pt[1] - arc.center[1]
                norm = hypot(dx, dy)
                self.assertAlmostEqual(-dy / norm, direction[0])
                self.assertAlmostEqual(dx / norm, direction[1])
        created = c.create_rounded_rectangle(**SHAPE, **c.guard())
        key = created["entity_id"]
        self.assertEqual(c.undo(**c.guard())["entity_count"], 0)
        self.assertEqual(c.redo(**c.guard())["entity_count"], 1)
        with TemporaryDirectory() as temp:
            project = Path(temp) / "rounded.cad.json"
            target = Path(temp) / "rounded.dxf"
            c.save_project_as(project, **c.guard())
            c.open_project(project, **c.guard())
            result = c.get_entity(c.document.id, key)
            self.assertEqual({k: result[k] for k in proposed}, proposed)
            c.export_dxf(target, **c.guard())
            dxf = ezdxf.readfile(target)
            self.assertEqual(dxf.dxfversion, "AC1009")
            poly, = dxf.modelspace()
            self.assertTrue(poly.is_closed)
            xy = [tuple(v.dxf.location)[:2] for v in poly.vertices]
            self.assertEqual(xy, VERTICES)
            for i, v in enumerate(poly.vertices):
                if i % 2:
                    center, start, end, radius = bulge_to_arc(xy[i], xy[(i + 1) % 8], v.dxf.bulge)
                    self.assertAlmostEqual(radius, 6)
                    self.assertAlmostEqual((end - start) % (2 * pi), radians(90))
                    for actual, expected in zip(center, CENTERS[i // 2]):
                        self.assertAlmostEqual(actual, expected)
                else:
                    self.assertEqual(v.dxf.bulge, 0)

    def test_cam_keeps_arc_radius_and_depths_without_editing(self):
        c = Commands()
        key = c.create_rounded_rectangle(**SHAPE, **c.guard())["entity_id"]
        settings = {"mode": "closed_profile", "tool_diameter_mm": 4, "depth_mm": 2.5,
                    "max_stepdown_mm": 1, "safety_z_mm": 5, "stock_bounds_mm": [-4, -4, 84, 44],
                    "work_origin_mm": SHAPE["lower_left_mm"]}
        before = c.get_document()
        report = c.cam_preview([key], settings, **c.guard())
        self.assertEqual(report["scope"], "offline_preview_only")
        self.assertEqual([row["z_mm"] for row in report["levels"]], [-1, -2, -2.5])
        for level in report["levels"]:
            path, = level["paths"]
            self.assertEqual(path["side"], "outside")
            bounds = path["bounds_mm"]
            for value, target in zip([bounds[k] for k in ("min_x", "min_y", "max_x", "max_y")], [-2, -2, 82, 42]):
                self.assertAlmostEqual(value, target)
            self.assert_arcs(path["centerline"], 8)
            approach, cut, retract = path["motions"]
            self.assertEqual([approach["from_mm"][2], cut["z_mm"], retract["to_mm"][2]], [5, level["z_mm"], 5])
        self.assertEqual(c.get_document(), before)

    def test_rejects_distinct_but_distorted_corner_offsets(self):
        for origin in ([2**54, 0], [0, 2**54]):
            for preview in (True, False):
                c = Commands()
                before = c.get_document()
                with self.assertRaises(WorkbenchError) as exc:
                    c.create_rounded_rectangle(**(SHAPE | {"lower_left_mm": origin}),
                                               preview=preview, **c.guard())
                self.assertEqual(exc.exception.code, "INVALID_ARGUMENT")
                self.assertEqual(c.get_document(), before)

    def test_rejects_rounded_frame_size_even_when_corner_offsets_are_exact(self):
        # At 2**54 the spacing is 4 mm: R8 fits, but 81 or 41 loses 1 mm.
        for origin, dimension in (([2**54, 0], "width_mm"), ([0, 2**54], "height_mm")):
            valid = SHAPE | {"lower_left_mm": origin, "radius_mm": 8}
            c = Commands()
            before = c.get_document()
            c.create_rounded_rectangle(**valid, preview=True, **c.guard())
            invalid = valid | {dimension: valid[dimension] + 1}
            for preview in (True, False):
                with self.subTest(dimension=dimension, preview=preview):
                    with self.assertRaises(WorkbenchError) as exc:
                        c.create_rounded_rectangle(**invalid, preview=preview, **c.guard())
                    self.assertEqual(exc.exception.code, "INVALID_ARGUMENT")
                    self.assertEqual(c.get_document(), before)

    def test_invalid_dimensions_precision_and_stale_document_are_rejected(self):
        c = Commands()
        before = c.get_document()
        for overrides in ({"radius_mm": 0}, {"radius_mm": -1}, {"radius_mm": 20},
                          {"radius_mm": 21}, {"radius_mm": 1e-12}, {"radius_mm": True},
                          {"width_mm": -10}, {"height_mm": float("inf")}, {"lower_left_mm": [1e30, 1e30]}):
            with self.subTest(overrides=overrides), self.assertRaises(WorkbenchError) as exc:
                c.create_rounded_rectangle(**(SHAPE | overrides), **c.guard())
            self.assertEqual(exc.exception.code, "INVALID_ARGUMENT")
        self.assertEqual(c.get_document(), before)
        old = c.guard()
        c.create_line((0, 0), (1, 1), **old)
        with self.assertRaises(WorkbenchError) as exc:
            c.create_rounded_rectangle(**SHAPE, **old, preview=True)
        self.assertEqual(exc.exception.code, "STALE_DOCUMENT")

    def test_desktop_preview_and_commit_share_mcp_geometry(self):
        from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server

        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as temp:
            window = WorkbenchWindow(Path(temp))
            try:
                c = window.commands
                before = c.get_document()

                async def read_preview():
                    with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                               {"ok": True, "result": c.call_local(tool, args, ws)}):
                        result = await make_server(window.workspace).call_tool(
                            "create_rounded_rectangle", SHAPE | c.guard() | {"preview": True})
                        return result.structured_content["result"]["preview"][0]

                expected = asyncio.run(read_preview())
                next(a for a in window.actions() if a.text() == "圆角矩形").trigger()
                dialog = window._operation_form
                values = dict(zip(("左下角 X", "左下角 Y", "宽度", "高度", "圆角半径"), (10, -5, 80, 40, 6)))
                for field in dialog.findChildren(QLineEdit):
                    field.setText(str(values[field.accessibleName().removesuffix(" (mm)")]))
                buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
                with patch.object(window.canvas, "set_preview", wraps=window.canvas.set_preview) as preview:
                    buttons["预览"].click()
                    self.assertEqual(preview.call_args.args[0], [geometry_from_dict(expected["type"], expected)])
                self.assertEqual(c.get_document(), before)
                buttons["确定"].click()
                self.assertEqual(c.get_document()["entity_count"], 1)
                kind = c.document.drawing.entities[0].geometry
                self.assertEqual(kind, geometry_from_dict(expected["type"], expected))
            finally:
                window.hide()
                window.deleteLater()
                app.processEvents()
