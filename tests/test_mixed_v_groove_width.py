"""The width review retains true arc locations and never clips the model."""

import asyncio
from math import dist, nextafter, pi, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from engraving.mixed_trace_depth_profile import inspect_mixed_trace
from engraving.mixed_v_groove_width import inspect_widths
from test_ai_2d_roundtrip import guard
from test_line_depth_profile import anchors
from test_mixed_trace_depth_profile import LENGTH, MID, ORIGIN, SOURCE, trace, write_traces

TOOL = "inspect_mixed_trace_v_groove_width"
PROFILE = "inspect_mixed_trace_engraving_depth_profile"
PROJECT = "ideal-width.cad.json"
CONE = dict(tip_flat_diameter_mm=.4, included_angle_deg=60, max_effective_diameter_mm=6)
ANCHORS = anchors((0, 0), (MID, 1.25), (1, 2))


async def exercise_mixed_v_groove_width(test, request, root):
    async def ok(method, **args):
        r = await request(method, **args)
        test.assertTrue(r["ok"], r)
        return r["result"]

    async def reject(code, **args):
        r = await request(TOOL, **args)
        test.assertFalse(r["ok"], r)
        test.assertEqual(r["error"]["code"], code, r)
        test.assertNotIn("result", r)

    write_traces(root / SOURCE)
    loaded = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(await ok("get_document")))
    ids = {}
    for layer in ("FORWARD", "REVERSE", "EXTRA_ROOT"):
        row, = (await ok("list_entities", layer=layer, **guard(loaded)))["entities"]
        ids[layer] = row["id"]
    await ok("create_line", start_mm=[25, 25], end_mm=[30, 25], **guard(loaded))
    await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    before = await ok("get_document")
    selection = await ok("get_selection", document_id=before["document_id"])
    cams = await ok("cam_list", document_id=before["document_id"])
    files = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    test.assertIn(PROJECT, files)
    inputs = dict(**guard(before), entity_id=ids["FORWARD"], work_origin_mm=ORIGIN, anchors=ANCHORS,
                  sample_fractions=[10/LENGTH, MID, .8])
    regular = await ok(PROFILE, **inputs)
    params = dict(**inputs, cone=CONE)
    result = await ok(TOOL, **params)
    test.assertEqual((result["scope"], result["units"], result["machine_acceptance"], result["width_model"]),
                     ("offline_mixed_trace_ideal_v_groove_width_only", "mm", "not_assessed",
                      "ideal_conical_surface_section"))
    test.assertEqual(result["cone"], CONE)
    test.assertEqual(result["zero_depth_width"], "tip_limit_only_no_penetration")
    test.assertTrue(result["has_positive_depth"])
    test.assertEqual(result["diameter_limit_status"], "below_limit")
    test.assertAlmostEqual(result["min_theoretical_width_mm"], .4, delta=1e-14)
    test.assertAlmostEqual(result["max_theoretical_width_mm"], .4+4/sqrt(3), delta=1e-14)
    for a, d in zip(result["anchors"], (0, 1.25, 2), strict=True):
        test.assertAlmostEqual(a["theoretical_width_mm"], .4+2*d/sqrt(3), delta=1e-14)
        test.assertEqual(a["positive_depth"], d > 0)
    sampled = result["samples"][1]
    test.assertLess(dist(sampled["work_xy_mm"], (18-5/sqrt(2),16-5/sqrt(2))), 1e-12)
    test.assertAlmostEqual(sampled["distance_mm"], 10+5*pi/4, delta=1e-12)
    for key in ("source_vertices", "samples", "anchors"):
        for current, old in zip(result[key], regular[key], strict=True):
            test.assertEqual({k:v for k,v in current.items() if k not in ("theoretical_width_mm", "positive_depth")}, old)
            test.assertAlmostEqual(current["theoretical_width_mm"], .4+2*old["depth_mm"]/sqrt(3), delta=1e-14)
    for new, old in zip(result["segments"], regular["segments"], strict=True):
        test.assertEqual({k:v for k,v in new.items() if k not in ("start", "end")},
                         {k:v for k,v in old.items() if k not in ("start", "end")})
        for side in ("start", "end"):
            test.assertAlmostEqual(new[side]["theoretical_width_mm"], .4+2*old[side]["depth_mm"]/sqrt(3), delta=1e-14)

    rev = await ok(TOOL, **(params | dict(entity_id=ids["REVERSE"], anchors=anchors((0,2),(1-MID,1.25),(1,0)),
                                         sample_fractions=[1-MID])))
    test.assertLess(dist(rev["samples"][0]["work_xy_mm"], sampled["work_xy_mm"]), 1e-12)
    test.assertAlmostEqual(rev["samples"][0]["theoretical_width_mm"], sampled["theoretical_width_mm"], delta=1e-14)
    test.assertTrue(all(s["arc"]["sweep_deg"] < 0 for s in rev["segments"] if "arc" in s))

    flat = await ok(TOOL, **(params | {"anchors": anchors((0,0),(1,0))}))
    test.assertFalse(flat["has_positive_depth"])
    test.assertTrue(all(r["theoretical_width_mm"] == .4 and not r["positive_depth"] for r in flat["samples"]))
    sharp = await ok(TOOL, **(params | {"cone": CONE | {"tip_flat_diameter_mm": 0}}))
    test.assertEqual(sharp["anchors"][0]["theoretical_width_mm"], 0)

    actual = result["max_theoretical_width_mm"]
    for cap in (.4 + 4/sqrt(3), nextafter(actual,0)):
        edge = await ok(TOOL, **(params | {"cone": CONE | {"max_effective_diameter_mm": cap}}))
        test.assertEqual(edge["diameter_limit_status"], "at_numeric_boundary")
        test.assertGreater(edge["diameter_numeric_tolerance_mm"], 0)
        test.assertEqual(edge["max_theoretical_width_mm"], actual)
    for code, changes in (
        ("V_GROOVE_EFFECTIVE_DIAMETER_EXCEEDED", {"cone": CONE | {"max_effective_diameter_mm": actual-1e-10}}),
        ("V_GROOVE_EFFECTIVE_DIAMETER_EXCEEDED", {"anchors": anchors((0,0),(MID,10),(1,0)), "sample_fractions":[0,1]}),
        ("INVALID_V_GROOVE_CONE", {"cone": CONE | {"max_effective_diameter_mm": .4}}),
        ("STALE_DOCUMENT", {"expected_revision": before["revision"]-1}),
        ("UNKNOWN_ENTITY", {"entity_id": "wrong"}),
        ("INVALID_DEPTH_PROFILE_MIXED_TRACE", {"entity_id": ids["EXTRA_ROOT"]}),
    ):
        with test.subTest(changes=changes):
            await reject(code, **(params | changes))
    test.assertEqual(await ok(PROFILE, **inputs), regular)
    test.assertEqual(await ok("get_document"), before)
    test.assertEqual(await ok("get_selection", document_id=before["document_id"]), selection)
    test.assertEqual(await ok("cam_list", document_id=before["document_id"]), cams)
    test.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}, files)


