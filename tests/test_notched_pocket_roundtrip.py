"""A synthetic DXF, not a capture from JDPaint or an on-machine program."""

import asyncio
from collections import defaultdict
from math import hypot
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server

SOURCE = "notch-60x40.dxf"
OPEN = "notch-open.dxf"
NARROW = "notch-narrow-bridge.dxf"
PROJECT = "notch-accepted.cad.json"
OUTPUT = "notch-geometry-r12.dxf"
OUTLINE = ((100, -30), (160, -30), (160, 10), (140, 10),
           (140, -18), (120, -18), (120, 10), (100, 10))
MARK = ((103, -25), (106, -21))
SPEC = dict(mode="notched_pocket", tool_diameter_mm=4, stepover_mm=3, depth_mm=2.5,
            max_stepdown_mm=1, safety_z_mm=6, work_origin_mm=[110, -25],
            stock_bounds_mm=[-10, -5, 50, 35])


def write_notch_fixture(path, *, closed=True, bridge_mm=12):
    dxf = ezdxf.new("R12")
    dxf.layers.new("POCKET", dxfattribs={"color": 2})
    dxf.layers.new("NOTE", dxfattribs={"color": 4})
    outline = [(x, -30 + bridge_mm if y == -18 else y) for x, y in OUTLINE]
    drawing = dxf.modelspace()
    drawing.add_polyline2d(outline, close=closed, dxfattribs={"layer": "POCKET"})
    drawing.add_line(*MARK, dxfattribs={"layer": "NOTE"})
    dxf.saveas(path)


def guard(doc):
    return {"document_id": doc["document_id"], "expected_revision": doc["revision"]}


def segment_gap(cut_left, cut_right, cut_y, edge):
    # Exact interval projection for the two axis-aligned segments; no sample grid.
    (ax, ay), (bx, by) = edge
    return hypot(max(min(ax, bx) - cut_right, cut_left - max(ax, bx), 0),
                 max(min(ay, by) - cut_y, cut_y - max(ay, by), 0))


def check_notched_preview(test, preview, boundary):
    test.assertEqual(preview["scope"], "offline_preview_only")
    test.assertEqual(preview["verification"], "analytic_2d_notched_pocket_clearance")
    test.assertEqual(preview["units"], "mm")
    test.assertEqual(preview["parameters"]["work_origin_mm"], [110, -25])
    test.assertEqual([level["z_mm"] for level in preview["levels"]], [-1, -2, -2.5])
    edges = list(zip(OUTLINE, OUTLINE[1:] + OUTLINE[:1], strict=True))
    previous = None
    for level in preview["levels"]:
        depth = level["z_mm"]
        cuts = defaultdict(list)
        crosses = set()
        for row in level["paths"]:
            test.assertEqual((row["entity_id"], row["role"], row["closed"]),
                             (boundary, "pocket_scan", False))
            line = row["centerline"]
            test.assertEqual(line["type"], "LINE")
            start, end = line["start"], line["end"]
            test.assertEqual(start[1], end[1])
            y = start[1]
            left, right = sorted((start[0], end[0]))
            test.assertGreater(right, left)
            for edge in edges:
                test.assertGreaterEqual(segment_gap(left + 110, right + 110, y - 25, edge), 2)
            cuts[y].append((left, right))

            moves = row["motions"]
            if previous is not None:
                travel, *moves = moves
                test.assertEqual(travel, {"kind": "travel", "from_mm": [*previous, 6], "to_mm": [*start, 6]})
                if y >= 7 and previous[1] == y:
                    test.assertLessEqual(min(previous[0], start[0]), 8)
                    test.assertGreaterEqual(max(previous[0], start[0]), 32)
                    crosses.add(y)
            test.assertEqual(moves, [
                {"kind": "approach", "from_mm": [*start, 6], "to_mm": [*start, depth]},
                {"kind": "cut", "z_mm": depth},
                {"kind": "retract", "from_mm": [*end, depth], "to_mm": [*end, 6]},
            ])
            previous = end
        heights = sorted(cuts)
        test.assertLessEqual(max(b - a for a, b in zip(heights, heights[1:])), 3)
        (left, right), = cuts[heights[0]]
        test.assertAlmostEqual(left, -8, places=5)
        test.assertAlmostEqual(right, 48, places=5)
        upper = {y for y in heights if y >= 7}
        test.assertTrue(upper)
        test.assertEqual(crosses, upper)
        for y in upper:
            left, right = sorted(cuts[y])
            test.assertLessEqual(left[1], 8)
            test.assertGreaterEqual(right[0], 32)


