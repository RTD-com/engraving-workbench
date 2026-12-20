"""Offline dimension checks with an independent radius and width oracle."""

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
from test_line_depth_profile import anchors
from test_mixed_trace_depth_profile import LENGTH, MID, ORIGIN, SOURCE, write_traces
from test_mixed_v_groove_width import CONE, TOOL as FORWARD_TOOL
from test_mixed_v_groove_target_width import TOOL as INVERSE_TOOL, WIDTHS

TOOL = "check_mixed_trace_v_groove_width_targets"
PROJECT = "check-width-design.cad.json"
DEPTHS = anchors((0, 0), (MID, 1.25), (1, 2))
MID_WIDTH = .4 + 2.5/sqrt(3)
TAIL_WIDTH = .4 + 4/sqrt(3)


def checks(*rows):
    return [dict(fraction=f, target_width_mm=w, tolerance_mm=t) for f, w, t in rows]


CHECKS = checks((0, .4, .01), (MID, MID_WIDTH-.2, .1), (1, TAIL_WIDTH+.1, .1))


async def exercise_mixed_v_groove_width_check(test, request, root):
    async def ok(name, **args):
        answer = await request(name, **args)
        test.assertTrue(answer["ok"], answer)
        return answer["result"]

    async def reject(code, **args):
        answer = await request(TOOL, **args)
        test.assertFalse(answer["ok"], answer)
        test.assertEqual(answer["error"]["code"], code, answer)
        test.assertNotIn("result", answer)

    write_traces(root / SOURCE)
    imported = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(await ok("get_document")))
    ids = {}
    for layer in ("FORWARD", "REVERSE", "EXTRA_ROOT", "CLOSED"):
        row, = (await ok("list_entities", layer=layer, **guard(imported)))["entities"]
        ids[layer] = row["id"]
    await ok("create_line", start_mm=[25, 25], end_mm=[30, 25], **guard(imported))
    doc = await ok("get_document")
    await ok("save_project_as", path=PROJECT, **guard(doc))
    before = await ok("get_document")
    selection = await ok("get_selection", document_id=before["document_id"])
    cams = await ok("cam_list", document_id=before["document_id"])
    files = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    test.assertIn(PROJECT, files)

    basis = dict(**guard(before), entity_id=ids["FORWARD"], work_origin_mm=ORIGIN, cone=CONE)
    params = dict(**basis, anchors=DEPTHS, checks=CHECKS)
    forward_args = dict(**basis, anchors=DEPTHS, sample_fractions=[0, MID, 1])
    forward = await ok(FORWARD_TOOL, **forward_args)
    inverse_args = dict(**basis, width_anchors=WIDTHS, sample_fractions=[0, MID, 1])
    inverse = await ok(INVERSE_TOOL, **inverse_args)
    result = await ok(TOOL, **params)
    test.assertEqual((result["scope"], result["units"], result["machine_acceptance"]),
                     ("offline_mixed_trace_ideal_v_groove_width_check_only", "mm", "not_assessed"))
    test.assertEqual((result["document_id"], result["revision"], result["entity_id"]),
                     (before["document_id"], before["revision"], ids["FORWARD"]))
    test.assertEqual(result["decision"], "outside")
    test.assertEqual(result["decision_counts"], {"within":1,"outside":1,"numeric_boundary":1})
    test.assertEqual(result["numeric_boundary_ulps"], 8)
    test.assertNotIn("samples", result)
    for key in set(forward) - {"scope", "samples"}:
        test.assertEqual(result[key], forward[key])
    for index, (row, sample, req, width, offset, verdict) in enumerate(zip(
        result["checks"], forward["samples"], CHECKS, (.4, MID_WIDTH, TAIL_WIDTH),
        (0, .2, -.1), ("within", "outside", "numeric_boundary"), strict=True
    )):
        test.assertEqual({key:row[key] for key in sample}, sample)
        test.assertEqual({key:row[key] for key in req}, req)
        test.assertAlmostEqual(row["theoretical_width_mm"], width, delta=1e-14)
        test.assertAlmostEqual(row["signed_width_error_mm"], offset, delta=1e-14)
        test.assertEqual(row["absolute_width_error_mm"], abs(row["signed_width_error_mm"]))
        test.assertEqual(row["decision"], verdict)
        test.assertEqual(row["section_state"], "no_penetration" if index == 0 else "ideal_section")
        test.assertEqual(row["numeric_boundary_mm"], 8*max(
            ulp(row["theoretical_width_mm"]), ulp(row["target_width_mm"]), ulp(row["tolerance_mm"])))
    mid = result["checks"][1]
    test.assertAlmostEqual(mid["distance_mm"], 10+5*pi/4, delta=1e-12)
    test.assertLess(dist(mid["work_xy_mm"], (18-5/sqrt(2), 16-5/sqrt(2))), 1e-12)
    test.assertGreater(dist(mid["work_xy_mm"], (15.5, 13.5)), 1)
    test.assertAlmostEqual(sum(s["arc"]["sweep_deg"] for s in result["segments"] if "arc" in s),90,delta=1e-12)

    boundary = await ok(TOOL, **(params | {"checks":[CHECKS[-1]]}))
    test.assertEqual(boundary["decision"], "numeric_boundary")
    test.assertEqual(boundary["decision_counts"], {"within":0,"outside":0,"numeric_boundary":1})
    within = await ok(TOOL, **(params | {"checks":checks((MID, MID_WIDTH-.09, .1))}))
    test.assertEqual(within["decision"], "within")
    outside_narrow = await ok(TOOL, **(params | {"checks":checks((MID, MID_WIDTH+.11, .1))}))
    test.assertEqual(outside_narrow["decision"], "outside")
    test.assertAlmostEqual(outside_narrow["checks"][0]["signed_width_error_mm"], -.11, delta=1e-14)
    boundary_positive = await ok(TOOL, **(params | {"checks":checks((MID, MID_WIDTH-.1, .1))}))
    test.assertEqual(boundary_positive["decision"], "numeric_boundary")
    test.assertGreater(boundary_positive["checks"][0]["signed_width_error_mm"],0)

    # Test the position at an original join and another at a non-anchor, whose
    # depth must be interpolated in traveled length rather than chord length.
    joint = result["source_vertices"][1]
    join_check = await ok(TOOL, **(params | {"checks":checks((joint["fraction"],1,1), (.8,2,1))}))
    test.assertEqual((join_check["checks"][0]["source_vertex_index"], join_check["checks"][0]["work_xy_mm"]),
                     (1, [13,16]))
    depth_at_eight_tenths = 1.25 + (.8-MID)/(1-MID)*.75
    test.assertAlmostEqual(join_check["checks"][1]["theoretical_width_mm"],
                           .4+2*depth_at_eight_tenths/sqrt(3), delta=1e-14)
    test.assertAlmostEqual(join_check["checks"][1]["distance_mm"], .8*LENGTH, delta=1e-12)

    rev = await ok(TOOL, **(params | dict(entity_id=ids["REVERSE"], anchors=anchors((0,2),(1-MID,1.25),(1,0)),
                                        checks=checks((1-MID, MID_WIDTH-.2, .1)))))
    test.assertLess(dist(rev["checks"][0]["work_xy_mm"], mid["work_xy_mm"]),1e-12)
    test.assertAlmostEqual(rev["checks"][0]["signed_width_error_mm"], mid["signed_width_error_mm"], delta=1e-14)
    test.assertTrue(all(s["arc"]["sweep_deg"]<0 for s in rev["segments"] if "arc" in s))

    # At 90 degrees the ideal width is twice the depth. On the 3/4-length
    # falling ramp, points 1/256 and 1/512 before zero are exactly 1/96
    # and 1/192 mm wide. Neither tolerance boundary is a pass or a failure.
    taper = dict(cone=CONE | {"tip_flat_diameter_mm": 0, "included_angle_deg": 90},
                 anchors=anchors((0, 1), (1/8, 1), (7/8, 0), (1, 0)),
                 checks=checks((7/8 - 1/256, 1/96 + .01, .01), (7/8 - 1/512, 1/192 + .01, .01)))
    edge = await ok(TOOL, **(params | taper))
    test.assertEqual([row["decision"] for row in edge["checks"]], ["numeric_boundary"] * 2)
    test.assertEqual(edge["decision"], "numeric_boundary")

    for code, change in (
        ("V_GROOVE_TARGET_WIDTH_OUT_OF_RANGE", dict(checks=checks((0,nextafter(.4,0),.1)))),
        ("V_GROOVE_TARGET_WIDTH_OUT_OF_RANGE", dict(checks=checks((1,nextafter(6,7),.1)))),
        ("V_GROOVE_EFFECTIVE_DIAMETER_EXCEEDED", dict(anchors=anchors((0,0),(MID,10),(1,0)), checks=[CHECKS[0]])),
        ("INVALID_DEPTH_PROFILE", dict(checks=checks((MID,.4,.1),(MID,2,.1)))),
        ("INVALID_DEPTH_PROFILE", dict(checks=checks((MID,.4,.1),(MID+1e-9,2,.1)))),
        ("INVALID_DEPTH_PROFILE", dict(checks=checks((.8,.4,.1),(.2,2,.1)))),
        ("STALE_DOCUMENT", dict(expected_revision=before["revision"]-1)),
        ("UNKNOWN_ENTITY", dict(entity_id="nonexistent")),
        ("INVALID_DEPTH_PROFILE_MIXED_TRACE", dict(entity_id=ids["EXTRA_ROOT"])),
        ("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", dict(entity_id=ids["CLOSED"])),
    ):
        with test.subTest(code=code, change=change):
            await reject(code, **(params | change))

    test.assertEqual(await ok(FORWARD_TOOL, **forward_args), forward)
    test.assertEqual(await ok(INVERSE_TOOL, **inverse_args), inverse)
    test.assertEqual(await ok("get_document"), before)
    test.assertEqual(await ok("get_selection", document_id=before["document_id"]), selection)
    test.assertEqual(await ok("cam_list", document_id=before["document_id"]), cams)
    test.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}, files)


