"""A true half-arc and a separate horizontal stroke on one synthetic plaque."""

import asyncio
from fractions import Fraction
from math import nextafter, pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.capsule_line_arc_preview import _pair_gap
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Arc, Line, translate
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_job_preview import arguments as line_arguments
from test_capsule_mounting_plate import BASE, SPEC


TOOL = "preview_capsule_plate_line_arc_then_profile"
SHAPE = "UNSUPPORTED_CAPSULE_LINE_ARC_PAIR"
GAP = "CAPSULE_LINE_ARC_CLEARANCE_INSUFFICIENT"
PROJECT = "line-and-semicircle.cad.json"


def arguments(doc, outline, holes, line, arc):
    args = line_arguments(doc, outline, holes, line)
    del args["engraving_entity_id"]
    return args | {"line_entity_id":line, "arc_entity_id":arc, "minimum_mark_clearance_mm":4,
                   "minimum_between_marks_mm":1}


async def exercise_capsule_line_arc_preview(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, args, *labels):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertNotIn("result", reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        for label in labels:
            test.assertIn(label, reply["error"]["message"])

    async def ctx():
        return guard(await ok("get_document"))

    async def state():
        doc = await ok("get_document")
        key = {"document_id": doc["document_id"]}
        return doc, await ok("get_selection", **key), await ok("cam_list", **key)

    before = {p.name for p in root.iterdir()}
    for name in ("BODY", "MOUNTS", "MARK", "AUX"):
        await ok("create_layer", name=name, **(await ctx()))
    outline, left, right = (await ok("create_capsule_mounting_plate", **BASE, **(await ctx())))["entity_ids"]
    arc = (await ok("create_arc", start_mm=[44,3], through_mm=[40,7], end_mm=[36,3],
                    layer="MARK", **(await ctx())))["entity_id"]

    async def line(a, b, layer="MARK"):
        return (await ok("create_line", start_mm=a, end_mm=b, layer=layer, **(await ctx())))["entity_id"]

    above = await line([34,10],[46,10],"AUX")
    reverse = await line([46,10],[34,10])
    below = await line([34,0],[46,0])
    too_near = await line([34,9.75],[46,9.75])
    touch = await line([34,7],[46,7])
    edge = await line([34,10.5],[46,10.5])
    short = await line([37,10],[46,10])
    slant = await line([34,10],[46,10.125])
    keep = await line([-30,-25],[-28,-22])
    fields = dict(**(await ctx()), entity_ids=[outline,left,right], spec=SPEC)
    old = await ok("cam_preview", **fields)
    await ok("cam_commit", **fields, request_id="keep-profile", plan_hash=old["plan_hash"])
    await ok("update_layer", name="AUX", off=True, **(await ctx()))
    hidden = await state()
    await reject("CAPSULE_JOB_ENTITY_HIDDEN", arguments(hidden[0],outline,[left,right],above,arc), "直刻线")
    test.assertEqual(await state(), hidden)
    await ok("update_layer", name="AUX", off=False, **(await ctx()))
    await ok("save_project_as", path=PROJECT, **(await ctx()))
    raw = (root/PROJECT).read_bytes()
    baseline = await state()
    test.assertEqual([e["id"] for e in baseline[1]["entities"]], [keep])
    test.assertEqual(len(baseline[2]["operations"]), 1)

    args = arguments(baseline[0],outline,[left,right],above,arc)
    result = await ok(TOOL, **args)
    test.assertEqual(result["scope"], "offline_line_arc_plaque_preview_only")
    test.assertEqual(result["machine_acceptance"], "not_assessed")
    test.assertEqual(result["stage_order"], ["engraving_line_and_semicircle","holes_and_outer_profile"])
    proof = result["clearance"]
    pair = proof["between_marks"]
    test.assertEqual(pair["entity_ids"], [above,arc])
    test.assertEqual(pair["clearance_lower_bound_mm"], 1)
    for space in ("drawing","work"):
        test.assertEqual(pair[space], {"nearest_arc_region":"arc_extreme","clearance_lower_bound_mm":1})
    test.assertEqual(proof["line"]["outer_clearance_lower_bound_mm"], 4)
    test.assertEqual(proof["semicircle"]["outer_clearance_lower_bound_mm"], 7)
    for key in ("line","semicircle"):
        test.assertEqual([x["entity_id"] for x in proof[key]["hole_clearances"]],[left,right])
    first, second = [s["preview"] for s in result["stages"]]
    test.assertEqual(first["parameters"]["work_origin_mm"], second["parameters"]["work_origin_mm"])
    test.assertEqual([level["z_mm"] for level in first["levels"]], [-.5])
    paths = first["levels"][0]["paths"]
    test.assertEqual([(p["entity_id"],p["centerline"]["type"]) for p in paths], [(above,"LINE"),(arc,"ARC")])

    reports = [await ok("cam_audit", entity_ids=[above,arc], spec=first["parameters"],
                        plan_hash=first["plan_hash"], level_index=0, path_index=i, **guard(baseline[0]))
               for i in (0,1)]
    line_rows, arc_rows = (r["rows"] for r in reports)
    test.assertEqual([r["motion"] for r in line_rows], ["approach","cut","retract"])
    test.assertEqual([r["motion"] for r in arc_rows], ["travel","approach","cut","retract"])
    test.assertEqual(line_rows[1]["start_mm"],[24,15,-.5])
    test.assertEqual(line_rows[1]["end_mm"],[36,15,-.5])
    test.assertEqual(arc_rows[0]["start_mm"],[36,15,5])
    test.assertEqual(arc_rows[0]["end_mm"],[34,8,5])
    test.assertEqual(arc_rows[2]["geometry"],"arc")
    test.assertEqual(arc_rows[2]["center_mm"],[30,8,-.5])
    test.assertEqual(arc_rows[2]["sweep_deg"],180)
    test.assertAlmostEqual(reports[1]["cut_length_mm"],4*pi)
    test.assertEqual([level["z_mm"] for level in second["levels"]],[-1,-2,-2.5])
    for level in second["levels"]:
        test.assertEqual([p["entity_id"] for p in level["paths"]],[left,right,outline])

    other = await ok(TOOL, **(args | {"line_entity_id":below}))
    test.assertEqual(other["clearance"]["between_marks"]["drawing"],
                     {"nearest_arc_region":"chord_endpoints","clearance_lower_bound_mm":1})
    flipped = await ok(TOOL, **(args | {"line_entity_id":reverse}))
    f = flipped["stages"][0]["preview"]
    rev_audit = await ok("cam_audit", entity_ids=[reverse,arc], spec=f["parameters"],plan_hash=f["plan_hash"],
                         level_index=0,path_index=0,**guard(baseline[0]))
    test.assertEqual(rev_audit["rows"][1]["start_mm"], [36,15,-.5])
    test.assertEqual(rev_audit["rows"][1]["end_mm"], [24,15,-.5])
    await reject(GAP,args | {"line_entity_id":too_near},"弧顶","0.75 mm")
    await reject(GAP,args | {"line_entity_id":touch},"相交或接触")
    await reject("CAPSULE_MARK_CLEARANCE_INSUFFICIENT",args | {"line_entity_id":edge},"外壁","3.5 mm")
    await reject(SHAPE,args | {"line_entity_id":short},"完整覆盖")
    await reject(SHAPE,args | {"line_entity_id":slant},"须水平")
    await reject("INVALID_ARGUMENT",args | {"arc_entity_id":above},"各不相同")
    await reject("UNSUPPORTED_CAPSULE_MARK_SEMICIRCLE",args | {"arc_entity_id":below})
    await reject("STALE_DOCUMENT",args | {"expected_revision":baseline[0]["revision"]-1})
    await reject("OUT_OF_BOUNDS",args | {"stock_bounds_mm":[0,0,60,20]})
    test.assertEqual(await state(),baseline)
    test.assertEqual((root/PROJECT).read_bytes(),raw)
    test.assertEqual({p.name for p in root.iterdir()},before | {PROJECT})
    reopened = await ok("open_project", path=PROJECT, **guard(baseline[0]))
    test.assertEqual((await ok(TOOL, **(args | guard(reopened))))["clearance"],proof)
    test.assertEqual((root/PROJECT).read_bytes(),raw)


class CapsuleLineArcPreviewTests(unittest.TestCase):
    def test_line_and_true_arc_through_read_only_tool(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            marker = root/".engraving.lock"
            marker.write_bytes(b"existing")
            commands, server = Commands(), make_server(root)

            def local(workspace, tool, args):
                try:
                    return {"ok":True,"result":commands.call_local(tool,args,workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code,str(error))

            async def request(tool_name, **args):
                return (await server.call_tool(tool_name,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool",side_effect=local):
                asyncio.run(exercise_capsule_line_arc_preview(self,request,root))
            self.assertEqual(marker.read_bytes(),b"existing")

    def test_sub_float_boundary_and_lower_semicircle(self):
        upper = Arc((40,3),4,0,180)
        lower = Arc((40,7),4,180,360)
        diameter, threshold = Fraction(2),Fraction(1)
        exact = Line((36,10),(44,10))
        rounded_y = nextafter(10.0,0)
        just_below = Line((36,rounded_y),(44,rounded_y))
        offset = (0,500000)
        self.assertEqual(_pair_gap(exact,upper,diameter,threshold,"")["clearance_lower_bound_mm"],1)
        self.assertEqual(_pair_gap(translate(just_below,offset),translate(upper,offset),
                                   diameter,threshold,"")["clearance_lower_bound_mm"],1)
        with self.assertRaises(WorkbenchError) as error:
            _pair_gap(just_below,upper,diameter,threshold,"")
        self.assertEqual(error.exception.code,GAP)
        self.assertIn("小于要求的 1 mm", str(error.exception))
        reported = str(error.exception).split("下界 ")[1].split(" mm")[0]
        self.assertLessEqual(Fraction(reported), Fraction(rounded_y) - 9)
        self.assertGreater(Fraction(reported), Fraction("0.99999999"))
        self.assertEqual(_pair_gap(exact,lower,diameter,threshold,"")["nearest_arc_region"],"chord_endpoints")
        self.assertEqual(_pair_gap(Line((36,0),(44,0)),lower,diameter,threshold,"")["nearest_arc_region"],"arc_extreme")

    def test_strict_schema_and_no_side_effect_parameters(self):
        args = arguments({"document_id":"doc","revision":0},"body",["hole1","hole2"],"line","arc")

        async def verify():
            server = make_server(Path("."))
            schema = next(x.input_schema for x in await server.list_tools() if x.name==TOOL)
            self.assertEqual(set(schema["required"]),set(args))
            self.assertFalse(schema["additionalProperties"])
            for bad in ({"commit":True},{"output_path":"out.json"},{"arc_entity_id":True},
                        {"minimum_between_marks_mm":0},{"line_entity_id":""},
                        {"engraving":args["engraving"] | {"direction":"clockwise"}}):
                with self.subTest(bad=bad),self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(verify())
            wire.assert_not_called()
