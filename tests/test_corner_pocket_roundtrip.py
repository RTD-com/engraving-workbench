"""The corner pocket workflow, using only a synthetic exchange drawing."""

import asyncio
from hashlib import sha256
import json
from math import sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_notched_pocket_roundtrip import guard, segment_gap

SOURCE = "corner-60x40.dxf"
OPEN = "corner-open.dxf"
NARROW = "corner-narrow.dxf"
PROJECT = "corner-checked.cad.json"
REPORT = "corner-review.cam-audit.json"
OUT = "corner-geometry-r12.dxf"
# Deliberately clockwise and translated, with the starting point off the lower edge.
OUTLINE = ((100, 10), (125, 10), (125, -10), (160, -10), (160, -30), (100, -30))
MARK = ((104, -24), (108, -21))
SPEC = dict(mode="corner_pocket", tool_diameter_mm=4, stepover_mm=3, depth_mm=2.5,
            max_stepdown_mm=1, safety_z_mm=6, work_origin_mm=[110, -25],
            stock_bounds_mm=[-10, -5, 50, 35])


def write_corner(path, closed, arm_mm):
    doc = ezdxf.new("R12")
    doc.layers.new("CUTOUT", dxfattribs={"color": 3})
    doc.layers.new("NOTE", dxfattribs={"color": 4})
    doc.modelspace().add_polyline2d([(100 + arm_mm if x == 125 else x, y) for x, y in OUTLINE],
                                    close=closed, dxfattribs={"layer": "CUTOUT"})
    doc.modelspace().add_line(*MARK, dxfattribs={"layer": "NOTE"})
    doc.saveas(path)


