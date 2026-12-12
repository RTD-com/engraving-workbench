"""Numerically independent checks for a three-part mixed depth profile."""

import asyncio
from math import cos, dist, fsum, pi, radians, sin, sqrt, tan
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Circle, Polyline, Vertex
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from engraving.mixed_trace_depth_profile import inspect_mixed_trace
from test_ai_2d_roundtrip import guard
from test_line_depth_profile import anchors

TOOL = "inspect_mixed_trace_engraving_depth_profile"
ERROR = "INVALID_DEPTH_PROFILE_MIXED_TRACE"
P, B, C, Q = (-5, 0), (5, 0), (10, -5), (10, -13)
BULGE = tan(pi / 8)
ORIGIN = [-8, -16]
LENGTH = fsum([10, 5 * pi / 2, 8])
MID = (10 + 5 * pi / 4) / LENGTH
SOURCE, PROJECT = "mixed-traces.dxf", "mixed-traces.cad.json"
SPEC = dict(work_origin_mm=ORIGIN, anchors=anchors((0, 0), (1, 2)))


def trace(points=(P, B, C, Q), bulges=(0, BULGE, 0, 0), closed=False):
    return Polyline(tuple(Vertex(*p, q) for p, q in zip(points, bulges, strict=True)), closed)


def write_traces(path):
    doc = ezdxf.new("R12")
    for layer, shape in (
        ("FORWARD", trace()), ("REVERSE", trace((Q, C, B, P), (0, -BULGE, 0, 0))),
        ("EXTRA_ROOT", trace(((7, -4), B, C, Q))), ("CLOSED", trace(closed=True)),
    ):
        doc.layers.new(layer)
        doc.modelspace().add_polyline2d([(v.x, v.y, v.bulge) for v in shape.vertices], format="xyb",
                                      close=shape.closed, dxfattribs={"layer": layer})
    doc.saveas(path)


