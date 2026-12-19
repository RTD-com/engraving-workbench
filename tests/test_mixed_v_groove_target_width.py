"""Independent analytic inverse checks and real desktop stdio acceptance."""

import asyncio
from math import dist, nextafter, pi, sqrt, ulp
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_mixed_trace_depth_profile import LENGTH, MID, ORIGIN, SOURCE, write_traces
from test_mixed_v_groove_width import CONE, TOOL as FORWARD_TOOL

TOOL = "inspect_mixed_trace_v_groove_target_width"
PROJECT = "target-width.cad.json"


def widths(*pairs):
    return [dict(fraction=t, target_width_mm=w) for t, w in pairs]


WIDTHS = widths((0, .4), (MID, .4+2.5/sqrt(3)), (1, .4+4/sqrt(3)))


async def exercise_mixed_v_groove_target_width(test, request, root):
    async def ok(name, **args):
        reply = await request(name, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def rejects(code, **args):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        test.assertNotIn("result", reply)

    write_traces(root / SOURCE)
    imported = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(await ok("get_document")))
    ids = {}
    for layer in ("FORWARD", "REVERSE", "EXTRA_ROOT", "CLOSED"):
        entity, = (await ok("list_entities", layer=layer, **guard(imported)))["entities"]
        ids[layer] = entity["id"]
    await ok("create_line", start_mm=[25, 25], end_mm=[30, 25], **guard(imported))
    doc = await ok("get_document")
    await ok("save_project_as", path=PROJECT, **guard(doc))
    before = await ok("get_document")
    selection = await ok("get_selection", document_id=before["document_id"])
    cams = await ok("cam_list", document_id=before["document_id"])
    files = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    test.assertIn(PROJECT, files)

    base = dict(**guard(before), entity_id=ids["FORWARD"], work_origin_mm=ORIGIN, cone=CONE,
                sample_fractions=[.2, MID, .8])
    params = dict(**base, width_anchors=WIDTHS)
    inverse = await ok(TOOL, **params)
    test.assertEqual((inverse["scope"], inverse["units"], inverse["machine_acceptance"]),
                     ("offline_mixed_trace_ideal_v_groove_target_width_only", "mm", "not_assessed"))
    test.assertEqual((inverse["document_id"], inverse["revision"], inverse["entity_id"]),
                     (before["document_id"], before["revision"], ids["FORWARD"]))
    test.assertEqual(inverse["zero_depth_width"], "tip_limit_only_no_penetration")
    test.assertEqual(inverse["roundtrip_numeric_ulps"], 8)
    exact_widths = [w["target_width_mm"] for w in WIDTHS]
    candidates = inverse["candidate_depth_anchors"]
    test.assertEqual([r["fraction"] for r in candidates], [0, MID, 1])
    for a, c, width, depth in zip(inverse["anchors"], candidates, exact_widths, (0, 1.25, 2), strict=True):
        test.assertAlmostEqual(c["depth_mm"], depth, delta=1e-14)
        test.assertEqual(a["depth_mm"], c["depth_mm"])
        test.assertEqual(a["positive_depth"], depth > 0)
        test.assertEqual(a["target_width_mm"], width)
        test.assertEqual(a["roundtrip_numeric_limit_mm"], 8*ulp(width))
        test.assertEqual(a["absolute_width_error_mm"], abs(a["theoretical_width_mm"]-width))
        test.assertLessEqual(a["absolute_width_error_mm"], 8*ulp(width))
    test.assertEqual(inverse["max_absolute_width_error_mm"],
                     max(a["absolute_width_error_mm"] for a in inverse["anchors"]))
    mid = inverse["samples"][1]
    test.assertLess(dist(mid["work_xy_mm"], (18-5/sqrt(2), 16-5/sqrt(2))), 1e-12)
    test.assertAlmostEqual(mid["distance_mm"], 10+5*pi/4, delta=1e-12)
    test.assertAlmostEqual(mid["theoretical_width_mm"], exact_widths[1], delta=1e-14)
    # Unrequested sample between start and half arc: independent affine check.
    test.assertAlmostEqual(inverse["samples"][0]["theoretical_width_mm"],
                           .4+(2.5/sqrt(3))*.2/MID, delta=1e-14)

    original = await ok(FORWARD_TOOL, **base, anchors=candidates)
    for key in set(original) - {"scope", "anchors"}:
        test.assertEqual(original[key], inverse[key])
    for checked, expected in zip(inverse["anchors"], original["anchors"], strict=True):
        test.assertEqual({k: checked[k] for k in expected}, expected)
    joins = inverse["source_vertices"]
    test.assertEqual([v["work_xy_mm"] for v in joins], [[3,16], [13,16], [18,11], [18,3]])
    test.assertAlmostEqual(sum(s["arc"]["sweep_deg"] for s in inverse["segments"] if "arc" in s), 90, delta=1e-12)
    join = joins[1]["fraction"]
    at_join = await ok(TOOL, **(params | dict(width_anchors=widths((0,.4),(join,1),(1,2)))))
    test.assertEqual(at_join["anchors"][1]["work_xy_mm"], [13,16])
    test.assertEqual(at_join["anchors"][1]["source_vertex_index"], 1)

    reverse = await ok(TOOL, **(params | dict(entity_id=ids["REVERSE"], sample_fractions=[1-MID],
                                            width_anchors=widths((0,exact_widths[2]), (1-MID,exact_widths[1]), (1,.4)))))
    test.assertLess(dist(reverse["samples"][0]["work_xy_mm"], mid["work_xy_mm"]), 1e-12)
    test.assertAlmostEqual(reverse["samples"][0]["depth_mm"], 1.25, delta=1e-14)
    test.assertTrue(all(s["arc"]["sweep_deg"] < 0 for s in reverse["segments"] if "arc" in s))

    flat = await ok(TOOL, **(params | dict(width_anchors=widths((0,.4),(1,.4)))))
    test.assertFalse(flat["has_positive_depth"])
    test.assertTrue(all(r["depth_mm"] == 0 and not r["positive_depth"] for r in flat["samples"]))
    sharp = await ok(TOOL, **(params | dict(cone=CONE | {"tip_flat_diameter_mm":0},
                                          width_anchors=widths((0,0),(1,6)))))
    test.assertEqual(sharp["anchors"][0]["theoretical_width_mm"], 0)
    test.assertFalse(sharp["anchors"][0]["positive_depth"])
    test.assertEqual(sharp["diameter_limit_status"], "at_numeric_boundary")
    test.assertAlmostEqual(sharp["anchors"][-1]["depth_mm"], 3*sqrt(3), delta=1e-14)
    tiny = await ok(TOOL, **(params | dict(width_anchors=widths((0,.4),(1,nextafter(.4,1))))))
    test.assertTrue(tiny["anchors"][1]["positive_depth"])
    test.assertGreater(tiny["anchors"][1]["theoretical_width_mm"], .4)

    for code, change in (
        ("V_GROOVE_TARGET_WIDTH_OUT_OF_RANGE", dict(width_anchors=widths((0,nextafter(.4,0)),(1,2)))),
        ("V_GROOVE_TARGET_WIDTH_OUT_OF_RANGE", dict(width_anchors=widths((0,.4),(1,nextafter(6,7))))),
        ("V_GROOVE_INVERSE_DEPTH_OUT_OF_RANGE", dict(cone=CONE | {"included_angle_deg":10,
                                                                "max_effective_diameter_mm":1e6},
                                                     width_anchors=widths((0,.4),(1,1e6)))),
        ("INVALID_DEPTH_PROFILE", dict(width_anchors=widths((.1,.4),(1,2)))),
        ("INVALID_DEPTH_PROFILE", dict(width_anchors=widths((0,.4),(.8,1),(.2,1.5),(1,2)))),
        ("INVALID_DEPTH_PROFILE", dict(width_anchors=widths((0,.4),(join+1e-9,1),(1,2)))),
        ("STALE_DOCUMENT", dict(expected_revision=before["revision"]-1)),
        ("UNKNOWN_ENTITY", dict(entity_id="wrong")),
        ("INVALID_DEPTH_PROFILE_MIXED_TRACE", dict(entity_id=ids["EXTRA_ROOT"])),
        ("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", dict(entity_id=ids["CLOSED"])),
    ):
        with test.subTest(code=code, change=change):
            await rejects(code, **(params | change))

    test.assertEqual(await ok("get_document"), before)
    test.assertEqual(await ok("get_selection", document_id=before["document_id"]), selection)
    test.assertEqual(await ok("cam_list", document_id=before["document_id"]), cams)
    test.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}, files)


