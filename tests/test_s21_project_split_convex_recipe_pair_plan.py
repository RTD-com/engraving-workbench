"""A separate project archive for the current true trace and split-LINE clearing pair."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, engraving_recipe, split_convex_recipe_pair_plan as archive, storage
from engraving.commands import Commands
from engraving.document import SavedSplitConvexRecipePairPlan
from test_engraving_intent import mark
import test_s17_split_convex_line_toolpath as old_contour
import test_s18_r12_mixed_island_pair as old_mixed
import test_s18_r12_split_convex_pair as fresh
import test_s21_project_mixed_recipe_pair_plan as legacy_mixed
import test_s21_project_recipe_pair_plan as legacy_rect

_INSPECT, _CONFIRM, _READ, _REMOVE = (
    f"{verb}_project_split_convex_recipe_pair_plan" for verb in ("inspect", "confirm", "read", "remove")
)
_FIELD = "split_convex_recipe_pair_plan"
_PAIR = "preview_engraving_recipe_pair"
_KIND = engraving_recipe.SPLIT_CONVEX_PAIR_KIND


class ProjectSplitConvexRecipePairPlanTests(unittest.TestCase):
    setUp = fresh.R12SplitConvexPairTests.setUp
    fixture = fresh.R12SplitConvexPairTests.fixture
    prepare = fresh.R12SplitConvexPairTests.prepare
    state = fresh.R12SplitConvexPairTests.state
    tool = fresh.R12SplitConvexPairTests.tool

    def declaration(self, *, mirror=False, observe=False):
        raw, _, spare = self.fixture(mirror=mirror)
        rim = next(row for row in raw["operations"] if row["kind"] == _KIND)
        if not observe:
            rim["recipe"].pop("feed_mm_min")
        trace = next(row for row in raw["operations"] if row["kind"] == "on_line")
        rail = rim["edges"][-1]["entity_id"]
        self.c.set_contour_roles([mark(rail, "outline"), mark(trace["recipe"]["entity_ids"][0], "on_line")], **self.c.guard())
        self.c.select_entities([spare, rail])
        return raw | self.c.guard(), spare

    def trial(self, raw, name="两道真实原线复核"):
        handoff = self.prepare(raw | self.c.guard())
        first = self.tool(_PAIR, handoff | {"limit": 5})
        return dict(name=name, handoff=handoff, batch_hash=first["batch_hash"], confirmed=True, **self.c.guard()), first

    def identity(self, plan):
        return dict(plan_id=plan["id"], name=plan["name"], record_hash=plan["record_hash"], **self.c.guard())

    def save(self, name):
        self.tool("save_project_as", {"path": name, **self.c.guard()})
        return json.loads((self.workspace / name).read_bytes())

    def reopen(self, name):
        return self.tool("open_project", {"path": name, **self.c.guard()})

    def deny(self, tool, arguments, code):
        before = self.state()
        bad = self.tool(tool, arguments, error=True)
        self.assertEqual(bad["code"], code, bad)
        self.assertTrue({"review_hash", "page", "operations", "plan"}.isdisjoint(bad), bad)
        self.assertEqual(self.state(), before)
        return bad

    def all_pages(self, name, base, digest_key):
        first = self.tool(name, base | {"limit": 43})
        lanes = []
        for lane in range(2):
            result, actions = first if lane == 0 else self.tool(
                name, base | {digest_key: first[digest_key], "operation_index": lane, "limit": 43}), []
            while True:
                page = result["page"]
                actions.extend(page["steps"])
                self.assertEqual(result[digest_key], first[digest_key])
                if page["next_offset"] is None:
                    break
                result = self.tool(name, base | {digest_key: first[digest_key], "operation_index": lane, "limit": 43,
                                                 "offset": page["next_offset"]})
            lanes.append(actions)
        return first, lanes

    def test_true_r12_explicit_confirm_near_and_mirror_far_then_reopen_both_original_lanes(self):
        for far in (False, True):
            with self.subTest(far=far):
                self.c = Commands()
                config, _ = self.declaration(mirror=far)
                self.assertEqual(self.save(f"原图 {far}.cad.json")["schema_version"], 7)
                request, known = self.trial(config)
                before = self.state()
                self.deny(_CONFIRM, request | {"confirmed": False}, "PROJECT_RECIPE_PLAN_CONFIRMATION_REQUIRED")
                self.deny(_CONFIRM, request | {"batch_hash": "8"*64}, "PREVIEW_MISMATCH")
                with patch.object(storage, "save_project", side_effect=AssertionError("确认不储存工程文件")):
                    saved = self.tool(_CONFIRM, request)
                self.assertTrue(saved["changed"])
                self.assertEqual(self.state()[-1], before[-1])
                self.assertEqual(self.c.document.selection, before[2])
                plan = saved["plan"]
                self.assertIs(type(self.c.document.drawing.split_convex_recipe_pair_plan), SavedSplitConvexRecipePairPlan)
                self.assertIsNone(self.c.document.drawing.recipe_pair_plan)
                self.assertFalse(self.c.document.drawing.cam_operations)
                self.assertEqual(plan["operations"], archive.declarations(request["handoff"]["operations"]))
                self.assertEqual(set(plan), {"assignments", "operations", "source_geometry", "stored_roles",
                                            "variant", "id", "name", "record_hash", "replay_evidence_hash"})
                self.assertEqual(set(plan["stored_roles"].values()), {"outline", "on_line", None})
                original = self.identity(plan)
                first = self.tool(_READ, original | {"limit": 5})
                self.assertEqual(known["page"]["steps"], first["page"]["steps"])
                self.assertNotEqual(known["batch_hash"], first["current_batch_hash"])
                self.assertEqual(first["replay_evidence_hash"], plan["replay_evidence_hash"])
                self.assertEqual(first["scope"], archive.REVIEW_SCOPE)
                for flag in ("active_cam_operation", "machine_ready", "writes_files", "supports_export",
                             "inter_operation_motions_generated"):
                    self.assertIs(first[flag], False)
                name = f"工程双道 {far}.cad.json"
                native = self.save(name)
                self.assertEqual((native["schema_version"], native[_FIELD], native["cam_operations"]), (19, plan, []))
                for field in ("steps", "scan_rows", "recipe_hash", "region_hash", "document_id", "operation_id",
                              "feed_mm_min", "spindle_rpm", "batch_hash", "model_hash", "review_hash"):
                    self.assertNotIn(f'"{field}"', json.dumps(native[_FIELD]))
                self.reopen(name)
                self.deny(_READ, original, "STALE_DOCUMENT")
                fresh_identity = self.identity(plan)
                self.deny(_READ, fresh_identity | {"review_hash": first["review_hash"]}, "PREVIEW_MISMATCH")
                self.deny(_READ, fresh_identity | {"operation_index": 1}, "PREVIEW_MISMATCH")
                self.deny(_READ, fresh_identity | {"offset": 1}, "PREVIEW_MISMATCH")
                before = self.state()
                with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=AssertionError("只查原来源")):
                    self.assertEqual(self.tool(_INSPECT, self.c.guard())["plan"], plan)
                saved_first, saved_actions = self.all_pages(_READ, fresh_identity, "review_hash")
                renewed, _ = self.trial(config)
                live_first, live_actions = self.all_pages(_PAIR, renewed["handoff"], "batch_hash")
                self.assertEqual(saved_actions, live_actions)
                self.assertEqual(saved_first["operations"], live_first["operations"])
                self.assertEqual(saved_first["same_declared_context"], {"frame": False, "tool": False, "stock": False})
                trace = saved_actions[1 if far else 0]
                self.assertEqual({step["sweep_deg"] < 0 for step in trace if step["type"] == "arc"}, {False, True})
                rim = saved_first["operations"][0 if far else 1]
                self.assertEqual(rim["source_edges"], next(op["edges"] for op in plan["operations"] if op["kind"] == _KIND))
                self.assertTrue(all(row["start_edge_indices"] and row["end_edge_indices"] for row in rim["scan_rows"]))
                self.assertEqual(before, self.state())

    def test_new_slot_coexists_with_each_legacy_paired_variant_and_v18_without_migrating(self):
        for mixed in (False, True):
            with self.subTest(mixed=mixed):
                self.c = Commands()
                if mixed:
                    raw, _, _ = old_mixed.fixture(self)
                    request, _ = legacy_mixed.S21MixedRecipePairPlanTests.prepare(self, raw)
                    old_conf, old_read, old_inspect = legacy_mixed._CONFIRM, legacy_mixed._READ, legacy_mixed._INSPECT
                else:
                    raw, _, _ = legacy_rect.S21ProjectRecipePairPlanTests.fixture(self)
                    request, _ = legacy_rect.S21ProjectRecipePairPlanTests.trial(self, raw)
                    old_conf, old_read, old_inspect = legacy_rect._CONFIRM, legacy_rect._READ, legacy_rect._INSPECT
                old = self.tool(old_conf, request)["plan"]
                legacy = self.save(f"独立旧双道 {mixed}.cad.json")
                self.assertEqual(legacy["schema_version"], 15 if mixed else 13)
                old_drawing = self.c.document.drawing
                settings, _ = self.declaration(mirror=mixed)
                # Fixture composition: import itself deliberately replaces
                # the drawing. Coexistence uses both real R12 imports.
                doc = self.c.document
                current = doc.drawing
                existing = {layer.name.casefold() for layer in current.layers}
                doc.edit(replace(current, layers=current.layers + tuple(
                    layer for layer in old_drawing.layers if layer.name.casefold() not in existing),
                    entities=current.entities + old_drawing.entities, sources=current.sources + old_drawing.sources,
                    contour_roles=current.contour_roles + old_drawing.contour_roles, recipe_pair_plan=old_drawing.recipe_pair_plan))
                rim = next(row for row in settings["operations"] if row["kind"] == _KIND)
                outline = old_contour.SplitConvexLineToolpathTests.request(
                    self, rim["edges"], tuple(rim["recipe"]["frame"]["origin_drawing_xy_mm"]),
                )
                prior_profile = self.tool("preview_convex_line_contour_toolpath", outline | {"limit": 1})
                contour = self.tool("confirm_project_convex_line_contour_plan", outline | {
                    "name": "同原线 S17 沿周方案", "model_hash": prior_profile["model_hash"], "confirmed": True,
                })["plan"]
                self.assertEqual(self.save(f"独立旧闭环 {mixed}.cad.json")["schema_version"], 18)
                request, _ = self.trial(settings)
                placed = self.tool(_CONFIRM, request)["plan"]
                version19 = f"共存工程 {mixed}.cad.json"
                native = self.save(version19)
                self.assertEqual((native["schema_version"], native[_FIELD], native["recipe_pair_plan"],
                                  native["convex_line_contour_plan"]), (19, placed, old, contour))
                self.reopen(version19)
                self.assertEqual(self.tool(old_inspect, self.c.guard())["plan"], old)
                self.assertEqual(self.tool("inspect_project_convex_line_contour_plan", self.c.guard())["plan"], contour)
                self.assertEqual(self.tool(_INSPECT, self.c.guard())["plan"], placed)
                self.assertTrue(self.tool(old_read, self.identity(old) | {"limit": 1})["page"]["steps"])
                self.assertTrue(self.tool(_READ, self.identity(placed) | {"limit": 1})["page"]["steps"])
                self.tool(_REMOVE, self.identity(placed) | {"confirmed": True})
                reduced = self.save(f"移除后原版式 {mixed}.cad.json")
                self.assertEqual(reduced["schema_version"], 18)
                self.assertNotIn(_FIELD, reduced)
                self.assertEqual((reduced["recipe_pair_plan"], reduced["convex_line_contour_plan"]), (old, contour))

    def test_only_explicit_replace_and_remove_no_policy_promotion_or_mutation_on_reject(self):
        raw, _ = self.declaration(observe=True)
        observed, _ = self.trial(raw)
        self.deny(_CONFIRM, observed, "PROJECT_RECIPE_PLAN_MACHINE_PARAMETERS")
        next(op for op in raw["operations"] if op["kind"] == _KIND)["recipe"].pop("feed_mm_min")
        request, _ = self.trial(raw)
        saved = self.tool(_CONFIRM, request)["plan"]
        self.c.undo(**self.c.guard())
        self.assertEqual(self.tool(_INSPECT, self.c.guard())["status"], "empty")
        self.c.redo(**self.c.guard())
        self.assertEqual(self.tool(_INSPECT, self.c.guard())["plan"], saved)
        replaced, _ = self.trial(raw)
        self.deny(_CONFIRM, replaced, "PROJECT_RECIPE_PLAN_EXISTS")
        self.deny(_CONFIRM, replaced | {"expected_plan_id": saved["id"]}, "INVALID_ARGUMENT")
        self.deny(_CONFIRM, replaced | {"expected_plan_id": saved["id"], "expected_record_hash": "b"*64},
                  "STALE_PROJECT_SPLIT_CONVEX_RECIPE_PLAN")
        cas = {"expected_plan_id": saved["id"], "expected_record_hash": saved["record_hash"]}
        earlier = self.state()
        self.assertFalse(self.tool(_CONFIRM, replaced | cas)["changed"])
        self.assertEqual(self.state(), earlier)
        changed = self.tool(_CONFIRM, replaced | cas | {"name": "另一明确复核名"})
        after = changed["plan"]
        self.assertEqual(after["id"], saved["id"])
        self.assertNotEqual(after["record_hash"], saved["record_hash"])
        self.assertEqual(after["replay_evidence_hash"], saved["replay_evidence_hash"])
        self.deny(_REMOVE, self.identity(after) | {"confirmed": False}, "PROJECT_RECIPE_PLAN_CONFIRMATION_REQUIRED")
        self.deny(_REMOVE, self.identity(saved) | {"confirmed": True}, "STALE_PROJECT_SPLIT_CONVEX_RECIPE_PLAN")
        for tool in ("inspect_toolpath_model", "inspect_eng_write_preflight"):
            self.deny(tool, self.c.guard() | {"operation_ids": [after["id"]]}, "UNKNOWN_OPERATION")
        self.deny("inspect_ordered_offline_job", self.identity(after) | {
            "planar_operation_id": "independent-id", "source_order": ["saved_planar", "reviewed_pair"],
        }, "STALE_PROJECT_RECIPE_PLAN")
        self.assertEqual(self.c.document.drawing.cam_operations, ())
        self.assertEqual(self.tool(_REMOVE, self.identity(after) | {"confirmed": True})["status"], "empty")
        self.c.undo(**self.c.guard())
        self.assertEqual(self.tool(_INSPECT, self.c.guard())["plan"], after)

    def test_source_change_and_bad_last_typed_action_prevent_even_first_page(self):
        raw, spare = self.declaration()
        request, _ = self.trial(raw)
        plan = self.tool(_CONFIRM, request)["plan"]
        first = self.tool(_READ, self.identity(plan) | {"limit": 1})
        self.c.select_entities([])
        self.assertEqual(self.tool(_READ, self.identity(plan) | {"review_hash": first["review_hash"], "limit": 1}), first)
        self.c.move_entities([spare], (.125, -.125), **self.c.guard())
        self.assertEqual(self.tool(_INSPECT, self.c.guard())["status"], "ready_to_recalculate")
        self.deny(_READ, self.identity(plan) | {"review_hash": first["review_hash"]}, "PREVIEW_MISMATCH")
        self.assertTrue(self.tool(_READ, self.identity(plan) | {"limit": 1})["page"]["steps"])
        rail = next(row["entity_id"] for row in raw["assignments"] if row["role"] == "pocket")
        layer = self.c.get_entity(self.c.document.id, rail)["layer"]

        def remove_original():
            doc = self.c.document
            drawing = doc.drawing
            doc.edit(replace(drawing, entities=tuple(item for item in drawing.entities if item.id != rail)))

        for edit, code in ((lambda: self.c.update_layer(layer, locked=True, **self.c.guard()), "PROJECT_RECIPE_SOURCE_LOCKED"),
                           (lambda: self.c.update_layer(layer, off=True, **self.c.guard()), "PROJECT_RECIPE_SOURCE_HIDDEN"),
                           (lambda: self.c.set_contour_roles([mark(rail, "ignore")], **self.c.guard()), "PROJECT_RECIPE_SOURCE_ROLE_CHANGED"),
                           (lambda: self.c.move_entities([rail], (.0625, 0), **self.c.guard()), "PROJECT_RECIPE_SOURCE_CHANGED"),
                           (remove_original, "PROJECT_RECIPE_SOURCE_MISSING")):
            with self.subTest(code=code):
                edit()
                summary = self.tool(_INSPECT, self.c.guard())
                self.assertEqual(summary["status"], "stale")
                self.assertEqual(summary["source_issues"], [{"code": code, "entity_id": rail}])
                self.deny(_READ, self.identity(plan) | {"limit": 1}, "STALE_PROJECT_RECIPE_PLAN_SOURCE")
                self.c.undo(**self.c.guard())

        actual = self.c._engraving_recipe_pair_snapshot

        def late_invalid(**kwargs):
            operations, report = actual(**kwargs)
            tail = operations[-1]
            last = tail.steps[-1]
            broken = replace(last, end=(*last.end[:2], last.end[2] + .25))
            return (operations[0], replace(tail, steps=tail.steps[:-1] + (broken,))), report

        with patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=late_invalid):
            self.deny(_READ, self.identity(plan) | {"limit": 1}, "PREVIEW_MISMATCH")

    def test_damaged_archive_is_rejected_and_fresh_but_different_evidence_does_not_replay(self):
        raw, _ = self.declaration()
        request, _ = self.trial(raw)
        row = self.tool(_CONFIRM, request)["plan"]
        saved = self.save("独立记录.cad.json")
        for index, corrupt in enumerate((
            lambda obj: obj.pop(_FIELD),
            lambda obj: obj.update(schema_version=18),
            lambda obj: obj[_FIELD].update(record_hash="2"*64),
            lambda obj: obj[_FIELD].update(steps=[]),
            lambda obj: obj[_FIELD]["operations"][-1]["recipe"].update(feed_mm_min=20),
        )):
            payload = deepcopy(saved)
            corrupt(payload)
            if index >= 3:  # Correct checksum is not permission to add fields or observations.
                plan = payload[_FIELD]
                plan["record_hash"] = cam.canonical_digest({"scope": archive.SCOPE, "schema_version": 1,
                                                            **{k: v for k, v in plan.items() if k != "record_hash"}})
            filename = f"损坏候选 {index}.cad.json"
            (self.workspace / filename).write_text(json.dumps(payload), encoding="utf-8")
            self.deny("open_project", self.c.guard() | {"path": filename}, "INVALID_FILE")
        corrupt = deepcopy(saved)
        plan = corrupt[_FIELD]
        plan["replay_evidence_hash"] = "7"*64
        plan["record_hash"] = cam.canonical_digest({"scope": archive.SCOPE, "schema_version": 1,
                                                    **{k: v for k, v in plan.items() if k != "record_hash"}})
        (self.workspace / "证据漂移.cad.json").write_text(json.dumps(corrupt), encoding="utf-8")
        self.reopen("证据漂移.cad.json")
        self.assertEqual(self.tool(_INSPECT, self.c.guard())["status"], "ready_to_recalculate")
        self.deny(_READ, self.identity(plan) | {"limit": 1}, "PROJECT_SPLIT_CONVEX_RECIPE_EVIDENCE_CHANGED")
        with self.assertRaises(ToolError):
            self.tool(_READ, self.identity(row) | {"output_path": "禁止输出.dxf"})


if __name__ == "__main__":
    unittest.main()
