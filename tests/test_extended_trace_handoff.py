"""One independently checkable handoff from synthetic source drawings to an offline report."""

import asyncio
from hashlib import sha256
from math import pi, tan
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import extended_trace_handoff as handoff
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server

from test_ai_2d_roundtrip import guard
from test_extended_mixed_trace_depth import LENGTH, P, B, C, Q, T
from test_extended_trace_audit import ORIGIN, SPEC, SUFFIX
from test_extended_trace_depth_schedule import TOOL as DEPTH_TOOL
from test_jdp_dxf_open_chain import line_record
from test_jdp_preflight import drawing


TOOL = "verify_extended_trace_source_handoff"
SOURCE_TOOL = "compare_jdp_dxf_extended_open_chain"
GEOMETRY = "EXTENDED_TRACE_HANDOFF_GEOMETRY_MISMATCH"
JDP, DXF = "handoff.jdp", "handoff.dxf"
SHIFT_J, SHIFT_D, NEAR_D = "shifted.jdp", "shifted.dxf", "near.dxf"
PROJECT = "handoff.cad.json"
J_LAYER, D_LAYER, REVERSE = "JDP_TRACE", "R12_TRACE", "R12_BACK"


def _points(delta):
    return tuple((x+delta,y) for x,y in (P,B,C,Q,T))


def _write_jdp(path, delta):
    p,b,c,q,t = _points(delta)
    # True arc parameters are written independently of the R12 bulge.
    rows = (line_record(p,b),pack("<H5f",5,10+delta,0,5,pi,3*pi/2),line_record(c,q),line_record(q,t))
    path.write_bytes(drawing([(J_LAYER,[(1,pack("<II",0,4)+b"".join(rows))])])[0])


def _write_dxf(path, delta):
    dxf = ezdxf.new("R12")
    points = _points(delta)
    bulge = tan(pi/8)
    for layer,xy,bulges in ((D_LAYER,points,(0,bulge,0,0,0)),(REVERSE,points[::-1],(0,0,-bulge,0,0))):
        dxf.layers.new(layer)
        dxf.modelspace().add_polyline2d([(*p,b) for p,b in zip(xy,bulges,strict=True)],format="xyb",
                                       dxfattribs={"layer":layer})
    dxf.saveas(path)


def _sources(root):
    for j,d,delta in ((JDP,DXF,0),(SHIFT_J,SHIFT_D,.25)):
        _write_jdp(root / j,delta)
        _write_dxf(root / d,delta)
    _write_dxf(root / NEAR_D,6e-6)


def _hash(path):
    return sha256(path.read_bytes()).hexdigest()


def _source_args(root,jdp=JDP,dxf=DXF,layer=D_LAYER):
    return dict(jdp_path=jdp,dxf_path=dxf,jdp_layer=J_LAYER,dxf_layer=layer,dxf_source_unit="mm",
                expected_jdp_sha256=_hash(root / jdp),expected_dxf_sha256=_hash(root / dxf))


def _audit_args(doc,entity,path,digest):
    return dict(**guard(doc),entity_id=entity,audit_path=path,expected_audit_sha256=digest,
                expected_work_origin_mm=ORIGIN,expected_final_depth_mm=2.5,expected_max_stepdown_mm=1)


