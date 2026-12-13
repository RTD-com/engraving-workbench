"""Checks every independent mark and mark pair before returning either stage."""

import asyncio
from fractions import Fraction
from math import inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.capsule_multiline_preview import _segment_square
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_job_preview import OFFSET_MM, check_work_gap, arguments as single_args, TOOL as SINGLE
from test_capsule_mounting_plate import BASE, SPEC
from test_capsule_outline import assert_geometry


TOOL = "preview_capsule_plate_multiline_then_profile"
PAIR_ERROR = "CAPSULE_MARK_PAIR_CLEARANCE_INSUFFICIENT"
PROJECT = "multiline-plaque.cad.json"


def arguments(doc, outline, holes, marks):
    result = single_args(doc,outline,holes,"")
    result.pop("engraving_entity_id")
    return result | dict(engraving_entity_ids=marks,minimum_between_marks_mm=2)


async def exercise_capsule_multiline_preview(test, request, root):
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

    before_files = {p.name for p in root.iterdir()}
    for name in ("BODY","MOUNTS","MARKS","AUX"):
        await ok("create_layer",name=name,**guard(await ok("get_document")))
    plate = await ok("create_capsule_mounting_plate",**BASE,**guard(await ok("get_document")))
    ids = plate["entity_ids"]
    outline,first_hole,second_hole = ids

    async def line(a,b,layer="MARKS"):
        return (await ok("create_line",start_mm=a,end_mm=b,layer=layer,
                         **guard(await ok("get_document"))))["entity_id"]

    a = await line([31,3],[49,3])
    b = await line([31,7],[49,7],"AUX")
    c = await line([31,1],[49,1])
    d = await line([31,9],[49,9])
    crossing1 = await line([31,3],[49,7])
    crossing2 = await line([31,7],[49,3])
    wall_fail = await line([35,11],[45,11])
    nonline = (await ok("create_circle",center_mm=[40,5],radius_mm=1,layer="MARKS",
                        **guard(await ok("get_document"))))["entity_id"]
    guide = await line([-30,-20],[-25,-20])
    cam_args = dict(**guard(await ok("get_document")),entity_ids=ids,spec=SPEC)
    already = await ok("cam_preview",**cam_args)
    await ok("cam_commit",**cam_args,request_id="keep-this-existing",plan_hash=already["plan_hash"])

    def multi(doc, marks):
        return arguments(doc,outline,[first_hole,second_hole],marks)

    await ok("update_layer",name="AUX",off=True,**guard(await ok("get_document")))
    hidden = await state()
    await reject("CAPSULE_JOB_ENTITY_HIDDEN",multi(hidden[0],[a,b]),"刻线 2")
    test.assertEqual(await state(),hidden)
    await ok("update_layer",name="AUX",off=False,**guard(hidden[0]))
    await ok("save_project_as",path=PROJECT,**guard(await ok("get_document")))
    saved = (root/PROJECT).read_bytes()
    baseline = await state()
    test.assertEqual([row["id"] for row in baseline[1]["entities"]],[guide])
    test.assertEqual(len(baseline[2]["operations"]),1)

    args = multi(baseline[0],[a,b])
    result = await ok(TOOL,**args)
    test.assertEqual((result["scope"],result["units"],result["machine_acceptance"]),
                     ("offline_multiline_plaque_preview_only","mm","not_assessed"))
    test.assertEqual(result["stage_order"],["engraving_lines","holes_and_outer_profile"])
    proof = result["clearance"]
    test.assertEqual(proof["pairs"],[{"entity_ids":[a,b],"clearance_lower_bound_mm":2}])
    test.assertEqual([r["entity_id"] for r in proof["marks"]],[a,b])
    for mark, row in zip((a,b),proof["marks"],strict=True):
        one = await ok(SINGLE,**single_args(baseline[0],outline,[first_hole,second_hole],mark))
        test.assertEqual(row["outer_clearance_lower_bound_mm"],7)
        test.assertEqual(row["outer_clearance_lower_bound_mm"],one["clearance"]["outer_clearance_lower_bound_mm"])
        test.assertEqual(row["hole_clearances"],one["clearance"]["hole_clearances"])
        test.assertEqual(result["stages"][1]["preview"],one["stages"][1]["preview"])
    mark, profile = [row["preview"] for row in result["stages"]]
    test.assertEqual(mark["parameters"]["work_origin_mm"],profile["parameters"]["work_origin_mm"])
    test.assertEqual(mark["parameters"]["stock_bounds_mm"],profile["parameters"]["stock_bounds_mm"])
    test.assertEqual([row["z_mm"] for row in mark["levels"]],[-.5])
    test.assertEqual([p["entity_id"] for p in mark["levels"][0]["paths"]],[a,b])
    test.assertEqual([p["centerline"] for p in mark["levels"][0]["paths"]],
                     [{"type":"LINE","start":[21,8],"end":[39,8]},{"type":"LINE","start":[21,12],"end":[39,12]}])
    test.assertEqual([row["z_mm"] for row in profile["levels"]],[-1,-2,-2.5])
    for level in profile["levels"]:
        test.assertEqual([p["entity_id"] for p in level["paths"]],[first_hole,second_hole,outline])
        assert_geometry(test,level["paths"][-1]["centerline"]["vertices"],((50,10),(10,10)),12)
    swapped = await ok(TOOL,**multi(baseline[0],[b,a]))
    test.assertEqual([p["entity_id"] for p in swapped["stages"][0]["preview"]["levels"][0]["paths"]],[b,a])
    test.assertEqual(swapped["clearance"]["pairs"][0]["entity_ids"],[b,a])

    for these in ([c,a,b],[d,b,c,a]):
        multi_args = multi(baseline[0],these)
        four = await ok(TOOL,**(multi_args | {"minimum_between_marks_mm":1,
                       "engraving":args["engraving"] | {"tool_diameter_mm":1}}))
        pairs = four["clearance"]["pairs"]
        test.assertEqual(len(pairs),len(these)*(len(these)-1)//2)
        test.assertEqual(min(pair["clearance_lower_bound_mm"] for pair in pairs),1)
        test.assertEqual([p["entity_id"] for p in four["stages"][0]["preview"]["levels"][0]["paths"]],these)

    await reject(PAIR_ERROR,multi(baseline[0],[crossing1,crossing2]),"刻线 1 和刻线 2","相交")
    await reject(PAIR_ERROR,args | {"minimum_between_marks_mm":nextafter(2,inf)},"刻线 1 和刻线 2")
    await reject("CAPSULE_MARK_CLEARANCE_INSUFFICIENT",multi(baseline[0],[a,wall_fail]),"刻线 2","外壁")
    await reject("INVALID_CAPSULE_MARK_LINE",multi(baseline[0],[a,nonline]),"刻线 2")
    # The plate ID case is checked as a duplicate before any shape proof.
    await reject("INVALID_ARGUMENT",multi(baseline[0],[a,a]))
    await reject("INVALID_ARGUMENT",multi(baseline[0],[first_hole,a]))
    await reject("STALE_DOCUMENT",args | {"expected_revision":baseline[0]["revision"]-1})
    await reject("OUT_OF_BOUNDS",args | {"stock_bounds_mm":[0,0,60,20]})
    test.assertEqual(await state(),baseline)
    test.assertEqual({p.name for p in root.iterdir()},before_files | {PROJECT})

    moved = await ok("move_entities",entity_ids=[b],delta_mm=[0,-.25],**guard(baseline[0]))
    snap = await state()
    await ok(SINGLE,**single_args(snap[0],outline,[first_hole,second_hole],b))
    await reject(PAIR_ERROR,args | guard(moved),"刻线 1 和刻线 2","1.75 mm")
    test.assertEqual(await state(),snap)
    undone = await ok("undo",**guard(snap[0]))
    reloaded = await ok("open_project",path=PROJECT,**guard(undone))
    test.assertNotEqual(reloaded["document_id"],baseline[0]["document_id"])
    test.assertEqual((await ok(TOOL,**(args | guard(reloaded))))["clearance"],proof)
    test.assertEqual((root/PROJECT).read_bytes(),saved)
    test.assertEqual({p.name for p in root.iterdir()},before_files | {PROJECT})


class CapsuleMultilinePreviewTests(unittest.TestCase):
    def test_pair_gap_must_survive_work_translation(self):
        traces = [[[32, 3], [43, 3]], [[32, 7+OFFSET_MM], [43, 7+OFFSET_MM]]]
        proof = check_work_gap(self, TOOL, traces, "minimum_between_marks_mm", 2, PAIR_ERROR)
        self.assertEqual(proof["pairs"][0]["clearance_lower_bound_mm"], 2)

    def test_ordered_multi_line_pair_proofs_and_immutable_project(self):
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
                asyncio.run(exercise_capsule_multiline_preview(self,request,root))
            self.assertEqual(marker.read_bytes(),b"desk")

    def test_exact_finite_projection_crossing_collinear_and_contact(self):
        origin = (0,0)
        for a,b,c,d,want in (
            (origin,(8,0),(2,3),(5,6),9),
            (origin,(8,0),(10,3),(12,3),13),
            (origin,(8,0),(4,-5),(4,5),0),
            (origin,(8,0),(8,0),(8,6),0),
            (origin,(8,0),(4,0),(12,0),0),
            (origin,(8,0),(10,0),(12,0),4),
            (origin,(8,0),(2,2),(6,2),4),
        ):
            points = tuple(tuple(Fraction(v) for v in p) for p in (a,b,c,d))
            with self.subTest(points=points):
                self.assertEqual(_segment_square(*points),want)
                self.assertEqual(_segment_square(*reversed(points)),want)

    def test_requires_ordered_marks_and_clearance_and_forbids_actions(self):
        async def exercise():
            server = make_server(Path("."))
            schema = next(v.input_schema for v in await server.list_tools() if v.name==TOOL)
            self.assertFalse(schema["additionalProperties"])
            args = arguments({"document_id":"doc","revision":0},"body",["L","R"],["line1","line2"])
            for key in ("engraving_entity_ids","minimum_between_marks_mm","minimum_mark_clearance_mm",
                        "work_origin_mm","expected_revision"):
                self.assertIn(key,schema["required"])
                with self.assertRaises(ToolError):
                    await server.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"engraving_entity_ids":["only_one"]},{"engraving_entity_ids":list("abcde")},
                        {"minimum_between_marks_mm":True},{"minimum_between_marks_mm":0},
                        {"units":"inch"},{"output_path":"plaque.json"},{"commit":True},
                        {"profile":args["profile"] | {"start_near_mm":[0,0]}}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
