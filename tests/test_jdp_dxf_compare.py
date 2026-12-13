"""Independent synthetic JDP and R12 sources for the elementary comparison."""

import asyncio
from math import tau
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.jdp import read_jdp
from engraving.jdp_dxf_compare import compare_jdp_dxf_primitive
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_jdp_preflight import drawing, unknown_composite


TOOL = "compare_jdp_dxf_primitive"
JDP = "source-profile.jdp"
DXF = "exchange-profile.dxf"
ARGS = dict(jdp_path=JDP, dxf_path=DXF, jdp_layer="MARK", dxf_layer="ETCH",
            tolerance_mm=0.25, dxf_source_unit="mm")


def line(start=(2, 3), end=(12, 3), closed=0):
    return 1, pack("<IIHHffHffH", closed, 1, 1, 2, *start, 0, *end, 0)


def round_record(center=(20, 30), radius=5, end=tau):
    return 3, pack("<5f", *center, radius, 0, end)


def make_sources(workspace):
    # The two drawings have different layer names and object orders.
    (workspace / JDP).write_bytes(drawing([("HOLE", [round_record()]), ("MARK", [line()])])[0])
    dxf = ezdxf.new("R12")
    m = dxf.modelspace()
    m.add_line((12, 3), (2, 3), dxfattribs={"layer": "ETCH"})
    m.add_circle((20, 30), 5, dxfattribs={"layer": "BORE"})
    dxf.saveas(workspace / DXF)
    return dxf


async def exercise_primitive_comparison(test, reply, workspace):
    dxf = make_sources(workspace)
    source = workspace / JDP
    exchange = workspace / DXF
    source_bytes = source.read_bytes()

    async def ok(name=TOOL, **kwargs):
        response = await reply(name, **kwargs)
        test.assertTrue(response["ok"], response)
        return response["result"]

    before = await ok("get_document")
    expected = exchange.read_bytes()
    reverse = await ok(**ARGS)
    test.assertEqual((reverse["status"], reverse["kind"], reverse["units"]),
                     ("within_tolerance", "line", "mm"))
    test.assertTrue(reverse["details"]["dxf_reversed"])
    test.assertEqual(reverse["details"]["endpoint_deviations_mm"], [0, 0])
    test.assertEqual(reverse["details"]["jdp_endpoints_mm"], [[2, 3], [12, 3]])
    test.assertEqual(reverse["details"]["dxf_endpoints_mm"], [[12, 3], [2, 3]])
    test.assertEqual(reverse["dxf_source_unit_evidence"], "explicit")
    test.assertEqual(exchange.read_bytes(), expected)
    circle_args = ARGS | dict(jdp_layer="HOLE", dxf_layer="BORE")
    same_circle = await ok(**circle_args)
    test.assertEqual(same_circle["max_deviation_mm"], 0)
    test.assertTrue(same_circle["within_tolerance"])

    marker, circle = list(dxf.modelspace())
    marker.translate(0, 0.25, 0)
    circle.translate(0.125, 0, 0)
    circle.dxf.radius = 5.25
    dxf.saveas(exchange)
    expected = exchange.read_bytes()
    boundary = await ok(**ARGS)
    test.assertTrue(boundary["within_tolerance"])
    test.assertEqual(boundary["max_deviation_mm"], 0.25)
    above = await ok(**(ARGS | {"tolerance_mm": 0.249999999}))
    test.assertEqual(above["status"], "outside_tolerance")
    test.assertFalse(above["within_tolerance"])
    mismatch = await ok(**circle_args)
    test.assertEqual(mismatch["status"], "outside_tolerance")
    test.assertEqual(mismatch["details"]["center_deviation_mm"], 0.125)
    test.assertEqual(mismatch["details"]["radius_difference_mm"], 0.25)
    test.assertEqual(mismatch["max_deviation_mm"], 0.375)
    for patch_values, code in (({"jdp_layer": "mark"}, "COMPARE_ENTITY_COUNT"),
                               ({"dxf_layer": "etch"}, "COMPARE_ENTITY_COUNT"),
                               ({"dxf_source_unit": None}, "UNIT_REQUIRED"),
                               ({"dxf_layer": "BORE"}, "COMPARE_PRIMITIVE"),
                               ({"jdp_path": "../outside.jdp"}, "PATH_OUTSIDE_WORKSPACE"),
                               ({"dxf_path": "../outside.dxf"}, "PATH_OUTSIDE_WORKSPACE")):
        response = await reply(TOOL, **(ARGS | patch_values))
        test.assertFalse(response["ok"], response)
        test.assertEqual(response["error"]["code"], code)
        test.assertNotIn("result", response)
    test.assertEqual(await ok("get_document"), before)
    test.assertEqual((source.read_bytes(), exchange.read_bytes()), (source_bytes, expected))


class JdpDxfCompareTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.dxf = make_sources(self.work)

    def comparison(self, **kwargs):
        args = {**ARGS, "jdp_path": self.work / JDP, "dxf_path": self.work / DXF}
        return compare_jdp_dxf_primitive(**(args | kwargs))

    def assert_blocked(self, code, **kwargs):
        expected = {name: (self.work / name).read_bytes() for name in (JDP, DXF)}
        with self.assertRaises(WorkbenchError) as err:
            self.comparison(**kwargs)
        self.assertEqual(err.exception.code, code)
        self.assertEqual(expected, {name: (self.work / name).read_bytes() for name in expected})

    def test_import_display_name_is_not_a_jdp_source_layer(self):
        path = self.work / JDP
        path.write_bytes(drawing([("", [line()])])[0])
        self.assertEqual(read_jdp(path).entities[0].layer, "图层0")
        command = Commands()
        before = command.get_document()
        original = path.read_bytes()
        request = ARGS | {"jdp_layer": "图层0"}
        with self.assertRaises(WorkbenchError) as error:
            command.call_local(TOOL, request, self.work)
        self.assertEqual(error.exception.code, "COMPARE_ENTITY_COUNT")
        self.assertEqual(path.read_bytes(), original)
        path.write_bytes(drawing([("图层0", [line()])])[0])
        self.assertTrue(command.call_local(TOOL, request, self.work)["within_tolerance"])
        self.assertEqual(command.get_document(), before)

    def test_two_sources_through_local_workspace_without_edit(self):
        command = Commands()
        command.create_line([7, 8], [9, 10], **command.guard())
        saved = self.work / "work.cad.json"
        command.save_project_as(saved, **command.guard())
        original = saved.read_bytes()
        changed = []
        command.on_change = lambda: changed.append(True)

        async def reply(name, **fields):
            try:
                return {"ok": True, "result": command.call_local(name, fields, self.work)}
            except WorkbenchError as error:
                return error_reply(error.code, str(error))

        asyncio.run(exercise_primitive_comparison(self, reply, self.work))
        self.assertEqual(changed, [])
        self.assertEqual(saved.read_bytes(), original)
        self.assertEqual({path.name for path in self.work.iterdir()}, {JDP, DXF, saved.name})

    def test_header_unit_and_r12_version(self):
        path = self.work / DXF
        raw = path.read_bytes()
        lines = raw.splitlines()
        index = lines.index(b"$ACADVER") + 3
        self.assertEqual(lines[index - 1], b"AC1009")
        for code in (4, 1):
            path.write_bytes(b"\n".join(lines[:index] + [b"  9", b"$INSUNITS", b" 70", str(code).encode()]
                                         + lines[index:]) + b"\n")
            if code == 4:
                self.assertEqual(self.comparison(dxf_source_unit=None)["dxf_source_unit_evidence"], "header")
            else:
                self.assert_blocked("UNIT_MISMATCH")
                self.assert_blocked("UNIT_MISMATCH", dxf_source_unit=None)
        newer = ezdxf.new("R2000", units=4)
        newer.modelspace().add_line((2, 3), (12, 3), dxfattribs={"layer": "ETCH"})
        newer.saveas(path)
        self.assert_blocked("UNSUPPORTED_DXF_VERSION")

    def test_structural_and_unselected_dxf_failures_are_not_a_partial_match(self):
        path = self.work / DXF
        model = self.dxf.modelspace()
        entity = model.add_line((0, 0, 1e-12), (1, 0, 0), dxfattribs={"layer": "NOISE"})
        self.dxf.saveas(path)
        self.assert_blocked("COMPARE_PRIMITIVE")
        model.delete_entity(entity)
        entity = model.add_line((0, 0), (1, 0), dxfattribs={"layer": "NOISE", "thickness": 1})
        self.dxf.saveas(path)
        self.assert_blocked("COMPARE_PRIMITIVE")
        model.delete_entity(entity)
        entity = model.add_line((0, 0), (1, 0), dxfattribs={"layer": "ETCH"})
        self.dxf.saveas(path)
        self.assert_blocked("COMPARE_ENTITY_COUNT")
        model.delete_entity(entity)
        entity = model.add_polyline2d([(2, 3), (12, 3)], dxfattribs={"layer": "NOISE"})
        self.dxf.saveas(path)
        self.assert_blocked("COMPARE_PRIMITIVE")
        model.delete_entity(entity)
        entity = model.add_line((0, 0), (1, 0), dxfattribs={"layer": "NOISE"})
        self.dxf.saveas(path)
        raw = b"\n".join(path.read_bytes().splitlines()) + b"\n"
        path.write_bytes(raw.replace(b"\nLINE\n", b"\nUNSUPPORTED_FIXTURE\n", 1))
        self.assert_blocked("COMPARE_PRIMITIVE")
        path.write_bytes(raw[:len(raw) // 2])
        self.assert_blocked("INVALID_FILE")
        model.delete_entity(entity)
        self.dxf.paperspace().add_line((0, 0), (1, 0))
        self.dxf.saveas(path)
        self.assert_blocked("COMPARE_PRIMITIVE")

    def test_jdp_unsupported_and_invalid_drawing_never_pass(self):
        path = self.work / JDP
        for obj, code in ((line(closed=1), "COMPARE_PRIMITIVE"),
                          (line(end=(2, 3)), "COMPARE_PRIMITIVE"),
                          (round_record(end=1), "COMPARE_PRIMITIVE")):
            with self.subTest(entry=obj[0]):
                path.write_bytes(drawing([("MARK", [obj])])[0])
                self.assert_blocked(code)
        path.write_bytes(drawing([("MARK", [line(), line((3, 4), (7, 4))])])[0])
        self.assert_blocked("COMPARE_ENTITY_COUNT")
        raw, ptr = drawing([("MARK", [line()]), ("NOISE", [(1, unknown_composite())])])
        path.write_bytes(raw)
        self.assert_blocked("UNSUPPORTED_GEOMETRY")
        pack_into("<I", raw, ptr[1] + 4, len(raw) + 1)
        path.write_bytes(raw)
        self.assert_blocked("INVALID_FILE")
        path.write_bytes(drawing([("MARK", [line()])], [(17, 1)])[0])
        self.assert_blocked("UNSUPPORTED_GEOMETRY")

    def test_parameter_validation_and_mcp_schema(self):
        command = Commands()
        bad = ({"tolerance_mm": True}, {"tolerance_mm": "0.1"}, {"tolerance_mm": float("nan")},
               {"tolerance_mm": 0}, {"tolerance_mm": 1001}, {"dxf_layer": ""}, {"jdp_layer": "x" * 33},
               {"dxf_source_unit": "in"}, {"output_path": "not-written"})
        for fields in bad:
            with self.subTest(fields=fields), self.assertRaises(WorkbenchError):
                command.call_local(TOOL, ARGS | fields, self.work)

        async def exercise():
            server = make_server(self.work)
            schema = next(tool.input_schema for tool in await server.list_tools() if tool.name == TOOL)
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(set(schema["required"]), set(ARGS) - {"dxf_source_unit"})
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, fields:
                       {"ok": True, "result": command.call_local(name, fields, ws)}) as bridge:
                good = await server.call_tool(TOOL, ARGS)
                self.assertEqual(good.structured_content["result"], self.comparison())
                for fields in (*bad, {"jdp_path": 3}, {"dxf_path": 5}):
                    with self.subTest(fields=fields), self.assertRaises(ToolError):
                        await server.call_tool(TOOL, ARGS | fields)
                self.assertEqual(bridge.call_count, 1)

        asyncio.run(exercise())
