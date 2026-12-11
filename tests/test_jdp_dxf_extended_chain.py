"""Independent framed 0x5021 and R12 fixtures for four-segment source matching."""

import asyncio
from hashlib import sha256
from math import cos, dist, pi, sin, tan
import os
from pathlib import Path
from struct import pack, pack_into, unpack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import jdp_dxf_extended_chain as checked
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server

from test_jdp_dxf_open_chain import line_record
from test_jdp_preflight import drawing, unknown_composite


TOOL = "compare_jdp_dxf_extended_open_chain"
LEGACY = "compare_jdp_dxf_open_line_arc_chain"
ERROR = "COMPARE_EXTENDED_OPEN_CHAIN"
JDP, DXF = "four-wood.jdp", "four-wood.dxf"
P, B, C, Q, T = (-5,0),(5,0),(10,-5),(10,-13),(18,-20)
CENTER = (10,0)
BULGE = tan(pi/8)
MAX_XY, MAX_SWEEP = 1e-5, 2e-5


def f32(value):
    return unpack("<f",pack("<f",value))[0]


def composite(*, reverse=False, tail=T, first_gap=0, local_flip=False):
    end = (B[0]-first_gap,B[1])
    p, a = ((end,P) if local_flip else (P,end))
    if reverse:
        rows = (line_record(tail,Q),line_record(Q,C),
                pack("<H5f",5,*CENTER,5,3*pi/2,pi),line_record(a,p))
    else:
        rows = (line_record(p,a),pack("<H5f",5,*CENTER,5,pi,3*pi/2),
                line_record(C,Q),line_record(Q,tail))
    return 1, pack("<II",0,len(rows)) + b"".join(rows)


def fixture(root):
    (root / JDP).write_bytes(drawing([
        ("WOOD_JDP",[composite()]),("BACK_JDP",[composite(reverse=True)]),
        ("GAP_JDP",[composite(first_gap=.00025)]),
    ])[0])
    bad_jdp = {
        "hidden.jdp": drawing([("WOOD_JDP",[composite()])])[0],
        "unknown.jdp": drawing([("WOOD_JDP",[composite()]),("UNKNOWN",[(1,unknown_composite())])])[0],
        "extra.jdp": drawing([("WOOD_JDP",[composite(),composite()])])[0],
        "local-flip.jdp": drawing([("WOOD_JDP",[composite(local_flip=True)])])[0],
        "near-closed.jdp": drawing([("WOOD_JDP",[composite(tail=(-5.0005,0))])])[0],
    }
    pack_into("<I",bad_jdp["hidden.jdp"],0x124+6,0)  # first layer visibility word
    for name,data in bad_jdp.items():
        (root / name).write_bytes(data)

    r12 = ezdxf.new("R12")
    msp = r12.modelspace()
    regular = (P,B,C,Q,T)
    for layer,coords,bulges,close in (
        ("WOOD_R12",regular,(0,BULGE,0,0,0),False),
        ("BACK_R12",regular[::-1],(0,0,-BULGE,0,0),False),
        ("TAIL",(*regular[:-1],(18.25,-20)),(0,BULGE,0,0,0),False),
        ("TAIL_BACK",((18.25,-20),Q,C,B,P),(0,0,-BULGE,0,0),False),
        ("OPPOSITE",regular,(0,tan(-3*pi/8),0,0,0),False),
        ("HIDDEN",regular,(0,BULGE,0,0,0),False),
        ("TAIL_BULGE",regular,(0,BULGE,0,0,.15),False),
        ("CLOSED",regular,(0,BULGE,0,0,0),True),
    ):
        r12.layers.new(layer)
        if layer == "HIDDEN":
            r12.layers.get(layer).off()
        msp.add_polyline2d([(*xy,b) for xy,b in zip(coords,bulges,strict=True)],format="xyb",
                           close=close,dxfattribs={"layer":layer})
    r12.saveas(root / DXF)

    duplicate = ezdxf.new("R12")
    duplicate.layers.new("WOOD_R12")
    for _ in range(2):
        duplicate.modelspace().add_polyline2d([(*xy,b) for xy,b in zip(regular,(0,BULGE,0,0,0),strict=True)],
                                             format="xyb",dxfattribs={"layer":"WOOD_R12"})
    duplicate.saveas(root / "extra.dxf")
    nonplanar = ezdxf.new("R12")
    nonplanar.layers.new("WOOD_R12")
    shape = nonplanar.modelspace().add_polyline2d(
        [(*xy,b) for xy,b in zip(regular,(0,BULGE,0,0,0),strict=True)],format="xyb",dxfattribs={"layer":"WOOD_R12"})
    shape.vertices[2].dxf.location = (10,-5,.0005)
    nonplanar.saveas(root / "nonplanar.dxf")
    # ezdxf uses platform-native LF/CRLF. Normalize the synthetic source
    # while locating its header, then exercise each text line ending.
    plain = (root / DXF).read_bytes().replace(b"\r\n",b"\n")
    header_word = b"$ACADVER\n  1\nAC1009\n"
    assert plain.count(header_word) == 1
    inches = plain.replace(header_word,header_word+b"  9\n$INSUNITS\n 70\n1\n",1)
    (root / "inches.dxf").write_bytes(inches)
    (root / "inches-crlf.dxf").write_bytes(inches.replace(b"\n",b"\r\n"))
    return {p.name:p.read_bytes() for p in root.iterdir() if p.is_file()}