async def exercise_mixed_trace_depth(test, request, root):
    async def ok(method, **args):
        response = await request(method, **args)
        test.assertTrue(response["ok"], response)
        return response["result"]

    async def reject(code, **args):
        response = await request(TOOL, **args)
        test.assertFalse(response["ok"], response)
        test.assertEqual(response["error"]["code"], code, response)
        test.assertNotIn("result", response)

    write_traces(root / SOURCE)
    imported = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(await ok("get_document")))
    ids = {}
    for layer in ("FORWARD", "REVERSE", "EXTRA_ROOT", "CLOSED"):
        row, = (await ok("list_entities", layer=layer, **guard(imported)))["entities"]
        ids[layer] = row["id"]
    ids["LINE"] = (await ok("create_line", start_mm=[0, 0], end_mm=[1, 1], **guard(imported)))["entity_id"]
    await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    before = await ok("get_document")
    selection = await ok("get_selection", document_id=before["document_id"])
    cam = await ok("cam_list", document_id=before["document_id"])
    files = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    test.assertIn(PROJECT, files)
    assert before["revision"] > 0
    args = dict(**guard(before), **SPEC, entity_id=ids["FORWARD"], sample_fractions=[MID])
    forward = await ok(TOOL, **args)
    test.assertEqual((forward["scope"], forward["units"], forward["machine_acceptance"], forward["direction"]),
                     ("offline_mixed_trace_engraving_depth_geometry_only", "mm", "not_assessed", "source_vertex_order"))
    test.assertEqual((forward["entity_id"], forward["document_id"], forward["revision"]),
                     (ids["FORWARD"], before["document_id"], before["revision"]))
    test.assertEqual(forward["source_vertices_mm"], [list(p) for p in (P, B, C, Q)])
    test.assertAlmostEqual(forward["total_length_mm"], LENGTH, delta=1e-12)
    vertex = forward["source_vertices"]
    for i, (r, xy, s, anchor_idx) in enumerate(zip(vertex, ([3, 16], [13, 16], [18, 11], [18, 3]),
                                                    (0, 10, fsum([10, 5*pi/2]), LENGTH),
                                                    (0, None, None, 1), strict=True)):
        test.assertEqual(r["work_xy_mm"], xy)
        test.assertEqual((r["source_vertex_index"], r["anchor_index"]), (i, anchor_idx))
        test.assertAlmostEqual(r["distance_mm"], s, delta=1e-12)
        test.assertAlmostEqual(r["depth_mm"], 2*s/LENGTH, delta=1e-12)
    test.assertEqual(forward["anchors"], [vertex[0], vertex[-1]])
    test.assertEqual([(s["source_segment_index"], s["geometry_kind"]) for s in forward["segments"]],
                     [(0, "line"), (1, "arc"), (2, "line")])
    for i, s in enumerate(forward["segments"]):
        test.assertEqual((s["start"], s["end"]), (vertex[i], vertex[i+1]))
        test.assertEqual("arc" in s, i == 1)
    half, = forward["samples"]
    test.assertLess(dist(half["work_xy_mm"], (18-5/sqrt(2), 16-5/sqrt(2))), 1e-12)
    test.assertGreater(dist(half["work_xy_mm"], (15.5, 13.5)), 1)
    test.assertAlmostEqual(half["distance_mm"], 10+5*pi/4, delta=1e-12)
    test.assertAlmostEqual(half["depth_mm"], 2*MID, delta=1e-12)

    # Split at an interior arc anchor and include an exactly shared join.
    # Independently reconstruct each section from its reported circle.
    join = vertex[1]["fraction"]
    split = await ok(TOOL, **(args | {"anchors": anchors((0, 0), (join, .3), (MID, 1.2), (1, 2))}))
    test.assertEqual(split["anchors"][1], split["source_vertices"][1])
    test.assertEqual((split["anchors"][1]["anchor_index"], split["anchors"][1]["source_vertex_index"]), (1, 1))
    arcs = [s for s in split["segments"] if s["geometry_kind"] == "arc"]
    test.assertEqual([s["source_segment_index"] for s in arcs], [1, 1])
    for s in arcs:
        arc = s["arc"]
        test.assertLess(dist(arc["center_mm"], (18, 16)), 1e-12)
        test.assertAlmostEqual(arc["radius_mm"], 5, delta=1e-12)
        test.assertAlmostEqual(arc["sweep_deg"], 45, delta=1e-12)
        test.assertAlmostEqual(s["end"]["distance_mm"] - s["start"]["distance_mm"], 5*pi/4, delta=1e-12)
        for key, angle in (("start", arc["start_deg"]), ("end", arc["end_unwrapped_deg"])):
            xy = (18 + 5*cos(radians(angle)), 16 + 5*sin(radians(angle)))
            test.assertLess(dist(s[key]["work_xy_mm"], xy), 1e-12)

    reverse = await ok(TOOL, **(args | {"entity_id": ids["REVERSE"], "sample_fractions": [1-MID]}))
    test.assertEqual(reverse["source_vertices_mm"], [list(p) for p in (Q, C, B, P)])
    test.assertAlmostEqual(reverse["segments"][1]["arc"]["sweep_deg"], -90, delta=1e-12)
    test.assertLess(dist(reverse["samples"][0]["work_xy_mm"], half["work_xy_mm"]), 1e-12)
    test.assertAlmostEqual(reverse["samples"][0]["depth_mm"], 2 - half["depth_mm"], delta=1e-12)

    for expected, bad in ((ERROR, dict(entity_id=ids["EXTRA_ROOT"])),
                          ("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", dict(entity_id=ids["CLOSED"])),
                          ("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", dict(entity_id=ids["LINE"])),
                          ("INVALID_DEPTH_PROFILE", dict(anchors=anchors((0, 0), (join+1e-9, .5), (1, 2)))),
                          ("STALE_DOCUMENT", dict(expected_revision=before["revision"]-1))):
        with test.subTest(bad=bad):
            await reject(expected, **(args | bad))
    test.assertEqual(await ok("get_document"), before)
    test.assertEqual(await ok("get_selection", document_id=before["document_id"]), selection)
    test.assertEqual(await ok("cam_list", document_id=before["document_id"]), cam)
    test.assertEqual({p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}, files)


