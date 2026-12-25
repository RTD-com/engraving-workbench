"""Actual S30 result and offline pair to explicitly confirmed v19 declarations."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import chinese_edit_engraving_pair as link, split_convex_recipe_pair_plan as archive, storage
from engraving.commands import Commands
import test_s21_project_split_convex_recipe_pair_plan as v19
import test_s30_chinese_edit_task as chinese
import test_s30_chinese_engraving_pair as s30

_CONFIRM = "confirm_chinese_edit_engraving_pair_plan"


class ChineseEngravingPairPlanTests(unittest.TestCase):
    setUp, tool, state, fixture, inputs, receipt = (s30.ChineseEngravingPairTests.__dict__[name]
        for name in ("setUp", "tool", "state", "fixture", "inputs", "receipt"))
    save, reopen, identity, all_pages, deny = (v19.ProjectSplitConvexRecipePairPlanTests.__dict__[name]
        for name in ("save", "reopen", "identity", "all_pages", "deny"))

    def request(self, args, *, name="当前定稿双道", pages=False):
        prepared = self.tool(s30._PREPARE, args)
        self.assertEqual(prepared["status"], "ready_for_preview")
        query = args | {"handoff_hash": prepared["handoff_hash"]}
        confirmed = query | {"name": name, "confirmed": True}
        if pages:
            reviewed, lanes = self.all_pages(s30._PREVIEW, query, "review_hash")
        else:
            reviewed, lanes = self.tool(s30._PREVIEW, query | {"limit": 1}), None
        return confirmed | {"review_hash": reviewed["review_hash"]}, reviewed, lanes

    def pair(self, *, far=False):
        args, _, arc, _, spare = self.inputs(mirror=far)
        spec = args["spec"]
        for lane in spec["operations"]:
            lane["recipe"].pop("feed_mm_min", None)
        return args, arc, spare

    def test_real_current_receipt_saves_declarations_only_both_frames_reopen_and_replay_near_and_far(self):
        for far in (False, True):
            with self.subTest(far=far):
                self.c = Commands()
                args, _, _ = self.pair(far=far)
                base = self.save(f"before-{far}.cad.json")
                self.assertEqual(base["schema_version"], 7)
                self.assertNotIn(v19._FIELD, base)
                request, actual, original_actions = self.request(args, pages=True)
                before, drawing = self.state(), self.c.document.drawing
                call = self.c._engraving_recipe_pair_snapshot
                with (patch.object(storage, "save_project", side_effect=AssertionError("确认不写文件")),
                      patch.object(self.c, "_engraving_recipe_pair_snapshot", wraps=call) as computed,
                      patch.object(self.c.document, "edit", wraps=self.c.document.edit) as editor):
                    outcome = self.tool(_CONFIRM, request)
                computed.assert_called_once()
                editor.assert_called_once()
                self.assertEqual(outcome["scope"], archive.SCOPE)
                self.assertEqual(outcome["confirmation_scope"], link.CONFIRM_SCOPE)
                self.assertEqual(outcome["confirmed_review_hash"], request["review_hash"])
                self.assertEqual(outcome["source_result_id"], request["result_id"])
                self.assertEqual(outcome["source_revision"], request["expected_revision"])
                self.assertEqual(outcome["revision"], request["expected_revision"] + 1)
                self.assertTrue(outcome["changed"])
                self.assertFalse(any(outcome[flag] for flag in ("toolpath_generated", "machine_ready", "writes_files",
                                                                "active_cam_operation", "supports_export")))
                self.assertEqual(self.state()[-1], before[-1])
                self.assertEqual(self.c.document.selection, before[2])
                self.assertEqual(self.c.document.selection_epoch, request["expected_selection_epoch"])
                self.assertEqual(replace(self.c.document.drawing, split_convex_recipe_pair_plan=None), drawing)
                record = outcome["plan"]
                self.assertEqual(self.tool(v19._INSPECT, self.c.guard())["plan"], record)
                self.deny(_CONFIRM, request, "STALE_DOCUMENT")  # No repeated side effects.
                with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=AssertionError("wrong receipt")):
                    self.deny(_CONFIRM, request | self.c.guard(), "TASK_RESULT_UNAVAILABLE")
                self.c.undo(**self.c.guard())
                self.assertIsNone(self.c.document.drawing.split_convex_recipe_pair_plan)
                self.assertEqual(self.c.document.drawing, drawing)
                self.c.redo(**self.c.guard())
                self.assertEqual(self.tool(v19._INSPECT, self.c.guard())["plan"], record)
                old_identity = self.identity(record)
                name = f"after-{far}.cad.json"
                project = self.save(name)
                self.assertEqual((project["schema_version"], project[v19._FIELD], project["cam_operations"]), (19, record, []))
                encoded = json.dumps(project[v19._FIELD])
                for forbidden in ("result_id", "result_hash", "result_entity_index", "document_id", "revision", "selection_epoch",
                                  "batch_hash", "handoff_hash", "review_hash", "model_hash", "steps", "scan_rows",
                                  "feed_mm_min", "spindle_rpm"):
                    self.assertNotIn(f'"{forbidden}"', encoded)
                for token in (request["result_id"], request["result_hash"], request["handoff_hash"], request["review_hash"]):
                    self.assertNotIn(token, encoded)
                self.reopen(name)
                self.deny(_CONFIRM, request, "STALE_DOCUMENT")
                self.deny(v19._READ, old_identity, "STALE_DOCUMENT")
                current = self.identity(record)
                self.deny(v19._READ, current | {"review_hash": request["review_hash"]}, "PREVIEW_MISMATCH")
                read, actions = self.all_pages(v19._READ, current, "review_hash")
                self.assertEqual(actions, original_actions)
                self.assertNotEqual(read["review_hash"], actual["review_hash"])
                self.assertEqual(read["same_declared_context"], {"frame": False, "tool": False, "stock": False})
                split, trace = (0, 1) if far else (1, 0)
                self.assertEqual({s["sweep_deg"] < 0 for s in actions[trace] if s["type"] == "arc"}, {True, False})
                self.assertEqual(read["operations"][split]["source_edges"], actual["operations"][split]["source_edges"])
                self.assertEqual(read["operations"][split]["scan_rows"], actual["operations"][split]["scan_rows"])
                self.assertEqual(self.tool(v19._INSPECT, self.c.guard())["plan"], record)

    def test_confirmation_is_separate_and_requires_s30_hash_not_draft_or_s18_model(self):
        args, arc, _ = self.pair()
        request, preview, _ = self.request(args)
        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=AssertionError("not authorized")):
            self.deny(_CONFIRM, request | {"confirmed": False}, "PROJECT_RECIPE_PLAN_CONFIRMATION_REQUIRED")
            self.deny(_CONFIRM, request | {"handoff_hash": "0"*64}, "PREVIEW_MISMATCH")
        with self.assertRaises(ToolError):
            self.tool(_CONFIRM, request | {"confirmed": 1})
        with self.assertRaises(ToolError):
            self.tool(_CONFIRM, request | {"batch_hash": preview["source_pair_hash"]})
        for incorrect in (request["handoff_hash"], preview["source_pair_hash"], "7"*64):
            self.deny(_CONFIRM, request | {"review_hash": incorrect}, "PREVIEW_MISMATCH")
        changed = deepcopy(request["spec"])
        changed["operations"].reverse()
        self.deny(_CONFIRM, request | {"spec": changed}, "PREVIEW_MISMATCH")
        pending = self.receipt(chinese.moving(arc), confirm=False)
        self.deny(_CONFIRM, request | {"result_id": pending["task_preview_id"], "result_hash": pending["task_hash"]},
                  "TASK_RESULT_UNAVAILABLE")
        self.assertEqual(self.tool(v19._INSPECT, self.c.guard())["status"], "empty")

    def test_existing_slot_only_replaced_with_exact_cas_and_legacy_command_remains_independent(self):
        args, arc, _ = self.pair()
        request, _, _ = self.request(args)
        initial = self.tool(_CONFIRM, request)["plan"]
        # A genuine unrelated selected object stays selected while an explicitly named arc changes again.
        new_receipt = self.receipt(chinese.moving(arc))
        entries = {row["entity_id"]: i for i, row in enumerate(new_receipt["entities"])}
        replacements = deepcopy(args["spec"])
        frozen_original = {row["kind"]: row for row in initial["operations"]}
        for lane in replacements["operations"]:
            if lane["kind"] == "on_line":
                lane["sources"][0] = {"result_entity_index": entries[arc]}
            else:
                lane["edges"] = deepcopy(frozen_original[lane["kind"]]["edges"])
        replacement, _, _ = self.request(chinese.receipt(new_receipt) | {"spec": replacements}, name="明确替换之后")
        self.deny(_CONFIRM, replacement, "PROJECT_RECIPE_PLAN_EXISTS")
        cas = {"expected_plan_id": initial["id"], "expected_record_hash": initial["record_hash"]}
        self.deny(_CONFIRM, replacement | cas | {"expected_record_hash": "3"*64},
                  "STALE_PROJECT_SPLIT_CONVEX_RECIPE_PLAN")
        self.deny(_CONFIRM, replacement | {"expected_plan_id": initial["id"]}, "INVALID_ARGUMENT")
        updated = self.tool(_CONFIRM, replacement | cas)["plan"]
        self.assertEqual(updated["id"], initial["id"])
        self.assertNotEqual(updated["record_hash"], initial["record_hash"])
        # The regular v19 confirm still accepts the independent original S18 handoff
        # and unchanged CAS, returns an ordinary v19 no-op, and does not use S30.
        canonical = self.tool("prepare_engraving_recipe_pair", {"assignments": updated["assignments"],
                                                              "operations": updated["operations"], **self.c.guard()})["handoff"]
        batch = self.tool("preview_engraving_recipe_pair", canonical | {"limit": 1})["batch_hash"]
        previous = self.state()
        unchanged = self.tool(v19._CONFIRM, {"name": updated["name"], "handoff": canonical, "batch_hash": batch,
                                            "confirmed": True, "expected_plan_id": updated["id"],
                                            "expected_record_hash": updated["record_hash"], **self.c.guard()})
        self.assertFalse(unchanged["changed"])
        self.assertEqual(unchanged["plan"], updated)
        self.assertNotIn("confirmation_scope", unchanged)
        self.assertEqual(self.state(), previous)

    def test_existing_v19_observation_refusal_not_silently_discarded(self):
        args, _, _, _, _ = self.inputs()
        request, _, _ = self.request(args)  # S30 can preview a reported (not executable) feed.
        self.deny(_CONFIRM, request, "PROJECT_RECIPE_PLAN_MACHINE_PARAMETERS")
        self.assertEqual(self.tool(v19._INSPECT, self.c.guard())["status"], "empty")

    def test_complete_models_and_late_receipt_or_selection_still_current_at_commit(self):
        for mode in ("missing_lane", "bad_tail", "replace_at_commit", "selection_aba_at_commit"):
            with self.subTest(mode=mode):
                self.c = Commands()
                args, arc, _ = self.pair()
                request, _, _ = self.request(args)
                before = self.state()
                compute = self.c._engraving_recipe_pair_snapshot
                retained = self.c.document.selection

                def bad_tail(*a, **kw):
                    (first, last), summary = compute(*a, **kw)
                    end = last.steps[-1]
                    wrong = replace(end, end=(end.end[0]+.5, *end.end[1:]))
                    return (first, replace(last, steps=(*last.steps[:-1], wrong))), summary

                def missing_lane(*a, **kw):
                    (first, _), summary = compute(*a, **kw)
                    return (first,), summary

                def late_receipt(*a, **kw):
                    actual = source_issues(*a, **kw)
                    if mode == "replace_at_commit":
                        document_version = self.c.document.revision
                        self.assertFalse(self.receipt(chinese.role(arc, "沿线"))["changed"])
                        self.assertEqual(self.c.document.revision, document_version)
                    else:
                        self.c.select_entities([arc])
                        self.c.select_entities(list(retained))
                    return actual

                source_issues = archive.source_issues
                if mode in ("missing_lane", "bad_tail"):
                    with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect={
                            "missing_lane": missing_lane, "bad_tail": bad_tail}[mode]):
                        self.deny(_CONFIRM, request, "PREVIEW_MISMATCH")
                else:
                    with patch.object(archive, "source_issues", side_effect=late_receipt):
                        error = self.tool(_CONFIRM, request, error=True)
                    self.assertEqual(error["code"], "TASK_RESULT_UNAVAILABLE" if mode == "replace_at_commit" else "STALE_SELECTION")
                    self.assertNotIn("plan", error)
                    expected = before if mode == "replace_at_commit" else before[:3] + (before[3]+2,) + before[4:]
                    self.assertEqual(self.state(), expected)
                self.assertEqual(self.c.document.selection, retained)
                self.assertEqual(self.tool(v19._INSPECT, self.c.guard())["status"], "empty")
