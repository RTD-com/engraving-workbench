"""Independent JDP and R12 test sources for a true two-arc chain."""

import asyncio
from hashlib import sha256
from math import cos, dist, pi, radians, sin
import os
from pathlib import Path
from struct import pack, unpack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import jdp_dxf_two_arc_chain as two_arc
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_jdp_dxf_open_chain import line_record
from test_jdp_preflight import drawing, unknown_composite
from test_two_arc_trace_depth import LENGTH, POINTS


TOOL = "compare_jdp_dxf_two_arc_open_chain"
ERROR = "COMPARE_TWO_ARC_OPEN_CHAIN"
JDP, DXF = "pair-arcs.jdp", "pair-arcs.dxf"
J_LAYER, D_LAYER = "JDP_ARCS", "R12_ARCS"
XY_EPS, ANG_EPS = 1e-5, 2e-5


def _jdp_shape(*, offset=0, gap=0, back=False, local_flip=False, disk_overlap=False):
    c2 = 9 if disk_overlap else 20
    b,c = (5+offset+gap,0),(c2-5+offset,0)
    first = (offset,0,5,pi,2*pi)
    second = (c2+offset,0,5,-pi,0)
    if back:
        records = (pack("<H5f",5,*second[:3],second[4],second[3]),line_record(c,b),
                   pack("<H5f",5,*first[:3],first[4],first[3]))
    else:
        records = (pack("<H5f",5,*first),line_record(*( (c,b) if local_flip else (b,c) )),
                   pack("<H5f",5,*second))
    return 1,pack("<II",0,3)+b"".join(records)


def _r12_row(doc, layer, points, bulges, closed=False):
    if layer not in doc.layers:
        doc.layers.new(layer)
    return doc.modelspace().add_polyline2d([(*p,b) for p,b in zip(points,bulges,strict=True)],format="xyb",
                                         close=closed,dxfattribs={"layer":layer})


def _fixture(root):
    jdp = [("JDP_ARCS",[_jdp_shape()]),("BACK",[_jdp_shape(back=True)]),("GAP",[_jdp_shape(gap=.00025)])]
    (root / JDP).write_bytes(drawing(jdp)[0])
    for name,source in (("local-flip.jdp",_jdp_shape(local_flip=True)),("overlap.jdp",_jdp_shape(disk_overlap=True))):
        (root / name).write_bytes(drawing([(J_LAYER,[source])])[0])
    (root / "unknown.jdp").write_bytes(drawing(jdp + [("UNKNOWN",[(1,unknown_composite())])])[0])
    (root / "extra.jdp").write_bytes(drawing([(J_LAYER,[_jdp_shape(),_jdp_shape()])])[0])

    r12 = ezdxf.new("R12")
    for layer,xy,bulges,closed in (
        (D_LAYER,POINTS,(1,0,1,0),False),("BACK",POINTS[::-1],(-1,0,-1,0),False),
        ("UPPER_SECOND",POINTS,(1,0,-1,0),False),("UPPER_BACK",POINTS[::-1],(1,0,-1,0),False),
        ("UPPER_BOTH",POINTS,(-1,0,-1,0),False),
        ("SHIFT",tuple((x+.25,y) for x,y in POINTS),(1,0,1,0),False),
        ("AMBIGUOUS",tuple((10-y,x-10) for x,y in POINTS),(1,0,1,0),False),
        ("TOUCH",((-5,0),(5,0),(10,-5),(10,5)),(1,0,1,0),False),
        ("INWARD",((-5,0),(5,0),(0,10),(0,20)),(1,0,1,0),False),
        ("HIDDEN",POINTS,(1,0,1,0),False),("CLOSED",POINTS,(1,0,1,0),True),
        ("TAIL",POINTS,(1,0,1,.2),False),
    ):
        _r12_row(r12,layer,xy,bulges,closed)
    r12.layers.get("HIDDEN").off()
    r12.saveas(root / DXF)

    other = ezdxf.new("R12")
    poly = _r12_row(other,D_LAYER,POINTS,(1,0,1,0))
    poly.vertices[2].dxf.location=(15,0,.0005)
    other.saveas(root / "nonplanar.dxf")
    raw = (root / DXF).read_bytes().replace(b"\r\n",b"\n")
    header = b"$ACADVER\n  1\nAC1009\n"
    assert raw.count(header)==1
    raw = raw.replace(header,header+b"  9\n$INSUNITS\n 70\n1\n",1)
    (root / "inches.dxf").write_bytes(raw.replace(b"\n",b"\r\n"))
    return {p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}


def _h(data):
    return sha256(data).hexdigest()


def _args(raw):
    return dict(jdp_path=JDP,dxf_path=DXF,jdp_layer=J_LAYER,dxf_layer=D_LAYER,dxf_source_unit="mm",
                expected_jdp_sha256=_h(raw[JDP]),expected_dxf_sha256=_h(raw[DXF]))


