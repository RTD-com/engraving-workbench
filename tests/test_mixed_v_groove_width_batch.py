"""Batch checks on separately placed synthetic traces through shared commands."""

import asyncio
from math import dist, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_line_depth_profile import anchors
from test_mixed_trace_depth_profile import B, BULGE, C, MID, ORIGIN, P, Q
from test_mixed_v_groove_width import CONE
from test_mixed_v_groove_width_span import SPAN, WIDTH_DELTA, TOOL as SPAN_TOOL

TOOL = "check_mixed_trace_v_groove_width_batch"
SOURCE, PROJECT = "independent-width-traces.dxf", "width-batch.cad.json"
LAYERS = tuple(f"TRACE_{i}" for i in range(8))
SHIFT = (40,-17)
FLAT = anchors((0,1),(1,1))
PEAK = anchors((0,1),(1-MID,1.25),(1,1))


def write_fixture(path):
    doc = ezdxf.new("R12")
    msp = doc.modelspace()
    for i, layer in enumerate(LAYERS):
        doc.layers.new(layer)
        xy = (Q,C,B,P) if i==1 else (P,B,C,Q)
        bulges = (0,-BULGE,0,0) if i==1 else (0,BULGE,0,0)
        shift = (0,0) if i==0 else SHIFT if i==1 else (40*i,0)
        msp.add_polyline2d([(x+shift[0],y+shift[1],b) for (x,y),b in zip(xy,bulges,strict=True)],
                           format="xyb", dxfattribs={"layer":layer})
    doc.layers.new("UNSUPPORTED")
    msp.add_circle((20,30),5,dxfattribs={"layer":"UNSUPPORTED"})
    doc.saveas(path)


async def exercise_mixed_v_groove_width_batch(test, request, root):
    async def ok(name, **args):
        reply = await request(name, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, args, index=None):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"],reply)
        test.assertEqual(reply["error"]["code"],code,reply)
        test.assertNotIn("result",reply)
        if index is not None:
            test.assertIn(f"第 {index} 条线稿", reply["error"]["message"])

    write_fixture(root / SOURCE)
    imported = await ok("import_dxf", path=SOURCE,source_unit="mm",**guard(await ok("get_document")))
    ids = []
    for layer in (*LAYERS,"UNSUPPORTED"):
        row, = (await ok("list_entities",layer=layer,**guard(imported)))["entities"]
        ids.append(row["id"])
    await ok("create_line",start_mm=[0,25],end_mm=[5,25],**guard(imported))
    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    before = await ok("get_document")
    selection = await ok("get_selection",document_id=before["document_id"])
    cams = await ok("cam_list",document_id=before["document_id"])
    files = {p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}
    test.assertIn(PROJECT,files)

    params = dict(**guard(before),work_origin_mm=ORIGIN,cone=CONE)
    flat, peak = dict(entity_id=ids[0],anchors=FLAT,span=SPAN),dict(entity_id=ids[1],anchors=PEAK,span=SPAN)
    result = await ok(TOOL, **params,cases=[flat,peak])
    test.assertEqual((result["scope"],result["units"],result["machine_acceptance"],result["cross_trace_interactions"]),
                     ("offline_independent_mixed_trace_ideal_v_groove_width_batch_only","mm","not_assessed","not_assessed"))
    test.assertEqual((result["document_id"],result["revision"]), (before["document_id"],before["revision"]))
    test.assertEqual((result["cone"],result["work_origin_mm"]),(CONE,ORIGIN))
    test.assertEqual(result["decision"],"outside")
    test.assertEqual(result["case_counts"],{"within":1,"outside":1,"numeric_boundary":0})
    test.assertEqual([(r["case_index"],r["entity_id"]) for r in result["cases"]],[(1,ids[0]),(2,ids[1])])
    first, second = (row["report"] for row in result["cases"])
    test.assertEqual((first["decision"],second["decision"]),("within","outside"))
    test.assertEqual(first,await ok(SPAN_TOOL,**params,**flat))
    test.assertEqual(second,await ok(SPAN_TOOL,**params,**peak))
    widest = second["maximum_width"]
    test.assertAlmostEqual(widest["signed_width_error_mm"],.5/sqrt(3),delta=1e-14)
    test.assertAlmostEqual(widest["fraction"],1-MID,delta=1e-14)
    test.assertLess(dist(widest["work_xy_mm"],(18-5/sqrt(2)+SHIFT[0],16-5/sqrt(2)+SHIFT[1])),1e-12)
    widened_boundary = peak | {"span":SPAN | {"tolerance_mm":WIDTH_DELTA}}
    boundary = await ok(TOOL,**params,cases=[flat,widened_boundary])
    test.assertEqual(boundary["decision"],"numeric_boundary")
    test.assertEqual(boundary["case_counts"],{"within":1,"outside":0,"numeric_boundary":1})

    one = await ok(TOOL,**params,cases=[flat])
    test.assertEqual(one["decision"],"within")
    test.assertEqual(one["cases"],result["cases"][:1])
    max_batch = [flat | {"entity_id":i} for i in ids[:8]]
    largest = await ok(TOOL,**params,cases=list(reversed(max_batch)))
    test.assertEqual(largest["case_counts"],{"within":8,"outside":0,"numeric_boundary":0})
    test.assertEqual([item["entity_id"] for item in largest["cases"]],list(reversed(ids[:8])))
    test.assertEqual([item["case_index"] for item in largest["cases"]],list(range(1,9)))

    for code, bad, index in (
        ("DUPLICATE_V_GROOVE_WIDTH_ENTITY",dict(cases=[flat,flat | {"span":SPAN | {"end_fraction":.8}}]),2),
        ("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY",dict(cases=[flat,peak | {"entity_id":ids[-1]}]),2),
        ("UNKNOWN_ENTITY",dict(cases=[flat,peak | {"entity_id":"absent"}]),2),
        ("INVALID_V_GROOVE_WIDTH_SPAN",dict(cases=[flat,peak | {"span":SPAN | {"start_fraction":1}}]),2),
        ("INVALID_DEPTH_PROFILE",dict(cases=[flat,peak | {"anchors":anchors((0,1),(.5,1))}]),2),
        ("V_GROOVE_EFFECTIVE_DIAMETER_EXCEEDED",dict(cases=[flat,peak | {"anchors":anchors((0,1),(1,10))}]),2),
        ("STALE_DOCUMENT",dict(expected_revision=before["revision"]-1),None),
        ("STALE_DOCUMENT",dict(document_id="old"),None),
    ):
        with test.subTest(code=code,bad=bad):
            await reject(code,params | {"cases":[flat,peak]} | bad,index)
    test.assertEqual(await ok("get_document"),before)
    test.assertEqual(await ok("get_selection",document_id=before["document_id"]),selection)
    test.assertEqual(await ok("cam_list",document_id=before["document_id"]),cams)
    test.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()},files)


