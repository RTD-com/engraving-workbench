"""Two independently placed plaque jobs, with hand-calculated geometry and Z."""

import asyncio
from copy import deepcopy
from math import inf, nextafter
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

TOOL = "preview_capsule_plate_batch_by_role_layers"
SINGLE = "preview_capsule_plate_by_role_layers"
DXF = "two-plaque-jobs.dxf"
PROJECT = "two-plaque-jobs.cad.json"


def roles(prefix):
    return {role: f"{prefix}_{name}" for role, name in (
        ("outline", "Body"), ("holes", "Holes"), ("line", "Stroke"), ("arc", "HalfArc"),
    )}


def independently_write_r12(path, second_line_y=10):
    dxf = ezdxf.new("R12")
    model = dxf.modelspace()
    dxf.layers.new("Notes")
    model.add_line((300, 50), (350, 50), dxfattribs={"layer": "Notes"})
    # Draw B before A and the right hole first: neither order may drive the results.
    for x, prefix, y in ((160, "B", second_line_y), (0, "A", 10)):
        ls = roles(prefix)
        for layer in ls.values():
            dxf.layers.new(layer)
        model.add_polyline2d([(x+20,-5,0), (x+60,-5,1), (x+60,15,0), (x+20,15,1)],
                             format="xyb", close=True, dxfattribs={"layer": ls["outline"]})
        for h in (60, 20):
            model.add_circle((x+h, 5), 4, dxfattribs={"layer": ls["holes"]})
        model.add_line((x+34, y), (x+46, y), dxfattribs={"layer": ls["line"]})
        model.add_arc((x+40, 3), 4, 0, 180, dxfattribs={"layer": ls["arc"]})
    dxf.saveas(path)


def setup_jobs():
    return [dict(
        label=prefix+" 木牌", role_layers=roles(prefix), work_origin_mm=origin, stock_bounds_mm=stock,
        safety_z_mm=safe, minimum_wall_mm=5, minimum_mark_clearance_mm=4, minimum_between_marks_mm=1,
        engraving={"tool_diameter_mm": 2, "depth_mm": mark_depth, "max_stepdown_mm": mark_depth},
        profile={"tool_diameter_mm": 4, "depth_mm": depth, "max_stepdown_mm": step},
    ) for prefix, origin, stock, safe, mark_depth, depth, step in (
        ("A", [10,-5], [-5,-5,65,25], 5, .5, 2.5, 1),
        ("B", [165,-3], [-5,-5,70,25], 6, .25, 2.25, .75),
    )]


