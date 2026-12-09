"""Independent geometry checks for rotated DXF blocks through offline CAM."""

import asyncio
from hashlib import sha256
import json
from math import hypot, pi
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


SOURCE = "rotated-plate.dxf"
BASELINE = "untouched.cad.json"
PROJECT = "rotated-plate.cad.json"
AUDIT = "rotated-plate.cam-audit.json"
OUTPUT = "rotated-plate-flat.dxf"
# Independent expected coordinates: (insert + rotated local offset) in CAD,
# and (CAD - origin) for CAM. Never reuse the INSERT converter as the oracle.
INSERTIONS = ((100, 0), (10, 10), (90, 10), (90, 50), (10, 50))
ROTATIONS = (90, 0, 90, 180, 270)
CAD_FRAME = ((100, 0), (100, 60), (0, 60), (0, 0))
CAD_HOLES = ((14, 12), (88, 14), (86, 48), (12, 46))
WORK_HOLES = ((4, 7), (78, 9), (76, 43), (2, 41))
SCALES = (2, 1, 2, 0.5, 1)
SCALED_CAD_HOLES = ((14, 12), (86, 18), (88, 49), (12, 46))
SCALED_CAD_RADII = (5, 10, 2.5, 5)
SCALED_WORK_HOLES = ((4, 7), (76, 13), (78, 44), (2, 41))
SCALED_WORK_RADII = (3, 8, 0.5, 3)
WORK_CORNERS = {(-10, -5), (90, -5), (90, 55), (-10, 55)}
WORK_BOX = (-12, -7, 92, 57)
DEPTHS = (-1, -2, -2.5)
SPEC = {
    "mode": "closed_profile", "compensation": "auto", "tool_diameter_mm": 4,
    "work_origin_mm": [10, 5], "depth_mm": 2.5, "max_stepdown_mm": 1,
    "safety_z_mm": 5, "stock_bounds_mm": [-20, -15, 100, 65],
}


def write_rotated_plate(path: Path, *, scaled=False):
    drawing = ezdxf.new("R2007", units=4)
    drawing.layers.new("OUTLINE", dxfattribs={"color": 2})
    drawing.layers.new("HOLES", dxfattribs={"color": 3})
    frame = drawing.blocks.new("RECTANGULAR_BLANK", base_point=(3, 6))
    x, y = (33, 56) if scaled else (63, 106)
    frame.add_lwpolyline([(3, 6), (x, 6), (x, y), (3, y)], close=True)
    hole = drawing.blocks.new("OFFSET_DRILL", base_point=(5, 7))
    hole.add_circle((9, 9), radius=5, dxfattribs={"color": 0})  # BYBLOCK
    model = drawing.modelspace()
    scales = SCALES if scaled else (1,) * len(INSERTIONS)
    for i, (insertion, rotation, scale) in enumerate(zip(INSERTIONS, ROTATIONS, scales, strict=True)):
        attributes = {"layer": "OUTLINE" if i == 0 else "HOLES", "rotation": rotation}
        if scaled:
            attributes.update(xscale=scale, yscale=scale)
        model.add_blockref(frame.name if i == 0 else hole.name, insertion, dxfattribs=attributes)
    drawing.saveas(path)


def assert_cut_paths(test, preview, audit, work_holes_by_id, frame_id):
    """Check actual serialized machining coordinates independently of the CAD importer."""
    test.assertEqual([lev["z_mm"] for lev in preview["levels"]], list(DEPTHS))
    test.assertEqual([lev["z_mm"] for lev in audit["levels"]], list(DEPTHS))
    roles = [(hid, "hole") for hid in work_holes_by_id] + [(frame_id, "outer")]
    count, previous = 0, None
    for z, group, level in zip(DEPTHS, preview["levels"], audit["levels"], strict=True):
        test.assertEqual([(p["entity_id"], p["role"]) for p in group["paths"]], roles)
        test.assertEqual([(p["entity_id"], p["role"]) for p in level["paths"]], roles)
        for path, entry in zip(group["paths"], level["paths"], strict=True):
            rows = entry["rows"]
            count += len(rows)
            test.assertEqual([row["row_index"] for row in rows], list(range(entry["total_rows"])))
            if previous is not None:
                test.assertEqual(rows[0]["start_mm"], previous)
            test.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(rows, rows[1:])))
            previous = rows[-1]["end_mm"]
            cuts = [row for row in rows if row["motion"] == "cut"]
            test.assertTrue(all(row["start_mm"][2] == row["end_mm"][2] == z for row in cuts))
            test.assertEqual(cuts[0]["start_mm"], cuts[-1]["end_mm"])
            length, bounds = geometry_metrics(cuts)
            test.assertAlmostEqual(entry["cut_length_mm"], length, places=7)
            if entry["entity_id"] == frame_id:
                lines = [cut for cut in cuts if cut["geometry"] == "line"]
                arcs = [cut for cut in cuts if cut["geometry"] == "arc"]
                test.assertEqual((len(cuts), len(lines), len(arcs)), (8, 4, 4))
                lengths = sorted(hypot(line["end_mm"][0] - line["start_mm"][0],
                                       line["end_mm"][1] - line["start_mm"][1]) for line in lines)
                for actual, expected in zip(lengths, (60, 60, 100, 100), strict=True):
                    test.assertAlmostEqual(actual, expected, places=7)
                test.assertEqual({tuple(arc["center_mm"]) for arc in arcs}, {(*xy, z) for xy in WORK_CORNERS})
                for arc in arcs:
                    test.assertAlmostEqual(abs(arc["sweep_deg"]), 90, places=7)
                    test.assertAlmostEqual(arc["radius_mm"], 2, places=7)
                test.assertAlmostEqual(length, 320 + 4 * pi, places=7)
                target = WORK_BOX
            else:
                (x, y), radius = work_holes_by_id[entry["entity_id"]]
                test.assertEqual((path["centerline"]["center"], path["centerline"]["radius"]), ([x, y], radius))
                test.assertEqual(len(cuts), 2)
                for cut in cuts:
                    test.assertEqual((cut["geometry"], cut["center_mm"], cut["radius_mm"]), ("arc", [x, y, z], radius))
                    test.assertAlmostEqual(abs(cut["sweep_deg"]), 180, places=7)
                test.assertAlmostEqual(length, 2 * pi * radius, places=7)
                target = (x - radius, y - radius, x + radius, y + radius)
            for measured, reported, expected in zip(bounds, bounds_xy(path["bounds_mm"]), target, strict=True):
                test.assertAlmostEqual(measured, expected, places=7)
                test.assertAlmostEqual(reported, expected, places=7)
    return count


