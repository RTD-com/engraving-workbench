"""Analytic, revision-bound 2D depth geometry through typed commands and MCP."""

import asyncio
from math import dist, isfinite, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Line
from engraving.line_depth_profile import MAX_DEPTH_ANCHORS, MAX_DEPTH_SAMPLES, MIN_SPACING_MM, inspect_line
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard

TOOL = "inspect_line_engraving_depth_profile"
A, B = [-10, -5], [14, 13]
ORIGIN = [-12, -10]
PROJECT = "depth-reference.cad.json"


def anchors(*pairs):
    return [dict(fraction=t, depth_mm=d) for t, d in pairs]


SPEC = dict(work_origin_mm=ORIGIN, anchors=anchors((0, 0), (.25, 1.2), (.75, 1.2), (1, .2)),
            sample_fractions=[0, .125, .25, .5, .71, .75, .875, 1])


async def exercise_line_depth(test, request, root):
    async def ok(name, **fields):
        reply = await request(name, **fields)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, args):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        test.assertNotIn("result", reply)

    async def line(a, b):
        current = await ok("get_document")
        return (await ok("create_line", start_mm=a, end_mm=b, **guard(current)))["entity_id"]

    forward = await line(A, B)
    reverse = await line(B, A)
    current = await ok("get_document")
    wrong_shape = (await ok("create_circle", center_mm=[0, 0], radius_mm=1, **guard(current)))["entity_id"]
    tiny = await line([0, 0], [1e-8, 0])
    current = await ok("get_document")
    await ok("save_project_as", path=PROJECT, **guard(current))
    before = await ok("get_document")
    recorded = {f.name: f.read_bytes() for f in root.iterdir() if f.is_file()}
    test.assertIn(PROJECT, recorded)
    selection_before = await ok("get_selection", document_id=before["document_id"])
    cam_before = await ok("cam_list", document_id=before["document_id"])

    args = dict(entity_id=forward, **guard(before), **SPEC)
    report = await ok(TOOL, **args)
    test.assertEqual((report["scope"], report["machine_acceptance"], report["units"], report["direction"]),
                     ("offline_line_engraving_depth_geometry_only", "not_assessed", "mm", "source_start_to_end"))
    test.assertEqual((report["entity_id"], report["document_id"], report["revision"]),
                     (forward, before["document_id"], before["revision"]))
    test.assertEqual((report["source_endpoints_mm"], report["work_origin_mm"], report["total_length_mm"],
                      report["min_depth_mm"], report["max_depth_mm"]), ([A, B], ORIGIN, 30, 0, 1.2))
    test.assertEqual((report["profile_interpolation"], report["depth_reference"]),
                     ("piecewise_linear", "nonnegative_below_surface"))
    test.assertEqual([r["fraction"] for r in report["samples"]], SPEC["sample_fractions"])

    selected = {r["fraction"]: r for r in report["samples"]}
    for t, distance_mm, point_mm, depth in (
        (0, 0, [2, 5], 0), (.125, 3.75, [5, 7.25], .6),
        (.25, 7.5, [8, 9.5], 1.2), (.5, 15.0, [14, 14], 1.2),
        (.75, 22.5, [20, 18.5], 1.2), (.875, 26.25, [23, 20.75], .7),
        (1, 30, [26, 23], .2),
    ):
        row = selected[t]
        test.assertEqual(row["work_xy_mm"], point_mm)
        test.assertEqual(row["distance_mm"], distance_mm)
        test.assertAlmostEqual(row["depth_mm"], depth, delta=1e-12)
        test.assertNotIn("motion", row)
    test.assertEqual(selected[.71]["depth_mm"], 1.2)
    test.assertEqual(report["anchors"], [selected[t] for t in (0, .25, .75, 1)])
    test.assertEqual(report["segments"], [dict(segment_index=i, start=a, end=b) for i, (a, b)
                                         in enumerate(zip(report["anchors"], report["anchors"][1:]))])

    reverse_report = await ok(TOOL, **(args | {"entity_id": reverse}))
    test.assertEqual(reverse_report["source_endpoints_mm"], [B, A])
    test.assertEqual(reverse_report["samples"][0]["work_xy_mm"], [26, 23])
    test.assertEqual(reverse_report["samples"][1]["work_xy_mm"], [23, 20.75])
    test.assertEqual(reverse_report["samples"][-1]["work_xy_mm"], [2, 5])
    test.assertEqual([r["depth_mm"] for r in reverse_report["samples"]],
                     [r["depth_mm"] for r in report["samples"]])

    constant = await ok(TOOL, **(args | {"anchors": anchors((0, 0), (1, 0)), "sample_fractions": None}))
    test.assertEqual((constant["max_depth_mm"], constant["min_depth_mm"], constant["samples"]), (0, 0, []))
    for index, code, changed in (
        ("stale", "STALE_DOCUMENT", dict(expected_revision=before["revision"]-1)),
        ("other-document", "STALE_DOCUMENT", dict(document_id="other")),
        ("wrong-kind", "UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", dict(entity_id=wrong_shape)),
        ("missing-entity", "UNKNOWN_ENTITY", dict(entity_id="not-present")),
        ("tiny", "DEGENERATE_DEPTH_PROFILE_LINE", dict(entity_id=tiny)),
        ("interior-only", "INVALID_DEPTH_PROFILE", dict(anchors=anchors((.05, 1), (1, 2)))),
        ("repeated", "INVALID_DEPTH_PROFILE", dict(anchors=anchors((0, 0), (.25, 1), (.25, 1), (1, 0)))),
        ("reordered", "INVALID_DEPTH_PROFILE", dict(anchors=anchors((0, 0), (.75, 1), (.25, 1), (1, 0)))),
        ("near", "INVALID_DEPTH_PROFILE", dict(anchors=anchors((0, 0), (1e-10, 1), (1, 0)))),
        ("samples", "INVALID_DEPTH_PROFILE", dict(sample_fractions=[.5, .1])),
    ):
        with test.subTest(case=index):
            await reject(code, args | changed)

    test.assertEqual(await ok("get_document"), before)
    test.assertEqual(await ok("get_selection", document_id=before["document_id"]), selection_before)
    test.assertEqual(await ok("cam_list", document_id=before["document_id"]), cam_before)
    test.assertEqual({f.name: f.read_bytes() for f in root.iterdir() if f.is_file()}, recorded)