class MixedTraceDepthProfileTests(unittest.TestCase):
    def test_true_segments_depth_joins_and_read_only_contract(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            commands, server = Commands(), make_server(root)

            def local(ws, name, args):
                try:
                    return {"ok": True, "result": commands.call_local(name, args, ws)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(name, **args):
                return (await server.call_tool(name, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_mixed_trace_depth(self, request, root))

    def test_proves_extra_circle_root_or_line_intersection(self):
        cases = (
            (trace(((7, -4), B, C, Q)), "额外相交"),
            (trace(((7-1e-8, -4+2e-8), B, C, Q)), "边界不确定"),
            (trace(((5, 5), B, C, Q)), "相切"),
            (trace(((-10, -4), B, C, (-10, 5))), "非相邻直段"),
            (trace((P, B, C, P)), "重复"),
        )
        for shape, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(WorkbenchError, reason) as ctx:
                inspect_mixed_trace(shape, **SPEC)
            self.assertEqual(ctx.exception.code, ERROR)
        # Two intersections with the support circle are not necessarily two
        # intersections with the chosen arc; this leg crosses the complementary arc.
        positive = inspect_mixed_trace(trace(((13, 4), B, C, Q)), **SPEC)
        self.assertAlmostEqual(positive["segments"][1]["arc"]["sweep_deg"], 90, delta=1e-12)

    def test_major_arc_is_not_shortened_and_invalid_geometry_is_rejected(self):
        major = inspect_mixed_trace(trace(((-5, 2), B, C, (12, -13)), (0, tan(3*pi/8), 0, 0)), **SPEC)
        arc = major["segments"][1]["arc"]
        self.assertAlmostEqual(arc["sweep_deg"], 270, delta=1e-12)
        self.assertLess(dist(arc["center_mm"], (13, 11)), 1e-12)
        bad = (
            (Circle((0, 0), 5), "UNSUPPORTED_DEPTH_PROFILE_GEOMETRY"),
            (trace(closed=True), "UNSUPPORTED_DEPTH_PROFILE_GEOMETRY"),
            (trace((P, B, C), (0, BULGE, 0)), "UNSUPPORTED_DEPTH_PROFILE_GEOMETRY"),
            (trace(bulges=(BULGE, 0, 0, 0)), "UNSUPPORTED_DEPTH_PROFILE_GEOMETRY"),
            (trace(bulges=(0, BULGE, 0, .00001)), "UNSUPPORTED_DEPTH_PROFILE_GEOMETRY"),
            (trace(bulges=(0, 1e-15, 0, 0)), ERROR),
            (trace(bulges=(0, 1e9, 0, 0)), ERROR),
            (trace(bulges=(0, float("nan"), 0, 0)), "INVALID_ARGUMENT"),
            (trace((P, B, C, (10, -1_000_001))), "INVALID_ARGUMENT"),
        )
        for shape, code in bad:
            with self.subTest(shape=shape), self.assertRaises(WorkbenchError) as ctx:
                inspect_mixed_trace(shape, **SPEC)
            self.assertEqual(ctx.exception.code, code)

    def test_strict_schema_prevents_unknown_fields_and_nonfinite_values(self):
        async def exercise():
            server = make_server(Path("."))
            tool = next(x for x in await server.list_tools() if x.name == TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            args = dict(document_id="current", expected_revision=0, entity_id="trace", **SPEC)
            for bad in (dict(sample_fractions=[1.01]), dict(expected_revision=True), dict(work_origin_mm=[0, "1"]),
                        dict(anchors=anchors((0, 0), (1, float("inf")))), dict(reverse=True),
                        dict(anchors=[SPEC["anchors"][0] | {"speed": 1}, SPEC["anchors"][-1]])):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await server.call_tool(TOOL, args | bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
