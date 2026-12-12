"""Verify a synthetic open drawing becomes the same analytic offline engraving path."""

import asyncio
from functools import partial
from hashlib import sha256
import json
from math import cos, dist, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_curved_part_roundtrip import guard
from test_jdp_dxf_open_chain import composite, dxf_rows
from test_jdp_preflight import drawing

JDP, DXF, SHIFT, LONG = "trace-source.jdp", "trace-source.dxf", "trace-shift.dxf", "trace-long.dxf"
JDP_LAYER, DXF_LAYER = "JDP_TRACE", "R12_TRACE"
PROJECT, AUDIT = "trace.cad.json", "trace.cam-audit.json"
TRANSFER = "from-jdp.cam-audit.json"
ORIGIN = [-30, -22]
DEPTHS = [-1, -2, -2.5]
Z_SAFE = 5
XY_TOL = 0.00001
ANGLE_TOL = 0.00002
SPEC = dict(mode="on_line", compensation="none", tool_diameter_mm=2,
            work_origin_mm=ORIGIN, depth_mm=2.5, max_stepdown_mm=1, safety_z_mm=Z_SAFE,
            stock_bounds_mm=[-8, -5, 42, 18])

# Independent analytic result, not the reader's or CAM's computed output:
# absolute center (-20, -15), endpoints (-35, -24) and (8, -8), 20° CCW at R10.
CENTER = (10, 7)
XY = ((-5, -2), (10 + 10*cos(radians(10)), 7 - 10*sin(radians(10))),
      (10 + 10*cos(radians(10)), 7 + 10*sin(radians(10))), (38, 14))
LENGTH = dist(XY[0], XY[1]) + 10*radians(20) + dist(XY[2], XY[3])


def _write_sources(a: Path, b: Path) -> dict[Path, bytes]:
    (a / JDP).write_bytes(drawing([(JDP_LAYER, [composite()])])[0])
    for name, variant in ((DXF, {}), (SHIFT, {"shift": 0.25}), (LONG, {"sweep": -340})):
        dxf = ezdxf.new("R12")
        dxf.layers.new(DXF_LAYER, dxfattribs={"color": 2})
        dxf.modelspace().add_polyline2d(dxf_rows(**variant), format="xyb",
                                       dxfattribs={"layer": DXF_LAYER})
        dxf.saveas(a / name)
    (b / DXF).write_bytes((a / DXF).read_bytes())
    return {root / name: (root / name).read_bytes()
            for root, names in ((a, (JDP, DXF, SHIFT, LONG)), (b, (DXF,))) for name in names}


def _check_level(test, rows, z, i):
    moves = (["travel"] if i else []) + ["approach", "cut", "cut", "cut", "retract"]
    test.assertEqual([r["motion"] for r in rows], moves)
    test.assertEqual([r["row_index"] for r in rows], list(range(len(moves))))
    test.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(rows, rows[1:])))
    # Noncutting actions are checked in absolute analytic work coordinates.
    expected = ([((*XY[-1], Z_SAFE), (*XY[0], Z_SAFE))] if i else []) + [
        ((*XY[0], Z_SAFE), (*XY[0], z)),
        *(((*a, z), (*b, z)) for a, b in zip(XY, XY[1:])),
        ((*XY[-1], z), (*XY[-1], Z_SAFE)),
    ]
    test.assertEqual([r["geometry"] for r in rows],
                     ["line"] * (int(bool(i)) + 1) + ["line", "arc", "line", "line"])
    for row, (start, end) in zip(rows, expected, strict=True):
        test.assertLessEqual(dist(row["start_mm"], start), XY_TOL)
        test.assertLessEqual(dist(row["end_mm"], end), XY_TOL)
        test.assertEqual([row["start_mm"][2], row["end_mm"][2]], [start[2], end[2]])
        if row["geometry"] == "arc":
            test.assertLessEqual(dist(row["center_mm"], (*CENTER, z)), XY_TOL)
            test.assertAlmostEqual(row["radius_mm"], 10, delta=XY_TOL)
            test.assertAlmostEqual(row["sweep_deg"], 20, delta=ANGLE_TOL)


