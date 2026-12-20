"""Independent interval proof checks, including a peak missed by point sampling."""

import asyncio
from math import dist, pi, sqrt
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
from test_mixed_v_groove_width import CONE
from test_mixed_v_groove_width_check import TOOL as POINT_TOOL, checks

TOOL = "check_mixed_trace_v_groove_width_span"
PROJECT = "check-width-span.cad.json"
TARGET = .4 + 2/sqrt(3)
WIDTH_DELTA = .5/sqrt(3)
DEPTHS = anchors((0, 1), (MID, 1.25), (1, 1))
SPAN = dict(start_fraction=0, end_fraction=1, target_width_mm=TARGET, tolerance_mm=.1)


async def exercise_mixed_v_groove_width_span(test, request, root):
    async def ok(name, **args):
        reply = await request(name, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, **args):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        test.assertNotIn("result", reply)

    write_traces(root / SOURCE)
    loaded = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(await ok("get_document")))
    ids = {}
    for layer in ("FORWARD", "REVERSE", "EXTRA_ROOT", "CLOSED"):
        row, = (await ok("list_entities", layer=layer, **guard(loaded)))["entities"]
        ids[layer] = row["id"]
    await ok("create_line", start_mm=[25, 25], end_mm=[30, 25], **guard(loaded))
    await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    before = await ok("get_document")
    selection = await ok("get_selection", document_id=before["document_id"])
    cams = await ok("cam_list", document_id=before["document_id"])
    files = {p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}
    test.assertIn(PROJECT, files)

    setup = dict(**guard(before), entity_id=ids["FORWARD"], work_origin_mm=ORIGIN, cone=CONE, anchors=DEPTHS)
    point_args = dict(**setup, checks=checks((0,TARGET,.1),(1,TARGET,.1)))
    ends = await ok(POINT_TOOL, **point_args)
    test.assertEqual(ends["decision"], "within")
    report = await ok(TOOL, **setup, span=SPAN)
    test.assertEqual((report["scope"], report["coverage"], report["machine_acceptance"], report["units"]),
                     ("offline_mixed_trace_ideal_v_groove_width_span_only",
                      "piecewise_affine_by_length_on_selected_span", "not_assessed", "mm"))
    test.assertEqual((report["document_id"], report["revision"], report["entity_id"]),
                     (before["document_id"], before["revision"], ids["FORWARD"]))
    test.assertEqual(report["span"], SPAN)
    test.assertAlmostEqual(report["span_length_mm"], LENGTH, delta=1e-12)
    test.assertEqual(report["decision"], "outside")
    test.assertEqual(report["evidence_counts"], {"within":2,"outside":1,"numeric_boundary":0})
    test.assertEqual([(x["fraction"],x["evidence_kind"]) for x in report["evidence"]],
                     [(0,"span_start"),(MID,"depth_anchor"),(1,"span_end")])
    first, highest, last = report["evidence"]
    test.assertEqual(report["extremum_tie_break"], "first_in_source_direction")
    test.assertEqual(report["minimum_width"], first)
    test.assertEqual(report["maximum_width"], highest)
    test.assertEqual(report["largest_error"], highest)
    test.assertTrue(report["has_positive_depth_in_span"])
    test.assertAlmostEqual(highest["theoretical_width_mm"], TARGET+WIDTH_DELTA, delta=1e-14)
    test.assertAlmostEqual(highest["signed_width_error_mm"], WIDTH_DELTA, delta=1e-14)
    test.assertAlmostEqual(highest["distance_mm"], 10+5*pi/4, delta=1e-12)
    test.assertLess(dist(highest["work_xy_mm"], (18-5/sqrt(2),16-5/sqrt(2))),1e-12)
    for a, b in zip((first,last), ends["checks"], strict=True):
        test.assertEqual({k:a[k] for k in b},b)

    clipped = await ok(TOOL, **setup, span=SPAN | {"start_fraction":.01, "end_fraction":.1})
    test.assertEqual(clipped["decision"], "within")
    test.assertEqual(len(clipped["evidence"]),2)
    test.assertEqual(clipped["minimum_width"]["fraction"],.01)
    test.assertEqual(clipped["maximum_width"]["fraction"],.1)
    test.assertAlmostEqual(clipped["maximum_width"]["theoretical_width_mm"], TARGET+WIDTH_DELTA*.1/MID, delta=1e-14)
    test.assertAlmostEqual(clipped["span_length_mm"], .09*LENGTH, delta=1e-12)
    at_knot = await ok(TOOL, **setup, span=SPAN | {"start_fraction":MID,"end_fraction":.9})
    test.assertEqual(at_knot["decision"],"outside")
    test.assertEqual([x["fraction"] for x in at_knot["evidence"]],[MID,.9])
    test.assertEqual(at_knot["maximum_width"]["evidence_kind"],"span_start")
    test.assertEqual(at_knot["maximum_width"]["anchor_index"],1)

    # A trough also counts as a clear miss even when both ends fit.
    valley = await ok(TOOL, **(setup | {"anchors":anchors((0,1),(MID,.75),(1,1))}), span=SPAN)
    test.assertEqual(valley["decision"],"outside")
    test.assertEqual(valley["largest_error"],valley["minimum_width"])
    test.assertAlmostEqual(valley["minimum_width"]["signed_width_error_mm"],-WIDTH_DELTA,delta=1e-14)
    test.assertEqual(valley["maximum_width"]["fraction"],0)
    flat = await ok(TOOL, **(setup | {"anchors":anchors((0,0),(1,0))}),
                    span=SPAN | {"target_width_mm":.4, "start_fraction":.2, "end_fraction":.8})
    test.assertFalse(flat["has_positive_depth_in_span"])
    test.assertTrue(all(x["section_state"]=="no_penetration" for x in flat["evidence"]))
    test.assertEqual(flat["minimum_width"],flat["maximum_width"])
    test.assertEqual(flat["largest_error"]["fraction"],.2)
    test.assertEqual(flat["decision"],"within")
    boundary = await ok(TOOL, **setup, span=SPAN | {"tolerance_mm":WIDTH_DELTA})
    test.assertEqual(boundary["decision"],"numeric_boundary")
    test.assertEqual(boundary["maximum_width"]["decision"],"numeric_boundary")

    reverse = await ok(TOOL, **(setup | dict(entity_id=ids["REVERSE"], anchors=anchors((0,1),(1-MID,1.25),(1,1)))),
                       span=SPAN)
    test.assertEqual(reverse["decision"], report["decision"])
    test.assertLess(dist(reverse["maximum_width"]["work_xy_mm"],highest["work_xy_mm"]),1e-12)
    test.assertAlmostEqual(reverse["maximum_width"]["distance_mm"]+highest["distance_mm"],LENGTH,delta=1e-12)
    test.assertAlmostEqual(reverse["maximum_width"]["signed_width_error_mm"],WIDTH_DELTA,delta=1e-14)
    test.assertEqual(reverse["source_arc_bulge"],-report["source_arc_bulge"])

    for code, change in (
        ("INVALID_V_GROOVE_WIDTH_SPAN", dict(span=SPAN | {"start_fraction":.7,"end_fraction":.2})),
        ("INVALID_V_GROOVE_WIDTH_SPAN", dict(span=SPAN | {"start_fraction":.2,"end_fraction":.2})),
        ("INVALID_DEPTH_PROFILE", dict(span=SPAN | {"start_fraction":.2,"end_fraction":.2+1e-10})),
        ("V_GROOVE_TARGET_WIDTH_OUT_OF_RANGE", dict(span=SPAN | {"target_width_mm":.39})),
        ("V_GROOVE_EFFECTIVE_DIAMETER_EXCEEDED", dict(anchors=anchors((0,1),(MID,10),(1,1)),
                                                     span=SPAN | {"end_fraction":.1})),
        ("STALE_DOCUMENT", dict(expected_revision=before["revision"]-1)),
        ("UNKNOWN_ENTITY", dict(entity_id="invalid")),
        ("INVALID_DEPTH_PROFILE_MIXED_TRACE", dict(entity_id=ids["EXTRA_ROOT"])),
        ("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", dict(entity_id=ids["CLOSED"])),
    ):
        with test.subTest(code=code, change=change):
            await reject(code, **(setup | {"span":SPAN} | change))

    test.assertEqual(await ok(POINT_TOOL, **point_args), ends)
    test.assertEqual(await ok("get_document"), before)
    test.assertEqual(await ok("get_selection", document_id=before["document_id"]), selection)
    test.assertEqual(await ok("cam_list", document_id=before["document_id"]), cams)
    test.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}, files)


