"""Validate the SVG as a diagram, not just the presence of an SVG string."""

import asyncio
from math import dist, fsum, pi, sqrt, tan
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import error_reply
from engraving.mcp_bridge import make_server
from test_ai_2d_roundtrip import guard
from test_line_depth_profile import anchors
from test_mixed_trace_depth_profile import B, BULGE, C, LENGTH, MID, P, Q, SPEC, trace

TOOL = "render_mixed_trace_engraving_depth_review"
PROJECT = "review.cad.json"
SOURCE = "review-input.dxf"
SVG = "{http://www.w3.org/2000/svg}"


def _shallow(q):
    return trace(((-8, 0), (0, 0), (10, 0), (18, 0)), (0, q, 0, 0))


def _write_traces(path):
    document = ezdxf.new("R12")
    for name, shape in (
        ("FORWARD", trace()), ("REVERSE", trace((Q, C, B, P), (0, -BULGE, 0, 0))),
        ("MAJOR", trace(((4, 2), B, C, (12, -6)), (0, tan(3*pi/8), 0, 0))),
        ("SHALLOW", _shallow(.002)), ("TOO_FLAT_TO_RENDER", _shallow(3e-6)),
        ("CROSS", trace(((-10, -4), B, C, (-10, 5)))),
    ):
        document.layers.new(name)
        document.modelspace().add_polyline2d([(v.x, v.y, v.bulge) for v in shape.vertices], format="xyb",
                                            dxfattribs={"layer": name})
    document.saveas(path)


def _xml(test, svg):
    root = ElementTree.fromstring(svg)
    test.assertEqual(root.tag, SVG+"svg")
    test.assertEqual(root.attrib["viewBox"], "0 0 720 544")
    for el in root.iter():
        test.assertIn(el.tag.removeprefix(SVG), {"svg", "title", "desc", "g", "rect", "path", "polyline", "circle",
                                                "polygon", "text"})
        test.assertFalse(any("href" in k or k.startswith("on") for k in el.attrib))
        test.assertFalse(any("url(" in val for val in el.attrib.values()))
    nodes = {el.attrib["id"]: el for el in root.iter() if "id" in el.attrib}
    test.assertEqual(len(nodes), sum("id" in el.attrib for el in root.iter()))
    return nodes


def _path(path):
    widths = {"M": 2, "L": 2, "A": 7}
    tokens = iter(path.attrib["d"].split())
    return [(kind, tuple(float(next(tokens)) for _ in range(widths[kind]))) for kind in tokens]


def _points(node):
    v = [float(n) for n in node.attrib["points"].split()]
    return list(zip(v[::2], v[1::2], strict=True))


def _recover(a, command):
    # Independent endpoint-to-center check using the perpendicular bisector.
    # Choose its side by the signed SVG sweep and minor/major flag.
    r, ry, rotation, big, clockwise, x, y = command
    dx, dy = x-a[0], y-a[1]
    chord = dist(a, (x, y))
    h = sqrt(max(0, r*r - chord*chord/4))
    factor = h/chord if big == clockwise else -h/chord
    return ((x+a[0])/2 + dy*factor, (y+a[1])/2 - dx*factor), (ry, rotation, big, clockwise)


def _assert_shape(test, path, work_points, bounds):
    x0, y0, x1, y1 = bounds
    scale = min(652/(x1-x0), 184/(y1-y0))

    def position(p):
        return 360 + (p[0]-(x0+x1)/2)*scale, 178 - (p[1]-(y0+y1)/2)*scale

    for (_, numbers), xy in zip(path, work_points, strict=True):
        test.assertLess(dist(numbers[-2:], position(xy)), 1e-8)
    return position, scale