async def exercise_open_cam_roundtrip(test, req_a, ws_a, req_b, ws_b):
    async def ok(request, tool, **kwargs):
        result = await request(tool, **kwargs)
        test.assertTrue(result["ok"], result)
        return result["result"]

    async def rejects(request, code, tool, **kwargs):
        result = await request(tool, **kwargs)
        test.assertFalse(result["ok"], result)
        test.assertEqual(result["error"]["code"], code)
        test.assertNotIn("result", result)

    test.assertNotEqual(ws_a, ws_b)
    source_bytes = _write_sources(ws_a, ws_b)
    initial_a = await ok(req_a, "get_document")
    initial_b = await ok(req_b, "get_document")
    fields = dict(jdp_path=JDP, jdp_layer=JDP_LAYER, dxf_layer=DXF_LAYER,
                  tolerance_mm=XY_TOL, dxf_source_unit="mm")
    for dxf, first in ((SHIFT, 1), (LONG, 2)):
        comparison = await ok(req_a, "compare_jdp_dxf_open_line_arc_chain", dxf_path=dxf, **fields)
        test.assertFalse(comparison["within_tolerance"])
        test.assertEqual(comparison["first_excess_segment"], first)
    comparison = await ok(req_a, "compare_jdp_dxf_open_line_arc_chain", dxf_path=DXF, **fields)
    test.assertTrue(comparison["within_tolerance"])
    test.assertFalse(comparison["dxf_reversed"])
    test.assertEqual(await ok(req_a, "get_document"), initial_a)
    test.assertEqual(await ok(req_b, "get_document"), initial_b)

    async def draw(request, workspace, initial, family, name, layer):
        test.assertEqual(initial["entity_count"], 0)
        imported = await ok(request, "import_" + family, path=name, source_unit="mm", **guard(initial))
        test.assertEqual((imported["entity_count"], imported["units"]), (1, "mm"))
        selection = await ok(request, "get_selection", document_id=imported["document_id"])
        test.assertEqual(selection["count"], 0)
        entity, = (await ok(request, "list_entities", layer=layer, **guard(imported)))["entities"]
        job = dict(entity_ids=[entity["id"]], spec=SPEC, **guard(imported))
        await rejects(request, "OUT_OF_BOUNDS", "cam_preview",
                      **(job | {"spec": SPEC | {"stock_bounds_mm": [-8, -5, 37.9, 18]}}))
        preview = await ok(request, "cam_preview", **job)
        test.assertEqual((preview["scope"], preview["units"], preview["parameters"]["mode"]),
                         ("offline_preview_only", "mm", "on_line"))
        test.assertEqual(preview["parameters"]["work_origin_mm"], ORIGIN)
        test.assertEqual([s["z_mm"] for s in preview["levels"]], DEPTHS)
        proof = job | {"plan_hash": preview["plan_hash"]}
        await rejects(request, "PREVIEW_MISMATCH", "cam_audit", level_index=0, path_index=0,
                      **(proof | {"plan_hash": "0"*64}))
        report_receipt = await ok(request, "cam_export_audit_json", output_path=AUDIT, **proof)
        contents = (workspace / AUDIT).read_bytes()
        digest = sha256(contents).hexdigest()
        report = json.loads(contents)
        test.assertEqual((report_receipt["sha256"], report_receipt["row_count"]), (digest, 17))
        test.assertEqual((report["scope"], report["work_origin_mm"], report["row_count"], report["plan_hash"]),
                         ("offline_preview_only", ORIGIN, 17, preview["plan_hash"]))
        for i, (z, group, audit_group) in enumerate(zip(DEPTHS, preview["levels"], report["levels"], strict=True)):
            path, = group["paths"]
            audit_path, = audit_group["paths"]
            test.assertEqual((path["role"], path["side"], path["closed"]), ("centerline", "none", False))
            test.assertFalse(path["centerline"]["closed"])
            test.assertEqual(audit_group["z_mm"], z)
            rows = []
            total = 5 + int(bool(i))
            for offset in range(0, total, 2):
                page = await ok(request, "cam_audit", level_index=i, path_index=0,
                                offset=offset, limit=2, **proof)
                test.assertEqual((page["entity_id"], page["total_rows"], page["offset"]),
                                 (entity["id"], total, offset))
                test.assertEqual(page["next_offset"], offset+2 if offset+2 < total else None)
                test.assertAlmostEqual(page["cut_length_mm"], LENGTH, delta=XY_TOL)
                rows.extend(page["rows"])
            test.assertEqual(rows, audit_path["rows"])
            _check_level(test, rows, z, i)

        verified = await ok(request, "cam_verify_audit_json", path=AUDIT, expected_sha256=digest)
        test.assertEqual((verified["sha256_matches"], verified["row_count"]), (True, 17))
        test.assertEqual(await ok(request, "get_document"), imported)
        test.assertEqual((await ok(request, "cam_list", document_id=imported["document_id"]))["operations"], [])
        saved_op = await ok(request, "cam_commit", request_id=f"open-trace-089-{family}", **proof)
        saved = await ok(request, "save_project_as", path=PROJECT,
                         **guard(await ok(request, "get_document")))
        reopened = await ok(request, "open_project", path=PROJECT, **guard(saved))
        saved_item = await ok(request, "cam_get", document_id=reopened["document_id"],
                              operation_id=saved_op["operation_id"])
        test.assertFalse(saved_item["stale"])
        test.assertEqual(saved_item["preview"]["levels"], preview["levels"])
        test.assertEqual(saved_item["preview"]["parameters"], preview["parameters"])
        test.assertEqual((workspace / AUDIT).read_bytes(), contents)
        return imported["document_id"], contents, digest

    a_id, jdp_report, digest = await draw(req_a, ws_a, initial_a, "jdp", JDP, JDP_LAYER)
    # An independent blank workspace does not have the source JDP or its CAD project.
    test.assertFalse((ws_b / JDP).exists())
    test.assertFalse((ws_b / PROJECT).exists())
    (ws_b / TRANSFER).write_bytes(jdp_report)
    readback = await ok(req_b, "cam_verify_audit_json", path=TRANSFER, expected_sha256=digest)
    test.assertEqual((readback["sha256_matches"], readback["row_count"]), (True, 17))
    test.assertEqual(await ok(req_b, "get_document"), initial_b)
    b_id, _, _ = await draw(req_b, ws_b, initial_b, "dxf", DXF, DXF_LAYER)
    test.assertNotEqual(a_id, b_id)
    for path, original in source_bytes.items():
        test.assertEqual(path.read_bytes(), original)


class JdpOpenCamRoundtripTests(unittest.TestCase):
    def test_open_trace_is_preserved_in_both_offline_cam_workspaces(self):
        with TemporaryDirectory() as a, TemporaryDirectory() as b:
            workspaces = Path(a).resolve(), Path(b).resolve()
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
                asyncio.run(exercise_open_cam_roundtrip(self, partial(request, servers[0]), workspaces[0],
                                                         partial(request, servers[1]), workspaces[1]))
