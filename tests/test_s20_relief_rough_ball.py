"""Independent flat rough / ball finish using the real registered S20 and S19 tools."""

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as F
from math import nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import relief_ball_finishing, relief_process, relief_rough_ball
import test_s19_relief_ball_finishing as ball
import test_s22_l_relief_playback as registered

_ENTRY = "preview_relief_process_rough_ball_finish"
_OLD_GROUP = "preview_relief_process_two_tools"


def spec_pair(finish):
    rough = finish | {"tool": {"tool_id": "wide-flat", "kind": "flat_end", "diameter_mm": 1.75},
                      "stepover_mm": .9375, "max_span_mm": 1.5, "safety_z_mm": 3.}
    return {"stock_id": "one-board", "material_id": "declared-wood", "phases": [
        {"setup": rough, "stage": {"stage_id": "rough-one", "kind": "rough", "enabled": True,
                                   "allowance_mm": .5, "max_stepdown_mm": 2.125}},
        {"setup": finish, "stage": {"stage_id": "finish-one", "kind": "finish", "enabled": True,
                                    "max_stepdown_mm": 10.}},
    ]}


class RoughBallReliefTests(unittest.TestCase):
    base = registered.S22LReliefPlaybackTests
    setUp, install, state, call = base.setUp, base.install, base.state, base.call

    def reject(self, code, args, tool=_ENTRY, *, unchanged=True):
        before = self.state()
        error = self.call(tool, args, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertTrue({"steps", "phases", "source_plan_hash", "plan_hash"}.isdisjoint(error))
        if unchanged:
            self.assertEqual(self.state(), before)
        return error

    def test_real_both_operands_no_cross_tool_credit_unchanged_nominal_sources_near_and_far(self):
        for shift, mirror in (((0., 0.), False), (ball._FAR, True)):
            with self.subTest(shift=shift):
                grid, ball_setup = ball.fixture(shift, mirrored=mirror)
                self.install(grid)
                before = self.state()
                spec = spec_pair(ball_setup)
                args = self.c.guard() | {"grid_id": grid.id, "spec": spec}
                rough_page = self.call(_ENTRY, args | {"phase": "rough", "limit": 20})
                finish = self.call(_ENTRY, args | {"phase": "finish", "limit": 100})
                self.assertEqual(finish, self.c.preview_relief_process_rough_ball_finish(**args, phase="finish", limit=100))
                self.assertEqual((finish["scope"], finish["grid_id"]), (relief_rough_ball.SCOPE, grid.id))
                self.assertEqual((finish["stock_id"], finish["material_id"]), ("one-board", "declared-wood"))
                self.assertEqual(finish["phase_order"], ["rough", "finish"])
                self.assertIsNone(finish["inter_phase_connection"])
                self.assertFalse(any(finish[k] for k in ("stock_transition_verified", "tool_change_planned",
                    "coverage_verified", "physical_verified", "machine_ready", "writes_files", "supports_save",
                    "supports_export", "can_write_eng")))
                self.assertEqual((rough_page["plan_hash"], rough_page["phases"]), (finish["plan_hash"], finish["phases"]))
                first, second = finish["phases"]
                self.assertNotEqual(first["setup"]["tool"], second["setup"]["tool"])
                self.assertEqual(first["setup"]["frame"], second["setup"]["frame"])
                self.assertNotEqual(first["phase_hash"], second["phase_hash"])
                self.assertEqual(second["stepdown_basis"], "unmodified_stock_top_no_cross_tool_credit")
                self.assertEqual(second["stage"]["layer_count"], 1)
                self.assertEqual(rough_page["steps"][0]["previous_nominal_z_mm"], [0., 0.])

                rough_setup, rough_stage = (spec["phases"][0][k] for k in ("setup", "stage"))
                rough_args = self.c.guard() | {"grid_id": grid.id, "spec": {"setup": rough_setup,
                    "connection": relief_process.CONNECTION, "stages": [rough_stage]}}
                regular = self.call("preview_relief_process", rough_args | {"limit": 20})
                self.assertEqual(regular["source_plan_hash"], first["source_plan_hash"])
                self.assertEqual(rough_page["steps"], [
                    row | {"source_s19_action_index": row["index"]} for row in regular["steps"]
                ])
                self.assertGreater(first["stage"]["layer_count"], 1)
                index = first["stage"]["layers"][1]["first_step_index"]
                end_old = self.call("preview_relief_process", rough_args | {"plan_hash": regular["plan_hash"],
                                   "offset": index, "limit": 2})
                end_new = self.call(_ENTRY, args | {"phase": "rough", "plan_hash": finish["plan_hash"],
                                                    "offset": index, "limit": 2})
                self.assertEqual(end_new["steps"], [row | {"source_s19_action_index": identity}
                    for row, identity in zip(end_old["steps"], (None, 0), strict=True)])
                self.assertEqual(end_new["steps"][0]["motion"], "connect")

                original = self.call(ball._ENTRY, self.c.guard() | {"grid_id": grid.id, "spec": ball_setup, "limit": 100})
                self.assertEqual(second["source_plan_hash"], original["plan_hash"])
                self.assertEqual((second["certificate"], second["residual"]), (original["certificate"], original["residual"]))
                self.assertIsNone(finish["next_offset"])
                for row, source in zip(finish["steps"], original["steps"], strict=True):
                    self.assertEqual({k: row[k] for k in source}, source)
                    self.assertEqual(row["source_s19_action_index"], source["index"])
                    self.assertEqual(row["layer_index"], 0)
                    if row["motion"] in ("cut", "approach"):
                        b = F(row["end_mm"][2])
                        a = F(row["start_mm"][2]) if row["motion"] == "cut" else b
                        self.assertEqual(row["previous_nominal_z_mm"], [0., 0.])
                        self.assertGreaterEqual(F(row["nominal_engaged_drop_upper_mm"]), -min(a, b))
                        self.assertLessEqual(row["nominal_engaged_drop_upper_mm"], second["stage"]["max_stepdown_mm"])
                    else:
                        self.assertIsNone(row["nominal_engaged_drop_upper_mm"])
                        self.assertIsNone(row["previous_nominal_z_mm"])
                self.assertEqual(finish["steps"][0]["start_mm"][2], ball_setup["safety_z_mm"])
                self.assertEqual(finish["steps"][-1]["end_mm"][2], ball_setup["safety_z_mm"])

                flat_setup = ball_setup | {"tool": ball_setup["tool"] | {"kind": "flat_end"}}
                flat = self.call(ball._OLD, self.c.guard() | {"grid_id": grid.id, "spec": flat_setup, "limit": 100})
                differences = [(a, b) for a, b in zip(finish["steps"], flat["steps"], strict=True) if a["motion"] == "cut"]
                self.assertTrue(any(a["start_mm"][2] != a["end_mm"][2] for a, _ in differences))
                self.assertTrue(any(a["start_mm"][2] < b["start_mm"][2]-.01 for a, b in differences))
                self.assertEqual(self.state(), before)

    def test_both_complete_or_nothing_exact_finish_limit_budget_and_real_late_failure(self):
        grid, setup = ball.fixture(ball._FAR, mirrored=True, crest=True)
        self.install(grid)
        spec = spec_pair(setup)
        args = self.c.guard() | {"grid_id": grid.id, "spec": spec}
        current = self.call(_ENTRY, args | {"phase": "finish", "limit": 100})
        depth = max(abs(z) for row in current["steps"] if row["motion"] == "cut"
                    for z in (row["start_mm"][2], row["end_mm"][2]))
        candidate = deepcopy(spec)
        candidate["phases"][-1]["stage"]["max_stepdown_mm"] = depth
        exact = self.call(_ENTRY, args | {"spec": candidate, "phase": "rough", "limit": 1})
        self.assertNotEqual(exact["plan_hash"], current["plan_hash"])
        candidate["phases"][-1]["stage"]["max_stepdown_mm"] = nextafter(depth, 0.)
        error = self.reject("RELIEF_PROCESS_STEPDOWN", args | {"spec": candidate, "phase": "rough", "limit": 1})
        self.assertIn("球刀精相", error["message"])
        with patch.object(relief_process, "MAX_LAYERS", current["phases"][0]["stage"]["layer_count"]):
            self.reject("RELIEF_PROCESS_LIMIT", args | {"phase": "rough", "limit": 1})

        original = self.c._relief_finishing_ball_snapshot

        def wrong_tail(*a, **kw):
            done = original(*a, **kw)
            tail = done.steps[-1]
            invalid = replace(tail, end_mm=(tail.end_mm[0]+1., *tail.end_mm[1:]))
            return replace(done, path=replace(done.path, steps=done.steps[:-1]+(invalid,)))

        with patch.object(self.c, "_relief_finishing_ball_snapshot", side_effect=wrong_tail):
            self.reject("PREVIEW_MISMATCH", args | {"phase": "rough", "limit": 1})
        real_page = relief_rough_ball.RoughBallReview.page

        def wrong_page(snapshot, phase, offset, limit):
            page = real_page(snapshot, phase, offset, limit)
            page["steps"][-1]["source_s19_action_index"] = 9999
            return page

        with patch.object(relief_rough_ball.RoughBallReview, "page", wrong_page):
            self.reject("PREVIEW_MISMATCH", args | {"phase": "finish", "limit": 1})

        def late_undo(snapshot, phase, offset, limit):
            page = real_page(snapshot, phase, offset, limit)
            self.c.create_line([1., 1.], [2., 2.], **self.c.guard())
            self.c.undo(**self.c.guard())
            return page

        before = self.state()
        with patch.object(relief_rough_ball.RoughBallReview, "page", late_undo):
            self.reject("STALE_DOCUMENT", args | {"phase": "rough", "limit": 1}, unchanged=False)
        self.assertEqual(self.state()[1:3], before[1:3])
        self.assertEqual(self.state()[-1], before[-1])
        self.reject("STALE_DOCUMENT", args | {"phase": "finish", "plan_hash": current["plan_hash"]})
        self.reject("PREVIEW_MISMATCH", args | self.c.guard() | {"phase": "finish", "plan_hash": current["plan_hash"]})

    def test_declarations_explicit_distinct_scope_and_no_old_save_permission(self):
        grid, setup = ball.fixture()
        self.install(grid)
        spec = spec_pair(setup)
        # Same diameter is valid: shape, explicit ID and resulting stage are independent.
        spec["phases"][0]["setup"]["tool"]["diameter_mm"] = setup["tool"]["diameter_mm"]
        args = self.c.guard() | {"grid_id": grid.id, "spec": spec}
        r = self.call(_ENTRY, args | {"phase": "rough", "limit": 1})
        self.reject("PREVIEW_MISMATCH", args | {"phase": "finish", "offset": 1})
        self.reject("PREVIEW_MISMATCH", args | {"phase": "finish", "offset": 1, "plan_hash": r["phases"][1]["phase_hash"]})
        self.reject("INVALID_ARGUMENT", args | {"phase": "finish", "offset": r["phases"][1]["step_count"]+1,
                                                 "plan_hash": r["plan_hash"]})
        self.reject("INVALID_RELIEF_FINISHING_SETUP", args | {"phase": "rough"}, _OLD_GROUP)
        self.reject("INVALID_RELIEF_FINISHING_SETUP", args | {"plan_hash": r["plan_hash"], "request_id": "no-save"},
                    "cam_commit_relief_process_two_tools")

        for key, value in (("frame", setup["frame"] | {"design_height_at_stock_top_mm": 13.}),
                           ("bounds_work_mm", [.25, .375, 7., 4.625]), ("stock_thickness_mm", 13.),
                           ("tool", setup["tool"] | {"tool_id": "WIDE-FLAT"})):
            changed = deepcopy(spec)
            changed["phases"][1]["setup"][key] = value
            self.reject("INVALID_RELIEF_ROUGH_BALL_SETUP", args | {"spec": changed, "phase": "rough"})

        changed = deepcopy(spec)
        changed["phases"].reverse()
        self.reject("INVALID_RELIEF_FINISHING_SETUP", args | {"spec": changed, "phase": "rough"})
        missing = deepcopy(spec)
        del missing["phases"][1]["setup"]["stepover_mm"]
        self.reject("INVALID_RELIEF_FINISHING_SETUP", args | {"spec": missing, "phase": "rough"})
        changed = deepcopy(spec)
        changed["phases"][1]["setup"]["max_span_mm"] = 1.125
        self.reject("PREVIEW_MISMATCH", args | {"spec": changed, "phase": "rough", "plan_hash": r["plan_hash"]})
        with self.assertRaises(ToolError):
            self.call(_ENTRY, args | {"phase": "rough", "output_path": "not-supported.nc"})


if __name__ == "__main__":
    unittest.main()
