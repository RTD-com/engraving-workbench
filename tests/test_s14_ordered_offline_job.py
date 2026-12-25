"""Three genuine lanes through strict MCP, with independent frozen source pages."""
from dataclasses import replace
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import ordered_job_review as ordered, storage, toolpath_model
import test_s18_r12_l_recipe_pair as registered
from test_s13_machining_setup import SPEC, attach_existing, declare
import test_s21_project_recipe_pair_plan as saved_pair

_SUMMARY = "inspect_ordered_offline_job"
_READ = "read_ordered_offline_job_steps"
_SAVED = "inspect_toolpath_model"
_PLAN = "read_project_recipe_pair_plan"


def independent_digest(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


class S14OrderedOfflineJobTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    state = registered.S18R12LRecipePairTests.state
    tool = registered.S18R12LRecipePairTests.tool
    fixture = saved_pair.S21ProjectRecipePairPlanTests.fixture

    def planar(self, base, *, tag="third", origin=None, bounds=None, diameter=2.0, overrides=None, original=None):
        c = self.c
        origin = list(origin if origin is not None else (base[0]+19.375, base[1]+65.625))
        if original is None:
            x, y = origin
            arc = c.create_polyline([(x+7, y+6, -1), (x+13, y+6), (x+15.5, y+9.25)], **c.guard())["entity_id"]
            line = c.create_line((x+3.25, y+14), (x+16, y+15.75), **c.guard())["entity_id"]
            original = [arc, line]
        spec = SPEC | {"work_origin_mm": origin, "stock_bounds_mm": bounds or [-18, -17, 54, 48],
                       "tool_diameter_mm": diameter, "depth_mm": 2.375, "max_stepdown_mm": .75, "safety_z_mm": 5.125}
        op = attach_existing(c, original, spec, request_id=tag)
        parameters = c.get_machining_setup(op, **c.guard())["parameters"]
        details = declare(parameters, tag) | (overrides or {})
        prepared = c.preview_machining_setup(op, details, **c.guard())
        c.commit_machining_setup(op, details, prepared["confirmation_token"], **c.guard())
        return op, original

    def commit_pair(self, declaration):
        c = self.c
        handoff = self.tool("prepare_engraving_recipe_pair", declaration | c.guard())["handoff"]
        trial = self.tool("preview_engraving_recipe_pair", handoff | {"limit": 1})
        return self.tool("confirm_project_recipe_pair_plan",
                         dict(name="已核 复算两道", handoff=handoff, batch_hash=trial["batch_hash"],
                              confirmed=True, **c.guard()))["plan"]

    def request(self, standalone, record, *, pair_first=True):
        order = [ordered.PAIR, ordered.PLANAR] if pair_first else list(ordered.SOURCE_KINDS)
        return dict(planar_operation_id=standalone, plan_id=record["id"], name=record["name"],
                    record_hash=record["record_hash"], source_order=order, **self.c.guard())

    def pair_request(self, plan):
        return dict(plan_id=plan["id"], name=plan["name"], record_hash=plan["record_hash"], **self.c.guard())

    def refuse(self, tool, args, code):
        before = self.state()
        response = self.tool(tool, args, error=True)
        self.assertEqual(response["code"], code, response)
        self.assertEqual(self.state(), before)
        return response

    def all_job_steps(self, request, summary, row):
        offset, result = 0, []
        while offset is not None:
            args = request | dict(operation_id=row["operation_id"], review_hash=summary["review_hash"],
                                  offset=offset, limit=100)
            page = self.tool(_READ, args)
            self.assertEqual(page, self.c.read_ordered_offline_job_steps(**args))
            self.assertEqual({k: v for k, v in page.items() if k != "page"}, summary)
            self.assertEqual(page["page"]["operation_index"], row["operation_index"])
            self.assertEqual(page["page"]["operation_id"], row["operation_id"])
            result.extend(page["page"]["steps"])
            offset = page["page"]["next_offset"]
        self.assertEqual(len(result), row["step_count"])
        self.assertEqual(independent_digest([{k: v for k, v in step.items() if k != "index"} for step in result]),
                         row["action_sha256"])
        return result

    def all_separate_steps(self, row, plan, old_planar, old_pair):
        offset, result = 0, []
        while offset is not None:
            if row["source_kind"] == ordered.PLANAR:
                oid = row["operation_id"]
                page = self.tool("read_toolpath_model_steps", dict(operation_ids=[oid], operation_id=oid,
                                 model_hash=old_planar["model_hash"], offset=offset, limit=100, **self.c.guard()))
            else:
                page = self.tool(_PLAN, self.pair_request(plan) | dict(
                    operation_index=row["source_operation_index"], review_hash=old_pair["review_hash"],
                    offset=offset, limit=100))["page"]
            result.extend(page["steps"])
            offset = page["next_offset"]
        return result

    def test_actual_r12_and_saved_planar_two_orders_keep_original_sources_physical_boundary_unresolved(self):
        for base, reverse in (((16.75, -43.125), False), ((-512_923.625, 618_441.375), True)):
            with self.subTest(base=base, reverse=reverse):
                declaration, _, _ = self.fixture(base, reverse=reverse)
                oid, _ = self.planar(base)
                plan = self.commit_pair(declaration)
                old_s14 = self.tool(_SAVED, dict(operation_ids=[oid], **self.c.guard()))
                old_s21 = self.tool(_PLAN, self.pair_request(plan) | {"limit": 1})
                expected_pair_ids = [lane["operation_id"] for lane in old_s21["operations"]]
                early = self.request(oid, plan, pair_first=False)
                late = self.request(oid, plan, pair_first=True)
                before = self.state()
                with (patch.object(storage, "save_project") as write, patch.object(storage, "read_dxf") as read,
                      patch.object(self.c, "_offline_toolpath_model", wraps=self.c._offline_toolpath_model) as planar,
                      patch.object(self.c, "_project_recipe_pair_plan_snapshot",
                                   wraps=self.c._project_recipe_pair_plan_snapshot) as pair):
                    first = self.tool(_SUMMARY, early)
                    planar.assert_called_once()
                    pair.assert_called_once()
                    self.assertEqual(first, self.c.inspect_ordered_offline_job(**early))
                    second = self.tool(_SUMMARY, late)
                    self.assertEqual([row["operation_id"] for row in first["operations"]], [oid, *expected_pair_ids])
                    self.assertEqual([row["operation_id"] for row in second["operations"]], [*expected_pair_ids, oid])
                    self.assertNotEqual(first["review_hash"], second["review_hash"])
                    self.assertEqual([group["source_hash"] for group in first["sources"]],
                                     [old_s14["model_hash"], old_s21["review_hash"]])
                    self.assertEqual(first["sources"][1]["provenance"]["current_batch_hash"], old_s21["current_batch_hash"])
                    self.assertEqual(first["sources"][1]["provenance"]["record_hash"], plan["record_hash"])
                    self.assertEqual(first["scope"], "neutral_ordered_offline_job_review")
                    self.assertEqual((first["units"], first["operation_count"]), ("mm", 3))
                    self.assertEqual(first["step_count"], old_s14["operations"][0]["step_count"] + old_s21["step_count"])
                    for key in ("machine_ready", "writes_files", "inter_operation_motions_generated",
                                "supports_export", "executable_model"):
                        self.assertFalse(first[key], key)
                    self.assertEqual(first["review_hash"],
                                     independent_digest({key: v for key, v in first.items() if key != "review_hash"}))
                    self.assertEqual([t["cross_source"] for t in first["transitions"]], [True, False])
                    self.assertEqual([t["cross_source"] for t in second["transitions"]], [False, True])
                    for i, transition in enumerate(second["transitions"]):
                        self.assertEqual((transition["from_operation_index"], transition["to_operation_index"]), (i, i+1))
                        self.assertEqual(transition["status"], "unresolved")
                        self.assertIn("INTER_OPERATION_MOTION_UNRESOLVED", transition["unresolved_requirements"])
                        self.assertNotIn("steps", transition)
                    for row in second["operations"]:
                        which = row["source_operation_index"]
                        if row["source_kind"] == ordered.PLANAR:
                            expected = old_s14["operations"][0]
                            setup = self.c.get_machining_setup(oid, **self.c.guard())["setup"]
                            self.assertEqual(row["stock"], setup["stock"])
                        else:
                            expected = old_s21["operations"][which]
                            self.assertEqual(row["stock"], expected["stock"])
                            self.assertEqual(row["source_scope"], expected["scope"])
                            self.assertEqual(row["source_model_hash"], expected["model_hash"])
                        for key in ("operation_id", "tool", "frame", "source", "step_count"):
                            self.assertEqual(row[key], expected[key])
                        observed = self.all_job_steps(late, second, row)
                        self.assertEqual(observed, self.all_separate_steps(row, plan, old_s14, old_s21))
                        signs = {step["sweep_deg"] for step in observed if step["type"] == "arc"}
                        self.assertEqual(signs, {-180} if row["source_kind"] == ordered.PLANAR else
                                         {-180, 55} if row["mode"] == "on_line" else set())
                        self.assertTrue(all(step["type"] != "event" for step in observed))
                    self.refuse(_READ, early | dict(operation_id=oid, review_hash=second["review_hash"]), "PREVIEW_MISMATCH")
                    self.refuse(_READ, late | dict(operation_id=plan["id"], review_hash=second["review_hash"]), "UNKNOWN_OPERATION")
                    write.assert_not_called()
                    read.assert_not_called()
                self.assertEqual(self.state(), before)
                archive = self.workspace / "neutral groups.cad.json"
                self.c.save_project_as(archive, **self.c.guard())
                self.c.open_project(archive, **self.c.guard())
                self.refuse(_SUMMARY, early, "STALE_DOCUMENT")
                revived = self.request(oid, plan, pair_first=True)
                self.refuse(_READ, revived | dict(operation_id=oid, review_hash=second["review_hash"]), "PREVIEW_MISMATCH")
                self.assertEqual(self.tool(_SUMMARY, revived)["step_count"], second["step_count"])
                archive.unlink()

    def test_late_disabled_stale_corrupt_or_budget_aborts_without_a_page(self):
        declaration, (_, _, keep, _), _ = self.fixture()
        oid, _ = self.planar((16.75, -43.125))
        plan = self.commit_pair(declaration)
        c = self.c
        pair_first = self.request(oid, plan, pair_first=True)
        prior = self.tool(_SUMMARY, pair_first)
        op_first = self.request(oid, plan, pair_first=False)
        prior_saved = self.tool(_SUMMARY, op_first)
        read_pair = pair_first | dict(operation_id=prior["operations"][0]["operation_id"], review_hash=prior["review_hash"])
        read_saved = op_first | dict(operation_id=oid, review_hash=prior_saved["review_hash"])
        c.cam_set_enabled(oid, False, **c.guard())
        with patch.object(c, "_project_recipe_pair_plan_snapshot", wraps=c._project_recipe_pair_plan_snapshot) as first:
            late = self.refuse(_READ, read_pair | c.guard(), "DISABLED_OPERATION")
            self.assertIn(oid, late["message"])
            first.assert_called_once()
        c.undo(**c.guard())
        c.move_entities([keep], [.625, -.125], **c.guard())
        with patch.object(c, "_offline_toolpath_model", wraps=c._offline_toolpath_model) as first:
            self.refuse(_READ, read_saved | c.guard(), "STALE_PROJECT_RECIPE_PLAN_SOURCE")
            first.assert_called_once()
        c.undo(**c.guard())

        request = self.request(oid, plan, pair_first=False)
        before = self.tool(_SUMMARY, request)
        read = request | dict(operation_id=oid, review_hash=before["review_hash"], limit=1)
        original_region = c._engraving_region_toolpath_snapshot

        def bad_tail(*args, **kwargs):
            actual, report = original_region(*args, **kwargs)
            damaged = replace(actual.steps[-1], end=actual.steps[-1].start)
            return replace(actual, steps=(*actual.steps[:-1], damaged)), report

        with patch.object(c, "_engraving_region_toolpath_snapshot", side_effect=bad_tail):
            error = self.refuse(_READ, read, "INVALID_TOOLPATH")
            self.assertIn("第 2 道", error["message"])

        groups = (c._ordered_job_planar(oid, **c.guard()),
                  c._ordered_job_pair(plan["id"], plan["name"], plan["record_hash"], **c.guard()))
        budgets = [sum(len(lane.path.steps) for lane in group.lanes) for group in groups]
        byte_sizes = [sum(len(toolpath_model.Toolpath((lane.path,)).to_json().encode()) for lane in group.lanes)
                      for group in groups]
        self.assertLess(max(budgets), sum(budgets))
        with patch.object(toolpath_model, "MAX_STEPS", max(budgets)):
            self.refuse(_READ, read, "TOOLPATH_LIMIT")
        with patch.object(toolpath_model, "MAX_JSON_BYTES", max(byte_sizes)+1):
            self.refuse(_READ, read, "TOOLPATH_LIMIT")
        self.refuse(_READ, read | {"offset": before["operations"][0]["step_count"]+1}, "INVALID_ARGUMENT")
        self.refuse(_SUMMARY, request | {"source_order": [ordered.PLANAR, ordered.PLANAR]}, "INVALID_ARGUMENT")
        self.refuse(_SUMMARY, request | {"record_hash": "0"*64}, "STALE_PROJECT_RECIPE_PLAN")
        self.refuse(_SUMMARY, request | {"name": "错名称"}, "STALE_PROJECT_RECIPE_PLAN")
        with self.assertRaises(ToolError):
            self.tool(_SUMMARY, request | {"output_path": "not-requested.eng"})
        with self.assertRaises(ToolError):
            self.tool(_READ, read | {"limit": 101})

    def test_shared_definitions_cannot_be_guessed_and_equal_declarations_are_not_a_transition(self):
        c = self.c
        declaration, (trace, _, _, _), _ = self.fixture()
        recipe = declaration["operations"][0]["recipe"]
        frame, tool, stock = (recipe[key] for key in ("frame", "tool", "stock"))
        ox, oy = frame["origin_drawing_xy_mm"]
        true_frame = frame["origin_drawing_xy_mm"]
        shifted = [ox+.5, oy+1.25]
        true_bounds = stock["bounds_work_mm"]
        different_tool = self.planar((0, 0), tag="same-tool-name", overrides={
            "tool": tool | {"diameter_mm": 2.0},
        })[0]
        different_frame = self.planar((0, 0), tag="same-frame-name", origin=shifted, overrides={
            "frame": frame | {"origin_drawing_xy_mm": shifted},
        })[0]
        different_stock = self.planar((0, 0), tag="same-stock-shifted", origin=shifted, bounds=true_bounds, overrides={
            "stock": stock,
        })[0]
        duplicate = self.planar((0, 0), tag="same-source-object", origin=true_frame, bounds=true_bounds,
                                original=[trace[0]])[0]
        plan = self.commit_pair(declaration)
        for field, oid in (("tool", different_tool), ("frame", different_frame), ("stock", different_stock)):
            error = self.refuse(_SUMMARY, self.request(oid, plan), "ORDERED_JOB_IDENTITY_CONFLICT")
            self.assertIn(field, error["message"])
            self.assertIn(oid, error["message"])
        collision = self.refuse(_SUMMARY, self.request(duplicate, plan), "INVALID_ORDERED_JOB_SOURCE")
        self.assertIn(trace[0], collision["message"])
        # Two native CAM records cannot contradict one another under S13's
        # existing guard; remove the conflicting controls before making an
        # exactly equal declaration as a separate current native saved row.
        for oid in (different_tool, different_frame, different_stock):
            c.cam_delete(oid, **c.guard())
        matching = self.planar((0, 0), tag="fully-same-definitions", origin=true_frame, bounds=true_bounds,
                               diameter=tool["diameter_mm"], overrides=dict(stock=stock, tool=tool, frame=frame))[0]
        linked = self.tool(_SUMMARY, self.request(matching, plan, pair_first=False))
        t = linked["transitions"][0]
        self.assertEqual(t["same_declared_context"], dict(stock=True, tool=True, frame=True))
        self.assertEqual(t["unresolved_requirements"], ["INTER_OPERATION_MOTION_UNRESOLVED"])
        self.assertEqual(t["status"], "unresolved")
        self.assertTrue(t["cross_source"])
