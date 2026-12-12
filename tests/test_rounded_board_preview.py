"""Independent R12 quarter-round board, not authored by the workbench."""

import asyncio
from math import atan, degrees, hypot, inf, nextafter, sqrt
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

TOOL = "preview_rounded_board_holes_then_profile"
WALL = "ROUNDED_BOARD_WALL_INSUFFICIENT"
DXF = "board-139.dxf"
PROJECT = "board-139.cad.json"
ORIGIN = [10,5]
STOCK = [-11,-6,91,56]
PROFILE = {"tool_diameter_mm":2,"depth_mm":2.5,"max_stepdown_mm":1}


def write_r12(path, *, left_hole=(7,6), right_hole=(90,50), reverse=False,
              change_arc=None, closed=True, mark=None):
    # The analytic 100×60 outline uses its eight known tangent joins.
    q = 0.41421356237309503
    verts = [(10,0,0),(90,0,q),(100,10,0),(100,50,q),
             (90,60,0),(10,60,q),(0,50,0),(0,10,q)]
    if change_arc is not None:
        verts[1] = (90,0,change_arc)
    if reverse:
        n = len(verts)
        verts = [(verts[i][0],verts[i][1],-verts[(i-1)%n][2]) for i in reversed(range(n))]
        verts = verts[3:]+verts[:3]
    dxf = ezdxf.new("R12")
    for name in ("BODY","LEFT","RIGHT","NOTES"):
        dxf.layers.new(name)
    m = dxf.modelspace()
    m.add_circle(right_hole,2,dxfattribs={"layer":"RIGHT"})
    m.add_line((-3,-4),(0,-4),dxfattribs={"layer":"NOTES"})
    m.add_polyline2d(verts,format="xyb",close=closed,dxfattribs={"layer":"BODY"})
    m.add_circle(left_hole,2,dxfattribs={"layer":"LEFT"})
    if mark is not None:
        dxf.layers.new("MARK")
        m.add_line(*mark,dxfattribs={"layer":"MARK"})
    dxf.saveas(path)


def params(doc, out, holes, **overrides):
    return dict(**guard(doc), outline_entity_id=out,hole_entity_ids=holes,
                minimum_wall_mm=3,work_origin_mm=ORIGIN,stock_bounds_mm=STOCK,
                safety_z_mm=6,profile=PROFILE) | overrides


def assert_geometry(test, result, ids, *, hole_x=7, origin=ORIGIN):
    out,a,b = ids
    test.assertEqual((result["scope"],result["units"],result["machine_acceptance"]),
                     ("offline_rounded_board_holes_profile_preview_only","mm","not_assessed"))
    test.assertEqual((result["outline_entity_id"],result["hole_entity_ids"]),(out,[a,b]))
    proof = result["clearance"]
    test.assertEqual(proof["corner_radius_mm"],10)
    test.assertEqual(proof["minimum_wall_mm"],3)
    test.assertEqual(proof["drawing_coordinates"],proof["work_coordinates"])
    first,second = proof["drawing_coordinates"]["holes"]
    test.assertEqual(first["nearest_region"],"bottom_left_corner")
    test.assertAlmostEqual(first["wall_lower_bound_mm"],8-hypot(hole_x-10,-4),places=8)
    test.assertEqual(second["wall_lower_bound_mm"],8)
    between = proof["drawing_coordinates"]["between_holes_wall_lower_bound_mm"]
    test.assertAlmostEqual(between,hypot(90-hole_x,44)-4,places=8)

    pr = result["preview"]
    test.assertEqual(pr["parameters"], dict(PROFILE, mode="closed_profile",compensation="auto",
                     work_origin_mm=origin, stock_bounds_mm=STOCK, safety_z_mm=6))
    test.assertEqual([l["z_mm"] for l in pr["levels"]],[-1,-2,-2.5])
    expected_joins = [(10,-1),(90,-1),(101,10),(101,50),(90,61),(10,61),(-1,50),(-1,10)]
    for level in pr["levels"]:
        pa,pb,outer = level["paths"]
        test.assertEqual([(p["entity_id"],p["side"]) for p in (pa,pb,outer)],
                         [(a,"inside"),(b,"inside"),(out,"outside")])
        for path, original in ((pa,(hole_x,6)),(pb,(90,50))):
            test.assertEqual(path["centerline"],{"type":"CIRCLE",
                "center":[v-o for v,o in zip(original,origin,strict=True)],"radius":1})
        shape = outer["centerline"]
        test.assertTrue(shape["closed"])
        vertices = shape["vertices"]
        test.assertEqual(len(vertices),8)
        actual_joins = sorted((round(v[0]+origin[0],9),round(v[1]+origin[1],9)) for v in vertices)
        test.assertEqual(actual_joins,sorted(expected_joins))
        arcs = [(prev,nxt) for prev,nxt in zip(vertices,vertices[1:]+vertices[:1],strict=True) if prev[2]]
        test.assertEqual(len(arcs),4)
        for prv,nxt in arcs:
            test.assertAlmostEqual(abs(4*degrees(atan(prv[2]))),90,places=9)
            # A 90° chord is R·sqrt(2), independent of production offsets.
            test.assertAlmostEqual(hypot(prv[0]-nxt[0],prv[1]-nxt[1])/sqrt(2),11,places=9)
        for p in (pa,pb,outer):
            plunge, = (m for m in p["motions"] if m["kind"]=="approach")
            retract, = (m for m in p["motions"] if m["kind"]=="retract")
            test.assertEqual((plunge["to_mm"][2],retract["from_mm"][2]),(level["z_mm"],level["z_mm"]))
            test.assertEqual((plunge["from_mm"][2],retract["to_mm"][2]),(6,6))


