"""Four-role R12 fixture and independent two-stage geometry oracles."""

import asyncio
from math import atan, degrees, hypot, inf, nextafter, sqrt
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
from test_rounded_board_preview import ORIGIN, PROFILE, STOCK, params, write_r12

TOOL = "preview_rounded_board_engrave_then_profile"
GAP = "ROUNDED_BOARD_MARK_CLEARANCE_INSUFFICIENT"
DXF = "board-141.dxf"
PROJECT = "board-141.cad.json"
MARK = ((30,30),(70,30))
HOLE = (50,36)
ENGRAVING = {"tool_diameter_mm":2,"depth_mm":0.5,"max_stepdown_mm":0.5}


def arguments(doc, ids, **overrides):
    out,a,b,mark = ids
    return params(doc, out, [a,b], engraving_entity_id=mark, minimum_mark_clearance_mm=3,
                  engraving=ENGRAVING) | overrides


def check_result(test, result, ids, expected_gate=3, *, hole=HOLE, origin=ORIGIN, stock=STOCK):
    out,a,b,mark = ids
    test.assertEqual((result["scope"],result["machine_acceptance"],result["units"]),
                     ("offline_rounded_board_engraving_preview_only","not_assessed","mm"))
    test.assertEqual((result["outline_entity_id"],result["hole_entity_ids"],result["engraving_entity_id"]),
                     (out,[a,b],mark))
    test.assertEqual(result["stage_order"], ["engraving_line","holes_and_outer_profile"])
    test.assertEqual(result["stage_order"], [stage["kind"] for stage in result["stages"]])
    proof = result["mark_clearance"]
    test.assertEqual(proof["minimum_mark_clearance_mm"],3)
    test.assertEqual(proof["drawing_coordinates"],proof["work_coordinates"])
    distances = proof["drawing_coordinates"]
    test.assertEqual(distances["outer_clearance_lower_bound_mm"],29)
    test.assertAlmostEqual(distances["holes"][0]["clearance_lower_bound_mm"], hypot(23,24)-3, places=8)
    test.assertEqual(distances["holes"][1]["clearance_lower_bound_mm"],expected_gate)
    test.assertEqual(result["mounting_wall_check"]["drawing_coordinates"]["holes"][0]["wall_lower_bound_mm"],3)
    a_stage,b_stage = [stage["preview"] for stage in result["stages"]]
    for preview, expected, mode, compensation in (
            (a_stage, ENGRAVING, "on_line","none"), (b_stage, PROFILE, "closed_profile","auto")):
        test.assertEqual(preview["parameters"], expected | dict(
            mode=mode, compensation=compensation, work_origin_mm=origin, stock_bounds_mm=stock, safety_z_mm=6))
    a_level, = a_stage["levels"]
    trace, = a_level["paths"]
    test.assertEqual((trace["entity_id"],a_level["z_mm"]),(mark,-0.5))
    test.assertEqual(trace["centerline"], {"type":"LINE", "start":[30-origin[0],30-origin[1]],
                                         "end":[70-origin[0],30-origin[1]]})
    test.assertEqual([p["kind"] for p in trace["motions"]],["approach","cut","retract"])
    test.assertEqual(trace["motions"][-1]["to_mm"],[70-origin[0],30-origin[1],6])
    test.assertEqual([layer["z_mm"] for layer in b_stage["levels"]],[-1,-2,-2.5])
    test.assertEqual(b_stage["levels"][0]["paths"][0]["motions"][0]["kind"],"approach")
    expected_joins = [(10,-1),(90,-1),(101,10),(101,50),(90,61),(10,61),(-1,50),(-1,10)]
    for level in b_stage["levels"]:
        l,r,edge = level["paths"]
        test.assertEqual([(p["entity_id"],p["side"]) for p in (l,r,edge)],
                         [(a,"inside"),(b,"inside"),(out,"outside")])
        for p,(x,y) in ((l,(7,6)),(r,hole)):
            test.assertEqual(p["centerline"],{"type":"CIRCLE","center":[x-origin[0],y-origin[1]],"radius":1})
        vertices = edge["centerline"]["vertices"]
        test.assertEqual(sorted((round(x+origin[0],9),round(y+origin[1],9)) for x,y,_ in vertices),
                         sorted(expected_joins))
        arcs = [(v,w) for v,w in zip(vertices,vertices[1:]+vertices[:1],strict=True) if v[2]]
        test.assertEqual(len(arcs),4)
        for v,w in arcs:
            test.assertAlmostEqual(abs(4*degrees(atan(v[2]))),90,places=9)
            test.assertAlmostEqual(hypot(v[0]-w[0],v[1]-w[1])/sqrt(2),11,places=9)
        for p in (l,r,edge):
            for m in p["motions"]:
                if m["kind"] == "travel":
                    test.assertEqual((m["from_mm"][2],m["to_mm"][2]),(6,6))


