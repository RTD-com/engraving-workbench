"""Bind a saved v1 closed profile to current synthetic plate, XY and expected Z."""

import asyncio
from hashlib import sha256
import json
from math import dist, pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import capsule_plate_audit
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_mounting_plate import BASE, SPEC


TOOL = "verify_capsule_plate_offline_audit"
XY_ERROR = "CAPSULE_PLATE_AUDIT_SOURCE_MISMATCH"
Z_ERROR = "CAPSULE_PLATE_AUDIT_DEPTH_SCHEDULE_MISMATCH"
GEOMETRY_ERROR = "UNSUPPORTED_CAPSULE_PLATE_AUDIT_GEOMETRY"
SUFFIX = ".cam-audit.json"
PROJECT = "audit-plate.cad.json"
PLATE = {k:v for k,v in BASE.items() if not k.endswith("_layer")}
DEPTHS = [-1,-2,-2.5]


def arguments(doc, ids, name, digest):
    return dict(**guard(doc), outline_entity_id=ids[0], hole_entity_ids=ids[1:],
                audit_path=name, expected_audit_sha256=digest,
                expected_work_origin_mm=[10,-5], expected_tool_diameter_mm=4,
                expected_final_depth_mm=2.5, expected_max_stepdown_mm=1)


def check_report_geometry(test, report, ids, left_x, depths):
    # Independent literal work-coordinate positions, true semicircles and
    # analytical lengths, not the command's internal construction helpers.
    test.assertEqual([l["z_mm"] for l in report["levels"]],depths)
    test.assertEqual(report["work_origin_mm"],[10,-5])
    shapes = (
        ([(left_x+2,10),(left_x-2,10),(left_x+2,10)],[(left_x,10),(left_x,10)],2,4*pi),
        ([(52,10),(48,10),(52,10)],[(50,10),(50,10)],2,4*pi),
        ([(10,-2),(50,-2),(50,22),(10,22),(10,-2)],[None,(50,10),None,(10,10)],12,80+24*pi),
    )
    for layer,z in zip(report["levels"],depths,strict=True):
        test.assertEqual([p["entity_id"] for p in layer["paths"]],ids[1:]+ids[:1])
        test.assertEqual([(p["role"],p["side"]) for p in layer["paths"]],
                         [("hole","inside"),("hole","inside"),("outer","outside")])
        for p,(points,centers,r,length) in zip(layer["paths"],shapes,strict=True):
            test.assertEqual(p["stock_sweep"]["cutter_radius_mm"],2)
            test.assertAlmostEqual(p["cut_length_mm"],length,delta=1e-10)
            cuts = [row for row in p["rows"] if row["motion"]=="cut"]
            for row,a,b,c in zip(cuts,points[:-1],points[1:],centers,strict=True):
                test.assertLess(dist(row["start_mm"],(*a,z)),1e-10)
                test.assertLess(dist(row["end_mm"],(*b,z)),1e-10)
                test.assertEqual(row["geometry"],"line" if c is None else "arc")
                if c is not None:
                    test.assertLess(dist(row["center_mm"],(*c,z)),1e-10)
                    test.assertAlmostEqual(row["radius_mm"],r,delta=1e-10)
                    test.assertAlmostEqual(row["sweep_deg"],180,delta=1e-10)


