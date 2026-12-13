"""Cross-check archived XY and an independently specified Z schedule."""

import asyncio
from hashlib import sha256
import json
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import extended_trace_audit
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_extended_trace_audit import SUFFIX, audit_args, report_bytes
from test_two_arc_trace_depth import LENGTH, ORIGIN, PROJECT, SOURCE, shape, write_traces


TOOL = "verify_two_arc_trace_offline_audit"
XY_MISMATCH = "TWO_ARC_TRACE_AUDIT_SOURCE_MISMATCH"
Z_MISMATCH = "TWO_ARC_TRACE_AUDIT_DEPTH_SCHEDULE_MISMATCH"
XY = [(3,16),(13,16),(23,16),(33,16)]
CENTERS = [(8,16),(28,16)]
A = [-1.0,-2.0,-2.5]
B = [-.9,-1.8,-2.5]
SPEC = dict(mode="on_line", compensation="none", tool_diameter_mm=2, work_origin_mm=ORIGIN,
            depth_mm=2.5, max_stepdown_mm=1, safety_z_mm=5, stock_bounds_mm=[0,6,36,26])


def args_for(doc, entity, name, digest, step=1):
    return audit_args(doc,entity,name,digest) | {"expected_final_depth_mm":2.5,"expected_max_stepdown_mm":step}