async def exercise_rotated_block_plate(test, request, workspace, *, scaled=False):
    async def ok(name, **kw):
        reply = await request(name, **kw)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    existing = {entry.name for entry in workspace.iterdir()}
    source = workspace / SOURCE
    write_rotated_plate(source, scaled=scaled)
    original = source.read_bytes()
    await ok("create_circle", center_mm=[2, 5], radius_mm=1, **guard(await ok("get_document")))
    await ok("save_project_as", path=BASELINE, **guard(await ok("get_document")))
    before = await ok("get_document")
    baseline = (workspace / BASELINE).read_bytes()
    flat = {"path": SOURCE, "flatten_translated_blocks": True}
    rotated = flat | {"allow_quarter_turn_blocks": True}
    scaled_only = flat | {"allow_uniform_scale_blocks": True}
    hints = (rotated | scaled_only) if scaled else rotated
    cad_holes = SCALED_CAD_HOLES if scaled else CAD_HOLES
    cad_radii = SCALED_CAD_RADII if scaled else (5,) * 4
    work_holes = SCALED_WORK_HOLES if scaled else WORK_HOLES
    work_radii = SCALED_WORK_RADII if scaled else (3,) * 4

    default = await ok("preflight_dxf", path=SOURCE)
    test.assertEqual(default["rejected_count"], 5)
    test.assertEqual({issue["reason"] for issue in default["issues"]}, {"UNSUPPORTED_TYPE"})
    incomplete = ((rotated, 2, "缩放"), (scaled_only, 1, "旋转")) if scaled else ((flat, 1, "旋转"),)
    for options, accepted, reason in incomplete:
        with test.subTest(options=options):
            rejected = await ok("preflight_dxf", **options)
            test.assertFalse(rejected["ready_to_import"])
            test.assertEqual((rejected["accepted_count"], rejected["rejected_count"]), (accepted, 5 - accepted))
            test.assertTrue(all(reason in issue["message"] for issue in rejected["issues"]))
            deny = await request("import_dxf", **options, **guard(before))
            test.assertFalse(deny["ok"], deny)
            test.assertEqual(deny["error"]["code"], "UNSUPPORTED_GEOMETRY")
            test.assertEqual(await ok("get_document"), before)
            test.assertEqual((workspace / BASELINE).read_bytes(), baseline)
            test.assertEqual(source.read_bytes(), original)
            test.assertEqual({row.name for row in workspace.iterdir()}, existing | {SOURCE, BASELINE})

    report = await ok("preflight_dxf", **hints)
    test.assertTrue(report["ready_to_import"])
    test.assertEqual((report["modelspace_count"], report["accepted_count"], report["output_entity_count"]), (5, 5, 5))
    test.assertEqual(report["types"], [{"type": "INSERT", "count": 5}])
    block = report["translated_blocks"]
    test.assertEqual((block["count"], block["entity_count"]), (5, 5))
    test.assertEqual([(h["insert_mm"], h["rotation_deg"]) for h in block["examples"]],
                     [(list(xy), angle) for xy, angle in zip(INSERTIONS, ROTATIONS, strict=True)])
    if scaled:
        test.assertEqual([h["scale_factor"] for h in block["examples"]], list(SCALES))
    test.assertEqual(await ok("get_document"), before)
    doc = await ok("import_dxf", **hints, **guard(before))
    did = doc["document_id"]
    test.assertEqual(doc["entity_count"], 5)
    test.assertEqual((await ok("get_selection", document_id=did))["count"], 0)
    frame, = (await ok("list_entities", layer="OUTLINE", **guard(doc)))["entities"]
    ring = await ok("get_entity", document_id=did, entity_id=frame["id"])
    test.assertTrue(ring["closed"])
    test.assertEqual(ring["vertices"], [[*xy, 0] for xy in CAD_FRAME])
    holes = (await ok("list_entities", layer="HOLES", **guard(doc)))["entities"]
    ids = [h["id"] for h in holes]
    test.assertEqual(len(set(ids)), 4)
    for hid, point, radius in zip(ids, cad_holes, cad_radii, strict=True):
        geom = await ok("get_entity", document_id=did, entity_id=hid)
        test.assertEqual((geom["center"], geom["radius"]), (list(point), radius))

    params = dict(entity_ids=[frame["id"], *ids], spec=SPEC, **guard(doc))
    if scaled:
        # The half-scale hole is Ø5: a Ø5 cutter leaves no nonzero circle.
        deny = await request("cam_preview", **(params | {"spec": SPEC | {"tool_diameter_mm": 5}}))
        test.assertFalse(deny["ok"], deny)
        test.assertEqual(deny["error"]["code"], "OFFSET_COLLAPSE")
        test.assertIn(ids[2], deny["error"]["message"])
        test.assertEqual(await ok("get_document"), doc)
        test.assertEqual((await ok("cam_list", document_id=did))["operations"], [])
        test.assertEqual({row.name for row in workspace.iterdir()}, existing | {SOURCE, BASELINE})
    preview = await ok("cam_preview", **params)
    ready = params | {"plan_hash": preview["plan_hash"]}
    receipt = await ok("cam_export_audit_json", output_path=AUDIT, **ready)
    data = (workspace / AUDIT).read_bytes()
    digest = sha256(data).hexdigest()
    test.assertEqual(receipt["sha256"], digest)
    audit = json.loads(data)
    test.assertEqual((audit["scope"], audit["units"], audit["work_origin_mm"], audit["plan_hash"]),
                     ("offline_preview_only", "mm", [10, 5], preview["plan_hash"]))
    by_id = dict(zip(ids, zip(work_holes, work_radii, strict=True), strict=True))
    count = assert_cut_paths(test, preview, audit, by_id, frame["id"])
    verified = await ok("cam_verify_audit_json", path=AUDIT, expected_sha256=digest)
    test.assertIs(verified["sha256_matches"], True)
    test.assertEqual((verified["row_count"], audit["row_count"]), (count, count))
    test.assertEqual(await ok("get_document"), doc)
    test.assertEqual((await ok("cam_list", document_id=did))["operations"], [])

    saved = await ok("cam_commit", request_id="scaled-plate" if scaled else "rotated-quarter-turn-plate", **ready)
    project = await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    document_bytes = (workspace / PROJECT).read_bytes()
    reopened = await ok("open_project", path=PROJECT, **guard(project))
    again = await ok("cam_get", operation_id=saved["operation_id"], document_id=reopened["document_id"])
    test.assertFalse(again["stale"])
    test.assertEqual(again["preview"]["levels"], preview["levels"])
    test.assertEqual((await ok("export_dxf", path=OUTPUT, **guard(reopened)))["entity_count"], 5)

    payload = ezdxf.readfile(workspace / OUTPUT)
    test.assertEqual(payload.dxfversion, "AC1009")
    outline, *circles = payload.modelspace()
    test.assertEqual((outline.dxftype(), outline.is_closed, outline.dxf.layer), ("POLYLINE", True, "OUTLINE"))
    test.assertEqual([tuple(v.dxf.location) for v in outline.vertices], [(*xy, 0) for xy in CAD_FRAME])
    test.assertEqual([(c.dxftype(), tuple(c.dxf.center), c.dxf.radius, c.dxf.layer, c.dxf.color) for c in circles],
                     [("CIRCLE", (*xy, 0), r, "HOLES", 3) for xy, r in zip(cad_holes, cad_radii, strict=True)])
    for name, expected in ((SOURCE, original), (BASELINE, baseline), (PROJECT, document_bytes), (AUDIT, data)):
        test.assertEqual((workspace / name).read_bytes(), expected)
    test.assertEqual({p.name for p in workspace.iterdir()}, existing | {SOURCE, BASELINE, PROJECT, AUDIT, OUTPUT})


class RotatedBlockPlateTests(unittest.TestCase):
    def test_rotated_holes_and_outline_through_offline_cam_mcp(self):
        self._exercise_mcp(scaled=False)

    def test_mixed_scale_plate_and_cutter_collapse_through_offline_cam_mcp(self):
        self._exercise_mcp(scaled=True)

    def _exercise_mcp(self, *, scaled):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            marker = workspace / ".engraving.lock"
            marker.write_bytes(b"existing workspace lock marker")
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
                asyncio.run(exercise_rotated_block_plate(self, request, workspace, scaled=scaled))
            self.assertEqual(marker.read_bytes(), b"existing workspace lock marker")