class MixedVGrooveWidthTests(unittest.TestCase):
    def test_numeric_model_through_strict_mcp(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            cmd, mcp = Commands(), make_server(root)

            def local(ws, name, args):
                try:
                    return {"ok": True, "result": cmd.call_local(name, args, ws)}
                except WorkbenchError as e:
                    return error_reply(e.code, str(e))

            async def request(name, **args):
                return (await mcp.call_tool(name, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_mixed_v_groove_width(self, request, root))

    def test_bad_cone_fields_never_reach_wire(self):
        async def exercise():
            mcp = make_server(Path("."))
            tool = next(x for x in await mcp.list_tools() if x.name == TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            args = dict(document_id="doc", expected_revision=0, entity_id="line", cone=CONE,
                        work_origin_mm=ORIGIN, anchors=ANCHORS)
            for bad in (dict(output_path="file.json"), dict(cone=CONE | {"rpm": 2}),
                        dict(cone=CONE | {"included_angle_deg": 9.9}),
                        dict(cone=CONE | {"tip_flat_diameter_mm": False}),
                        dict(cone=CONE | {"max_effective_diameter_mm": float("inf")}),
                        dict(cone={"included_angle_deg": 60})):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL, args | bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()

    def test_direct_api_checks_cone_separately_from_model_schema(self):
        data = inspect_mixed_trace(trace(), work_origin_mm=ORIGIN, anchors=ANCHORS)
        for fields in (CONE | {"included_angle_deg": 121}, CONE | {"tip_flat_diameter_mm": True},
                       CONE | {"tool_id": "guess"}, CONE | {"max_effective_diameter_mm": 0}):
            with self.subTest(fields=fields), self.assertRaises(WorkbenchError):
                inspect_widths(data, fields)
