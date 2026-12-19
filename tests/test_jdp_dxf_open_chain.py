"""Independent float32 JDP and metric R12 samples for batch 088."""

import asyncio
from math import cos, dist, radians, sin, tan, tau
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.jdp_dxf_open_chain import compare_jdp_dxf_open_line_arc_chain
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_jdp_preflight import drawing, unknown_composite

TOOL = "compare_jdp_dxf_open_line_arc_chain"
JDP, DXF = "wood-line.jdp", "wood-line.dxf"
ARGS = dict(jdp_path=JDP, dxf_path=DXF, jdp_layer="JDP_LINE", dxf_layer="R12_LINE",
            tolerance_mm=0.00001, dxf_source_unit="mm")
CENTER = (-20, -15)
RADIUS = 10
FIRST, LAST = (-35, -24), (8, -8)
START, END = -10, 10


def point(angle, *, shift=0):
    return (CENTER[0] + shift + RADIUS * cos(radians(angle)), CENTER[1] + RADIUS * sin(radians(angle)))


def line_record(a, b):
    return pack("<HHffHffH", 1, 2, *a, 0, *b, 0)


def composite(*, reverse=False, closed=False, return_to_start=False, flip_arc=False,
              gap=0.0, full_arc=False, degenerate=False):
    a, b = point(START), point(END)
    p, q = FIRST, FIRST if return_to_start else LAST
    angle_a, angle_b = radians(START), radians(END)
    a = (a[0] - gap, a[1])
    if reverse:
        p, a, b, q = q, b, a, p
        angle_a, angle_b = angle_b, angle_a
    if flip_arc:
        angle_a, angle_b = angle_b, angle_a
    if full_arc:
        angle_b = angle_a + tau
    lines = (
        line_record(a if degenerate else p, a),
        pack("<H5f", 5, *CENTER, RADIUS, angle_a, angle_b),
        line_record(b, q),
    )
    return 1, pack("<II", int(closed), len(lines)) + b"".join(lines)


def dxf_rows(*, shift=0, sweep=20, reverse=False, return_to_start=False, tail_bulge=0):
    a, b = point(START, shift=shift), point(END, shift=shift)
    p = (FIRST[0] + shift, FIRST[1])
    q = p if return_to_start else (LAST[0] + shift, LAST[1])
    bulge = tan(radians(sweep) / 4)
    if reverse:
        return [(*q, 0), (*b, -bulge), (*a, 0), (*p, tail_bulge)]
    return [(*p, 0), (*a, bulge), (*b, 0), (*q, tail_bulge)]


def fixtures(path):
    (path / JDP).write_bytes(drawing([
        ("JDP_LINE", [composite()]), ("JDP_BACK", [composite(reverse=True)]),
        ("NOISY", [composite(gap=0.00025)]),
    ])[0])
    document = ezdxf.new("R12")
    model = document.modelspace()
    for name, options in (
        ("R12_LINE", {}), ("R12_BACK", {"reverse": True}), ("SHIFT", {"shift": 0.25}),
        ("LONG", {"sweep": -340}), ("LONG_BACK", {"sweep": -340, "reverse": True}),
        ("CLOSED", {}), ("LOOP_OPEN", {"return_to_start": True}), ("TAIL", {"tail_bulge": 0.2}),
    ):
        model.add_polyline2d(dxf_rows(**options), format="xyb", close=name == "CLOSED",
                             dxfattribs={"layer": name})
    model.add_line((0, 0), (4, 2), dxfattribs={"layer": "MARK"})
    document.saveas(path / DXF)
    return document


