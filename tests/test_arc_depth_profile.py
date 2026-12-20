"""True arc depths must use arc length and retain the source sweep."""

import asyncio
from math import cos, dist, pi, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.arc_depth_profile import inspect_arc
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Arc
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_line_depth_profile import anchors

TOOL = "inspect_arc_engraving_depth_profile"
CENTER, ORIGIN = (-20, -15), [-30, -22]
SOURCE, PROJECT = "depth-curves.dxf", "depth-curves.cad.json"
SPEC = dict(work_origin_mm=ORIGIN, anchors=anchors((0, 0), (.25, 1), (.75, 1), (1, .2)),
            sample_fractions=[0, .125, .25, .5, .71, .75, .875, 1])


def write_curves(path):
    doc = ezdxf.new("R12")
    for name in ("SHORT", "UNWRAPPED", "LONG", "CIRCLE", "COMPOSITE"):
        doc.layers.new(name)
    msp = doc.modelspace()
    for name, start, end in (("SHORT", 350, 10), ("UNWRAPPED", 350, 370), ("LONG", 10, 350)):
        msp.add_arc(CENTER, 10, start, end, dxfattribs={"layer": name})
    msp.add_circle(CENTER, 10, dxfattribs={"layer": "CIRCLE"})
    msp.add_polyline2d([(0, 0, .2), (10, 4, 0)], format="xyb", dxfattribs={"layer": "COMPOSITE"})
    doc.saveas(path)


async def exercise_arc_depth(test, request, root):
    async def ok(name, **fields):
        reply = await request(name, **fields)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, fields):
        reply = await request(TOOL, **fields)
        test.assertFalse(reply["ok"], reply)
        test.assertEqual(reply["error"]["code"], code, reply)
        test.assertNotIn("result", reply)

    write_curves(root / SOURCE)
    first = await ok("get_document")
    imported = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(first))
    ids = {}
    for layer in ("SHORT", "UNWRAPPED", "LONG", "CIRCLE", "COMPOSITE"):
        row, = (await ok("list_entities", layer=layer, **guard(imported)))["entities"]
        ids[layer] = row["id"]

    ids["LINE"] = (await ok("create_line", start_mm=[0, 0], end_mm=[1, 1], **guard(imported)))["entity_id"]
    await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    before = await ok("get_document")
    selection = await ok("get_selection", document_id=before["document_id"])
    operations = await ok("cam_list", document_id=before["document_id"])
    files = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    test.assertIn(PROJECT, files)
    rows = {}
    args = dict(entity_id=ids["SHORT"], **guard(before), **SPEC)
    for name, start, sweep, raw_end in (("SHORT", 350, 20, 10), ("UNWRAPPED", 350, 20, 370), ("LONG", 10, 340, 350)):
        report = await ok(TOOL, **(args | {"entity_id": ids[name]}))
        rows[name] = report
        test.assertEqual((report["scope"], report["direction"], report["units"], report["machine_acceptance"]),
                         ("offline_arc_engraving_depth_geometry_only", "counterclockwise_source_arc",
                          "mm", "not_assessed"))
        test.assertEqual((report["entity_id"], report["document_id"], report["revision"]),
                         (ids[name], before["document_id"], before["revision"]))
        test.assertEqual(report["source_angles_deg"], [start, raw_end])
        test.assertEqual(report["source_center_mm"], list(CENTER))
        test.assertEqual(report["work_origin_mm"], ORIGIN)
        test.assertEqual(report["arc"], dict(center_mm=[10, 7], radius_mm=10, start_deg=start,
                                             end_unwrapped_deg=start + sweep, sweep_deg=sweep))
        expected_length = 10 * pi * sweep / 180
        test.assertAlmostEqual(report["total_length_mm"], expected_length, delta=1e-12)
        test.assertEqual((report["min_depth_mm"], report["max_depth_mm"]), (0, 1))
        test.assertEqual(len(report["segments"]), 3)
        for section, a, b in zip(report["segments"], report["anchors"][:-1], report["anchors"][1:], strict=True):
            test.assertEqual((section["start"], section["end"]), (a, b))
            spec = section["arc"]
            test.assertEqual((spec["center_mm"], spec["radius_mm"]), ([10, 7], 10))
            test.assertEqual((spec["start_deg"], spec["end_unwrapped_deg"]),
                             (a["angle_unwrapped_deg"], b["angle_unwrapped_deg"]))
            test.assertAlmostEqual(spec["sweep_deg"], sweep * (b["fraction"] - a["fraction"]), delta=1e-12)
            test.assertAlmostEqual(b["distance_mm"] - a["distance_mm"], radians(spec["sweep_deg"]) * 10,
                                  delta=1e-12)
        for item, fraction, depth in zip(report["samples"], SPEC["sample_fractions"],
                                         [0, .5, 1, 1, 1, 1, .6, .2], strict=True):
            angle = start + fraction * sweep
            xy = (10 + 10 * cos(radians(angle)), 7 + 10 * sin(radians(angle)))
            test.assertLess(dist(item["work_xy_mm"], xy), 1e-12)
            test.assertAlmostEqual(item["distance_mm"], fraction * expected_length, delta=1e-12)
            test.assertAlmostEqual(item["depth_mm"], depth, delta=1e-12)
            test.assertNotIn("motion", item)

    short, long = rows["SHORT"], rows["LONG"]
    test.assertEqual(short["samples"][3]["work_xy_mm"], [20, 7])
    test.assertEqual(long["samples"][3]["work_xy_mm"], [0, 7])
    test.assertGreater(short["total_length_mm"],
                       dist(short["anchors"][0]["work_xy_mm"], short["anchors"][-1]["work_xy_mm"]))
    test.assertLess(dist(short["anchors"][0]["work_xy_mm"], long["anchors"][-1]["work_xy_mm"]), 1e-12)
    test.assertLess(dist(short["anchors"][-1]["work_xy_mm"], long["anchors"][0]["work_xy_mm"]), 1e-12)
    for code, changed in (
        ("STALE_DOCUMENT", dict(expected_revision=before["revision"] - 1)),
        ("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", dict(entity_id=ids["CIRCLE"])),
        ("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", dict(entity_id=ids["COMPOSITE"])),
        ("UNSUPPORTED_DEPTH_PROFILE_GEOMETRY", dict(entity_id=ids["LINE"])),
        ("INVALID_DEPTH_PROFILE", dict(anchors=anchors((0, 0), (1e-9, .2), (1, 0)))),
        ("INVALID_DEPTH_PROFILE", dict(sample_fractions=[.8, .1])),
    ):
        with test.subTest(changed=changed):
            await reject(code, args | changed)

    test.assertEqual(await ok("get_document"), before)
    test.assertEqual(await ok("get_selection", document_id=before["document_id"]), selection)
    test.assertEqual(await ok("cam_list", document_id=before["document_id"]), operations)
    test.assertEqual({p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}, files)


