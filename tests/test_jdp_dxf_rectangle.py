"""Independent 100 x 60 mm R5 synthetic profiles, no proprietary fixture."""

import asyncio
from math import dist, pi, sqrt
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.jdp_dxf_rectangle import compare_jdp_dxf_rounded_rectangle
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_jdp_preflight import drawing, unknown_composite

TOOL = "compare_jdp_dxf_rounded_rectangle"
JDP, DXF = "rounded-source.jdp", "rounded-reference.dxf"
ARGS = dict(jdp_path=JDP, dxf_path=DXF, jdp_layer="JDP_R5", dxf_layer="R12_R5",
            tolerance_mm=0.00001, dxf_source_unit="mm")


def vertices(x=-30, y=-20, r=5):
    return ((x+r, y), (x+100-r, y), (x+100, y+r), (x+100, y+60-r),
            (x+100-r, y+60), (x+r, y+60), (x, y+60-r), (x, y+r))


def composite(*, closed=True, reverse=False, rotate=0, line_shortening=0, wrong_center=0, wrong_angle=0):
    points = vertices()
    centers = ((65, -15), (65, 35), (-25, 35), (-25, -15))
    records = []
    for i in range(8):
        a, b = points[i], points[(i + 1) % 8]
        if i % 2:
            j = i // 2
            x, y = centers[j]
            first, last = (j-1) * pi/2, j * pi/2
            if reverse:
                first, last = last, first
            if i == 1:
                x += wrong_center
                last += wrong_angle
            records.append(pack("<H5f", 5, x, y, 5, first, last))
        else:
            if i == 0:
                b = (b[0]-line_shortening, b[1])
            if reverse:
                a, b = b, a
            records.append(pack("<HHffHffH", 1, 2, *a, 0, *b, 0))
    if reverse:
        records.reverse()
    return 1, pack("<II", int(closed), len(records)) + b"".join(records[rotate:] + records[:rotate])


def dxf_rows(x=-30, y=-20, r=5, reverse=False, rotate=0):
    points = vertices(x, y, r)
    bulge = sqrt(2) - 1
    if reverse:
        rows = [(*points[i], -bulge if i % 2 == 0 else 0) for i in range(7, -1, -1)]
    else:
        rows = [(*p, bulge if i % 2 else 0) for i, p in enumerate(points)]
    return rows[rotate:] + rows[:rotate]


def fixtures(workspace):
    (workspace / JDP).write_bytes(drawing([
        ("JDP_R5", [composite()]), ("REVERSED", [composite(reverse=True, rotate=3)]),
        ("SMALL_GAP", [composite(line_shortening=0.00025)]),
    ])[0])
    dxf = ezdxf.new("R12")
    model = dxf.modelspace()
    for layer, kwargs in (
        ("R12_R5", {}), ("SHIFTED", {"x": -29.75}), ("R12_R6", {"r": 6}),
        ("ROTATED_ORDER", {"rotate": 3}), ("REVERSED", {"reverse": True, "rotate": 2}),
        ("OPEN", {}),
    ):
        model.add_polyline2d(dxf_rows(**kwargs), format="xyb", close=layer != "OPEN",
                             dxfattribs={"layer": layer})
    model.add_line((0, 0), (1, 1), dxfattribs={"layer": "MARK"})
    dxf.saveas(workspace / DXF)
    return dxf