async def exercise_mixed_depth_review(test, request, root):
    async def ok(method, **args):
        r = await request(method, **args)
        test.assertTrue(r["ok"], r)
        return r["result"]

    async def reject(code, **args):
        r = await request(TOOL, **args)
        test.assertFalse(r["ok"], r)
        test.assertEqual(r["error"]["code"], code, r)
        test.assertNotIn("result", r)

    _write_traces(root / SOURCE)
    doc = await ok("import_dxf", path=SOURCE, source_unit="mm", **guard(await ok("get_document")))
    ids = {}
    for name in ("FORWARD", "REVERSE", "MAJOR", "SHALLOW", "TOO_FLAT_TO_RENDER", "CROSS"):
        row, = (await ok("list_entities", layer=name, **guard(doc)))["entities"]
        ids[name] = row["id"]
    await ok("create_line", start_mm=[0, 0], end_mm=[1, 1], **guard(doc))
    await ok("save_project_as", path=PROJECT, **guard(await ok("get_document")))
    before = await ok("get_document")
    selection = await ok("get_selection", document_id=before["document_id"])
    cams = await ok("cam_list", document_id=before["document_id"])
    files = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    test.assertIn(PROJECT, files)
    args = dict(**guard(before), **SPEC, entity_id=ids["FORWARD"])
    positive = await ok(TOOL, **args)
    test.assertEqual(positive, await ok(TOOL, **args))
    test.assertEqual((positive["scope"], positive["units"], positive["svg_media_type"],
                      positive["machine_acceptance"], positive["source_join_count"], positive["anchor_count"]),
                     ("offline_mixed_trace_engraving_depth_review_only", "mm", "image/svg+xml", "not_assessed", 2, 2))
    test.assertEqual((positive["entity_id"], positive["document_id"], positive["revision"]),
                     (ids["FORWARD"], before["document_id"], before["revision"]))
    test.assertAlmostEqual(positive["total_length_mm"], LENGTH, delta=1e-12)
    for s in (ids["FORWARD"], before["document_id"], SOURCE, PROJECT, "FORWARD"):
        test.assertNotIn(s, positive["svg"])

    nodes = _xml(test, positive["svg"])
    basic = _path(nodes["plan"])
    test.assertEqual([k for k, _ in basic], ["M", "L", "A", "L"])
    work = [(3, 16), (13, 16), (18, 11), (18, 3)]
    plan, scale = _assert_shape(test, basic, work, (3, 3, 18, 16))
    center, details = _recover(basic[1][1], basic[2][1])
    test.assertLess(dist(center, plan((18,16))), 1e-8)
    test.assertAlmostEqual(details[0], 5*scale, delta=1e-8)
    test.assertEqual(details[1:], (0, 0, 0))
    expected_s = [0, 10, fsum([10, 5*pi/2]), LENGTH]
    for index, (p, s) in enumerate(zip(_points(nodes["depth"]), expected_s, strict=True)):
        test.assertLess(dist(p, (90+585*s/LENGTH, 378+102*s/LENGTH)), 1e-8)
        if index in (1, 2):
            for panel, center in (("plan", basic[index][1][-2:]), ("depth", p)):
                points = _points(nodes[f"{panel}-join-{index}"])
                test.assertLess(dist(center, tuple(fsum(col)/4 for col in zip(*points))), 1e-8)

    reverse = await ok(TOOL, **(args | {"entity_id": ids["REVERSE"]}))
    rev = _path(_xml(test, reverse["svg"])["plan"])
    _assert_shape(test, rev, list(reversed(work)), (3, 3, 18, 16))
    rev_nodes = _xml(test, reverse["svg"])
    for diagram, endpoints in ((nodes, (work[0], work[-1])), (rev_nodes, (work[-1], work[0]))):
        start = tuple(float(diagram["plan-start"].attrib[k]) for k in ("cx", "cy"))
        end = tuple(float(diagram["plan-end"].attrib[k])+2.4 for k in ("x", "y"))
        test.assertLess(dist(start, plan(endpoints[0])), 1e-8)
        test.assertLess(dist(end, plan(endpoints[1])), 1e-8)
    center, details = _recover(rev[1][1], rev[2][1])
    test.assertLess(dist(center, plan((18,16))), 1e-8)
    test.assertEqual(details[1:], (0, 0, 1))

    major = await ok(TOOL, **(args | {"entity_id": ids["MAJOR"]}))
    big = _path(_xml(test, major["svg"])["plan"])
    # The ends alone span x=4..12, y=-6..2. The chosen 270° arc
    # reaches x=0 and y=-10, so an endpoint-only frame would be wrong.
    transform, gain = _assert_shape(test, big, [(12,18),(13,16),(18,11),(20,10)], (8,6,20,18))
    center, details = _recover(big[1][1], big[2][1])
    test.assertEqual(details[1:], (0, 1, 0))
    test.assertLess(dist(center, transform((13,11))), 1e-8)
    test.assertAlmostEqual(details[0], 5*gain, delta=1e-8)
    min_x, max_y = center[0]-details[0], center[1]+details[0]
    test.assertGreaterEqual(min_x, 34 - 1e-8)
    test.assertAlmostEqual(max_y, 270, delta=1e-8)

    info = await ok("inspect_mixed_trace_engraving_depth_profile", **args)
    join = info["source_vertices"][1]["fraction"]
    split = await ok(TOOL, **(args | {"anchors": anchors((0,0), (join,.25), (MID,1.5), (1,2))}))
    svg_split = _xml(test, split["svg"])
    path = _path(svg_split["plan"])
    test.assertEqual([k for k, _ in path], ["M", "L", "A", "A", "L"])
    test.assertLess(dist(path[2][1][-2:], plan((18-5/sqrt(2),16-5/sqrt(2)))), 1e-8)
    cx, cy = [float(svg_split["depth-anchor-2"].attrib[k]) for k in ("cx", "cy")]
    test.assertLess(dist((cx, cy), (90+585*MID, 378+102*.75)), 1e-8)
    test.assertIn("depth-join-1", svg_split)
    test.assertIn("depth-anchor-1", svg_split)
    test.assertEqual(len(_points(svg_split["depth"])), 5)

    flat = await ok(TOOL, **(args | {"anchors": anchors((0,0), (1,0))}))
    test.assertTrue(all(y == 378 for _, y in _points(_xml(test, flat["svg"])["depth"])))
    test.assertIn("全段深度为 0 mm", flat["svg"])
    shallow = await ok(TOOL, **(args | {"entity_id": ids["SHALLOW"]}))
    test.assertEqual([k for k, _ in _path(_xml(test, shallow["svg"])["plan"])], ["M", "L", "A", "L"])
    test.assertTrue((await ok("inspect_mixed_trace_engraving_depth_profile",
                              **(args | {"entity_id": ids["TOO_FLAT_TO_RENDER"]})))["segments"])
    for code, extra in (("UNRENDERABLE_DEPTH_REVIEW", dict(entity_id=ids["TOO_FLAT_TO_RENDER"])),
                        ("UNRENDERABLE_DEPTH_REVIEW", dict(anchors=anchors((0,0), (.000002,.2), (1,2)))),
                        ("INVALID_DEPTH_PROFILE_MIXED_TRACE", dict(entity_id=ids["CROSS"])),
                        ("STALE_DOCUMENT", dict(expected_revision=before["revision"]-1))):
        with test.subTest(extra=extra):
            await reject(code, **(args | extra))
    test.assertEqual(await ok("get_document"), before)
    test.assertEqual(await ok("get_selection", document_id=before["document_id"]), selection)
    test.assertEqual(await ok("cam_list", document_id=before["document_id"]), cams)
    test.assertEqual({p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}, files)


