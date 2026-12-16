"""Real authored R12 geometry, the temporary pair, and two separate nominal S22 probes."""

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as F
from math import atan2, cos, degrees, dist, radians, sin
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, planar_playback, relief_playback, split_convex_recipe_pair_probe
import test_s18_r12_split_convex_pair as geometry

_TOOL = "inspect_engraving_split_convex_recipe_pair_points"
_TRACE = "on_line"
_REGION = "split_convex_line_pocket"
_LANE_KEYS = ("operation_index", "operation_id", "model_hash", "entity_ids", "frame")


def _segment_distance_sq(xy, a, b):
    x, y = map(F, xy)
    ax, ay = map(F, a[:2])
    bx, by = map(F, b[:2])
    dx, dy = bx-ax, by-ay
    magnitude = dx*dx + dy*dy
    param = max(0, min(1, ((x-ax)*dx+(y-ay)*dy)/magnitude)) if magnitude else 0
    return (x-ax-param*dx)**2 + (y-ay-param*dy)**2


def _arc_midpoint(cut):
    cx, cy = cut["center_mm"][:2]
    angle = radians(cut["start_angle_deg"]+cut["sweep_deg"]/2)
    return [cx + cut["radius_mm"]*cos(angle), cy + cut["radius_mm"]*sin(angle)]


def _touches(xy, cut, radius):
    """Independent signed-angle/endpoint arc reference, exact rational finite line comparison."""
    if cut["type"] == "line":
        return _segment_distance_sq(xy, cut["start_mm"], cut["end_mm"]) <= F(radius)**2
    cx, cy = cut["center_mm"][:2]
    sweep = cut["sweep_deg"]
    phi = degrees(atan2(xy[1]-cy, xy[0]-cx))
    advance = ((phi-cut["start_angle_deg"]) if sweep > 0 else (cut["start_angle_deg"]-phi)) % 360
    endpoint = min(dist(xy, cut["start_mm"][:2]), dist(xy, cut["end_mm"][:2]))
    interior = abs(dist(xy, [cx, cy])-cut["radius_mm"]) if advance <= abs(sweep) else float("inf")
    return min(endpoint, interior) <= radius


def _interpolate(action, t=.5):
    return [a+(b-a)*t for a,b in zip(action["start_mm"][:2], action["end_mm"][:2], strict=True)]


