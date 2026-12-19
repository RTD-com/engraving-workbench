"""Exercise opt-in DXF similarity transforms through commands, MCP and R12."""

import asyncio
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server


TRANSLATE = {"flatten_translated_blocks": True}
ROTATE = TRANSLATE | {"allow_quarter_turn_blocks": True}
SCALE = TRANSLATE | {"allow_uniform_scale_blocks": True}
BOTH = ROTATE | SCALE


def fixture(path, specs, *, units=4, block_units=None):
    drawing = ezdxf.new("R2007", units=units)
    drawing.layers.new("PANEL", dxfattribs={"color": 2})
    drawing.layers.new("DETAILS", dxfattribs={"color": 6})
    block = drawing.blocks.new("PART", base_point=(2, 3))
    block.block_record.dxf.units = units if block_units is None else block_units
    block.add_line((2, 3), (5, 7))
    block.add_circle((3, 4), 0.5, dxfattribs={"layer": "DETAILS", "color": 0})
    block.add_arc((6, 8), 1, 350, 20, dxfattribs={"color": 4})
    block.add_lwpolyline([(2, 4, -0.2), (3, 4, 0.4), (2, 5, 0)],
                         format="xyb", close=True, dxfattribs={"layer": "DETAILS"})
    for point, factors, rotation in specs:
        item = drawing.modelspace().add_blockref("PART", point, dxfattribs={
            "layer": "PANEL", "color": 3, "rotation": rotation,
        })
        for axis, value in zip(("xscale", "yscale", "zscale"), factors, strict=True):
            # Keep invalid on-disk values for refusal tests, without ezdxf setter repair.
            item.dxf.unprotected_set(axis, value)
    drawing.saveas(path)


class DxfUniformScaleBlockTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "similarity.dxf"
        self.commands = Commands()

    def test_scale_up_and_down_with_turn_keeps_geometry_and_colors_in_r12(self):
        fixture(self.source, [((10, 20), (2, 2, 1), 0), ((-10, -20), (0.5, 0.5, 0.5), 90)])
        c = self.commands
        source = self.source.read_bytes()
        prior = c.get_document()
        report = c.preflight_dxf(self.source, **BOTH)
        self.assertTrue(report["ready_to_import"])
        self.assertEqual((report["modelspace_count"], report["accepted_count"], report["output_entity_count"]), (2, 2, 8))
        rows = report["translated_blocks"]["examples"]
        self.assertEqual([(r["insert_mm"], r["scale_factor"], r["rotation_deg"]) for r in rows],
                         [([10, 20], 2, 0), ([-10, -20], 0.5, 90)])
        self.assertEqual(c.get_document(), prior)
        self.assertEqual(set(self.root.iterdir()), {self.source})
        c.import_dxf(self.source, **BOTH, **c.guard())
        target = self.root / "flattened.dxf"
        c.export_dxf(target, **c.guard())
        external = ezdxf.readfile(target)
        self.assertEqual(external.dxfversion, "AC1009")
        entities = list(external.modelspace())
        self.assertEqual([e.dxftype() for e in entities], ["LINE", "CIRCLE", "ARC", "POLYLINE"] * 2)
        expected = (
            ((10, 20), (16, 28), (12, 22), 1, (18, 30), 2, (350, 20), ((10, 22), (12, 22), (10, 24))),
            ((-10, -20), (-12, -18.5), (-10.5, -19.5), 0.25, (-12.5, -18), 0.5, (80, 110),
             ((-10.5, -20), (-10.5, -19.5), (-11, -20))),
        )
        for i, (start, end, circle, r, arc, ar, angles, vertices) in enumerate(expected):
            with self.subTest(i=i):
                line, circ, curve, poly = entities[4 * i:4 * i + 4]
                self.assertEqual((tuple(line.dxf.start), tuple(line.dxf.end), line.dxf.layer),
                                 ((*start, 0), (*end, 0), "PANEL"))
                self.assertEqual((tuple(circ.dxf.center), circ.dxf.radius, circ.dxf.layer, circ.dxf.color),
                                 ((*circle, 0), r, "DETAILS", 3))
                self.assertEqual((tuple(curve.dxf.center), curve.dxf.radius, curve.dxf.layer, curve.dxf.color),
                                 ((*arc, 0), ar, "PANEL", 4))
                self.assertEqual((curve.dxf.start_angle, curve.dxf.end_angle), angles)
                self.assertEqual((curve.dxf.end_angle - curve.dxf.start_angle) % 360, 30)
                self.assertTrue(poly.is_closed)
                self.assertEqual((poly.dxf.layer, poly.dxf.color), ("DETAILS", 256))
                self.assertEqual([(tuple(v.dxf.location), v.dxf.bulge) for v in poly.vertices],
                                 [((*xy, 0), bulge) for xy, bulge in zip(vertices, (-0.2, 0.4, 0), strict=True)])
        self.assertEqual(self.source.read_bytes(), source)

    def test_report_backcompat_and_both_switches_are_independent(self):
        c = self.commands
        fixture(self.source, [((10, 20), (1, 1, 1), 0)])
        plain = c.preflight_dxf(self.source, **ROTATE)
        self.assertNotIn("scale_factor", plain["translated_blocks"]["examples"][0])
        scaled = c.preflight_dxf(self.source, **SCALE)
        self.assertEqual(scaled["translated_blocks"]["examples"][0]["scale_factor"], 1)
        self.assertNotIn("rotation_deg", scaled["translated_blocks"]["examples"][0])

        fixture(self.source, [((10, 20), (2, 2, 1), 90)])
        for flags, match in ((ROTATE, "缩放"), (SCALE, "旋转"), ({}, "UNSUPPORTED_TYPE")):
            with self.subTest(flags=flags):
                rejected = c.preflight_dxf(self.source, **flags)
                self.assertFalse(rejected["ready_to_import"])
                issue, = rejected["issues"]
                self.assertTrue(match == issue["reason"] or match in issue["message"], issue)
        self.assertTrue(c.preflight_dxf(self.source, **BOTH)["ready_to_import"])
        for invalid in ({"allow_uniform_scale_blocks": True}, TRANSLATE | {"allow_uniform_scale_blocks": 1}):
            with self.subTest(invalid=invalid):
                with self.assertRaises(WorkbenchError) as exc:
                    c.preflight_dxf(self.source, **invalid)
                self.assertEqual(exc.exception.code, "INVALID_ARGUMENT")

    def test_typed_mcp_inch_units_and_large_base_are_applied_last(self):
        drawing = ezdxf.new("R2007", units=1)
        block = drawing.blocks.new("LARGE_BASE", base_point=(1e16, -1e16))
        block.block_record.dxf.units = 1
        block.add_line((1e16, -1e16), (1e16 + 4, -1e16 + 2))
        block.add_circle((1e16 + 2, -1e16), 0.5)
        drawing.modelspace().add_blockref("LARGE_BASE", (1, 2), dxfattribs={
            "xscale": 0.5, "yscale": 0.5, "rotation": 90,
        })
        drawing.saveas(self.source)
        c = self.commands
        server = make_server(self.root)

        async def exercise():
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                       {"ok": True, "result": c.call_local(tool, args, ws)}):
                args = {"path": self.source.name} | BOTH
                result = (await server.call_tool("preflight_dxf", args)).structured_content["result"]
                self.assertTrue(result["ready_to_import"])
                self.assertAlmostEqual(result["units"]["scale_to_mm"], 25.4, places=8)
                self.assertEqual(result["translated_blocks"]["examples"][0]["scale_factor"], 0.5)
                for tool, extra in (("preflight_dxf", {}), ("import_dxf", c.guard())):
                    with self.assertRaises(ToolError):
                        await server.call_tool(tool, args | extra | {"allow_uniform_scale_blocks": "true"})
                await server.call_tool("import_dxf", args | c.guard())
        asyncio.run(exercise())
        line, circle = [e.geometry for e in c.document.drawing.entities]
        for actual, expected in zip((*line.start, *line.end, *circle.center, circle.radius),
                                    (25.4, 50.8, 0, 101.6, 25.4, 76.2, 6.35), strict=True):
            self.assertAlmostEqual(actual, expected, places=8)

    def assert_rejected(self, match, prior, previous_file):
        data = self.source.read_bytes()
        c = self.commands
        report = c.preflight_dxf(self.source, **BOTH)
        self.assertFalse(report["ready_to_import"])
        self.assertIn(match, report["issues"][0]["message"])
        self.assertEqual(report["issues"][0]["type"], "INSERT")
        with self.assertRaises(WorkbenchError) as exc:
            c.import_dxf(self.source, **BOTH, **c.guard())
        self.assertEqual(exc.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertEqual(c.get_document(), prior)
        self.assertEqual(self.source.read_bytes(), data)
        self.assertEqual(previous_file[0].read_bytes(), previous_file[1])
        self.assertEqual(set(self.root.iterdir()), {self.source, previous_file[0]})

    def test_invalid_raw_scale_and_unit_conflict_never_replace_current_project(self):
        c = self.commands
        c.create_line((0, 0), (2, 3), **c.guard())
        target = self.root / "prior.cad.json"
        c.save_project_as(target, **c.guard())
        before = c.get_document()
        previous = (target, target.read_bytes())
        for factors, match in (((2, math.nextafter(2, 3), 1), "严格等比"),
                               ((2, 1, 1), "严格等比"), ((2, 2, 3), "Z 比例"),
                               ((-2, 2, 1), "镜像"), ((-2, -2, 1), "负缩放"),
                               ((2, 2, -1), "负缩放"), ((0, 0, 1), "零缩放"),
                               ((2, 2, 0), "零缩放"), ((math.inf, math.inf, 1), "有限值")):
            with self.subTest(factors=factors):
                fixture(self.source, [((0, 0), (1, 1, 1), 0), ((10, 20), factors, 90)])
                self.assert_rejected(match, before, previous)
        fixture(self.source, [((10, 20), (2, 2, 1), 0)], block_units=1)
        self.assert_rejected("单位", before, previous)

    def test_unrepresentable_scaled_geometry_never_leaves_partial_entities(self):
        c = self.commands
        target = self.root / "prior.cad.json"
        c.save_project_as(target, **c.guard())
        before = c.get_document()
        previous = (target, target.read_bytes())
        for kind in ("LINE", "CIRCLE", "ARC", "LWPOLYLINE"):
            with self.subTest(kind=kind):
                drawing = ezdxf.new("R2007", units=4)
                b = drawing.blocks.new("TINY")
                if kind == "LINE":
                    b.add_line((0, 0), (3, 4))
                elif kind == "CIRCLE":
                    b.add_circle((0, 0), 1)
                elif kind == "ARC":
                    b.add_arc((0, 0), 1, 350, 20)
                else:
                    b.add_lwpolyline([(0, 0), (3, 4), (4, 0)], close=True)
                model = drawing.modelspace()
                model.add_line((0, 0), (1, 1))
                model.add_blockref("TINY", (1e16, -1e16), dxfattribs={"xscale": 0.01, "yscale": 0.01})
                drawing.saveas(self.source)
                self.assert_rejected("几何退化", before, previous)
