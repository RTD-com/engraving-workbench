"""One 2D wood sample: DXF, three reviewed operations, reopen, drawing-only export."""

import asyncio
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server

SOURCE = "wood-sample.dxf"
PROJECT = "wood-sample.cad.json"
OUT = "wood-sample-geometry.dxf"
ORIGIN = [110, -25]
STOCK = [-5, -5, 115, 75]
OUTLINE = [(110, -25), (220, -25), (220, 45), (110, 45)]
POCKET_XY = (145, 0)
HOLE_XY = (190, 15)
LAYER_BY_MODE = {"round_pocket": "ROUND_RECESS", "drill_points": "DRILL", "closed_profile": "OUTLINE"}
BASE = dict(tool_diameter_mm=4, max_stepdown_mm=1, safety_z_mm=6,
            work_origin_mm=ORIGIN, stock_bounds_mm=STOCK)
OPERATIONS = (
    ("round_pocket", BASE | {"mode": "round_pocket", "stepover_mm": 3, "depth_mm": 2.5},
     [-1, -2, -2.5], 6, 71),
    ("drill_points", BASE | {"mode": "drill_points", "depth_mm": 2.5},
     [-1, -2, -2.5], 1, 6),
    ("closed_profile", BASE | {"mode": "closed_profile", "compensation": "outside", "depth_mm": 3},
     [-1, -2, -3], 1, 30),
)


def guard(doc):
    return {"document_id": doc["document_id"], "expected_revision": doc["revision"]}


def write_wood_sample(path):
    drawing = ezdxf.new("R12")
    for layer in LAYER_BY_MODE.values():
        drawing.layers.new(layer)
    ms = drawing.modelspace()
    # Source entity order is intentionally not the desired operation order.
    ms.add_polyline2d(OUTLINE, close=True, dxfattribs={"layer": "OUTLINE"})
    ms.add_circle(HOLE_XY, 2, dxfattribs={"layer": "DRILL"})
    ms.add_circle(POCKET_XY, 10, dxfattribs={"layer": "ROUND_RECESS"})
    drawing.saveas(path)


def assert_geometry_only(test, path):
    drawing = ezdxf.readfile(path)
    test.assertEqual(drawing.dxfversion, "AC1009")
    entities = list(drawing.modelspace())
    test.assertEqual(len(entities), 3)
    by_layer = {e.dxf.layer: e for e in entities}
    test.assertEqual(set(by_layer), set(LAYER_BY_MODE.values()))
    outline = by_layer["OUTLINE"]
    test.assertEqual((outline.dxftype(), outline.is_closed), ("POLYLINE", True))
    test.assertEqual([tuple(v.dxf.location) for v in outline.vertices], [(*p, 0) for p in OUTLINE])
    test.assertTrue(all(v.dxf.bulge == 0 for v in outline.vertices))
    for layer, xy, radius in (("ROUND_RECESS", POCKET_XY, 10), ("DRILL", HOLE_XY, 2)):
        circle = by_layer[layer]
        test.assertEqual((circle.dxftype(), tuple(circle.dxf.center), circle.dxf.radius),
                         ("CIRCLE", (*xy, 0), radius))


