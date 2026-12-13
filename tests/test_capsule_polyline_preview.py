"""Continuous V-mark verification with preserved corners and no new file or operation."""

import asyncio
from math import dist, fsum
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.capsule_polyline_preview import _open_segments
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import make_polyline
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_job_preview import OFFSET_MM, check_work_gap, arguments
from test_capsule_mounting_plate import BASE, SPEC
from test_capsule_outline import assert_geometry


TOOL = "preview_capsule_plate_polyline_then_profile"
SHAPE = "UNSUPPORTED_CAPSULE_MARK_POLYLINE"
TOPOLOGY = "CAPSULE_MARK_POLYLINE_NOT_SIMPLE"
PROJECT = "continuous-plaque-mark.cad.json"
V = [[31,3],[40,8],[49,3]]
XY = [[21,8],[30,13],[39,8]]


async def exercise_capsule_polyline_preview(test, request, root):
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

    initial = {p.name for p in root.iterdir()}
    for name in ("BODY","MOUNTS","MARK","AUX"):
        await ok("create_layer",name=name,**guard(await ok("get_document")))
    plate = await ok("create_capsule_mounting_plate",**BASE,**guard(await ok("get_document")))
    ids = plate["entity_ids"]
    outline,left,right = ids

    async def poly(vertices, closed=False, layer="MARK"):
        result = await ok("create_polyline",vertices_mm=vertices,closed=closed,layer=layer,
                          **guard(await ok("get_document")))
        return result["entity_id"]

    mark = await poly(V,layer="AUX")
    revers = await poly(V[::-1])
    six = await poly([[31,3],[34,7],[37,3],[40,7],[43,3],[46,7],[49,3]])
    close_to_hole = await poly([[29.5,3],*V[1:]])
    crossing = await poly([[31,3],[49,7],[31,7],[49,3]])
    back = await poly([[31,3],[42,3],[37,3]])
    bulge = await poly([[31,3,.25],*V[1:]])
    closed = await poly(V,closed=True)
    decoy = await poly([[31,3],[49,3]])
    guide = (await ok("create_line",start_mm=[-30,-20],end_mm=[-25,-20],
                      **guard(await ok("get_document"))))["entity_id"]
    fields = dict(**guard(await ok("get_document")),entity_ids=ids,spec=SPEC)
    old = await ok("cam_preview",**fields)
    await ok("cam_commit",**fields,request_id="keep-original-profile",plan_hash=old["plan_hash"])

    await ok("update_layer",name="AUX",off=True,**guard(await ok("get_document")))
    hidden = await state()
    await reject("CAPSULE_JOB_ENTITY_HIDDEN",arguments(hidden[0],outline,[left,right],mark),"刻纹")
    test.assertEqual(await state(),hidden)
    await ok("update_layer",name="AUX",off=False,**guard(hidden[0]))
    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    raw = (root/PROJECT).read_bytes()
    baseline = await state()
    test.assertEqual([e["id"] for e in baseline[1]["entities"]],[guide])
    test.assertEqual(len(baseline[2]["operations"]),1)
    args = arguments(baseline[0],outline,[left,right],mark)
    result = await ok(TOOL,**args)
    test.assertEqual((result["scope"],result["machine_acceptance"],result["units"]),
                     ("offline_polyline_plaque_preview_only","not_assessed","mm"))
    test.assertEqual(result["stage_order"],["engraving_polyline","holes_and_outer_profile"])
    proof = result["clearance"]
    test.assertEqual(proof["drawing_vertices_mm"],V)
    test.assertEqual(proof["work_vertices_mm"],XY)
    test.assertEqual([s["segment_index"] for s in proof["segments"]],[1,2])
    test.assertEqual([s["outer_clearance_lower_bound_mm"] for s in proof["segments"]],[6,6])
    for seg in proof["segments"]:
        test.assertEqual([h["entity_id"] for h in seg["hole_clearances"]],[left,right])
        test.assertTrue(all(h["clearance_lower_bound_mm"] >= 5 for h in seg["hole_clearances"]))
    first,second = [s["preview"] for s in result["stages"]]
    test.assertEqual(first["parameters"]["work_origin_mm"],second["parameters"]["work_origin_mm"])
    test.assertEqual([level["z_mm"] for level in first["levels"]],[-.5])
    path, = first["levels"][0]["paths"]
    test.assertEqual(path["centerline"],{"type":"POLYLINE","closed":False,"vertices":[[*v,0] for v in XY]})
    test.assertEqual([m["kind"] for m in path["motions"]],["approach","cut","retract"])
    report = await ok("cam_audit",entity_ids=[mark],spec=first["parameters"],plan_hash=first["plan_hash"],
                      level_index=0,path_index=0,**guard(baseline[0]))
    test.assertEqual([row["motion"] for row in report["rows"]],["approach","cut","cut","retract"])
    cuts = report["rows"][1:3]
    test.assertEqual([r["end_mm"] for r in cuts],[[30,13,-.5],[39,8,-.5]])
    test.assertEqual(cuts[0]["end_mm"],cuts[1]["start_mm"])
    test.assertAlmostEqual(report["cut_length_mm"],fsum(dist(a,b) for a,b in zip(XY[:-1],XY[1:],strict=True)))
    test.assertEqual([level["z_mm"] for level in second["levels"]],[-1,-2,-2.5])
    for level in second["levels"]:
        test.assertEqual([p["entity_id"] for p in level["paths"]],[left,right,outline])
        assert_geometry(test,level["paths"][-1]["centerline"]["vertices"],((50,10),(10,10)),12)
    rev = await ok(TOOL,**(args | {"engraving_entity_id":revers}))
    test.assertEqual(rev["clearance"]["drawing_vertices_mm"],V[::-1])
    test.assertEqual(rev["stages"][0]["preview"]["levels"][0]["paths"][0]["centerline"]["vertices"],
                     [[*p,0] for p in XY[::-1]])
    six_result = await ok(TOOL,**(args | {"engraving_entity_id":six}))
    test.assertEqual(len(six_result["clearance"]["segments"]),6)

    await reject("CAPSULE_MARK_CLEARANCE_INSUFFICIENT",args | {"engraving_entity_id":close_to_hole},
                 "第 1 段","第 1 孔")
    await reject(TOPOLOGY,args | {"engraving_entity_id":crossing},"第 1、3 段","相交")
    await reject(TOPOLOGY,args | {"engraving_entity_id":back},"第 1、2 段","回折")
    for unsupported in (bulge,closed,decoy,guide):
        await reject(SHAPE,args | {"engraving_entity_id":unsupported})
    await reject("INVALID_ARGUMENT",args | {"engraving_entity_id":left})
    await reject("STALE_DOCUMENT",args | {"expected_revision":baseline[0]["revision"]-1})
    await reject("OUT_OF_BOUNDS",args | {"stock_bounds_mm":[0,0,60,20]})
    test.assertEqual(await state(),baseline)
    test.assertEqual((root/PROJECT).read_bytes(),raw)
    test.assertEqual({p.name for p in root.iterdir()},initial | {PROJECT})

    reopened = await ok("open_project",path=PROJECT,**guard(baseline[0]))
    test.assertNotEqual(reopened["document_id"],baseline[0]["document_id"])
    test.assertEqual((await ok(TOOL,**(args | guard(reopened))))["clearance"],proof)
    test.assertEqual((root/PROJECT).read_bytes(),raw)