class LineDepthProfileTests(unittest.TestCase):
    def test_falling_depth_stays_positive_until_the_zero_anchor(self):
        t = nextafter(1., 0.)
        profile = inspect_line(Line(tuple(A), tuple(B)), work_origin_mm=ORIGIN,
                               anchors=anchors((0, 1), (.3, 1), (1, 0)), sample_fractions=[t])
        self.assertEqual(profile["samples"][0]["depth_mm"], (1 - t) / .7)
        self.assertEqual(profile["anchors"][-1]["depth_mm"], 0)

    def test_analytic_depth_through_mcp_and_no_writes(self):
        with TemporaryDirectory() as folder:
            ws = Path(folder).resolve()
            command, server = Commands(), make_server(ws)

            def local(workspace, name, args):
                try:
                    return {"ok": True, "result": command.call_local(name, args, workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(name, **inputs):
                return (await server.call_tool(name, inputs)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_line_depth(self, request, ws))

    def test_mcp_schema_rejects_nonfinite_oversize_unknown_and_coercion(self):
        async def exercise():
            server = make_server(Path("."))
            tool = next(t for t in await server.list_tools() if t.name == TOOL)
            self.assertIs(tool.input_schema["additionalProperties"], False)
            valid = dict(document_id="known", expected_revision=0, entity_id="line", **SPEC)
            for bad in [
                dict(anchors=anchors((0, True), (1, 0))), dict(anchors=anchors((0, "1"), (1, 0))),
                dict(anchors=anchors((0, -1), (1, 1))), dict(anchors=anchors((0, 1e7), (1, 1))),
                dict(anchors=[{"fraction": 0, "depth_mm": 1, "speed": 100}, SPEC["anchors"][-1]]),
                dict(anchors=[SPEC["anchors"][0]] * (MAX_DEPTH_ANCHORS+1)),
                dict(sample_fractions=[.5] * (MAX_DEPTH_SAMPLES+1)),
                dict(sample_fractions=[float("nan")]), dict(sample_fractions=[1.01]),
                dict(work_origin_mm=[0, float("inf")]),
                dict(work_origin_mm=[0, 1, 2]), dict(expected_revision=True), dict(output_path="report.json"),
            ]:
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await server.call_tool(TOOL, valid | bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()

    def test_spacing_is_checked_against_physical_length_not_only_fraction(self):
        spec = dict(work_origin_mm=(0, 0), anchors=anchors((0, 0), (.5, 1), (1, 0)))
        self.assertEqual(inspect_line(Line((0, 0), (2*MIN_SPACING_MM, 0)), **spec)["max_depth_mm"], 1)
        with self.assertRaises(WorkbenchError) as caught:
            inspect_line(Line((0, 0), (nextafter(2*MIN_SPACING_MM, 0), 0)), **spec)
        self.assertEqual(caught.exception.code, "INVALID_DEPTH_PROFILE")
        for a, b, code in (((0, 0), (0, 0), "DEGENERATE_DEPTH_PROFILE_LINE"),
                           ((0, 0), (float("inf"), 0), "INVALID_ARGUMENT")):
            with self.subTest(start=a, end=b), self.assertRaises(WorkbenchError) as caught:
                inspect_line(Line(a, b), **spec)
            self.assertEqual(caught.exception.code, code)

    def test_extreme_valid_coordinates_have_finite_consistent_profiles(self):
        line = Line((-1e6, 1e6), (1e6, -1e6))
        ts = [i / 63 for i in range(64)]
        proof = inspect_line(line, work_origin_mm=(1e6, -1e6), anchors=anchors((0, 1e6), (1, 0)),
                             sample_fractions=ts)
        self.assertEqual(proof["total_length_mm"], dist(line.start, line.end))
        for sample in proof["samples"]:
            t = sample["fraction"]
            self.assertTrue(all(isfinite(x) for x in (*sample["work_xy_mm"], sample["distance_mm"],
                                                     sample["depth_mm"])))
            self.assertAlmostEqual(sample["distance_mm"], t*proof["total_length_mm"], delta=1e-9)
            self.assertAlmostEqual(sample["depth_mm"], (1-t)*1e6, delta=1e-9)
