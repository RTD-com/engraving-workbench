"""Whole-plaque offline preview guarded by independent finite-segment proofs."""

import asyncio
from math import dist, inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.capsule_job_preview import plaque_clearance
from engraving.capsule_mounting_plate import mounting_plate
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Circle, Line
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_mounting_plate import BASE, SPEC
from test_capsule_outline import assert_geometry, bbox


TOOL = "preview_capsule_plate_engrave_then_profile"
CLEARANCE = "CAPSULE_MARK_CLEARANCE_INSUFFICIENT"
PROJECT = "engrave-then-profile.cad.json"
STOCK = [-5,-5,65,25]
ORIGIN = [10,-5]
MARK = {"tool_diameter_mm":2,"depth_mm":.5,"max_stepdown_mm":.5}
PROFILE = {"tool_diameter_mm":4,"depth_mm":2.5,"max_stepdown_mm":1}


def arguments(doc, outline, holes, mark):
    return dict(**guard(doc),outline_entity_id=outline,hole_entity_ids=holes,engraving_entity_id=mark,
                work_origin_mm=ORIGIN,stock_bounds_mm=STOCK,safety_z_mm=5,minimum_wall_mm=5,
                minimum_mark_clearance_mm=5,engraving=MARK,profile=PROFILE)


async def exercise_capsule_job_preview(test, request, root):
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
        return doc, await ok("get_selection",**ctx), await ok("cam_list",**ctx)

    initial_entries = {p.name for p in root.iterdir()}
    for name in ("BODY","MOUNTS","MARKS"):
        await ok("create_layer",name=name,**guard(await ok("get_document")))
    plate = await ok("create_capsule_mounting_plate",**BASE,**guard(await ok("get_document")))
    ids = plate["entity_ids"]
    out,a,b = ids

    async def line(p,q):
        return (await ok("create_line",start_mm=p,end_mm=q,layer="MARKS",
                         **guard(await ok("get_document"))))["entity_id"]

    mark = await line([30,5],[50,5])
    outer_fail = await line([35,10],[45,10])
    interior_projection = await line([30,2],[30,8])
    point_id = (await ok("create_circle",center_mm=[40,5],radius_mm=1,layer="MARKS",
                         **guard(await ok("get_document"))))["entity_id"]
    guide = await line([-30,-20],[-25,-20])
    current = await ok("get_document")
    inputs = dict(entity_ids=ids,spec=SPEC,**guard(current))
    old = await ok("cam_preview",**inputs)
    await ok("cam_commit",request_id="unchanged-profile",plan_hash=old["plan_hash"],**inputs)

    await ok("update_layer",name="MOUNTS",off=True,**guard(await ok("get_document")))
    hidden = await state()
    await reject("CAPSULE_JOB_ENTITY_HIDDEN",arguments(hidden[0],out,[a,b],mark),"孔 1")
    test.assertEqual(await state(),hidden)
    await ok("update_layer",name="MOUNTS",off=False,**guard(hidden[0]))
    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    saved = (root/PROJECT).read_bytes()
    baseline = await state()
    test.assertEqual([e["id"] for e in baseline[1]["entities"]],[guide])
    args = arguments(baseline[0],out,[a,b],mark)
    combined = await ok(TOOL,**args)
    test.assertEqual((combined["scope"],combined["machine_acceptance"],combined["units"]),
                     ("offline_plaque_preview_only","not_assessed","mm"))
    test.assertEqual(combined["stage_order"],["engraving_line","holes_and_outer_profile"])
    test.assertEqual(combined["work_origin_mm"],ORIGIN)
    test.assertEqual(combined["stock_bounds_mm"],STOCK)
    clear = combined["clearance"]
    test.assertEqual(clear["scope"],"planar_design_only")
    test.assertEqual(clear["outer_clearance_lower_bound_mm"],9)
    test.assertEqual(clear["hole_clearances"],[{"entity_id":i,"clearance_lower_bound_mm":5} for i in (a,b)])
    test.assertEqual(clear["mounting_wall_check"]["between_holes"]["clearance_lower_bound_mm"],32)

    engraving,profile = combined["stages"]
    one,two = engraving["preview"],profile["preview"]
    test.assertEqual(engraving["kind"],"engraving_line")
    test.assertEqual(profile["kind"],"holes_and_outer_profile")
    mark_params = dict(**MARK,mode="on_line",compensation="none",work_origin_mm=ORIGIN,
                       stock_bounds_mm=STOCK,safety_z_mm=5)
    test.assertEqual(one,await ok("cam_preview",entity_ids=[mark],spec=mark_params,**guard(baseline[0])))
    test.assertEqual(two,await ok("cam_preview",entity_ids=ids,spec=SPEC,**guard(baseline[0])))
    test.assertEqual([l["z_mm"] for l in one["levels"]],[-.5])
    p, = one["levels"][0]["paths"]
    test.assertEqual((p["centerline"],p["entity_id"],p["side"]),
                     ({"type":"LINE","start":[20,10],"end":[40,10]},mark,"none"))
    test.assertEqual([l["z_mm"] for l in two["levels"]],[-1,-2,-2.5])
    for l in two["levels"]:
        left,right,outer = l["paths"]
        test.assertEqual([(r["entity_id"],r["side"]) for r in (left,right,outer)],
                         [(a,"inside"),(b,"inside"),(out,"outside")])
        test.assertEqual([left["centerline"]["radius"],right["centerline"]["radius"]],[2,2])
        vertices = outer["centerline"]["vertices"]
        test.assertEqual([v[:2] for v in vertices],[[10,-2],[50,-2],[50,22],[10,22]])
        assert_geometry(test,vertices,((50,10),(10,10)),12)
        test.assertLess(dist(bbox(outer["bounds_mm"]),(-2,-2,62,22)),1e-12)

    inverted = await ok(TOOL,**(args | {"hole_entity_ids":[b,a]}))
    test.assertEqual([r["entity_id"] for r in inverted["stages"][1]["preview"]["levels"][0]["paths"]],[b,a,out])
    test.assertEqual(inverted["clearance"]["hole_clearances"],clear["hole_clearances"][::-1])
    await reject(CLEARANCE,args | {"engraving_entity_id":outer_fail},"外壁","4 mm")
    projected = await ok(TOOL,**(args | {"engraving_entity_id":interior_projection}))
    test.assertEqual(projected["clearance"]["hole_clearances"][0]["clearance_lower_bound_mm"],5)
    await reject(CLEARANCE,args | {"engraving_entity_id":interior_projection,"minimum_mark_clearance_mm":5.01},
                 "第 1 孔","5 mm")
    await reject(CLEARANCE,args | {"minimum_mark_clearance_mm":nextafter(5,inf)},"第 1 孔")
    await reject("INVALID_CAPSULE_MARK_LINE",args | {"engraving_entity_id":point_id})
    await reject("INVALID_ARGUMENT",args | {"engraving_entity_id":a})
    await reject("INVALID_ARGUMENT",args | {"engraving":MARK | {"depth_mm":3}},"终深")
    await reject("STALE_DOCUMENT",args | {"expected_revision":baseline[0]["revision"]-1})
    await reject("CAPSULE_WALL_INSUFFICIENT",args | {"minimum_wall_mm":6.1},"第 1 孔")
    # The mark fits this box, but the second stage does not; no partial
    # success or first-stage preview is returned.
    await reject("OUT_OF_BOUNDS",args | {"stock_bounds_mm":[0,0,60,20]})
    test.assertEqual(await state(),baseline)
    test.assertEqual({p.name for p in root.iterdir()},initial_entries | {PROJECT})

    moved = await ok("move_entities",entity_ids=[mark],delta_mm=[.25,0],**guard(baseline[0]))
    snapshot = await state()
    await reject(CLEARANCE,args | guard(moved),"第 2 孔","4.75 mm")
    test.assertEqual(await state(),snapshot)
    undone = await ok("undo",**guard(snapshot[0]))
    reopened = await ok("open_project",path=PROJECT,**guard(undone))
    test.assertNotEqual(reopened["document_id"],baseline[0]["document_id"])
    returned = await ok(TOOL,**(args | guard(reopened)))
    test.assertEqual(returned["clearance"],clear)
    test.assertEqual((root/PROJECT).read_bytes(),saved)
    test.assertEqual({p.name for p in root.iterdir()},initial_entries | {PROJECT})