async def exercise_extended_trace_handoff(test, request, root):
    async def ok(method, **args):
        reply = await request(method,**args)
        test.assertTrue(reply["ok"],reply)
        return reply["result"]

    async def reject(code,args,*notes):
        reply = await request(TOOL,**args)
        test.assertFalse(reply["ok"],reply)
        test.assertEqual(reply["error"]["code"],code,reply)
        test.assertNotIn("result",reply)
        for note in notes:
            test.assertIn(note,reply["error"]["message"])

    async def state():
        doc = await ok("get_document")
        ctx = dict(document_id=doc["document_id"])
        return doc,await ok("get_selection",**ctx),await ok("cam_list",**ctx)

    async def make_audit(doc,entity,name):
        args = dict(**guard(doc),entity_ids=[entity],spec=SPEC)
        preview = await ok("cam_preview",**args)
        a = await ok("cam_export_audit_json",**args,output_path=name,plan_hash=preview["plan_hash"])
        digest = _hash(root/name)
        test.assertEqual(a["sha256"],digest)
        return _audit_args(doc,entity,name,digest)

    def files():
        return {p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}

    _sources(root)
    original = files()
    loaded = await ok("import_dxf",path=DXF,source_unit="mm",**guard(await ok("get_document")))
    entities = [(await ok("list_entities",layer=layer,**guard(loaded)))["entities"][0]["id"]
                for layer in (D_LAYER,REVERSE)]
    await ok("create_line",start_mm=[-30,0],end_mm=[-25,0],**guard(loaded))
    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    before = await state()
    forward = await make_audit(before[0],entities[0],"forward"+SUFFIX)
    reverse = await make_audit(before[0],entities[1],"reverse"+SUFFIX)
    prepared = files()

    args = forward | _source_args(root)
    result = await ok(TOOL,**args)
    test.assertEqual((result["scope"],result["units"],result["direction"],result["source_identity"],
                      result["depth_setup_identity"],result["machine_acceptance"]),
                     ("offline_four_segment_source_drawing_audit_handoff_only","mm","dxf_and_current_drawing_order",
                      "not_verified","not_verified","not_assessed"))
    test.assertEqual((result["entity_id"],result["document_id"],result["revision"]),
                     (entities[0],before[0]["document_id"],before[0]["revision"]))
    test.assertEqual((result["level_count"],result["cutting_segments"],result["row_count"]),(3,12,20))
    test.assertEqual(result["depths_mm"],[-1,-2,-2.5])
    test.assertEqual(result["expected_depths_mm"],result["depths_mm"])
    test.assertAlmostEqual(result["source_length_mm"],LENGTH,delta=1e-12)
    test.assertEqual(result["work_origin_mm"],ORIGIN)
    test.assertEqual(result["sha256"],dict(jdp=args["expected_jdp_sha256"],r12_dxf=args["expected_dxf_sha256"],
                                         audit=args["expected_audit_sha256"]))
    test.assertEqual(result["dxf_source_unit_evidence"],"explicit")
    test.assertFalse(result["dxf_reversed_from_jdp"])
    test.assertTrue(all(result[key] is True for key in (
        "sha256_matches","source_pair_matches","drawing_matches_both_sources","audit_matches_drawing","depth_schedule_matches")))
    for delta in result["direct_source_to_drawing_max_bound_mm"].values():
        test.assertLess(delta,1e-5)

    both_shifted = _source_args(root,SHIFT_J,SHIFT_D)
    test.assertTrue((await ok(SOURCE_TOOL,**both_shifted))["geometry_matches"])
    test.assertTrue((await ok(DEPTH_TOOL,**forward))["depth_schedule_matches"])
    await reject(GEOMETRY,forward | both_shifted,"源图到工程第 1 段","R12")
    await reject(GEOMETRY,forward | _source_args(root,JDP,SHIFT_D),"双源对照","JDP 第 1 段")
    reverse_sources = _source_args(root,layer=REVERSE)
    linked = await ok(TOOL,**(reverse | reverse_sources))
    test.assertTrue(linked["dxf_reversed_from_jdp"])
    test.assertEqual(linked["source_length_mm"],result["source_length_mm"])
    await reject(GEOMETRY,forward | reverse_sources,"源图到工程第 1 段")
    await reject("EXTENDED_TRACE_AUDIT_SOURCE_MISMATCH",
                 reverse | reverse_sources | {"audit_path":forward["audit_path"],
                                              "expected_audit_sha256":forward["expected_audit_sha256"]},
                 "图元 ID")
    await reject("EXTENDED_TRACE_AUDIT_DEPTH_SCHEDULE_MISMATCH",args | {"expected_max_stepdown_mm":.9},"第 1 层")
    await reject("REFERENCE_SHA_MISMATCH",args | {"expected_dxf_sha256":"0"*64})
    await reject("AUDIT_REPORT_SHA_MISMATCH",args | {"expected_audit_sha256":"0"*64})
    await reject("PATH_OUTSIDE_WORKSPACE",args | {"audit_path":"../"+args["audit_path"]})
    await reject("STALE_DOCUMENT",args | {"expected_revision":before[0]["revision"]-1})
    test.assertEqual(await state(),before)
    test.assertEqual(files(),prepared)

    reopened = await ok("open_project",path=PROJECT,**guard(before[0]))
    again = await ok(TOOL,**(args | guard(reopened)))
    test.assertEqual(again,result | {"document_id":reopened["document_id"],"revision":reopened["revision"]})
    test.assertEqual(files(),prepared)

    # Adjacent checks must not spend the XY tolerance twice. A 6 µm
    # source-to-source error plus another 6 µm at the current CAD position
    # still gives a direct 12 µm JDP-to-CAD error.
    near = _source_args(root,JDP,NEAR_D)
    test.assertTrue((await ok(SOURCE_TOOL,**near))["geometry_matches"])
    await ok("move_entities",entity_ids=[entities[0]],delta_mm=[12e-6,0],**guard(reopened))
    moved = await state()
    close_audit = await make_audit(moved[0],entities[0],"near"+SUFFIX)
    test.assertTrue((await ok(DEPTH_TOOL,**close_audit))["depth_schedule_matches"])
    await reject(GEOMETRY,close_audit | near,"源图到工程第 1 段","JDP 原第 1 段")
    test.assertEqual(await state(),moved)
    for n,raw in original.items():
        test.assertEqual((root/n).read_bytes(),raw)


