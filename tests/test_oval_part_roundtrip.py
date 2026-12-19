"""Check a synthetic DXF oval through public offline CAD/CAM tools."""
import asyncio
from hashlib import sha256
import json
from math import atan2, dist, fsum, hypot, pi, radians, tau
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

SOURCE = "oval-source.dxf"
AUDIT = "oval-review.cam-audit.json"
PROJECT = "oval-review.cad.json"
OUTPUT = "oval-drawing.dxf"
ORIGIN = [10, 5]
DEPTHS = [-1, -2, -2.5]
SPEC = {
    "mode": "closed_profile", "compensation": "auto", "tool_diameter_mm": 4,
    "work_origin_mm": ORIGIN, "depth_mm": 2.5, "max_stepdown_mm": 1,
    "safety_z_mm": 5, "stock_bounds_mm": [-3, 2, 63, 48],
}


def write_oval(path):
    doc = ezdxf.new("R2000", units=4)
    doc.layers.new("OUTLINE", dxfattribs={"color": 2})
    doc.layers.new("HOLES", dxfattribs={"color": 3})
    space = doc.modelspace()
    space.add_ellipse((40, 30), major_axis=(26, 0), ratio=0.6,
                      dxfattribs={"layer": "OUTLINE", "color": 4})
    space.add_circle((40, 30), 5, dxfattribs={"layer": "HOLES"})
    doc.saveas(path)


def geometry_metrics(rows):
    """Independent length and XY bounds from the serialized lines and true arcs."""
    points, lengths = [], []
    for row in rows:
        x0, y0, _ = row["start_mm"]
        x1, y1, _ = row["end_mm"]
        points.extend(((x0, y0), (x1, y1)))
        if row["geometry"] == "line":
            lengths.append(hypot(x1 - x0, y1 - y0))
            continue
        cx, cy, _ = row["center_mm"]
        radius, sweep = row["radius_mm"], radians(row["sweep_deg"])
        lengths.append(radius * abs(sweep))
        start = atan2(y0 - cy, x0 - cx)
        for cardinal, dx, dy in ((0, radius, 0), (pi / 2, 0, radius),
                                  (pi, -radius, 0), (3 * pi / 2, 0, -radius)):
            angular_distance = ((cardinal - start) if sweep > 0 else (start - cardinal)) % tau
            if angular_distance <= abs(sweep):
                points.append((cx + dx, cy + dy))
    x, y = zip(*points)
    return fsum(lengths), (min(x), min(y), max(x), max(y))


