"""Parametric true-semicircle wood plaque: preview, edit, DXF, and offline CAM."""

import asyncio
from math import dist, pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from ezdxf.math import bulge_to_arc
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.constructions import capsule_outline
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard


TOOL = "create_capsule_outline"
PROJECT, DXF = "capsules.cad.json", "capsules.dxf"
HORIZONTAL = dict(lower_left_mm=[10,-5], width_mm=60, height_mm=20, layer="WOOD_X")
VERTICAL = dict(lower_left_mm=[-50,40], width_mm=20, height_mm=60, layer="WOOD_Y")
X_VERTICES = [[20,-5,0],[60,-5,1],[60,15,0],[20,15,1]]
Y_VERTICES = [[-50,50,1],[-30,50,0],[-30,90,1],[-50,90,0]]
X_BOX = (10,-5,70,15)
Y_BOX = (-50,40,-30,100)
CUT_VERTICES = ((10,-2),(50,-2),(50,22),(10,22))
SPEC = dict(mode="closed_profile",compensation="outside",tool_diameter_mm=4,
            depth_mm=2.5,max_stepdown_mm=1,safety_z_mm=5,stock_bounds_mm=[-5,-5,65,25],
            work_origin_mm=HORIZONTAL["lower_left_mm"])


def bbox(row):
    return tuple(row[k] for k in ("min_x","min_y","max_x","max_y"))


def assert_geometry(test, coordinates, centers, radius):
    test.assertEqual(len(coordinates),4)
    assert len(centers)==2
    sides, arcs = [], []
    for i,(x,y,b) in enumerate(coordinates):
        x2,y2,_ = coordinates[(i+1)%4]
        if b:
            center,start,end,r = bulge_to_arc((x,y),(x2,y2),b)
            test.assertAlmostEqual(b,1,delta=1e-12)
            test.assertAlmostEqual((end-start)%(2*pi),pi,delta=1e-12)
            test.assertAlmostEqual(r,radius,delta=1e-12)
            arcs.append(tuple(center)[:2])
        else:
            sides.append(dist((x,y),(x2,y2)))
    test.assertEqual(sides,[40,40])
    test.assertEqual(len(arcs),2)
    for got,want in zip(arcs,centers,strict=True):
        test.assertLess(dist(got,want),1e-12)


