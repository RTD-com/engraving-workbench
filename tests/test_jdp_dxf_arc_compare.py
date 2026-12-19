"""Analytically checked round arcs from independently authored JDP and R12 fixtures."""

import asyncio
from math import cos, degrees, dist, pi, radians, sin, tau
from pathlib import Path
from random import Random
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import ArcSpan
from engraving.jdp_dxf_compare import _arc_deviations, compare_jdp_dxf_arc, compare_jdp_dxf_primitive
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_jdp_dxf_compare import line
from test_jdp_preflight import drawing, unknown_composite


TOOL = "compare_jdp_dxf_arc"
JDP, DXF = "jdp-arcs.jdp", "r12-arcs.dxf"
ARGS = dict(jdp_path=JDP, dxf_path=DXF, jdp_layer="CROSSING", dxf_layer="R12_SHORT",
            tolerance_mm=0.001, dxf_source_unit="mm")


def arc(start, end, x=20, y=-5, radius=10):
    return 3, pack("<5f", x, y, radius, start, end)


def fixtures(workspace):
    # Directional data are deliberately not identical: JDP angles in radians
    # and a decreasing pair; DXF typed ARC in degrees with a CCW wrap.
    rows = [("QUARTER", [arc(0, pi / 2)]), ("CROSSING", [arc(radians(10), radians(-10))]),
            ("BOUNDARY", [arc(0, 0.25)]), ("MARK", [line()])]
    (workspace / JDP).write_bytes(drawing(rows)[0])
    dxf = ezdxf.new("R12")
    model = dxf.modelspace()

    def add(layer, start, end, center=(20, -5), radius=10):
        model.add_arc(center, radius, start, end, dxfattribs={"layer": layer})

    add("R12_LONG", 10, 350)
    add("R12_SHORT", 350, 10)
    add("R12_EQUIV", 710, 730)
    add("R12_QUARTER", 0, 90)
    add("R12_BOUNDARY", 0, degrees(0.25), center=(20.125, -5))
    model.add_line((2, 3), (12, 3), dxfattribs={"layer": "MARK"})
    dxf.saveas(workspace / DXF)
    return dxf


async def exercise_arc_comparison(test, reply, workspace):
    fixtures(workspace)
    source = {name: (workspace / name).read_bytes() for name in (JDP, DXF)}

    async def ok(name=TOOL, **fields):
        response = await reply(name, **fields)
        test.assertTrue(response["ok"], response)
        return response["result"]

    current = await ok("get_document")
    short = await ok(**ARGS)
    details = short["details"]
    test.assertTrue(short["within_tolerance"])
    test.assertEqual(short["scope"], "same_fraction_arc_bound_only")
    test.assertLess(short["deviation_bound_mm"], 1e-5)
    test.assertAlmostEqual(details["jdp"]["start_deg"], 350, places=5)
    test.assertAlmostEqual(details["jdp"]["end_unwrapped_deg"], 370, places=5)
    test.assertAlmostEqual(details["jdp"]["sweep_deg"], 20, places=5)
    test.assertEqual(details["dxf"]["start_deg"], 350)
    test.assertEqual(details["dxf"]["end_unwrapped_deg"], 370)
    test.assertEqual(details["dxf"]["sweep_deg"], 20)
    for mm, wanted in zip(details["dxf"]["endpoints_mm"][0],
                          (20 + 10*cos(radians(10)), -5 - 10*sin(radians(10))), strict=True):
        test.assertAlmostEqual(mm, wanted, places=10)

    same = await ok(**(ARGS | {"dxf_layer": "R12_EQUIV"}))
    test.assertEqual(same["details"], short["details"])
    test.assertEqual(same["deviation_bound_mm"], short["deviation_bound_mm"])
    long = await ok(**(ARGS | {"dxf_layer": "R12_LONG"}))
    test.assertEqual(long["status"], "outside_tolerance")
    test.assertEqual(long["details"]["dxf"]["sweep_deg"], 340)
    test.assertEqual(long["deviation_bound_mm"], 20)
    quarter = await ok(**(ARGS | {"jdp_layer": "QUARTER", "dxf_layer": "R12_QUARTER"}))
    test.assertTrue(quarter["within_tolerance"])
    test.assertAlmostEqual(quarter["details"]["jdp"]["sweep_deg"], 90, places=5)

    boundary = ARGS | dict(jdp_layer="BOUNDARY", dxf_layer="R12_BOUNDARY", tolerance_mm=0.125)
    result = await ok(**boundary)
    test.assertTrue(result["within_tolerance"])
    test.assertEqual(result["deviation_bound_mm"], 0.125)
    test.assertEqual(result["details"]["angular_displacement_bound_mm"], 0)
    above = await ok(**(boundary | {"tolerance_mm": 0.124999999}))
    test.assertFalse(above["within_tolerance"])

    for name, overrides, code in (
            (TOOL, {"dxf_source_unit": None}, "UNIT_REQUIRED"),
            (TOOL, {"dxf_path": "../outside.dxf"}, "PATH_OUTSIDE_WORKSPACE"),
            (TOOL, {"jdp_path": "../outside.jdp"}, "PATH_OUTSIDE_WORKSPACE"),
            (TOOL, {"jdp_layer": "crossing"}, "COMPARE_ENTITY_COUNT"),
            (TOOL, {"jdp_layer": "MARK"}, "COMPARE_ARC"),
            (TOOL, {"dxf_layer": "MARK"}, "COMPARE_ARC"),
            ("compare_jdp_dxf_primitive", {"jdp_layer": "MARK", "dxf_layer": "MARK"}, "COMPARE_PRIMITIVE")):
        denied = await reply(name, **(ARGS | overrides))
        test.assertFalse(denied["ok"], denied)
        test.assertEqual(denied["error"]["code"], code)
        test.assertNotIn("result", denied)
    test.assertEqual(await ok("get_document"), current)
    test.assertEqual({name: (workspace / name).read_bytes() for name in source}, source)


class JdpDxfArcCompareTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.dxf = fixtures(self.work)

    def compare(self, **patch_args):
        request = ARGS | dict(jdp_path=self.work / JDP, dxf_path=self.work / DXF)
        return compare_jdp_dxf_arc(**(request | patch_args))

    def denied(self, code, **request):
        with self.assertRaises(WorkbenchError) as result:
            self.compare(**request)
        self.assertEqual(result.exception.code, code)

    def test_arc_requires_the_literal_jdp_layer_not_a_generated_label(self):
        path = self.work / JDP
        shape = arc(radians(10), radians(-10))
        path.write_bytes(drawing([("", [shape])])[0])
        self.denied("COMPARE_ENTITY_COUNT", jdp_layer="图层0")
        path.write_bytes(drawing([("图层0", [shape])])[0])
        self.assertTrue(self.compare(jdp_layer="图层0")["within_tolerance"])

    def test_runtime_arguments_and_synthetic_values(self):
        command = Commands()
        command.create_line([0, 0], [1, 1], **command.guard())
        saved = self.work / "user.cad.json"
        command.save_project_as(saved, **command.guard())
        original = saved.read_bytes()
        changes = []
        command.on_change = lambda: changes.append(True)

        async def reply(name, **fields):
            try:
                return {"ok": True, "result": command.call_local(name, fields, self.work)}
            except WorkbenchError as error:
                return error_reply(error.code, str(error))

        asyncio.run(exercise_arc_comparison(self, reply, self.work))
        self.assertEqual(changes, [])
        self.assertEqual(saved.read_bytes(), original)
        self.assertEqual({p.name for p in self.work.iterdir()}, {JDP, DXF, saved.name})

    def test_whole_turn_alignment_is_a_bound_not_endpoint_shortcut(self):
        a = ArcSpan((0, 0), 2, 359, 20)
        b = ArcSpan((0, 0), 2, 1, 16)
        result, details = _arc_deviations(a, b)
        self.assertEqual(details["dxf_alignment_turns"], 1)
        self.assertEqual(details["max_unwrapped_angle_difference_deg"], 2)
        self.assertAlmostEqual(result, 4*sin(pi/180), places=14)

        rng = Random(83)
        def arc_point(s, fraction):
            angle = radians(s.start + s.sweep*fraction)
            return s.center[0] + s.radius*cos(angle), s.center[1] + s.radius*sin(angle)

        for _ in range(120):
            a, b = (ArcSpan((rng.uniform(-20, 20), rng.uniform(-20, 20)), rng.uniform(0.1, 15),
                            rng.uniform(0, 360), rng.uniform(1, 359)) for _ in range(2))
            boundary, visited = _arc_deviations(a, b)
            for step in range(101):
                t = step / 100
                self.assertLessEqual(dist(arc_point(a, t), arc_point(b, t)), boundary + 1e-11)
            turns = visited["dxf_alignment_turns"]
            diff = lambda k: max(abs(a.start - (b.start + 360*k)),
                                 abs(a.start + a.sweep - (b.start + b.sweep + 360*k)))
            self.assertLessEqual(diff(turns), min(diff(turns - 1), diff(turns + 1)) + 1e-12)

    def test_ambiguous_nonscalar_or_unselected_dxf_is_not_skipped(self):
        path = self.work / DXF
        model = self.dxf.modelspace()
        for start, end in ((0, 0), (10, 370), (10, 730), (0, 1e-7), (0, 359.999999)):
            item = model.add_arc((0, 0), 2, start, end, dxfattribs={"layer": "OTHER"})
            self.dxf.saveas(path)
            self.denied("COMPARE_ARC")
            model.delete_entity(item)
        for flags in ({"extrusion": (0, 0, -1)}, {"thickness": 0.25}):
            item = model.add_arc((0, 0), 2, 10, 20, dxfattribs=flags)
            self.dxf.saveas(path)
            self.denied("COMPARE_PRIMITIVE")
            model.delete_entity(item)
        item = model.add_arc((0, 0, 1e-12), 2, 10, 20)
        self.dxf.saveas(path)
        self.denied("COMPARE_PRIMITIVE")
        model.delete_entity(item)
        item = model.add_arc((0, 0), 2, 10, 20, dxfattribs={"layer": "R12_SHORT"})
        self.dxf.saveas(path)
        self.denied("COMPARE_ENTITY_COUNT")
        model.delete_entity(item)
        self.dxf.saveas(path)
        lines = path.read_bytes().splitlines()
        header = lines.index(b"$ACADVER") + 3
        path.write_bytes(b"\n".join(lines[:header] + [b"  9", b"$INSUNITS", b" 70", b"1"]
                                     + lines[header:]) + b"\n")
        self.denied("UNIT_MISMATCH")
        path.write_bytes(b"\n".join(lines)[:350])
        self.denied("INVALID_FILE")

    def test_invalid_jdp_and_legacy_primitive_contract(self):
        jdp = self.work / JDP
        r12 = self.work / DXF
        for payload, expected in (([arc(0, tau)], "COMPARE_ARC"), ([arc(0, 0)], "INVALID_FILE"),
                                  ([arc(0, 1e-8)], "COMPARE_ARC"),
                                  ([line(closed=1)], "COMPARE_ARC"),
                                  ([arc(0, 0.25), arc(0.25, 0.5)], "COMPARE_ENTITY_COUNT")):
            jdp.write_bytes(drawing([("CROSSING", payload)])[0])
            self.denied(expected)
        raw, pointers = drawing([("CROSSING", [arc(0, 0.25)]), ("OTHER", [(1, unknown_composite())])])
        jdp.write_bytes(raw)
        self.denied("UNSUPPORTED_GEOMETRY")
        pack_into("<I", raw, pointers[-1] + 4, len(raw) + 1)
        jdp.write_bytes(raw)
        self.denied("INVALID_FILE")
        before = fixtures(self.work)
        # 082 still rejects the ARC in modelspace; removing them leaves the old comparison valid.
        with self.assertRaises(WorkbenchError) as failure:
            compare_jdp_dxf_primitive(jdp, r12, jdp_layer="MARK", dxf_layer="MARK",
                                      tolerance_mm=0.01, dxf_source_unit="mm")
        self.assertEqual(failure.exception.code, "COMPARE_PRIMITIVE")
        model = before.modelspace()
        for item in tuple(model.query("ARC")):
            model.delete_entity(item)
        before.saveas(r12)
        self.assertTrue(compare_jdp_dxf_primitive(jdp, r12, jdp_layer="MARK", dxf_layer="MARK",
                                                 tolerance_mm=0.01, dxf_source_unit="mm")["within_tolerance"])

    def test_mcp_schema_refuses_bad_types_and_extra_parameters(self):
        command = Commands()
        bad = ({"tolerance_mm": True}, {"tolerance_mm": "0.25"}, {"tolerance_mm": float("inf")},
               {"tolerance_mm": 1e-10}, {"tolerance_mm": 1001}, {"jdp_path": 7}, {"dxf_path": []},
               {"dxf_source_unit": "in"}, {"jdp_layer": ""}, {"dxf_layer": "a"*256},
               {"output_path": "should-not-exist"})
        for fields in bad:
            with self.subTest(fields=fields), self.assertRaises(WorkbenchError):
                command.call_local(TOOL, ARGS | fields, self.work)

        async def verify():
            server = make_server(self.work)
            schema = next(t.input_schema for t in await server.list_tools() if t.name == TOOL)
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(set(schema["required"]), set(ARGS) - {"dxf_source_unit"})
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, n, args:
                       {"ok": True, "result": command.call_local(n, args, ws)}) as bridge:
                good = await server.call_tool(TOOL, ARGS)
                self.assertEqual(good.structured_content["result"], self.compare())
                for fields in bad:
                    with self.subTest(fields=fields), self.assertRaises(ToolError):
                        await server.call_tool(TOOL, ARGS | fields)
                self.assertEqual(bridge.call_count, 1)

        asyncio.run(verify())
