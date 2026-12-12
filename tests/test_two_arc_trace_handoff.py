"""Prove the links in an offline handoff, not just its separate inputs."""

import asyncio
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import two_arc_trace_handoff as handoff
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_jdp_dxf_two_arc_chain import DXF, D_LAYER, JDP, J_LAYER, _jdp_shape, _r12_row
from test_jdp_preflight import drawing
from test_two_arc_trace_audit import A, SPEC, SUFFIX, TOOL as AUDIT_TOOL, args_for
from test_two_arc_trace_depth import LENGTH, ORIGIN, POINTS


TOOL = "verify_two_arc_trace_source_handoff"
PAIR_TOOL = "compare_jdp_dxf_two_arc_open_chain"
MISMATCH = "TWO_ARC_TRACE_HANDOFF_GEOMETRY_MISMATCH"
PROJECT, BACK, GAP = "handoff-two-arc.cad.json", "R12_BACK", "JDP_GAP"
SHIFT_J, SHIFT_D, NEAR_D = "both-shifted.jdp", "both-shifted.dxf", "near.dxf"
FLIP_D, AMBIG_D = "flipped.dxf", "ambiguous.dxf"


def _hash(path):
    return sha256(path.read_bytes()).hexdigest()


def _write_dxf(path, shift=0, *, flip=False, ambiguous=False):
    doc = ezdxf.new("R12")
    points = tuple((x + shift, y) for x, y in POINTS)
    if ambiguous:
        points = tuple((10-y,x-10) for x,y in points)
    last = -1 if flip else 1
    _r12_row(doc,D_LAYER,points,(1,0,last,0))
    _r12_row(doc,BACK,points[::-1],(-last,0,-1,0))
    doc.saveas(path)


def _sources(root, *, extra=False):
    (root / JDP).write_bytes(drawing([
        (J_LAYER,[_jdp_shape()]), (BACK,[_jdp_shape(back=True)]), (GAP,[_jdp_shape(gap=.00025)]),
    ])[0])
    _write_dxf(root / DXF)
    if extra:
        (root / SHIFT_J).write_bytes(drawing([(J_LAYER,[_jdp_shape(offset=.25)])])[0])
        _write_dxf(root / SHIFT_D,.25)
        _write_dxf(root / NEAR_D,6e-6)
        _write_dxf(root / FLIP_D,flip=True)
        _write_dxf(root / AMBIG_D,ambiguous=True)


def _sources_for(root, *, jdp=JDP, dxf=DXF, j_layer=J_LAYER, d_layer=D_LAYER):
    return dict(jdp_path=jdp,dxf_path=dxf,jdp_layer=j_layer,dxf_layer=d_layer,dxf_source_unit="mm",
                expected_jdp_sha256=_hash(root / jdp),expected_dxf_sha256=_hash(root / dxf))