class MixedDepthReviewTests(unittest.TestCase):
    def test_true_arc_svg_and_distance_depth_are_read_only(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            cmd, server = Commands(), make_server(root)

            def local(ws, name, args):
                try:
                    return {"ok": True, "result": cmd.call_local(name, args, ws)}
                except WorkbenchError as e:
                    return error_reply(e.code, str(e))

            async def request(name, **args):
                return (await server.call_tool(name, args)).structured_content

            with patch("engraving.mcp_bridge.request_tool", side_effect=local):
                asyncio.run(exercise_mixed_depth_review(self, request, root))

    def test_strict_schema_excludes_external_svg_and_paths(self):
        async def exercise():
            server = make_server(Path("."))
            tool = next(x for x in await server.list_tools() if x.name == TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            args = dict(document_id="current", expected_revision=0, entity_id="trace", **SPEC)
            for bad in (dict(svg="<svg/>"), dict(output_path="out.svg"), dict(report={}), dict(expected_revision=True),
                        dict(work_origin_mm=[1, "2"]), dict(anchors=anchors((0,0), (1,float("inf"))))):
                with self.subTest(bad=bad), self.assertRaises(ToolError):
                    await server.call_tool(TOOL, args | bad)

        with patch("engraving.mcp_bridge.request_tool") as wire:
            asyncio.run(exercise())
            wire.assert_not_called()
