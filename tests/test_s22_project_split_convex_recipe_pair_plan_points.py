"""Read only the current v19 two-lane review, with genuine R12 and independent point checks."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, planar_playback, split_convex_recipe_pair_probe as probe
from engraving.commands import Commands
from test_engraving_intent import mark
import test_s21_project_split_convex_recipe_pair_plan as archive
import test_s22_project_mixed_recipe_pair_plan_points as mixed
import test_s22_split_convex_recipe_pair_points as old

_TOOL = "inspect_project_split_convex_recipe_pair_plan_points"
_SNAPSHOT = "_project_split_convex_recipe_pair_plan_snapshot"
_EDGE_SCOPE = "split_convex_line_pocket"


class ProjectSplitConvexPairPointTests(unittest.TestCase):
    helpers = archive.ProjectSplitConvexRecipePairPlanTests
    setUp, tool, state = helpers.setUp, helpers.tool, helpers.state
    declaration, fixture, prepare = helpers.declaration, helpers.fixture, helpers.prepare
    trial, identity, save, reopen = helpers.trial, helpers.identity, helpers.save, helpers.reopen

    def reopened(self, *, far=False):
        raw, _ = self.declaration(mirror=far)
        approval, _ = self.trial(raw, name="明确保存后复核两道")
        plan = self.tool(archive._CONFIRM, approval)["plan"]
        original = self.identity(plan)
        before = self.tool(archive._READ, original | {"limit": 1})
        name = f"原线双道已核 {far}.cad.json"
        data = self.save(name)
        self.assertEqual((data["schema_version"], data["cam_operations"]), (19, []))
        stored = data["split_convex_recipe_pair_plan"]
        self.assertEqual(stored, plan)
        self.assertNotIn('"steps"', json.dumps(stored))
        self.reopen(name)
        bound = self.identity(plan)
        review = self.tool(archive._READ, bound | {"limit": 1})
        self.assertNotEqual(review["review_hash"], before["review_hash"])
        frozen = getattr(self.c, _SNAPSHOT)(**bound)
        paths = frozen[0][0]
        lanes = [{key: row[key] for key in old._LANE_KEYS} for row in review["operations"]]

        trace, rim = ((1, 0) if far else (0, 1))
        chosen = [s.as_dict() for s in paths[trace].steps if s.motion == "cut" and s.path_ref[0] == 0]
        positive, negative = (next(s for s in chosen if s["sweep_deg"]*sign > 0) for sign in (1, -1))
        radius = paths[trace].tool.diameter_mm / 2
        travel = next(m.as_dict() for m in paths[trace].steps if m.motion == "connect")
        in_air = next(at for at in (old._interpolate(travel, f) for f in (.25, .5, .75, .375, .625))
                      if not any(old._touches(at, cut, radius) for cut in chosen))
        lanes[trace]["points_work_xy_mm"] = [
            old._arc_midpoint(positive), old._arc_midpoint(negative), old._interpolate(negative), in_air,
        ]
        sweep = next(s.as_dict() for s in paths[rim].steps if s.motion == "cut")
        point = old._interpolate(sweep)
        # Exactly the same numeric XY as a good trace point, but in this
        # lane's other declared frame and with no cut hit.
        lanes[rim]["points_work_xy_mm"] = [point, [sweep["end_mm"][0] + paths[rim].tool.diameter_mm, point[1]],
                                          lanes[trace]["points_work_xy_mm"][0]]
        return bound | {"review_hash": review["review_hash"], "lanes": lanes}, review, paths, frozen[2], original, before

    def deny(self, request, code):
        before = self.state()
        failure = self.tool(_TOOL, request, error=True)
        self.assertEqual(failure["code"], code, failure)
        self.assertTrue({"lanes", "frames", "probe_hash", "page"}.isdisjoint(failure))
        self.assertEqual(self.state(), before)
        return failure

    def prove(self, request, paths, result, review):
        self.assertEqual(result["scope"], probe.SAVED_SCOPE)
        self.assertEqual(result["source_review_scope"], review["scope"])
        self.assertEqual(result["source_review_hash"], review["review_hash"])
        self.assertEqual(result["source_batch_hash"], review["current_batch_hash"])
        self.assertEqual(result["source_replay_evidence_hash"], review["replay_evidence_hash"])
        for key in ("document_id", "plan_id", "name", "record_hash"):
            self.assertEqual(result[key], request[key])
        self.assertEqual(result["probe_hash"], cam.canonical_digest({k: v for k, v in result.items() if k != "probe_hash"}))
        self.assertEqual(result["evaluated_motion"], "cut_only")
        for key in ("coverage_verified", "physical_verified", "active_cam_operation", "machine_ready", "can_write_eng",
                    "inter_operation_motions_generated", "supports_save", "supports_export", "writes_files"):
            self.assertIs(result[key], False)
        self.assertNotEqual(result["lanes"][0]["frame"], result["lanes"][1]["frame"])
        for i, (path, row, lane) in enumerate(zip(paths, review["operations"], result["lanes"], strict=True)):
            by_action = {index: {"index": index, **s.as_dict()} for index, s in enumerate(path.steps)}
            observed = set()
            self.assertEqual({k: lane[k] for k in old._LANE_KEYS}, {k: row[k] for k in old._LANE_KEYS})
            for frame in lane["frames"]:
                moves = [move for j, move in by_action.items()
                         if j < frame["completed_action_count"] and move["motion"] == "cut"]
                for point, actual in zip(request["lanes"][i]["points_work_xy_mm"], frame["samples"], strict=True):
                    self.assertEqual(actual["xy_mm"], point)
                    hits = [m for m in moves if old._touches(point, m, path.tool.diameter_mm/2)]
                    z = min((m["end_mm"][2] for m in hits), default=0.)
                    first = hits[0]["index"] if hits else None
                    last = next((m["index"] for m in hits if m["end_mm"][2] == z), None)
                    self.assertEqual((actual["status"], actual["z_mm"], actual["first_contact_action_index"],
                                      actual["last_lowering_action_index"]), ("lowered" if hits else "unreached", z, first, last))
                    observed.update(x for x in (first, last) if x is not None)
            self.assertEqual([action["index"] for action in lane["cut_actions"]], sorted(observed))
            self.assertEqual(lane["frame"], path.frame.as_dict())
            for action in lane["cut_actions"]:
                self.assertEqual(by_action[action["index"]], {k: v for k, v in action.items() if k != "scan_witness"})
                if lane["kind"] == _EDGE_SCOPE:
                    ref = action["path_ref"]
                    expected = row["scan_rows"][ref[1]]
                    self.assertEqual(action["scan_witness"], {"layer_index": ref[0], "scan_row": ref[1],
                        **{f"{side}_edges": [{"edge_index": j, **row["source_edges"][j]}
                                             for j in expected[f"{side}_edge_indices"]] for side in ("start", "end")}})
                else:
                    self.assertNotIn("scan_witness", action)
            last = lane["frames"][-1]["samples"]
            if lane["kind"] == "on_line":
                self.assertEqual({m["sweep_deg"] > 0 for m in lane["cut_actions"]}, {False, True})
                self.assertEqual([p["status"] for p in last], ["lowered","lowered","unreached","unreached"])
            else:
                self.assertEqual([p["status"] for p in last], ["lowered","unreached","unreached"])
            cited = lane["cut_actions"][-1]
            reviewer_args = {k: v for k, v in request.items() if k != "lanes"}
            page = self.tool(archive._READ, reviewer_args | {"operation_index": i, "offset": cited["index"], "limit": 1})
            self.assertEqual(page["page"]["steps"], [by_action[cited["index"]]])
        self.assertEqual(result["point_action_checks"], sum(lane["point_action_checks"] for lane in result["lanes"]))

    def test_native_saved_near_and_mirrored_far_registered_match_temporary_geometry_not_identity(self):
        for far in (False, True):
            with self.subTest(far=far):
                self.c = Commands()
                request, review, paths, handoff, _, _ = self.reopened(far=far)
                before = self.state()
                with patch.object(self.c, "_engraving_recipe_pair_snapshot", wraps=self.c._engraving_recipe_pair_snapshot) as calc:
                    actual = self.tool(_TOOL, request)
                    calc.assert_called_once()
                self.assertEqual(actual, self.c.inspect_project_split_convex_recipe_pair_plan_points(**request))
                temporary = self.tool(old._TOOL, handoff | {"batch_hash": review["current_batch_hash"],
                                                           "lanes": request["lanes"]})
                self.assertEqual(actual["lanes"], temporary["lanes"])
                self.assertEqual(actual["point_action_checks"], temporary["point_action_checks"])
                self.assertNotEqual(actual["scope"], temporary["scope"])
                self.assertNotEqual(actual["probe_hash"], temporary["probe_hash"])
                self.assertNotIn("source_review_hash", temporary)
                self.prove(request, paths, actual, review)
                self.assertEqual(self.state(), before)

    def test_wrong_archive_review_or_work_frame_never_uses_temp_v15_or_s23_scope(self):
        request, review, _, handoff, prior, prior_review = self.reopened()
        self.deny(request | prior | {"review_hash": prior_review["review_hash"]}, "STALE_DOCUMENT")
        self.deny(request | {"review_hash": prior_review["review_hash"]}, "PREVIEW_MISMATCH")
        self.deny(request | {"review_hash": review["current_batch_hash"]}, "PREVIEW_MISMATCH")
        self.deny(request | {"record_hash": "0"*64}, "STALE_PROJECT_SPLIT_CONVEX_RECIPE_PLAN")
        self.deny(request | {"name": "别的方案"}, "STALE_PROJECT_SPLIT_CONVEX_RECIPE_PLAN")
        reordered = deepcopy(request)
        reordered["lanes"].reverse()
        self.deny(reordered, "INVALID_ARGUMENT")
        for key in ("frame", "operation_id", "model_hash", "entity_ids"):
            crossed = deepcopy(request)
            crossed["lanes"][1][key] = crossed["lanes"][0][key]
            self.deny(crossed, "PREVIEW_MISMATCH")
        with self.assertRaises(ToolError):
            self.tool(_TOOL, request | {"batch_hash": review["current_batch_hash"]})
        with self.assertRaises(ToolError):
            self.tool(old._TOOL, handoff | {"batch_hash": review["current_batch_hash"], "lanes": request["lanes"],
                                            "record_hash": request["record_hash"]})
        old_slot = self.tool("inspect_project_mixed_recipe_pair_plan_points", request, error=True)
        self.assertEqual(old_slot["code"], "STALE_PROJECT_RECIPE_PLAN")
        self.assertNotIn("lanes", old_slot)
        points = self.tool(_TOOL, request)
        not_diagnostic = self.tool("inspect_project_split_convex_recipe_pair_eng_requirements",
                                   {k: v for k, v in request.items() if k != "lanes"} | {
                                       "review_hash": points["probe_hash"]}, error=True)
        self.assertEqual(not_diagnostic["code"], "PREVIEW_MISMATCH")
        self.assertNotIn("can_write_eng", not_diagnostic)

    def test_reopened_v15_plan_remains_a_distinct_readable_scope_not_v19(self):
        legacy = mixed.ProjectMixedPairPointTests()
        legacy.setUp()
        self.addCleanup(legacy.doCleanups)
        _, _, _, refs, current = legacy.stored(far=False)
        # Choose the exact two stock centres in their own frames; these are
        # merely explicit test probes, not inferred or provided by the route.
        samples = []
        for row in current["operations"]:
            left, low, right, top = row["stock"]["bounds_work_mm"]
            samples.append([[(left+right)/2, (low+top)/2]])
        request = legacy.query(refs, current, samples)
        before = legacy.state()
        v15 = legacy.tool(mixed._TOOL, request)
        self.assertNotEqual(v15["scope"], probe.SAVED_SCOPE)
        reject = legacy.tool(_TOOL, request, error=True)
        self.assertEqual(reject["code"], "STALE_PROJECT_SPLIT_CONVEX_RECIPE_PLAN")
        self.assertNotIn("lanes", reject)
        self.assertEqual(legacy.state(), before)

    def test_late_lane_tail_and_live_changes_never_return_the_first_lane(self):
        request, _, _, _, _, _ = self.reopened()
        current = self.c
        read = getattr(current, _SNAPSHOT)

        def invalid_late_model(*args, **kwargs):
            (lanes, batch), meta, handoff = read(*args, **kwargs)
            tail = lanes[1].steps[-1]
            corrupt = replace(tail, end=(*tail.end[:2], tail.end[2]+.125))
            late = replace(lanes[1], steps=(*lanes[1].steps[:-1], corrupt))
            return ((lanes[0], late), batch), meta, handoff

        with (patch.object(current, _SNAPSHOT, side_effect=invalid_late_model),
              patch.object(planar_playback, "prepare_recipe_cut_probe", side_effect=AssertionError("must verify both lanes first"))):
            self.deny(request, "PREVIEW_MISMATCH")

        outside = deepcopy(request)
        outside["lanes"][1]["points_work_xy_mm"] = [[-500., -500.]]
        with patch.object(planar_playback._PreparedProbe, "evaluate", side_effect=AssertionError("no early first lane")):
            self.deny(outside, "PLANAR_PROBE_OUTSIDE_STOCK")

        files = self.state()[-1]
        actual = current._probe_engraving_split_convex_recipe_pair_snapshot

        def wrong_late_sample(*args, **kwargs):
            result = actual(*args, **kwargs)
            result["lanes"][1]["frames"][-1]["samples"][0]["z_mm"] = 0.
            return result

        with patch.object(current, "_probe_engraving_split_convex_recipe_pair_snapshot", side_effect=wrong_late_sample):
            self.deny(request, "PREVIEW_MISMATCH")

        def late_edit(*args, **kwargs):
            result = actual(*args, **kwargs)
            entity = request["lanes"][1]["entity_ids"][-1]
            current.set_contour_roles([mark(entity, "ignore")], **current.guard())
            return result

        with patch.object(current, "_probe_engraving_split_convex_recipe_pair_snapshot", side_effect=late_edit):
            result = self.tool(_TOOL, request, error=True)
        self.assertEqual(result["code"], "STALE_DOCUMENT")
        self.assertNotIn("lanes", result)
        self.assertEqual(self.state()[-1], files)
        self.deny(request | current.guard(), "STALE_PROJECT_RECIPE_PLAN_SOURCE")
        self.assertFalse(current.document.drawing.cam_operations)


if __name__ == "__main__":
    unittest.main()
