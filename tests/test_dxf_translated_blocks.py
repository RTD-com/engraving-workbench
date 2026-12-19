"""Opt-in DXF block expansion with unchanged source, strict transforms and R12 readback."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.mcp_bridge import make_server


ENABLED = {"flatten_translated_blocks": True}


class TranslatedDxfBlockTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "blocks.dxf"
        self.commands = Commands()

    def fixture(self, *, units=4, base=(2, 3), insertion=(10, 20), parent=None, twice=False):
        doc = ezdxf.new("R2007", units=units)
        for name, color in (("PANEL", 2), ("SECOND", 5), ("HARDWARE", 6)):
            doc.layers.new(name, dxfattribs={"color": color})
        block = doc.blocks.new("DRILL_PANEL", base_point=base)
        block.add_line((2, 3), (5, 7), dxfattribs={"layer": "0", "color": 256})
        block.add_circle((3, 4), radius=0.5, dxfattribs={"layer": "HARDWARE", "color": 0})
        block.add_arc((6, 8), radius=1, start_angle=10, end_angle=100, dxfattribs={"color": 4})
        block.add_lwpolyline([(2, 4, 0.2), (3, 4, 0), (2, 5, 0)], format="xyb", close=True,
                             dxfattribs={"layer": "HARDWARE"})
        model = doc.modelspace()
        model.add_line((200, 0), (201, 0))
        ref = model.add_blockref("DRILL_PANEL", insertion, dxfattribs={"layer": "PANEL"} | (parent or {}))
        if twice:
            model.add_blockref("DRILL_PANEL", (-10, -20), dxfattribs={"layer": "SECOND", "color": 3})
        return doc, block, ref

    def test_far_translation_cannot_collapse_geometry(self):
        for kind in ("line", "circle", "arc", "polyline"):
            with self.subTest(kind=kind):
                doc, block, _ = self.fixture(insertion=(2**55, 2**55))
                block.delete_all_entities()
                if kind == "line":
                    block.add_line((2, 3), (3, 3))
                elif kind == "circle":
                    block.add_circle((2, 3), radius=1)
                elif kind == "arc":
                    block.add_arc((2, 3), radius=1, start_angle=0, end_angle=90)
                else:
                    block.add_lwpolyline([(2, 3, 0.2), (3, 4, 0), (20, 30, 0)], format="xyb")
                doc.saveas(self.path)
                before = self.commands.get_document()
                report = self.commands.preflight_dxf(self.path, **ENABLED)
                self.assertFalse(report["ready_to_import"])
                with self.assertRaises(WorkbenchError):
                    self.commands.import_dxf(self.path, **ENABLED, **self.commands.guard())
                self.assertEqual(before, self.commands.get_document())

    def test_one_definition_two_references_keep_coordinates_order_and_colors_in_r12(self):
        drawing, _, _ = self.fixture(twice=True)
        drawing.saveas(self.path)
        before = self.commands.get_document()
        source = self.path.read_bytes()
        default = self.commands.preflight_dxf(self.path)
        self.assertFalse(default["ready_to_import"])
        self.assertNotIn("translated_blocks", default)
        self.assertEqual([i["reason"] for i in default["issues"]], ["UNSUPPORTED_TYPE"] * 2)
        info = self.commands.preflight_dxf(self.path, **ENABLED)
        self.assertTrue(info["ready_to_import"])
        self.assertEqual((info["modelspace_count"], info["accepted_count"], info["output_entity_count"]), (3, 3, 9))
        self.assertEqual(info["types"], [{"type": "LINE", "count": 1}, {"type": "INSERT", "count": 2}])
        self.assertEqual(info["translated_blocks"], {
            "count": 2, "entity_count": 8, "unlisted_count": 0,
            "examples": [{"modelspace_index": 2, "layer": "PANEL", "entity_count": 4,
                          "block_name": "DRILL_PANEL", "insert_mm": [10, 20]},
                         {"modelspace_index": 3, "layer": "SECOND", "entity_count": 4,
                          "block_name": "DRILL_PANEL", "insert_mm": [-10, -20]}],
        })
        self.assertEqual(self.commands.get_document(), before)
        self.assertEqual(set(self.root.iterdir()), {self.path})
        opened = self.commands.import_dxf(self.path, **ENABLED, **self.commands.guard())
        self.assertEqual(opened["entity_count"], 9)
        dest = self.root / "flattened.dxf"
        self.commands.export_dxf(dest, **self.commands.guard())

        r12 = ezdxf.readfile(dest)
        self.assertEqual(r12.dxfversion, "AC1009")
        first, *rest = r12.modelspace()
        self.assertEqual(tuple(first.dxf.start), (200, 0, 0))
        self.assertEqual([obj.dxftype() for obj in rest], ["LINE", "CIRCLE", "ARC", "POLYLINE"] * 2)
        for (x, y), layer, color, (line, circle, arc, poly) in (
                ((10, 20), "PANEL", 2, rest[:4]), ((-10, -20), "SECOND", 3, rest[4:])):
            self.assertEqual((tuple(line.dxf.start), tuple(line.dxf.end), line.dxf.layer, line.dxf.color),
                             ((x, y, 0), (x + 3, y + 4, 0), layer, 256))
            self.assertEqual((tuple(circle.dxf.center), circle.dxf.radius, circle.dxf.layer, circle.dxf.color),
                             ((x + 1, y + 1, 0), 0.5, "HARDWARE", color))
            self.assertEqual((tuple(arc.dxf.center), arc.dxf.start_angle, arc.dxf.end_angle,
                              arc.dxf.layer, arc.dxf.color), ((x + 4, y + 5, 0), 10, 100, layer, 4))
            self.assertTrue(poly.is_closed)
            self.assertEqual((poly.dxf.layer, poly.dxf.color), ("HARDWARE", 256))
            self.assertEqual([(tuple(v.dxf.location), v.dxf.bulge) for v in poly.vertices],
                             [((x, y + 1, 0), 0.2), ((x + 1, y + 1, 0), 0), ((x, y + 2, 0), 0)])
        self.assertEqual(self.path.read_bytes(), source)

    def test_typed_inches_and_unlabelled_units(self):
        drawing, block, _ = self.fixture(units=1)
        block.block_record.dxf.units = 1
        drawing.saveas(self.path)
        server = make_server(self.root)
        async def use_mcp():
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, args:
                       {"ok": True, "result": self.commands.call_local(name, args, ws)}):
                args = {"path": self.path.name} | ENABLED
                report = (await server.call_tool("preflight_dxf", args)).structured_content["result"]
                self.assertAlmostEqual(report["units"]["scale_to_mm"], 25.4, places=8)
                pos = report["translated_blocks"]["examples"][0]["insert_mm"]
                self.assertAlmostEqual(pos[0], 254, places=8)
                self.assertAlmostEqual(pos[1], 508, places=8)
                with self.assertRaises(ToolError):
                    await server.call_tool("preflight_dxf", args | {"flatten_translated_blocks": "true"})
                await server.call_tool("import_dxf", args | self.commands.guard())
        asyncio.run(use_mcp())
        line = self.commands.document.drawing.entities[1].geometry
        for actual, expected in zip((*line.start, *line.end), (254, 508, 330.2, 609.6), strict=True):
            self.assertAlmostEqual(actual, expected, places=8)
        drawing.units = 0
        drawing.saveas(self.path)
        self.assertEqual(self.commands.preflight_dxf(self.path, **ENABLED)["unchecked_count"], 2)
        self.assertTrue(self.commands.preflight_dxf(self.path, source_unit="in", **ENABLED)["ready_to_import"])

    def assert_atomic_failure(self, before, message, **opts):
        data = self.path.read_bytes()
        report = self.commands.preflight_dxf(self.path, **(ENABLED | opts))
        self.assertFalse(report["ready_to_import"])
        self.assertIn(message, report["issues"][0]["message"])
        self.assertEqual(report["issues"][0]["type"], "INSERT")
        with self.assertRaises(WorkbenchError) as error:
            self.commands.import_dxf(self.path, **(ENABLED | opts), **self.commands.guard())
        self.assertEqual(error.exception.code, "UNSUPPORTED_GEOMETRY")
        self.assertEqual(self.commands.get_document(), before)
        self.assertEqual(self.path.read_bytes(), data)

    def test_refuses_unsupported_insert_conditions_without_replacing_old_project(self):
        accepted, _, _ = self.fixture()
        accepted.saveas(self.path)
        self.commands.import_dxf(self.path, **ENABLED, **self.commands.guard())
        before = self.commands.get_document()

        for opts, match in (
            ({"parent": {"xscale": 0.5}}, "缩放"),
            ({"parent": {"yscale": -1}}, "镜像"),
            ({"parent": {"rotation": 90}}, "旋转"),
            ({"parent": {"column_count": 2, "column_spacing": 5}}, "阵列"),
            ({"parent": {"extrusion": (0, 0, -1)}}, "+Z"),
            ({"insertion": (10, 20, 1e-12)}, "非零 Z"),
            ({"base": (2, 3, 1)}, "非零 Z"),
        ):
            with self.subTest(opts=opts):
                doc, _, _ = self.fixture(**opts)
                doc.saveas(self.path)
                self.assert_atomic_failure(before, match)

        cases = (
            ("外部参照", lambda d, b, r: b.block.dxf.update({"flags": 4, "xref_path": "reference.dwg"})),
            ("定义不存在", lambda d, b, r: setattr(r.dxf, "name", "MISSING")),
            ("不支持的 INSERT", lambda d, b, r: b.add_blockref(d.blocks.new("NESTED").name, (0, 0))),
            ("不支持的 TEXT", lambda d, b, r: b.add_text("no implicit omission")),
            ("不支持带属性", lambda d, b, r: r.add_attrib("ID", "U01")),
            ("不支持含裁剪", lambda d, b, r: r.new_extension_dict()),
            ("单位", lambda d, b, r: setattr(b.block_record.dxf, "units", 1)),
            ("隐藏、冻结", lambda d, b, r: d.layers.get("PANEL").off()),
            ("隐藏、冻结", lambda d, b, r: d.layers.get("HARDWARE").freeze()),
            ("锁定", lambda d, b, r: d.layers.get("PANEL").lock()),
            ("真彩色", lambda d, b, r: setattr(r.dxf, "true_color", 0x123456)),
            ("含隐藏", lambda d, b, r: setattr(b[0].dxf, "invisible", 1)),
        )
        for match, change in cases:
            with self.subTest(match=match):
                doc, block, reference = self.fixture()
                change(doc, block, reference)
                doc.saveas(self.path)
                self.assert_atomic_failure(before, match, preserve_layer_state=True)

    def test_bounds_on_source_entities_expansion_and_polyline_vertices(self):
        doc, _, _ = self.fixture(twice=True)
        doc.saveas(self.path)
        before = self.commands.get_document()
        for limit, bound in (("MAX_BLOCK_ENTITIES", 3), ("MAX_EXPANDED_ENTITIES", 7),
                             ("MAX_EXPANDED_VERTICES", 13), ("MAX_BLOCK_POLYLINE_VERTICES", 2)):
            with self.subTest(limit=limit), patch("engraving.storage." + limit, bound):
                self.assert_atomic_failure(before, "超出")
        with patch("engraving.storage.MAX_MODELSPACE_ENTITIES", 2):
            with self.assertRaises(WorkbenchError) as exc:
                self.commands.preflight_dxf(self.path, **ENABLED)
            self.assertEqual(exc.exception.code, "DXF_BLOCK_LIMIT")
            self.assertEqual(self.commands.get_document(), before)

    def test_translation_before_mm_conversion_avoids_large_base_cancellation(self):
        d = ezdxf.new("R2000", units=1)
        b = d.blocks.new("BIG_BASE", base_point=(1e16, 1e16))
        b.add_line((1e16, 1e16), (1e16 + 4, 1e16 + 2))
        d.modelspace().add_blockref("BIG_BASE", (1, 2))
        d.saveas(self.path)
        self.commands.import_dxf(self.path, **ENABLED, **self.commands.guard())
        line, = self.commands.document.drawing.entities
        for actual, expected in zip((*line.geometry.start, *line.geometry.end), (25.4, 50.8, 127, 101.6)):
            self.assertAlmostEqual(actual, expected, places=8)
