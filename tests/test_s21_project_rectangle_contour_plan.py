"""Synthetic Commands/MCP and on-disk S21 four-native-LINE recipe persistence."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from engraving import rectangle_contour_plan, rectangle_contour_toolpath, storage
from engraving.commands import Commands
from engraving.document import WorkbenchError
import test_s17_split_convex_line_toolpath as convex
import test_s21_project_split_convex_recipe_pair_plan as pair
import test_s21_saved_rough_ball_relief as rough
import test_s19_relief_ball_finishing as ball
import test_s30_chinese_drawing_rectangle_profile as chinese

_PREVIEW = "preview_rectangle_contour_toolpath"
_INSPECT, _CONFIRM, _READ, _REMOVE = (
    f"{verb}_project_rectangle_contour_plan" for verb in ("inspect", "confirm", "read", "remove")
)


class ProjectRectangleContourPlanTests(unittest.TestCase):
    Support = chinese.ChineseDrawingRectangleProfileTests
    setUp, tool, state, draw = Support.setUp, Support.tool, Support.state, Support.draw

    def request(self, receipt, origin=(0., 0.), mirror=False, **kw):
        fields = chinese.ChineseDrawingRectangleProfileTests.request(self, receipt, origin, mirror, **kw)
        return {key: fields[key] for key in ("edges", "spec", "setup", "intent")} | self.c.guard()

    def save(self, name):
        self.tool("save_project_as", {"path": name, **self.c.guard()})
        return self.workspace / name

    def identify(self, plan):
        return {"plan_id": plan["id"], "record_hash": plan["record_hash"], "name": plan["name"], **self.c.guard()}

    def approve(self, request, name="明确四原线轴向矩形"):
        trial = self.tool(_PREVIEW, request | {"limit": 100})
        args = request | {"name": name, "model_hash": trial["model_hash"], "confirmed": True}
        with patch.object(storage, "save_project", side_effect=AssertionError("confirm wrote a file")):
            response = self.tool(_CONFIRM, args)
        self.assertFalse(response["writes_files"])
        self.assertFalse(response["active_cam_operation"])
        return response["plan"], trial

    def reject(self, tool, args, code):
        before = self.state()
        failure = self.tool(tool, args, error=True)
        self.assertEqual(failure["code"], code, failure)
        self.assertTrue({"steps", "cut_sources", "review_hash", "plan"}.isdisjoint(failure))
        self.assertEqual(self.state(), before)

    def test_from_confirmed_chinese_drawing_reopen_and_recompute_near_and_mirrored_far(self):
        for i, origin in enumerate(((0., 0.), (-850001.125, 765071.25))):
            with self.subTest(origin=origin):
                self.c = Commands()
                receipt, _ = self.draw(origin, bool(i))
                args = self.request(receipt, origin, bool(i))
                before = self.c.document.drawing
                raw = self.tool(_PREVIEW, args)
                self.reject(_CONFIRM, args | {"name": "只读试算", "model_hash": raw["model_hash"], "confirmed": False},
                            "RECTANGLE_PLAN_CONFIRMATION_REQUIRED")
                plan, trial = self.approve(args)
                doc = self.c.document
                self.assertEqual(doc.drawing.entities, before.entities)
                self.assertEqual(doc.drawing.cam_operations, before.cam_operations)
                self.assertEqual(doc.selection, ())
                self.assertEqual(plan["recipe"]["edges"], args["edges"])
                self.assertEqual(set(plan["source_geometry"]), {row["entity_id"] for row in args["edges"]})
                self.assertTrue({row["id"] for row in receipt["entities"][-2:]}.isdisjoint(plan["source_geometry"]))
                self.assertEqual(list(self.workspace.iterdir()), [])
                archive = self.save(f"重开四原线 {i}.cad.json")
                persisted = json.loads(archive.read_bytes())
                self.assertEqual(persisted["schema_version"], 21)
                self.assertEqual(persisted["rectangle_contour_plan"], plan)
                self.assertFalse({"steps", "preview", "model_hash", "device", "program"} & plan.keys())
                olddoc = self.c.document
                self.tool("open_project", {"path": archive.name, **self.c.guard()})
                self.assertIsNot(self.c.document, olddoc)
                with patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("inspect recomputed")):
                    metadata = self.tool(_INSPECT, self.c.guard())
                self.assertEqual(metadata["plan"], plan)
                self.assertEqual(metadata["status"], "ready_to_recalculate")
                initial = self.tool(_READ, self.identify(plan) | {"limit": 5})
                self.assertEqual(initial["source_preview_scope"], "offline_rectangle_contour_toolpath")
                self.assertEqual(initial["scope"], rectangle_contour_plan.REVIEW_SCOPE)
                self.assertNotEqual(initial["current_model_hash"], trial["model_hash"])
                self.assertEqual(initial["winding"], "clockwise" if i else "counterclockwise")
                self.assertFalse(initial["machine_ready"] or initial["supports_export"] or initial["writes_files"])
                self.reject(_READ, self.identify(plan) | {"offset": 5, "review_hash": initial["current_model_hash"]},
                            "PREVIEW_MISMATCH")
                result = self.tool(_READ, self.identify(plan) | {"limit": 100, "review_hash": initial["review_hash"]})
                self.assertEqual(result["steps"], trial["steps"])
                self.assertEqual(result["cut_sources"], trial["cut_sources"])
                self.assertEqual([row["sweep_deg"] for row in result["steps"] if row["type"] == "arc"],
                                 [-90. if i else 90.]*12)
                self.assertEqual(len(result["steps"]), 30)
                archive.unlink()

    def test_no_overwrite_idempotent_only_matching_current_model_and_undoable_remove(self):
        receipt, _ = self.draw()
        args = self.request(receipt)
        plan, trial = self.approve(args)
        current = args | self.c.guard()
        candidate = self.tool(_PREVIEW, current)
        confirm = current | {"name": plan["name"], "model_hash": candidate["model_hash"], "confirmed": True}
        self.reject(_CONFIRM, confirm | {"model_hash": trial["model_hash"]}, "PREVIEW_MISMATCH")
        prior = self.state()
        self.assertFalse(self.tool(_CONFIRM, confirm)["changed"])
        self.assertEqual(prior, self.state())
        self.reject(_CONFIRM, confirm | {"name": "不允许覆盖"}, "PROJECT_RECTANGLE_PLAN_EXISTS")
        different = self.request(receipt, compensation="inside")
        other = self.tool(_PREVIEW, different)
        self.reject(_CONFIRM, different | {"name": plan["name"], "model_hash": other["model_hash"], "confirmed": True},
                    "PROJECT_RECTANGLE_PLAN_EXISTS")
        self.reject(_REMOVE, self.identify(plan) | {"confirmed": False}, "RECTANGLE_PLAN_CONFIRMATION_REQUIRED")
        self.reject(_REMOVE, self.identify(plan) | {"confirmed": True, "record_hash": "0"*64},
                    "PROJECT_RECTANGLE_PLAN_MISMATCH")
        self.assertTrue(self.tool(_REMOVE, self.identify(plan) | {"confirmed": True})["changed"])
        self.assertEqual(self.tool(_INSPECT, self.c.guard())["status"], "empty")
        self.c.undo(**self.c.guard())
        self.assertEqual(self.tool(_INSPECT, self.c.guard())["plan"], plan)
        self.c.redo(**self.c.guard())
        self.assertEqual(self.tool(_INSPECT, self.c.guard())["status"], "empty")

    def test_stale_geometry_roles_lock_hidden_and_late_precision_failure_never_get_a_page(self):
        receipt, _ = self.draw()
        plan, _ = self.approve(self.request(receipt))
        early = self.tool(_READ, self.identify(plan) | {"limit": 1})
        edge = plan["recipe"]["edges"][1]["entity_id"]
        for action, reason in (
                (lambda: self.c.move_entities([edge], (.125, 0.), **self.c.guard()), "CHANGED"),
                (lambda: self.c.set_contour_roles([{"entity_id": edge, "role": "outline"}], **self.c.guard()), "ROLE_CHANGED"),
                (lambda: self.c.update_layer("0", locked=True, **self.c.guard()), "LOCKED"),
                (lambda: self.c.update_layer("0", off=True, **self.c.guard()), "HIDDEN")):
            action()
            metadata = self.tool(_INSPECT, self.c.guard())
            self.assertEqual(metadata["status"], "stale")
            self.assertTrue(any(row["entity_id"] == edge and row["code"] == "RECTANGLE_PLAN_SOURCE_"+reason
                                for row in metadata["source_issues"]))
            with patch.object(rectangle_contour_toolpath, "preview", side_effect=AssertionError("stale preview ran")):
                self.reject(_READ, self.identify(plan) | {"limit": 1}, "STALE_PROJECT_RECTANGLE_PLAN_SOURCE")
            self.c.undo(**self.c.guard())
        self.reject(_READ, self.identify(plan) | {"offset": 1, "review_hash": early["review_hash"]}, "PREVIEW_MISMATCH")
        with patch.object(rectangle_contour_toolpath, "preview",
                          side_effect=WorkbenchError("RECTANGLE_PROFILE_PRECISION", "synthetic late offset precision")):
            self.reject(_READ, self.identify(plan) | {"limit": 1}, "RECTANGLE_PROFILE_PRECISION")

    def test_archive_reopens_stale_declaration_and_rejects_damaged_metadata(self):
        receipt, _ = self.draw()
        plan, _ = self.approve(self.request(receipt))
        archived = self.save("矩形合法.cad.json")
        raw = json.loads(archived.read_bytes())
        for i, mutation in enumerate(("stale_hash", "cached_steps", "understated_version", "missing_slot")):
            damaged = deepcopy(raw)
            if mutation == "stale_hash":
                damaged["rectangle_contour_plan"]["recipe"]["edges"][0]["reverse"] = True
            elif mutation == "cached_steps":
                damaged["rectangle_contour_plan"]["steps"] = []
            elif mutation == "understated_version":
                damaged["schema_version"] = 20
            else:
                del damaged["rectangle_contour_plan"]
            path = self.workspace / f"拒绝档 {i}.cad.json"
            path.write_text(json.dumps(damaged), encoding="utf-8")
            self.reject("open_project", {"path": path.name, **self.c.guard()}, "INVALID_FILE")
        edge = plan["recipe"]["edges"][0]["entity_id"]
        self.c.move_entities([edge], (1., 0.), **self.c.guard())
        stale = self.save("保留过期声明.cad.json")
        self.tool("open_project", {"path": stale.name, **self.c.guard()})
        self.assertEqual(self.tool(_INSPECT, self.c.guard())["plan"], plan)
        self.assertEqual(self.tool(_INSPECT, self.c.guard())["status"], "stale")

    def test_v18_v19_v20_and_v21_coexist_without_migrating_older_recipe_or_operation(self):
        legacy = rough.SavedRoughBallTests()
        self.addCleanup(legacy.doCleanups)
        legacy.setUp()
        configs, _ = legacy.declaration()
        selected = next(row for row in configs["operations"] if row["kind"] == pair._KIND)
        outline = convex.SplitConvexLineToolpathTests.request(
            legacy, selected["edges"], tuple(selected["recipe"]["frame"]["origin_drawing_xy_mm"]),
        )
        p = legacy.tool("preview_convex_line_contour_toolpath", outline | {"limit": 1})
        first = legacy.tool("confirm_project_convex_line_contour_plan", outline | {
            "name": "原 v18 方案", "confirmed": True, "model_hash": p["model_hash"],
        })["plan"]
        self.assertTrue(legacy.save("源 v18.cad.json").is_file())
        requests, _ = legacy.reopened.trial(legacy, configs)
        second = legacy.tool(pair._CONFIRM, requests)["plan"]
        v19 = legacy.save("源 v19.cad.json")
        grid, setup = ball.fixture()
        legacy.install(grid)
        op, _ = legacy.create(grid, setup, "原 v20 粗与精")
        v20 = legacy.save("源 v20.cad.json")
        for path, version in ((legacy.workspace / "源 v18.cad.json", 18), (v19, 19), (v20, 20)):
            self.assertEqual(json.loads(path.read_bytes())["schema_version"], version)
            storage.read_project(path)
        data = json.loads(v20.read_bytes())
        self.c = Commands()
        receipt, _ = self.draw()
        doc = self.c.document
        old = storage.read_project(v20)
        source = doc.drawing
        lay = {layer.name.casefold() for layer in old.layers}
        doc.edit(replace(old, layers=old.layers + tuple(layer for layer in source.layers if layer.name.casefold() not in lay),
                         entities=old.entities + source.entities))
        plan, _ = self.approve(self.request(receipt))
        v21 = self.save("共存 v21.cad.json")
        new = json.loads(v21.read_bytes())
        self.assertEqual(new["schema_version"], 21)
        self.assertEqual(new["convex_line_contour_plan"], first)
        self.assertEqual(new["split_convex_recipe_pair_plan"], second)
        self.assertEqual(new["cam_operations"], data["cam_operations"])
        self.tool("open_project", {"path": v21.name, **self.c.guard()})
        self.assertEqual(self.tool(_INSPECT, self.c.guard())["plan"], plan)
        self.assertEqual(self.tool("inspect_project_convex_line_contour_plan", self.c.guard())["plan"], first)
        self.assertEqual(self.tool(pair._INSPECT, self.c.guard())["plan"], second)
        self.assertEqual(self.tool(rough._READ, {"operation_id": op, "phase": "finish", "limit": 1, **self.c.guard()})["phase"],
                         "finish")
        self.tool(_REMOVE, self.identify(plan) | {"confirmed": True})
        restored = json.loads(self.save("移除矩形后仍 v20.cad.json").read_bytes())
        self.assertEqual(restored["schema_version"], 20)
        self.assertNotIn("rectangle_contour_plan", restored)