async def exercise_two_arc_trace_handoff(test, request, root):
    async def ok(method, **args):
        result = await request(method,**args)
        test.assertTrue(result["ok"],result)
        return result["result"]

    async def reject(code, args, *notes):
        result = await request(TOOL,**args)
        test.assertFalse(result["ok"],result)
        test.assertEqual(result["error"]["code"],code,result)
        test.assertNotIn("result",result)
        for note in notes:
            test.assertIn(note,result["error"]["message"])

    async def state():
        doc = await ok("get_document")
        ctx = dict(document_id=doc["document_id"])
        return doc, await ok("get_selection",**ctx), await ok("cam_list",**ctx)

    async def archive(doc, eid, stem):
        path = stem+SUFFIX
        fields = dict(**guard(doc),entity_ids=[eid],spec=SPEC)
        preview = await ok("cam_preview",**fields)
        receipt = await ok("cam_export_audit_json",output_path=path,plan_hash=preview["plan_hash"],**fields)
        test.assertEqual((receipt["sha256"],receipt["row_count"]),(_hash(root / path),17))
        return args_for(doc,eid,path,receipt["sha256"])

    def files():
        return {p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}

    _sources(root,extra=True)
    loaded = await ok("import_dxf",path=DXF,source_unit="mm",**guard(await ok("get_document")))
    forward, = (await ok("list_entities",layer=D_LAYER,**guard(loaded)))["entities"]
    backward, = (await ok("list_entities",layer=BACK,**guard(loaded)))["entities"]
    eid, reverse_eid = forward["id"],backward["id"]
    await ok("create_line",start_mm=[-30,0],end_mm=[-25,0],**guard(loaded))
    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    before = await state()
    audit = await archive(before[0],eid,"forward")
    reverse_audit = await archive(before[0],reverse_eid,"backward")
    contents = files()
    source = _sources_for(root)
    args = audit | source
    checked = await ok(TOOL,**args)
    test.assertEqual((checked["scope"],checked["units"],checked["direction"],checked["source_identity"],
                      checked["depth_setup_identity"],checked["machine_acceptance"]),
                     ("offline_two_arc_source_drawing_audit_handoff_only","mm","dxf_and_current_drawing_order",
                      "not_verified","not_verified","not_assessed"))
    test.assertEqual((checked["document_id"],checked["revision"],checked["entity_id"]),
                     (before[0]["document_id"],before[0]["revision"],eid))
    test.assertEqual(checked["sha256"],dict(jdp=source["expected_jdp_sha256"],r12_dxf=source["expected_dxf_sha256"],
                                          audit=audit["expected_audit_sha256"]))
    test.assertEqual((checked["jdp_version"],checked["dxf_source_unit_evidence"],checked["work_origin_mm"]),
                     ("0x5021","explicit",ORIGIN))
    test.assertEqual((checked["level_count"],checked["cutting_segments"],checked["row_count"]),(3,9,17))
    test.assertEqual((checked["depths_mm"],checked["expected_depths_mm"]),(A,A))
    test.assertAlmostEqual(checked["source_length_mm"],LENGTH,delta=1e-12)
    for k in ("sha256_matches","source_pair_matches","drawing_matches_both_sources",
              "audit_matches_drawing","depth_schedule_matches"):
        test.assertIs(checked[k],True)
    test.assertIs(checked["dxf_reversed_from_jdp"],False)
    test.assertEqual(checked["dxf_joint_gaps_mm"],[0,0])
    test.assertGreater(max(checked["jdp_joint_gaps_mm"]),0)  # retain original Float32 residual
    test.assertLess(max(checked["jdp_joint_gaps_mm"]),1e-5)
    test.assertLess(max(checked["direct_source_to_drawing_max_bound_mm"].values()),1e-5)
    with_jdp_back = await ok(TOOL,**(args | {"jdp_layer":BACK}))
    test.assertIs(with_jdp_back["dxf_reversed_from_jdp"],True)
    test.assertEqual(with_jdp_back["depths_mm"],A)
    with_dxf_back = await ok(TOOL,**(reverse_audit | source | {"dxf_layer":BACK}))
    test.assertIs(with_dxf_back["dxf_reversed_from_jdp"],True)
    await reject(MISMATCH,args | {"dxf_layer":BACK},"源图到工程第 1 段","R12")
    await reject("TWO_ARC_TRACE_AUDIT_SOURCE_MISMATCH",audit | source | {
        "audit_path":reverse_audit["audit_path"],"expected_audit_sha256":reverse_audit["expected_audit_sha256"],
    },"图元 ID")

    shifted = _sources_for(root,jdp=SHIFT_J,dxf=SHIFT_D)
    test.assertIs((await ok(PAIR_TOOL,**shifted))["geometry_matches"],True)
    test.assertIs((await ok(AUDIT_TOOL,**audit))["depth_schedule_matches"],True)
    await reject(MISMATCH,audit | shifted,"源图到工程第 1 段","R12 原第 1 段")
    await reject(MISMATCH,audit | _sources_for(root,dxf=FLIP_D),"双源对照","JDP 第 3 段")
    await reject(MISMATCH,audit | _sources_for(root,dxf=AMBIG_D),"无法唯一确定整链方向")
    await reject(MISMATCH,args | {"jdp_layer":GAP},"双源对照","原接缝")
    await reject("TWO_ARC_TRACE_AUDIT_DEPTH_SCHEDULE_MISMATCH",args | {"expected_max_stepdown_mm":.9},"第 1 层")
    await reject("TWO_ARC_TRACE_AUDIT_SOURCE_MISMATCH",args | {"expected_work_origin_mm":[-8,-15.75]},"工件原点")
    await reject("REFERENCE_SHA_MISMATCH",args | {"expected_jdp_sha256":"0"*64})
    await reject("REFERENCE_SHA_MISMATCH",args | {"expected_dxf_sha256":"0"*64})
    await reject("AUDIT_REPORT_SHA_MISMATCH",args | {"expected_audit_sha256":"0"*64})
    await reject("PATH_OUTSIDE_WORKSPACE",args | {"audit_path":"../"+args["audit_path"]})
    await reject("STALE_DOCUMENT",args | {"expected_revision":before[0]["revision"]-1})
    test.assertEqual(await state(),before)
    test.assertEqual(files(),contents)

    reopened = await ok("open_project",path=PROJECT,**guard(before[0]))
    test.assertNotEqual(reopened["document_id"],before[0]["document_id"])
    await reject("STALE_DOCUMENT",args)
    test.assertEqual(await ok(TOOL,**(args | guard(reopened))),
                     checked | {"document_id":reopened["document_id"],"revision":reopened["revision"]})
    test.assertEqual(files(),contents)

    # On each adjacent comparison the displacement is only 0.000006 mm.
    # Direct JDP-to-project comparison must reject the 0.000012 mm offset.
    near = _sources_for(root,dxf=NEAR_D,j_layer=BACK)
    test.assertIs((await ok(PAIR_TOOL,**near))["geometry_matches"],True)
    await ok("move_entities",entity_ids=[eid],delta_mm=[12e-6,0],**guard(reopened))
    moved = await state()
    near_audit = await archive(moved[0],eid,"near")
    test.assertIs((await ok(AUDIT_TOOL,**near_audit))["depth_schedule_matches"],True)
    await reject(MISMATCH,near_audit | near,"源图到工程第 1 段","JDP 原第 3 段")
    test.assertEqual(await state(),moved)
    for key,raw in contents.items():
        test.assertEqual((root / key).read_bytes(),raw)