class ExtendedTraceHandoffTests(unittest.TestCase):
    def test_handoff_requires_same_absolute_geometry_through_strict_mcp(self):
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
                asyncio.run(exercise_extended_trace_handoff(self,request,root))

    def test_each_read_file_is_rechecked_after_combining_evidence(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            _sources(root)
            cmd = Commands()
            doc = cmd.import_dxf(root / DXF, source_unit="mm",**cmd.guard())
            eid = cmd.list_entities(layer=D_LAYER,**cmd.guard())["entities"][0]["id"]
            args = dict(**cmd.guard(),entity_ids=[eid],spec=SPEC)
            preview = cmd.cam_preview(**args)
            name = "audit"+SUFFIX
            receipt = cmd.cam_export_audit_json(root/name,**args,plan_hash=preview["plan_hash"])
            all_args = _source_args(root) | _audit_args(doc,eid,name,receipt["sha256"])
            real = handoff.verify_depth_schedule
            for file,code in ((JDP,"REFERENCE_FILE_CHANGED"),(DXF,"REFERENCE_FILE_CHANGED"),
                              (name,"EXTENDED_TRACE_AUDIT_FILE_CHANGED")):
                path = root/file
                before = path.read_bytes()

                def changed(audit, expected):
                    result = real(audit,expected)
                    path.write_bytes(before+b"changed")
                    return result

                try:
                    with self.subTest(file=file),patch.object(handoff,"verify_depth_schedule",side_effect=changed), \
                            self.assertRaises(WorkbenchError) as error:
                        cmd.call_local(TOOL,all_args,root)
                    self.assertEqual(error.exception.code,code)
                    self.assertEqual(cmd.get_document(),doc)
                finally:
                    path.write_bytes(before)

    def test_schema_requires_explicit_sources_and_setup(self):
        async def exercise():
            mcp = make_server(Path("."))
            schema = next(row.input_schema for row in await mcp.list_tools() if row.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args = dict(document_id="doc",expected_revision=0,entity_id="id",jdp_path=JDP,dxf_path=DXF,
                        audit_path="example"+SUFFIX,jdp_layer=J_LAYER,dxf_layer=D_LAYER,dxf_source_unit="mm",
                        expected_jdp_sha256="a"*64,expected_dxf_sha256="b"*64,expected_audit_sha256="c"*64,
                        expected_work_origin_mm=ORIGIN,expected_final_depth_mm=2.5,expected_max_stepdown_mm=1)
            for key in ("expected_jdp_sha256","expected_dxf_sha256","expected_audit_sha256","expected_work_origin_mm",
                        "dxf_source_unit","expected_max_stepdown_mm"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,{n:v for n,v in args.items() if n!=key})
            for bad in ({"dxf_source_unit":"in"},{"expected_audit_sha256":"foo"},{"reverse_drawing":True},
                        {"output_path":"out.json"},{"expected_final_depth_mm":False}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