class MixedVGrooveTargetWidthTests(unittest.TestCase):
    def test_target_width_with_strict_mcp(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            commands, server = Commands(), make_server(root)

            def local(workspace, name, args):
                try:
                    return {"ok": True, "result": commands.call_local(name, args, workspace)}
                except WorkbenchError as exc:
                    return error_reply(exc.code, str(exc))

            async def request(name, **args):
                return (await server.call_tool(name, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_mixed_v_groove_target_width(self, request, root))

    def test_schema_rejects_depths_devices_and_nonfinite_widths(self):
        async def exercise():
            server = make_server(Path("."))
            tool = next(t for t in await server.list_tools() if t.name == TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            params = dict(document_id="doc", expected_revision=0, entity_id="shape",
                          work_origin_mm=ORIGIN, cone=CONE, width_anchors=WIDTHS)
            for bad in (dict(anchors=[]), dict(output_path="file.json"), dict(cone=CONE | {"rpm":2}),
                        dict(width_anchors=[WIDTHS[0] | {"depth_mm":0}, WIDTHS[-1]]),
                        dict(width_anchors=widths((0,".4"),(1,2))), dict(width_anchors=widths((0,True),(1,2))),
                        dict(width_anchors=widths((0,float("nan")),(1,2))),
                        dict(width_anchors=widths((0,.4),(1,float("inf")))),
                        dict(width_anchors=[WIDTHS[-1]]*33)):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await server.call_tool(TOOL, params | bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()

    def test_direct_api_rejects_unresolvable_widths_and_shape_of_inputs(self):
        from engraving.mixed_v_groove_target_width import depth_candidates, verify_width_roundtrip
        from engraving.mixed_v_groove_width import inspect_widths
        from engraving.mixed_trace_depth_profile import inspect_mixed_trace
        from test_mixed_trace_depth_profile import trace

        cone = CONE | {"tip_flat_diameter_mm":0, "included_angle_deg":120}
        minimum = ulp(0.0)
        with self.assertRaises(WorkbenchError) as underflow:
            depth_candidates(widths((0,minimum),(1,2)), cone)
        self.assertEqual(underflow.exception.code, "V_GROOVE_WIDTH_NOT_RESOLVED")

        candidates, targets = depth_candidates(widths((0,2*minimum),(1,3*minimum)), cone)
        profile = inspect_mixed_trace(trace(), work_origin_mm=ORIGIN, anchors=candidates)
        with self.assertRaises(WorkbenchError) as indistinct:
            verify_width_roundtrip(inspect_widths(profile, cone), candidates, targets)
        self.assertEqual(indistinct.exception.code, "V_GROOVE_WIDTH_NOT_RESOLVED")

        for code, bad in (
            ("INVALID_V_GROOVE_WIDTH_ANCHORS", (WIDTHS[0], WIDTHS[-1])),
            ("INVALID_V_GROOVE_WIDTH_ANCHORS", [WIDTHS[0], WIDTHS[-1] | {"depth_mm":2}]),
            ("INVALID_ARGUMENT", widths((False,.4),(1,2))),
            ("INVALID_ARGUMENT", widths((0,.4),(1,float("nan")))),
        ):
            with self.subTest(bad=bad), self.assertRaises(WorkbenchError) as exc:
                depth_candidates(bad, CONE)
            self.assertEqual(exc.exception.code, code)
