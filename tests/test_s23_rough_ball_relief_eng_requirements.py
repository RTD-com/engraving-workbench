"""Registered v20 S23 fact/requirement reports, never controller output."""

from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, eng_write_preflight as s23, relief_job, relief_rough_ball_playback, storage
import test_s19_relief_ball_finishing as geom
import test_s20_two_tool_relief as old_flat
import test_s21_saved_rough_ball_relief as v20
import test_s21_saved_two_tool_relief as v17

_TOOL = "inspect_relief_process_rough_ball_finish_eng_requirements"
_CODES = {
    "variable": "ENG_VARIABLE_Z_CUT_UNVERIFIED",
    "virtual": "ENG_VIRTUAL_CONNECTIONS_UNVERIFIED",
    "tools": "ENG_MULTI_TOOL_MAPPING_UNVERIFIED",
    "change": "ENG_INTER_PHASE_TOOL_CHANGE_UNVERIFIED",
    "stock": "ENG_INTER_PHASE_STOCK_STATE_UNVERIFIED",
    "transition": "ENG_JOB_TRANSITIONS_UNVERIFIED",
}


class SavedRoughBallEngRequirementsTests(unittest.TestCase):
    base = v20.SavedRoughBallTests
    setUp, install, state, save, tool, args, create = (
        base.setUp, base.install, base.state, base.save, base.tool, base.args, base.create)

    def setup_mixed(self, *, far=False):
        grid, setup = geom.fixture(geom._FAR, mirrored=True, crest=True) if far else geom.fixture(crest=True)
        self.install(grid)
        uid, original = self.create(grid, setup, "explicit-independent-mix")
        return uid, grid, original

    def bind(self, uid):
        view = self.tool(v20._READ, self.c.guard() | dict(operation_id=uid, phase="rough", limit=1))
        return self.c.guard() | dict(operation_id=uid, source_plan_hash=view["plan_hash"],
                                     preview_plan_hash=view["preview_plan_hash"])

    def denied(self, args, code, *, name=_TOOL):
        initial = self.state()
        report = self.tool(name, args, error=True)
        self.assertEqual(report["code"], code, report)
        self.assertTrue({"requirements", "phases", "transitions", "diagnostic_hash"}.isdisjoint(report))
        self.assertEqual(self.state(), initial)
        return report

    @staticmethod
    def action_digest(rows):
        # Independently serialize exact normalized, original S20 wire rows.
        return sha256(b"".join(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
                                         sort_keys=True).encode("utf-8")+b"\n" for row in rows)).hexdigest()

    def verify_position(self, actual, phase_index, rows):
        expected = rows[actual["action_index"]]
        self.assertEqual(actual["phase_index"], phase_index)
        self.assertEqual(actual["phase"], ("rough", "finish")[phase_index])
        for key in ("motion", "stage_id", "layer_index", "row_index", "span_index", "start_mm", "end_mm",
                    "source_s19_action_index"):
            self.assertEqual(actual[key], expected[key], (key, actual, expected))

    def test_actual_v20_archive_near_and_mirror_far_has_exact_phase_facts_and_same_mcp(self):
        for far in (False, True):
            with self.subTest(far=far):
                self.setUp()
                uid, grid, original = self.setup_mixed(far=far)
                before_close = self.bind(uid)
                archive = self.save(f"公开复核 {far}.cad.json")
                self.assertEqual(json.loads(archive.read_bytes())["schema_version"], 20)
                self.tool("open_project", self.c.guard() | {"path": archive.name})
                self.denied(before_close, "STALE_DOCUMENT")
                args = self.bind(uid)
                native = self.c._read_saved_rough_ball_relief(uid, **self.c.guard())
                initial = self.state()
                solve = self.c._relief_rough_ball_snapshot
                with (patch.object(self.c, "_relief_rough_ball_snapshot", wraps=solve) as rebuilt,
                      patch.object(storage, "save_project", side_effect=AssertionError("readonly")),
                      patch.object(relief_rough_ball_playback, "build", side_effect=AssertionError("no sample playback"))):
                    summary = self.tool(_TOOL, args)
                    rebuilt.assert_called_once()
                self.assertEqual(summary, self.c.inspect_relief_process_rough_ball_finish_eng_requirements(**args))
                self.assertEqual(summary["scope"], s23.ROUGH_BALL_REVIEW_SCOPE)
                self.assertEqual((summary["operation_id"], summary["source_scope"], summary["status"]),
                                 (uid, relief_job.ROUGH_BALL_SAVED_SCOPE, "blocked"))
                self.assertEqual((summary["document_id"], summary["revision"]), (args["document_id"], args["expected_revision"]))
                for key in ("source_plan_hash", "preview_plan_hash"):
                    self.assertEqual(summary[key], args[key])
                self.assertEqual(summary["diagnostic_hash"],
                                 cam.canonical_digest({key: value for key, value in summary.items() if key != "diagnostic_hash"}))
                self.assertEqual(len({summary[k] for k in ("diagnostic_hash", "source_plan_hash", "preview_plan_hash")}), 3)
                for key in ("stock_transition_verified", "tool_change_planned", "physical_verified", "coverage_verified",
                            "active_cam_operation", "executable_model", "target_event_semantics_verified",
                            "machine_ready", "supports_export", "can_write_eng", "writes_files"):
                    self.assertIs(summary[key], False, key)
                self.assertIsNone(summary["inter_phase_connection"])
                self.assertEqual(summary["phase_order"], ["rough", "finish"])
                reg_rows = [part.rows(0, part.count) for part in native.preview.operands]
                self.assertEqual(summary["action_count"], sum(map(len, reg_rows)))
                for index, (phase, rows) in enumerate(zip(summary["phases"], reg_rows, strict=True)):
                    form = original["spec"]["phases"][index]["setup"]
                    self.assertEqual(phase["source"]["grid_id"], grid.id)
                    self.assertEqual(phase["source"]["source_s19_plan_hash"], native.preview.operands[index].source.plan_hash)
                    self.assertEqual(phase["source_hash"], native.preview.operands[index].phase_hash)
                    self.assertEqual(phase["source_action_hash"], self.action_digest(rows))
                    self.assertEqual(phase["tool"], form["tool"])
                    self.assertEqual(phase["frame"], form["frame"])
                    self.assertEqual(phase["safety_z_mm"], form["safety_z_mm"])
                    self.assertEqual(phase["stock"]["stock_id"], original["spec"]["stock_id"])
                    self.assertFalse(phase["eligible_eng_source"])
                    self.assertEqual(phase["action_counts"], Counter(row["motion"] for row in rows))
                    facts = phase["observed_motion"]
                    cuts = [row for row in rows if row["motion"] == "cut"]
                    variable = [row for row in cuts if row["start_mm"][2] != row["end_mm"][2]]
                    virtual = [row for row in rows if row["motion"] == "connect"]
                    self.assertTrue(variable and virtual)
                    self.assertEqual(facts["minimum_cut_z_mm"], min(p[2] for row in cuts for p in (row["start_mm"], row["end_mm"])))
                    self.assertEqual(facts["first_cut"]["action_index"], cuts[0]["index"])
                    self.assertEqual(facts["last_cut"]["action_index"], cuts[-1]["index"])
                    self.verify_position(facts["first_cut"], index, rows)
                    self.verify_position(facts["last_cut"], index, rows)
                    self.assertEqual(facts["explicit_tool_change_count"], 0)
                    kind = {row["code"]: row for row in phase["action_requirements"]}
                    self.assertEqual(set(kind), {_CODES["variable"], _CODES["virtual"]})
                    for name, observed in (("variable", variable), ("virtual", virtual)):
                        req = kind[_CODES[name]]
                        self.assertEqual(req["affected_count"], len(observed))
                        self.assertEqual([p["action_index"] for p in req["locations"]], [r["index"] for r in observed[:8]])
                        for position in req["locations"]:
                            self.verify_position(position, index, rows)
                            if name == "virtual":
                                self.assertEqual(position["start_mm"][2], phase["safety_z_mm"])
                                self.assertEqual(position["end_mm"][2], phase["safety_z_mm"])
                requirements = {row["code"]: row for row in summary["requirements"]}
                for key in ("ENG_TOOL_TABLE_UNVERIFIED", "ENG_TARGET_COMPATIBILITY_UNVERIFIED", *tuple(_CODES.values())):
                    self.assertIn(key, requirements)
                self.assertNotIn("ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED", requirements)
                self.assertNotIn("ENG_EXPLICIT_EVENTS_UNVERIFIED", requirements)
                edge, = summary["transitions"]
                self.assertEqual(edge["same_declared_context"], {"stock": True, "frame": True, "tool": False})
                self.assertEqual(edge["status"], "unresolved")
                self.assertFalse(edge["inter_phase_motion_present"])
                self.assertEqual(edge["outgoing_last_original_action"]["action_index"], len(reg_rows[0])-1)
                self.assertEqual(edge["incoming_first_original_action"]["action_index"], 0)
                self.verify_position(edge["outgoing_last_original_action"], 0, reg_rows[0])
                self.verify_position(edge["incoming_first_original_action"], 1, reg_rows[1])
                self.assertEqual(self.state(), initial)
                self.denied(self.c.guard() | {"operation_ids": [uid]}, "UNSUPPORTED_OPERATION_TYPE",
                            name="inspect_eng_write_preflight")
                self.denied(self.c.guard() | {"operation_ids": [uid], "operation_id": uid,
                                             "preflight_hash": summary["diagnostic_hash"]}, "UNSUPPORTED_OPERATION_TYPE",
                            name="read_eng_write_preflight_steps")

    def test_mismatched_digest_disabled_stale_and_v17_v19_scopes_do_not_cross(self):
        uid, grid, original = self.setup_mixed()
        args = self.bind(uid)
        wrong = "1"*64
        self.denied(args | {"source_plan_hash": args["preview_plan_hash"]}, "PREVIEW_MISMATCH")
        self.denied(args | {"preview_plan_hash": args["source_plan_hash"]}, "PREVIEW_MISMATCH")
        self.denied(args | {"source_plan_hash": wrong}, "PREVIEW_MISMATCH")
        self.denied(args | {"operation_id": "missing"}, "UNKNOWN_OPERATION")
        for key in ("output_path", "controller_verified"):
            with self.assertRaises(ToolError):
                self.tool(_TOOL, args | {key: "not a diagnostic input"})
        settings = original["spec"]["phases"][0]["setup"]
        old_args = self.c.guard() | dict(grid_id=grid.id, spec=old_flat.two_tools(settings))
        old = self.tool(old_flat._TOOL, old_args | dict(phase="rough", limit=1))
        old_id = self.tool(v17._CONFIRM, old_args | dict(request_id="two-flat-still-separate",
                                                       plan_hash=old["plan_hash"]))["operation_id"]
        old = self.tool(v17._READ, self.c.guard() | dict(operation_id=old_id, phase="rough", limit=1))
        self.denied(self.c.guard() | {"operation_id": old_id, "source_plan_hash": old["plan_hash"],
                                    "preview_plan_hash": old["preview_plan_hash"]}, "UNSUPPORTED_OPERATION_TYPE")
        self.denied(self.c.guard() | {"operation_ids": [old_id]}, "UNSUPPORTED_OPERATION_TYPE",
                    name="inspect_eng_write_preflight")
        self.denied(self.c.guard() | {"plan_id": uid, "name": "v20 not v19", "record_hash": args["source_plan_hash"],
                                     "review_hash": args["preview_plan_hash"]}, "STALE_PROJECT_SPLIT_CONVEX_RECIPE_PLAN",
                    name="inspect_project_split_convex_recipe_pair_eng_requirements")
        self.denied(args, "STALE_DOCUMENT")
        self.tool("cam_set_enabled", self.c.guard() | {"operation_id": uid, "enabled": False})
        self.denied(args | self.c.guard(), "DISABLED_OPERATION")
        self.tool("cam_set_enabled", self.c.guard() | {"operation_id": uid, "enabled": True})
        native = self.c.document.drawing
        moved = replace(grid, origin_xy_mm=(grid.origin_xy_mm[0]+.125, grid.origin_xy_mm[1]))
        self.c.document.edit(replace(native, height_grids=(moved,)))
        self.denied(args | self.c.guard(), "STALE_OPERATION")
        self.c.document.edit(replace(self.c.document.drawing, height_grids=()))
        self.denied(args | self.c.guard(), "MISSING_OPERATION_GRID")

    def test_bad_late_ball_motion_and_shared_action_budget_reject_whole_group(self):
        uid, _, _ = self.setup_mixed(far=True)
        args = self.bind(uid)
        frozen = self.c._read_saved_rough_ball_relief(uid, **self.c.guard())
        rough, finish = frozen.preview.operands
        last = finish.ball.steps[-1]
        tail = replace(last, end_mm=(last.end_mm[0]+.375, *last.end_mm[1:]))
        altered_path = replace(finish.source, steps=(*finish.ball.steps[:-1], tail))
        bad = replace(frozen, preview=replace(frozen.preview, operands=(
            rough, replace(finish, ball=replace(finish.ball, path=altered_path)),
        )))
        with patch.object(self.c, "_read_saved_rough_ball_relief", return_value=bad):
            failure = self.denied(args, "INVALID_ENG_PREFLIGHT_SOURCE")
        for text in (uid, "独立相 finish", "动作 " + str(finish.count-1), finish.stage.stage.stage_id, "工件 XYZ"):
            self.assertIn(text, failure["message"])
        with patch.object(s23, "MAX_ACTIONS", rough.count+finish.count-1):
            failure = self.denied(args, "ENG_PREFLIGHT_LIMIT")
        self.assertIn("独立相 finish", failure["message"])

    def test_mutation_after_both_checked_does_not_return_a_stale_report(self):
        uid, _, _ = self.setup_mixed()
        args = self.bind(uid)
        describe = s23.describe_saved_rough_ball

        def changed(*a, **kw):
            result = describe(*a, **kw)
            self.c.cam_set_enabled(uid, False, **self.c.guard())
            return result

        with patch.object(s23, "describe_saved_rough_ball", side_effect=changed):
            error = self.tool(_TOOL, args, error=True)
        self.assertEqual(error["code"], "STALE_DOCUMENT")
        self.assertTrue({"diagnostic_hash", "requirements", "phases"}.isdisjoint(error))
