"""Depth preview must never skip real vertices or turn a corner into a chord."""

import asyncio
from math import dist, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Polyline, Vertex
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from engraving.polyline_depth_profile import MAX_DEPTH_POLYLINE_VERTICES, inspect_polyline
from test_ai_2d_roundtrip import guard
from test_line_depth_profile import anchors


TOOL = "inspect_polyline_engraving_depth_profile"
VERTICES = [[-10, -5], [2, 0], [2, 12]]
PROJECT = "corner-depth.cad.json"
SPEC = dict(work_origin_mm=[-12, -10], anchors=anchors((0, 0), (.4, 1), (.8, 1.4), (1, .2)),
            sample_fractions=[0, .2, .52, .6, .9, 1])


async def exercise_polyline_depth(test, request, root):
    async def ok(name, **fields):
        reply = await request(name, **fields)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, args):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        test.assertNotIn("result", reply)

    async def create(vertices, **options):
        doc = await ok("get_document")
        return (await ok("create_polyline", vertices_mm=vertices, **guard(doc), **options))["entity_id"]

    forward = await create(VERTICES)
    reverse = await create(list(reversed(VERTICES)))
    curved = await create([[-10, -5, .2], [2, 0], [2, 12]])
    closed = await create(VERTICES, closed=True)
    intersecting = await create([[0, 0], [8, 8], [8, 0], [0, 8]])
    original = await ok("get_document")
    await ok("save_project_as", path=PROJECT, **guard(original))
    before = await ok("get_document")
    selection = await ok("get_selection", document_id=before["document_id"])
    operations = await ok("cam_list", document_id=before["document_id"])
    files = {f.name: f.read_bytes() for f in root.iterdir() if f.is_file()}
    test.assertIn(PROJECT, files)
    args = dict(**guard(before), entity_id=forward, **SPEC)

    report = await ok(TOOL, **args)
    test.assertEqual((report["scope"], report["direction"], report["units"], report["machine_acceptance"]),
                     ("offline_polyline_engraving_depth_geometry_only", "source_vertex_order", "mm", "not_assessed"))
    test.assertEqual((report["entity_id"], report["document_id"], report["revision"],
                      report["source_vertices_mm"], report["total_length_mm"], report["max_depth_mm"]),
                     (forward, before["document_id"], before["revision"], VERTICES, 25, 1.4))
    test.assertEqual([r["distance_mm"] for r in report["source_vertices"]], [0, 13, 25])
    corner = report["source_vertices"][1]
    test.assertEqual((corner["fraction"], corner["work_xy_mm"], corner["source_vertex_index"], corner["anchor_index"]),
                     (.52, [14, 10], 1, None))
    test.assertAlmostEqual(corner["depth_mm"], 1.12, delta=1e-12)
    sections = report["segments"]
    test.assertEqual([r["source_segment_index"] for r in sections], [0, 0, 1, 1])
    test.assertEqual(sections[1]["end"], corner)
    test.assertEqual(sections[2]["start"], corner)
    test.assertEqual([sec["end"]["distance_mm"] for sec in sections], [10, 13, 20, 25])
    test.assertAlmostEqual(sum(dist(s["start"]["work_xy_mm"], s["end"]["work_xy_mm"]) for s in sections), 25)
    for r, xy, depth, distance in zip(report["samples"],
            [[2, 5], [2+60/13, 5+25/13], [14, 10], [14, 12], [14, 19.5], [14, 22]],
            [0, .5, 1.12, 1.2, .8, .2], [0, 5, 13, 15, 22.5, 25], strict=True):
        test.assertLess(dist(r["work_xy_mm"], xy), 1e-12)
        test.assertAlmostEqual(r["depth_mm"], depth, delta=1e-12)
        test.assertAlmostEqual(r["distance_mm"], distance, delta=1e-12)
        test.assertNotIn("motion", r)

    merged = await ok(TOOL, **(args | {"anchors": anchors((0, 0), (.52, 2), (1, 0))}))
    test.assertEqual(len(merged["segments"]), 2)
    both = merged["anchors"][1]
    test.assertEqual((both["source_vertex_index"], both["anchor_index"], both["depth_mm"]), (1, 1, 2))
    test.assertEqual(merged["source_vertices"][1], both)
    test.assertEqual(merged["samples"][2], both)
    test.assertEqual(merged["segments"][0]["end"], both)

    backward = await ok(TOOL, **(args | {"entity_id": reverse, "sample_fractions": [0, .48, 1]}))
    test.assertEqual([r["fraction"] for r in backward["source_vertices"]], [0, .48, 1])
    test.assertEqual([r["work_xy_mm"] for r in backward["samples"]], [[14, 22], [14, 10], [2, 5]])
    test.assertAlmostEqual(backward["samples"][1]["depth_mm"], 1.08, delta=1e-12)

    for code, change in (
        ("STALE_DOCUMENT", dict(expected_revision=before["revision"]-1)),
        ("INVALID_DEPTH_PROFILE", dict(anchors=anchors((0, 0), (nextafter(.52, 1), 2), (1, 0)))),
        ("INVALID_DEPTH_PROFILE", dict(anchors=anchors((0, 0), (.52, 1), (.52, 2), (1, 0)))),
        ("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", dict(entity_id=curved)),
        ("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", dict(entity_id=closed)),
        ("INVALID_DEPTH_PROFILE_POLYLINE", dict(entity_id=intersecting)),
    ):
        with test.subTest(change=change):
            await reject(code, args | change)

    test.assertEqual(await ok("get_document"), before)
    test.assertEqual(await ok("get_selection", document_id=before["document_id"]), selection)
    test.assertEqual(await ok("cam_list", document_id=before["document_id"]), operations)
    test.assertEqual({f.name: f.read_bytes() for f in root.iterdir() if f.is_file()}, files)