class MixedVGrooveWidthSpanTests(unittest.TestCase):
    def test_interval_with_strict_mcp(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            commands, mcp = Commands(), make_server(root)

            def local(ws, name, args):
                try:
                    return {"ok":True,"result":commands.call_local(name,args,ws)}
                except WorkbenchError as exc:
                    return error_reply(exc.code,str(exc))

            async def request(name, **args):
                return (await mcp.call_tool(name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_mixed_v_groove_width_span(self,request,root))

    def test_strict_span_schema_rejects_bad_fields_before_wire(self):
        async def exercise():
            mcp = make_server(Path("."))
            tool = next(t for t in await mcp.list_tools() if t.name==TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            params = dict(document_id="one", expected_revision=0, entity_id="trace", work_origin_mm=ORIGIN,
                          anchors=DEPTHS, cone=CONE, span=SPAN)
            for bad in (dict(checks=[]), dict(output_path="output.json"), dict(cone=CONE | {"rpm":2}),
                        dict(span=SPAN | {"depth_mm":1}), dict(span=[SPAN]), dict(span={}),
                        dict(span=SPAN | {"start_fraction":-.1}), dict(span=SPAN | {"end_fraction":True}),
                        dict(span=SPAN | {"target_width_mm":float("nan")}),
                        dict(span=SPAN | {"tolerance_mm":"0.1"}), dict(span=SPAN | {"tolerance_mm":0})):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,params | bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()

    def test_direct_span_is_strict(self):
        from engraving.mixed_v_groove_width_span import width_span
        for code, bad in (
            ("INVALID_V_GROOVE_WIDTH_SPAN", [SPAN]),
            ("INVALID_V_GROOVE_WIDTH_SPAN", SPAN | {"feed":10}),
            ("INVALID_V_GROOVE_WIDTH_SPAN", SPAN | {"end_fraction":0}),
            ("INVALID_ARGUMENT", SPAN | {"end_fraction":float("inf")}),
            ("INVALID_ARGUMENT", SPAN | {"tolerance_mm":True}),
            ("V_GROOVE_TARGET_WIDTH_OUT_OF_RANGE", SPAN | {"target_width_mm":6.1}),
        ):
            with self.subTest(bad=bad), self.assertRaises(WorkbenchError) as exc:
                width_span(bad,CONE)
            self.assertEqual(exc.exception.code,code)
