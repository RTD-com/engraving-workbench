"""Independent sizes for a synthetic JDP drawing through offline CAM and R12."""

import asyncio
from hashlib import sha256
import json
from math import hypot, pi, tau
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_curved_part_roundtrip import bounds_xy, guard
from test_jdp_preflight import drawing, unknown_composite
from test_oval_part_roundtrip import geometry_metrics

SOURCE = "jdp-plate.jdp"
TAIL = "jdp-plate-tail.jdp"
UNKNOWN = "jdp-plate-unknown.jdp"
BASELINE = "jdp-plate-prior.cad.json"
GEOMETRY_PROJECT = "jdp-plate-geometry.cad.json"
PROJECT = "jdp-plate.cad.json"
AUDIT = "jdp-plate.cam-audit.json"
OUTPUT = "jdp-plate-r12.dxf"
FRAME = ((10, 5), (90, 5), (90, 55), (10, 55))
HOLES = (((30, 20), 5), ((70, 35), 8))
MARK = ((14, 44), (17, 48))

# Independent calculation: subtract (10,5); radii reduced by 2 inside,
# straight sides move out by 2 and corners are four R2 quadrants.
CAM_HOLES = (((20, 15), 3), ((60, 30), 6))
CAM_CORNERS = {(0, 0), (80, 0), (80, 50), (0, 50)}
CAM_FRAME_BOUNDS = (-2, -2, 82, 52)
DEPTHS = (-1, -2, -2.5)
SPEC = {
    "mode": "closed_profile", "compensation": "auto", "tool_diameter_mm": 4,
    "work_origin_mm": [10, 5], "depth_mm": 2.5, "max_stepdown_mm": 1,
    "safety_z_mm": 5, "stock_bounds_mm": [-5, -5, 85, 55],
}


def synthesize_plate(workspace):
    path = FRAME[1:] + FRAME[:1]
    closed = pack("<II", 1, 4) + b"".join(
        pack("<HHffHffH", 1, 2, *a, 0, *b, 0) for a, b in zip(FRAME, path, strict=True)
    )
    layers = [
        ("OUTLINE", [(1, closed)]),
        ("HOLES", [(3, pack("<5f", *center, radius, 0, tau)) for center, radius in HOLES]),
        ("MARK", [(1, pack("<IIHHffHffH", 0, 1, 1, 2, *MARK[0], 0, *MARK[1], 0))]),
    ]
    raw = {
        SOURCE: drawing(layers)[0],
        TAIL: drawing(layers, [(17, 3)])[0],
        UNKNOWN: drawing(layers[:-1] + [("MARK", [(1, unknown_composite())])])[0],
    }
    for name, data in raw.items():
        (workspace / name).write_bytes(data)
    return raw


def assert_audit(test, preview, audit, frame_id, hole_ids):
    test.assertEqual([lev["z_mm"] for lev in preview["levels"]], list(DEPTHS))
    test.assertEqual([lev["z_mm"] for lev in audit["levels"]], list(DEPTHS))
    order = [(hid, "hole") for hid in hole_ids] + [(frame_id, "outer")]
    sizes = dict(zip(hole_ids, CAM_HOLES, strict=True))
    previous, row_count = None, 0
    for depth, group, level in zip(DEPTHS, preview["levels"], audit["levels"], strict=True):
        test.assertEqual([(p["entity_id"], p["role"]) for p in group["paths"]], order)
        test.assertEqual([(p["entity_id"], p["role"]) for p in level["paths"]], order)
        for target, sample in zip(group["paths"], level["paths"], strict=True):
            rows = sample["rows"]
            row_count += len(rows)
            test.assertEqual([r["row_index"] for r in rows], list(range(sample["total_rows"])))
            if previous is not None:
                test.assertEqual(rows[0]["start_mm"], previous)
            previous = rows[-1]["end_mm"]
            test.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(rows, rows[1:])))
            cut = [r for r in rows if r["motion"] == "cut"]
            test.assertTrue(all(r["start_mm"][2] == r["end_mm"][2] == depth for r in cut))
            test.assertEqual(cut[0]["start_mm"], cut[-1]["end_mm"])
            length, bounds = geometry_metrics(cut)
            identity = sample["entity_id"]
            if identity == frame_id:
                arcs = [r for r in cut if r["geometry"] == "arc"]
                lines = [r for r in cut if r["geometry"] == "line"]
                test.assertEqual((len(cut), len(arcs), len(lines)), (8, 4, 4))
                test.assertEqual({tuple(r["center_mm"]) for r in arcs}, {(*xy, depth) for xy in CAM_CORNERS})
                for arc in arcs:
                    test.assertAlmostEqual(abs(arc["sweep_deg"]), 90, places=7)
                    test.assertAlmostEqual(arc["radius_mm"], 2, places=7)
                for measured, wanted in zip(sorted(hypot(
                    r["start_mm"][0] - r["end_mm"][0], r["start_mm"][1] - r["end_mm"][1]
                ) for r in lines), (50, 50, 80, 80), strict=True):
                    test.assertAlmostEqual(measured, wanted, places=7)
                expected_len, expected_bounds = 260 + 4 * pi, CAM_FRAME_BOUNDS
            else:
                (x, y), radius = sizes[identity]
                test.assertEqual((target["centerline"]["center"], target["centerline"]["radius"]), ([x, y], radius))
                test.assertEqual(len(cut), 2)
                for arc in cut:
                    test.assertEqual((arc["geometry"], arc["center_mm"], arc["radius_mm"]),
                                     ("arc", [x, y, depth], radius))
                    test.assertAlmostEqual(abs(arc["sweep_deg"]), 180, places=7)
                expected_len = 2 * pi * radius
                expected_bounds = (x - radius, y - radius, x + radius, y + radius)
            test.assertAlmostEqual(length, expected_len, places=7)
            test.assertAlmostEqual(sample["cut_length_mm"], expected_len, places=7)
            for a, b, want in zip(bounds, bounds_xy(target["bounds_mm"]), expected_bounds, strict=True):
                test.assertAlmostEqual(a, want, places=7)
                test.assertAlmostEqual(b, want, places=7)
    return row_count