class TwoArcTraceHandoffTests(unittest.TestCase):
    def test_linked_source_and_archive_through_strict_mcp(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd, mcp = Commands(), make_server(root)

            def local(ws,name,args):
                try:
                    return {"ok":True,"result":cmd.call_local(name,args,ws)}
                except WorkbenchError as e:
                    return error_reply(e.code,str(e))

            async def request(name,**args):
                return (await mcp.call_tool(name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_two_arc_trace_handoff(self,request,root))

    def test_rechecks_all_three_files_after_xy_and_z_pass(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            _sources(root)
            cmd = Commands()
            doc = cmd.import_dxf(root / DXF,source_unit="mm",**cmd.guard())
            eid = cmd.list_entities(layer=D_LAYER,**cmd.guard())["entities"][0]["id"]
            params = dict(entity_ids=[eid],spec=SPEC,**cmd.guard())
            name = "handoff"+SUFFIX
            report = cmd.cam_export_audit_json(root / name,plan_hash=cmd.cam_preview(**params)["plan_hash"],**params)
            args = args_for(doc,eid,name,report["sha256"]) | _sources_for(root)
            original_read = handoff._verify_two_arc_trace_audit_evidence
            before = cmd.get_document()
            for target, expected in ((JDP,"REFERENCE_FILE_CHANGED"),(DXF,"REFERENCE_FILE_CHANGED"),
                                     (name,"TWO_ARC_TRACE_AUDIT_FILE_CHANGED")):
                file = root / target
                original = file.read_bytes()

                def change_after_audit(*args,**kw):
                    good = original_read(*args,**kw)
                    file.write_bytes(original+b" ")
                    return good

                with self.subTest(target=target), patch.object(
                    handoff,"_verify_two_arc_trace_audit_evidence",side_effect=change_after_audit,
                ):
                    with self.assertRaises(WorkbenchError) as error:
                        cmd.call_local(TOOL,args,root)
                    self.assertEqual(error.exception.code,expected)
                    self.assertEqual(file.read_bytes(),original+b" ")
                    self.assertEqual(cmd.get_document(),before)
                file.write_bytes(original)
            self.assertTrue(cmd.call_local(TOOL,args,root)["depth_schedule_matches"])

    def test_schema_requires_all_three_hashes_and_millimeters(self):
        async def exercise():
            mcp = make_server(Path("."))
            schema = next(t.input_schema for t in await mcp.list_tools() if t.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args = args_for({"document_id":"doc","revision":0},"id","test"+SUFFIX,"c"*64) | dict(
                jdp_path=JDP,dxf_path=DXF,jdp_layer=J_LAYER,dxf_layer=D_LAYER,dxf_source_unit="mm",
                expected_jdp_sha256="a"*64,expected_dxf_sha256="b"*64)
            for key in ("expected_jdp_sha256","expected_dxf_sha256","expected_audit_sha256",
                        "expected_final_depth_mm","expected_max_stepdown_mm","dxf_source_unit"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for invalid in ({"dxf_source_unit":"inch"}, {"expected_final_depth_mm":True},
                            {"expected_revision":False}, {"output_path":"unapproved.json"}):
                with self.subTest(invalid=invalid),self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args | invalid)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
