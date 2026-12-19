"""Fixed-anchor, hole-preserving capsule resize and stale offline evidence."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.capsule_resize import resized_capsule
from engraving.commands import Commands
from engraving.constructions import capsule_outline
from engraving.document import WorkbenchError
from engraving.geometry import Polyline
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_mounting_plate import BASE, SPEC
from test_capsule_plate_audit import TOOL as AUDIT, arguments


TOOL = "resize_capsule_mounting_outline"
ORIGINAL = "before-resize.cam-audit.json"
UPDATED = "after-resize.cam-audit.json"
DXF, PROJECT = "fixed-hole-resize.dxf", "fixed-hole-resize.cad.json"
NEW_VERTICES = [[20,-5,0],[59,-5,1],[59,15,0],[20,15,1]]


async def exercise_capsule_resize(test, request, root):
    async def ok(method, **args):
        reply = await request(method,**args)
        test.assertTrue(reply["ok"],reply)
        return reply["result"]

    async def reject(method, code, args, *notes):
        reply = await request(method,**args)
        test.assertFalse(reply["ok"],reply)
        test.assertEqual(reply["error"]["code"],code,reply)
        test.assertNotIn("result",reply)
        for note in notes:
            test.assertIn(note,reply["error"]["message"])

    def entries():
        return {p.name for p in root.iterdir()}

    async def state():
        doc = await ok("get_document")
        ctx = dict(document_id=doc["document_id"])
        return doc, await ok("get_selection",**ctx), await ok("cam_list",**ctx)

    async def scene(doc):
        return [await ok("get_entity",entity_id=e,document_id=doc["document_id"]) for e in ids]

    async def receipt(doc, name):
        fields = dict(**guard(doc),entity_ids=ids,spec=SPEC)
        cam = await ok("cam_preview",**fields)
        exported = await ok("cam_export_audit_json",output_path=name,plan_hash=cam["plan_hash"],**fields)
        return exported["sha256"], (root/name).read_bytes(), cam

    initial = entries()
    for name in ("BODY","MOUNTS"):
        await ok("create_layer",name=name,**guard(await ok("get_document")))
    plate = await ok("create_capsule_mounting_plate",**BASE,**guard(await ok("get_document")))
    ids = plate["entity_ids"]
    body,a,b = ids
    await ok("set_entity_style",entity_ids=[body],color=5,**guard(plate))
    await ok("set_entity_style",entity_ids=[a],color=3,**guard(await ok("get_document")))
    guide = await ok("create_line",start_mm=[-20,-20],end_mm=[-10,-20],**guard(await ok("get_document")))
    base = dict(outline_entity_id=body,hole_entity_ids=[a,b],width_mm=59,height_mm=20,minimum_wall_mm=5)

    for lock in ({"locked":True},{"off":True}):
        await ok("update_layer",name="BODY",**lock,**guard(await ok("get_document")))
        frozen = await state()
        for preview in (True,False):
            await reject(TOOL,"LAYER_NOT_EDITABLE",base | guard(frozen[0]) | {"preview":preview})
        test.assertEqual(await state(),frozen)
        await ok("update_layer",name="BODY",**{k:False for k in lock},**guard(frozen[0]))

    # Reference-only holes can remain locked without modifying their entities.
    await ok("update_layer",name="MOUNTS",locked=True,**guard(await ok("get_document")))
    current = await ok("get_document")
    old_digest, old_data, plan = await receipt(current,ORIGINAL)
    old_cam = await ok("cam_commit",plan_hash=plan["plan_hash"],spec=SPEC,entity_ids=ids,
                       request_id="before-resize",**guard(current))
    before = await state()
    shapes = await scene(before[0])
    test.assertEqual([e["id"] for e in before[1]["entities"]],[guide["entity_id"]])
    saved_op, = before[2]["operations"]
    test.assertFalse(saved_op["stale"])
    test.assertEqual(saved_op["operation_id"],old_cam["operation_id"])
    old_args = arguments(before[0],ids,ORIGINAL,old_digest)
    test.assertTrue((await ok(AUDIT,**old_args))["geometry_matches"])

    fields = base | guard(before[0])
    dry = await ok(TOOL,**fields)
    test.assertEqual((dry["preview"],dry["status"],dry["fits"],dry["applied"],dry["revision"]),
                     (True,"preview_only",True,False,before[0]["revision"]))
    test.assertEqual(dry["before_bounds_mm"],dict(min_x=10,min_y=-5,max_x=70,max_y=15,width=60,height=20))
    test.assertEqual(dry["target_bounds_mm"],dict(min_x=10,min_y=-5,max_x=69,max_y=15,width=59,height=20))
    test.assertEqual(dry["target_outline"],{"type":"POLYLINE","closed":True,"vertices":NEW_VERTICES})
    test.assertEqual([h["entity_id"] for h in dry["holes"]],[a,b])
    test.assertEqual([h["center_mm"] for h in dry["holes"]],[[20,5],[60,5]])
    test.assertEqual([h["radius_mm"] for h in dry["holes"]],[4,4])
    test.assertEqual([h["edge_clearance_lower_bound_mm"] for h in dry["holes"]],[6,5])
    test.assertEqual(dry["between_holes"]["clearance_lower_bound_mm"],32)
    taller = await ok(TOOL,**(fields | {"width_mm":62,"height_mm":22}))
    test.assertTrue(taller["fits"])
    test.assertEqual(taller["target_outline"]["vertices"],[[21,-5,0],[61,-5,1],[61,17,0],[21,17,1]])

    for proposed in ({"width_mm":58.75},{"width_mm":59,"minimum_wall_mm":5.01}):
        refused = await ok(TOOL,**(fields | {"preview":False} | proposed))
        test.assertEqual((refused["status"],refused["fits"],refused["applied"]),("insufficient_wall",False,False))
        test.assertEqual(refused["holes"][1]["edge_clearance_lower_bound_mm"],4.75 if proposed["width_mm"]<59 else 5)
        test.assertTrue(refused["holes"][0]["edge_meets_minimum_wall"])
        test.assertFalse(refused["holes"][1]["edge_meets_minimum_wall"])
    for bad,code in (({"width_mm":20},"INVALID_ARGUMENT"),({"height_mm":60},"INVALID_ARGUMENT"),
                     ({"width_mm":1e7},"INVALID_ARGUMENT"),({"hole_entity_ids":[a,a]},"INVALID_ARGUMENT"),
                     ({"hole_entity_ids":[a,guide["entity_id"]]},"INVALID_CAPSULE_HOLE"),
                     ({"expected_revision":before[0]["revision"]-1},"STALE_DOCUMENT")):
        await reject(TOOL,code,fields | {"preview":False} | bad)
    same = await ok(TOOL,**(fields | {"width_mm":60,"preview":False}))
    test.assertEqual((same["status"],same["applied"],same["revision"]),("unchanged",False,before[0]["revision"]))
    test.assertEqual(await state(),before)
    test.assertEqual(await scene(before[0]),shapes)
    test.assertEqual(entries(),initial | {ORIGINAL})

    commit = await ok(TOOL,**fields,preview=False)
    test.assertEqual((commit["status"],commit["applied"],commit["revision"]),("applied",True,before[0]["revision"]+1))
    after = await state()
    modified = await scene(after[0])
    test.assertEqual(modified,[shapes[0] | {"vertices":NEW_VERTICES},*shapes[1:]])
    test.assertEqual(after[1]["entities"],before[1]["entities"])
    test.assertEqual(after[2]["operations"], [saved_op | {"stale": True,
                                                           "stale_reasons": ["OPERATION_GEOMETRY_CHANGED"]}])
    await ok("cam_verify_audit_json",path=ORIGINAL,expected_sha256=old_digest)
    await reject(AUDIT,"CAPSULE_PLATE_AUDIT_SOURCE_MISMATCH",old_args | guard(after[0]),
                 "第 1 层外轮廓第 1 段")
    new_digest, new_data, plan2 = await receipt(after[0],UPDATED)
    new_audit_args = arguments(after[0],ids,UPDATED,new_digest)
    test.assertTrue((await ok(AUDIT,**new_audit_args))["geometry_matches"])
    test.assertEqual([p["centerline"] for p in plan2["levels"][0]["paths"][:2]],
                     [p["centerline"] for p in plan["levels"][0]["paths"][:2]])
    test.assertEqual(await state(),after)

    undone = await ok("undo",**guard(after[0]))
    test.assertEqual(await scene(undone),shapes)
    test.assertFalse((await state())[2]["operations"][0]["stale"])
    test.assertTrue((await ok(AUDIT,**(old_args | guard(undone))))["geometry_matches"])
    redone = await ok("redo",**guard(undone))
    test.assertEqual(await scene(redone),modified)
    test.assertTrue((await state())[2]["operations"][0]["stale"])
    await ok("export_dxf",path=DXF,layer_names=["BODY","MOUNTS"],**guard(redone))
    dxf = ezdxf.readfile(root/DXF)
    test.assertEqual(dxf.dxfversion,"AC1009")
    shell,left,right = list(dxf.modelspace())
    test.assertTrue(shell.is_closed)
    test.assertEqual([[v.dxf.location.x,v.dxf.location.y,v.dxf.bulge] for v in shell.vertices],NEW_VERTICES)
    for h,center in ((left,(20,5,0)),(right,(60,5,0))):
        test.assertEqual((h.dxftype(),tuple(h.dxf.center),h.dxf.radius),("CIRCLE",center,4))
    await ok("save_project_as",path=PROJECT,**guard(redone))
    saved = (root/PROJECT).read_bytes()
    reopened = await ok("open_project",path=PROJECT,**guard(await ok("get_document")))
    test.assertNotEqual(reopened["document_id"],redone["document_id"])
    test.assertEqual(await scene(reopened),modified)
    test.assertTrue((await ok(AUDIT,**(new_audit_args | guard(reopened))))["geometry_matches"])
    test.assertEqual(entries(),initial | {ORIGINAL,UPDATED,DXF,PROJECT})
    for name,data in ((ORIGINAL,old_data),(UPDATED,new_data),(PROJECT,saved)):
        test.assertEqual((root/name).read_bytes(),data)


class CapsuleResizeTests(unittest.TestCase):
    def test_preserves_holes_selection_and_anchors_with_single_edit(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            marker = root/".engraving.lock"
            marker.write_bytes(b"desk")
            cmd, server = Commands(), make_server(root)

            def local(workspace,tool,args):
                try:
                    return {"ok":True,"result":cmd.call_local(tool,args,workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(method,**args):
                return (await server.call_tool(method,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_capsule_resize(self,request,root))
            self.assertEqual(marker.read_bytes(),b"desk")

    def test_scope_and_rounding_sensitive_anchor(self):
        for outline in (capsule_outline([10,-5],20,60),
                        Polyline(capsule_outline([10,-5],60,20).vertices[1:] +
                                 capsule_outline([10,-5],60,20).vertices[:1],closed=True)):
            with self.subTest(outline=outline),self.assertRaises(WorkbenchError) as error:
                resized_capsule(outline,59,20)
            self.assertEqual(error.exception.code,"UNSUPPORTED_CAPSULE_RESIZE_GEOMETRY")
        _, before, after = resized_capsule(capsule_outline([-40,-20],60,20),59,20)
        self.assertEqual((before.min_x,before.min_y,after.min_x,after.min_y),(-40,-20,-40,-20))
        self.assertEqual(after.width,59)
        fractional = capsule_outline([.1,.1],60,20)
        with self.assertRaises(WorkbenchError) as error:
            resized_capsule(fractional,59,18.3)
        self.assertEqual(error.exception.code,"CAPSULE_RESIZE_ANCHOR_PRECISION")

    def test_strict_schema_requires_wall_and_excludes_hole_motion(self):
        async def exercise():
            server = make_server(Path("."))
            schema = next(row.input_schema for row in await server.list_tools() if row.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args = dict(document_id="doc",expected_revision=0,outline_entity_id="body",hole_entity_ids=["a","b"],
                        width_mm=59,height_mm=20,minimum_wall_mm=5)
            for key in ("minimum_wall_mm","width_mm","height_mm","expected_revision"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await server.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"width_mm":True},{"height_mm":float("inf")},{"preview":"false"},
                        {"target_centers_mm":[[20,5],[60,5]]},{"lower_left_mm":[0,0]}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
