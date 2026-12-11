"""Guard a two-hole edit in the desktop without accepting partial movement."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_mounting_plate import BASE, SPEC


TOOL = "move_capsule_mounting_holes"
PROJECT = "guarded-hole-move.cad.json"
ORIGINAL = [[20,5],[60,5]]
BOUNDARY = [[20,6],[60,5]]
APPROVED_PAIR = [[20,5.5],[60,4.5]]


async def exercise_capsule_hole_move(test,request,root):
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

    def entries():
        return {p.name for p in root.iterdir()}

    initial_entries=entries()
    test.assertNotIn(PROJECT,initial_entries)
    for layer in ("BODY","MOUNTS","MOUNT_RIGHT"):
        await ok("create_layer",name=layer,**guard(await ok("get_document")))
    plate=await ok("create_capsule_mounting_plate",**BASE,**guard(await ok("get_document")))
    a,b=plate["hole_ids"]
    outline=plate["outline_id"]
    spec=dict(outline_entity_id=outline,hole_entity_ids=[a,b],minimum_wall_mm=5)
    await ok("set_entity_style",entity_ids=[a],color=3,**guard(plate))
    await ok("set_entity_style",entity_ids=[b],layer="MOUNT_RIGHT",color=5,**guard(await ok("get_document")))
    guide=await ok("create_line",start_mm=[-20,-20],end_mm=[-10,-20],**guard(await ok("get_document")))
    cam_args=dict(entity_ids=plate["entity_ids"],spec=SPEC,**guard(guide))
    existing=await ok("cam_preview",**cam_args)
    operation=await ok("cam_commit",**cam_args,plan_hash=existing["plan_hash"],request_id="capsule-preview")
    known_op=operation["operation_id"]

    async def entities():
        doc=await ok("get_document")
        return [await ok("get_entity",document_id=doc["document_id"],entity_id=v) for v in (outline,a,b)]

    async def propose(targets, **extra):
        doc=await ok("get_document")
        return await ok(TOOL,**(spec | guard(doc) | {"target_centers_mm":targets} | extra))

    async def matches(centers, originals):
        rows=await entities()
        test.assertEqual(rows[0],originals[0])
        for row,old,center in zip(rows[1:],originals[1:],centers,strict=True):
            test.assertEqual(row,old | {"center":center})

    await ok("update_layer",name="MOUNT_RIGHT",locked=True,**guard(await ok("get_document")))
    locked=await state()
    for preview in (True,False):
        await reject("LAYER_NOT_EDITABLE",spec | guard(locked[0]) |
                     {"target_centers_mm":APPROVED_PAIR,"preview":preview})
    test.assertEqual(await state(),locked)
    await ok("update_layer",name="MOUNT_RIGHT",locked=False,**guard(locked[0]))

    before=await state()
    originals=await entities()
    test.assertFalse(before[2]["operations"][0]["stale"])
    test.assertEqual(before[1]["entities"][0]["id"],guide["entity_id"])
    dry=await propose(BOUNDARY)
    test.assertEqual((dry["preview"],dry["status"],dry["fits"],dry["applied"],dry["moved_entity_ids"]),
                     (True,"preview_only",True,False,[]))
    test.assertEqual((dry["document_id"],dry["revision"]),(before[0]["document_id"],before[0]["revision"]))
    test.assertEqual(dry["holes"][0]["edge_clearance_lower_bound_mm"],5)
    test.assertEqual([h["original_center_mm"] for h in dry["holes"]],ORIGINAL)
    test.assertEqual([h["target_center_mm"] for h in dry["holes"]],BOUNDARY)
    swapped=await propose(BOUNDARY[::-1],hole_entity_ids=[b,a])
    test.assertEqual(swapped["holes"],dry["holes"][::-1])
    test.assertEqual(await state(),before)

    # Right hole also has a distinct valid target; left failure must leave both untouched.
    trial=[[20,6.25],[60,4.5]]
    for preview in (True,False):
        refused=await propose(trial,preview=preview)
        test.assertEqual((refused["status"],refused["fits"],refused["applied"],refused["moved_entity_ids"]),
                         ("insufficient_wall",False,False,[]))
        test.assertEqual(refused["holes"][0]["edge_clearance_lower_bound_mm"],4.75)
        test.assertFalse(refused["holes"][0]["edge_meets_minimum_wall"])
        test.assertTrue(refused["holes"][1]["edge_meets_minimum_wall"] and refused["between_holes"]["meets_minimum_wall"])
        test.assertEqual(await state(),before)
        await matches(ORIGINAL,originals)
    pair=await propose([[35,5],[45,5]],preview=False)
    test.assertEqual(pair["status"],"insufficient_wall")
    test.assertTrue(all(r["edge_meets_minimum_wall"] for r in pair["holes"]))
    test.assertEqual(pair["between_holes"],{"clearance_lower_bound_mm":2,"meets_minimum_wall":False})
    cap=await propose([[18.75,5],[60,4.5]],preview=False)
    test.assertEqual(cap["status"],"insufficient_wall")
    test.assertEqual(cap["holes"][0]["nearest_axis_region"],"end")
    test.assertEqual(cap["holes"][0]["edge_clearance_lower_bound_mm"],4.75)

    args=spec | guard(before[0]) | {"target_centers_mm":BOUNDARY,"preview":False}
    await reject("STALE_DOCUMENT",args | {"expected_revision":before[0]["revision"]-1})
    await reject("INVALID_ARGUMENT",args | {"hole_entity_ids":[a,a]})
    await reject("INVALID_CAPSULE_HOLE",args | {"hole_entity_ids":[a,guide["entity_id"]]})
    await reject("UNSUPPORTED_CAPSULE_OUTLINE",args | {"outline_entity_id":guide["entity_id"]})
    await reject("INVALID_CAPSULE_HOLE",args | {"target_centers_mm":[[1e12,6],[60,5]]})
    test.assertEqual(await state(),before)
    test.assertEqual(entries(),initial_entries)

    applied=await propose(BOUNDARY,preview=False)
    test.assertEqual((applied["status"],applied["applied"],applied["moved_entity_ids"]),("applied",True,[a]))
    test.assertEqual(applied["revision"],before[0]["revision"]+1)
    await matches(BOUNDARY,originals)
    after=await state()
    test.assertEqual(after[1]["entities"],before[1]["entities"])
    test.assertEqual(after[2]["operations"][0]["operation_id"],known_op)
    test.assertTrue(after[2]["operations"][0]["stale"])
    returned=await ok("undo",**guard(after[0]))
    await matches(ORIGINAL,originals)
    test.assertFalse((await state())[2]["operations"][0]["stale"])
    await ok("redo",**guard(returned))
    await matches(BOUNDARY,originals)

    prior_pair=await state()
    both=await propose(APPROVED_PAIR,preview=False)
    test.assertEqual((both["status"],both["moved_entity_ids"]),("applied",[a,b]))
    test.assertEqual(both["revision"],prior_pair[0]["revision"]+1)
    await matches(APPROVED_PAIR,originals)
    before_equal=await state()
    equal=await propose(APPROVED_PAIR,preview=False)
    test.assertEqual((equal["status"],equal["applied"],equal["moved_entity_ids"]),("unchanged",False,[]))
    test.assertTrue(equal["fits"])
    test.assertEqual(await state(),before_equal)
    undid=await ok("undo",**guard(before_equal[0]))
    await matches(BOUNDARY,originals)  # both holes from one undo
    await ok("redo",**guard(undid))
    await matches(APPROVED_PAIR,originals)
    test.assertEqual(entries(),initial_entries)

    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    saved=(root/PROJECT).read_bytes()
    reopened=await ok("open_project",path=PROJECT,**guard(await ok("get_document")))
    test.assertNotEqual(reopened["document_id"],before[0]["document_id"])
    await matches(APPROVED_PAIR,originals)
    test.assertEqual((root/PROJECT).read_bytes(),saved)
    test.assertEqual(entries(),initial_entries | {PROJECT})


class CapsuleHoleMoveTests(unittest.TestCase):
    def test_strict_mcp_atomic_wall_guard_and_saved_identity(self):
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            marker=root/".engraving.lock"
            marker.write_bytes(b"desktop sentinel")
            cmd,mcp=Commands(),make_server(root)

            def local(ws,method,args):
                try:
                    return {"ok":True,"result":cmd.call_local(method,args,ws)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(method,**args):
                return (await mcp.call_tool(method,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_capsule_hole_move(self,request,root))
            self.assertEqual(marker.read_bytes(),b"desktop sentinel")

    def test_can_correct_an_already_insufficient_wall(self):
        cmd=Commands()
        made=cmd.create_capsule_mounting_plate(lower_left_mm=[10,-5],width_mm=60,height_mm=20,
                                               hole_diameter_mm=8,minimum_wall_mm=5,**cmd.guard())
        cmd.move_entities(made["hole_ids"][:1],[0,2],**cmd.guard())
        scope=dict(outline_entity_id=made["outline_id"],hole_entity_ids=made["hole_ids"],minimum_wall_mm=5)
        self.assertFalse(cmd.check_capsule_mounting_clearance(**scope,**cmd.guard())["fits"])
        self.assertTrue(cmd.move_capsule_mounting_holes(**scope,**cmd.guard(),target_centers_mm=ORIGINAL,
                                                       preview=False)["applied"])
        self.assertTrue(cmd.check_capsule_mounting_clearance(**scope,**cmd.guard())["fits"])

    def test_strict_schema_requires_two_targets_and_defaults_to_preview(self):
        async def exercise():
            mcp=make_server(Path("."))
            schema=next(s.input_schema for s in await mcp.list_tools() if s.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            self.assertIs(schema["properties"]["preview"]["default"],True)
            args=dict(document_id="doc",expected_revision=0,outline_entity_id="o",hole_entity_ids=["a","b"],
                      minimum_wall_mm=5,target_centers_mm=BOUNDARY)
            for key in ("target_centers_mm","hole_entity_ids","minimum_wall_mm","expected_revision"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"target_centers_mm":[[20,5]]},{"target_centers_mm":[[True,5],[60,5]]},
                        {"target_centers_mm":[[20,5,0],[60,5]]},{"minimum_wall_mm":0},
                        {"preview":"false"},{"output_path":"device.json"},{"allow_partial":True}):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await mcp.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