async def exercise_capsule_plate_audit(test, request, root):
    async def ok(method, **args):
        reply = await request(method,**args)
        test.assertTrue(reply["ok"],reply)
        return reply["result"]

    async def reject(code,args,*notes,tool=TOOL):
        reply = await request(tool,**args)
        test.assertFalse(reply["ok"],reply)
        test.assertEqual(reply["error"]["code"],code,reply)
        test.assertNotIn("result",reply)
        for note in notes:
            test.assertIn(note,reply["error"]["message"])

    async def state():
        doc = await ok("get_document")
        ctx = dict(document_id=doc["document_id"])
        return doc, await ok("get_selection",**ctx), await ok("cam_list",**ctx)

    async def archive(doc, ids, stem, *, left_x=10, step=1):
        name = stem+SUFFIX
        cam_args = dict(**guard(doc),entity_ids=ids,spec=SPEC | {"max_stepdown_mm":step})
        preview = await ok("cam_preview",**cam_args)
        receipt = await ok("cam_export_audit_json",output_path=name,plan_hash=preview["plan_hash"],**cam_args)
        raw = (root/name).read_bytes()
        digest = sha256(raw).hexdigest()
        test.assertEqual(receipt["sha256"],digest)
        check_report_geometry(test,json.loads(raw),ids,left_x,DEPTHS if step==1 else [-.9,-1.8,-2.5])
        return arguments(doc,ids,name,digest),raw

    initial = {p.name for p in root.iterdir()}
    created = await ok("create_capsule_mounting_plate",**PLATE,**guard(await ok("get_document")))
    ids = created["entity_ids"]
    await ok("save_project_as",path=PROJECT,**guard(created))
    baseline = await state()
    saved = (root/PROJECT).read_bytes()
    args, raw = await archive(baseline[0],ids,"before-move")
    answer = await ok(TOOL,**args)
    test.assertEqual((answer["scope"],answer["machine_acceptance"],answer["source_identity"]),
                     ("offline_capsule_plate_source_and_depth_audit_only","not_assessed","not_verified"))
    test.assertEqual((answer["level_count"],answer["path_count"],answer["cutting_segments"]),(3,9,24))
    test.assertEqual(answer["path_entity_order"],ids[1:]+ids[:1])
    test.assertEqual(answer["depths_mm"],DEPTHS)
    for k in ("sha256_matches","report_structure_valid","geometry_matches","cutter_radius_matches","depth_schedule_matches"):
        test.assertIs(answer[k],True)
    test.assertLess(answer["max_xy_deviation_bound_mm"],1e-10)

    reverse = args | {"hole_entity_ids":ids[1:][::-1]}
    await reject(XY_ERROR,reverse,"第 1 层孔 1","孔顺序")
    await reject(XY_ERROR,args | {"expected_work_origin_mm":[10,-4.75]},"工件原点")
    await reject(XY_ERROR,args | {"expected_tool_diameter_mm":4.1},"第 1 层孔 1","刀半径")
    await reject(GEOMETRY_ERROR,args | {"expected_tool_diameter_mm":8},"内补偿")
    await reject("AUDIT_REPORT_SHA_MISMATCH",args | {"expected_audit_sha256":"0"*64})
    await reject("PATH_OUTSIDE_WORKSPACE",args | {"audit_path":"../"+args["audit_path"]})
    await reject("STALE_DOCUMENT",args | {"expected_revision":baseline[0]["revision"]-1})
    await reject("INVALID_ARGUMENT",args | {"hole_entity_ids":[ids[1],ids[1]]})
    different, raw_b = await archive(baseline[0],ids,"different-depth",step=.9)
    await reject(Z_ERROR,different,"第 1 层","-0.9")
    test.assertEqual((await ok(TOOL,**(different | {"expected_max_stepdown_mm":.9})))["depths_mm"],[-.9,-1.8,-2.5])

    def reverse_right_semicircle(level):
        outer = level["paths"][2]
        arc = next(row for row in outer["rows"] if row["geometry"]=="arc")
        test.assertAlmostEqual(arc["sweep_deg"],180)
        arc["sweep_deg"] *= -1  # Same endpoints and length, opposite half-circle.
        # The new right edge is at X=50 instead of 62. With cutter R2,
        # the reported swept right edge is at 52; other bounds stay unchanged.
        stock = outer["stock_sweep"]
        stock["swept_bounds_mm"][2] = 52
        stock["edge_margins_mm"]["right"] = stock["stock_bounds_mm"][2] - 52

    def alternate_archive(stem, altered):
        name = stem+SUFFIX
        payload = json.dumps(altered,ensure_ascii=False).encode()
        (root/name).write_bytes(payload)
        return name,payload,sha256(payload).hexdigest()

    # A single altered layer violates the fixed-depth archive contract.
    altered = json.loads(raw)
    reverse_right_semicircle(altered["levels"][2])
    final_arc_name,raw_final_arc,final_digest = alternate_archive("final-layer-complement",altered)
    await reject("INVALID_AUDIT_REPORT",{"path":final_arc_name,"expected_sha256":final_digest},
                 "levels[2].paths[2]","第一层不一致",tool="cam_verify_audit_json")
    await reject("INVALID_AUDIT_REPORT",args | {"audit_path":final_arc_name,
                                                "expected_audit_sha256":final_digest},
                 "levels[2].paths[2]","第一层不一致")

    # Apply the same alternate geometry at every depth: general readback
    # can accept it, but only the source binding knows it is the wrong arc.
    altered = json.loads(raw)
    for level in altered["levels"]:
        reverse_right_semicircle(level)
    changed_arc_name,raw_arc,arc_digest = alternate_archive("each-layer-complement",altered)
    accepted = await ok("cam_verify_audit_json",path=changed_arc_name,expected_sha256=arc_digest)
    test.assertTrue(accepted["sha256_matches"])
    test.assertEqual(accepted["row_count"],altered["row_count"])
    await reject(XY_ERROR,args | {"audit_path":changed_arc_name,"expected_audit_sha256":arc_digest},
                 "第 1 层外轮廓第 2 段","扫角")
    test.assertEqual(await state(),baseline)

    moved = await ok("move_capsule_mounting_holes",outline_entity_id=ids[0],hole_entity_ids=ids[1:],
                     target_centers_mm=[[20.5,5],[60,5]],minimum_wall_mm=5,preview=False,**guard(baseline[0]))
    moved_args = args | guard(moved)
    after_move = await state()
    await ok("cam_verify_audit_json",path=args["audit_path"],expected_sha256=args["expected_audit_sha256"])
    await reject(XY_ERROR,moved_args,"第 1 层孔 1第 1 段")
    fresh, raw_after = await archive(after_move[0],ids,"after-move",left_x=10.5)
    test.assertTrue((await ok(TOOL,**fresh))["geometry_matches"])
    test.assertEqual(await state(),after_move)
    test.assertEqual((root/PROJECT).read_bytes(),saved)
    test.assertEqual({p.name for p in root.iterdir()},initial | {
        PROJECT,args["audit_path"],different["audit_path"],final_arc_name,changed_arc_name,fresh["audit_path"],
    })

    undone = await ok("undo",**guard(after_move[0]))
    reopened = await ok("open_project",path=PROJECT,**guard(undone))
    before_check = await state()
    test.assertNotEqual(reopened["document_id"],baseline[0]["document_id"])
    test.assertTrue((await ok(TOOL,**(args | guard(reopened))))["geometry_matches"])
    await reject(XY_ERROR,fresh | guard(reopened),"孔 1")
    test.assertEqual(await state(),before_check)
    for name, data in ((PROJECT,saved),(args["audit_path"],raw),(different["audit_path"],raw_b),
                       (final_arc_name,raw_final_arc),(changed_arc_name,raw_arc),(fresh["audit_path"],raw_after)):
        test.assertEqual((root/name).read_bytes(),data)


