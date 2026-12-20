"""Offline cross-format CAM acceptance against an independent analytic outline."""

import asyncio
from functools import partial
from hashlib import sha256
import json
from math import dist, pi, tan
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.jdp import read_jdp
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_curved_part_roundtrip import bounds_xy, guard
from test_jdp_dxf_rectangle import composite, dxf_rows
from test_jdp_preflight import drawing

JDP, DXF, SHIFTED = "rounded.jdp", "rounded.dxf", "rounded-shifted.dxf"
LAYER = "OUTLINE"
PROJECT, AUDIT = "rounded.cad.json", "rounded.cam-audit.json"
SPEC = dict(mode="closed_profile", compensation="outside", direction="clockwise",
            tool_diameter_mm=4, work_origin_mm=[-30, -20], depth_mm=2.5, max_stepdown_mm=1,
            safety_z_mm=5, stock_bounds_mm=[-5, -5, 105, 65])
DEPTHS = (-1, -2, -2.5)
CAM_BOUNDARY = (-2, -2, 102, 62)
POSITION_DELTA_MM = 0.00001
ANGLE_DELTA_DEG = 0.00002

# Analytic design independent of toolpath implementation: origin at the lower
# left of the part, plus 2 mm to the outside. R5 corner centers do not move.
XY = ((5, -2), (95, -2), (102, 5), (102, 55), (95, 62), (5, 62), (-2, 55), (-2, 5))
CENTERS = {1: (95, 5), 3: (95, 55), 5: (5, 55), 7: (5, 5)}
CUT_LENGTH = 280 + 14 * pi  # two 90 mm sides, two 50 mm sides, complete R7 circumference


def write_fixtures(folder: Path) -> None:
    """Each positive format is authored separately; only the negative file is translated."""
    (folder / JDP).write_bytes(drawing([(LAYER, [composite()])])[0])
    for name, x in ((DXF, -30), (SHIFTED, -29.75)):
        doc = ezdxf.new("R12")
        doc.layers.new(LAYER, dxfattribs={"color": 2})
        doc.modelspace().add_polyline2d(dxf_rows(x=x), format="xyb", close=True, dxfattribs={"layer": LAYER})
        doc.saveas(folder / name)


def assert_level(test, layer, preview_path, rows, depth):
    motion = ["approach"] + ["cut"] * 8 + ["retract"]
    test.assertEqual([row["row_index"] for row in rows], list(range(10)))
    test.assertEqual([row["motion"] for row in rows], motion)
    test.assertEqual((layer["z_mm"], layer["closed"], layer["side"], layer["role"]),
                     (depth, True, "outside", "outer"))
    test.assertEqual(rows[0]["start_mm"][2], 5)
    test.assertEqual(rows[-1]["end_mm"], rows[0]["start_mm"])
    test.assertEqual(rows[0]["start_mm"][:2], rows[0]["end_mm"][:2])
    test.assertEqual(rows[-1]["start_mm"][:2], rows[-1]["end_mm"][:2])
    test.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(rows, rows[1:])))
    test.assertEqual([row["end_mm"][2] for row in rows[:-1]], [depth] * 9)
    test.assertAlmostEqual(layer["cut_length_mm"], CUT_LENGTH, delta=POSITION_DELTA_MM)
    for value, want in zip(bounds_xy(preview_path["bounds_mm"]), CAM_BOUNDARY, strict=True):
        test.assertAlmostEqual(value, want, delta=POSITION_DELTA_MM)
    test.assertTrue(preview_path["centerline"]["closed"])

    # Find the first of the eight unique tangent points, then walk backwards
    # over their analytic sequence. No assumption about arbitrary path start.
    index = min(range(8), key=lambda i: dist(rows[1]["start_mm"][:2], XY[i]))
    chosen = {}
    for row in rows[1:-1]:
        edge = (index - 1) % 8
        test.assertLessEqual(dist(row["start_mm"], (*XY[index], depth)), POSITION_DELTA_MM)
        test.assertLessEqual(dist(row["end_mm"], (*XY[edge], depth)), POSITION_DELTA_MM)
        if edge in CENTERS:
            test.assertEqual(row["geometry"], "arc")
            test.assertLessEqual(dist(row["center_mm"], (*CENTERS[edge], depth)), POSITION_DELTA_MM)
            test.assertAlmostEqual(row["radius_mm"], 7, delta=POSITION_DELTA_MM)
            test.assertAlmostEqual(row["sweep_deg"], -90, delta=ANGLE_DELTA_DEG)
        else:
            test.assertEqual(row["geometry"], "line")
            test.assertNotIn("radius_mm", row)
        chosen[edge] = {k: v for k, v in row.items() if k != "row_index"}
        index = edge
    test.assertEqual(set(chosen), set(range(8)))
    return chosen