# This offset is exact near the drawing but below half an ulp after translation.
OFFSET_MM = 2**-35


def check_work_gap(test, tool, traces, gap_key, limit, error_code):
    with TemporaryDirectory() as folder:
        root, cmd = Path(folder).resolve(), Commands()

        def call(name_, **args):
            return cmd.call_local(name_, args, root)

        def edit(name_, **args):
            return call(name_, **guard(call("get_document")), **args)

        def state():
            doc = call("get_document")
            ctx = {"document_id": doc["document_id"]}
            return doc, call("get_selection", **ctx), call("cam_list", **ctx)

        for name in ("BODY", "MOUNTS", "MARKS"):
            edit("create_layer", name=name)
        outline, left, right = edit("create_capsule_mounting_plate", **BASE)["entity_ids"]
        ids = []
        for points in traces:
            if len(points) == 2:
                mark = edit("create_line", start_mm=points[0], end_mm=points[1], layer="MARKS")
            else:
                mark = edit("create_polyline", vertices_mm=points, closed=False, layer="MARKS")
            ids.append(mark["entity_id"])
        before = state()
        request = arguments(before[0], outline, [left, right], ids[0])
        if len(ids) > 1:
            request.pop("engraving_entity_id")
            request["engraving_entity_ids"] = ids
        request[gap_key] = limit + OFFSET_MM
        test.assertEqual(len(call(tool, **request)["stages"]), 2)
        request.update(work_origin_mm=[-900000, -900000],
                       stock_bounds_mm=[899995, 899990, 900080, 900025])
        # The translated geometry loses OFFSET_MM, leaving exactly limit.
        test.assertEqual(900000 + limit + OFFSET_MM, 900000 + limit)
        with test.assertRaises(WorkbenchError) as error:
            call(tool, **request)
        test.assertEqual(error.exception.code, error_code)
        test.assertIn("工件坐标", str(error.exception))
        test.assertIn(str(limit + OFFSET_MM), str(error.exception))
        test.assertEqual(state(), before)
        request[gap_key] = limit
        proof = call(tool, **request)["clearance"]
        test.assertTrue(proof["work_mounting_wall_check"]["fits"])
        test.assertEqual(state(), before)
        test.assertEqual(list(root.iterdir()), [])
        return proof


