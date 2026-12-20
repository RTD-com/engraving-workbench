"""Verify a real semicircle, including the interior extrema missed by endpoint checks."""

import asyncio
from fractions import Fraction
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.capsule_semicircle_preview import _hole_gap, _semicircle
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Arc, translate
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_job_preview import arguments
from test_capsule_mounting_plate import BASE, SPEC


TOOL = "preview_capsule_plate_semicircle_then_profile"
SHAPE = "UNSUPPORTED_CAPSULE_MARK_SEMICIRCLE"
CLEARANCE = "CAPSULE_MARK_CLEARANCE_INSUFFICIENT"
PROJECT = "true-semicircle-plaque.cad.json"


async def exercise_capsule_semicircle_preview(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, args, *notes):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        test.assertNotIn("result", reply)
        for note in notes:
            test.assertIn(note, reply["error"]["message"])

    async def ctx():
        return guard(await ok("get_document"))

    async def state():
        doc = await ok("get_document")
        key = {"document_id": doc["document_id"]}
        return doc, await ok("get_selection", **key), await ok("cam_list", **key)

    async def mark(start, through, end, layer="MARK"):
        return (await ok("create_arc", start_mm=start, through_mm=through, end_mm=end,
                         layer=layer, **(await ctx())))["entity_id"]

    initial = {p.name for p in root.iterdir()}
    for name in ("BODY", "MOUNTS", "MARK", "AUX"):
        await ok("create_layer", name=name, **(await ctx()))
    plate = await ok("create_capsule_mounting_plate", **BASE, **(await ctx()))
    outline, left, right = plate["entity_ids"]
    upper = await mark([44,3], [40,7], [36,3], layer="AUX")
    lower = await mark([36,3], [40,-1], [44,3])
    near_cap = await mark([63,3], [59,7], [55,3])
    tilted = await mark([40,7], [36,3], [40,-1])
    quarter = await mark([44,3], [43,6], [40,7])
    tight = (await ok("create_circle", center_mm=[40,11], radius_mm=1,
                      layer="MOUNTS", **(await ctx())))["entity_id"]
    line = (await ok("create_line", start_mm=[36,3], end_mm=[44,3],
                     layer="MARK", **(await ctx())))["entity_id"]

    fields = dict(**(await ctx()), entity_ids=[outline,left,right], spec=SPEC)
    old = await ok("cam_preview", **fields)
    await ok("cam_commit", **fields, request_id="keep-existing-profile", plan_hash=old["plan_hash"])
    await ok("update_layer", name="AUX", off=True, **(await ctx()))
    hidden = await state()
    await reject("CAPSULE_JOB_ENTITY_HIDDEN", arguments(hidden[0], outline, [left,right], upper), "刻纹")
    test.assertEqual(await state(), hidden)

    await ok("update_layer", name="AUX", off=False, **(await ctx()))
    await ok("save_project_as", path=PROJECT, **(await ctx()))
    raw = (root/PROJECT).read_bytes()
    baseline = await state()
    test.assertEqual([e["id"] for e in baseline[1]["entities"]], [line])
    test.assertEqual(len(baseline[2]["operations"]), 1)
    args = arguments(baseline[0], outline, [left,right], upper)
    result = await ok(TOOL, **args)
    test.assertEqual(result["scope"], "offline_semicircle_plaque_preview_only")
    test.assertEqual(result["machine_acceptance"], "not_assessed")
    test.assertEqual(result["stage_order"], ["engraving_semicircle", "holes_and_outer_profile"])
    proof = result["clearance"]
    test.assertEqual(proof["outer_clearance_lower_bound_mm"], 7)
    test.assertEqual(proof["work_arc"], {"center_mm":[30,8], "radius_mm":4, "start_deg":0, "sweep_deg":180,
                                        "start_mm":[34,8], "end_mm":[26,8], "extreme_mm":[30,12]})
    test.assertEqual(proof["drawing_arc"]["extreme_mm"], [40,7])
    test.assertEqual([h["entity_id"] for h in proof["hole_clearances"]], [left,right])
    test.assertTrue(all(h["clearance_lower_bound_mm"] >= 5 for h in proof["hole_clearances"]))
    first, second = [entry["preview"] for entry in result["stages"]]
    test.assertEqual(first["parameters"]["work_origin_mm"], second["parameters"]["work_origin_mm"])
    test.assertEqual([level["z_mm"] for level in first["levels"]], [-.5])
    trace, = first["levels"][0]["paths"]
    test.assertEqual(trace["centerline"]["type"], "ARC")
    report = await ok("cam_audit", entity_ids=[upper], spec=first["parameters"], plan_hash=first["plan_hash"],
                      level_index=0, path_index=0, **guard(baseline[0]))
    test.assertEqual([row["motion"] for row in report["rows"]], ["approach","cut","retract"])
    cut = report["rows"][1]
    test.assertEqual(cut, {"row_index":1, "motion":"cut", "geometry":"arc", "start_mm":[34,8,-.5],
                           "end_mm":[26,8,-.5], "center_mm":[30,8,-.5], "radius_mm":4, "sweep_deg":180})
    test.assertAlmostEqual(report["cut_length_mm"], 4*pi)
    test.assertEqual([level["z_mm"] for level in second["levels"]], [-1,-2,-2.5])
    for level in second["levels"]:
        test.assertEqual([p["entity_id"] for p in level["paths"]], [left,right,outline])

    down = args | {"engraving_entity_id":lower}
    await reject(CLEARANCE, down, "外壁", "3 mm")
    down_proof = (await ok(TOOL, **(down | {"minimum_mark_clearance_mm":3})))["clearance"]
    test.assertEqual(down_proof["outer_clearance_lower_bound_mm"], 3)
    test.assertEqual(down_proof["drawing_arc"]["start_mm"], proof["drawing_arc"]["end_mm"])
    test.assertEqual(down_proof["drawing_arc"]["end_mm"], proof["drawing_arc"]["start_mm"])
    test.assertEqual(down_proof["drawing_arc"]["extreme_mm"], [40,-1])
    too_close = args | {"hole_entity_ids":[tight,right], "minimum_wall_mm":2, "minimum_mark_clearance_mm":3}
    await reject(CLEARANCE, too_close, "第 1 孔", "2 mm")
    for unsupported in (tilted, quarter, line):
        await reject(SHAPE, args | {"engraving_entity_id":unsupported})
    await reject(SHAPE, args | {"engraving_entity_id":near_cap}, "切点")
    await reject("INVALID_ARGUMENT", args | {"engraving_entity_id":left})
    await reject("STALE_DOCUMENT", args | {"expected_revision":baseline[0]["revision"]-1})
    await reject("OUT_OF_BOUNDS", args | {"stock_bounds_mm":[0,0,60,20]})
    test.assertEqual(await state(), baseline)
    test.assertEqual((root/PROJECT).read_bytes(), raw)
    test.assertEqual({p.name for p in root.iterdir()}, initial | {PROJECT})

    reopened = await ok("open_project", path=PROJECT, **guard(baseline[0]))
    test.assertEqual((await ok(TOOL, **(args | guard(reopened))))["clearance"], proof)
    test.assertEqual((root/PROJECT).read_bytes(), raw)