async def exercise_capsule_outline(test,request,root):
    async def ok(method, **args):
        reply = await request(method,**args)
        test.assertTrue(reply["ok"],reply)
        return reply["result"]

    async def reject(method,code,args,needle=None):
        reply = await request(method,**args)
        test.assertFalse(reply["ok"],reply)
        test.assertEqual(reply["error"]["code"],code,reply)
        test.assertNotIn("result",reply)
        if needle:
            test.assertIn(needle,reply["error"]["message"])

    async def state():
        doc = await ok("get_document")
        ctx = dict(document_id=doc["document_id"])
        return doc, await ok("get_selection",**ctx), await ok("cam_list",**ctx)

    def entries():
        return {p.name for p in root.iterdir()}

    # The live desktop owns the workspace and may already hold its lock.
    # Check that only our explicitly requested files are added, not that
    # the directory used by the desktop started literally empty.
    initial_entries = entries()
    test.assertTrue({DXF,PROJECT}.isdisjoint(initial_entries))
    for layer in ("WOOD_X","WOOD_Y","LOCK"):
        await ok("create_layer",name=layer,**guard(await ok("get_document")))
    await ok("update_layer",name="LOCK",locked=True,**guard(await ok("get_document")))
    before = await state()
    envelope = guard(before[0])
    source_shapes = []
    for args,verts in ((HORIZONTAL,X_VERTICES),(VERTICAL,Y_VERTICES)):
        preview = await ok(TOOL,**args,**envelope,preview=True)
        want = {"type":"POLYLINE","vertices":verts,"closed":True}
        test.assertEqual(preview["preview"],[want])
        source_shapes.append(want)
    test.assertEqual(await state(),before)
    test.assertEqual(entries(),initial_entries)

    for bad, message in (({"width_mm":20},"圆命令"),({"width_mm":20+1e-10},"太短"),
                         ({"lower_left_mm":[1e13,1e13]},"范围"),({"lower_left_mm":[999990,-5]},"包围盒"),
                         ({"height_mm":1e-7},"太短")):
        await reject(TOOL,"INVALID_ARGUMENT",HORIZONTAL | envelope | bad,message)
    for preview in (True,False):
        await reject(TOOL,"LAYER_NOT_EDITABLE",HORIZONTAL | envelope | {"layer":"LOCK","preview":preview})
    test.assertEqual(await state(),before)
    test.assertEqual(entries(),initial_entries)

    x = await ok(TOOL,**HORIZONTAL,**envelope)
    xid = x["entity_id"]
    await reject(TOOL,"STALE_DOCUMENT",VERTICAL | envelope)
    y = await ok(TOOL,**VERTICAL,**guard(x),preview=False)
    yid = y["entity_id"]
    after_make = await state()
    test.assertEqual(after_make[0]["entity_count"],2)
    test.assertEqual((after_make[1]["count"],after_make[1]["entities"][0]["id"]),(1,yid))
    test.assertEqual((await ok("undo",**guard(y)))["entity_count"],1)
    redone = await ok("redo",**guard(await ok("get_document")))
    test.assertEqual(redone["entity_count"],2)
    for eid,expected_box,shape in zip((xid,yid),(X_BOX,Y_BOX),source_shapes,strict=True):
        doc = {"document_id":redone["document_id"]}
        row = await ok("get_entity",entity_id=eid,**doc)
        test.assertEqual({k:row[k] for k in shape},shape)
        test.assertEqual(bbox((await ok("measure_bounds",**doc,entity_ids=[eid]))["bounds"]),expected_box)
        measure = await ok("measure_geometry",**doc,entity_ids=[eid])
        test.assertEqual(measure["units"],"mm")
        test.assertAlmostEqual(measure["length_mm"],80+20*pi,delta=1e-12)
        test.assertAlmostEqual(measure["area_mm2"],800+100*pi,delta=1e-10)

    ready = await state()
    cam_args = dict(**guard(ready[0]),entity_ids=[xid],spec=SPEC)
    plan = await ok("cam_preview",**cam_args)
    test.assertEqual(plan["scope"],"offline_preview_only")
    test.assertEqual([item["z_mm"] for item in plan["levels"]],[-1,-2,-2.5])
    for i,level in enumerate(plan["levels"]):
        path, = level["paths"]
        cut = path["centerline"]
        test.assertTrue(cut["closed"])
        test.assertEqual(path["side"],"outside")
        test.assertLess(dist(bbox(path["bounds_mm"]),(-2,-2,62,22)),1e-12)
        test.assertEqual((path["bounds_mm"]["width"],path["bounds_mm"]["height"]),(64,24))
        test.assertEqual([tuple(row[:2]) for row in cut["vertices"]],list(CUT_VERTICES))
        assert_geometry(test,cut["vertices"],((50,10),(10,10)),12)
        audit = await ok("cam_audit",**cam_args,plan_hash=plan["plan_hash"],level_index=i,path_index=0)
        cuts = [row for row in audit["rows"] if row["motion"]=="cut"]
        test.assertEqual([row["geometry"] for row in cuts],["line","arc","line","arc"])
        for i,row in enumerate(cuts):
            test.assertEqual(row["start_mm"],[*CUT_VERTICES[i],level["z_mm"]])
            test.assertEqual(row["end_mm"],[*CUT_VERTICES[(i+1)%4],level["z_mm"]])
        test.assertAlmostEqual(audit["cut_length_mm"],80+24*pi,delta=1e-12)
    test.assertEqual(await state(),ready)
    test.assertEqual(entries(),initial_entries)

    await ok("export_dxf",path=DXF,layer_names=["WOOD_X","WOOD_Y"],**guard(ready[0]))
    raw_dxf = ezdxf.readfile(root / DXF)
    test.assertEqual(raw_dxf.dxfversion,"AC1009")
    test.assertEqual(raw_dxf.units,0)  # R12 geometry written in mm; explicit on readback.
    test.assertEqual(len(raw_dxf.modelspace()),2)
    by_layer={e.dxf.layer:e for e in raw_dxf.modelspace()}
    for tag,vertices,centers in (("WOOD_X",X_VERTICES,((60,5),(20,5))),
                               ("WOOD_Y",Y_VERTICES,((-40,50),(-40,90)))):
        wire = by_layer[tag]
        test.assertEqual(wire.dxftype(),"POLYLINE")
        test.assertTrue(wire.is_closed)
        test.assertTrue(all(v.dxf.location.z == 0 for v in wire.vertices))
        got = [[v.dxf.location.x,v.dxf.location.y,v.dxf.bulge] for v in wire.vertices]
        test.assertEqual(got,vertices)
        assert_geometry(test,got,centers,10)

    await ok("save_project_as",path=PROJECT,**guard(ready[0]))
    reopened = await ok("open_project",path=PROJECT,**guard(await ok("get_document")))
    test.assertNotEqual(reopened["document_id"],ready[0]["document_id"])
    for eid,shape,layer in zip((xid,yid),source_shapes,("WOOD_X","WOOD_Y"),strict=True):
        row = await ok("get_entity",entity_id=eid,document_id=reopened["document_id"])
        test.assertEqual({k:row[k] for k in shape},shape)
        test.assertEqual(row["layer"],layer)
    imported = await ok("import_dxf",path=DXF,source_unit="mm",**guard(reopened))
    for layer,shape,box in zip(("WOOD_X","WOOD_Y"),source_shapes,(X_BOX,Y_BOX),strict=True):
        row, = (await ok("list_entities",layer=layer,**guard(imported)))["entities"]
        got = await ok("get_entity",entity_id=row["id"],document_id=imported["document_id"])
        test.assertEqual({k:got[k] for k in shape},shape)
        measured = await ok("measure_bounds",entity_ids=[row["id"]],document_id=imported["document_id"])
        test.assertEqual(bbox(measured["bounds"]),box)
    test.assertEqual(entries(),initial_entries | {DXF,PROJECT})


