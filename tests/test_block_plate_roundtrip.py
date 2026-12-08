"""Prove that repeated translated DXF blocks carry through to offline CAM."""
import asyncio
from hashlib import sha256
import json
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_curved_part_roundtrip import bounds_xy, guard
from test_oval_part_roundtrip import geometry_metrics

SOURCE = "panel-with-blocks.dxf"
AUDIT = "block-panel.cam-audit.json"
PROJECT = "block-panel.cad.json"
OUTPUT = "block-panel-drawing.dxf"
OUTLINE = ((0, 0), (100, 0), (100, 60), (0, 60))
INSERTIONS = ((14, 13), (84, 13), (14, 43), (84, 43))
CAD_CENTERS = ((15, 15), (85, 15), (15, 45), (85, 45))
WORK_CENTERS = ((5, 10), (75, 10), (5, 40), (75, 40))
DEPTHS = [-1, -2, -2.5]
SPEC = {
    "mode": "closed_profile", "compensation": "auto", "tool_diameter_mm": 4,
    "work_origin_mm": [10, 5], "depth_mm": 2.5, "max_stepdown_mm": 1,
    "safety_z_mm": 5, "stock_bounds_mm": [-20, -15, 100, 65],
}


def write_block_plate(path, duplicate=False):
    d = ezdxf.new("R2000", units=4)
    d.layers.new("OUTLINE", dxfattribs={"color": 2})
    d.layers.new("HOLES", dxfattribs={"color": 3})
    block = d.blocks.new("DRILL", base_point=(5, 7))
    block.add_circle((6, 9), 5, dxfattribs={"layer": "0", "color": 0})
    model = d.modelspace()
    model.add_lwpolyline(OUTLINE, close=True, dxfattribs={"layer": "OUTLINE"})
    inserts = INSERTIONS + (INSERTIONS[0],) if duplicate else INSERTIONS
    for point in inserts:
        model.add_blockref("DRILL", point, dxfattribs={"layer": "HOLES", "color": 256})
    d.saveas(path)
    return inserts