async def exercise_open_chain(test, reply, workspace):
    fixtures(workspace)
    sources = {name: (workspace / name).read_bytes() for name in (JDP, DXF)}

    async def ok(name=TOOL, **fields):
        response = await reply(name, **fields)
        test.assertTrue(response["ok"], response)
        return response["result"]

    before = await ok("get_document")
    good = await ok(**ARGS)
    test.assertEqual(good["scope"], "selected_open_chain_geometry_only")
    test.assertEqual(good["source_identity"], "not_verified")
    test.assertEqual(good["machine_acceptance"], "not_assessed")
    test.assertTrue(good["within_tolerance"])
    test.assertIsNone(good["first_excess_segment"])
    test.assertFalse(good["dxf_reversed"])
    test.assertEqual([row["kind"] for row in good["segments"]], ["line", "arc", "line"])
    test.assertEqual(good["segments"][0]["jdp_endpoints_mm"][0], list(FIRST))
    test.assertEqual(good["segments"][2]["dxf_endpoints_mm"][1], list(LAST))
    arc = good["segments"][1]
    for source in ("jdp", "dxf"):
        test.assertAlmostEqual(arc[source]["radius_mm"], 10, places=5)
        test.assertAlmostEqual(arc[source]["start_deg"], -10, places=5)
        test.assertAlmostEqual(arc[source]["sweep_deg"], 20, places=5)
    for jl, dl, reverse, sign in (
        ("JDP_LINE", "R12_BACK", True, 1), ("JDP_BACK", "R12_LINE", True, -1),
        ("JDP_BACK", "R12_BACK", False, -1),
    ):
        same = await ok(**(ARGS | dict(jdp_layer=jl, dxf_layer=dl)))
        test.assertTrue(same["within_tolerance"])
        test.assertEqual(same["dxf_reversed"], reverse)
        test.assertEqual([row["dxf_source_segment"] for row in same["segments"]],
                         [3, 2, 1] if reverse else [1, 2, 3])
        for source in ("jdp", "dxf"):
            test.assertAlmostEqual(same["segments"][1][source]["sweep_deg"], 20 * sign, places=5)
    for dl in ("LONG", "LONG_BACK"):
        other = await ok(**(ARGS | dict(dxf_layer=dl)))
        test.assertFalse(other["within_tolerance"])
        test.assertAlmostEqual(other["segments"][1]["dxf"]["sweep_deg"], -340)
        test.assertEqual(other["first_excess_segment"], 2)
        test.assertAlmostEqual(other["deviation_bound_mm"], 20, places=5)
    moved = await ok(**(ARGS | dict(dxf_layer="SHIFT")))
    test.assertFalse(moved["within_tolerance"])
    test.assertEqual(moved["first_excess_segment"], 1)
    test.assertEqual(moved["segments"][0]["endpoint_deviations_mm"][0], 0.25)
    test.assertAlmostEqual(moved["deviation_bound_mm"], 0.25, places=5)
    gaps = await ok(**(ARGS | dict(jdp_layer="NOISY")))
    test.assertFalse(gaps["within_tolerance"])
    test.assertEqual(gaps["first_excess_segment"], 1)
    test.assertAlmostEqual(gaps["jdp_joint_gaps_mm"][0], 0.00025, places=5)
    test.assertTrue((await ok(**(ARGS | dict(jdp_layer="NOISY",
                                            tolerance_mm=gaps["deviation_bound_mm"]))))["within_tolerance"])

    for fields, code in (
        (dict(dxf_layer="CLOSED"), "COMPARE_OPEN_CHAIN"),
        (dict(dxf_layer="LOOP_OPEN"), "COMPARE_OPEN_CHAIN"),
        (dict(dxf_layer="TAIL"), "COMPARE_OPEN_CHAIN"),
        (dict(dxf_layer="MARK"), "COMPARE_OPEN_CHAIN"),
        (dict(jdp_layer="jdp_line"), "COMPARE_ENTITY_COUNT"),
        (dict(dxf_layer="r12_line"), "COMPARE_ENTITY_COUNT"),
        (dict(dxf_source_unit=None), "UNIT_REQUIRED"),
        (dict(jdp_path="../escaped.jdp"), "PATH_OUTSIDE_WORKSPACE"),
        (dict(dxf_path="../escaped.dxf"), "PATH_OUTSIDE_WORKSPACE"),
        (dict(jdp_path=str(workspace / JDP)), "PATH_OUTSIDE_WORKSPACE"),
        (dict(dxf_path="X:relative-on-drive.dxf"), "PATH_OUTSIDE_WORKSPACE"),
    ):
        result = await reply(TOOL, **(ARGS | fields))
        test.assertFalse(result["ok"], result)
        test.assertEqual(result["error"]["code"], code)
        test.assertNotIn("result", result)
    test.assertEqual(await ok("get_document"), before)
    test.assertEqual({name: (workspace / name).read_bytes() for name in sources}, sources)


class JdpDxfOpenChainTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.dxf = fixtures(self.work)

    def compare(self, **fields):
        return compare_jdp_dxf_open_line_arc_chain(**(
            ARGS | dict(jdp_path=self.work / JDP, dxf_path=self.work / DXF) | fields
        ))

    def denied(self, code):
        with self.assertRaises(WorkbenchError) as error:
            self.compare()
        self.assertEqual(error.exception.code, code)

    def test_command_does_not_modify_input_or_active_project(self):
        command = Commands()
        command.create_line([0, 0], [1, 2], **command.guard())
        project = self.work / "private-synthetic.cad.json"
        command.save_project_as(project, **command.guard())
        saved = project.read_bytes()
        changes = []
        command.on_change = lambda: changes.append(True)

        async def reply(name, **fields):
            try:
                return {"ok": True, "result": command.call_local(name, fields, self.work)}
            except WorkbenchError as error:
                return error_reply(error.code, str(error))

        asyncio.run(exercise_open_chain(self, reply, self.work))
        self.assertEqual(changes, [])
        self.assertEqual(project.read_bytes(), saved)
        self.assertEqual({p.name for p in self.work.iterdir()}, {JDP, DXF, project.name})

    def test_bad_jdp_shapes_unknown_record_and_extra_objects(self):
        path = self.work / JDP
        for opts, code in (
            (dict(closed=True, return_to_start=True), "COMPARE_OPEN_CHAIN"),
            (dict(closed=True), "UNSUPPORTED_GEOMETRY"),
            (dict(return_to_start=True), "COMPARE_OPEN_CHAIN"),
            (dict(gap=0.002), "COMPARE_OPEN_CHAIN"),
            (dict(flip_arc=True), "UNSUPPORTED_GEOMETRY"),
            (dict(full_arc=True), "UNSUPPORTED_GEOMETRY"),
            (dict(degenerate=True), "COMPARE_OPEN_CHAIN"),
        ):
            with self.subTest(opts=opts):
                path.write_bytes(drawing([("JDP_LINE", [composite(**opts)])])[0])
                self.denied(code)
        path.write_bytes(drawing([("JDP_LINE", [composite(), composite()])])[0])
        self.denied("COMPARE_ENTITY_COUNT")
        path.write_bytes(drawing([("JDP_LINE", [composite()]), ("OTHER", [(1, unknown_composite())])])[0])
        self.denied("UNSUPPORTED_GEOMETRY")

    def test_dxf_entire_file_validated_and_no_projection_or_implicit_links(self):
        model = self.dxf.modelspace()
        path = self.work / DXF
        item = model.query('POLYLINE[layer=="R12_LINE"]')[0]
        a, b = item.vertices[:2]
        a0, bulge = a.dxf.location, b.dxf.bulge
        for node, field, value, reset in (
            (a, "location", (a0.x, a0.y, 1e-12), a0), (a, "location", b.dxf.location, a0),
            (a, "flags", 1, 0), (a, "bulge", 0.001, 0), (b, "bulge", 0, bulge),
            (item, "smooth_type", 5, 0),
            (b, "bulge", 1e-15, bulge), (b, "bulge", 1e7, bulge),
        ):
            with self.subTest(field=field, value=value):
                node.dxf.set(field, value)
                self.dxf.saveas(path)
                self.denied("COMPARE_OPEN_CHAIN")
                node.dxf.set(field, reset)
        self.dxf.blocks.new("B").add_line((1, 2), (3, 4))
        extra = model.add_blockref("B", (0, 0), dxfattribs={"layer": "OTHER"})
        self.dxf.saveas(path)
        self.denied("COMPARE_PRIMITIVE")
        model.delete_entity(extra)
        extra = model.add_line((1, 2), (3, 4), dxfattribs={"layer": "R12_LINE"})
        self.dxf.saveas(path)
        self.denied("COMPARE_ENTITY_COUNT")
        model.delete_entity(extra)
        self.dxf.saveas(path)
        rows = path.read_bytes().splitlines()
        i = rows.index(b"$ACADVER") + 3
        path.write_bytes(b"\n".join(rows[:i] + [b"  9", b"$INSUNITS", b" 70", b"4"] + rows[i:]) + b"\n")
        self.assertEqual(self.compare(dxf_source_unit=None)["dxf_source_unit_evidence"], "header")
        path.write_bytes(b"\n".join(rows[:i] + [b"  9", b"$INSUNITS", b" 70", b"1"] + rows[i:]) + b"\n")
        self.denied("UNIT_MISMATCH")
        with path.open("wb") as stream:
            self.dxf.write(stream, fmt="bin")
        self.denied("INVALID_FILE")

    def test_signed_arc_bound_covers_independently_sampled_traversal(self):
        for layer, sweep, shift in (("R12_BACK", 20, 0), ("LONG", -340, 0), ("SHIFT", 20, .25)):
            arc = self.compare(dxf_layer=layer)["segments"][1]
            for i in range(101):
                f = i / 100
                nominal = point(START + 20*f)
                other = point(START + sweep*f, shift=shift)
                self.assertLessEqual(dist(nominal, other), arc["deviation_bound_mm"] + 1e-12)

    def test_strict_mcp_contract(self):
        async def verify():
            server = make_server(self.work)
            schema = next(t.input_schema for t in await server.list_tools() if t.name == TOOL)
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(set(schema["required"]), set(ARGS) - {"dxf_source_unit"})
            command = Commands()
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, name, fields:
                       {"ok": True, "result": command.call_local(name, fields, ws)}) as bridge:
                good = await server.call_tool(TOOL, ARGS)
                self.assertEqual(good.structured_content["result"], self.compare())
                for fields in (dict(tolerance_mm="0.01"), dict(tolerance_mm=False), dict(tolerance_mm=float("inf")),
                               dict(tolerance_mm=0), dict(jdp_path=4), dict(dxf_layer=""),
                               dict(dxf_source_unit="in"), dict(output_path="unused")):
                    with self.subTest(fields=fields), self.assertRaises(ToolError):
                        await server.call_tool(TOOL, ARGS | fields)
                self.assertEqual(bridge.call_count, 1)

        asyncio.run(verify())