def request_for(raw):
    return dict(jdp_path=JDP,dxf_path=DXF,jdp_layer="WOOD_JDP",dxf_layer="WOOD_R12",dxf_source_unit="mm",
                expected_jdp_sha256=sha256(raw[JDP]).hexdigest(),expected_dxf_sha256=sha256(raw[DXF]).hexdigest())


async def exercise_jdp_dxf_extended_chain(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, args, *, method=TOOL):
        reply = await request(method, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"],code,reply)
        test.assertNotIn("result",reply)

    raw = fixture(root)
    args = request_for(raw)
    doc = await ok("get_document")
    context = {"document_id":doc["document_id"]}
    selection = await ok("get_selection", **context)
    cam = await ok("cam_list", **context)
    result = await ok(TOOL,**args)
    test.assertEqual((result["scope"],result["units"],result["jdp_version"],result["dxf_source_unit_evidence"]),
                     ("selected_four_segment_open_chain_sources_only","mm","0x5021","explicit"))
    test.assertEqual((result["geometry_matches"],result["sha256_matches"],result["source_identity"],
                      result["machine_acceptance"],result["dxf_reversed"]),(True,True,"not_verified","not_assessed",False))
    test.assertEqual(result["sha256"],{"jdp":args["expected_jdp_sha256"],"r12_dxf":args["expected_dxf_sha256"]})
    test.assertIsNone(result["first_excess_jdp_segment"])
    test.assertIsNone(result["first_excess_joint_after_jdp_segment"])
    test.assertLess(result["deviation_bound_mm"],MAX_XY)
    rows = result["segments"]
    test.assertEqual([r["kind"] for r in rows],["line","arc","line","line"])
    test.assertEqual([r["jdp_source_segment"] for r in rows],[1,2,3,4])
    test.assertEqual([r["dxf_source_segment"] for r in rows],[1,2,3,4])
    test.assertTrue(all(r["same_direction"] and r["within_tolerance"] for r in rows))
    for row,a,b in zip(rows,(P,B,C,Q),(B,C,Q,T),strict=True):
        test.assertEqual(row["dxf_endpoints_mm"],[list(a),list(b)])
    arc = rows[1]
    for tag in ("jdp","dxf"):
        test.assertLess(dist(arc[tag]["center_mm"],CENTER),1e-12)
        test.assertAlmostEqual(arc[tag]["radius_mm"],5,delta=1e-12)
        test.assertAlmostEqual(arc[tag]["sweep_deg"],90,delta=MAX_SWEEP)
    j_endpoints = [(10+5*cos(f32(angle)),5*sin(f32(angle))) for angle in (pi,3*pi/2)]
    expected = [dist(B,j_endpoints[0]),dist(C,j_endpoints[1]),0]
    test.assertEqual(result["dxf_joint_gaps_mm"],[0,0,0])
    for got,want in zip(result["jdp_joint_gaps_mm"],expected,strict=True):
        test.assertAlmostEqual(got,want,delta=1e-12)
    test.assertGreater(result["jdp_joint_gaps_mm"][0],0)

    reverse = await ok(TOOL,**(args | {"dxf_layer":"BACK_R12","expected_jdp_sha256":args["expected_jdp_sha256"].upper()}))
    test.assertTrue(reverse["geometry_matches"] and reverse["dxf_reversed"])
    test.assertEqual([r["dxf_source_segment"] for r in reverse["segments"]],[4,3,2,1])
    backward = await ok(TOOL,**(args | {"jdp_layer":"BACK_JDP"}))
    test.assertTrue(backward["geometry_matches"] and backward["dxf_reversed"])
    test.assertAlmostEqual(backward["segments"][2]["jdp"]["sweep_deg"],-90,delta=MAX_SWEEP)

    for layer,mapped in (("TAIL",4),("TAIL_BACK",1)):
        moved = await ok(TOOL,**(args | {"dxf_layer":layer}))
        test.assertTrue(moved["sha256_matches"])
        test.assertFalse(moved["geometry_matches"])
        test.assertEqual((moved["first_excess_jdp_segment"],moved["first_excess_dxf_segment"]),(4,mapped))
        test.assertAlmostEqual(moved["deviation_bound_mm"],.25,delta=1e-12)
    wrong_arc = await ok(TOOL,**(args | {"dxf_layer":"OPPOSITE"}))
    test.assertFalse(wrong_arc["geometry_matches"])
    test.assertEqual(wrong_arc["first_excess_jdp_segment"],2)
    test.assertLess(max(wrong_arc["segments"][1]["endpoint_deviations_mm"]),MAX_XY)
    test.assertFalse(wrong_arc["segments"][1]["same_direction"])
    test.assertAlmostEqual(wrong_arc["segments"][1]["dxf"]["sweep_deg"],-270,delta=1e-9)

    gapped = await ok(TOOL,**(args | {"jdp_layer":"GAP_JDP"}))
    test.assertFalse(gapped["geometry_matches"])
    test.assertEqual((gapped["first_excess_jdp_segment"],gapped["first_excess_joint_after_jdp_segment"]),(1,1))
    test.assertAlmostEqual(gapped["jdp_joint_gaps_mm"][0],dist((f32(5-.00025),0),j_endpoints[0]),delta=1e-12)
    test.assertGreater(gapped["jdp_joint_gaps_mm"][0],.00024)
    for code,overrides in (
        ("REFERENCE_SHA_MISMATCH",{"expected_dxf_sha256":"0"*64}),
        ("REFERENCE_SHA_MISMATCH",{"expected_jdp_sha256":"0"*64}),
        ("PATH_OUTSIDE_WORKSPACE",{"jdp_path":"../"+JDP}),
        ("FILE_NOT_FOUND",{"dxf_path":"missing.dxf"}),
        ("INVALID_FILE",{"dxf_path":"wrong.jdp"}),
        ("COMPARE_HIDDEN_LAYER",{"dxf_layer":"HIDDEN"}),
        (ERROR,{"dxf_layer":"TAIL_BULGE"}), (ERROR,{"dxf_layer":"CLOSED"}),
    ):
        await reject(code,args | overrides)
    for name,code in (("hidden.jdp","COMPARE_HIDDEN_LAYER"),("unknown.jdp","UNSUPPORTED_GEOMETRY"),
                      ("extra.jdp","COMPARE_ENTITY_COUNT"),("local-flip.jdp","UNSUPPORTED_GEOMETRY"),
                      ("near-closed.jdp",ERROR),("extra.dxf","COMPARE_ENTITY_COUNT"),
                      ("nonplanar.dxf",ERROR),("inches.dxf","UNIT_MISMATCH"),
                      ("inches-crlf.dxf","UNIT_MISMATCH")):
        typ = Path(name).suffix[1:]
        with test.subTest(name=name):
            await reject(code,args | {f"{typ}_path":name,f"expected_{typ}_sha256":sha256(raw[name]).hexdigest()})
    legacy = {k:v for k,v in args.items() if not k.startswith("expected_")}
    await reject("COMPARE_OPEN_CHAIN",legacy | {"tolerance_mm":MAX_XY},method=LEGACY)
    test.assertEqual(await ok("get_document"),doc)
    test.assertEqual(await ok("get_selection",**context),selection)
    test.assertEqual(await ok("cam_list",**context),cam)
    test.assertEqual({p.name:p.read_bytes() for p in root.iterdir() if p.is_file()},raw)


class JdpDxfExtendedChainTests(unittest.TestCase):
    def test_source_comparison_through_strict_mcp(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd,server = Commands(),make_server(root)

            def local(ws,name,args):
                try:
                    return {"ok":True,"result":cmd.call_local(name,args,ws)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(name,**args):
                return (await server.call_tool(name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_jdp_dxf_extended_chain(self,request,root))

    def test_refuses_links_and_rejects_change_after_decoding(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            raw = fixture(root)
            cmd = Commands()
            args = request_for(raw)
            hardlink = root / "linked.jdp"
            hardlink.hardlink_to(root / JDP)
            with self.assertRaises(WorkbenchError) as error:
                cmd.call_local(TOOL,args | {"jdp_path":hardlink.name},root)
            self.assertEqual(error.exception.code,"INVALID_FILE")
            hardlink.unlink()
            if os.name != "nt":
                (root / "linked.dxf").symlink_to(root / DXF)
                with self.assertRaises(WorkbenchError) as error:
                    cmd.call_local(TOOL,args | {"dxf_path":"linked.dxf"},root)
                self.assertEqual(error.exception.code,"INVALID_FILE")
            real = checked._read_dxf

            def changed(*fields):
                result = real(*fields)
                # Deliberately modify only a synthetic test input after its snapshot.
                (root / JDP).write_bytes(raw[JDP]+b"changed")
                return result

            before = cmd.get_document()
            with patch.object(checked,"_read_dxf",side_effect=changed),self.assertRaises(WorkbenchError) as error:
                cmd.call_local(TOOL,args,root)
            self.assertEqual(error.exception.code,"REFERENCE_FILE_CHANGED")
            self.assertEqual(cmd.get_document(),before)
            self.assertEqual((root / DXF).read_bytes(),raw[DXF])

    def test_schema_requires_mm_and_independent_hashes(self):
        async def exercise():
            server = make_server(Path("."))
            schema = next(tool.input_schema for tool in await server.list_tools() if tool.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args = request_for({JDP:b"jdp",DXF:b"dxf"})
            for key in ("dxf_source_unit","expected_jdp_sha256","expected_dxf_sha256"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await server.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"dxf_source_unit":"in"},{"expected_jdp_sha256":"ab"},{"output_path":"new.dxf"},
                        {"tolerance_mm":.5},{"jdp_layer":"X"*33}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