async def exercise_rounded_board_engraving(test, request, root):
    async def ok(method,**args):
        reply = await request(method,**args)
        test.assertTrue(reply["ok"],reply)
        return reply["result"]

    async def deny(code,args,*terms):
        reply = await request(TOOL,**args)
        test.assertFalse(reply["ok"],reply)
        test.assertNotIn("result",reply)
        test.assertEqual(reply["error"]["code"],code,reply)
        for term in terms:
            test.assertIn(term,reply["error"]["message"])

    async def state():
        doc = await ok("get_document")
        return doc, await ok("get_selection",document_id=doc["document_id"]), await ok(
            "cam_list",document_id=doc["document_id"])

    initial = {f.name for f in root.iterdir()}
    write_r12(root/DXF,right_hole=HOLE,mark=MARK)
    doc = await ok("get_document")
    imported = await ok("import_dxf",path=DXF,source_unit="mm",preserve_layer_state=True,**guard(doc))
    entities = (await ok("list_entities",**guard(imported)))["entities"]
    ids = tuple(next(e["id"] for e in entities if e["layer"] == n) for n in ("BODY","LEFT","RIGHT","MARK"))
    other = next(e["id"] for e in entities if e["layer"]=="NOTES")
    out,a,b,line = ids
    await ok("save_project_as",path=PROJECT,**guard(imported))
    before = await state()
    copies = [(root/n).read_bytes() for n in (DXF,PROJECT)]
    args = arguments(before[0],ids)
    result = await ok(TOOL,**args)
    check_result(test,result,ids)
    for expected_ids,stage in zip(([line],[out,a,b]),result["stages"],strict=True):
        preview = stage["preview"]
        test.assertEqual(preview,await ok("cam_preview",entity_ids=expected_ids,spec=preview["parameters"],
                                        **guard(before[0])))
    swap = await ok(TOOL,**(args | {"hole_entity_ids":[b,a]}))
    test.assertEqual(swap["hole_entity_ids"],[b,a])
    test.assertEqual(swap["mark_clearance"]["work_coordinates"]["holes"],
                     result["mark_clearance"]["work_coordinates"]["holes"][::-1])
    test.assertEqual(await state(),before)

    await deny("OUT_OF_BOUNDS",args | {"stock_bounds_mm":[nextafter(-11,inf),-6,91,56]})
    await deny("OFFSET_COLLAPSE",args | {"profile":PROFILE | {"tool_diameter_mm":4},
                                        "stock_bounds_mm":[-12,-7,92,57]})
    await deny("INVALID_ARGUMENT",args | {"engraving_entity_id":a})
    await deny(GAP,args | {"engraving_entity_id":other},"外壁")
    await deny("INVALID_ARGUMENT",args | {"engraving":ENGRAVING | {"depth_mm":2.5}})
    await ok("move_entities",entity_ids=[b],delta_mm=[0,-0.25],**guard(before[0]))
    moved = await state()
    await deny("STALE_DOCUMENT",args)
    await deny(GAP,args | guard(moved[0]),"刻线到第 2 孔","2.75")
    test.assertEqual(await state(),moved)
    await ok("undo",**guard(moved[0]))
    await ok("update_layer",name="MARK",off=True,**guard((await state())[0]))
    hidden = await state()
    await deny("ROUNDED_BOARD_HIDDEN",args | guard(hidden[0]),"刻线")
    test.assertEqual(await state(),hidden)
    visible = await ok("undo",**guard(hidden[0]))
    fresh = await ok("open_project",path=PROJECT,**guard(visible))
    check_result(test,await ok(TOOL,**(args | guard(fresh))),ids)
    test.assertEqual([(root/n).read_bytes() for n in (DXF,PROJECT)],copies)
    test.assertEqual({f.name for f in root.iterdir()},initial | {DXF,PROJECT})


