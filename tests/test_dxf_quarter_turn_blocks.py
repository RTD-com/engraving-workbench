"""Rigid DXF block placement, with explicit flags and independent R12 readback."""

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
# Coordinates use block base (2,3) and insert (10,20), not the world origin.
EXPECTED = (
    (0, (13, 24), (11, 21), (14, 25), (350, 20), ((10, 21), (11, 21), (10, 22))),
    (90, (6, 23), (9, 21), (5, 24), (80, 110), ((9, 20), (9, 21), (8, 20))),
    (180, (7, 16), (9, 19), (6, 15), (170, 200), ((10, 19), (9, 19), (10, 18))),
    (270, (14, 17), (11, 19), (15, 16), (260, 290), ((11, 20), (11, 19), (12, 20))),
)


def write_turns(path, angles=(0, 90, 180, 270), *, units=4, extras=None, arc=(350, 20), second_arc=False):
    doc = ezdxf.new("R2007", units=units)
    for name, color in (("PART", 2), ("CUT", 6)):
        doc.layers.new(name, dxfattribs={"color": color})
    block = doc.blocks.new("DETAIL", base_point=(2, 3))
    block.block_record.dxf.units = units
    block.add_line((2, 3), (5, 7), dxfattribs={"color": 256})
    block.add_circle((3, 4), 0.5, dxfattribs={"layer": "CUT", "color": 0})
    block.add_arc((6, 8), 1, *arc, dxfattribs={"color": 4})
    block.add_lwpolyline([(2, 4, -0.2), (3, 4, 0.4), (2, 5, 0)],
                         format="xyb", close=True, dxfattribs={"layer": "CUT"})
    if second_arc:
        block.add_arc((2, 3), 0.75, 260, 290)
    doc.modelspace().add_line((100, 1), (101, 1))
    for i, angle in enumerate(angles):
        attrs = {"layer": "PART", "color": 3, "rotation": angle}
        if i + 1 == len(angles):
            attrs.update(extras or {})
        doc.modelspace().add_blockref("DETAIL", attrs.pop("insert", (10, 20)), dxfattribs=attrs)
    doc.saveas(path)


FAR_COORDINATE = 2**54 + 4096  # A binary64 coordinate here resolves 4 mm increments.


def write_precision_block(path, kind, insertion, rotation=0, scale=1):
    drawing = ezdxf.new("R2007", units=4)
    block = drawing.blocks.new("PRECISION_DETAIL", base_point=(16, 24))
    if kind == "line":
        block.add_line((16, 24), (17, 24))
    elif kind == "polyline":
        block.add_lwpolyline([(16, 24), (17, 24), (16, 28)], close=True)
    elif kind == "bulge":
        block.add_lwpolyline([(16, 24, 1), (20, 24, 0)], format="xyb")
    elif kind == "circle":
        block.add_circle((16, 24), .75)
    else:
        block.add_arc((16, 24), .75, 10, 100)
    model = drawing.modelspace()
    model.add_line((0, 0), (3, 4))
    model.add_blockref(block.name, insertion,
                       dxfattribs={"rotation": rotation, "xscale": scale, "yscale": scale})
    drawing.saveas(path)


class DxfQuarterTurnBlockTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "quarter-turns.dxf"
        self.commands = Commands()

    def test_exact_turns_keep_layer_color_bulge_and_ccw_sweep_in_r12(self):
        write_turns(self.path, second_arc=True)
        original = self.path.read_bytes()
        before = self.commands.get_document()
        report = self.commands.preflight_dxf(self.path, **ROTATE)
        self.assertTrue(report["ready_to_import"])
        self.assertEqual((report["modelspace_count"], report["accepted_count"], report["output_entity_count"]),
                         (5, 5, 21))
        blocks = report["translated_blocks"]
        self.assertEqual((blocks["count"], blocks["entity_count"]), (4, 20))
        self.assertEqual([x["rotation_deg"] for x in blocks["examples"]], [0, 90, 180, 270])
        self.assertEqual([x["insert_mm"] for x in blocks["examples"]], [[10, 20]] * 4)
        self.assertEqual(self.commands.get_document(), before)
        self.assertEqual(set(self.root.iterdir()), {self.path})

        self.commands.import_dxf(self.path, **ROTATE, **self.commands.guard())
        dest = self.root / "flattened.dxf"
        self.commands.export_dxf(dest, **self.commands.guard())
        r12 = ezdxf.readfile(dest)
        self.assertEqual(r12.dxfversion, "AC1009")
        first, *rows = r12.modelspace()
        self.assertEqual(tuple(first.dxf.start), (100, 1, 0))
        self.assertEqual([r.dxftype() for r in rows], ["LINE", "CIRCLE", "ARC", "POLYLINE", "ARC"] * 4)
        for index, (angle, end, center, arc_center, angles, vertices) in enumerate(EXPECTED):
            with self.subTest(angle=angle):
                line, circle, arc, poly, crossing = rows[index * 5: (index + 1) * 5]
                self.assertEqual((tuple(line.dxf.start), tuple(line.dxf.end), line.dxf.layer),
                                 ((10, 20, 0), (*end, 0), "PART"))
                self.assertEqual((tuple(circle.dxf.center), circle.dxf.radius, circle.dxf.layer, circle.dxf.color),
                                 ((*center, 0), 0.5, "CUT", 3))
                self.assertEqual((tuple(arc.dxf.center), arc.dxf.radius, arc.dxf.start_angle,
                                  arc.dxf.end_angle, arc.dxf.layer, arc.dxf.color),
                                 ((*arc_center, 0), 1, *angles, "PART", 4))
                self.assertAlmostEqual((arc.dxf.end_angle - arc.dxf.start_angle) % 360, 30)
                midpoint = tuple(arc.vertices([angles[0] + 15]))[0]
                self.assertAlmostEqual(midpoint.x, arc_center[0] + math.cos(math.radians(angles[0] + 15)))
                self.assertAlmostEqual(midpoint.y, arc_center[1] + math.sin(math.radians(angles[0] + 15)))
                self.assertTrue(poly.is_closed)
                self.assertEqual((poly.dxf.layer, poly.dxf.color), ("CUT", 256))
                self.assertEqual([(tuple(v.dxf.location), v.dxf.bulge) for v in poly.vertices],
                                 [((*xy, 0), bulge) for xy, bulge in zip(vertices, (-0.2, 0.4, 0), strict=True)])
                if angle == 90:
                    self.assertEqual((crossing.dxf.start_angle, crossing.dxf.end_angle), (350, 20))
                self.assertAlmostEqual((crossing.dxf.end_angle - crossing.dxf.start_angle) % 360, 30)
        self.assertEqual(self.path.read_bytes(), original)

    def test_all_block_placements_reject_unrepresentable_child_geometry_atomically(self):
        c = self.commands
        entity = c.create_line((1, 2), (9, 4), **c.guard())["entity_id"]
        c.select_entities([entity])
        saved = self.root / "prior.cad.json"
        c.save_project_as(saved, **c.guard())
        old_bytes = saved.read_bytes()
        old_project = c.get_document()
        for label, rotation, scale, opts in (
                ("translation", 0, 1, TRANSLATE),
                ("quarter_turn", 90, 1, ROTATE),
                ("uniform_scale", 90, 0.5, ROTATE | {"allow_uniform_scale_blocks": True})):
            for kind in ("line", "polyline", "bulge", "circle", "arc"):
                with self.subTest(placement=label, kind=kind):
                    write_precision_block(self.path, kind, (22, 41), rotation, scale)
                    ready = c.preflight_dxf(self.path, **opts)
                    self.assertTrue(ready["ready_to_import"], ready)
                    self.assertEqual((ready["accepted_count"], ready["output_entity_count"]), (2, 2))
                    write_precision_block(self.path, kind, (FAR_COORDINATE, FAR_COORDINATE), rotation, scale)
                    raw = self.path.read_bytes()
                    report = c.preflight_dxf(self.path, **opts)
                    self.assertFalse(report["ready_to_import"], report)
                    self.assertEqual((report["accepted_count"], report["rejected_count"]), (1, 1))
                    issue, = report["issues"]
                    self.assertEqual((issue["modelspace_index"], issue["type"], issue["reason"]),
                                     (2, "INSERT", "NOT_IMPORTABLE"))
                    self.assertIn("退化", issue["message"])
                    with self.assertRaises(WorkbenchError) as failure:
                        c.import_dxf(self.path, **opts, **c.guard())
                    self.assertEqual(failure.exception.code, "UNSUPPORTED_GEOMETRY")
                    self.assertEqual(c.get_document(), old_project)
                    self.assertEqual(c.document.selection, (entity,))
                    self.assertEqual(saved.read_bytes(), old_bytes)
                    self.assertEqual(self.path.read_bytes(), raw)
                    self.assertEqual(set(self.root.iterdir()), {self.path, saved})

    def test_typed_mcp_rotation_before_inches_and_large_base_cancellation(self):
        d = ezdxf.new("R2007", units=1)
        b = d.blocks.new("BIG_BASE", base_point=(1e16, -1e16))
        b.block_record.dxf.units = 1
        b.add_line((1e16, -1e16), (1e16 + 4, -1e16 + 2))
        d.modelspace().add_blockref("BIG_BASE", (1, 2), dxfattribs={"rotation": 90})
        d.saveas(self.path)
        server = make_server(self.root)

        async def use_mcp():
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, tool, args:
                       {"ok": True, "result": self.commands.call_local(tool, args, ws)}):
                args = {"path": self.path.name} | ROTATE
                report = (await server.call_tool("preflight_dxf", args)).structured_content["result"]
                self.assertAlmostEqual(report["units"]["scale_to_mm"], 25.4, places=8)
                record, = report["translated_blocks"]["examples"]
                self.assertEqual(record["rotation_deg"], 90)
                for a, b in zip(record["insert_mm"], (25.4, 50.8), strict=True):
                    self.assertAlmostEqual(a, b, places=8)
                for tool, extra in (("preflight_dxf", {}), ("import_dxf", self.commands.guard())):
                    with self.assertRaises(ToolError):
                        await server.call_tool(tool, args | extra | {"allow_quarter_turn_blocks": "true"})
                await server.call_tool("import_dxf", args | self.commands.guard())
        asyncio.run(use_mcp())
        line, = self.commands.document.drawing.entities
        for actual, expected in zip((*line.geometry.start, *line.geometry.end), (25.4, 50.8, -25.4, 152.4), strict=True):
            self.assertAlmostEqual(actual, expected, places=8)

    def test_partial_or_ambiguous_import_never_replaces_old_project(self):
        write_turns(self.path, (0,))
        self.commands.import_dxf(self.path, **TRANSLATE, **self.commands.guard())
        before = self.commands.get_document()
        cases = ((90, {}, {}, "UNSUPPORTED_TYPE"), (90, {}, TRANSLATE, "旋转"),
                 (89.999999, {}, ROTATE, "精确"), (360, {}, ROTATE, "精确"), (-90, {}, ROTATE, "精确"),
                 (90, {"xscale": -1}, ROTATE, "镜像"), (90, {"yscale": 2}, ROTATE, "缩放"),
                 (90, {"column_count": 2}, ROTATE, "阵列"), (90, {"insert": (10, 20, 0.01)}, ROTATE, "非零 Z"))
        for angle, extras, flags, message in cases:
            with self.subTest(angle=angle, extras=extras, flags=flags):
                write_turns(self.path, (0, angle), extras=extras)
                data = self.path.read_bytes()
                report = self.commands.preflight_dxf(self.path, **flags)
                self.assertFalse(report["ready_to_import"])
                self.assertTrue(any(message == i["reason"] or message in i["message"]
                                    for i in report["issues"]))
                with self.assertRaises(WorkbenchError) as error:
                    self.commands.import_dxf(self.path, **flags, **self.commands.guard())
                self.assertEqual(error.exception.code, "UNSUPPORTED_GEOMETRY")
                self.assertEqual(self.commands.get_document(), before)
                self.assertEqual(self.path.read_bytes(), data)
                self.assertEqual(set(self.root.iterdir()), {self.path})

    def test_rotation_requires_both_typed_options_and_does_not_change_046_report(self):
        write_turns(self.path, (0,))
        old = self.commands.preflight_dxf(self.path, **TRANSLATE)["translated_blocks"]["examples"][0]
        self.assertNotIn("rotation_deg", old)
        for flags in ({"allow_quarter_turn_blocks": True}, TRANSLATE | {"allow_quarter_turn_blocks": 1}):
            with self.subTest(flags=flags):
                with self.assertRaises(WorkbenchError) as error:
                    self.commands.preflight_dxf(self.path, **flags)
                self.assertEqual(error.exception.code, "INVALID_ARGUMENT")
                with self.assertRaises(WorkbenchError) as error:
                    self.commands.import_dxf(self.path, **flags, **self.commands.guard())
                self.assertEqual(error.exception.code, "INVALID_ARGUMENT")

    def test_equal_and_full_turn_endpoints_remain_distinct_cases(self):
        for angles, expected in (((20, 20), (110, 110)), ((0, 360), (90, 450))):
            with self.subTest(angles=angles):
                write_turns(self.path, (90,), arc=angles)
                self.assertTrue(self.commands.preflight_dxf(self.path, **ROTATE)["ready_to_import"])
                self.commands.import_dxf(self.path, **ROTATE, **self.commands.guard())
                arc = self.commands.document.drawing.entities[3].geometry
                self.assertEqual((arc.start_angle, arc.end_angle), expected)

    def test_nearly_collapsed_arc_fails_rather_than_becoming_a_full_circle(self):
        write_turns(self.path, (90,), arc=(1, math.nextafter(1, 2)))
        original = self.path.read_bytes()
        before = self.commands.get_document()
        report = self.commands.preflight_dxf(self.path, **ROTATE)
        self.assertFalse(report["ready_to_import"])
        self.assertIn("扫掠角", report["issues"][0]["message"])
        with self.assertRaises(WorkbenchError):
            self.commands.import_dxf(self.path, **ROTATE, **self.commands.guard())
        self.assertEqual(self.commands.get_document(), before)
        self.assertEqual(self.path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
