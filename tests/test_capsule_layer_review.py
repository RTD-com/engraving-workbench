"""Read-only work-coordinate review with true arcs, from a separate R12 author."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from mcp.server.mcpserver.exceptions import ToolError

from engraving.capsule_layer_review import _Projection
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import ArcSpan
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_capsule_layer_workflow import DXF, LAYERS, PROJECT, TOOL as PREVIEW, layer_arguments, write_synthetic_dxf


TOOL = "render_capsule_plate_layer_review"
NS = {"s": "http://www.w3.org/2000/svg"}


async def exercise_capsule_layer_review(test, request, root):
    async def ok(method, **args):
        reply = await request(method, **args)
        test.assertTrue(reply["ok"], reply)
        return reply["result"]

    async def reject(code, **args):
        reply = await request(TOOL, **args)
        test.assertFalse(reply["ok"], reply)
        test.assertNotIn("result", reply)
        test.assertEqual(reply["error"]["code"], code, reply)

    async def snapshot():
        doc = await ok("get_document")
        version = {"document_id": doc["document_id"]}
        return doc, await ok("get_selection", **version), await ok("cam_list", **version)

    existing = {p.name for p in root.iterdir()}
    write_synthetic_dxf(root / DXF)
    await ok("import_dxf", path=DXF, source_unit="mm", preserve_layer_state=True,
             **guard((await snapshot())[0]))
    safe_name = "Mark & Review"
    await ok("update_layer", name=LAYERS["arc"], new_name=safe_name, **guard((await snapshot())[0]))
    await ok("save_project_as", path=PROJECT, **guard((await snapshot())[0]))
    before = await snapshot()
    contents = {name: (root / name).read_bytes() for name in (DXF, PROJECT)}
    test.assertEqual(before[1]["count"], 0)
    args = layer_arguments(before[0])
    args["role_layers"] = args["role_layers"] | {"arc": safe_name}
    preview = await ok(PREVIEW, **args)
    settings = {"engraving_level_index": 0, "profile_level_index": 2}
    review = await ok(TOOL, **(args | settings))
    test.assertEqual(review, await ok(TOOL, **(args | settings)))  # byte-stable SVG
    test.assertEqual((review["document_id"], review["revision"]), (before[0]["document_id"], before[0]["revision"]))
    test.assertEqual(review["svg_media_type"], "image/svg+xml")
    test.assertEqual(review["role_layers"], LAYERS | {"arc": safe_name})
    test.assertEqual((review["units"], review["machine_acceptance"]), ("mm", "not_assessed"))
    test.assertEqual(review["work_origin_mm"], [10, -5])
    test.assertEqual(review["stock_bounds_mm"], [-5, -5, 65, 25])
    test.assertEqual([(s["level_index"], s["z_mm"], s["cut_path_count"], s["drawn_travel_count"])
                      for s in review["stages"]], [(0, -.5, 2, 1), (2, -2.5, 3, 3)])
    test.assertEqual([s["plan_hash"] for s in review["stages"]],
                     [s["preview"]["plan_hash"] for s in preview["stages"]])
    first_profile = await ok(TOOL, **(args | settings | {"profile_level_index": 0}))
    test.assertEqual((first_profile["stages"][1]["z_mm"], first_profile["stages"][1]["drawn_travel_count"]), (-1, 2))
    test.assertNotEqual(first_profile["svg"], review["svg"])

    svg = review["svg"]
    test.assertIn("不能上机", svg)
    test.assertIn("Mark &amp; Review", svg)
    parsed = ET.fromstring(svg)
    allowed = {"svg", "title", "desc", "g", "rect", "text", "path", "circle"}
    test.assertTrue(all(node.tag.rsplit("}", 1)[-1] in allowed for node in parsed.iter()))
    test.assertTrue(all(not key.lower().startswith("on") and not key.lower().endswith("href")
                        for node in parsed.iter() for key in node.attrib))
    nodes = {n.get("id"): n for n in parsed.iter() if n.get("id")}
    left, right = [nodes[key] for key in ("engraving", "profile")]
    test.assertEqual((left.get("transform"), right.get("transform")), ("translate(24 129)", "translate(534 129)"))
    a, b = [p.find('s:rect[@class="stock"]', NS).attrib for p in (left, right)]
    test.assertEqual(a, b)
    px = 432 / 70
    test.assertAlmostEqual(review["pixels_per_mm"], px)
    test.assertAlmostEqual(float(a["width"]), 70 * px)
    test.assertAlmostEqual(float(a["height"]), 30 * px)
    x0, y0 = float(a["x"]), float(a["y"])

    # Independent drawing→work and work→pixel calculations. Invert Y once.
    def svg_xy(x, y):
        return x0 + ((x - 10) + 5) * px, y0 + (25 - (y + 5)) * px

    def xy(tokens, at):
        for actual, target in zip(map(float, tokens), at, strict=True):
            test.assertAlmostEqual(actual, target, places=7)

    line = nodes["engraving-cut-1"].get("d").split()
    test.assertEqual([line[0], line[3]], ["M", "L"])
    xy(line[1:3], svg_xy(34, 10))
    xy(line[4:6], svg_xy(46, 10))
    arc = nodes["engraving-cut-2"].get("d").split()
    test.assertEqual([arc[0], arc[3], *arc[6:9]], ["M", "A", "0", "0", "0"])
    xy(arc[1:3], svg_xy(44, 3))
    xy(arc[4:6], [4 * px, 4 * px])
    xy(arc[9:11], svg_xy(36, 3))
    shift = nodes["engraving-travel-1"].get("d").split()
    xy(shift[1:3], svg_xy(46, 10))
    xy(shift[4:6], svg_xy(44, 3))
    test.assertIn("stroke-dasharray", left.find('s:g[@class="travel"]', NS).attrib)
    test.assertNotIn("stroke-dasharray", left.find('s:g[@class="cut"]', NS).attrib)
    for i, center_x in ((1, 20), (2, 60)):
        n = nodes[f"profile-cut-{i}"]
        test.assertEqual(n.tag.split("}")[-1], "circle")
        xy([n.get("cx"), n.get("cy")], svg_xy(center_x, 5))
        test.assertAlmostEqual(float(n.get("r")), 2 * px)
    outline = nodes["profile-cut-3"].get("d").split()
    test.assertEqual((outline.count("A"), outline.count("L"), outline[-1]), (2, 2, "Z"))
    for i, t in enumerate(outline):
        if t == "A":
            xy(outline[i+1:i+3], [12 * px, 12 * px])
            test.assertEqual(outline[i+3:i+6], ["0", "0", "0"])

    await reject("PLAQUE_REVIEW_LEVEL_OUT_OF_RANGE", **(args | settings | {"engraving_level_index": 1}))
    await reject("PLAQUE_REVIEW_LEVEL_OUT_OF_RANGE", **(args | settings | {"profile_level_index": 3}))
    await reject("STALE_DOCUMENT", **(args | settings | {"expected_revision": before[0]["revision"] - 1}))
    await reject("CAPSULE_ROLE_LAYER_DUPLICATE",
                 **(args | settings | {"role_layers": args["role_layers"] | {"arc": LAYERS["line"]}}))
    await reject("CAPSULE_ROLE_ENTITY_COUNT",
                 **(args | settings | {"role_layers": args["role_layers"] | {"arc": "Empty"}}))
    test.assertEqual(await snapshot(), before)
    test.assertEqual({p.name for p in root.iterdir()}, existing | {DXF, PROJECT})
    for name, content in contents.items():
        test.assertEqual((root / name).read_bytes(), content)


class CapsuleLayerReviewTests(unittest.TestCase):
    def test_r12_review_shares_projection_and_escapes_roles(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            cmd, server = Commands(), make_server(root)

            def local(workspace, tool, args):
                try:
                    return {"ok": True, "result": cmd.call_local(tool, args, workspace)}
                except WorkbenchError as error:
                    return error_reply(error.code, str(error))

            async def request(method, **args):
                return (await server.call_tool(method, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_capsule_layer_review(self, request, root))

    def test_rejects_noninteger_and_disallows_executable_or_file_inputs(self):
        cmd = Commands()
        args = layer_arguments(cmd.get_document()) | {"engraving_level_index": 0, "profile_level_index": 2}

        async def exercise():
            server = make_server(Path("."))
            spec = next(row.input_schema for row in await server.list_tools() if row.name == TOOL)
            self.assertEqual(set(spec["required"]), set(args))
            self.assertFalse(spec["additionalProperties"])
            for extra in ({"profile_level_index": "2"}, {"engraving_level_index": True},
                          {"profile_level_index": -1}, {"engraving_level_index": .5}, {"svg": "<svg/>"},
                          {"output_path": "extra.svg"}, {"device": "controller"}, {"commit": True}):
                with self.subTest(extra=extra), self.assertRaises(ToolError):
                    await server.call_tool(TOOL, args | extra)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
        for value in (True, -1, .5):
            with self.subTest(direct=value), self.assertRaises(WorkbenchError) as e:
                cmd.render_capsule_plate_layer_review(**(args | {"profile_level_index": value}))
            self.assertEqual(e.exception.code, "INVALID_ARGUMENT")

    def test_svg_sweep_reflection_and_unreadable_oversized_stock(self):
        art = _Projection((-5, -5, 65, 25))
        for angles, expected in (((0, 90), ("0", "0")), ((0, -90), ("0", "1")),
                                 ((30, 270), ("1", "0")), ((30, -270), ("1", "1"))):
            span = ArcSpan((30, 5), 4, *angles)
            arc = art.arc_to(span, span.at(span.start), span.at(span.start + span.sweep)).split()
            self.assertEqual(tuple(arc[4:6]), expected)
        cramped = _Projection((-1e6, -1e6, 1e6, 1e6))
        with self.assertRaises(WorkbenchError) as e:
            cramped.stroke((24, 15), (36, 15))
        self.assertEqual(e.exception.code, "UNRENDERABLE_PLAQUE_REVIEW")