class MixedVGrooveWidthCheckTests(unittest.TestCase):
    def test_current_profile_through_strict_mcp(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            commands, server = Commands(), make_server(root)

            def local(ws, name, args):
                try:
                    return {"ok":True,"result":commands.call_local(name,args,ws)}
                except WorkbenchError as exc:
                    return error_reply(exc.code,str(exc))

            async def request(name, **args):
                return (await server.call_tool(name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_mixed_v_groove_width_check(self,request,root))

    def test_strict_schema_rejects_unknown_fields_and_bad_tolerances(self):
        async def exercise():
            mcp = make_server(Path("."))
            tool = next(t for t in await mcp.list_tools() if t.name == TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            args = dict(document_id="doc", expected_revision=0, entity_id="one", work_origin_mm=ORIGIN,
                        anchors=DEPTHS, cone=CONE, checks=CHECKS)
            for bad in (dict(output_path="report.json"), dict(cone=CONE | {"feed":2}), dict(checks=[]),
                        dict(checks=[CHECKS[0]]*33), dict(checks=[CHECKS[0] | {"depth_mm":0}]),
                        dict(checks=checks((.1,.4,0))), dict(checks=checks((.1,.4,1e-10))),
                        dict(checks=checks((.1,.4,1e6+1))), dict(checks=checks((.1,.4,float("inf")))),
                        dict(checks=checks((.1,float("nan"),.1))), dict(checks=checks((.1,"1",.1))),
                        dict(checks=checks((.1,.4,True)))):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args|bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()

    def test_direct_checks_and_numeric_boundary_are_not_tolerance_padding(self):
        from engraving.mixed_v_groove_width_check import check_widths, width_targets

        for bad in ([], tuple(CHECKS), [{"fraction":1,"target_width_mm":2}], checks((0,.4,float("nan"))),
                    checks((True,.4,.1)), checks((0,.4,-.1))):
            with self.subTest(bad=bad), self.assertRaises(WorkbenchError):
                width_targets(bad, CONE)

        sample = {"fraction":1, "theoretical_width_mm":1.125, "positive_depth":True}
        forward = {"samples":[sample]}
        tolerance = .125
        for value, expected in ((tolerance,"numeric_boundary"),(nextafter(tolerance,0),"numeric_boundary"),
                                (nextafter(tolerance,1),"numeric_boundary"),
                                (tolerance-9*ulp(1.125),"outside"),(tolerance+9*ulp(1.125),"within")):
            with self.subTest(tolerance=value):
                result = check_widths(forward,width_targets(checks((1,1,value)),CONE))
                self.assertEqual(result["decision"],expected)