async def exercise_jdp_dxf_two_arc(test,request,root):
    async def ok(method,**args):
        r = await request(method,**args)
        test.assertTrue(r["ok"],r)
        return r["result"]

    async def reject(code, args, *, method=TOOL):
        r = await request(method,**args)
        test.assertFalse(r["ok"],r)
        test.assertEqual(r["error"]["code"],code,r)
        test.assertNotIn("result",r)

    raw = _fixture(root)
    args = _args(raw)
    before = await ok("get_document")
    ctx = dict(document_id=before["document_id"])
    selection,cam = await ok("get_selection",**ctx),await ok("cam_list",**ctx)
    good = await ok(TOOL,**args)
    test.assertEqual((good["scope"],good["units"],good["jdp_version"],good["dxf_source_unit_evidence"]),
                     ("selected_two_arc_open_chain_sources_only","mm","0x5021","explicit"))
    test.assertEqual((good["geometry_matches"],good["sha256_matches"],good["source_identity"],
                      good["machine_acceptance"],good["dxf_reversed"]),(True,True,"not_verified","not_assessed",False))
    test.assertEqual(good["sha256"],dict(jdp=_h(raw[JDP]),r12_dxf=_h(raw[DXF])))
    test.assertEqual(good["status"],"within_tolerance")
    test.assertLess(good["jdp_source_length_mm"]-LENGTH,XY_EPS)
    test.assertAlmostEqual(good["jdp_source_length_mm"],LENGTH,delta=XY_EPS)
    test.assertAlmostEqual(good["dxf_source_length_mm"],LENGTH,delta=1e-12)
    test.assertIsNone(good["first_excess_jdp_segment"])
    test.assertEqual([r["kind"] for r in good["segments"]],["arc","line","arc"])
    test.assertEqual([r["jdp_source_segment"] for r in good["segments"]],[1,2,3])
    test.assertEqual([r["dxf_source_segment"] for r in good["segments"]],[1,2,3])
    for record,cx in zip((good["segments"][0],good["segments"][2]),(0,20),strict=True):
        for label in ("jdp","dxf"):
            a = record[label]
            test.assertEqual(a["center_mm"],[cx,0])
            test.assertAlmostEqual(a["radius_mm"],5,delta=1e-12)
            test.assertAlmostEqual(a["sweep_deg"],180,delta=ANG_EPS)
            theta = radians(a["start_deg"]+a["sweep_deg"]/2)
            test.assertLess(dist((cx+5*cos(theta),5*sin(theta)),(cx,-5)),XY_EPS)
    def f32(value):
        return unpack("<f",pack("<f",value))[0]
    source_joins = ((5*cos(f32(2*pi)),5*sin(f32(2*pi))),
                    (20+5*cos(f32(-pi)),5*sin(f32(-pi))))
    for got,pos,wanted in zip(good["jdp_joint_gaps_mm"],source_joins,((5,0),(15,0)),strict=True):
        test.assertAlmostEqual(got,dist(pos,wanted),delta=1e-12)
        test.assertGreater(got,0)
    test.assertEqual(good["dxf_joint_gaps_mm"],[0,0])

    backwards = await ok(TOOL,**(args | {"dxf_layer":"BACK","expected_dxf_sha256":args["expected_dxf_sha256"].upper()}))
    test.assertTrue(backwards["geometry_matches"] and backwards["dxf_reversed"])
    test.assertEqual([r["dxf_source_segment"] for r in backwards["segments"]],[3,2,1])
    j_back = await ok(TOOL,**(args | {"jdp_layer":"BACK"}))
    test.assertTrue(j_back["geometry_matches"] and j_back["dxf_reversed"])
    test.assertAlmostEqual(j_back["segments"][0]["jdp"]["sweep_deg"],-180,delta=ANG_EPS)
    for layer,jd,dx in (("UPPER_SECOND",3,3),("UPPER_BACK",3,1),("UPPER_BOTH",1,1),("SHIFT",1,1)):
        result = await ok(TOOL,**(args | {"dxf_layer":layer}))
        test.assertFalse(result["geometry_matches"])
        test.assertEqual((result["status"],result["first_excess_jdp_segment"],result["first_excess_dxf_segment"]),
                         ("outside_tolerance",jd,dx))
        test.assertTrue(result["sha256_matches"])
        if layer.startswith("UPPER"):
            arc = result["segments"][jd-1]
            test.assertLess(max(arc["endpoint_deviations_mm"]),XY_EPS)
            test.assertFalse(arc["same_direction"])
            test.assertAlmostEqual(arc["dxf"]["sweep_deg"],-180,delta=ANG_EPS)
    ambiguous = await ok(TOOL,**(args | {"dxf_layer":"AMBIGUOUS"}))
    test.assertFalse(ambiguous["geometry_matches"])
    test.assertEqual(ambiguous["status"],"direction_ambiguous")
    test.assertIsNone(ambiguous["dxf_reversed"])
    test.assertIsNone(ambiguous["first_excess_jdp_segment"])
    test.assertEqual(ambiguous["segments"],[])

    gap = await ok(TOOL,**(args | {"jdp_layer":"GAP"}))
    test.assertFalse(gap["geometry_matches"])
    test.assertEqual((gap["first_excess_jdp_segment"],gap["first_excess_joint_after_jdp_segment"]),(1,1))
    test.assertAlmostEqual(gap["jdp_joint_gaps_mm"][0],dist(source_joins[0],(f32(5+.00025),0)),delta=1e-12)
    for code,bad in (
        ("REFERENCE_SHA_MISMATCH",{"expected_jdp_sha256":"0"*64}),
        ("REFERENCE_SHA_MISMATCH",{"expected_dxf_sha256":"0"*64}),
        ("PATH_OUTSIDE_WORKSPACE",{"jdp_path":"../"+JDP}),
        ("COMPARE_HIDDEN_LAYER",{"dxf_layer":"HIDDEN"}),(ERROR,{"dxf_layer":"TOUCH"}),
        (ERROR,{"dxf_layer":"INWARD"}),(ERROR,{"dxf_layer":"TAIL"}),(ERROR,{"dxf_layer":"CLOSED"}),
    ):
        await reject(code,args | bad)
    for name,code in (("local-flip.jdp","UNSUPPORTED_GEOMETRY"),("overlap.jdp",ERROR),
                      ("unknown.jdp","UNSUPPORTED_GEOMETRY"),("extra.jdp","COMPARE_ENTITY_COUNT"),
                      ("nonplanar.dxf",ERROR),("inches.dxf","UNIT_MISMATCH")):
        typ=Path(name).suffix[1:]
        await reject(code,args | {f"{typ}_path":name,f"expected_{typ}_sha256":_h(raw[name])})
    await reject("COMPARE_EXTENDED_OPEN_CHAIN",args,method="compare_jdp_dxf_extended_open_chain")
    legacy = {k:v for k,v in args.items() if not k.startswith("expected_")}
    await reject("COMPARE_OPEN_CHAIN",legacy | {"tolerance_mm":XY_EPS},method="compare_jdp_dxf_open_line_arc_chain")
    test.assertEqual(await ok("get_document"),before)
    test.assertEqual(await ok("get_selection",**ctx),selection)
    test.assertEqual(await ok("cam_list",**ctx),cam)
    test.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()},raw)