async def exercise_jdp_plate(test, request, workspace):
    async def ok(name, **kwargs):
        reply = await request(name, **kwargs)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def refuses(code, name, **kwargs):
        reply = await request(name, **kwargs)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code)

    entries = {p.name for p in workspace.iterdir()}
    originals = synthesize_plate(workspace)
    await ok("create_line", start_mm=[0, 0], end_mm=[0, 1], **guard(await ok("get_document")))
    await ok("save_project_as", path=BASELINE, **guard(await ok("get_document")))
    old = await ok("get_document")
    originals[BASELINE] = (workspace / BASELINE).read_bytes()

    def untouched():
        for name, content in originals.items():
            test.assertEqual((workspace / name).read_bytes(), content)
        test.assertEqual({p.name for p in workspace.iterdir()}, entries | set(originals))

    for name, expected in ((TAIL, (4, 0, "declared_extra_objects")), (UNKNOWN, (3, 1, "blocked_object"))):
        trial = await ok("preflight_jdp", path=name)
        test.assertFalse(trial["importable"])
        test.assertEqual((trial["object_count"], trial["readable_count"], trial["blocked_count"]), (4, *expected[:2]))
        test.assertEqual([r["category"] for r in trial["issues"]], [expected[2]])
        await refuses("UNSUPPORTED_GEOMETRY", "import_jdp", path=name, **guard(old))
        test.assertEqual(await ok("get_document"), old)
        untouched()

    await ok("create_circle", center_mm=[1, 3], radius_mm=1, **guard(old))
    dirty = await ok("get_document")
    test.assertTrue(dirty["dirty"])
    preflight = await ok("preflight_jdp", path=SOURCE)
    test.assertTrue(preflight["importable"])
    test.assertEqual((preflight["jdp_version"], preflight["units"], preflight["object_count"],
                      preflight["readable_count"], preflight["blocked_count"]), ("0x5021", "mm", 4, 4, 0))
    test.assertEqual([(r["name"], r["object_count"]) for r in preflight["layers"]],
                     [("OUTLINE", 1), ("HOLES", 2), ("MARK", 1)])
    await refuses("UNSAVED_CHANGES", "import_jdp", path=SOURCE, **guard(dirty))
    test.assertEqual(await ok("get_document"), dirty)
    untouched()
    clean = await ok("undo", **guard(dirty))
    test.assertFalse(clean["dirty"])

    doc = await ok("import_jdp", path=SOURCE, **guard(clean))
    doc_id = doc["document_id"]
    test.assertEqual((doc["entity_count"], doc["units"]), (4, "mm"))
    test.assertNotEqual(doc_id, clean["document_id"])
    test.assertEqual((await ok("get_selection", document_id=doc_id))["count"], 0)
    frame, = (await ok("list_entities", layer="OUTLINE", **guard(doc)))["entities"]
    holes = (await ok("list_entities", layer="HOLES", **guard(doc)))["entities"]
    mark, = (await ok("list_entities", layer="MARK", **guard(doc)))["entities"]
    geometry = await ok("get_entity", document_id=doc_id, entity_id=frame["id"])
    test.assertTrue(geometry["closed"])
    test.assertEqual(geometry["vertices"], [[*xy, 0] for xy in FRAME])
    hole_ids = [e["id"] for e in holes]
    frame_id = frame["id"]
    for entity_id, (center, radius) in zip(hole_ids, HOLES, strict=True):
        shape = await ok("get_entity", document_id=doc_id, entity_id=entity_id)
        test.assertEqual((shape["center"], shape["radius"]), (list(center), radius))
    line = await ok("get_entity", document_id=doc_id, entity_id=mark["id"])
    test.assertFalse(line["closed"])
    test.assertEqual(line["vertices"], [[*xy, 0] for xy in MARK])

    ids_and_spec = dict(entity_ids=[frame_id, *hole_ids], spec=SPEC)
    direct_preview = await ok("cam_preview", **ids_and_spec, **guard(doc))
    # On this revision, direct JDP's integer zero bulges become floating-point
    # zero after the project reload. Normalize before saving an operation;
    # preview geometry itself must be identical on both sides.
    source_project = await ok("save_project_as", path=GEOMETRY_PROJECT, **guard(doc))
    originals[GEOMETRY_PROJECT] = (workspace / GEOMETRY_PROJECT).read_bytes()
    doc = await ok("open_project", path=GEOMETRY_PROJECT, **guard(source_project))
    doc_id = doc["document_id"]
    params = ids_and_spec | guard(doc)
    preview = await ok("cam_preview", **params)
    test.assertEqual(preview["levels"], direct_preview["levels"])
    ready = params | {"plan_hash": preview["plan_hash"]}
    receipt = await ok("cam_export_audit_json", output_path=AUDIT, **ready)
    originals[AUDIT] = (workspace / AUDIT).read_bytes()
    digest = sha256(originals[AUDIT]).hexdigest()
    test.assertEqual(receipt["sha256"], digest)
    audit = json.loads(originals[AUDIT])
    test.assertEqual((audit["scope"], audit["units"], audit["work_origin_mm"], audit["plan_hash"]),
                     ("offline_preview_only", "mm", [10, 5], preview["plan_hash"]))
    measured_count = assert_audit(test, preview, audit, frame_id, hole_ids)
    verified = await ok("cam_verify_audit_json", path=AUDIT, expected_sha256=digest)
    test.assertEqual((verified["sha256_matches"], verified["row_count"]), (True, measured_count))
    test.assertEqual(await ok("get_document"), doc)
    test.assertEqual((await ok("cam_list", document_id=doc_id))["operations"], [])

    saved = await ok("cam_commit", request_id="jdp-roundtrip-plate", **ready)
    state = await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    originals[PROJECT] = (workspace / PROJECT).read_bytes()
    reopened = await ok("open_project", path=PROJECT, **guard(state))
    plan = await ok("cam_get", operation_id=saved["operation_id"], document_id=reopened["document_id"])
    test.assertFalse(plan["stale"])
    test.assertEqual(plan["preview"]["levels"], preview["levels"])
    test.assertEqual((await ok("export_dxf", path=OUTPUT, **guard(reopened)))["entity_count"], 4)
    originals[OUTPUT] = (workspace / OUTPUT).read_bytes()

    external = ezdxf.readfile(workspace / OUTPUT)
    test.assertEqual(external.dxfversion, "AC1009")
    outline, a, b, mark = external.modelspace()
    for entity, (layer, points, closed) in ((outline, ("OUTLINE", FRAME, True)), (mark, ("MARK", MARK, False))):
        test.assertEqual((entity.dxftype(), entity.is_closed, entity.dxf.layer), ("POLYLINE", closed, layer))
        test.assertEqual([tuple(v.dxf.location) for v in entity.vertices], [(*xy, 0) for xy in points])
    test.assertEqual([(c.dxftype(), tuple(c.dxf.center), c.dxf.radius, c.dxf.layer) for c in (a, b)],
                     [("CIRCLE", (*xy, 0), radius, "HOLES") for xy, radius in HOLES])
    untouched()


class JdpPlateRoundtripTests(unittest.TestCase):
    def test_jdp_offline_roundtrip_through_mcp(self):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            server, commands = make_server(workspace), Commands()

            def dispatch(ws, tool, fields):
                try:
                    return {"ok": True, "result": commands.call_local(tool, fields, ws)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(tool, **fields):
                return (await server.call_tool(tool, fields)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_jdp_plate(self, request, workspace))