class MixedVGrooveWidthBatchTests(unittest.TestCase):
    def test_batch_matches_independent_spans_through_strict_mcp(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            commands, mcp = Commands(), make_server(root)

            def local(ws,name,args):
                try:
                    return {"ok":True,"result":commands.call_local(name,args,ws)}
                except WorkbenchError as exc:
                    return error_reply(exc.code,str(exc))

            async def request(name,**args):
                return (await mcp.call_tool(name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_mixed_v_groove_width_batch(self,request,root))

    def test_strict_batch_schema_rejects_extra_fields_and_limits(self):
        async def exercise():
            mcp = make_server(Path("."))
            tool = next(t for t in await mcp.list_tools() if t.name==TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            row = dict(entity_id="id",anchors=FLAT,span=SPAN)
            args = dict(document_id="doc",expected_revision=0,work_origin_mm=ORIGIN,cone=CONE,cases=[row])
            for change in (dict(output_path="report.json"),dict(entity_ids=["id"]),dict(cases=[]),
                           dict(cases=[row]*9),dict(cases=[row | {"cone":CONE}]),
                           dict(cases=[row | {"entity_id":"x"*129}]),
                           dict(cases=[row | {"span":SPAN | {"feed":2}}]),
                           dict(cases=[row | {"anchors":anchors((0,False),(1,1))}]),
                           dict(cases=[row | {"span":SPAN | {"target_width_mm":float("nan")}}])):
                with self.subTest(change=change), self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args | change)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()

    def test_preflight_skips_evaluation_for_invalid_batch(self):
        commands = Commands()
        args = dict(**guard(commands.get_document()),work_origin_mm=ORIGIN,cone=CONE)
        row = dict(entity_id="id",anchors=FLAT,span=SPAN)
        with patch.object(commands,"check_mixed_trace_v_groove_width_span") as evaluate:
            for code, bad in (
                ("INVALID_V_GROOVE_WIDTH_BATCH",[]),
                ("INVALID_V_GROOVE_WIDTH_BATCH",[row]*9),
                ("DUPLICATE_V_GROOVE_WIDTH_ENTITY",[row,row]),
                ("INVALID_V_GROOVE_WIDTH_BATCH",[row,row | {"cone":CONE}]),
                ("INVALID_DEPTH_PROFILE",[row,row | {"entity_id":"second","anchors":[]}]),
                ("V_GROOVE_TARGET_WIDTH_OUT_OF_RANGE",[row,row | {"entity_id":"second","span":SPAN | {"target_width_mm":7}}]),
            ):
                with self.subTest(code=code),self.assertRaises(WorkbenchError) as exc:
                    commands.check_mixed_trace_v_groove_width_batch(**args,cases=bad)
                self.assertEqual(exc.exception.code,code)
            evaluate.assert_not_called()