class RoundedBoardEngraveTests(unittest.TestCase):
    def test_true_board_two_independent_stages_through_strict_mcp(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd, server = Commands(), make_server(root)

            def local(workspace,tool,args):
                try:
                    return {"ok":True,"result":cmd.call_local(tool,args,workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(method,**args):
                return (await server.call_tool(method,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_rounded_board_engraving(self,request,root))

    def test_finite_segment_and_far_origin_compare_exact_margin(self):
        shift = 2**19
        cases = [
            (HOLE,ORIGIN,3,None), ((50,36.25),ORIGIN,3.25,None), ((50,35.75),ORIGIN,None,GAP),
            ((77,30),ORIGIN,4,None),  # a hole past the end is not on the finite mark
            (HOLE,[-shift,5],3,None), ((50,36.25),[-shift,5],3.25,None),
            ((50,35.75),[-shift,5],None,GAP), ((50,nextafter(36,-inf)),[0,0],None,GAP),
        ]
        for hole,origin,margin,error in cases:
            with self.subTest(hole=hole,origin=origin), TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                write_r12(root/DXF,right_hole=hole,mark=MARK)
                cmd = Commands()
                doc = cmd.import_dxf(root/DXF,source_unit="mm",**cmd.guard())
                roles = {e.layer:e.id for e in cmd.document.drawing.entities}
                ids = tuple(roles[k] for k in ("BODY","LEFT","RIGHT","MARK"))
                x,y = origin
                stock = [-1-x,-1-y,101-x,61-y]
                args = arguments(doc,ids,work_origin_mm=origin,stock_bounds_mm=stock)
                before = cmd.document.drawing,cmd.get_document(),list(root.iterdir())
                if error:
                    with self.assertRaisesRegex(WorkbenchError,"刻线到第 2 孔") as caught:
                        cmd.preview_rounded_board_engrave_then_profile(**args)
                    self.assertEqual(caught.exception.code,error)
                else:
                    check_result(self,cmd.preview_rounded_board_engrave_then_profile(**args),ids,margin,
                                 hole=hole,origin=origin,stock=stock)
                self.assertEqual((cmd.document.drawing,cmd.get_document(),list(root.iterdir())),before)

    def test_bounding_box_is_not_a_rounded_corner_and_endpoints_cannot_lose_bits(self):
        cases = [
            (((4,56),(12,56)),[0,0],GAP,"top_left_corner"),
            (((6,54),(12,54)),[0,0],None,"top_left_corner"),
            (((nextafter(30,inf),30),(70,30)),[-(2**19),5],"DEGENERATE_GEOMETRY","刻线"),
        ]
        for ends,origin,error,term in cases:
            with self.subTest(ends=ends), TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                write_r12(root/DXF,right_hole=HOLE,mark=ends)
                cmd = Commands()
                doc = cmd.import_dxf(root/DXF,source_unit="mm",**cmd.guard())
                roles = {e.layer:e.id for e in cmd.document.drawing.entities}
                ids = tuple(roles[k] for k in ("BODY","LEFT","RIGHT","MARK"))
                x,y = origin
                args = arguments(doc,ids,work_origin_mm=origin,stock_bounds_mm=[-1-x,-1-y,101-x,61-y])
                if error:
                    with self.assertRaisesRegex(WorkbenchError,term) as caught:
                        cmd.preview_rounded_board_engrave_then_profile(**args)
                    self.assertEqual(caught.exception.code,error)
                else:
                    result = cmd.preview_rounded_board_engrave_then_profile(**args)
                    endpoint = result["mark_clearance"]["drawing_coordinates"]["endpoint_walls"][0]
                    self.assertEqual(endpoint["nearest_region"],term)
                    self.assertAlmostEqual(endpoint["clearance_lower_bound_mm"],9-sqrt(32),places=8)

    def test_non_line_and_zero_length_cannot_be_used_as_mark(self):
        from engraving.geometry import Circle, Line
        from engraving.rounded_board_preview import mark_clearance

        for invalid in (Circle((30,30),2),Line((30,30),(30,30))):
            with self.subTest(invalid=invalid), self.assertRaises(WorkbenchError) as caught:
                mark_clearance(None, (), invalid, minimum_mark_clearance_mm=3, spec=ENGRAVING)
            self.assertEqual(caught.exception.code,"ROUNDED_BOARD_MARK_LINE_REQUIRED")

    def test_strict_mcp_only_accepts_literal_four_role_request(self):
        async def attempt():
            server = make_server(Path("."))
            args = arguments(Commands().get_document(),("out","a","b","mark"))
            for bad in (
                args | {"expected_revision":True}, args | {"hole_entity_ids":["a"]},
                args | {"minimum_mark_clearance_mm":0}, args | {"work_origin_mm":[0]},
                args | {"profile":PROFILE | {"mode":"drill_points"}},
                args | {"engraving":ENGRAVING | {"coordinates":[[0,0],[1,1]]}},
                args | {"machine_format":"NC"}, args | {"apply":True},
                {k:v for k,v in args.items() if k!="engraving_entity_id"},
            ):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await server.call_tool(TOOL,bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(attempt())
            wire.assert_not_called()