async def exercise_corner_roundtrip(test, request, workspace):
    async def ok(tool, **fields):
        result = await request(tool, **fields)
        test.assertTrue(result["ok"], result)
        return result["result"]

    async def reject(code, tool, **fields):
        result = await request(tool, **fields)
        test.assertFalse(result["ok"], result)
        test.assertEqual(result["error"]["code"], code, result)

    initial_files = {f.name for f in workspace.iterdir()}
    for name, closed, arm in ((SOURCE, True, 25), (OPEN, False, 25), (NARROW, True, 4)):
        write_corner(workspace / name, closed, arm)
    immutable = {name: (workspace / name).read_bytes() for name in (SOURCE, OPEN, NARROW)}

    def unchanged():
        test.assertEqual({f.name for f in workspace.iterdir()}, initial_files | set(immutable))
        for name, data in immutable.items():
            test.assertEqual((workspace / name).read_bytes(), data, name)

    async def load(name):
        before = await ok("get_document")
        preflight = await ok("preflight_dxf", path=name, source_unit="mm")
        test.assertTrue(preflight["ready_to_import"], preflight)
        test.assertEqual((preflight["dxf_version"], preflight["units"]["source"],
                          preflight["units"]["scale_to_mm"]), ("AC1009", "explicit", 1))
        test.assertEqual({p["name"]: p["count"] for p in preflight["layers"]}, {"CUTOUT": 1, "NOTE": 1})
        test.assertEqual(await ok("get_document"), before)
        doc = await ok("import_dxf", path=name, source_unit="mm", **guard(before))
        test.assertEqual((doc["units"], doc["entity_count"]), ("mm", 2))
        test.assertEqual((await ok("get_selection", document_id=doc["document_id"]))["count"], 0)
        boundary, = (await ok("list_entities", layer="CUTOUT", **guard(doc)))["entities"]
        mark, = (await ok("list_entities", layer="NOTE", **guard(doc)))["entities"]
        test.assertNotEqual(boundary["id"], mark["id"])
        return doc, boundary["id"], mark["id"]

    before = await ok("get_document")
    missing = await ok("preflight_dxf", path=SOURCE)
    test.assertEqual(missing["units"]["error"]["code"], "UNIT_REQUIRED")
    await reject("UNIT_REQUIRED", "import_dxf", path=SOURCE, **guard(before))
    test.assertEqual(await ok("get_document"), before)
    unchanged()

    doc, border, mark = await load(SOURCE)
    geometry = await ok("get_entity", document_id=doc["document_id"], entity_id=border)
    test.assertEqual((geometry["closed"], geometry["vertices"]), (True, [[*p, 0] for p in OUTLINE]))
    args = dict(entity_ids=[border], spec=SPEC, **guard(doc))
    await reject("CORNER_POCKET_SELECTION", "cam_preview", **(args | {"entity_ids": [border, mark]}))
    preview = await ok("cam_preview", **args)
    test.assertEqual((preview["verification"], preview["scope"]), ("analytic_2d_corner_pocket_clearance",
                                                                   "offline_preview_only"))
    test.assertEqual([level["z_mm"] for level in preview["levels"]], [-1, -2, -2.5])
    bound = args | {"plan_hash": preview["plan_hash"]}
    await reject("PREVIEW_MISMATCH", "cam_export_audit_json", output_path=REPORT,
                 **(bound | {"plan_hash": "0" * 64}))
    unchanged()

    receipt = await ok("cam_export_audit_json", output_path=REPORT, **bound)
    immutable[REPORT] = (workspace / REPORT).read_bytes()
    report = json.loads(immutable[REPORT])
    test.assertEqual((report["plan_hash"], report["work_origin_mm"], report["mode"]),
                     (bound["plan_hash"], [110, -25], "corner_pocket"))
    verified = await ok("cam_verify_audit_json", path=REPORT, expected_sha256=receipt["sha256"])
    test.assertEqual(verified["sha256"], sha256(immutable[REPORT]).hexdigest())
    test.assertTrue(verified["sha256_matches"])
    test.assertFalse((await ok("cam_verify_audit_json", path=REPORT, expected_sha256="0" * 64))["sha256_matches"])
    test.assertEqual((verified["level_count"], verified["row_count"]), (3, receipt["row_count"]))

    preceding = None
    edges = tuple(zip(OUTLINE, OUTLINE[1:] + OUTLINE[:1], strict=True))
    for i, level in enumerate(report["levels"]):
        test.assertEqual(level["z_mm"], preview["levels"][i]["z_mm"])
        y_values = []
        for j, path in enumerate(level["paths"]):
            head = await ok("cam_audit", **bound, path_index=j, level_index=i, limit=2)
            tail = await ok("cam_audit", **bound, path_index=j, level_index=i, offset=head["next_offset"])
            test.assertIsNone(tail["next_offset"])
            rows = head["rows"] + tail["rows"]
            test.assertEqual(path["rows"], rows)
            test.assertEqual((path["entity_id"], path["role"], path["closed"]), (border, "pocket_scan", False))
            for row in rows:
                if preceding is not None:
                    test.assertEqual(preceding, row["start_mm"])
                preceding = row["end_mm"]
                if row["motion"] == "travel":
                    test.assertEqual((row["start_mm"][2], row["end_mm"][2]), (6, 6))
            cut, = [row for row in rows if row["motion"] == "cut"]
            x0, y, z = cut["start_mm"]
            x1, y1, z1 = cut["end_mm"]
            test.assertEqual((y1, z, z1), (y, level["z_mm"], level["z_mm"]))
            left, right = sorted((x0, x1))
            # The top-right notch begins at work (15, 15). Outside the
            # straight sides, the cutter clears its lower-left corner at R2.
            if y <= 13:
                expected_right = 48
            elif y >= 15:
                expected_right = 13
            else:
                expected_right = 15 - sqrt(4 - (15-y)**2)
            test.assertAlmostEqual(left, -8, places=5)
            test.assertAlmostEqual(right, expected_right, places=5)
            for edge in edges:
                test.assertGreaterEqual(segment_gap(left + 110, right + 110, y - 25, edge), 2)
            y_values.append(y)
        test.assertTrue(min(y_values) < 13 < 15 < max(y_values))
        test.assertTrue(all(0 < b - a <= 3 for a, b in zip(y_values, y_values[1:])))
    test.assertEqual(await ok("get_document"), doc)
    test.assertEqual((await ok("cam_list", document_id=doc["document_id"]))["operations"], [])
    await reject("OUTPUT_EXISTS", "cam_export_audit_json", output_path=REPORT, **bound)
    unchanged()

    saved = await ok("cam_commit", **bound, request_id="corner-checked")
    state = await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    immutable[PROJECT] = (workspace / PROJECT).read_bytes()
    stored, = json.loads(immutable[PROJECT])["cam_operations"]
    test.assertEqual((stored["id"], stored["plan_hash"], stored["entity_ids"]),
                     (saved["operation_id"], bound["plan_hash"], [border]))
    reopened = await ok("open_project", path=PROJECT, **guard(state))
    after = await ok("cam_get", document_id=reopened["document_id"], operation_id=saved["operation_id"])
    test.assertFalse(after["stale"])
    test.assertEqual(after["entity_ids"], [border])
    test.assertEqual(after["preview"]["levels"], preview["levels"])
    test.assertEqual(await ok("get_entity", document_id=reopened["document_id"], entity_id=border), geometry)
    reopened_args = bound | guard(reopened)
    await reject("PREVIEW_MISMATCH", "cam_audit", **reopened_args, level_index=0, path_index=0)
    replay = await ok("cam_commit", **reopened_args, request_id="corner-checked")
    test.assertEqual((replay["replayed"], replay["operation_id"]), (True, saved["operation_id"]))
    test.assertEqual(len((await ok("cam_list", document_id=reopened["document_id"]))["operations"]), 1)
    await ok("export_dxf", path=OUT, **guard(reopened))
    immutable[OUT] = (workspace / OUT).read_bytes()
    await reject("OUTPUT_EXISTS", "export_dxf", path=OUT, **guard(reopened))
    out = ezdxf.readfile(workspace / OUT)
    test.assertEqual(out.dxfversion, "AC1009")
    ring, note = out.modelspace()
    test.assertEqual((ring.dxftype(), ring.dxf.layer, ring.is_closed), ("POLYLINE", "CUTOUT", True))
    test.assertEqual([tuple(v.dxf.location) for v in ring.vertices], [(*p, 0) for p in OUTLINE])
    test.assertEqual((note.dxftype(), note.dxf.layer), ("LINE", "NOTE"))
    test.assertEqual((tuple(note.dxf.start), tuple(note.dxf.end)), tuple((*p, 0) for p in MARK))
    unchanged()

    for name, code in ((OPEN, "CORNER_POCKET_REQUIRED"), (NARROW, "POCKET_CLEARANCE")):
        invalid, bad_border, _ = await load(name)
        bad = {"entity_ids": [bad_border], "spec": SPEC, **guard(invalid)}
        await reject(code, "cam_preview", **bad)
        await reject(code, "cam_export_audit_json", **bad, plan_hash=bound["plan_hash"],
                     output_path="invalid.cam-audit.json")
        await reject(code, "cam_commit", **bad, plan_hash=bound["plan_hash"], request_id="must-not-save")
        test.assertEqual(await ok("get_document"), invalid)
        test.assertEqual((await ok("cam_list", document_id=invalid["document_id"]))["operations"], [])
        unchanged()


class CornerPocketRoundtripTests(unittest.TestCase):
    def test_dxf_corner_pocket_roundtrip_through_mcp(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            server, commands = make_server(workspace), Commands()

            def dispatch(ws, tool, fields):
                try:
                    return {"ok": True, "result": commands.call_local(tool, fields, ws)}
                except WorkbenchError as exc:
                    return error_reply(exc.code, str(exc))

            async def request(tool, **fields):
                return (await server.call_tool(tool, fields)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_corner_roundtrip(self, request, workspace))