async def exercise_two_arc_trace_audit(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"],reply)
        return reply["result"]

    async def reject(code,args,*notes):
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

    async def archive(doc, eid, stem, *, reversed_trace=False, flipped=False, step=1):
        name = stem+SUFFIX
        fields = dict(**guard(doc), entity_ids=[eid], spec=SPEC | {"max_stepdown_mm":step})
        contour = await ok("cam_preview",**fields)
        expected_depths = A if step==1 else B
        test.assertEqual([row["z_mm"] for row in contour["levels"]],expected_depths)
        emitted = await ok("cam_export_audit_json",output_path=name,plan_hash=contour["plan_hash"],**fields)
        raw = (root / name).read_bytes()
        digest = sha256(raw).hexdigest()
        test.assertEqual((emitted["sha256"],emitted["row_count"]),(digest,17))
        rows = json.loads(raw)["levels"]
        points = XY[::-1] if reversed_trace else XY
        centers = CENTERS[::-1] if reversed_trace else CENTERS
        first_angle = -180 if reversed_trace else 180
        last_angle = -first_angle if flipped else first_angle
        for n,(layer,z) in enumerate(zip(rows,expected_depths,strict=True)):
            path, = layer["paths"]
            test.assertEqual((path["closed"],path["side"],path["entity_id"]),(False,"none",eid))
            test.assertEqual([r["motion"] for r in path["rows"]],
                             (["travel"] if n else [])+["approach","cut","cut","cut","retract"])
            cuts = [r for r in path["rows"] if r["motion"]=="cut"]
            test.assertEqual([r["geometry"] for r in cuts],["arc","line","arc"])
            for r,a,b in zip(cuts,points[:-1],points[1:],strict=True):
                test.assertLess(dist(r["start_mm"],(*a,z)),1e-12)
                test.assertLess(dist(r["end_mm"],(*b,z)),1e-12)
            for r,center,sweep in zip(cuts[::2],centers,(first_angle,last_angle),strict=True):
                test.assertLess(dist(r["center_mm"],(*center,z)),1e-12)
                test.assertAlmostEqual(r["radius_mm"],5,delta=1e-12)
                test.assertAlmostEqual(r["sweep_deg"],sweep,delta=1e-12)
            test.assertAlmostEqual(path["cut_length_mm"],LENGTH,delta=1e-12)
        return args_for(doc,eid,name,digest,step), raw

    write_traces(root / SOURCE)
    loaded = await ok("import_dxf",path=SOURCE,source_unit="mm",**guard(await ok("get_document")))
    source, = (await ok("list_entities",layer="FORWARD",**guard(loaded)))["entities"]
    eid = source["id"]
    await ok("create_line",start_mm=[-30,0],end_mm=[-25,0],**guard(loaded))
    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    before = await current_state()
    baseline_files = files()
    a, raw_a = await archive(before[0],eid,"forward")
    b, raw_b = await archive(before[0],eid,"different-depth",step=.9)
    verified = await ok(TOOL,**a)
    test.assertEqual((verified["scope"],verified["entity_id"],verified["units"],verified["direction"]),
                     ("offline_two_arc_source_and_depth_schedule_audit_only",eid,"mm","source_vertex_order"))
    test.assertEqual((verified["level_count"],verified["cutting_segments"],verified["row_count"]),(3,9,17))
    test.assertEqual(verified["depths_mm"],A)
    test.assertEqual(verified["expected_depths_mm"],A)
    for field in ("geometry_matches","sha256_matches","report_structure_valid","depth_schedule_matches"):
        test.assertIs(verified[field],True)
    test.assertEqual((verified["source_identity"],verified["depth_setup_identity"],verified["machine_acceptance"]),
                     ("not_verified","not_verified","not_assessed"))
    test.assertAlmostEqual(verified["source_length_mm"],LENGTH,delta=1e-12)
    for field in ("max_xy_deviation_bound_mm","max_arc_center_delta_mm","max_arc_radius_delta_mm",
                  "max_arc_sweep_delta_deg","max_segment_length_delta_mm"):
        test.assertLess(verified[field],1e-12)
    test.assertEqual((await ok(TOOL,**b))["expected_depths_mm"],B)
    await reject(Z_MISMATCH,b | {"expected_max_stepdown_mm":1},"第 1 层","预期 Z = -1.0","报告 Z = -0.9")
    await reject(Z_MISMATCH,a | {"expected_final_depth_mm":2},"第 3 层","预期无此层")
    await reject("AUDIT_REPORT_SHA_MISMATCH",a | {"expected_audit_sha256":"0"*64})
    await reject(XY_MISMATCH,a | {"expected_work_origin_mm":[-8,-15.75]},"工件原点")
    await reject("STALE_DOCUMENT",a | {"expected_revision":before[0]["revision"]-1})
    await reject("PATH_OUTSIDE_WORKSPACE",a | {"audit_path":"../"+a["audit_path"]})
    await reject("FILE_NOT_FOUND",a | {"audit_path":"missing"+SUFFIX},"双真弧")
    test.assertEqual(await current_state(),before)
    test.assertEqual(files(),baseline_files | {a["audit_path"]:raw_a,b["audit_path"]:raw_b})

    archived = {a["audit_path"]:raw_a,b["audit_path"]:raw_b}
    doc = before[0]
    for stem,is_reverse in (("flipped",False),("reversed",True)):
        # Keep the same stable ID, revision is renewed on opening. A valid
        # archive from either different drawing cannot pass for the original.
        changed = json.loads(baseline_files[PROJECT])
        src = next(row for row in changed["entities"] if row["id"]==eid)
        original = src["vertices"]
        if is_reverse:
            src["vertices"] = [[*original[i][:2],-original[i-1][2] if i else 0] for i in (3,2,1,0)]
        else:
            original[2][2] = -1
        path = stem+".cad.json"
        (root / path).write_bytes(report_bytes(changed))
        doc = await ok("open_project",path=path,**guard(doc))
        candidate, raw = await archive(doc,eid,stem,reversed_trace=is_reverse,flipped=not is_reverse)
        archived[candidate["audit_path"]] = raw
        test.assertIs((await ok("cam_verify_audit_json",path=candidate["audit_path"],
                                expected_sha256=candidate["expected_audit_sha256"]))["sha256_matches"],True)
        test.assertTrue((await ok(TOOL,**candidate))["geometry_matches"])
        await reject(XY_MISMATCH,a | guard(doc),("第 1 层第 1 段" if is_reverse else "第 1 层第 3 段"))
        doc = await ok("open_project",path=PROJECT,**guard(doc))
        test.assertNotEqual(doc["document_id"],before[0]["document_id"])
        restored = await current_state()
        before_rejection = files()
        await reject("STALE_DOCUMENT",candidate)
        await reject(XY_MISMATCH,candidate | guard(doc),("第 1 层第 1 段" if is_reverse else "第 1 层第 3 段"))
        test.assertEqual(await ok(TOOL,**(a | guard(doc))),verified |
                         {"document_id":doc["document_id"],"revision":doc["revision"]})
        test.assertEqual(await current_state(),restored)
        test.assertEqual(files(),before_rejection)
    for name, original in (baseline_files | archived).items():
        test.assertEqual((root / name).read_bytes(),original)


class TwoArcTraceAuditTests(unittest.TestCase):
    def test_audit_rejects_lost_work_bridge_clearance(self):
        with TemporaryDirectory() as folder:
            root, commands = Path(folder).resolve(), Commands()

            def call(method, **args):
                return commands.call_local(method, args, root)

            offset = 100000
            origin = [-offset, -offset]
            gap = 1.0000001e-6
            trace = shape(points=((-5, 0), (5, 0), (5+gap, 0), (15+gap, 0)))
            vertices = [[v.x, v.y, v.bulge] for v in trace.vertices]
            eid = call("create_polyline", vertices_mm=vertices, closed=False,
                       **guard(call("get_document")))["entity_id"]
            doc = call("get_document")
            spec = SPEC | dict(work_origin_mm=origin,
                               stock_bounds_mm=[offset-30, offset-30, offset+30, offset+30])
            fields = dict(entity_ids=[eid], spec=spec, **guard(doc))
            preview = call("cam_preview", **fields)
            name = "translated"+SUFFIX
            call("cam_export_audit_json", output_path=name, plan_hash=preview["plan_hash"], **fields)
            before = (root/name).read_bytes()
            request = audit_args(doc, eid, name, sha256(before).hexdigest())
            request["expected_work_origin_mm"] = origin
            with self.assertRaisesRegex(WorkbenchError, "工件坐标") as err:
                call(TOOL, **request, expected_final_depth_mm=2.5, expected_max_stepdown_mm=1)
            self.assertEqual(err.exception.code, "INVALID_DEPTH_PROFILE_TWO_ARC_TRACE")
            self.assertEqual(call("get_document"), doc)
            self.assertEqual((root/name).read_bytes(), before)

    def test_same_endpoints_and_final_depth_cannot_replace_signed_arcs_or_layers(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd, server = Commands(), make_server(root)

            def local(ws,name,args):
                try:
                    return {"ok":True,"result":cmd.call_local(name,args,ws)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(name,**args):
                return (await server.call_tool(name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_two_arc_trace_audit(self,request,root))

    def test_snapshot_rechecked_after_successful_geometry_and_depth(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd = Commands()
            write_traces(root / SOURCE)
            doc = cmd.import_dxf(root / SOURCE, source_unit="mm", **cmd.guard())
            eid = cmd.list_entities(layer="FORWARD",**cmd.guard())["entities"][0]["id"]
            fields = dict(**cmd.guard(),entity_ids=[eid],spec=SPEC)
            archive = root / ("stable"+SUFFIX)
            cam = cmd.cam_preview(**fields)
            receipt = cmd.cam_export_audit_json(archive,plan_hash=cam["plan_hash"],**fields)
            args = args_for(doc,eid,archive.name,receipt["sha256"])
            original = extended_trace_audit._parse_report_json

            def mutate_after_snapshot(raw):
                archive.write_bytes(raw+b" ")
                return original(raw)

            with patch.object(extended_trace_audit,"_parse_report_json",side_effect=mutate_after_snapshot):
                with self.assertRaises(WorkbenchError) as error:
                    cmd.call_local(TOOL,args,root)
                self.assertEqual(error.exception.code,"TWO_ARC_TRACE_AUDIT_FILE_CHANGED")

    def test_strict_schema_requires_both_independent_depth_settings(self):
        async def exercise():
            server = make_server(Path("."))
            schema = next(row.input_schema for row in await server.list_tools() if row.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args = args_for({"document_id":"doc","revision":0},"entity","test"+SUFFIX,"a"*64)
            for key in ("expected_max_stepdown_mm","expected_final_depth_mm"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await server.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"expected_final_depth_mm":True},{"expected_max_stepdown_mm":"1"},
                        {"expected_work_origin_mm":[0,0,0]},{"output_path":"extra.json"}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