async def exercise_capsule_layer_batch(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, request_args, *text):
        reply = await request(TOOL, **request_args)
        test.assertFalse(reply["ok"], reply)
        test.assertNotIn("result", reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        for word in text:
            test.assertIn(word, reply["error"]["message"])

    async def snapshot():
        doc = await ok("get_document")
        q = {"document_id": doc["document_id"]}
        return doc, await ok("get_selection", **q), await ok("cam_list", **q)

    initial = {p.name for p in root.iterdir()}
    independently_write_r12(root / DXF)
    src = (root / DXF).read_bytes()
    await ok("import_dxf", path=DXF, source_unit="mm", preserve_layer_state=True,
             **guard((await snapshot())[0]))
    await ok("save_project_as", path=PROJECT, **guard((await snapshot())[0]))
    saved = (root / PROJECT).read_bytes()
    expected_state = await snapshot()
    test.assertEqual((expected_state[0]["entity_count"], expected_state[1]["count"]), (11, 0))
    ctx = guard(expected_state[0])
    jobs = setup_jobs()
    args = {**ctx, "jobs": jobs}
    out = await ok(TOOL, **args)
    test.assertEqual(set(out), {"scope", "machine_acceptance", "document_id", "revision", "units",
                               "cross_piece_transitions", "jobs"})
    test.assertEqual((out["machine_acceptance"], out["units"], out["cross_piece_transitions"]),
                     ("not_assessed", "mm", "not_generated"))
    test.assertEqual((out["document_id"], out["revision"]), (ctx["document_id"], ctx["expected_revision"]))
    test.assertEqual([r["label"] for r in out["jobs"]], ["A 木牌", "B 木牌"])
    observed_ids = []
    for row, job, truth in zip(out["jobs"], jobs, [
            ((24,15), (36,15), (30,8), [(10,10),(50,10)], [-2,-2,62,22], -.5, [-1,-2,-2.5], 5, (34,10), (40,3)),
            ((29,13), (41,13), (35,6), [(15,8),(55,8)], [3,-4,67,20], -.25, [-.75,-1.5,-2.25], 6, (194,10), (200,3)),
    ], strict=True):
        start, end, center, holes, bounds, mark_z, depths, safe_z, source_start, source_center = truth
        plate = row["preview"]
        mark, cut = [s["preview"] for s in plate["stages"]]
        test.assertEqual(plate["work_origin_mm"], job["work_origin_mm"])
        test.assertEqual(plate["stock_bounds_mm"], job["stock_bounds_mm"])
        test.assertEqual(plate["clearance"]["between_marks"]["clearance_lower_bound_mm"], 1)
        test.assertEqual({r: v["layer"] for r, v in plate["roles"].items()}, job["role_layers"])
        tier, = mark["levels"]
        test.assertEqual(tier["z_mm"], mark_z)
        line, arc = tier["paths"]
        test.assertEqual(line["centerline"], {"type": "LINE", "start": list(start), "end": list(end)})
        test.assertEqual(arc["centerline"], {"type": "ARC", "center": list(center), "radius": 4,
                                           "start_angle": 0, "end_angle": 180})
        # First cut starts at the given work-coordinate endpoint, never at the end of the other plaque.
        test.assertEqual(line["motions"][0]["kind"], "approach")
        test.assertEqual(line["motions"][0]["from_mm"], [*start, safe_z])
        test.assertEqual(arc["motions"][0], {"kind":"travel", "from_mm":[*end, safe_z],
                                            "to_mm":[center[0]+4, center[1], safe_z]})
        test.assertEqual(arc["motions"][-1]["to_mm"], [center[0]-4, center[1], safe_z])
        test.assertEqual([tier["z_mm"] for tier in cut["levels"]], depths)
        for level in cut["levels"]:
            lhole, rhole, outer = level["paths"]
            test.assertEqual([l["centerline"]["center"] for l in (lhole, rhole)], [list(p) for p in holes])
            test.assertEqual([l["centerline"]["radius"] for l in (lhole, rhole)], [2, 2])
            for key, expected in zip(("min_x","min_y","max_x","max_y"), bounds, strict=True):
                test.assertAlmostEqual(outer["bounds_mm"][key], expected, delta=1e-12)
            bulges = [v[2] for v in outer["centerline"]["vertices"]]
            test.assertEqual(sum(abs(abs(b)-1) <= 1e-12 for b in bulges), 2)
            for path in level["paths"]:
                for move in path["motions"]:
                    if move["kind"] == "travel":
                        test.assertEqual((move["from_mm"][2], move["to_mm"][2]), (safe_z, safe_z))
                        for endpt in (move["from_mm"], move["to_mm"]):
                            test.assertTrue(bounds[0] <= endpt[0] <= bounds[2] and bounds[1] <= endpt[1] <= bounds[3])
        test.assertEqual((await ok("get_entity", document_id=ctx["document_id"],
                                  entity_id=line["entity_id"]))["start"], list(source_start))
        test.assertEqual((await ok("get_entity", document_id=ctx["document_id"],
                                  entity_id=arc["entity_id"]))["center"], list(source_center))
        ids = {r["entity_id"] for info in plate["roles"].values() for r in info["entities"]}
        observed_ids.append(ids)
        test.assertEqual(plate, await ok(SINGLE, **ctx, **{k:v for k,v in job.items() if k!="label"}))
    test.assertTrue(observed_ids[0].isdisjoint(observed_ids[1]))
    test.assertEqual([len(ids) for ids in observed_ids], [5, 5])
    test.assertNotEqual(out["jobs"][0]["preview"]["stages"][0]["preview"]["plan_hash"],
                        out["jobs"][1]["preview"]["stages"][0]["preview"]["plan_hash"])
    test.assertEqual((await ok(TOOL, **(args | {"jobs":jobs[::-1]})))["jobs"], out["jobs"][::-1])

    a,b = jobs
    await reject("CAPSULE_BATCH_LABEL_DUPLICATE", args | {"jobs":[a,b | {"label":"a 木牌"}]}, "工件 2", "标签")
    await reject("CAPSULE_BATCH_LAYER_REUSED", args | {"jobs":[a,b | {"role_layers":roles("B") | {"arc":"a_stroke"}}]},
                 "工件 2", "工件 1", "半圆刻纹")
    await reject("CAPSULE_ROLE_LAYER_DUPLICATE",
                 args | {"jobs":[a,b | {"role_layers":roles("B") | {"arc":"b_stroke"}}]}, "工件 2", "不同图层")
    await reject("CAPSULE_ROLE_LAYER_MISSING", args | {"jobs":[a,b | {"role_layers":roles("B") | {"arc":"Absent"}}]},
                 "工件 2", "不存在")
    await reject("CAPSULE_ROLE_ENTITY_TYPE", args | {"jobs":[a,b | {"role_layers":roles("B") | {"arc":"Notes"}}]},
                 "工件 2", "独立圆弧")
    await reject("INVALID_ARGUMENT", args | {"jobs":[a,b | {"profile":b["profile"] | {"depth_mm":.1}}]},
                 "工件 2", "浅刻线终深")
    await reject("STALE_DOCUMENT", args | {"expected_revision":ctx["expected_revision"]+1})
    test.assertEqual(await snapshot(), expected_state)

    reopened = await ok("open_project", path=PROJECT, **ctx)
    test.assertNotEqual(reopened["document_id"], ctx["document_id"])
    await reject("STALE_DOCUMENT", args)
    ctx = guard(reopened)
    refreshed = await ok(TOOL, **ctx, jobs=jobs)
    test.assertEqual([j["label"] for j in refreshed["jobs"]], ["A 木牌", "B 木牌"])
    await ok("create_line", start_mm=[194,9.75], end_mm=[206,9.75], layer=roles("B")["line"], **ctx)
    after_edit = await snapshot()
    await reject("STALE_DOCUMENT", {**ctx, "jobs":jobs})
    await reject("CAPSULE_ROLE_ENTITY_COUNT", {**guard(after_edit[0]), "jobs":jobs}, "工件 2", "实际有 2")
    test.assertEqual(await snapshot(), after_edit)
    await ok("undo", **guard(after_edit[0]))
    await ok("update_layer", name=roles("B")["arc"], frozen=True, **guard((await snapshot())[0]))
    frozen = await snapshot()
    await reject("CAPSULE_ROLE_LAYER_HIDDEN", {**guard(frozen[0]), "jobs":jobs}, "工件 2", "冻结")
    test.assertEqual(await snapshot(), frozen)
    test.assertEqual({p.name for p in root.iterdir()}, initial | {DXF, PROJECT})
    test.assertEqual((root / DXF).read_bytes(), src)
    test.assertEqual((root / PROJECT).read_bytes(), saved)


class CapsuleLayerBatchTests(unittest.TestCase):
    def test_two_r12_jobs_independent_centers_arcs_depths_and_no_partial_result(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cmd, server = Commands(), make_server(root)

            def local(workspace, tool, args):
                try:
                    return {"ok": True, "result": cmd.call_local(tool, args, workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(method, **args):
                return (await server.call_tool(method, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_capsule_layer_batch(self, request, root))

    def test_boundary_remote_origin_cannot_mask_second_plaque_gap(self):
        for line_y in (10, nextafter(10, -inf), nextafter(10, inf)):
            with self.subTest(line_y=line_y), TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                source = root / DXF
                independently_write_r12(source, second_line_y=line_y)
                raw = source.read_bytes()
                cmd = Commands()
                cmd.import_dxf(source, source_unit="mm", preserve_layer_state=True, **cmd.guard())
                first, second = setup_jobs()
                # Isolate the mark-to-mark boundary; the normal fixture above
                # also keeps the independently tested 4 mm outer-wall limit.
                second |= {"work_origin_mm":[165,-900000], "stock_bounds_mm":[-5,899990,70,900030],
                           "minimum_mark_clearance_mm":3.9}
                # Both nearby line ordinates are indistinguishable at the remote origin.
                self.assertEqual(900000+line_y, 900010)
                before, selection = cmd.get_document(), cmd.document.selection
                if line_y < 10:
                    with self.assertRaises(WorkbenchError) as e:
                        cmd.preview_capsule_plate_batch_by_role_layers(jobs=[first,second], **cmd.guard())
                    self.assertEqual(e.exception.code, "CAPSULE_LINE_ARC_CLEARANCE_INSUFFICIENT")
                    self.assertIn("工件 2「B 木牌」：图纸坐标", str(e.exception))
                else:
                    result = cmd.preview_capsule_plate_batch_by_role_layers(jobs=[first,second], **cmd.guard())
                    proof = result["jobs"][1]["preview"]["clearance"]["between_marks"]
                    self.assertEqual(proof["work"]["clearance_lower_bound_mm"], 1)
                    self.assertEqual(proof["drawing"]["clearance_lower_bound_mm"], line_y-9)
                self.assertEqual((cmd.get_document(), cmd.document.selection), (before, selection))
                self.assertEqual(cmd.cam_list(cmd.document.id)["operations"], [])
                self.assertEqual((set(root.iterdir()), source.read_bytes()), ({source}, raw))

    def test_strict_pair_schema_no_scope_expansion(self):
        cmd = Commands()
        jobs = setup_jobs()
        malformed = [
            [], jobs[:1], jobs+[jobs[0]],
            [jobs[0], jobs[1] | {"label": True}],
            [jobs[0], jobs[1] | {"role_layers": roles("B") | {"guess": "Other"}}],
            [jobs[0], jobs[1] | {"engraving": jobs[1]["engraving"] | {"depth_mm": False}}],
            [jobs[0], jobs[1] | {"output_path": "file.json"}],
            [jobs[0], jobs[1] | {"safety_z_mm": "6"}],
        ]

        async def exercise():
            s = make_server(Path("."))
            spec = next(r.input_schema for r in await s.list_tools() if r.name == TOOL)
            self.assertEqual(set(spec["required"]), {"jobs", "document_id", "expected_revision"})
            self.assertFalse(spec["additionalProperties"])
            self.assertEqual((spec["properties"]["jobs"]["minItems"], spec["properties"]["jobs"]["maxItems"]), (2,2))
            for value in malformed:
                with self.subTest(value=value), self.assertRaises(ToolError):
                    await s.call_tool(TOOL, {**cmd.guard(), "jobs":value})
            for extra in ({"commit":True}, {"connect_jobs":True}, {"output_path":"file.json"}):
                with self.subTest(extra=extra), self.assertRaises(ToolError):
                    await s.call_tool(TOOL, {**cmd.guard(), "jobs":jobs, **extra})

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
        for value in ([], jobs[:1], [jobs[0], jobs[1] | {"label":"  "}],
                      [jobs[0], jobs[1] | {"document_id":"another"}]):
            with self.subTest(direct=value), self.assertRaises(WorkbenchError) as e:
                cmd.preview_capsule_plate_batch_by_role_layers(jobs=deepcopy(value), **cmd.guard())
            self.assertEqual(e.exception.code, "INVALID_ARGUMENT")