async def exercise_rounded_rectangle_comparison(test, reply, workspace):
    fixtures(workspace)
    stored = {name: (workspace / name).read_bytes() for name in (JDP, DXF)}

    async def ok(name=TOOL, **fields):
        response = await reply(name, **fields)
        test.assertTrue(response["ok"], response)
        return response["result"]

    state = await ok("get_document")
    base = await ok(**ARGS)
    test.assertTrue(base["within_tolerance"])
    test.assertEqual(base["scope"], "selected_rounded_rectangle_geometry_only")
    test.assertEqual(base["dxf_bounds_mm"],
                     dict(min_x=-30, min_y=-20, max_x=70, max_y=40, width=100, height=60))
    test.assertEqual(base["jdp_bounds_mm"], base["dxf_bounds_mm"])
    test.assertEqual([s["kind"] for s in base["segments"]], ["line", "arc"] * 4)
    test.assertEqual([s["segment"] for s in base["segments"]],
                     ["bottom", "bottom_right", "right", "top_right",
                      "top", "top_left", "left", "bottom_left"])
    test.assertEqual(base["segments"][0]["jdp_endpoints_mm"], [[-25.0, -20.0], [65.0, -20.0]])
    for row, center in zip(base["segments"][1::2], ((65,-15),(65,35),(-25,35),(-25,-15)), strict=True):
        test.assertEqual(row["jdp"]["center_mm"], list(center))
        test.assertEqual(row["jdp"]["radius_mm"], 5)
        test.assertAlmostEqual(row["jdp"]["sweep_deg"], 90, places=5)

    for changed in ({"dxf_layer": "ROTATED_ORDER"}, {"dxf_layer": "REVERSED"},
                    {"jdp_layer": "REVERSED", "dxf_layer": "ROTATED_ORDER"}):
        same = await ok(**(ARGS | changed))
        test.assertTrue(same["within_tolerance"])
        test.assertLess(same["deviation_bound_mm"], 0.00001)
    moved = await ok(**(ARGS | {"dxf_layer": "SHIFTED"}))
    test.assertFalse(moved["within_tolerance"])
    test.assertEqual(moved["dxf_bounds_mm"]["width"], 100)
    test.assertEqual(moved["segments"][0]["deviation_bound_mm"], 0.25)
    test.assertGreaterEqual(moved["deviation_bound_mm"], 0.25)
    larger = await ok(**(ARGS | {"dxf_layer": "R12_R6"}))
    test.assertFalse(larger["within_tolerance"])
    test.assertEqual(larger["dxf_bounds_mm"], base["dxf_bounds_mm"])
    test.assertAlmostEqual(larger["segments"][1]["dxf"]["radius_mm"], 6, places=10)

    # The legacy import joins away tiny gaps; comparing the original decoded
    # segment must still report its displaced line endpoint.
    gap = await ok(**(ARGS | {"jdp_layer": "SMALL_GAP"}))
    test.assertFalse(gap["within_tolerance"])
    test.assertAlmostEqual(gap["jdp_max_joint_gap_mm"], 0.00025, places=5)
    test.assertAlmostEqual(gap["segments"][0]["deviation_bound_mm"], 0.00025, places=5)
    test.assertLess(gap["segments"][1]["deviation_bound_mm"], 0.00001)
    boundary = await ok(**(ARGS | {"jdp_layer": "SMALL_GAP", "tolerance_mm": gap["deviation_bound_mm"]}))
    test.assertTrue(boundary["within_tolerance"])

    for changed, code in (
        ({"dxf_layer": "OPEN"}, "COMPARE_ROUNDED_RECTANGLE"),
        ({"dxf_layer": "MARK"}, "COMPARE_ROUNDED_RECTANGLE"),
        ({"jdp_layer": "jdp_r5"}, "COMPARE_ENTITY_COUNT"),
        ({"dxf_source_unit": None}, "UNIT_REQUIRED"),
        ({"jdp_path": "../escape.jdp"}, "PATH_OUTSIDE_WORKSPACE"),
        ({"dxf_path": "../escape.dxf"}, "PATH_OUTSIDE_WORKSPACE"),
    ):
        bad = await reply(TOOL, **(ARGS | changed))
        test.assertFalse(bad["ok"], bad)
        test.assertEqual(bad["error"]["code"], code)
        test.assertNotIn("result", bad)
    test.assertEqual(await ok("get_document"), state)
    test.assertEqual({name: (workspace / name).read_bytes() for name in stored}, stored)


class JdpDxfRectangleTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.dxf = fixtures(self.work)

    def compare(self, **overrides):
        request = ARGS | dict(jdp_path=self.work / JDP, dxf_path=self.work / DXF)
        return compare_jdp_dxf_rounded_rectangle(**(request | overrides))

    def denied(self, expected, **overrides):
        with self.assertRaises(WorkbenchError) as chosen:
            self.compare(**overrides)
        self.assertEqual(chosen.exception.code, expected)

    def test_runtime_geometry_and_project_stays_unchanged(self):
        command = Commands()
        command.create_line([0, 0], [1, 1], **command.guard())
        project = self.work / "unchanged.cad.json"
        command.save_project_as(project, **command.guard())
        saved = project.read_bytes()
        changes = []
        command.on_change = lambda: changes.append(True)

        async def reply(name, **fields):
            try:
                return {"ok": True, "result": command.call_local(name, fields, self.work)}
            except WorkbenchError as error:
                return error_reply(error.code, str(error))

        asyncio.run(exercise_rounded_rectangle_comparison(self, reply, self.work))
        self.assertEqual(changes, [])
        self.assertEqual(project.read_bytes(), saved)
        self.assertEqual({p.name for p in self.work.iterdir()}, {JDP, DXF, project.name})

    def test_jdp_all_records_and_real_arc_parameters_are_retained(self):
        path = self.work / JDP
        for parameter in ({"closed": False}, {"line_shortening": 0.002}, {"wrong_center": 0.01},
                          {"wrong_angle": 5e-5}):
            with self.subTest(parameter=parameter):
                path.write_bytes(drawing([("JDP_R5", [composite(**parameter)])])[0])
                self.denied("COMPARE_ROUNDED_RECTANGLE")
        path.write_bytes(drawing([("JDP_R5", [composite(wrong_center=0.00025)])])[0])
        result = self.compare()
        self.assertFalse(result["within_tolerance"])
        self.assertAlmostEqual(result["segments"][1]["center_deviation_mm"], 0.00025, places=5)
        self.assertAlmostEqual(result["segments"][1]["jdp"]["center_mm"][0], 65.00025, places=5)
        path.write_bytes(drawing([("JDP_R5", [composite(), composite()])])[0])
        self.denied("COMPARE_ENTITY_COUNT")
        data, pointers = drawing([("JDP_R5", [composite()]), ("OTHER", [(1, unknown_composite())])])
        path.write_bytes(data)
        self.denied("UNSUPPORTED_GEOMETRY")
        pack_into("<I", data, pointers[-1] + 4, len(data) + 1)
        path.write_bytes(data)
        self.denied("INVALID_FILE")

    def test_surface_fit_marker_rejected_even_on_unselected_polyline(self):
        command = Commands()
        before = command.get_document()
        for layer in ("R12_R5", "SHIFTED"):
            with self.subTest(layer=layer):
                item = self.dxf.modelspace().query(f'POLYLINE[layer=="{layer}"]')[0]
                # Group 75 is independent of the closed bit in group 70.
                item.dxf.smooth_type = 6
                self.dxf.saveas(self.work / DXF)
                item.dxf.smooth_type = 0
                saved = {p.name: p.read_bytes() for p in self.work.iterdir()}
                with self.assertRaises(WorkbenchError) as error:
                    command.call_local(TOOL, ARGS, self.work)
                self.assertEqual(error.exception.code, "COMPARE_ROUNDED_RECTANGLE")
                self.assertEqual(command.get_document(), before)
                self.assertEqual({p.name: p.read_bytes() for p in self.work.iterdir()}, saved)
                self.dxf.saveas(self.work / DXF)
                self.assertTrue(command.call_local(TOOL, ARGS, self.work)["within_tolerance"])

    def test_dxf_malformed_or_wrong_topology_is_not_fixed(self):
        path = self.work / DXF
        model = self.dxf.modelspace()
        item = model.query('POLYLINE[layer=="R12_R5"]')[0]
        a, b = item.vertices[0], item.vertices[1]
        a0, b0, bulge = a.dxf.location, b.dxf.location, b.dxf.bulge
        for vertex, key, invalid, reset in (
            (b, "bulge", 0, bulge), (b, "bulge", 0.35, bulge), (b, "bulge", -bulge, bulge),
            (a, "location", b0, a0), (b, "location", (b0.x, b0.y + 0.01, 0), b0),
            (a, "location", (a0.x, a0.y, 1e-12), a0), (a, "flags", 1, 0),
        ):
            with self.subTest(key=key, value=invalid):
                vertex.dxf.set(key, invalid)
                self.dxf.saveas(path)
                self.denied("COMPARE_ROUNDED_RECTANGLE")
                vertex.dxf.set(key, reset)
        # Even an unselected INSERT must not be expanded or silently ignored.
        self.dxf.blocks.new("B").add_line((0, 0), (3, 4))
        insert = model.add_blockref("B", (0, 0), dxfattribs={"layer": "OTHER"})
        self.dxf.saveas(path)
        self.denied("COMPARE_PRIMITIVE")
        model.delete_entity(insert)
        paper = self.dxf.layout().add_line((0, 0), (3, 4))
        self.dxf.saveas(path)
        self.denied("COMPARE_PRIMITIVE")
        self.dxf.layout().delete_entity(paper)
        multi = model.add_polyline2d(dxf_rows(), format="xyb", close=True, dxfattribs={"layer": "R12_R5"})
        self.dxf.saveas(path)
        self.denied("COMPARE_ENTITY_COUNT")
        model.delete_entity(multi)
        self.dxf.saveas(path)
        lines = path.read_bytes().splitlines()
        offset = lines.index(b"$ACADVER") + 3
        path.write_bytes(b"\n".join(lines[:offset] + [b"  9", b"$INSUNITS", b" 70", b"1"] + lines[offset:]) + b"\n")
        self.denied("UNIT_MISMATCH")
        path.write_bytes(b"\n".join(lines)[:300])
        self.denied("INVALID_FILE")

    def test_strict_mcp_rejects_extra_keys_and_wrong_types(self):
        command = Commands()

        async def verify():
            server = make_server(self.work)
            schema = next(t.input_schema for t in await server.list_tools() if t.name == TOOL)
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(set(schema["required"]), set(ARGS) - {"dxf_source_unit"})
            with patch("engraving.mcp_bridge.request_tool", side_effect=lambda ws, n, args:
                       {"ok": True, "result": command.call_local(n, args, ws)}) as bridge:
                good = await server.call_tool(TOOL, ARGS)
                self.assertEqual(good.structured_content["result"], self.compare())
                for fields in ({"tolerance_mm": "0.001"}, {"tolerance_mm": False}, {"tolerance_mm": float("inf")},
                               {"tolerance_mm": 0}, {"output_path": "x"}, {"dxF_path": "x"},
                               {"jdp_path": 5}, {"dxf_layer": ""}, {"dxf_source_unit": "in"}):
                    with self.subTest(fields=fields), self.assertRaises(ToolError):
                        await server.call_tool(TOOL, ARGS | fields)
                self.assertEqual(bridge.call_count, 1)

        asyncio.run(verify())

    def test_shift_bound_covers_independent_nominal_points(self):
        result = self.compare(dxf_layer="SHIFTED")
        # ARC endpoint values and conservative bound derive from distinct inputs;
        # check the known translation at the analytic 45-degree points too.
        from math import cos, sin
        for i, row in enumerate(result["segments"][1::2]):
            cx, cy = row["jdp"]["center_mm"]
            theta = (i - 0.5) * pi / 2
            jdp_point = (cx + 5*cos(theta), cy + 5*sin(theta))
            dxf_point = (jdp_point[0] + 0.25, jdp_point[1])
            self.assertLessEqual(dist(jdp_point, dxf_point), row["deviation_bound_mm"] + 1e-12)