async def exercise_roundtrip(test, request_jdp, workspace_jdp, request_dxf, workspace_dxf):
    async def ok(request, name, **fields):
        reply = await request(name, **fields)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    test.assertNotEqual(workspace_jdp, workspace_dxf)
    write_fixtures(workspace_jdp)
    (workspace_dxf / DXF).write_bytes((workspace_jdp / DXF).read_bytes())
    fixtures = tuple((root / name, (root / name).read_bytes()) for root, names in
                     ((workspace_jdp, (JDP, DXF, SHIFTED)), (workspace_dxf, (DXF,))) for name in names)

    # The comparison is a gate for this regression, not a new limitation on
    # ordinary standalone design import. Never import the shifted substitute.
    state = await ok(request_jdp, "get_document")
    probe = dict(jdp_path=JDP, jdp_layer=LAYER, dxf_layer=LAYER, dxf_source_unit="mm",
                 tolerance_mm=POSITION_DELTA_MM)
    bad = await ok(request_jdp, "compare_jdp_dxf_rounded_rectangle", dxf_path=SHIFTED, **probe)
    test.assertEqual(bad["status"], "outside_tolerance")
    test.assertEqual(bad["jdp_bounds_mm"]["width"], bad["dxf_bounds_mm"]["width"])
    test.assertEqual(bad["segments"][0]["deviation_bound_mm"], 0.25)
    good = await ok(request_jdp, "compare_jdp_dxf_rounded_rectangle", dxf_path=DXF, **probe)
    test.assertEqual(good["status"], "within_tolerance")
    test.assertEqual(await ok(request_jdp, "get_document"), state)
    test.assertFalse((workspace_jdp / PROJECT).exists())
    test.assertFalse((workspace_jdp / AUDIT).exists())

    async def run(request, workspace, source, family):
        initial = await ok(request, "get_document")
        test.assertEqual(initial["entity_count"], 0)
        imported = await ok(request, "import_" + family, path=source, source_unit="mm", **guard(initial))
        test.assertEqual((imported["units"], imported["entity_count"]), ("mm", 1))
        test.assertEqual((await ok(request, "get_selection", document_id=imported["document_id"]))["count"], 0)
        entity, = (await ok(request, "list_entities", layer=LAYER, **guard(imported)))["entities"]
        job = dict(entity_ids=[entity["id"]], spec=SPEC, **guard(imported))
        preview = await ok(request, "cam_preview", **job)
        test.assertEqual((preview["scope"], preview["units"], preview["parameters"]["direction"]),
                         ("offline_preview_only", "mm", "clockwise"))
        test.assertEqual([level["z_mm"] for level in preview["levels"]], list(DEPTHS))
        opts = job | {"plan_hash": preview["plan_hash"]}

        receipt = await ok(request, "cam_export_audit_json", output_path=AUDIT, **opts)
        data = (workspace / AUDIT).read_bytes()
        expected_sha = sha256(data).hexdigest()
        test.assertEqual(receipt["sha256"], expected_sha)
        report = json.loads(data)
        test.assertEqual((report["scope"], report["work_origin_mm"], report["plan_hash"]),
                         ("offline_preview_only", [-30, -20], preview["plan_hash"]))
        test.assertEqual((report["row_count"], receipt["row_count"]), (30, 30))
        test.assertEqual(len(report["levels"]), 3)
        verified = await ok(request, "cam_verify_audit_json", path=AUDIT, expected_sha256=expected_sha)
        test.assertEqual((verified["sha256_matches"], verified["row_count"]), (True, 30))

        audited = []
        last = None
        for i, (depth, group, report_level) in enumerate(zip(DEPTHS, preview["levels"], report["levels"], strict=True)):
            path, = group["paths"]
            saved_path, = report_level["paths"]
            test.assertEqual(report_level["z_mm"], depth)
            rows = []
            for offset, next_offset in ((0, 4), (4, 8), (8, None)):
                page = await ok(request, "cam_audit", level_index=i, path_index=0, offset=offset, limit=4, **opts)
                test.assertEqual((page["offset"], page["total_rows"], page["entity_id"]), (offset, 10, entity["id"]))
                test.assertEqual(page["next_offset"], next_offset)
                rows.extend(page["rows"])
            test.assertEqual(rows, saved_path["rows"])
            if last is not None:
                test.assertEqual(rows[0]["start_mm"], last)
            last = rows[-1]["end_mm"]
            audited.append(assert_level(test, page, path, rows, depth))

        test.assertEqual(await ok(request, "get_document"), imported)
        test.assertEqual((await ok(request, "cam_list", document_id=imported["document_id"]))["operations"], [])
        op = await ok(request, "cam_commit", request_id=f"rounded-085-{family}", **opts)
        saved = await ok(request, "save_project_as", path=PROJECT, **guard(await ok(request, "get_document")))
        reopened = await ok(request, "open_project", path=PROJECT, **guard(saved))
        recovered = await ok(request, "cam_get", document_id=reopened["document_id"], operation_id=op["operation_id"])
        test.assertFalse(recovered["stale"])
        test.assertEqual(recovered["preview"]["levels"], preview["levels"])
        test.assertEqual((workspace / AUDIT).read_bytes(), data)
        return preview["document_id"], audited

    first, jdp_levels = await run(request_jdp, workspace_jdp, JDP, "jdp")
    second, r12_levels = await run(request_dxf, workspace_dxf, DXF, "dxf")
    test.assertNotEqual(first, second)
    for geometry_jdp, geometry_dxf in zip(jdp_levels, r12_levels, strict=True):
        for key in range(8):
            a, b = geometry_jdp[key], geometry_dxf[key]
            test.assertEqual((a["geometry"], a["motion"]), (b["geometry"], b["motion"]))
            for field in ("start_mm", "end_mm") + (("center_mm",) if a["geometry"] == "arc" else ()):
                test.assertLessEqual(dist(a[field], b[field]), POSITION_DELTA_MM)
            if a["geometry"] == "arc":
                test.assertAlmostEqual(a["radius_mm"], b["radius_mm"], delta=POSITION_DELTA_MM)
                test.assertAlmostEqual(a["sweep_deg"], b["sweep_deg"], delta=ANGLE_DELTA_DEG)
    for path, original in fixtures:
        test.assertEqual(path.read_bytes(), original)


