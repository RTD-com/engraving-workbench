"""Single-edit mounting plaque, exact design clearances and offline path acceptance."""

import asyncio
from fractions import Fraction
from math import dist, inf, nextafter, pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.capsule_mounting_plate import mounting_plate
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_outline import X_VERTICES, Y_VERTICES, assert_geometry, bbox


TOOL = "create_capsule_mounting_plate"
PROJECT, DXF = "mounting-plate.cad.json", "mounting-plate.dxf"
BASE = dict(lower_left_mm=[10,-5], width_mm=60, height_mm=20, hole_diameter_mm=8,
            minimum_wall_mm=5, outline_layer="BODY", hole_layer="MOUNTS")
SPEC = dict(mode="closed_profile",compensation="auto",tool_diameter_mm=4,
            depth_mm=2.5,max_stepdown_mm=1,safety_z_mm=5,stock_bounds_mm=[-5,-5,65,25],
            work_origin_mm=BASE["lower_left_mm"])
WALL = {"scope":"planar_design_only","units":"mm","minimum_wall_mm":5,
        "edge_clearance_lower_bound_mm":6,"between_holes_clearance_lower_bound_mm":32}


async def exercise_capsule_mounting_plate(test,request,root):
    async def ok(method, **args):
        reply=await request(method,**args)
        test.assertTrue(reply["ok"],reply)
        return reply["result"]

    async def reject(code, args, note=None):
        reply=await request(TOOL,**args)
        test.assertFalse(reply["ok"],reply)
        test.assertEqual(reply["error"]["code"],code,reply)
        test.assertNotIn("result",reply)
        if note:
            test.assertIn(note,reply["error"]["message"])

    async def state():
        doc=await ok("get_document")
        ctx=dict(document_id=doc["document_id"])
        return doc, await ok("get_selection",**ctx), await ok("cam_list",**ctx)

    def entries():
        return {p.name for p in root.iterdir()}

    original_files=entries()
    test.assertTrue({PROJECT,DXF}.isdisjoint(original_files))
    for layer in ("BODY","MOUNTS","NOEDIT","HIDDEN"):
        await ok("create_layer",name=layer,**guard(await ok("get_document")))
    await ok("update_layer",name="NOEDIT",locked=True,**guard(await ok("get_document")))
    await ok("update_layer",name="HIDDEN",off=True,**guard(await ok("get_document")))
    seed=await ok("create_line",start_mm=[2,-15],end_mm=[4,-15],**guard(await ok("get_document")))
    before=await state()
    current=BASE | guard(before[0])
    expected=[
        {"type":"POLYLINE","role":"outline","layer":"BODY","vertices":X_VERTICES,"closed":True},
        {"type":"CIRCLE","role":"hole","layer":"MOUNTS","center":[20,5],"radius":4},
        {"type":"CIRCLE","role":"hole","layer":"MOUNTS","center":[60,5],"radius":4},
    ]
    preview=await ok(TOOL,**current,preview=True)
    test.assertEqual(preview["preview"],expected)
    test.assertEqual(preview["wall_check"],WALL)
    test.assertNotIn("entity_ids",preview)
    vertical=await ok(TOOL,**(current | dict(lower_left_mm=[-50,40],width_mm=20,height_mm=60,minimum_wall_mm=6)),
                      preview=True)
    test.assertEqual(vertical["wall_check"],WALL | {"minimum_wall_mm":6})
    test.assertEqual(vertical["preview"][0]["vertices"],Y_VERTICES)
    test.assertEqual([h["center"] for h in vertical["preview"][1:]],[[-40,50],[-40,90]])
    test.assertEqual(await state(),before)
    test.assertEqual(entries(),original_files)

    for bad,note in (({"minimum_wall_mm":6.1},"外边"),({"minimum_wall_mm":nextafter(6,inf)},"外边"),
                     ({"width_mm":32},"之间"),({"width_mm":24},"重叠"),({"hole_diameter_mm":20},"太小"),
                     ({"hole_diameter_mm":1e-7},"半径"),({"lower_left_mm":[8e12,-5]},"范围")):
        await reject("INVALID_ARGUMENT",current | bad,note)
    for field in ("outline_layer","hole_layer"):
        await reject("LAYER_NOT_EDITABLE",current | {field:"NOEDIT"})
        await reject("LAYER_NOT_EDITABLE",current | {field:"NOEDIT","preview":True})
    await reject("LAYER_NOT_EDITABLE",current | {"hole_layer":"HIDDEN"})
    await reject("UNKNOWN_LAYER",current | {"outline_layer":"ABSENT"})
    await reject("STALE_DOCUMENT",current | {"expected_revision":before[0]["revision"]-1})
    test.assertEqual(await state(),before)
    test.assertEqual(entries(),original_files)

    created=await ok(TOOL,**current,preview=False)
    ids=created["entity_ids"]
    test.assertEqual(len(set(ids)),3)
    test.assertEqual((created["outline_id"],created["hole_ids"]),(ids[0],ids[1:]))
    test.assertEqual(created["revision"],before[0]["revision"]+1)
    test.assertEqual(created["wall_check"],WALL)
    after=await state()
    test.assertEqual(after[0]["entity_count"],4)
    test.assertEqual([r["id"] for r in after[1]["entities"]],ids)
    test.assertEqual((await ok("undo",**guard(created)))["entity_count"],1)
    still_present=await ok("get_entity",entity_id=seed["entity_id"],document_id=after[0]["document_id"])
    test.assertEqual(still_present["type"],"LINE")
    test.assertEqual((await ok("redo",**guard(await ok("get_document"))))["entity_count"],4)
    ready=await state()
    for i,eid in enumerate(ids):
        got=await ok("get_entity",entity_id=eid,document_id=ready[0]["document_id"])
        want={k:v for k,v in expected[i].items() if k!="role"}
        test.assertEqual({k:got[k] for k in want},want)
    test.assertEqual(entries(),original_files)

    cam_args=dict(entity_ids=ids,spec=SPEC,**guard(ready[0]))
    plan=await ok("cam_preview",**cam_args)
    test.assertEqual(plan["scope"],"offline_preview_only")
    test.assertEqual([level["z_mm"] for level in plan["levels"]],[-1,-2,-2.5])
    for i,level in enumerate(plan["levels"]):
        left,right,outer=level["paths"]
        test.assertEqual([p["entity_id"] for p in (left,right,outer)],[ids[1],ids[2],ids[0]])
        for row,center in ((left,[10,10]),(right,[50,10])):
            test.assertEqual((row["role"],row["side"]),("hole","inside"))
            test.assertEqual(row["centerline"],{"type":"CIRCLE","center":center,"radius":2})
        test.assertEqual((outer["role"],outer["side"]),("outer","outside"))
        test.assertLess(dist(bbox(outer["bounds_mm"]),(-2,-2,62,22)),1e-12)
        assert_geometry(test,outer["centerline"]["vertices"],((50,10),(10,10)),12)
        audited=await ok("cam_audit",**cam_args,plan_hash=plan["plan_hash"],level_index=i,path_index=2)
        test.assertAlmostEqual(audited["cut_length_mm"],80+24*pi,delta=1e-12)
    test.assertEqual(await state(),ready)
    test.assertEqual(entries(),original_files)

    await ok("export_dxf",path=DXF,layer_names=["BODY","MOUNTS"],**guard(ready[0]))
    native=ezdxf.readfile(root / DXF)
    test.assertEqual(native.dxfversion,"AC1009")
    shell,hole_a,hole_b=list(native.modelspace())
    test.assertEqual((shell.dxftype(),shell.dxf.layer),("POLYLINE","BODY"))
    test.assertTrue(shell.is_closed)
    test.assertEqual([[v.dxf.location.x,v.dxf.location.y,v.dxf.bulge] for v in shell.vertices],X_VERTICES)
    for row,center in ((hole_a,(20,5,0)),(hole_b,(60,5,0))):
        test.assertEqual((row.dxftype(),row.dxf.layer,tuple(row.dxf.center),row.dxf.radius),
                         ("CIRCLE","MOUNTS",center,4))
    original_dxf=(root/DXF).read_bytes()
    await ok("save_project_as",path=PROJECT,**guard(ready[0]))
    saved=(root/PROJECT).read_bytes()
    reopened=await ok("open_project",path=PROJECT,**guard(await ok("get_document")))
    test.assertNotEqual(reopened["document_id"],ready[0]["document_id"])
    for i,eid in enumerate(ids):
        want={k:v for k,v in expected[i].items() if k!="role"}
        got=await ok("get_entity",entity_id=eid,document_id=reopened["document_id"])
        test.assertEqual({k:got[k] for k in want},want)
    imported=await ok("import_dxf",path=DXF,source_unit="mm",**guard(reopened))
    test.assertEqual(imported["entity_count"],3)
    for source_layer,expected_rows in (("BODY",expected[:1]),("MOUNTS",expected[1:])):
        rows=(await ok("list_entities",layer=source_layer,**guard(imported)))["entities"]
        test.assertEqual(len(rows),len(expected_rows))
        for row,w in zip(rows,expected_rows,strict=True):
            result=await ok("get_entity",entity_id=row["id"],document_id=imported["document_id"])
            wanted={k:v for k,v in w.items() if k!="role"}
            test.assertEqual({k:result[k] for k in wanted},wanted)
    test.assertEqual((root / DXF).read_bytes(),original_dxf)
    test.assertEqual((root / PROJECT).read_bytes(),saved)
    test.assertEqual(entries(),original_files | {DXF,PROJECT})


