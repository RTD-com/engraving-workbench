"""Independent, read-only check of existing geometry after a user moves holes."""

import asyncio
from math import inf, nextafter, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.capsule_clearance import check_clearances
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Circle, Polyline, Vertex
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_mounting_plate import BASE as PLATE
from test_capsule_outline import X_VERTICES, Y_VERTICES


TOOL = "check_capsule_mounting_clearance"
PROJECT, DXF = "moved-hole.cad.json", "wall-source.dxf"


async def exercise_capsule_clearance(test,request,root):
    async def ok(method, **args):
        reply=await request(method,**args)
        test.assertTrue(reply["ok"],reply)
        return reply["result"]

    async def reject(code, args):
        reply=await request(TOOL,**args)
        test.assertFalse(reply["ok"],reply)
        test.assertEqual(reply["error"]["code"],code,reply)
        test.assertNotIn("result",reply)

    async def state():
        doc=await ok("get_document")
        ctx=dict(document_id=doc["document_id"])
        return doc, await ok("get_selection",**ctx), await ok("cam_list",**ctx)

    original_entries={p.name for p in root.iterdir()}
    test.assertTrue({PROJECT,DXF}.isdisjoint(original_entries))
    for n in ("BODY","MOUNTS"):
        await ok("create_layer",name=n,**guard(await ok("get_document")))
    plate=await ok("create_capsule_mounting_plate",**PLATE,**guard(await ok("get_document")))
    a,b=plate["hole_ids"]
    key=plate["outline_id"]
    await ok("export_dxf",path=DXF,layer_names=["BODY","MOUNTS"],**guard(plate))
    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    originals={n:(root/n).read_bytes() for n in (PROJECT,DXF)}
    clauses=dict(outline_entity_id=key,hole_entity_ids=[a,b],minimum_wall_mm=5)
    async def checked(call=clauses):
        before=await state()
        result=await ok(TOOL,**(call | guard(before[0])))
        test.assertEqual(await state(),before)
        test.assertEqual(result["revision"],before[0]["revision"])
        test.assertEqual({n:(root/n).read_bytes() for n in originals},originals)
        test.assertEqual({p.name for p in root.iterdir()},original_entries | {PROJECT,DXF})
        return result

    first=await checked()
    test.assertEqual((first["scope"],first["units"],first["axis"],first["minimum_wall_mm"],first["fits"]),
                     ("planar_design_only","mm","x",5,True))
    test.assertEqual(first["outline_entity_id"],key)
    test.assertEqual(first["between_holes"],{"clearance_lower_bound_mm":32,"meets_minimum_wall":True})
    test.assertEqual(first["holes"],[
        {"entity_id":eid,"edge_clearance_lower_bound_mm":6,"edge_meets_minimum_wall":True,
         "nearest_axis_region":"axis_span"} for eid in (a,b)
    ])
    ordered=await checked(clauses | {"hole_entity_ids":[b,a]})
    test.assertEqual(ordered["holes"],first["holes"][::-1])

    async def move(eid,dx,dy):
        await ok("move_entities",entity_ids=[eid],delta_mm=[dx,dy],**guard(await ok("get_document")))

    before_move=guard(await ok("get_document"))
    await move(a,0,1)
    exact=await checked()
    test.assertTrue(exact["fits"])
    test.assertEqual(exact["holes"][0]["edge_clearance_lower_bound_mm"],5)
    await reject("STALE_DOCUMENT",clauses | before_move)

    await move(a,0,.25)
    moved=await checked()
    test.assertFalse(moved["fits"])
    test.assertEqual(moved["holes"][0]["edge_clearance_lower_bound_mm"],4.75)
    test.assertFalse(moved["holes"][0]["edge_meets_minimum_wall"])
    test.assertTrue(moved["holes"][1]["edge_meets_minimum_wall"] and moved["between_holes"]["meets_minimum_wall"])

    # A hole beyond the endpoint must be checked against the round end,
    # not the infinite line through the two support centers.
    await move(a,-1.25,-1.25)
    end=await checked()
    test.assertFalse(end["fits"])
    test.assertEqual(end["holes"][0]["nearest_axis_region"],"end")
    test.assertEqual(end["holes"][0]["edge_clearance_lower_bound_mm"],4.75)
    await move(a,16.25,0)
    await move(b,-15,0)
    near_pair=await checked()
    test.assertFalse(near_pair["fits"])
    test.assertTrue(all(h["edge_meets_minimum_wall"] for h in near_pair["holes"]))
    test.assertEqual(near_pair["between_holes"],{"clearance_lower_bound_mm":2,"meets_minimum_wall":False})
    await move(b,-10,0)
    coincident=await checked()
    test.assertFalse(coincident["fits"])
    test.assertEqual(coincident["between_holes"]["clearance_lower_bound_mm"],-8)

    before_errors=await state()
    context=clauses | guard(before_errors[0])
    await reject("INVALID_ARGUMENT",context | {"hole_entity_ids":[a,a]})
    await reject("INVALID_ARGUMENT",context | {"hole_entity_ids":[key,a]})
    await reject("UNKNOWN_ENTITY",context | {"hole_entity_ids":[a,"unknown-id"]})
    await reject("UNSUPPORTED_CAPSULE_OUTLINE",context | {"outline_entity_id":b,"hole_entity_ids":[key,a]})
    test.assertEqual(await state(),before_errors)
    test.assertEqual({n:(root/n).read_bytes() for n in originals},originals)

    # Roll back only the six explicit moves. No check creates an undo
    # entry, and the original saved version can be reopened without edits.
    for _ in range(6):
        await ok("undo",**guard(await ok("get_document")))
    back=await state()
    test.assertFalse(back[0]["dirty"])
    original_again=await checked()
    test.assertEqual(original_again["holes"],first["holes"])
    reopened=await ok("open_project",path=PROJECT,**guard(back[0]))
    test.assertNotEqual(reopened["document_id"],back[0]["document_id"])
    test.assertEqual((await checked())["holes"],first["holes"])
    imported=await ok("import_dxf",path=DXF,source_unit="mm",**guard(reopened))
    body,=(await ok("list_entities",layer="BODY",**guard(imported)))["entities"]
    holes=(await ok("list_entities",layer="MOUNTS",**guard(imported)))["entities"]
    test.assertEqual(len(holes),2)
    received=await checked(clauses | {"outline_entity_id":body["id"],"hole_entity_ids":[h["id"] for h in holes]})
    test.assertTrue(received["fits"])
    test.assertEqual(received["between_holes"],first["between_holes"])
    test.assertEqual([h["edge_clearance_lower_bound_mm"] for h in received["holes"]],[6,6])