async def exercise_mixed_wood_sample(test, request, workspace):
    async def ok(tool, **fields):
        result = await request(tool, **fields)
        test.assertTrue(result["ok"], result)
        return result["result"]

    async def rejects(code, tool, **fields):
        result = await request(tool, **fields)
        test.assertFalse(result["ok"], result)
        test.assertEqual(result["error"]["code"], code, result)

    existing = {p.name for p in workspace.iterdir()}
    write_wood_sample(workspace / SOURCE)
    immutable = {SOURCE: (workspace / SOURCE).read_bytes()}
    assert_geometry_only(test, workspace / SOURCE)

    before = await ok("get_document")
    not_ready = await ok("preflight_dxf", path=SOURCE)
    test.assertEqual(not_ready["units"]["error"]["code"], "UNIT_REQUIRED")
    await rejects("UNIT_REQUIRED", "import_dxf", path=SOURCE, **guard(before))
    preflight = await ok("preflight_dxf", path=SOURCE, source_unit="mm")
    test.assertTrue(preflight["ready_to_import"], preflight)
    test.assertEqual((preflight["dxf_version"], preflight["units"]["source"], preflight["units"]["scale_to_mm"]),
                     ("AC1009", "explicit", 1))
    test.assertEqual({row["name"]: row["count"] for row in preflight["layers"]},
                     {layer: 1 for layer in LAYER_BY_MODE.values()})
    test.assertEqual(await ok("get_document"), before)
    doc = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(before))
    test.assertEqual((doc["units"], doc["entity_count"]), ("mm", 3))
    test.assertEqual((await ok("get_selection", document_id=doc["document_id"]))["count"], 0)
    ids = {}
    for mode, layer in LAYER_BY_MODE.items():
        match, = (await ok("list_entities", layer=layer, limit=1, **guard(doc)))["entities"]
        ids[mode] = match["id"]
    test.assertEqual(len(set(ids.values())), 3)

    order, plans, receipts = [], {}, {}
    for mode, spec, depths, paths, total in OPERATIONS:
        current = await ok("get_document")
        args = {"entity_ids": [ids[mode]], "spec": spec, **guard(current)}
        plan = await ok("cam_preview", **args)
        plans[mode] = plan
        test.assertEqual((plan["scope"], plan["parameters"]["work_origin_mm"]),
                         ("offline_preview_only", ORIGIN))
        test.assertEqual([level["z_mm"] for level in plan["levels"]], depths)
        bound = args | {"plan_hash": plan["plan_hash"]}
        filename = mode + ".cam-audit.json"
        receipt = await ok("cam_export_audit_json", output_path=filename, **bound)
        receipts[filename] = receipt["sha256"]
        immutable[filename] = (workspace / filename).read_bytes()
        report = json.loads(immutable[filename])
        test.assertEqual((report["plan_hash"], report["mode"], report["row_count"], report["work_origin_mm"]),
                         (plan["plan_hash"], mode, total, ORIGIN))
        test.assertEqual(sha256(immutable[filename]).hexdigest(), receipt["sha256"])
        for i, layer in enumerate(report["levels"]):
            test.assertEqual((layer["z_mm"], len(layer["paths"])), (depths[i], paths))
            for j, path in enumerate(layer["paths"]):
                page = await ok("cam_audit", **bound, level_index=i, path_index=j)
                test.assertIsNone(page["next_offset"])
                test.assertEqual(path["rows"], page["rows"])
                test.assertEqual(path["entity_id"], ids[mode])
                sweep = path["stock_sweep"]
                test.assertEqual((sweep["stock_bounds_mm"], sweep["cutter_radius_mm"]), (STOCK, 2))
                if mode == "round_pocket":
                    cut, = [r for r in path["rows"] if r["motion"] == "cut"]
                    test.assertAlmostEqual((cut["start_mm"][0] + cut["end_mm"][0]) / 2, 35)
                    test.assertAlmostEqual(cut["start_mm"][1], 25 + 8 * ((2 * j + 1) / 6 - 1), places=5)
                elif mode == "drill_points":
                    test.assertEqual([r["motion"] for r in path["rows"]], ["drill", "retract"])
                    test.assertEqual(path["rows"][0]["end_mm"], [80, 40, depths[i]])
                    test.assertEqual(sweep["swept_bounds_mm"], [78, 38, 82, 42])
                else:
                    box = plan["levels"][i]["paths"][j]["bounds_mm"]
                    test.assertEqual([box[k] for k in ("min_x", "min_y", "max_x", "max_y")], [-2, -2, 112, 72])
                    test.assertEqual(sweep["swept_bounds_mm"], [-4, -4, 114, 74])
                    arcs = [r for r in path["rows"] if r["geometry"] == "arc"]
                    test.assertEqual([r["radius_mm"] for r in arcs], [2] * 4)
        test.assertEqual(await ok("get_document"), current)
        stored = await ok("cam_commit", **bound, request_id=f"mixed-wood-{mode}")
        order.append(stored["operation_id"])

    with TemporaryDirectory() as other:
        independent = Path(other).resolve()
        reader = Commands()
        for (mode, _, depths, paths, total), (name, digest) in zip(OPERATIONS, receipts.items(), strict=True):
            (independent / name).write_bytes(immutable[name])
            summary = reader.call_local("cam_verify_audit_json", {"path": name, "expected_sha256": digest},
                                        independent)
            test.assertEqual((summary["mode"], summary["row_count"], summary["level_count"], summary["path_count"]),
                             (mode, total, len(depths), paths * len(depths)))
            test.assertIs(summary["sha256_matches"], True)
        test.assertEqual(reader.get_document()["entity_count"], 0)
        test.assertEqual(set(independent.iterdir()), {independent / name for name in receipts})

    saved = await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    immutable[PROJECT] = (workspace / PROJECT).read_bytes()
    disk = json.loads(immutable[PROJECT])
    test.assertEqual([op["id"] for op in disk["cam_operations"]], order)
    reopened = await ok("open_project", path=PROJECT, **guard(saved))
    # The stored operations survive a new document identity; live preview hashes do not.
    async def check_ops(document, stale):
        operations = await ok("cam_list", document_id=document["document_id"])
        test.assertEqual([op["operation_id"] for op in operations["operations"]], order)
        for entry, mode in zip(operations["operations"], LAYER_BY_MODE, strict=True):
            test.assertEqual((entry["entity_ids"], entry["stale"]), ([ids[mode]], mode in stale))
            saved_op = await ok("cam_get", document_id=document["document_id"],
                                operation_id=entry["operation_id"])
            if mode in stale:
                test.assertIsNone(saved_op["preview"])
            else:
                test.assertEqual(saved_op["preview"]["levels"], plans[mode]["levels"])
                test.assertEqual(saved_op["parameters"]["work_origin_mm"], ORIGIN)

    await check_ops(reopened, set())
    await ok("export_dxf", path=OUT, **guard(reopened))
    immutable[OUT] = (workspace / OUT).read_bytes()
    assert_geometry_only(test, workspace / OUT)
    await rejects("OUTPUT_EXISTS", "export_dxf", path=OUT, **guard(reopened))

    _, drill_spec, *_ = OPERATIONS[1]
    drill_args = {"entity_ids": [ids["drill_points"]], "spec": drill_spec}
    live = await ok("cam_preview", **drill_args, **guard(reopened))
    moved = await ok("move_entities", entity_ids=drill_args["entity_ids"], delta_mm=[2, -1], **guard(reopened))
    await check_ops(moved, {"drill_points"})
    await rejects("PREVIEW_MISMATCH", "cam_export_audit_json", output_path="must-not-write.cam-audit.json",
                  **drill_args, plan_hash=live["plan_hash"], **guard(moved))
    new_drill = await ok("cam_preview", **drill_args, **guard(moved))
    test.assertEqual([layer["paths"][0]["drill_xy_mm"] for layer in new_drill["levels"]], [[82, 39]] * 3)
    test.assertEqual((await ok("get_selection", document_id=moved["document_id"]))["count"], 0)
    test.assertEqual({p.name for p in workspace.iterdir()}, existing | set(immutable))
    for name, raw in immutable.items():
        test.assertEqual((workspace / name).read_bytes(), raw, name)


class MixedWoodSampleRoundtripTests(unittest.TestCase):
    def test_three_saved_operations_share_an_offline_exchange_drawing(self):
        with TemporaryDirectory() as dir_name:
            workspace = Path(dir_name).resolve()
            server, c = make_server(workspace), Commands()

            def dispatch(ws, tool, fields):
                try:
                    return {"ok": True, "result": c.call_local(tool, fields, ws)}
                except WorkbenchError as exc:
                    return error_reply(exc.code, str(exc))

            async def request(tool, **fields):
                return (await server.call_tool(tool, fields)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_mixed_wood_sample(self, request, workspace))
