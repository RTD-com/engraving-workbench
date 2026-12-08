"""Synthetic four-span DXF edge to checked offline paths and back to drawing DXF."""

import asyncio
from hashlib import sha256
from math import dist, pi
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server


SOURCE_NAME = "curved-panel.dxf"
PROJECT_NAME = "curved-review.cad.json"
OUTPUT_NAME = "curved-reviewed.dxf"
CONTROLS = [(80, 40), (75, 40), (60, 36), (40, 34), (20, 36), (5, 40), (0, 40)]
KNOTS = [3] * 4 + [4, 7, 9] + [15] * 4
ORIGIN = [10, 5]
TOLERANCE = 0.035
CAM_SPEC = {
    "mode": "closed_profile", "compensation": "auto", "tool_diameter_mm": 4,
    "depth_mm": 2.5, "max_stepdown_mm": 1, "safety_z_mm": 5,
    "work_origin_mm": ORIGIN, "stock_bounds_mm": [-15, -10, 75, 40],
}


def write_curved_panel(path: Path, *, gap: float = 0) -> None:
    drawing = ezdxf.new("R2000", units=4)
    for layer, color in (("OUTLINE", 2), ("HOLES", 3)):
        drawing.layers.new(layer, dxfattribs={"color": color})
    space = drawing.modelspace()
    edge_attrs = {"layer": "OUTLINE"}
    space.add_line((0, 0), (80, 0), dxfattribs=edge_attrs)
    space.add_line((80, 0), (80, 40 - gap), dxfattribs=edge_attrs)
    space.add_line((0, 40), (0, 0), dxfattribs=edge_attrs)
    space.add_open_spline(CONTROLS, knots=KNOTS, dxfattribs=edge_attrs)
    space.add_circle((30, 15), 5, dxfattribs={"layer": "HOLES"})
    drawing.saveas(path)


def guard(document):
    return {"document_id": document["document_id"], "expected_revision": document["revision"]}


def bounds_xy(bounds):
    return [bounds[k] for k in ("min_x", "min_y", "max_x", "max_y")]


def undirected_edges(points):
    return {frozenset((tuple(a), tuple(b))) for a, b in zip(points, points[1:])}