class CapsuleMountingPlateTests(unittest.TestCase):
    def test_atomic_edit_true_geometry_independent_dxf_and_existing_cam(self):
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            marker=root/".engraving.lock"
            marker.write_bytes(b"desktop sentinel")
            cmd,mcp=Commands(),make_server(root)

            def local(ws,tool,args):
                try:
                    return {"ok":True,"result":cmd.call_local(tool,args,ws)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(method,**args):
                return (await mcp.call_tool(method,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_capsule_mounting_plate(self,request,root))
            self.assertEqual(marker.read_bytes(),b"desktop sentinel")

    def test_clearances_use_conservative_bounds_without_epsilon_pass(self):
        x=mounting_plate([0,0],60,20,8,6)
        self.assertEqual(x.wall_check()["edge_clearance_lower_bound_mm"],6)
        with self.assertRaisesRegex(ValueError,"外边"):
            mounting_plate([0,0],60,20,8,nextafter(6,inf))
        x=mounting_plate([0,0],32,20,8,4)
        self.assertEqual(x.wall_check()["between_holes_clearance_lower_bound_mm"],4)
        with self.assertRaisesRegex(ValueError,"之间"):
            mounting_plate([0,0],32,20,8,nextafter(4,inf))
        rounded=mounting_plate([320000.1234,-940000.4321],62.17,20.82,8.2,5)
        self.assertLessEqual(Fraction(rounded.wall_check()["edge_clearance_lower_bound_mm"]),rounded.edge_wall)
        self.assertGreater(rounded.wall_check()["edge_clearance_lower_bound_mm"],5)

    def test_schema_requires_independent_wall_and_rejects_nongeometric_fields(self):
        async def exercise():
            mcp=make_server(Path("."))
            schema=next(s.input_schema for s in await mcp.list_tools() if s.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args=BASE | {"document_id":"doc","expected_revision":0}
            for key in ("minimum_wall_mm","hole_diameter_mm","width_mm","expected_revision"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"minimum_wall_mm":True},{"hole_diameter_mm":float("inf")},{"minimum_wall_mm":0},
                        {"preview":"false"},{"outline_layer":7},{"output_path":"other.json"},{"rotation_deg":45}):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