class JdpRoundedCamRoundtripTests(unittest.TestCase):
    def test_exact_cardinal_decode_does_not_snap_real_edits(self):
        with TemporaryDirectory() as folder:
            path = Path(folder, JDP)
            # Explicit clockwise reversal and shifted first segment both retain exact joins.
            clean = drawing([(LAYER, [composite(reverse=True, rotate=3)])])[0]
            path.write_bytes(clean)
            geometry = read_jdp(path).entities[0].geometry
            self.assertTrue(geometry.closed)
            self.assertEqual({vertex.xy for vertex in geometry.vertices},
                             {(-25, -20), (65, -20), (70, -15), (70, 35),
                              (65, 40), (-25, 40), (-30, 35), (-30, -15)})
            self.assertEqual([v.bulge for v in geometry.vertices if v.bulge], [tan(-pi/8)] * 4)
            self.assertEqual(path.read_bytes(), clean)
            for changes in ({"line_shortening": 0.00025}, {"wrong_center": 0.00025},
                            {"wrong_angle": 5e-5}):
                with self.subTest(changes=changes):
                    raw = drawing([(LAYER, [composite(**changes)])])[0]
                    path.write_bytes(raw)
                    shape = read_jdp(path).entities[0].geometry
                    self.assertNotEqual([v.bulge for v in shape.vertices if v.bulge], [tan(pi/8)] * 4)
                    self.assertEqual(path.read_bytes(), raw)

    def test_two_independent_workspaces_share_the_same_offline_toolpath(self):
        with TemporaryDirectory() as a, TemporaryDirectory() as b:
            workspaces = (Path(a).resolve(), Path(b).resolve())
            commands = {ws: Commands() for ws in workspaces}
            servers = [make_server(ws) for ws in workspaces]

            def dispatch(ws, tool, fields):
                try:
                    return {"ok": True, "result": commands[ws].call_local(tool, fields, ws)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(server, tool, **fields):
                return (await server.call_tool(tool, fields)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_roundtrip(self, partial(request, servers[0]), workspaces[0],
                                                partial(request, servers[1]), workspaces[1]))
