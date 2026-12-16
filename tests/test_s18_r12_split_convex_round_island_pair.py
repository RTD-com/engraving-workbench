"""Real R12 trace + finite original-LINE/CIRCLE keepout, temporary pair tools only."""

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as F
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import engraving_recipe, pocket_split_convex_round_island as clearing
from engraving.commands import Commands
from engraving.document import WorkbenchError
from test_engraving_intent import mark
import test_s18_r12_split_convex_pair as split
import test_s18_split_convex_line_round_island as independent

_KIND = clearing.MODE
_PREPARE, _PREVIEW = "prepare_engraving_recipe_pair", "preview_engraving_recipe_pair"


class R12SplitConvexRoundIslandPairTests(unittest.TestCase):
    setUp = split.R12SplitConvexPairTests.setUp
    tool = split.R12SplitConvexPairTests.tool
    state = split.R12SplitConvexPairTests.state
    prepare = split.R12SplitConvexPairTests.prepare
    deny = split.R12SplitConvexPairTests.deny

    def fixture(self, *, mirror=False, tangent=False):
        origin = (572_140.625, -462_382.125) if mirror else (9.375, -15.625)
        wind = -1 if mirror else 1

        def at(x, y):
            return origin[0]+wind*x, origin[1]+y

        points = tuple(at(*p) for p in ((0., 0.), (53., 0.), (61., 33.), (33., 48.), (1., 42.), (-6., 18.)))
        radius = 5.0 if tangent else 7.375
        center = at(22.75, radius if tangent else 22.125)
        dxf = ezdxf.new("R12")
        dxf.encoding = "gbk"
        dxf.header["$DWGCODEPAGE"] = "ANSI_936"
        layout = dxf.modelspace()
        for name in ("正弧", "带负凸度", "保留圈", "别的圈", *(f"原线 {i}" for i in range(len(points)))):
            dxf.layers.new(name)
        layout.add_arc(at(-51, 2), 2.625, 305, 83, dxfattribs={"layer": "正弧"})
        layout.add_polyline2d([(*at(-59, 16), -.75), (*at(-52, 21), 0.)], format="xyb", dxfattribs={"layer": "带负凸度"})
        layout.add_circle(center, radius, dxfattribs={"layer": "保留圈"})
        layout.add_circle(at(43, 20), 2.625, dxfattribs={"layer": "别的圈"})
        for i in reversed(range(len(points))):
            a, b = points[i], points[(i+1) % len(points)]
            native = (b, a) if i%2 == 0 else (a, b)
            layout.add_line(*native, dxfattribs={"layer": f"原线 {i}"})
        path = self.workspace / ("圆与外边相切.dxf" if tangent else "显式留圆与两道.dxf")
        dxf.saveas(path)
        self.tool("import_dxf", {"path": path.name, "source_unit": "mm", **self.c.guard()})
        by_layer = {e.layer: e.id for e in self.c.document.drawing.entities}
        edges = [{"entity_id": by_layer[f"原线 {i}"], "reverse": i%2 == 0} for i in range(len(points))]
        if mirror:
            edges, points = edges[2:]+edges[:2], points[2:]+points[:2]
        ids = [edge["entity_id"] for edge in edges]
        trace = [by_layer["正弧"], by_layer["带负凸度"]]
        island, decoy = by_layer["保留圈"], by_layer["别的圈"]
        self.c.set_contour_roles([mark(ids[-1], "outline"), mark(island, "region"), mark(decoy, "ignore")], **self.c.guard())
        self.c.select_entities([decoy, ids[0]])

        def recipe(kind, label, work_origin, bounds, cutter, *, region=False):
            sources = dict.fromkeys(("mode", "depth_mm", "max_stepdown_mm", "safety_z_mm", "stock", "tool", "frame",
                                     "stepover_mm" if region else "compensation"), "operator_confirmed")
            return {"mode": kind, "units": "mm", "depth_mm": 2.125 if region else 1.125,
                    "max_stepdown_mm": 1.125 if region else .625, "safety_z_mm": 5.25 if region else 3.875,
                    "stock": {"stock_id": f"stock-{label}", "bounds_work_mm": bounds, "thickness_mm": 8.25},
                    "tool": {"tool_id": f"tool-{label}", "diameter_mm": cutter, "kind": "flat_end"},
                    "frame": {"frame_id": f"frame-{label}", "origin_drawing_xy_mm": list(work_origin),
                              "xy_axes": "drawing_xy_aligned", "z_zero": "stock_top"},
                    "sources": sources}

        a = recipe("on_line", "trace", at(-48, 6), [-31, -28, 33, 29], 1.125)
        b = recipe(_KIND, "rim", at(.375, -.625), [-91, -28, 82, 68], 4.125, region=True)
        operations = [{"kind": "on_line", "recipe": a | {"entity_ids": trace, "compensation": "none"}},
                      {"kind": _KIND, "edges": edges, "island_id": island, "recipe": b | {"stepover_mm": 3.125}}]
        if mirror:
            operations.reverse()
        assignments = [{"entity_id": key, "role": "on_line", "endpoint_intent": "keep"} for key in trace] + [
            {"entity_id": key, "role": "pocket", "endpoint_intent": "keep"} for key in reversed(ids)] + [
            {"entity_id": island, "role": "island", "endpoint_intent": "keep"}]
        return dict(assignments=assignments, operations=operations, **self.c.guard()), (points, center, radius, wind, decoy)

    def steps(self, prepared, overall, index):
        out, offset = [], 0
        while offset is not None:
            page = self.tool(_PREVIEW, prepared | {"operation_index": index, "batch_hash": overall["batch_hash"],
                                                   "offset": offset, "limit": 100})
            self.assertEqual(page["batch_hash"], overall["batch_hash"])
            self.assertEqual(page["operations"], overall["operations"])
            self.assertEqual(page["page"]["model_hash"], overall["operations"][index]["model_hash"])
            out.extend(page["page"]["steps"])
            offset = page["page"]["next_offset"]
        return out

    def verify(self, mirror):
        declaration, (polygon, center, radius, wind, decoy) = self.fixture(mirror=mirror)
        c = self.c
        before = self.state()
        with patch.object(c, "_convex_line_round_island_toolpath_snapshot", side_effect=AssertionError("prepare ran the toolpath")):
            handoff = self.prepare(declaration)
        start = self.tool(_PREVIEW, handoff | {"limit": 2})
        self.assertEqual(start, c.preview_engraving_recipe_pair(**handoff, limit=2))
        rim_at, trace_at = (0,1) if mirror else (1,0)
        request = handoff["operations"][rim_at]
        ids = [row["entity_id"] for row in request["edges"]]
        island_id = request["island_id"]
        self.assertEqual(start["same_declared_context"], {"stock": False, "tool": False, "frame": False})
        self.assertTrue(all(start[key] is False for key in ("machine_ready", "supports_save", "supports_export",
                                                           "inter_operation_motions_generated")))
        lane = start["operations"][rim_at]
        self.assertEqual(lane["entity_ids"], ids+[island_id])
        self.assertEqual(lane["source"]["entity_ids"], ids+[island_id])
        self.assertEqual(lane["source_edges"], request["edges"])
        self.assertEqual(lane["island_ids"], [island_id])
        self.assertNotIn(decoy, lane["source"]["entity_ids"])
        self.assertNotIn("pocket_id", lane)
        self.assertFalse(lane["coverage_verified"])
        self.assertEqual(lane["round_island_pair_witness_hash"], engraving_recipe.round_island_pair_witness_hash(lane))
        for index, row in enumerate(start["operations"]):
            recipe = declaration["operations"][index]["recipe"]
            for key in ("stock", "tool", "frame"):
                self.assertEqual(row[key], recipe[key])
        arcs = [step for step in self.steps(handoff, start, trace_at) if step["type"] == "arc"]
        self.assertEqual({step["sweep_deg"] < 0 for step in arcs if step["motion"] == "cut"}, {True, False})
        actual = self.steps(handoff, start, rim_at)
        standalone = independent.SplitConvexLineRoundIslandTests.request(self, request["edges"], island_id,
            origin=request["recipe"]["frame"]["origin_drawing_xy_mm"], tool_diameter_mm=4.125,
            stepover_mm=3.125, depth_mm=2.125, max_stepdown_mm=1.125, safety_z_mm=5.25,
            stock_bounds_mm=request["recipe"]["stock"]["bounds_work_mm"])
        # Same geometry and safety parameters; the independently declared
        # tool/stock/frame labels are different, not an alias of the pair.
        one = self.tool("preview_convex_line_round_island_toolpath", standalone | {"limit": 3})
        self.assertEqual(one["steps"], actual[:3])
        self.assertEqual(one["scan_spans"], lane["scan_spans"])

        ox, oy = map(F, lane["frame"]["origin_drawing_xy_mm"])
        disk = tuple(map(F, center))
        tool_radius = F(lane["tool"]["diameter_mm"])/2
        covered = set()
        for step in actual:
            if step["motion"] == "connect":
                self.assertEqual(step["start_mm"][2], step["end_mm"][2])
                self.assertEqual(step["start_mm"][2], 5.25)
            if step["motion"] != "cut":
                continue
            layer, path_index = step["path_ref"]
            span = lane["scan_spans"][path_index]
            a = (F(step["start_mm"][0])+ox, F(step["start_mm"][1])+oy)
            b = (F(step["end_mm"][0])+ox, F(step["end_mm"][1])+oy)
            self.assertEqual((step["start_mm"][:2], step["end_mm"][:2]),
                             (span["start_work_xy_mm"], span["end_work_xy_mm"]))
            for point in (a,b):
                for p,q in zip(polygon, polygon[1:]+polygon[:1], strict=True):
                    v = independent.sub(tuple(map(F,q)), tuple(map(F,p)))
                    d = wind * independent.cross(v, independent.sub(point, tuple(map(F,p))))
                    self.assertGreater(d, 0)
                    self.assertGreater(d*d, tool_radius*tool_radius*independent.dot(v,v))
            self.assertGreater(independent.distance_sq(disk, a, b), (F(radius)+tool_radius)**2)
            for limit in span["start_limits"]+span["end_limits"]:
                if limit["kind"] == "island":
                    self.assertEqual(limit["entity_id"], island_id)
                else:
                    self.assertEqual(limit["entity_id"], ids[limit["edge_index"]])
            if span["scan_row"] in lane["both_sides_of_original_island_scan_rows"]:
                covered.add((layer, span["scan_row"], span["fragment"]))
        self.assertEqual(covered, {(i,row,side) for i in range(2) for row in lane["both_sides_of_original_island_scan_rows"]
                                   for side in ("left_of_island", "right_of_island")})
        self.assertTrue(covered)
        self.assertEqual(self.state(), before)

    def test_near_original_r12_distinct_tools_real_arcs_and_whole_circle_clearance(self):
        self.verify(False)

    def test_mirrored_far_r12_region_first_preserves_actual_original_witnesses(self):
        self.verify(True)

    def test_prepare_rejects_source_alias_role_non_circle_tangent_and_exact_order(self):
        declaration, (_, _, _, _, decoy) = self.fixture()
        island = declaration["operations"][1]["island_id"]
        original = self.state()
        for change in (
            lambda d: d["operations"][1].update(island_id=decoy),
            lambda d: d["assignments"][-1].update(role="hold"),
            lambda d: d["assignments"].append({"entity_id": decoy, "role": "island", "endpoint_intent": "keep"}),
            lambda d: d["assignments"][-1].update(endpoint_intent="preview_close", max_gap_mm=.25),
            lambda d: d["assignments"][0].update(endpoint_intent="inspect_keep"),
            lambda d: d["operations"][1]["edges"].reverse(),
            lambda d: d["operations"][1]["edges"][-1].update(reverse=not d["operations"][1]["edges"][-1]["reverse"]),
            lambda d: (d["operations"][1].update(island_id=d["operations"][0]["recipe"]["entity_ids"][0]),
                       d["assignments"][0].update(role="island"), d["assignments"].pop()),
        ):
            bad = deepcopy(declaration)
            change(bad)
            report = self.tool(_PREPARE, bad)
            self.assertEqual(report["status"], "blocked")
            self.assertIsNone(report["handoff"])
            self.assertFalse(report["toolpath_generated"])
            self.assertEqual(self.state(), original)
        invalid = deepcopy(declaration)
        invalid["operations"][1]["island_id"] = invalid["operations"][1]["edges"][-1]["entity_id"]
        self.assertEqual(self.tool(_PREPARE, invalid, error=True)["code"], "INVALID_ARGUMENT")
        not_full = deepcopy(declaration)
        del not_full["operations"][1]["recipe"]["stepover_mm"]
        report = self.tool(_PREPARE, not_full)
        self.assertEqual(report["operations"][1]["missing_fields"], ["stepover_mm"])
        self.assertIsNone(report["handoff"])

        self.c.update_layer("保留圈", locked=True, **self.c.guard())
        report = self.tool(_PREPARE, declaration | self.c.guard())
        self.assertEqual(report["operations"][1]["issues"][0]["code"], "ENGRAVING_RECIPE_TARGET")
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.entities[2].id, island)
        self.c = Commands()
        tangent, _ = self.fixture(tangent=True)
        report = self.tool(_PREPARE, tangent)
        self.assertEqual(report["operations"][1]["issues"][0]["code"], "POCKET_ISLAND_OUTSIDE")
        self.assertIsNone(report["handoff"])

    def test_late_bad_path_stale_hashes_and_temporary_scope_never_return_one_lane_or_save(self):
        declared, _ = self.fixture()
        c = self.c
        ready = self.prepare(declared)
        reported = self.tool(_PREVIEW, ready | {"limit": 1})
        digest = reported["batch_hash"]
        altered = deepcopy(ready)
        edges = altered["operations"][1]["edges"]
        altered["operations"][1]["edges"] = edges[1:]+edges[:1]
        self.deny(altered | {"limit": 1}, "STALE_ENGRAVING_REGION")
        altered = deepcopy(ready)
        altered["operations"][1]["recipe"]["spindle_rpm"] = 8000.
        self.deny(altered | {"limit": 1}, "STALE_ENGRAVING_RECIPE")
        self.deny(ready | {"operations": ready["operations"][::-1], "limit": 1, "batch_hash": digest}, "PREVIEW_MISMATCH")
        with self.assertRaises(ToolError):
            self.tool(_PREVIEW, ready | {"operations": [ready["operations"][0], ready["operations"][1] | {"pocket_id": edges[0]["entity_id"]}]})
        alt = deepcopy(declared)
        alt["operations"][1]["recipe"]["tool"]["diameter_mm"] = 29.
        bad = self.prepare(alt)
        self.deny(bad | {"limit": 1}, "POCKET_CLEARANCE")

        native = c._convex_line_round_island_toolpath_snapshot

        def bad_tail(*args):
            path, report = native(*args)
            return replace(path, steps=path.steps[:-1]), report

        with patch.object(c, "_convex_line_round_island_toolpath_snapshot", side_effect=bad_tail):
            self.deny(ready | {"limit": 1}, "PREVIEW_MISMATCH")
        frozen, summary = c._engraving_recipe_pair_snapshot(**ready, allow_round_island=True)
        replaced = deepcopy(summary)
        replaced["operations"][1]["scan_spans"][-1]["end_limits"][0]["entity_id"] = "another-original"
        with self.assertRaisesRegex(WorkbenchError, "扫描见证"):
            c._page_engraving_recipe_pair((frozen, replaced), 0, 0, 1, digest)

        replaced = deepcopy(summary)
        replaced["operations"][0]["tool"]["tool_id"] = "not-the-reviewed-tool"
        with self.assertRaisesRegex(WorkbenchError, "整组见证或道序"):
            c._page_engraving_recipe_pair((frozen, replaced), 1, 0, 1, digest)

        before = self.state()
        for action in (
            lambda: c.inspect_engraving_recipe_pair_eng_requirements(**ready, batch_hash=digest),
            lambda: c.inspect_engraving_split_convex_recipe_pair_points(**ready, batch_hash=digest, lanes=[]),
            lambda: c.capture_engraving_recipe_pair_preset(ready, **c.guard()),
            lambda: c.confirm_project_split_convex_recipe_pair_plan("不可固化", ready, digest, confirmed=True, **c.guard()),
        ):
            with self.assertRaises(WorkbenchError) as rejected:
                action()
            self.assertEqual(rejected.exception.code, "INVALID_ARGUMENT")
        self.assertEqual(self.state(), before)
        for tool, args in (
            ("inspect_engraving_recipe_pair_eng_requirements", ready | {"batch_hash": digest}),
            ("inspect_engraving_split_convex_recipe_pair_points", ready | {
                "batch_hash": digest, "lanes": [{"operation_index": i, "points_work_xy_mm": [[1., 2.]]} for i in (0,1)]}),
            ("capture_engraving_recipe_pair_preset", {"handoff": ready, **c.guard()}),
            ("confirm_project_split_convex_recipe_pair_plan",
             {"name": "不可固化", "handoff": ready, "batch_hash": digest, "confirmed": True, **c.guard()}),
        ):
            with self.assertRaises(ToolError):
                self.tool(tool, args)
        self.assertEqual(self.state(), before)
        c.move_entities([ready["operations"][1]["island_id"]], [.125, 0], **c.guard())
        self.deny(ready | {"limit": 1}, "STALE_DOCUMENT")
        self.deny(ready | c.guard() | {"limit": 1}, "STALE_ENGRAVING_INTENT")