async def exercise_oval(test, request, workspace, *, oversized_tool=False):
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
    write_oval(source)
    original = source.read_bytes()
    before = await ok("get_document")
    default = await ok("preflight_dxf", path=SOURCE)
    test.assertEqual([(i["type"], i["reason"]) for i in default["issues"]], [("ELLIPSE", "UNSUPPORTED_TYPE")])
    params = dict(path=SOURCE, ellipse_tolerance_mm=0.05)
    report = await ok("preflight_dxf", **params)
    test.assertTrue(report["ready_to_import"])
    test.assertEqual((report["accepted_count"], report["ellipse_approximation"]["count"]), (2, 1))
    test.assertEqual(await ok("get_document"), before)
    test.assertEqual({p.name for p in workspace.iterdir()}, entries | {SOURCE})

    doc = await ok("import_dxf", **params, **guard(before))
    did = doc["document_id"]
    test.assertEqual((doc["units"], doc["entity_count"]), ("mm", 2))
    test.assertEqual((await ok("get_selection", document_id=did))["count"], 0)
    border, = (await ok("list_entities", layer="OUTLINE", **guard(doc)))["entities"]
    hole, = (await ok("list_entities", layer="HOLES", **guard(doc)))["entities"]
    ring = await ok("get_entity", entity_id=border["id"], document_id=did)
    points = [tuple(v[:2]) for v in ring["vertices"]]
    test.assertTrue(ring["closed"])
    test.assertEqual(len(points), len(set(points)))
    test.assertEqual(len(points), report["ellipse_approximation"]["vertex_count"])
    test.assertTrue(all(v[2] == 0 for v in ring["vertices"]))
    test.assertEqual(len(points) % 4, 0)
    for actual, want in zip(points[::len(points) // 4], ((66, 30), (40, 45.6), (14, 30), (40, 14.4))):
        test.assertAlmostEqual(dist(actual, want), 0, places=9)
    hole_shape = await ok("get_entity", entity_id=hole["id"], document_id=did)
    test.assertEqual((hole_shape["center"], hole_shape["radius"]), ([40, 30], 5))
    ids = [border["id"], hole["id"]]
    inspected = await ok("cam_inspect", entity_ids=ids, **guard(doc))
    test.assertEqual([(c["role"], c["closed"]) for c in inspected["contours"]],
                     [("outer", True), ("hole", True)])
    opts = dict(entity_ids=ids, spec=SPEC, **guard(doc))
    if oversized_tool:
        opts["spec"] = SPEC | {"tool_diameter_mm": 10}
        error = await refuses("OFFSET_COLLAPSE", "cam_preview", **opts)
        test.assertIn(hole["id"], error["message"])
        test.assertEqual(await ok("get_document"), doc)
        test.assertEqual((await ok("cam_list", document_id=did))["operations"], [])
        test.assertEqual({p.name for p in workspace.iterdir()}, entries | {SOURCE})
        test.assertEqual(source.read_bytes(), original)
        return

    preview = await ok("cam_preview", **opts)
    test.assertEqual([r["z_mm"] for r in preview["levels"]], DEPTHS)
    test.assertEqual(await ok("get_document"), doc)
    frozen_spec = opts | {"plan_hash": preview["plan_hash"]}
    receipt = await ok("cam_export_audit_json", output_path=AUDIT, **frozen_spec)
    audit_bytes = (workspace / AUDIT).read_bytes()
    written_sha = sha256(audit_bytes).hexdigest()
    test.assertEqual(receipt["sha256"], written_sha)
    audit = json.loads(audit_bytes)
    test.assertEqual((audit["scope"], audit["work_origin_mm"], audit["plan_hash"]),
                     ("offline_preview_only", ORIGIN, preview["plan_hash"]))
    test.assertEqual([r["z_mm"] for r in audit["levels"]], DEPTHS)
    previous = None
    total = 0
    perimeter = fsum(dist(a, b) for a, b in zip(points, points[1:] + points[:1]))
    for z, layer, layer_preview in zip(DEPTHS, audit["levels"], preview["levels"], strict=True):
        inner, outer = layer_preview["paths"]
        test.assertEqual((inner["centerline"]["center"], inner["centerline"]["radius"]), ([30, 25], 3))
        test.assertEqual([(p["entity_id"], p["role"]) for p in layer["paths"]],
                         [(hole["id"], "hole"), (border["id"], "outer")])
        for path in layer["paths"]:
            rows = path["rows"]
            test.assertEqual([row["row_index"] for row in rows], list(range(path["total_rows"])))
            if previous is not None:
                test.assertEqual(previous, rows[0]["start_mm"])
            previous = rows[-1]["end_mm"]
            total += len(rows)
            test.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(rows, rows[1:])))
            cut = [row for row in rows if row["motion"] == "cut"]
            test.assertTrue(all(row["start_mm"][2] == row["end_mm"][2] == z for row in cut))
            test.assertEqual(cut[0]["start_mm"], cut[-1]["end_mm"])
            length, bounds = geometry_metrics(cut)
            if path["role"] == "hole":
                test.assertEqual(len(cut), 2)
                test.assertTrue(all((a["geometry"], a["center_mm"], a["radius_mm"]) ==
                                    ("arc", [30, 25, z], 3) for a in cut))
                test.assertAlmostEqual(length, 6 * pi, places=7)
            else:
                test.assertEqual({row["geometry"] for row in cut}, {"line", "arc"})
                test.assertAlmostEqual(length, perimeter + 4 * pi, places=7)
                for actual, target, reported in zip(bounds, (2, 7.4, 58, 42.6),
                                                     bounds_xy(outer["bounds_mm"]), strict=True):
                    test.assertAlmostEqual(actual, target, places=7)
                    test.assertAlmostEqual(reported, target, places=7)
            test.assertAlmostEqual(path["cut_length_mm"], length, places=7)
    test.assertEqual(audit["row_count"], total)
    verified = await ok("cam_verify_audit_json", path=AUDIT, expected_sha256=written_sha)
    test.assertIs(verified["sha256_matches"], True)
    test.assertEqual(verified["row_count"], total)
    test.assertEqual(await ok("get_document"), doc)
    test.assertEqual((await ok("cam_list", document_id=did))["operations"], [])

    op = await ok("cam_commit", request_id="synthetic-oval", **frozen_spec)
    written = await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    project_bytes = (workspace / PROJECT).read_bytes()
    restored = await ok("open_project", path=PROJECT, **guard(written))
    saved = await ok("cam_get", document_id=restored["document_id"], operation_id=op["operation_id"])
    test.assertFalse(saved["stale"])
    test.assertEqual(saved["preview"]["levels"], preview["levels"])

    exported = await ok("export_dxf", path=OUTPUT, **guard(restored))
    test.assertEqual(exported["entity_count"], 2)
    reread = ezdxf.readfile(workspace / OUTPUT)
    test.assertEqual(reread.dxfversion, "AC1009")
    outside, inside = reread.modelspace()
    test.assertEqual((outside.dxftype(), outside.dxf.layer, outside.dxf.color, outside.is_closed),
                     ("POLYLINE", "OUTLINE", 4, True))
    test.assertEqual([tuple(v.dxf.location) for v in outside.vertices], [(*p, 0) for p in points])
    test.assertEqual((inside.dxftype(), inside.dxf.layer, tuple(inside.dxf.center), inside.dxf.radius),
                     ("CIRCLE", "HOLES", (40, 30, 0), 5))
    test.assertEqual((workspace / PROJECT).read_bytes(), project_bytes)
    test.assertEqual((workspace / AUDIT).read_bytes(), audit_bytes)
    test.assertEqual(source.read_bytes(), original)
    test.assertEqual({p.name for p in workspace.iterdir()}, entries | {SOURCE, PROJECT, OUTPUT, AUDIT})


class OvalPartRoundTripTests(unittest.TestCase):
    def run_fixture(self, *, oversized_tool=False):
        with TemporaryDirectory() as directory:
            workspace = Path(directory).resolve()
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
                asyncio.run(exercise_oval(self, request, workspace, oversized_tool=oversized_tool))
            self.assertEqual(lock.read_bytes(), marker)

    def test_full_oval_through_mcp(self):
        self.run_fixture()

    def test_oversized_tool_cannot_replace_or_drop_the_hole(self):
        self.run_fixture(oversized_tool=True)