async def exercise_rounded_board_preview(test, request, root):
    async def ok(method,**args):
        result = await request(method,**args)
        test.assertTrue(result["ok"],result)
        return result["result"]

    async def deny(code,args,*terms):
        result = await request(TOOL,**args)
        test.assertFalse(result["ok"],result)
        test.assertNotIn("result",result)
        test.assertEqual(result["error"]["code"],code,result)
        for term in terms:
            test.assertIn(term,result["error"]["message"])

    async def state():
        doc = await ok("get_document")
        q = dict(document_id=doc["document_id"])
        return doc,await ok("get_selection",**q),await ok("cam_list",**q)

    initial = {f.name for f in root.iterdir()}
    write_r12(root/DXF)
    read = await ok("import_dxf",path=DXF,source_unit="mm",preserve_layer_state=True,**guard((await state())[0]))
    available = await ok("list_entities",**guard(read))
    out,a,b,line = (next(e["id"] for e in available["entities"] if e["layer"]==n)
                    for n in ("BODY","LEFT","RIGHT","NOTES"))
    await ok("save_project_as",path=PROJECT,**guard(read))
    old = await state()
    src,saved = ((root/n).read_bytes() for n in (DXF,PROJECT))
    args = params(old[0],out,[a,b])
    baseline = await ok(TOOL,**args)
    assert_geometry(test,baseline,(out,a,b))
    # Separate route proves no new tool offset or changed nesting order.
    direct = await ok("cam_preview",entity_ids=[out,a,b],spec=baseline["preview"]["parameters"],**guard(old[0]))
    test.assertEqual(direct,baseline["preview"])
    await deny("OUT_OF_BOUNDS",args | {"stock_bounds_mm":[nextafter(-11,inf),-6,91,56]})
    await deny("DEGENERATE_GEOMETRY",args | {"work_origin_mm":[-(2**52),5]})
    await deny("OFFSET_COLLAPSE",args | {"profile":PROFILE | {"tool_diameter_mm":4},
                                         "stock_bounds_mm":[-12,-7,92,57]})
    await deny("INVALID_ARGUMENT",args | {"hole_entity_ids":[a,a]})
    await deny("INVALID_ARGUMENT",args | {"hole_entity_ids":[a,out]})
    await deny("ROUNDED_BOARD_CIRCLE_REQUIRED",args | {"hole_entity_ids":[a,line]},"第 2 孔")
    await deny(WALL,args | {"minimum_wall_mm":nextafter(3,inf)},"第 1 孔","bottom_left_corner")
    test.assertEqual(await state(),old)

    await ok("move_entities",entity_ids=[b],delta_mm=[-77,-44],**guard(old[0]))
    close = await state()
    await deny(WALL,args | guard(close[0]),"两孔")
    await deny("STALE_DOCUMENT",args)
    test.assertEqual(await state(),close)
    await ok("undo",**guard(close[0]))
    await ok("move_entities",entity_ids=[a],delta_mm=[-.25,0],**guard((await state())[0]))
    moved = await state()
    await deny(WALL,args | guard(moved[0]),"第 1 孔","bottom_left_corner")
    test.assertEqual(await state(),moved)
    await ok("undo",**guard(moved[0]))
    fresh = await ok("open_project",path=PROJECT,**guard((await state())[0]))
    assert_geometry(test,await ok(TOOL,**(args | guard(fresh))),(out,a,b))
    test.assertEqual(((root/DXF).read_bytes(),(root/PROJECT).read_bytes()),(src,saved))
    test.assertEqual({f.name for f in root.iterdir()},initial | {DXF,PROJECT})