async def exercise_notched_roundtrip(test, request, workspace):
    async def ok(tool, **fields):
        reply = await request(tool, **fields)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def rejects(code, tool, **fields):
        reply = await request(tool, **fields)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code)

    existing = {p.name for p in workspace.iterdir()}
    for name, closed, bridge in ((SOURCE, True, 12), (OPEN, False, 12), (NARROW, True, 4)):
        write_notch_fixture(workspace / name, closed=closed, bridge_mm=bridge)
    original = {name: (workspace / name).read_bytes() for name in (SOURCE, OPEN, NARROW)}

    def no_side_effects():
        test.assertEqual({p.name for p in workspace.iterdir()}, existing | set(original))
        for file, data in original.items():
            test.assertEqual((workspace / file).read_bytes(), data, file)

    async def load(name):
        before = await ok("get_document")
        check = await ok("preflight_dxf", path=name, source_unit="mm")
        test.assertTrue(check["ready_to_import"], check)
        test.assertEqual((check["dxf_version"], check["units"]["source"], check["units"]["scale_to_mm"]),
                         ("AC1009", "explicit", 1))
        test.assertEqual({layer["name"]: layer["count"] for layer in check["layers"]},
                         {"POCKET": 1, "NOTE": 1})
        test.assertEqual(await ok("get_document"), before)
        after = await ok("import_dxf", path=name, source_unit="mm", **guard(before))
        test.assertNotEqual(after["document_id"], before["document_id"])
        test.assertEqual((after["units"], after["entity_count"]), ("mm", 2))
        test.assertEqual((await ok("get_selection", document_id=after["document_id"]))["count"], 0)
        outline, = (await ok("list_entities", layer="POCKET", **guard(after)))["entities"]
        note, = (await ok("list_entities", layer="NOTE", **guard(after)))["entities"]
        test.assertNotEqual(outline["id"], note["id"])
        return after, outline["id"], note["id"]

    initial = await ok("get_document")
    missing_unit = await ok("preflight_dxf", path=SOURCE)
    test.assertFalse(missing_unit["ready_to_import"])
    test.assertEqual(missing_unit["units"]["error"]["code"], "UNIT_REQUIRED")
    await rejects("UNIT_REQUIRED", "import_dxf", path=SOURCE, **guard(initial))
    test.assertEqual(await ok("get_document"), initial)
    no_side_effects()
    doc, outline, note = await load(SOURCE)
    geometry = await ok("get_entity", document_id=doc["document_id"], entity_id=outline)
    test.assertTrue(geometry["closed"])
    test.assertEqual(geometry["vertices"], [[*p, 0] for p in OUTLINE])
    shape = await ok("cam_inspect", entity_ids=[outline], mode="notched_pocket", **guard(doc))
    test.assertEqual(shape["contours"], [
        {"entity_id": outline, "closed": True, "nesting_depth": 0, "role": "pocket_boundary"}
    ])
    args = dict(entity_ids=[outline], spec=SPEC, **guard(doc))
    await rejects("NOTCHED_POCKET_SELECTION", "cam_preview", **(args | {"entity_ids": [outline, note]}))
    preview = await ok("cam_preview", **args)
    check_notched_preview(test, preview, outline)
    await rejects("PREVIEW_MISMATCH", "cam_commit", **args, plan_hash="0" * 64, request_id="wrong-hash")
    test.assertEqual(await ok("get_document"), doc)
    test.assertEqual((await ok("cam_list", document_id=doc["document_id"]))["operations"], [])
    no_side_effects()

    saved = await ok("cam_commit", **args, plan_hash=preview["plan_hash"], request_id="notch-accepted")
    state = await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    original[PROJECT] = (workspace / PROJECT).read_bytes()
    reopened = await ok("open_project", path=PROJECT, **guard(state))
    plan = await ok("cam_get", operation_id=saved["operation_id"], document_id=reopened["document_id"])
    test.assertFalse(plan["stale"])
    test.assertEqual(plan["preview"]["levels"], preview["levels"])
    check_notched_preview(test, plan["preview"], outline)
    exported = await ok("export_dxf", path=OUTPUT, **guard(reopened))
    test.assertEqual((exported["units"], exported["entity_count"]), ("mm", 2))
    original[OUTPUT] = (workspace / OUTPUT).read_bytes()

    readback = ezdxf.readfile(workspace / OUTPUT)
    test.assertEqual(readback.dxfversion, "AC1009")
    entities = {e.dxf.layer: e for e in readback.modelspace()}
    test.assertEqual(len(readback.modelspace()), 2)  # no generated toolpaths in the drawing
    test.assertEqual(set(entities), {"NOTE", "POCKET"})
    ring, marker = entities["POCKET"], entities["NOTE"]
    test.assertEqual((ring.dxftype(), ring.is_closed, marker.dxftype()), ("POLYLINE", True, "LINE"))
    points = [tuple(v.dxf.location) for v in ring.vertices]
    test.assertEqual(points, [(*p, 0) for p in OUTLINE])
    test.assertEqual((max(p[0] for p in points) - min(p[0] for p in points),
                      max(p[1] for p in points) - min(p[1] for p in points)), (60, 40))
    test.assertEqual((tuple(marker.dxf.start), tuple(marker.dxf.end)), tuple((*p, 0) for p in MARK))

    for name, closed, code in ((OPEN, False, "NOTCHED_POCKET_REQUIRED"), (NARROW, True, "POCKET_CLEARANCE")):
        invalid, border, _ = await load(name)
        shape = await ok("get_entity", document_id=invalid["document_id"], entity_id=border)
        test.assertIs(shape["closed"], closed)
        args = dict(entity_ids=[border], spec=SPEC, **guard(invalid))
        await rejects(code, "cam_preview", **args)
        await rejects(code, "cam_commit", **args, plan_hash=preview["plan_hash"], request_id="must-not-save")
        test.assertEqual(await ok("get_document"), invalid)
        test.assertEqual((await ok("cam_list", document_id=invalid["document_id"]))["operations"], [])
        no_side_effects()


class NotchedPocketRoundtripTests(unittest.TestCase):
    def test_dxf_notched_pocket_roundtrip_through_mcp(self):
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
                asyncio.run(exercise_notched_roundtrip(self, request, workspace))