class ArcDepthProfileTests(unittest.TestCase):
    def test_open_arcs_keep_exact_geometry_and_do_not_write(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            commands, server = Commands(), make_server(root)

            def local(ws, name, args):
                try:
                    return {"ok": True, "result": commands.call_local(name, args, ws)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(name, **args):
                return (await server.call_tool(name, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_arc_depth(self, request, root))

    def test_zero_full_multiple_and_indistinguishable_arcs_fail(self):
        code = "INVALID_DEPTH_PROFILE_ARC"
        for arc, error in (
            (Arc((0, 0), 10, 15, 15), code), (Arc((0, 0), 10, 0, 360), code),
            (Arc((0, 0), 10, 360, 0), code), (Arc((0, 0), 10, 10, 720), code),
            (Arc((0, 0), 1e-7, 0, 90), code), (Arc((0, 0), .001, 0, .001), code),
            (Arc((100, 100), 10, 0, 359.9999999), code), (Arc((0, 0), 10, 0, 1e-10), code),
            (Arc((0, 0), 10, 1e20, 1e20), "INVALID_ARGUMENT"),
            (Arc((0, 0), 10, float("nan"), 90), "INVALID_ARGUMENT"),
            (Arc((0, 0), -1, 0, 90), "INVALID_ARGUMENT"),
            (Arc((999999, 0), 10, 200, 20), "INVALID_ARGUMENT"),
        ):
            with self.subTest(arc=arc), self.assertRaises(WorkbenchError) as ctx:
                inspect_arc(arc, **SPEC)
            self.assertEqual(ctx.exception.code, error)
        # A valid open sweep near a coordinate cap does not need to fit the whole circle's box.
        arc = Arc((999999, 0), 10, 160, 200)
        self.assertEqual(inspect_arc(arc, **SPEC)["arc"]["sweep_deg"], 40)
        self.assertEqual(inspect_arc(Arc(CENTER, 10, -10, 10), **SPEC)["samples"][3]["work_xy_mm"], [20, 7])

    def test_strict_schema_rejects_bad_depths_unknown_or_nonnumeric_fields(self):
        async def exercise():
            server = make_server(Path("."))
            tool = next(x for x in await server.list_tools() if x.name == TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            args = dict(document_id="current", expected_revision=0, entity_id="arc", **SPEC)
            for bad in (dict(sample_fractions=[1.1]), dict(expected_revision=True), dict(work_origin_mm=[0, "1"]),
                        dict(anchors=anchors((0, 0), (1, float("inf")))),
                        dict(anchors=[SPEC["anchors"][0] | {"speed": 1}, SPEC["anchors"][-1]]),
                        dict(reverse=True)):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await server.call_tool(TOOL, args | bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