class RoundedBoardPreviewTests(unittest.TestCase):
    def test_hand_authored_r12_corner_truth_hole_order_and_readonly(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd, server = Commands(),make_server(root)

            def local(workspace,tool,args):
                try:
                    return {"ok":True,"result":cmd.call_local(tool,args,workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(method,**args):
                return (await server.call_tool(method,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_rounded_board_preview(self,request,root))

    def test_inside_or_outside_arc_by_ulp_winding_and_true_tangency(self):
        cases = (
            (7.25,True,None,True,None), (6.75,False,None,True,WALL),
            (nextafter(7,-inf),False,None,True,WALL), (nextafter(7,inf),False,None,True,None),
            (7,False,-0.41421356237309503,True,"ROUNDED_BOARD_OUTLINE_REQUIRED"),
            (7,False,0,True,"ROUNDED_BOARD_OUTLINE_REQUIRED"),
            (7,False,0.41421356237309503,False,"ROUNDED_BOARD_OUTLINE_REQUIRED"),
        )
        for x,reverse,arc,closed,error in cases:
            with self.subTest(x=x,reverse=reverse,arc=arc,closed=closed), TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                write_r12(root/DXF,left_hole=(x,6),reverse=reverse,change_arc=arc,closed=closed)
                cmd = Commands()
                doc = cmd.import_dxf(root/DXF,source_unit="mm",preserve_layer_state=True,**cmd.guard())
                by_layer = {e.layer:e.id for e in cmd.document.drawing.entities}
                args = params(doc,by_layer["BODY"],[by_layer["LEFT"],by_layer["RIGHT"]],
                              work_origin_mm=[0,0],stock_bounds_mm=[-1,-1,101,61])
                before = cmd.document.drawing,cmd.get_document(),set(root.iterdir())
                if error:
                    with self.assertRaises(WorkbenchError) as e:
                        cmd.preview_rounded_board_holes_then_profile(**args)
                    self.assertEqual(e.exception.code,error)
                else:
                    result = cmd.preview_rounded_board_holes_then_profile(**args)
                    self.assertEqual(len(result["preview"]["levels"]),3)
                    for level in result["preview"]["levels"]:
                        self.assertEqual([p["side"] for p in level["paths"]],["inside","inside","outside"])
                self.assertEqual((cmd.document.drawing,cmd.get_document(),set(root.iterdir())),before)

    def test_far_origin_keeps_exact_geometry_but_rejects_rounded_hole_coordinate(self):
        shift = 2**19
        for x, error in ((7, None),(nextafter(7,inf),"DEGENERATE_GEOMETRY"),
                         (nextafter(7,-inf),WALL)):
            with self.subTest(x=x), TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                write_r12(root/DXF,left_hole=(x,6))
                cmd = Commands()
                doc = cmd.import_dxf(root/DXF,source_unit="mm",**cmd.guard())
                by_layer = {e.layer:e.id for e in cmd.document.drawing.entities}
                opts = params(doc,by_layer["BODY"],[by_layer["LEFT"],by_layer["RIGHT"]],
                              work_origin_mm=[-shift,5],stock_bounds_mm=[shift-1,-6,shift+101,56])
                before = cmd.document.drawing,cmd.get_document(),set(root.iterdir())
                if error:
                    with self.assertRaises(WorkbenchError) as e:
                        cmd.preview_rounded_board_holes_then_profile(**opts)
                    self.assertEqual(e.exception.code,error)
                else:
                    r = cmd.preview_rounded_board_holes_then_profile(**opts)
                    self.assertEqual(r["clearance"]["work_coordinates"]["holes"][0]["wall_lower_bound_mm"],3)
                    self.assertEqual(r["preview"]["levels"][0]["paths"][0]["centerline"]["center"],[shift+7,1])
                self.assertEqual((cmd.document.drawing,cmd.get_document(),set(root.iterdir())),before)

    def test_strict_mcp_requires_explicit_ids_origin_stock_and_no_commit_option(self):
        async def attempt():
            s = make_server(Path("."))
            args = params(Commands().get_document(),"out",["a","b"])
            for bad in (
                args | {"expected_revision":True}, args | {"hole_entity_ids":["a"]},
                args | {"minimum_wall_mm":0}, args | {"work_origin_mm":[0]},
                args | {"profile":PROFILE | {"compensation":"inside"}},
                args | {"machine_format":"NC"}, args | {"apply":True},
                {k:v for k,v in args.items() if k!="stock_bounds_mm"},
            ):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await s.call_tool(TOOL,bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(attempt())
            wire.assert_not_called()