class CapsulePlateAuditTests(unittest.TestCase):
    def test_strict_dispatch_binds_all_paths_and_depths_to_current_plate(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            marker = root/".engraving.lock"
            marker.write_bytes(b"desk")
            cmd, server = Commands(), make_server(root)

            def local(ws,tool,args):
                try:
                    return {"ok":True,"result":cmd.call_local(tool,args,ws)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(method,**args):
                return (await server.call_tool(method,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_capsule_plate_audit(self,request,root))
            self.assertEqual(marker.read_bytes(),b"desk")

    def test_read_stability_and_unsupported_vertical_plate(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd = Commands()
            ids = cmd.create_capsule_mounting_plate(**PLATE,**cmd.guard())["entity_ids"]
            fields = dict(**cmd.guard(),entity_ids=ids,spec=SPEC)
            path = root/("stable"+SUFFIX)
            receipt = cmd.cam_export_audit_json(path,plan_hash=cmd.cam_preview(**fields)["plan_hash"],**fields)
            args = arguments(cmd.get_document(),ids,path.name,receipt["sha256"])
            original = capsule_plate_audit._parse_report_json

            def mutate_after_snapshot(raw):
                path.write_bytes(raw+b" ")
                return original(raw)

            with patch.object(capsule_plate_audit,"_parse_report_json",side_effect=mutate_after_snapshot):
                with self.assertRaises(WorkbenchError) as error:
                    cmd.call_local(TOOL,args,root)
                self.assertEqual(error.exception.code,"CAPSULE_PLATE_AUDIT_FILE_CHANGED")
            vertical = cmd.create_capsule_mounting_plate(**(PLATE | {"width_mm":20,"height_mm":60}),**cmd.guard())
            args = arguments(cmd.get_document(),vertical["entity_ids"],path.name,receipt["sha256"])
            with self.assertRaises(WorkbenchError) as error:
                cmd.call_local(TOOL,args,root)
            self.assertEqual(error.exception.code,GEOMETRY_ERROR)

    def test_strict_input_requires_independent_settings_and_disallows_output(self):
        async def exercise():
            server = make_server(Path("."))
            schema = next(row.input_schema for row in await server.list_tools() if row.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args = arguments({"document_id":"doc","revision":0},["outer","one","two"],"a"+SUFFIX,"a"*64)
            for key in ("expected_max_stepdown_mm","expected_final_depth_mm","expected_tool_diameter_mm",
                        "expected_work_origin_mm","expected_audit_sha256"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await server.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"expected_final_depth_mm":True},{"expected_max_stepdown_mm":"1"},
                        {"expected_work_origin_mm":[0,0,0]},{"expected_tool_diameter_mm":float("inf")},
                        {"hole_entity_ids":["one"]},{"output_path":"extra.json"}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