class SplitConvexPairPointTests(unittest.TestCase):
    setUp = geometry.R12SplitConvexPairTests.setUp
    fixture = geometry.R12SplitConvexPairTests.fixture
    prepare = geometry.R12SplitConvexPairTests.prepare
    state = geometry.R12SplitConvexPairTests.state
    tool = geometry.R12SplitConvexPairTests.tool

    def input_from_real_pair(self, *, mirror=False):
        raw, _, spare = self.fixture(mirror=mirror)
        handoff = self.prepare(raw)
        whole = self.tool("preview_engraving_recipe_pair", handoff | {"limit": 1})
        traced = {}
        lanes = []
        for index, row in enumerate(whole["operations"]):
            bindings = {key: row[key] for key in _LANE_KEYS}
            cursor, steps = 0, []
            while cursor is not None:
                page = self.c.preview_engraving_recipe_pair(
                    **handoff, batch_hash=whole["batch_hash"], operation_index=index, offset=cursor, limit=100,
                )["page"]
                steps.extend(page["steps"])
                cursor = page["next_offset"]
            traced[row["kind"]] = steps
            lanes.append(bindings)
        trace = next(row for row in whole["operations"] if row["kind"] == _TRACE)
        region = next(row for row in whole["operations"] if row["kind"] == _REGION)
        trace_radius = trace["tool"]["diameter_mm"]/2
        cuts = [row for row in traced[_TRACE] if row["motion"] == "cut" and row["path_ref"][0] == 0]
        plus, minus = (next(row for row in cuts if row["sweep_deg"]*sign > 0) for sign in (1, -1))
        plus_mid, minus_mid = _arc_midpoint(plus), _arc_midpoint(minus)
        chord_middle = _interpolate(minus)
        self.assertGreater(_segment_distance_sq(minus_mid, minus["start_mm"], minus["end_mm"]), F(trace_radius)**2)
        travel = next(row for row in traced[_TRACE] if row["motion"] == "connect")
        candidates = (_interpolate(travel, t) for t in (.25, .5, .75, .375, .625))
        travel_only = next(xy for xy in candidates if not any(_touches(xy, cut, trace_radius) for cut in cuts))
        self.assertFalse(any(_touches(chord_middle, cut, trace_radius) for cut in cuts))
        lanes[trace["operation_index"]]["points_work_xy_mm"] = [plus_mid, minus_mid, chord_middle, travel_only]
        rightward = next(row for row in traced[_REGION] if row["motion"] == "cut")
        finite = _interpolate(rightward)
        beyond = [rightward["end_mm"][0] + region["tool"]["diameter_mm"], finite[1]]
        # Same numeric XY was a trace hit; no implicit coordinate conversion or cross-lane hit.
        clean = [30., -20.]
        lanes[region["operation_index"]]["points_work_xy_mm"] = [finite, beyond, plus_mid, clean]
        self.c.select_entities([spare])
        return handoff | {"lanes": lanes, "batch_hash": whole["batch_hash"]}, whole, traced

    def complete(self, mirror):
        query, batch, by_kind = self.input_from_real_pair(mirror=mirror)
        before = self.state()
        with patch.object(self.c, "_engraving_recipe_pair_snapshot", wraps=self.c._engraving_recipe_pair_snapshot) as calc:
            result = self.tool(_TOOL, query)
            calc.assert_called_once()
        self.assertEqual(self.c.inspect_engraving_split_convex_recipe_pair_points(**query), result)
        self.assertEqual(result["scope"], "offline_split_convex_recipe_pair_point_probe")
        self.assertEqual(result["source_batch_hash"], batch["batch_hash"])
        self.assertEqual(result["evaluated_motion"], "cut_only")
        self.assertEqual(result["probe_hash"], cam.canonical_digest({k: v for k,v in result.items() if k != "probe_hash"}))
        for key in ("coverage_verified", "physical_verified", "machine_ready", "active_cam_operation",
                    "inter_operation_motions_generated", "supports_save", "supports_export", "writes_files"):
            self.assertIs(result[key], False)
        for lane, summary in zip(result["lanes"], batch["operations"], strict=True):
            index, kind = lane["operation_index"], lane["kind"]
            self.assertEqual({k: lane[k] for k in _LANE_KEYS}, {k: summary[k] for k in _LANE_KEYS})
            self.assertEqual(lane["s14_model_hash"], summary["s14_model_hash"])
            self.assertEqual(lane["tool"], summary["tool"])
            self.assertEqual(lane["source"], summary["source"])
            points = query["lanes"][index]["points_work_xy_mm"]
            steps = by_kind[kind]
            self.assertEqual(lane["point_action_checks"], len(points)*sum(row["motion"] == "cut" for row in steps))
            source_witness = set()
            for frame in lane["frames"]:
                layer = frame["layer_index"]
                valid = [s for s in steps if layer is not None and s["path_ref"][0] <= layer and s["motion"] == "cut"]
                self.assertEqual(len(frame["samples"]), len(points))
                for point_index, (sample, xy) in enumerate(zip(frame["samples"], points, strict=True)):
                    hits = [s for s in valid if _touches(xy, s, lane["tool"]["diameter_mm"]/2)]
                    most_recent_depth = min((s["end_mm"][2] for s in hits), default=0.)
                    first = hits[0]["index"] if hits else None
                    lower = next((s["index"] for s in hits if s["end_mm"][2] == most_recent_depth), None)
                    self.assertEqual(sample, {"index": point_index, "xy_mm": xy,
                                             "status": "lowered" if hits else "unreached", "z_mm": most_recent_depth,
                                             "first_contact_action_index": first, "last_lowering_action_index": lower})
                    source_witness.update(action for action in (first, lower) if action is not None)
            self.assertEqual([a["index"] for a in lane["cut_actions"]], sorted(source_witness))
            for row in lane["cut_actions"]:
                self.assertEqual({k: v for k,v in row.items() if k != "scan_witness"}, steps[row["index"]])
                if kind == _REGION:
                    original = summary["scan_rows"][row["path_ref"][1]]
                    proof = row["scan_witness"]
                    self.assertEqual([proof["layer_index"], proof["scan_row"]], row["path_ref"])
                    for side in ("start", "end"):
                        self.assertEqual(proof[side+"_edges"], [
                            {"edge_index": i, **summary["source_edges"][i]} for i in original[side+"_edge_indices"]
                        ])
                else:
                    self.assertNotIn("scan_witness", row)
            if kind == _TRACE:
                self.assertEqual({row["sweep_deg"] < 0 for row in lane["cut_actions"]}, {True, False})
                self.assertEqual([s["status"] for s in lane["frames"][-1]["samples"]],
                                 ["lowered", "lowered", "unreached", "unreached"])
            else:
                self.assertEqual([s["status"] for s in lane["frames"][-1]["samples"]],
                                 ["lowered", "unreached", "unreached", "unreached"])
                self.assertEqual(lane["split_convex_pair_witness_hash"], summary["split_convex_pair_witness_hash"])
                self.assertEqual(lane["source_edges"], summary["source_edges"])
        self.assertEqual(result["point_action_checks"], sum(row["point_action_checks"] for row in result["lanes"]))
        self.assertEqual(self.state(), before)

    def test_true_arcs_versus_chord_and_virtual_traverse_near(self):
        self.complete(False)

    def test_mirrored_far_both_untied_frames_and_clearance_lane_first(self):
        self.complete(True)

    def deny(self, request, code):
        before = self.state()
        problem = self.tool(_TOOL, request, error=True)
        self.assertEqual(problem["code"], code, problem)
        self.assertTrue({"probe_hash", "lanes", "frames", "page"}.isdisjoint(problem), problem)
        self.assertEqual(self.state(), before)
        return problem

    def test_late_point_source_stale_bad_model_and_strict_scope_atomic(self):
        request, _, _ = self.input_from_real_pair()
        self.deny(request | {"batch_hash": "1"*64}, "PREVIEW_MISMATCH")
        for edit, code in (
            (lambda a: a["lanes"].reverse(), "INVALID_ARGUMENT"),
            (lambda a: a["lanes"][1]["entity_ids"].reverse(), "PREVIEW_MISMATCH"),
            (lambda a: a["lanes"][1].update(model_hash="a"*64), "PREVIEW_MISMATCH"),
            (lambda a: a["lanes"][1].update(frame=a["lanes"][0]["frame"]), "PREVIEW_MISMATCH"),
            (lambda a: a["lanes"][1]["points_work_xy_mm"].append([50., -180.]), "PLANAR_PROBE_OUTSIDE_STOCK"),
        ):
            with self.subTest(code=code):
                bad = deepcopy(request)
                edit(bad)
                with patch.object(planar_playback._PreparedProbe, "evaluate",
                                  side_effect=AssertionError("不得返回第一道或早帧")):
                    self.deny(bad, code)
        for edit in (
            lambda obj: obj.update(offset=0),
            lambda obj: obj.update(path="forbidden.dxf"),
            lambda obj: obj.pop("batch_hash"),
            lambda obj: obj["lanes"][1]["points_work_xy_mm"].extend([[float(i), .125] for i in range(17)]),
            lambda obj: obj["operations"][1].update(kind="rectangular_island_pocket"),
        ):
            mismatch = deepcopy(request)
            edit(mismatch)
            with self.assertRaises(ToolError):
                self.tool(_TOOL, mismatch)
        source = self.c._engraving_recipe_pair_snapshot

        def bad_tail(**kwargs):
            paths, summary = source(**kwargs)
            last = paths[-1]
            retract = last.steps[-1]
            damaged = replace(retract, end=(*retract.end[:2], retract.end[2]+.25))
            return (paths[0], replace(last, steps=last.steps[:-1]+(damaged,))), summary

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=bad_tail):
            with patch.object(planar_playback._PreparedProbe, "evaluate", side_effect=AssertionError("坏尾不能输出")):
                self.deny(request, "PREVIEW_MISMATCH")
        def changed_stock(**kwargs):
            paths, summary = source(**kwargs)
            summary["operations"][1]["stock"] = summary["operations"][1]["stock"] | {"thickness_mm": 19.}
            return paths, summary

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=changed_stock):
            self.deny(request, "PREVIEW_MISMATCH")
        picked = request["lanes"][1]["entity_ids"][-1]
        self.c.set_contour_roles([{"entity_id": picked, "role": "ignore"}], **self.c.guard())
        self.deny(request, "STALE_DOCUMENT")
        self.c.undo(**self.c.guard())
        self.deny(request, "STALE_DOCUMENT")

    def test_report_and_total_check_budget_do_not_return_partial_reports(self):
        request, _, _ = self.input_from_real_pair()
        baseline = self.tool(_TOOL, request)
        with patch.object(relief_playback, "MAX_POINT_TESTS", baseline["point_action_checks"]-1):
            with patch.object(planar_playback._PreparedProbe, "evaluate", side_effect=AssertionError("先核总预算")):
                self.deny(request, "RELIEF_PLAYBACK_LIMIT")
        with patch.object(split_convex_recipe_pair_probe, "MAX_REPORT_BYTES", 1):
            self.deny(request, "RELIEF_PLAYBACK_LIMIT")


if __name__ == "__main__":
    unittest.main()
