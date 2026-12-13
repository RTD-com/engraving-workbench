"""Bind an independent depth schedule to already verified offline geometry."""

import asyncio
from hashlib import sha256
import json
from math import hypot, nextafter, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.extended_trace_depth_schedule import expected_depth_schedule, verify_depth_schedule
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server

from test_ai_2d_roundtrip import guard
from test_extended_trace_audit import (ORIGIN, PROJECT, SOURCE, SPEC, SUFFIX, TOOL as XY_TOOL,
                                       audit_args, check_rounded_fold, report_bytes, write_traces)


TOOL = "verify_extended_trace_offline_depth_schedule"
INVALID = "INVALID_EXTENDED_AUDIT_DEPTH_SCHEDULE"
MISMATCH = "EXTENDED_TRACE_AUDIT_DEPTH_SCHEDULE_MISMATCH"
A = [-1.0,-2.0,-2.5]
B = [-.9,-1.8,-2.5]


def schedule_args(base, depth=2.5, step=1.0):
    return base | {"expected_final_depth_mm":depth,"expected_max_stepdown_mm":step}


async def exercise_extended_trace_depth_schedule(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"],reply)
        return reply["result"]

    async def reject(code, args, *notes):
        reply = await request(TOOL,**args)
        test.assertFalse(reply["ok"],reply)
        test.assertEqual(reply["error"]["code"],code,reply)
        test.assertNotIn("result",reply)
        for note in notes:
            test.assertIn(note,reply["error"]["message"])

    async def current_state():
        doc = await ok("get_document")
        ctx = {"document_id":doc["document_id"]}
        return doc, await ok("get_selection",**ctx), await ok("cam_list",**ctx)

    def files():
        return {p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}

    def cutting_xy(data):
        return [[(r["geometry"],r["start_mm"][:2],r["end_mm"][:2],
                  r.get("center_mm",[])[:2],r.get("radius_mm"),r.get("sweep_deg"))
                 for r in layer["paths"][0]["rows"] if r["motion"]=="cut"] for layer in data["levels"]]

    write_traces(root / SOURCE)
    loaded = await ok("import_dxf",path=SOURCE,source_unit="mm",**guard(await ok("get_document")))
    trace, = (await ok("list_entities",layer="FORWARD",**guard(loaded)))["entities"]
    eid = trace["id"]
    await ok("create_line",start_mm=[-30,0],end_mm=[-25,0],**guard(loaded))
    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    before = await current_state()
    original_files = files()
    cases = {}
    for stem,depth,step,layers in (
        ("a",2.5,1,A), ("b",2.5,.9,B), ("two",2,1,[-1,-2]), ("three",3,1,[-1,-2,-3]),
        ("single",.75,1,[-.75]), ("tenths",.3,.1,[-.1,-.2,-.3]),
    ):
        args = dict(**guard(before[0]),entity_ids=[eid],spec=SPEC | {"depth_mm":depth,"max_stepdown_mm":step})
        outline = await ok("cam_preview",**args)
        test.assertEqual([row["z_mm"] for row in outline["levels"]],layers)
        name = stem + SUFFIX
        generated = await ok("cam_export_audit_json",**args,output_path=name,plan_hash=outline["plan_hash"])
        raw = (root / name).read_bytes()
        data = json.loads(raw)
        digest = sha256(raw).hexdigest()
        test.assertEqual(generated["sha256"],digest)
        query = audit_args(before[0],eid,name,digest)
        geometry = await ok(XY_TOOL,**query)
        test.assertEqual(geometry["depths_mm"],layers)
        test.assertNotIn("depth_schedule_matches",geometry)
        test.assertTrue(geometry["sha256_matches"] and geometry["geometry_matches"] and geometry["report_structure_valid"])
        verified = await ok(TOOL,**schedule_args(query,depth,step))
        test.assertEqual(verified,{**geometry,"scope":"offline_four_segment_source_and_depth_schedule_audit_only",
                                   "depth_schedule_matches":True,"expected_final_depth_mm":depth,
                                   "expected_max_stepdown_mm":step,"expected_depths_mm":layers,
                                   "depth_comparison":"exact_archived_binary64","depth_setup_identity":"not_verified"})
        test.assertEqual((verified["source_identity"],verified["machine_acceptance"]),("not_verified","not_assessed"))
        cases[stem] = (query,raw,data,verified)
    test.assertEqual(cutting_xy(cases["a"][2]),cutting_xy(cases["b"][2]))
    for stem in ("a","b"):
        test.assertEqual((cases[stem][3]["level_count"],cases[stem][3]["depths_mm"][-1]),(3,-2.5))
    test.assertEqual(await current_state(),before)
    test.assertEqual(files(),original_files | {stem+SUFFIX:t[1] for stem,t in cases.items()})

    a,b = cases["a"][0],cases["b"][0]
    await reject(MISMATCH,schedule_args(a,step=.9),"第 1 层","预期 Z = -0.9","报告 Z = -1.0")
    await reject(MISMATCH,schedule_args(b),"第 1 层","预期 Z = -1.0","报告 Z = -0.9")
    await reject(MISMATCH,schedule_args(cases["two"][0]),"第 3 层","预期 Z = -2.5","报告缺此层")
    await reject(MISMATCH,schedule_args(cases["three"][0],depth=2),"第 3 层","预期无此层","报告 Z = -3.0")
    await reject("AUDIT_REPORT_SHA_MISMATCH",schedule_args(b | {"expected_audit_sha256":a["expected_audit_sha256"]}))
    await reject("EXTENDED_TRACE_AUDIT_SOURCE_MISMATCH",schedule_args(a | {"expected_work_origin_mm":[-8,-15.75]}),
                 "工件原点")
    await reject("STALE_DOCUMENT",schedule_args(a | {"expected_revision":before[0]["revision"]-1}))
    await reject(INVALID,schedule_args(a,depth=1,step=.009),"超过 100 层")
    await reject(INVALID,schedule_args(a,depth=.1,step=nextafter(.1,0)),"无法可靠区分")

    # A valid digest and internally coherent file still do not authorize
    # reporting Z compliance if even the last XY segment doesn't match.
    altered = json.loads(cases["a"][1])
    path = altered["levels"][-1]["paths"][0]
    path["rows"][-2]["end_mm"][0] += .25
    path["rows"][-1]["start_mm"][0] += .25
    path["rows"][-1]["end_mm"][0] += .25
    path["cut_length_mm"] += hypot(8.25,7)-sqrt(113)
    name = "xy-moved"+SUFFIX
    raw = report_bytes(altered)
    (root / name).write_bytes(raw)
    digest = sha256(raw).hexdigest()
    test.assertTrue((await ok("cam_verify_audit_json",path=name,expected_sha256=digest))["sha256_matches"])
    await reject("EXTENDED_TRACE_AUDIT_SOURCE_MISMATCH",
                 schedule_args(a | {"expected_audit_sha256":digest,"audit_path":name},step=.9),
                 "第 3 层第 4 段")

    reopened = await ok("open_project",path=PROJECT,**guard(before[0]))
    test.assertNotEqual(reopened["document_id"],before[0]["document_id"])
    before_readback = await current_state()
    bytes_before = files()
    again = await ok(TOOL,**schedule_args(a | guard(reopened)))
    test.assertEqual(again,cases["a"][3] | {"document_id":reopened["document_id"],"revision":reopened["revision"]})
    test.assertEqual(await current_state(),before_readback)
    test.assertEqual(files(),bytes_before)
    for name,raw in original_files.items():
        test.assertEqual((root / name).read_bytes(),raw)


class ExtendedTraceDepthScheduleTests(unittest.TestCase):
    def test_matching_depths_cannot_approve_a_work_fold(self):
        check_rounded_fold(self, TOOL, expected_final_depth_mm=2.5, expected_max_stepdown_mm=1)

    def test_strict_mcp_verifies_two_schedules_from_same_geometry(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd,mcp = Commands(),make_server(root)

            def local(ws,name,args):
                try:
                    return {"ok":True,"result":cmd.call_local(name,args,ws)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(name,**args):
                return (await mcp.call_tool(name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_extended_trace_depth_schedule(self,request,root))

    def test_exact_decimal_intent_and_no_numeric_boundary_allowance(self):
        for total,step,expected in (
            (2.5,1,(-1.,-2.,-2.5)), (2.5,.9,(-.9,-1.8,-2.5)), (.3,.1,(-.1,-.2,-.3)),
            (.75,1,(-.75,)), (.31,.1,(-.1,-.2,-.3,-.31)),
        ):
            with self.subTest(total=total,step=step):
                self.assertEqual(expected_depth_schedule(total,step).levels_mm,expected)
        maximum = expected_depth_schedule(8,.08)
        self.assertEqual((len(maximum.levels_mm),maximum.levels_mm[-1]),(100,-8.0))
        with self.assertRaisesRegex(WorkbenchError,"第 1 层") as error:
            verify_depth_schedule({"depths_mm":[nextafter(-1,0),-2,-2.5]},expected_depth_schedule(2.5,1))
        self.assertEqual(error.exception.code,MISMATCH)

    def test_finite_range_and_unresolvable_last_pass_are_rejected(self):
        for total,step in (
            (1,.009), (.1,nextafter(.1,0)), (1,1e-8), (0,1), (True,1),
            (1,float("nan")), (float("inf"),1), (1,".5"), (1_000_001,1),
        ):
            with self.subTest(total=total,step=step),self.assertRaises(WorkbenchError) as error:
                expected_depth_schedule(total,step)
            self.assertEqual(error.exception.code,INVALID)

    def test_schema_requires_caller_depth_parameters(self):
        async def exercise():
            mcp = make_server(Path("."))
            schema = next(row.input_schema for row in await mcp.list_tools() if row.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            base = dict(document_id="doc",expected_revision=0,entity_id="entity",audit_path="sample"+SUFFIX,
                        expected_work_origin_mm=ORIGIN,expected_audit_sha256="a"*64)
            args = schedule_args(base)
            for key in ("expected_final_depth_mm","expected_max_stepdown_mm"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,{n:v for n,v in args.items() if n!=key})
            for bad in ({"expected_final_depth_mm":True},{"expected_max_stepdown_mm":"1"},
                        {"expected_final_depth_mm":float("nan")},{"expected_max_stepdown_mm":1e-8},
                        {"expected_depths_mm":A},{"output_path":"out.json"},{"safety_z_mm":5}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