class CapsuleOutlineTests(unittest.TestCase):
    def test_both_axes_history_independent_r12_and_fixed_depth_preview(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            # Model the desktop-owned entry in the dispatch-only environment.
            marker = root / ".engraving.lock"
            marker.write_bytes(b"desktop sentinel")
            cmd, mcp = Commands(), make_server(root)

            def local(ws,name,args):
                try:
                    return {"ok":True,"result":cmd.call_local(name,args,ws)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(method,**args):
                return (await mcp.call_tool(method,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_capsule_outline(self,request,root))
            self.assertEqual(marker.read_bytes(),b"desktop sentinel")

    def test_finite_numeric_bounds_and_decimal_translation(self):
        cmd = Commands()
        original = cmd.get_document()
        for xy,w,h in (([0,0],60,-2),([0,0],True,20),([0,0],60,float("nan")),
                       ([float("inf"),0],60,20),([1e12,1e12],60,20),([0,0],1e6+1,20),
                       ([0,0],20,20),([0,0],20+1e-7,20),([0,0],20,1e-7)):
            with self.subTest(xy=xy,w=w,h=h), self.assertRaises(WorkbenchError) as error:
                cmd.create_capsule_outline(xy,w,h,**cmd.guard())
            self.assertEqual(error.exception.code,"INVALID_ARGUMENT")
            self.assertEqual(cmd.get_document(),original)
        outline = capsule_outline([812345.1234,-932345.4321],62.17,20.82)
        self.assertTrue(outline.closed)
        self.assertEqual([v.bulge for v in outline.vertices],[0,1,0,1])

    def test_strict_schema_limits_scope_to_2d_dimensions(self):
        async def exercise():
            mcp = make_server(Path("."))
            schema = next(t.input_schema for t in await mcp.list_tools() if t.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args = HORIZONTAL | {"document_id":"doc","expected_revision":0,"preview":True}
            for bad in ({"lower_left_mm":[1,2,3]}, {"width_mm":False}, {"height_mm":"20"},
                        {"height_mm":0}, {"height_mm":float("inf")}, {"rotation_deg":15},
                        {"radius_mm":10}, {"expected_revision":False}, {"preview":"true"}):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args | bad)
            for key in ("lower_left_mm","width_mm","height_mm","document_id","expected_revision"):
                with self.subTest(key=key), self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