class CapsuleSemicirclePreviewTests(unittest.TestCase):
    def test_true_arc_positive_and_extrema_rejections_through_tool(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            marker = root/".engraving.lock"
            marker.write_bytes(b"desk")
            commands, server = Commands(), make_server(root)

            def local(workspace, tool, args):
                try:
                    return {"ok":True, "result":commands.call_local(tool,args,workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(method, **args):
                return (await server.call_tool(method,args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_capsule_semicircle_preview(self, request, root))
            self.assertEqual(marker.read_bytes(), b"desk")

    def test_exact_radial_endpoint_and_concentric_comparisons(self):
        def proof(x,y,required_gap,side=1):
            return _hole_gap((Fraction(0),Fraction(0)), Fraction(4), side,
                             (Fraction(x),Fraction(y)), Fraction(2), Fraction(required_gap))

        # Both exact tangencies and a just-inside threshold must make different decisions.
        self.assertEqual(proof(0,8,2), (True,Fraction(2)))
        self.assertFalse(proof(0,Fraction(7999999999,10**9),2)[0])
        self.assertEqual(proof(0,1,1), (True,Fraction(1)))
        self.assertFalse(proof(0,1,Fraction(1000000001,10**9))[0])
        self.assertEqual(proof(0,0,2), (True,Fraction(2)))
        self.assertFalse(proof(0,0,3)[0])
        self.assertEqual(proof(4,-3,1), (True,Fraction(1)))
        self.assertFalse(proof(4,-3,1,-1)[0])
        fits, lower = proof(3,7,1)
        self.assertTrue(fits)
        self.assertLessEqual((lower+6)**2, 58)
        fits, lower = proof(1,1,Fraction(1,2))
        self.assertTrue(fits)
        self.assertGreaterEqual((2-lower)**2, 2)

    def test_full_circle_and_precision_loss_rejected(self):
        arc = Arc((0,0), 1.1e-6, 0, 180)
        self.assertEqual(_semicircle(arc)[2], 1)
        for bad in (Arc((0,0),4,0,360), Arc((0,0),4,360,540),
                    Arc((0,0),4,0,179.99999), translate(arc,(999999,999999))):
            with self.subTest(arc=bad), self.assertRaises(WorkbenchError) as error:
                _semicircle(bad)
            self.assertEqual(error.exception.code, SHAPE)

    def test_schema_requires_inputs_and_forbids_writes(self):
        async def exercise():
            server = make_server(Path("."))
            schema = next(row.input_schema for row in await server.list_tools() if row.name == TOOL)
            args = arguments({"document_id":"d","revision":0}, "outline", ["a","b"], "mark")
            test_keys = set(args)
            self.assertEqual(set(schema["required"]), test_keys)
            self.assertFalse(schema["additionalProperties"])
            for key in test_keys:
                with self.subTest(missing=key), self.assertRaises(ToolError):
                    await server.call_tool(TOOL,{k:v for k,v in args.items() if k!=key})
            for bad in ({"output_path":"no.json"},{"commit":True},{"engraving_entity_id":True},
                        {"engraving":args["engraving"] | {"compensation":"outside"}}):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await server.call_tool(TOOL,args | bad)
        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