def polyline(points):
    return Polyline(tuple(Vertex(*p) for p in points))


class PolylineDepthProfileTests(unittest.TestCase):
    def test_analytic_turns_retain_xy_depth_and_both_identities(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            commands, server = Commands(), make_server(root)

            def local(ws, name, params):
                try:
                    return {"ok": True, "result": commands.call_local(name, params, ws)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(name, **params):
                return (await server.call_tool(name, params)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_polyline_depth(self, request, root))

    def test_real_open_simple_geometry_only(self):
        code = "INVALID_DEPTH_PROFILE_POLYLINE"
        cases = [
            ([(0, 0), (4, 0), (4, 4), (0, 0)], code),
            ([(0, 0), (4, 0), (3, 0)], code),
            ([(0, 0), (4, 0), (3, 2), (3, 0)], code),
            ([(0, 0), (4, 4), (4, 0), (0, 4)], code),
            ([(0, 0), (4, 4), (4+1e-8, 4+1e-8), (5, 8)], code),
            ([(i, 0) for i in range(MAX_DEPTH_POLYLINE_VERTICES+1)], code),
            ([(0, 0), (4, 4), (3, 8, .1)], "UNSUPPORTED_DEPTH_PROFILE_GEOMETRY"),
        ]
        fields = dict(work_origin_mm=[0, 0], anchors=anchors((0, 1), (1, 1)))
        for points, error in cases:
            with self.subTest(points=points), self.assertRaises(WorkbenchError) as exc:
                inspect_polyline(polyline(points), **fields)
            self.assertEqual(exc.exception.code, error)
        straight = inspect_polyline(polyline([(0, 0), (4, 0), (8, 0)]), **fields)
        self.assertEqual(len(straight["segments"]), 2)
        self.assertEqual(straight["segments"][0]["end"]["work_xy_mm"], [4, 0])

    def test_typed_schema_rejects_unknown_and_non_numeric_inputs(self):
        async def exercise():
            server = make_server(Path("."))
            spec = next(x for x in await server.list_tools() if x.name == TOOL).input_schema
            self.assertFalse(spec["additionalProperties"])
            args = dict(document_id="current", expected_revision=0, entity_id="shape", **SPEC)
            for changed in (dict(sample_fractions=[1.1]), dict(expected_revision=False),
                            dict(work_origin_mm=[0, "1"]), dict(anchors=anchors((0, 0), (1, True))),
                            dict(anchors=[SPEC["anchors"][0] | {"speed": 1}, SPEC["anchors"][-1]]),
                            dict(smoothing=True)):
                with self.subTest(changed=changed), self.assertRaises(ToolError):
                    await server.call_tool(TOOL, args | changed)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