class CapsulePolylinePreviewTests(unittest.TestCase):
    def test_last_segment_hole_gap_must_survive_work_translation(self):
        points = [[43, 6], [40, 5], [30+OFFSET_MM, 5]]
        proof = check_work_gap(self, TOOL, [points], "minimum_mark_clearance_mm", 5,
                               "CAPSULE_MARK_CLEARANCE_INSUFFICIENT")
        last = proof["segments"][-1]
        self.assertEqual(last["hole_clearances"][0]["clearance_lower_bound_mm"], 5)

    def test_continuous_fold_retains_original_vertex_and_path_on_reopen(self):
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
                asyncio.run(exercise_capsule_polyline_preview(self,request,root))
            self.assertEqual(marker.read_bytes(),b"desk")

    def test_contact_reversal_and_refusal_of_unresolved_or_overlong_chain(self):
        for points,code in (
            ([(0,0),(2,0),(2,0),(3,0)],SHAPE),
            ([(0,0),(3,0),(2,0)],TOPOLOGY),
            ([(0,0),(2,0),(2,2),(1,0)],TOPOLOGY),
            ([(i,0) for i in range(8)],SHAPE),
        ):
            with self.subTest(points=points),self.assertRaises(WorkbenchError) as e:
                _open_segments(make_polyline(points,False),(0,0))
            self.assertEqual(e.exception.code,code)
        points = [(0,0),(2,0),(4,0)]
        self.assertEqual(_open_segments(make_polyline(points,False),(0,0))[0],points)

    def test_requires_explicit_settings_and_forbids_side_effects(self):
        async def exercise():
            server = make_server(Path("."))
            schema = next(row.input_schema for row in await server.list_tools() if row.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args = arguments({"document_id":"doc","revision":0},"body",["a","b"],"v")
            for key in ("engraving_entity_id","expected_revision","work_origin_mm","stock_bounds_mm",
                        "minimum_wall_mm","minimum_mark_clearance_mm","engraving","profile"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await server.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"output_path":"file.json"},{"commit":True},{"units":"inch"},
                        {"engraving_entity_id":True},{"engraving":args["engraving"] | {"direction":"clockwise"}}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
