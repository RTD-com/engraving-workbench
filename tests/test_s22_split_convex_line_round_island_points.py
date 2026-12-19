"""Explicit S22 probes of the actual registered S18 LINE/CIRCLE path."""

from dataclasses import replace
from fractions import Fraction as F
from math import inf, nextafter, sqrt
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, planar_playback, relief_playback, split_convex_round_island_probe as probe
from engraving.commands import Commands
from test_engraving_intent import mark
from test_s13_machining_setup import declare
import test_s18_split_convex_line_round_island as core

_TOOL = "inspect_convex_line_round_island_preview_points"
_PREVIEW = core._TOOL


class SplitConvexRoundIslandPointTests(unittest.TestCase):
    helpers = core.SplitConvexLineRoundIslandTests
    setUp, tool, state = helpers.setUp, helpers.tool, helpers.state
    import_original, request, all_steps = helpers.import_original, helpers.request, helpers.all_steps

    def fixture(self, *, far=False):
        edges, _, island, other, centre, origin, _ = self.import_original(far=far)
        params = self.request(edges, island, origin)
        return params, other, centre

    def arguments(self, args, points):
        page = self.tool(_PREVIEW, args | {"limit": 1})
        return args | {key: page[key] for key in ("model_hash", "scan_witness_hash")} | {"points_work_xy_mm": points}

    @staticmethod
    def original_dist_sq(xy, drawing_centre, origin):
        return sum((F(p) + F(o) - F(c))**2 for p, c, o in zip(xy, drawing_centre, origin, strict=True))

    @staticmethod
    def hit(action, xy, radius_sq):
        if action["motion"] not in ("approach", "cut"):
            return False
        p, a, b = (tuple(map(F, q)) for q in (xy, action["start_mm"][:2], action["end_mm"][:2]))
        distance = sum((u-v)**2 for u, v in zip(p, b, strict=True)) if a == b else core.distance_sq(p, a, b)
        return distance <= radius_sq

    def check_preview(self, *, far):
        args, other, native_centre = self.fixture(far=far)
        before = self.state()
        report, actions = self.all_steps(args)
        origin = report["frame"]["origin_drawing_xy_mm"]
        cx, cy = (float(F(c)-F(o)) for c, o in zip(native_centre, origin, strict=True))
        r = report["island"]["radius_mm"]
        rr = F(r)**2
        on_circle = cx + r
        first_move = next(action for action in actions if action["motion"] == "approach")
        split = min((span for span in report["scan_spans"] if span["fragment"] == "left_of_island"),
                    key=lambda span: abs(span["start_work_xy_mm"][1] - cy))
        sx, y = split["start_work_xy_mm"]
        ex = split["end_work_xy_mm"][0]
        virtual_only = [cx + sqrt(r*r - (y-cy)**2) + 1e-8, y]
        outside_square_proxy = [cx + .875*r, cy + .875*r]
        # The limit is actual cutter contact at a real binary point, not a
        # uniformly sampled approximation: off the finite extension is empty.
        beyond_finite = [args["spec"]["stock_bounds_mm"][0]+1, y]
        points = [[cx, cy], [on_circle, cy], [nextafter(on_circle, -inf), cy], [nextafter(on_circle, inf), cy],
                  outside_square_proxy, first_move["start_mm"][:2], [(sx+ex)/2, y], virtual_only, beyond_finite]
        self.assertEqual(self.original_dist_sq(points[1], native_centre, origin), rr)
        self.assertLess(self.original_dist_sq(points[2], native_centre, origin), rr)
        for i in (3, 4, 7):
            self.assertGreater(self.original_dist_sq(points[i], native_centre, origin), rr)
        if far:
            self.assertEqual(points[1][0]+origin[0], points[3][0]+origin[0],
                             "Work nextafter must not be masked by a rounded drawing addition.")
        self.assertTrue(any(action["motion"] == "connect" and action["start_mm"][1] == y == action["end_mm"][1]
                            and min(action["start_mm"][0], action["end_mm"][0]) < virtual_only[0]
                            < max(action["start_mm"][0], action["end_mm"][0]) for action in actions))
        self.assertTrue(any(action["motion"] == "cut" and action["start_mm"][1] == y for action in actions))
        self.assertGreater(abs(beyond_finite[0]-min(a["start_mm"][0] for a in actions)), args["spec"]["tool_diameter_mm"])
        request = args | {k: report[k] for k in ("model_hash", "scan_witness_hash")} | {"points_work_xy_mm": points}
        result = self.tool(_TOOL, request)
        self.assertEqual(result, self.c.inspect_convex_line_round_island_preview_points(**request))
        self.assertEqual(result["scope"], probe.SCOPE)
        self.assertEqual(result["probe_hash"], cam.canonical_digest({k: v for k, v in result.items() if k != "probe_hash"}))
        self.assertEqual(result["source_model_hash"], report["model_hash"])
        self.assertEqual(result["scan_witness_hash"], report["scan_witness_hash"])
        self.assertEqual(result["frame"], report["frame"])
        self.assertNotIn(other, result["entity_ids"])
        self.assertEqual(result["source_edges"], args["edges"])
        self.assertEqual(result["island"]["entity_id"], args["island_id"])
        self.assertEqual(result["evaluated_motions"], ["approach", "cut"])
        flags = ("machine_ready", "coverage_verified", "physical_verified", "writes_files", "supports_save", "supports_export")
        self.assertTrue(all(result[key] is False for key in flags))
        self.assertEqual(result["frame_count"], len(report["depths_mm"])+1)
        self.assertEqual(result["point_action_checks"],
                         (len(points)-3)*sum(action["motion"] in ("approach", "cut") for action in actions))
        radius_sq = (F(report["tool"]["diameter_mm"])/2)**2
        expected_indices = set()
        for index, frame in enumerate(result["frames"]):
            layer = index-1 if index else None
            self.assertEqual(frame["layer_index"], layer)
            self.assertEqual((frame["evaluated_count"], frame["excluded_count"]), (len(points)-3, 3))
            self.assertEqual(frame["unreached_count"] + frame["lowered_count"], len(points)-3)
            real = [a for a in actions if layer is not None and a["path_ref"][0] <= layer]
            self.assertEqual(frame["last_action_index"], real[-1]["index"] if real else None)
            for i, (point, sample) in enumerate(zip(points, frame["samples"], strict=True)):
                self.assertEqual((sample["index"], sample["xy_mm"]), (i, point))
                if i < 3:
                    expected = ("excluded_keepout", None, None, None)
                else:
                    z, first, last = 0., None, None
                    for action in real:
                        if self.hit(action, point, radius_sq):
                            if first is None:
                                first = action["index"]
                            if action["end_mm"][2] < z:
                                z, last = action["end_mm"][2], action["index"]
                    expected = ("lowered" if z < 0 else "unreached", z, first, last)
                    expected_indices.update(k for k in (first, last) if k is not None)
                self.assertEqual((sample["status"], sample["z_mm"], sample["first_contact_action_index"],
                                  sample["last_lowering_action_index"]), expected, (index, i, far))
        final = result["frames"][-1]["samples"]
        self.assertEqual([final[i]["status"] for i in (3, 5, 6, 7, 8)],
                         ["unreached", "lowered", "lowered", "unreached", "unreached"])
        self.assertEqual(actions[final[5]["first_contact_action_index"]]["motion"], "approach")
        self.assertEqual(actions[final[6]["first_contact_action_index"]]["motion"], "cut")
        self.assertEqual(result["sample_actions"], [actions[i] for i in sorted(expected_indices)])
        spans = sorted({actions[i]["path_ref"][1] for i in expected_indices})
        self.assertEqual(result["scan_witnesses"], [report["scan_spans"][i] for i in spans])
        self.assertTrue(any(e["kind"] == "island" for s in result["scan_witnesses"]
                            for e in s["start_limits"]+s["end_limits"]))
        self.assertEqual(self.state(), before)

    def test_registered_near_and_far_mirror_actual_layers_and_strict_circle_membership(self):
        for far in (False, True):
            with self.subTest(far=far):
                self.c = Commands()
                self.check_preview(far=far)

    def reject(self, request, code):
        before = self.state()
        failure = self.tool(_TOOL, request, error=True)
        self.assertEqual(failure["code"], code, failure)
        self.assertTrue({"frames", "sample_actions", "probe_hash"}.isdisjoint(failure))
        self.assertEqual(self.state(), before)

    def test_empty_evaluated_set_still_validates_and_wont_read_a_broken_tail(self):
        args, _, centre = self.fixture()
        origin = args["spec"]["work_origin_mm"]
        xy = [c-o for c, o in zip(centre, origin, strict=True)]
        request = self.arguments(args, [xy, [xy[0]-6.875, xy[1]]])
        report = self.tool(_TOOL, request)
        self.assertEqual((report["point_action_checks"], report["sample_actions"], report["scan_witnesses"]), (0, [], []))
        for frame in report["frames"]:
            self.assertEqual((frame["min_z_mm"], frame["unreached_count"], frame["excluded_count"]), (None, 0, 2))
        original = self.c._convex_line_round_island_toolpath_snapshot

        def late_bad(*args, **kwargs):
            operation, summary = original(*args, **kwargs)
            bad = replace(operation.steps[-1], motion="connect")
            return replace(operation, steps=(*operation.steps[:-1], bad)), summary

        with patch.object(self.c, "_convex_line_round_island_toolpath_snapshot", side_effect=late_bad):
            self.reject(request, "INVALID_TOOLPATH")

        def wrong_evidence(*call_args, **kwargs):
            operation, summary = original(*call_args, **kwargs)
            summary["scan_spans"][-1]["end_limits"] = [{"kind": "island", "entity_id": args["island_id"]}]
            return operation, summary

        with patch.object(self.c, "_convex_line_round_island_toolpath_snapshot", side_effect=wrong_evidence):
            self.reject(request, "PREVIEW_MISMATCH")

    def test_changed_hash_scope_frame_and_original_roles_refuse_the_whole_probe(self):
        args, other, _ = self.fixture()
        request = self.arguments(args, [[4., 4.]])
        self.reject(request | {"model_hash": "0"*64}, "PREVIEW_MISMATCH")
        self.reject(request | {"scan_witness_hash": "0"*64}, "PREVIEW_MISMATCH")
        self.reject(request | {"scan_witness_hash": "x"}, "INVALID_ARGUMENT")
        self.reject(request | {"island_id": other}, "INVALID_SPLIT_CONVEX_ROUND_ISLAND_SOURCE")
        self.reject(request | {"edges": args["edges"][1:]+args["edges"][:1]}, "PREVIEW_MISMATCH")
        shifted = args["spec"] | {"work_origin_mm": [args["spec"]["work_origin_mm"][0]+.5, args["spec"]["work_origin_mm"][1]]}
        self.reject(request | {"spec": shifted, "setup": declare(cam.parameters(shifted | {"mode": "convex_pocket"}))},
                    "PREVIEW_MISMATCH")
        # The former no-island mode can still calculate its own preview.
        old = {key: value for key, value in args.items() if key != "island_id"}
        old["spec"] = old["spec"] | {"mode": "convex_pocket"}
        old_result = self.tool(core._OLD, old | {"limit": 1})
        self.reject(request | {"model_hash": old_result["model_hash"]}, "PREVIEW_MISMATCH")
        with self.assertRaises(ToolError):
            self.tool(_TOOL, request | {"spec": old["spec"]})
        old_probe = self.tool("inspect_engraving_region_preview_points", self.c.guard() | {
            "assignments": [mark(args["island_id"], "island")], "draft_hash": "0"*64, "region_hash": "0"*64,
            "recipe_hash": "0"*64, "recipe": args["spec"], "pocket_id": args["edges"][0]["entity_id"],
            "island_ids": [args["island_id"]], "model_hash": request["model_hash"], "points_work_xy_mm": [[4., 4.]],
        }, error=True)
        self.assertEqual(old_probe["code"], "UNSUPPORTED_PLANAR_PROBE_RECIPE")
        self.c.set_contour_roles([mark(args["island_id"], "outline")], **self.c.guard())
        self.reject(request, "STALE_DOCUMENT")
        self.reject(request | self.c.guard(), "INVALID_SPLIT_CONVEX_ROUND_ISLAND_SOURCE")

    def test_stale_while_sampling_explicit_point_limits_and_no_partial_response(self):
        args, _, _ = self.fixture()
        request = self.arguments(args, [[0., 0.], [12., 8.]])
        self.reject(request | {"points_work_xy_mm": [[0., 0.], [500., 0.]]}, "PLANAR_PROBE_OUTSIDE_STOCK")
        self.reject(request | {"points_work_xy_mm": [[0., 0.], [-0., 0.]]}, "INVALID_ARGUMENT")
        self.reject(request | {"points_work_xy_mm": [[2**53+1, 0]]}, "INVALID_ARGUMENT")
        for invalid in ([], [[1.]*3], [[i, 0.] for i in range(probe.MAX_POINTS+1)], [[True, 0.]]):
            with self.assertRaises(ToolError):
                self.tool(_TOOL, request | {"points_work_xy_mm": invalid})
        with patch.object(relief_playback, "MAX_POINT_TESTS", 0):
            self.reject(request, "RELIEF_PLAYBACK_LIMIT")
        with patch.object(probe, "MAX_REPORT_BYTES", 64):
            self.reject(request, "RELIEF_PLAYBACK_LIMIT")
        original = planar_playback.probe_recipe
        before_files = self.state()[-1]

        def change(*args, **kwargs):
            result = original(*args, **kwargs)
            self.c.create_circle((6., 6.), 1., **self.c.guard())
            return result

        with patch.object(planar_playback, "probe_recipe", side_effect=change):
            failure = self.tool(_TOOL, request, error=True)
        self.assertEqual(failure["code"], "STALE_DOCUMENT")
        self.assertNotIn("frames", failure)
        self.assertEqual(self.state()[-1], before_files)
        self.assertFalse(self.c.document.drawing.cam_operations)


if __name__ == "__main__":
    unittest.main()