class CapsuleJobPreviewTests(unittest.TestCase):
    def test_work_origin_cannot_shrink_mark_to_hole_gap(self):
        proof = check_work_gap(self, TOOL, [[[30+OFFSET_MM, 5], [40, 5]]],
                               "minimum_mark_clearance_mm", 5, CLEARANCE)
        self.assertEqual(proof["hole_clearances"][0]["clearance_lower_bound_mm"], 5)

    def test_work_origin_checks_outer_wall_and_moved_hole(self):
        plate = mounting_plate([10,-5], 60, 20, 8, 5)
        opts = dict(mark_diameter_mm=2, work_origin_mm=[-900000, -900000],
                    minimum_wall_mm=5, minimum_mark_clearance_mm=5+OFFSET_MM)
        # With Ø2 and top at 15, the upper wall gap goes from 5+offset to 5.
        trace = Line((33, 9-OFFSET_MM), (43, 9-OFFSET_MM))
        with self.assertRaises(WorkbenchError) as outer:
            plaque_clearance(plate.outline, plate.holes, trace, **opts)
        self.assertEqual(outer.exception.code, CLEARANCE)
        # Move the Ø8 hole up just less than 1; its work-space wall becomes 5.
        holes = (Circle((20, 6-OFFSET_MM), 4), plate.holes[1])
        opts.update(minimum_wall_mm=5+OFFSET_MM, minimum_mark_clearance_mm=3)
        with self.assertRaises(WorkbenchError) as wall:
            plaque_clearance(plate.outline, holes, trace, **opts)
        self.assertEqual(wall.exception.code, "CAPSULE_WALL_INSUFFICIENT")

    def test_two_read_only_stages_through_strict_dispatch(self):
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
                asyncio.run(exercise_capsule_job_preview(self,request,root))
            self.assertEqual(marker.read_bytes(),b"desk")

    def test_end_cap_and_unresolvable_line(self):
        plate = mounting_plate([10,-5],60,20,8,5)
        # At the two cap ends a rectangular bbox test could pass. The
        # finite capsule axis rejects this left endpoint first at the wall.
        for trace,code,pattern in (
            (Line((11,13),(15,13)),CLEARANCE,"起点到外壁"),
            (Line((40,5),(40,5)),"INVALID_CAPSULE_MARK_LINE","长度太短"),
        ):
            with self.subTest(trace=trace),self.assertRaisesRegex(WorkbenchError,pattern) as error:
                plaque_clearance(plate.outline,plate.holes,trace,mark_diameter_mm=2,
                                 work_origin_mm=ORIGIN,minimum_wall_mm=5,minimum_mark_clearance_mm=1)
            self.assertEqual(error.exception.code,code)

    def test_requires_explicit_mm_settings_and_forbids_write_or_direction(self):
        async def exercise():
            server = make_server(Path("."))
            schema = next(row.input_schema for row in await server.list_tools() if row.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args = arguments({"document_id":"doc","revision":0},"outline",["one","two"],"mark")
            for key in ("work_origin_mm","stock_bounds_mm","minimum_wall_mm","minimum_mark_clearance_mm",
                        "engraving","profile","safety_z_mm"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await server.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"units":"inch"},{"output_path":"anything.json"},{"preview":False},
                        {"minimum_mark_clearance_mm":True},{"safety_z_mm":float("inf")},
                        {"engraving":MARK | {"stepover_mm":.25}},{"profile":PROFILE | {"direction":"clockwise"}},
                        {"profile":PROFILE | {"start_near_mm":[0,0]}},{"stock_bounds_mm":[0,1,2]}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