async def exercise_curved_panel(test, request, workspace, *, gap=0):
    """Use the same public calls with typed MCP or the separate desktop/stdio processes."""
    async def ok(name, **arguments):
        reply = await request(name, **arguments)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def refuses(code, name, **arguments):
        reply = await request(name, **arguments)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)

    # A real desktop already owns a workspace lock before this fixture runs.
    baseline_entries = {p.name for p in workspace.iterdir()}
    source = workspace / SOURCE_NAME
    write_curved_panel(source, gap=gap)
    original = sha256(source.read_bytes()).hexdigest()
    initial = await ok("get_document")
    default = await ok("preflight_dxf", path=SOURCE_NAME)
    test.assertFalse(default["ready_to_import"])
    test.assertEqual([(i["type"], i["reason"]) for i in default["issues"]], [("SPLINE", "UNSUPPORTED_TYPE")])
    await refuses("UNSUPPORTED_GEOMETRY", "import_dxf", path=SOURCE_NAME, **guard(initial))
    opts = {"path": SOURCE_NAME, "spline_tolerance_mm": TOLERANCE}
    report = await ok("preflight_dxf", **opts)
    test.assertEqual(await ok("get_document"), initial)
    test.assertTrue(report["ready_to_import"])
    test.assertEqual((report["accepted_count"], report["spline_approximation"]["count"]), (5, 1))
    doc = await ok("import_dxf", **opts, **guard(initial))
    test.assertEqual((doc["units"], doc["entity_count"]), ("mm", 5))
    doc_id = doc["document_id"]
    test.assertEqual((await ok("get_selection", document_id=doc_id))["count"], 0)
    outline = (await ok("list_entities", layer="OUTLINE", **guard(doc)))["entities"]
    hole, = (await ok("list_entities", layer="HOLES", **guard(doc)))["entities"]
    outer_ids = [row["id"] for row in outline]
    test.assertEqual([row["type"] for row in outline], ["LINE", "LINE", "LINE", "POLYLINE"])
    spline = await ok("get_entity", entity_id=outer_ids[-1], document_id=doc_id)
    spline_vertices = [tuple(v[:2]) for v in spline["vertices"]]
    test.assertFalse(spline["closed"])
    test.assertEqual((spline_vertices[0], spline_vertices[-1]), (CONTROLS[0], CONTROLS[-1]))
    test.assertEqual(len(spline_vertices), report["spline_approximation"]["vertex_count"])
    hole_shape = await ok("get_entity", entity_id=hole["id"], document_id=doc_id)
    test.assertEqual((hole_shape["center"], hole_shape["radius"]), ([30, 15], 5))

    join = {"entity_ids": outer_ids, "tolerance_mm": 0, **guard(doc)}
    joint_preview = await ok("join_contours", **join, preview=True)
    test.assertEqual(joint_preview["preview"][0]["closed"], not gap)
    test.assertEqual(await ok("get_document"), doc)
    merged = await ok("join_contours", **join)
    test.assertEqual((merged["entity_count"], merged["revision"]), (2, doc["revision"] + 1))
    border, = merged["entity_ids"]
    test.assertEqual(set(merged["removed_entity_ids"]), set(outer_ids) - {border})
    ring = await ok("get_entity", entity_id=border, document_id=doc_id)
    opts = {"entity_ids": [border, hole["id"]], "spec": CAM_SPEC, **guard(merged)}
    test.assertEqual(ring["closed"], not gap)
    if gap:
        await refuses("OPEN_CONTOUR", "cam_preview", **opts)
        test.assertEqual((await ok("cam_list", document_id=doc_id))["operations"], [])
        test.assertEqual(sha256(source.read_bytes()).hexdigest(), original)
        test.assertEqual({p.name for p in workspace.iterdir()}, baseline_entries | {SOURCE_NAME})
        return

    points = [tuple(v[:2]) for v in ring["vertices"]]
    straight = [(0, 40), (0, 0), (80, 0), (80, 40)]
    test.assertEqual(undirected_edges([*points, points[0]]),
                     undirected_edges(spline_vertices) | undirected_edges(straight))
    test.assertTrue(all(v[2] == 0 for v in ring["vertices"]))
    dimensions = await ok("measure_bounds", document_id=doc_id, entity_ids=[border])
    test.assertEqual(bounds_xy(dimensions["bounds"]), [0, 0, 80, 40])
    inspected = await ok("cam_inspect", entity_ids=opts["entity_ids"], **guard(merged))
    test.assertEqual([(r["role"], r["closed"]) for r in inspected["contours"]], [("outer", True), ("hole", True)])

    plan = await ok("cam_preview", **opts)
    test.assertEqual([r["z_mm"] for r in plan["levels"]], [-1, -2, -2.5])
    for level, (z, group) in enumerate(zip((-1, -2, -2.5), plan["levels"])):
        test.assertEqual([row["entity_id"] for row in group["paths"]], [hole["id"], border])
        inner, outer = group["paths"]
        test.assertEqual((inner["centerline"]["center"], inner["centerline"]["radius"]), ([20, 10], 3))
        # Three straight sides independently give the left/bottom/right bounds.
        for actual, expected in zip(bounds_xy(outer["bounds_mm"])[:3], (-12, -7, 72)):
            test.assertAlmostEqual(actual, expected, places=7)
        upper = outer["bounds_mm"]["max_y"]
        test.assertGreater(upper, 36.98)
        test.assertLessEqual(upper, 37.0000001)
        for ix, entity in enumerate((hole["id"], border)):
            query = opts | {"plan_hash": plan["plan_hash"], "level_index": level, "path_index": ix, "limit": 16}
            rows, offset = [], 0
            while offset is not None:
                page = await ok("cam_audit", **query, offset=offset)
                test.assertEqual((page["entity_id"], page["z_mm"], page["work_origin_mm"]), (entity, z, ORIGIN))
                test.assertEqual(page["scope"], "offline_preview_only")
                test.assertTrue(page["closed"])
                test.assertTrue(page["rows"], page)
                rows.extend(page["rows"])
                offset = page["next_offset"]
                test.assertLessEqual(len(rows), page["total_rows"])
                if offset is not None:
                    test.assertEqual(offset, len(rows))
            test.assertEqual([row["row_index"] for row in rows], list(range(page["total_rows"])))
            test.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in zip(rows, rows[1:])))
            cut = [r for r in rows if r["motion"] == "cut"]
            test.assertTrue(all(r["start_mm"][2] == r["end_mm"][2] == z for r in cut))
            test.assertEqual(cut[0]["start_mm"], cut[-1]["end_mm"])
            if ix == 0:
                test.assertEqual(len(cut), 2)
                test.assertAlmostEqual(page["cut_length_mm"], 6 * pi, places=8)
                for arc in cut:
                    test.assertEqual((arc["geometry"], arc["center_mm"], arc["radius_mm"]), ("arc", [20, 10, z], 3))
                    test.assertAlmostEqual(abs(arc["sweep_deg"]), 180, places=8)
                    test.assertAlmostEqual(dist(arc["center_mm"], arc["start_mm"]), 3, places=8)
                    test.assertAlmostEqual(dist(arc["center_mm"], arc["end_mm"]), 3, places=8)
            else:
                test.assertTrue(any(r["geometry"] == "line" for r in cut))
                test.assertGreater(len(cut), 16)

    test.assertEqual((await ok("get_document"))["revision"], merged["revision"])
    test.assertEqual((await ok("cam_list", document_id=doc_id))["operations"], [])
    committed = await ok("cam_commit", **opts, plan_hash=plan["plan_hash"], request_id="synthetic-curved-panel")
    written = await ok("save_project_as", path=PROJECT_NAME, **guard(await ok("get_document")))
    frozen = (workspace / PROJECT_NAME).read_bytes()
    restored = await ok("open_project", path=PROJECT_NAME, **guard(written))
    saved = await ok("cam_get", document_id=restored["document_id"], operation_id=committed["operation_id"])
    test.assertFalse(saved["stale"])
    test.assertEqual(saved["preview"]["levels"], plan["levels"])

    exported = await ok("export_dxf", path=OUTPUT_NAME, **guard(restored))
    test.assertEqual(exported["entity_count"], 2)
    await refuses("OUTPUT_EXISTS", "export_dxf", path=SOURCE_NAME, **guard(restored))
    test.assertEqual(sha256(source.read_bytes()).hexdigest(), original)
    test.assertEqual((workspace / PROJECT_NAME).read_bytes(), frozen)
    test.assertEqual({p.name for p in workspace.iterdir()}, baseline_entries | {SOURCE_NAME, PROJECT_NAME, OUTPUT_NAME})
    reread = ezdxf.readfile(workspace / OUTPUT_NAME)
    test.assertEqual(reread.dxfversion, "AC1009")
    outside, inside = reread.modelspace()
    test.assertEqual((outside.dxftype(), outside.dxf.layer, outside.is_closed), ("POLYLINE", "OUTLINE", True))
    test.assertEqual([tuple(v.dxf.location) for v in outside.vertices], [(*p, 0) for p in points])
    test.assertEqual((inside.dxftype(), inside.dxf.layer, tuple(inside.dxf.center), inside.dxf.radius),
                     ("CIRCLE", "HOLES", (30, 15, 0), 5))


class CurvedPartRoundTripTests(unittest.TestCase):
    def run_synthetic(self, *, gap=0, existing_lock=False):
        with TemporaryDirectory() as folder:
            workspace = Path(folder).resolve()
            lock = workspace / ".engraving.lock"
            marker = b"pre-existing desktop workspace lock"
            if existing_lock:
                lock.write_bytes(marker)
            commands = Commands()
            server = make_server(workspace)

            def dispatch(ws, name, arguments):
                try:
                    return {"ok": True, "result": commands.call_local(name, arguments, ws)}
                except WorkbenchError as exc:
                    return error_reply(exc.code, str(exc))

            async def request(name, **args):
                return (await server.call_tool(name, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                asyncio.run(exercise_curved_panel(self, request, workspace, gap=gap))
            if existing_lock:
                self.assertEqual(lock.read_bytes(), marker)

    def test_curved_edge_panel_over_public_mcp(self):
        self.run_synthetic()

    def test_gap_is_not_silently_turned_into_a_closed_toolpath(self):
        self.run_synthetic(gap=0.25)

    def test_existing_workspace_lock_is_not_counted_as_a_generated_artifact(self):
        self.run_synthetic(existing_lock=True)
