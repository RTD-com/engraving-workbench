"""Read-only Region/MCP checks on independently authored wood-CAD geometry."""

import asyncio
import json
from math import nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import engraving_region
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_engraving_intent import mark


class EngravingRegionTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root / "完整性检查.txt").write_bytes(b"public synthetic work object")

    def circle(self, x, y, radius, **kwargs):
        return self.c.create_circle([x, y], radius, **self.c.guard(), **kwargs)["entity_id"]

    def polygon(self, verts, closed=True, **kwargs):
        return self.c.create_polyline(verts, closed, **self.c.guard(), **kwargs)["entity_id"]

    def state(self):
        doc = self.c.document
        return (doc.drawing, doc.selection, doc.selection_epoch, doc.revision, doc._index, tuple(doc._history),
                tuple((file.name, file.read_bytes()) for file in self.root.iterdir()))

    def inputs(self, rim, children, annotations=None):
        assignments = [mark(rim, "pocket"), *(mark(child, "island") for child in children)]
        if annotations is not None:
            assignments = annotations
        guards = self.c.guard()
        intent = self.c.preview_engraving_intent(assignments, **guards)
        return dict(assignments=assignments, draft_hash=intent["draft_hash"], pocket_id=rim, island_ids=children, **guards)

    def inspect(self, rim, children, annotations=None):
        return self.c.inspect_engraving_region(**self.inputs(rim, children, annotations))

    def refuse(self, code, fn, *args, **kwargs):
        with self.assertRaises(WorkbenchError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)

    def test_true_circle_one_ulp_inside_and_exact_tangent(self):
        outer = self.circle(0, 0, 10)
        center = self.circle(0, 0, 2)
        shifted = self.circle(3, -4, 2)
        barely_inside = self.circle(nextafter(8.0, 0), 0, 2)
        touching = self.circle(8.0, 0, 2)
        outside = self.circle(nextafter(8.0, 10), 0, 2)
        equal = self.circle(0, 0, 10)
        before = self.state()
        for item, relation, valid, mode in (
            (center, "strict_inside", True, "annular_pocket"),
            (shifted, "strict_inside", True, "eccentric_pocket"),
            (barely_inside, "strict_inside", True, None),
            (touching, "touching", False, None),
            (outside, "not_contained", False, None),
            (equal, "coincident", False, None),
        ):
            with self.subTest(relation=relation, item=item):
                result = self.inspect(outer, [item])
                self.assertTrue(result["topology_checked"])
                self.assertIs(result["topology_valid"], valid)
                self.assertEqual(result["s18_candidate_mode"], mode)
                self.assertEqual(result["islands"][0]["relation"], relation)
                self.assertFalse(result["toolpath_generated"])
                self.assertFalse(result["machine_ready"])
        self.assertEqual(self.state(), before)

    def test_notch_full_disk_containment_and_pair_relations_normal_far_and_mirrored(self):
        outline = [(0, 0), (46, 0), (46, 34), (29, 34), (29, 20), (15, 20), (15, 34), (0, 34)]
        for ox, oy, mirror in ((0, 0, 1), (705_120, -514_216, -1)):
            with self.subTest(ox=ox):
                def at(u, v):
                    return ox + mirror * u, oy + v
                outer = self.polygon([at(u, v) for u, v in outline])
                first = self.circle(*at(5, 25), 1.5)
                second = self.circle(*at(10, 25), 1.5)
                tangent = self.circle(*at(8, 25), 1.5)
                nested = self.circle(*at(5, 25), 0.75)
                cuts_notch = self.circle(*at(12, 25), 3.125)
                exact_notch = self.circle(*at(12, 25), 3)
                before = self.state()
                result = self.inspect(outer, [second, first])
                self.assertEqual((result["status"], result["s18_candidate_mode"]), ("verified", "cutout_island_pocket"))
                self.assertEqual(result["pairs"], [{"island_ids": [second, first], "relation": "separate"}])
                self.assertEqual([row["entity_id"] for row in result["islands"]], [second, first])
                for item, relation in ((tangent, "touching"), (nested, "overlap_or_nested")):
                    invalid = self.inspect(outer, [first, item])
                    self.assertEqual([row["relation"] for row in invalid["islands"]], ["strict_inside"]*2)
                    self.assertEqual(invalid["pairs"][0]["relation"], relation)
                    self.assertFalse(invalid["topology_valid"])
                    self.assertIsNone(invalid["s18_candidate_mode"])
                for item, relation in ((cuts_notch, "not_contained"), (exact_notch, "touching")):
                    row = self.inspect(outer, [item])["islands"][0]
                    self.assertEqual((row["relation"], row["nearest_edge_index"]), (relation, 5))
                self.assertEqual(self.state(), before)

    def test_slanted_candidate_other_simple_polygon_and_invalid_source_boundaries(self):
        island = self.circle(18, 12, 1.5)
        slanted = self.polygon([(0, 0), (42, 0), (44, 16), (35, 19), (42, 38),
                                (6, 41), (8, 26), (1, 17)])
        triangle = self.polygon([(0, 0), (43, 0), (19, 41)])
        bow = self.polygon([(0, 0), (40, 40), (0, 40), (40, 0)])
        backtrack = self.polygon([(0, 0), (43, 0), (40, 0), (40, 40), (0, 40)])
        mild_collinear = self.polygon([(0, 0), (20, 0), (40, 0), (40, 40), (0, 40)])
        close = self.polygon([(0, 0), (40, 0), (40, 40), (0, 40), (0, 0.125)], False)
        coincident = self.polygon([(0, 0), (40, 0), (40, 40), (0, 40), (0, 0)], False)
        mixed = self.polygon([(0, 0, 0.25), (42, 0), (40, 40), (0, 40)])
        before = self.state()
        self.assertEqual(self.inspect(slanted, [island])["s18_candidate_mode"], "slanted_island_pocket")
        for rim in (triangle, mild_collinear):
            preview = self.inspect(rim, [island])
            self.assertTrue(preview["topology_valid"])
            self.assertIsNone(preview["s18_candidate_mode"])
        for shape, code in ((bow, "SELF_CONTACT_OR_CROSSING"), (backtrack, "ADJACENT_BACKTRACK")):
            result = self.inspect(shape, [island])
            self.assertEqual(result["status"], "invalid")
            self.assertTrue(result["topology_checked"])
            self.assertEqual(result["diagnostics"], [{"code": code, "entity_ids": [shape]}])
            self.assertEqual(result["islands"][0]["relation"], "not_checked")
        for rim in (close, coincident, mixed):
            ann = [mark(rim, "pocket", endpoint_intent="preview_close", max_gap_mm=.25), mark(island, "island")]
            result = self.inspect(rim, [island], ann)
            self.assertEqual(result["status"], "unsupported")
            self.assertFalse(result["topology_checked"])
            self.assertIsNone(result["topology_valid"])
            self.assertFalse(result["perimeter"]["preview_closure_applied"])
            self.assertIsNone(result["s18_candidate_mode"])
        self.assertEqual(self.inspect(close, [island], [
            mark(close, "pocket", endpoint_intent="preview_close", max_gap_mm=.25), mark(island, "island"),
        ])["perimeter"]["endpoint_state"], "closure_proposed_only")
        self.assertEqual(self.state(), before)

    def test_bounded_explicit_pairing_versions_and_no_implicit_scanning(self):
        outer = self.polygon([(0, 0), (35, 0), (35, 33), (0, 33)])
        a = self.circle(5, 7, 1.5)
        b = self.circle(15, 15, 2)
        missing_ann = self.circle(25, 24, 3)
        self.c.create_layer("冻结参考", **self.c.guard())
        blocked = self.circle(7, 12, 1, layer="冻结参考")
        self.c.update_layer("冻结参考", frozen=True, locked=True, **self.c.guard())
        self.c.select_entities([missing_ann])
        anns = [mark(outer, "pocket"), mark(a, "island"), mark(b, "hold"), mark(blocked, "island")]
        inputs = self.inputs(outer, [a], anns)
        before = self.state()
        with (patch.object(engraving_region.cam, "preview", side_effect=AssertionError("must not generate")) as gen,
              patch.object(engraving_region.pocket, "raster_lines", side_effect=AssertionError("must not scan")) as raster):
            result = self.c.inspect_engraving_region(**inputs)
            gen.assert_not_called()
            raster.assert_not_called()
            self.assertEqual(result["s18_candidate_mode"], "pocket_raster")
            self.assertEqual([row["entity_id"] for row in result["islands"]], [a])
        for ids in ([a, b], [a, blocked], [a, missing_ann]):
            self.refuse("ENGRAVING_REGION_TARGET", self.c.inspect_engraving_region, **(inputs | {"island_ids": ids}))
        for ids in ([], [a, a], [outer], [str(i) for i in range(99)]):
            self.refuse("INVALID_ARGUMENT", self.c.inspect_engraving_region, **(inputs | {"island_ids": ids}))
        self.refuse("STALE_ENGRAVING_INTENT", self.c.inspect_engraving_region,
                    **(inputs | {"assignments": [mark(outer, "pocket"), mark(a, "hold")]}))
        self.assertEqual(before, self.state())
        self.c.move_entities([a], [.25, .125], **self.c.guard())
        self.refuse("STALE_DOCUMENT", self.c.inspect_engraving_region, **inputs)
        self.refuse("STALE_ENGRAVING_INTENT", self.c.inspect_engraving_region, **(inputs | self.c.guard()))

    def test_real_registered_mcp_is_read_only(self):
        outer = self.circle(1, 2, 12)
        child = self.circle(5, 7, 2)
        params = self.inputs(outer, [child])
        expected = self.c.inspect_engraving_region(**params)
        before = self.state()
        method = "inspect_engraving_region"

        def request(ws, tool, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=ws),
                                               json.dumps({"tool": tool, "arguments": args}).encode())

        async def verify():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                server = make_server(self.root)
                report = (await server.call_tool(method, params)).structured_content["result"]
                self.assertEqual(report, expected)
                with self.assertRaises(ToolError):
                    await server.call_tool(method, params | {"simulate": True})
                with self.assertRaises(ToolError):
                    await server.call_tool(method, params | {"island_ids": []})

        asyncio.run(verify())
        self.assertEqual(self.state(), before)