class JdpDxfTwoArcTests(unittest.TestCase):
    def test_independent_sources_and_both_whole_chain_directions(self):
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            cmd,mcp=Commands(),make_server(root)

            def local(ws,name,args):
                try:
                    return {"ok":True,"result":cmd.call_local(name,args,ws)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(name,**args):
                return (await mcp.call_tool(name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_jdp_dxf_two_arc(self,request,root))

    def test_digest_bytes_have_to_remain_current_and_are_not_links(self):
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            raw=_fixture(root)
            args=_args(raw)
            cmd=Commands()
            hard=root / "linked.jdp"
            hard.hardlink_to(root/JDP)
            with self.assertRaises(WorkbenchError) as error:
                cmd.call_local(TOOL,args | {"jdp_path":hard.name},root)
            self.assertEqual(error.exception.code,"INVALID_FILE")
            hard.unlink()
            if os.name!="nt":
                sym=root / "linked.dxf"
                sym.symlink_to(root/DXF)
                with self.assertRaises(WorkbenchError) as error:
                    cmd.call_local(TOOL,args | {"dxf_path":sym.name},root)
                self.assertEqual(error.exception.code,"INVALID_FILE")
            real=two_arc._read_dxf
            for file in (JDP,DXF):
                path=root/file

                def changed(*suffix):
                    result=real(*suffix)
                    path.write_bytes(raw[file]+b"changed")
                    return result
                try:
                    with self.subTest(file=file),patch.object(two_arc,"_read_dxf",side_effect=changed), \
                            self.assertRaises(WorkbenchError) as error:
                        cmd.call_local(TOOL,args,root)
                    self.assertEqual(error.exception.code,"REFERENCE_FILE_CHANGED")
                finally:
                    path.write_bytes(raw[file])

    def test_strict_schema_keeps_file_hashes_and_mm_mandatory(self):
        async def exercise():
            mcp=make_server(Path("."))
            schema=next(row.input_schema for row in await mcp.list_tools() if row.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args=_args({JDP:b"j",DXF:b"d"})
            for key in ("dxf_source_unit","expected_jdp_sha256","expected_dxf_sha256"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"dxf_source_unit":"in"},{"expected_dxf_sha256":"abc"},{"dxf_reversed":True},
                        {"tolerance_mm":.1},{"output_path":"none.json"}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