async def exercise_block_plate(test, request, workspace, *, duplicate=False):
    """Use the same public tool schemas for in-process and isolated desktop tests."""
    async def ok(name, **kw):
        reply = await request(name, **kw)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def refuses(code, name, **kw):
        reply = await request(name, **kw)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        return reply["error"]

    entries = {p.name for p in workspace.iterdir()}
    source = workspace / SOURCE
    places = write_block_plate(source, duplicate)
    original = source.read_bytes()
    initial = await ok("get_document")
    default = await ok("preflight_dxf", path=SOURCE)
    test.assertFalse(default["ready_to_import"])
    test.assertEqual([issue["reason"] for issue in default["issues"]], ["UNSUPPORTED_TYPE"] * len(places))
    opts = {"path": SOURCE, "flatten_translated_blocks": True}
    report = await ok("preflight_dxf", **opts)
    test.assertTrue(report["ready_to_import"])
    source_count = 1 + len(places)
    test.assertEqual((report["modelspace_count"], report["accepted_count"], report["output_entity_count"]),
                     (source_count, source_count, source_count))
    test.assertEqual(report["translated_blocks"]["count"], len(places))
    test.assertEqual(report["translated_blocks"]["entity_count"], len(places))
    test.assertEqual([row["insert_mm"] for row in report["translated_blocks"]["examples"]],
                     [list(point) for point in places])
    test.assertEqual(await ok("get_document"), initial)
    test.assertEqual({p.name for p in workspace.iterdir()}, entries | {SOURCE})

    doc = await ok("import_dxf", **opts, **guard(initial))
    did = doc["document_id"]
    test.assertEqual(doc["entity_count"], source_count)
    test.assertEqual((await ok("get_selection", document_id=did))["count"], 0)
    outline, = (await ok("list_entities", layer="OUTLINE", **guard(doc)))["entities"]
    holes = (await ok("list_entities", layer="HOLES", **guard(doc)))["entities"]
    hole_ids = [h["id"] for h in holes]
    test.assertEqual(len(set(hole_ids)), len(places))
    centers = CAD_CENTERS + (CAD_CENTERS[0],) if duplicate else CAD_CENTERS
    for hid, expected in zip(hole_ids, centers, strict=True):
        face = await ok("get_entity", document_id=did, entity_id=hid)
        test.assertEqual((face["center"], face["radius"]), (list(expected), 5))
    ids = [outline["id"], *hole_ids]
    params = dict(entity_ids=ids, spec=SPEC, **guard(doc))
    if duplicate:
        error = await refuses("DUPLICATE_EDGE", "cam_preview", **params)
        test.assertTrue(all(hid in error["message"] for hid in (hole_ids[0], hole_ids[-1])), error)
        await refuses("DRILL_DUPLICATE_CENTER", "cam_inspect", entity_ids=hole_ids, mode="drill_points", **guard(doc))
        test.assertEqual((await ok("cam_list", document_id=did))["operations"], [])
        test.assertEqual(await ok("get_document"), doc)
        test.assertEqual(source.read_bytes(), original)
        test.assertEqual({p.name for p in workspace.iterdir()}, entries | {SOURCE})
        return

    preview = await ok("cam_preview", **params)
    test.assertEqual([row["z_mm"] for row in preview["levels"]], DEPTHS)
    ids_and_roles = [(hid, "hole") for hid in hole_ids] + [(outline["id"], "outer")]
    ready = params | {"plan_hash": preview["plan_hash"]}
    receipt = await ok("cam_export_audit_json", output_path=AUDIT, **ready)
    saved_audit = (workspace / AUDIT).read_bytes()
    digest = sha256(saved_audit).hexdigest()
    test.assertEqual(receipt["sha256"], digest)
    audit = json.loads(saved_audit)
    test.assertEqual((audit["scope"], audit["work_origin_mm"], audit["plan_hash"]),
                     ("offline_preview_only", [10, 5], preview["plan_hash"]))
    test.assertEqual([level["z_mm"] for level in audit["levels"]], DEPTHS)
    previous, row_count = None, 0
    for z, group, level in zip(DEPTHS, preview["levels"], audit["levels"], strict=True):
        test.assertEqual([(p["entity_id"], p["role"]) for p in group["paths"]], ids_and_roles)
        test.assertEqual([(p["entity_id"], p["role"]) for p in level["paths"]], ids_and_roles)
        for i, (path, entry) in enumerate(zip(group["paths"], level["paths"], strict=True)):
            if i < 4:
                x, y = WORK_CENTERS[i]
                test.assertEqual((path["centerline"]["center"], path["centerline"]["radius"]), ([x, y], 3))
            rows = entry["rows"]
            test.assertEqual([row["row_index"] for row in rows], list(range(entry["total_rows"])))
            row_count += len(rows)
            if previous is not None:
                test.assertEqual(previous, rows[0]["start_mm"])
            previous = rows[-1]["end_mm"]
            test.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(rows, rows[1:])))
            cut = [row for row in rows if row["motion"] == "cut"]
            test.assertTrue(all(row["start_mm"][2] == row["end_mm"][2] == z for row in cut))
            test.assertEqual(cut[0]["start_mm"], cut[-1]["end_mm"])
            length, box = geometry_metrics(cut)
            test.assertAlmostEqual(length, entry["cut_length_mm"], places=7)
            if i < 4:
                test.assertEqual(len(cut), 2)
                for arc in cut:
                    test.assertEqual((arc["geometry"], arc["center_mm"], arc["radius_mm"]), ("arc", [x, y, z], 3))
                    test.assertAlmostEqual(abs(arc["sweep_deg"]), 180, places=7)
                test.assertAlmostEqual(length, 6 * pi, places=7)
            else:
                test.assertEqual([s["geometry"] for s in cut].count("line"), 4)
                corners = [s for s in cut if s["geometry"] == "arc"]
                test.assertEqual(len(corners), 4)
                for arc in corners:
                    test.assertAlmostEqual(arc["radius_mm"], 2, places=7)
                    test.assertAlmostEqual(abs(arc["sweep_deg"]), 90, places=7)
                test.assertAlmostEqual(length, 320 + 4 * pi, places=7)
                for actual, expected, reported in zip(box, (-12, -7, 92, 57), bounds_xy(path["bounds_mm"]), strict=True):
                    test.assertAlmostEqual(actual, expected, places=7)
                    test.assertAlmostEqual(reported, expected, places=7)

    verified = await ok("cam_verify_audit_json", path=AUDIT, expected_sha256=digest)
    test.assertIs(verified["sha256_matches"], True)
    test.assertEqual(verified["row_count"], row_count)
    test.assertEqual(await ok("get_document"), doc)
    test.assertEqual((await ok("cam_list", document_id=did))["operations"], [])
    commit = await ok("cam_commit", request_id="block-panel", **ready)
    written = await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    saved_project = (workspace / PROJECT).read_bytes()
    reopened = await ok("open_project", path=PROJECT, **guard(written))
    again = await ok("cam_get", document_id=reopened["document_id"], operation_id=commit["operation_id"])
    test.assertFalse(again["stale"])
    test.assertEqual(again["preview"]["levels"], preview["levels"])
    exported = await ok("export_dxf", path=OUTPUT, **guard(reopened))
    test.assertEqual(exported["entity_count"], 5)

    external = ezdxf.readfile(workspace / OUTPUT)
    test.assertEqual(external.dxfversion, "AC1009")
    frame, *circles = external.modelspace()
    test.assertEqual((frame.dxftype(), frame.is_closed, frame.dxf.layer), ("POLYLINE", True, "OUTLINE"))
    test.assertEqual([tuple(v.dxf.location) for v in frame.vertices], [(*p, 0) for p in OUTLINE])
    test.assertEqual([(e.dxftype(), tuple(e.dxf.center), e.dxf.radius, e.dxf.layer, e.dxf.color) for e in circles],
                     [("CIRCLE", (*p, 0), 5, "HOLES", 3) for p in CAD_CENTERS])
    test.assertEqual((workspace / AUDIT).read_bytes(), saved_audit)
    test.assertEqual((workspace / PROJECT).read_bytes(), saved_project)
    test.assertEqual(source.read_bytes(), original)
    test.assertEqual({p.name for p in workspace.iterdir()}, entries | {SOURCE, AUDIT, PROJECT, OUTPUT})


class BlockPlateRoundTripTests(unittest.TestCase):
    def run_fixture(self, *, duplicate=False):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            lock = workspace / ".engraving.lock"
            marker = b"pre-existing workspace lock"
            lock.write_bytes(marker)
            commands = Commands()
            server = make_server(workspace)

            def dispatch(ws, name, args):
                try:
                    return {"ok": True, "result": commands.call_local(name, args, ws)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(name, **args):
                return (await server.call_tool(name, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_block_plate(self, request, workspace, duplicate=duplicate))
            self.assertEqual(lock.read_bytes(), marker)

    def test_repeated_hole_block_through_offline_mcp(self):
        self.run_fixture()

    def test_duplicate_insert_is_kept_in_cad_but_rejected_in_cam(self):
        self.run_fixture(duplicate=True)