def shape(vertices=X_VERTICES, closed=True):
    return Polyline(tuple(Vertex(*v) for v in vertices),closed)


def reverse(vertices):
    return [(*vertices[i][:2],-vertices[(i-1)%len(vertices)][2]) for i in range(len(vertices)-1,-1,-1)]


class CapsuleClearanceTests(unittest.TestCase):
    def test_reopened_and_moved_holes_via_strict_mcp(self):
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
                asyncio.run(exercise_capsule_clearance(self,request,root))
            self.assertEqual(marker.read_bytes(),b"desktop sentinel")

    def test_exact_axis_proof_supports_cycles_and_full_reverse_only(self):
        for vertices,holes,axis in (
            (X_VERTICES,(Circle((20,5),4),Circle((60,5),4)),"x"),
            (Y_VERTICES,(Circle((-40,50),4),Circle((-40,90),4)),"y"),
        ):
            for order in (vertices,reverse(vertices)):
                for k in range(4):
                    with self.subTest(axis=axis,k=k,order=order):
                        proof=check_clearances(shape(order[k:]+order[:k]),holes,6)
                        self.assertEqual((proof["fits"],proof["axis"]),(True,axis))
        good=[list(v) for v in X_VERTICES]
        inward=[v[:2]+[-v[2]] for v in good]
        near=[v[:] for v in good]
        near[1][2]=nextafter(1,0)
        broken=[v[:] for v in good]
        broken[0][0]-=.01
        wrong_order=[good[0],good[2],good[1],good[3]]
        split=[*good,good[0]]
        holes=(Circle((20,5),4),Circle((60,5),4))
        for outline in (shape(good,False),shape(inward),shape(near),shape(broken),shape(wrong_order),
                        shape(split),Circle((20,5),10)):
            with self.subTest(outline=outline),self.assertRaises(WorkbenchError) as error:
                check_clearances(outline,holes,5)
            self.assertEqual(error.exception.code,"UNSUPPORTED_CAPSULE_OUTLINE")
        for bad in (shape(),Circle((20,5),0),Circle((1e12,5),4)):
            with self.subTest(hole=bad),self.assertRaises(WorkbenchError) as error:
                check_clearances(shape(),(bad,holes[1]),5)
            self.assertEqual(error.exception.code,"INVALID_CAPSULE_HOLE")

    def test_exact_thresholds_and_conservative_irrational_distances(self):
        other=Circle((60,5),4)
        self.assertTrue(check_clearances(shape(),(Circle((20,6),4),other),5)["fits"])
        late=check_clearances(shape(),(Circle((20,nextafter(6,inf)),4),other),5)
        self.assertFalse(late["fits"])
        self.assertFalse(late["holes"][0]["edge_meets_minimum_wall"])
        self.assertFalse(check_clearances(shape(),(Circle((20,5),4),other),nextafter(6,inf))["fits"])
        diagonal=check_clearances(shape(),(Circle((19,6),4),other),5)
        self.assertFalse(diagonal["fits"])
        self.assertEqual(diagonal["holes"][0]["nearest_axis_region"],"end")
        delta=6-sqrt(2)-diagonal["holes"][0]["edge_clearance_lower_bound_mm"]
        self.assertTrue(0 <= delta < 2e-9)
        close=(Circle((35,5),4),Circle((45,5),4))
        self.assertTrue(check_clearances(shape(),close,2)["fits"])
        slight=check_clearances(shape(),close,nextafter(2,inf))
        self.assertFalse(slight["fits"])
        self.assertFalse(slight["between_holes"]["meets_minimum_wall"])
        self.assertFalse(check_clearances(shape(),(Circle((20,5),12),other),1)["fits"])

    def test_strict_schema_requires_two_ids_and_independent_wall(self):
        async def exercise():
            mcp=make_server(Path("."))
            schema=next(s.input_schema for s in await mcp.list_tools() if s.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args=dict(document_id="doc",expected_revision=0,outline_entity_id="outline",
                      hole_entity_ids=["a","b"],minimum_wall_mm=5)
            for key in ("minimum_wall_mm","outline_entity_id","hole_entity_ids","expected_revision"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"minimum_wall_mm":True},{"minimum_wall_mm":0},{"hole_entity_ids":["a"]},
                        {"hole_entity_ids":["a",7]},{"output_path":"other.json"},{"expected_revision":False}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
