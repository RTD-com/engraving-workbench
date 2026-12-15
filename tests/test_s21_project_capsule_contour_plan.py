"""Reopen named four-source declarations and independently recalculate real S17 actions."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, capsule_contour_plan, storage
from engraving.commands import Commands
from test_engraving_intent import mark
import test_s14_ordered_offline_job as combined
import test_s17_split_capsule_toolpath as capsule
import test_s18_r12_l_recipe_pair as registered
import test_s21_project_recipe_pair_plan as pair


_INSPECT, _CONFIRM, _READ, _REMOVE = [
    verb + "_project_capsule_contour_plan" for verb in ("inspect", "confirm", "read", "remove")
]
_PREVIEW = "preview_capsule_contour_toolpath"
_NAME = "长圆 四个原件"


class S21ProjectCapsuleContourPlanTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    state = capsule.SplitCapsuleToolpathTests.state
    fixture = capsule.SplitCapsuleToolpathTests.fixture
    spec = capsule.SplitCapsuleToolpathTests.spec
    request = capsule.SplitCapsuleToolpathTests.request
    turns = capsule.SplitCapsuleToolpathTests.turns
    planar = combined.S14OrderedOfflineJobTests.planar

    def preview(self, edges, spec, *, name=_NAME, intent="profile", **settings):
        request = self.request(edges, spec, intent)
        if intent == "through_cut":
            request["setup"]["stock"]["thickness_mm"] = spec["depth_mm"]
        report = self.tool(_PREVIEW, request | {"limit": 100})
        return request | {"name": name, "confirmed": True, "model_hash": report["model_hash"]} | settings, report

    def inspect(self):
        report = self.tool(_INSPECT, self.c.guard())
        self.assertEqual(report, self.c.inspect_project_capsule_contour_plan(**self.c.guard()))
        return report

    def identity(self, plan):
        return dict(plan_id=plan["id"], name=plan["name"], record_hash=plan["record_hash"], **self.c.guard())

    def refuse(self, name, request, expected):
        before = self.state()
        error = self.tool(name, request, error=True)
        self.assertEqual(error["code"], expected, error)
        self.assertEqual(self.state(), before)

    def save(self, filename):
        self.tool("save_project_as", {"path": filename, **self.c.guard()})
        return json.loads((self.workspace / filename).read_bytes())

    def open(self, filename):
        return self.tool("open_project", {"path": filename, **self.c.guard()})

    def compare(self, plan, *, old_revision, old_model, order, sign, placed, centers):
        request = self.identity(plan)
        report = self.tool(_READ, request | {"limit": 5})
        self.assertEqual(report, self.c.read_project_capsule_contour_plan(**request, limit=5))
        self.assertEqual((report["scope"], report["record_hash"], report["status"]),
                         (capsule_contour_plan.REVIEW_SCOPE, plan["record_hash"], "recalculated"))
        self.assertEqual(report["source_preview_scope"], "offline_capsule_contour_toolpath")
        self.assertEqual(report["source_edges"], plan["recipe"]["edges"])
        self.assertTrue(report["toolpath_generated"])
        self.assertFalse(report["machine_ready"] or report["supports_export"] or report["active_cam_operation"]
                         or report["writes_files"] or report["toolpath_exportable"])
        self.assertNotIn("model_hash", report)
        actual_preview = self.tool(_PREVIEW, plan["recipe"] | self.c.guard() | {"limit": 100})
        self.assertNotEqual(report["document_id"], old_revision["document_id"])
        self.assertNotEqual(report["current_model_hash"], old_model)
        self.assertEqual(report["current_model_hash"], actual_preview["model_hash"])
        self.assertNotEqual(report["review_hash"], actual_preview["model_hash"])
        pages, labels, page = [], [], report
        while True:
            pages.extend(page["steps"])
            labels.extend(page["cut_sources"])
            if page["next_offset"] is None:
                break
            page = self.tool(_READ, request | {"offset": page["next_offset"], "limit": 5, "review_hash": report["review_hash"]})
        self.assertEqual(pages, actual_preview["steps"])
        self.assertEqual(labels, actual_preview["cut_sources"])
        self.turns(report, plan["recipe"]["spec"], placed, centers, order, sign, pages, labels)
        return report

    def test_two_actual_r12_near_mirror_roundtrip_matches_independent_analytic_and_mcp(self):
        for anchor, matrix, mirrored in (((16.375, -22.125), ((1, 0), (0, 1)), False),
                                         ((718_443.125, -514_712.875), ((-1, 0), (0, 1)), True)):
            with self.subTest(anchor=anchor):
                self.c = Commands()
                edges, placed, centers = self.fixture(anchor, matrix, mirrored=mirrored)
                ids = [edge["entity_id"] for edge in edges]
                self.c.select_entities([ids[-1]])
                self.c.set_contour_roles([mark(ids[1], "outline")], **self.c.guard())
                legacy = f"原工程 {int(mirrored)}.cad.json"
                base = self.save(legacy)
                self.assertEqual(base["schema_version"], 7)
                before_file = (self.workspace / legacy).read_bytes()
                origin = (anchor[0]-3.125, anchor[1]+1.875)
                req, actual = self.preview(edges, self.spec(origin, "inside" if mirrored else "outside"))
                with patch.object(storage, "save_project", side_effect=AssertionError("confirmation wrote files")):
                    self.assertEqual(self.inspect()["status"], "empty")
                    accepted = self.tool(_CONFIRM, req)
                self.assertEqual(accepted["status"], "ready_to_recalculate")
                self.assertTrue(accepted["changed"])
                self.assertFalse(accepted["toolpath_generated"])
                self.assertEqual(self.c.document.selection, (ids[-1],))
                self.assertEqual((self.workspace / legacy).read_bytes(), before_file)
                plan = accepted["plan"]
                self.assertEqual(plan["recipe"]["edges"], edges)
                self.assertEqual(plan["recipe"]["spec"], actual["parameters"])
                self.assertEqual(plan["recipe"]["setup"], req["setup"])
                self.assertEqual(plan["stored_roles"], {key: "outline" if key == ids[1] else None for key in ids})
                self.assertEqual(set(plan["source_geometry"]), set(ids))
                self.assertEqual(self.c.cam_list(self.c.guard()["document_id"])["operations"], [])
                for tool in ("inspect_toolpath_model", "inspect_eng_write_preflight"):
                    self.refuse(tool, {"operation_ids": [plan["id"]], **self.c.guard()}, "UNKNOWN_OPERATION")
                first = self.tool(_READ, self.identity(plan))
                for bad in (actual["model_hash"], first["current_model_hash"]):
                    self.refuse(_READ, self.identity(plan) | {"review_hash": bad, "offset": 1}, "PREVIEW_MISMATCH")
                old_request = self.identity(plan)
                path = f"已核长圆 {int(mirrored)}.cad.json"
                raw = self.save(path)
                self.assertEqual((raw["schema_version"], raw["capsule_contour_plan"]), (14, plan))
                self.assertEqual(raw["cam_operations"], [])
                encoded = json.dumps(raw["capsule_contour_plan"])
                for key in ("steps", "cut_sources", "preview", "model_hash", "review_hash", "document_id",
                            "revision", "feed_mm_min", "spindle_rpm", "operation_id", "supports_export"):
                    self.assertNotIn(f'"{key}"', encoded)
                self.open(path)
                self.refuse(_READ, old_request, "STALE_DOCUMENT")
                self.refuse(_READ, self.identity(plan) | {"review_hash": first["review_hash"]}, "PREVIEW_MISMATCH")
                self.refuse(_READ, self.identity(plan) | {"offset": 1}, "PREVIEW_MISMATCH")
                self.refuse(_READ, self.identity(plan) | {"name": "同 ID 不同名"}, "STALE_PROJECT_CAPSULE_PLAN")
                before = self.state()
                with (patch.object(storage, "save_project", side_effect=AssertionError("recalculation saved")),
                      patch.object(storage, "read_dxf", side_effect=AssertionError("recalculation reopened DXF"))):
                    self.compare(plan, old_revision=old_request, old_model=first["current_model_hash"],
                                 order=[(0,False),(1,False),(2,False),(3,False)], sign=-1 if mirrored else 1,
                                 placed=placed, centers=centers)
                self.assertEqual(before, self.state())

    def test_compare_and_set_confirmation_noop_replace_remove_undo_and_late_revision(self):
        c = self.c
        edges, _, _ = self.fixture((0.,0.), ((1,0),(0,1)), mirrored=False)
        spec = self.spec((0.,0.))
        req, _ = self.preview(edges, spec)
        self.refuse(_CONFIRM, req | {"confirmed": False}, "CAPSULE_PLAN_CONFIRMATION_REQUIRED")
        self.refuse(_CONFIRM, req | {"model_hash": "0"*64}, "PREVIEW_MISMATCH")
        self.refuse(_CONFIRM, req | {"name": "非法/路径"}, "INVALID_ARGUMENT")
        with self.assertRaises(ToolError):
            self.tool(_CONFIRM, req | {"spec": req["spec"] | {"feed_mm_min": 180.}})
        with self.assertRaises(ToolError):
            self.tool(_CONFIRM, req | {"confirmed": "true"})
        actual = c._capsule_contour_toolpath_snapshot

        def late(*args, **kwargs):
            result = actual(*args, **kwargs)
            c.create_circle((7, -3), .75, **c.guard())
            return result

        with patch.object(c, "_capsule_contour_toolpath_snapshot", side_effect=late):
            error = self.tool(_CONFIRM, req, error=True)
            self.assertEqual(error["code"], "STALE_DOCUMENT")
        self.assertEqual(self.inspect()["status"], "empty")
        req, _ = self.preview(edges, spec)
        plan = self.tool(_CONFIRM, req)["plan"]
        self.refuse(_CONFIRM, req, "STALE_DOCUMENT")
        req, _ = self.preview(edges, spec)
        self.refuse(_CONFIRM, req, "PROJECT_CAPSULE_PLAN_EXISTS")
        self.refuse(_CONFIRM, req | {"expected_plan_id": plan["id"]}, "INVALID_ARGUMENT")
        self.refuse(_CONFIRM, req | {"expected_plan_id": plan["id"], "expected_record_hash": "0"*64},
                    "STALE_PROJECT_CAPSULE_PLAN")
        same = req | {"expected_plan_id": plan["id"], "expected_record_hash": plan["record_hash"]}
        before = self.state()
        self.assertIs(self.tool(_CONFIRM, same)["changed"], False)
        self.assertEqual(before, self.state())
        into = self.identity(plan)
        old = self.tool(_READ, into)
        # Same ring, explicit different start and original source order.
        recalc, _ = self.preview(edges[1:] + edges[:1], spec, name="明确换起点",
                                 expected_plan_id=plan["id"], expected_record_hash=plan["record_hash"])
        self.refuse(_CONFIRM, recalc | {"model_hash": req["model_hash"]}, "PREVIEW_MISMATCH")
        new = self.tool(_CONFIRM, recalc)["plan"]
        self.assertEqual(new["id"], plan["id"])
        self.assertNotEqual(new["record_hash"], plan["record_hash"])
        self.assertEqual(new["recipe"]["edges"], edges[1:] + edges[:1])
        self.refuse(_READ, into | self.c.guard(), "STALE_PROJECT_CAPSULE_PLAN")
        c.undo(**c.guard())
        self.assertEqual(self.inspect()["plan"], plan)
        self.refuse(_READ, self.identity(plan) | {"review_hash": old["review_hash"]}, "PREVIEW_MISMATCH")
        c.redo(**c.guard())
        self.assertEqual(self.inspect()["plan"], new)
        self.refuse(_REMOVE, self.identity(new) | {"confirmed": False}, "CAPSULE_PLAN_CONFIRMATION_REQUIRED")
        self.assertEqual(self.tool(_REMOVE, self.identity(new) | {"confirmed": True})["status"], "empty")
        c.undo(**c.guard())
        self.assertEqual(self.inspect()["plan"], new)

    def test_only_actual_linked_geometry_visibility_and_role_age_and_stale_roundtrip(self):
        c = self.c
        edges, _, _ = self.fixture((0.,0.), ((1,0),(0,1)), mirrored=False)
        linked = edges[1]["entity_id"]
        spare = c.create_circle((-6,13), .75, **c.guard())["entity_id"]
        req, _ = self.preview(edges, self.spec((0.,0.)))
        plan = self.tool(_CONFIRM, req)["plan"]
        previous = self.tool(_READ, self.identity(plan))
        c.move_entities([spare], [.25, -.125], **c.guard())
        c.set_contour_roles([mark(spare, "ignore")], **c.guard())
        c.set_entity_style([linked], color=5, **c.guard())
        c.update_layer("Original right half", new_name="改显示名称", color=6, **c.guard())
        self.assertEqual(self.inspect()["status"], "ready_to_recalculate")
        self.refuse(_READ, self.identity(plan) | {"review_hash": previous["review_hash"]}, "PREVIEW_MISMATCH")
        for code, action in (
            ("CAPSULE_PLAN_SOURCE_LOCKED", lambda: c.update_layer("改显示名称", locked=True, **c.guard())),
            ("CAPSULE_PLAN_SOURCE_HIDDEN", lambda: c.update_layer("改显示名称", off=True, **c.guard())),
            ("CAPSULE_PLAN_SOURCE_ROLE_CHANGED", lambda: c.set_contour_roles([mark(linked, "outline")], **c.guard())),
            ("CAPSULE_PLAN_SOURCE_CHANGED", lambda: c.move_entities([linked], [.125, .25], **c.guard())),
            ("CAPSULE_PLAN_SOURCE_MISSING", lambda: c.document.edit(replace(c.document.drawing,
                entities=tuple(entity for entity in c.document.drawing.entities if entity.id != linked)))),
        ):
            action()
            with patch.object(c, "_capsule_contour_toolpath_snapshot", side_effect=AssertionError("stale source calculated")):
                stale = self.inspect()
                self.assertEqual(stale["status"], "stale")
                self.assertEqual(stale["source_issues"], [{"code": code, "entity_id": linked}])
                self.refuse(_READ, self.identity(plan) | {"limit": 1}, "STALE_PROJECT_CAPSULE_PLAN_SOURCE")
            c.undo(**c.guard())
            self.assertEqual(self.inspect()["status"], "ready_to_recalculate")
        c.update_layer("改显示名称", frozen=True, **c.guard())
        self.save("过期 长圆.cad.json")
        self.open("过期 长圆.cad.json")
        self.assertEqual(self.inspect()["source_issues"][0]["code"], "CAPSULE_PLAN_SOURCE_HIDDEN")
        self.refuse(_READ, self.identity(plan), "STALE_PROJECT_CAPSULE_PLAN_SOURCE")
        self.assertEqual(self.tool(_REMOVE, self.identity(plan) | {"confirmed": True})["status"], "empty")

    def test_v13_pair_and_v11_draft_coexist_and_v14_bad_records_never_partially_open(self):
        c = self.c
        declaration, _, _ = pair.S21ProjectRecipePairPlanTests.fixture(self)
        handoff = self.tool("prepare_engraving_recipe_pair", declaration | c.guard())["handoff"]
        preset = self.tool("capture_engraving_recipe_pair_preset", {"handoff": handoff, **c.guard()})["preset"]
        self.tool("store_project_recipe_pair_draft", {"name": "原草稿", "handoff": handoff,
                                                     "preset_hash": preset["preset_hash"], **c.guard()})
        handoff = self.tool("prepare_engraving_recipe_pair", declaration | c.guard())["handoff"]
        trial = self.tool("preview_engraving_recipe_pair", handoff | {"limit": 1})
        pair_plan = self.tool("confirm_project_recipe_pair_plan",
                              dict(name="原双道", handoff=handoff, batch_hash=trial["batch_hash"], confirmed=True, **c.guard()))["plan"]
        ordinary, _ = self.planar((150., 125.))
        legacy = self.save("旧 v13.cad.json")
        self.assertEqual((legacy["schema_version"], legacy["recipe_pair_plan"]), (13, pair_plan))
        self.open("旧 v13.cad.json")
        self.assertEqual(self.inspect()["status"], "empty")
        self.assertEqual(c.cam_list(c.guard()["document_id"])["operations"][0]["operation_id"], ordinary)

        def make(name, *args):
            return getattr(c, name)(*args, **c.guard())["entity_id"]
        x, y = 241.125, 251.25
        ids = [make("create_line",(x+8,y),(x+42,y)), make("create_arc",(x+42,y),(x+50,y+8),(x+42,y+16)),
               make("create_line",(x+42,y+16),(x+8,y+16)), make("create_arc",(x+8,y+16),(x,y+8),(x+8,y))]
        req, _ = self.preview([dict(entity_id=key, reverse=False) for key in ids], self.spec((x,y)))
        plan = self.tool(_CONFIRM, req)["plan"]
        data = self.save("同时归档.cad.json")
        self.assertEqual((data["schema_version"], data["capsule_contour_plan"]), (14, plan))
        for key in ("recipe_pair_plan", "recipe_pair_draft", "cam_operations"):
            self.assertEqual(data[key], legacy[key])
        self.open("同时归档.cad.json")
        self.assertEqual(self.inspect()["plan"], plan)
        self.assertEqual(self.tool("inspect_project_recipe_pair_plan", c.guard())["plan"], pair_plan)
        self.assertTrue(self.tool("inspect_toolpath_model", {"operation_ids": [ordinary], **c.guard()})["operations"])
        self.assertTrue(self.tool(_READ, self.identity(plan))["steps"])

        def rewrite_digest(record):
            body = {k: v for k, v in record.items() if k != "record_hash"}
            record["record_hash"] = cam.canonical_digest({"scope": capsule_contour_plan.SCOPE, "schema_version": 1, **body})

        def restricted(record, field, value):
            record[field] = value
            rewrite_digest(record)

        def undeclared_feed(record):
            record["recipe"]["spec"]["feed_mm_min"] = 10.
            rewrite_digest(record)

        mutations = (
            lambda wrong: wrong.update(schema_version=13),
            lambda wrong: wrong.pop("capsule_contour_plan"),
            lambda wrong: wrong["capsule_contour_plan"].update(name="旧摘要不能认证新名"),
            lambda wrong: restricted(wrong["capsule_contour_plan"], "steps", []),
            lambda wrong: undeclared_feed(wrong["capsule_contour_plan"]),
            lambda wrong: restricted(wrong["capsule_contour_plan"], "stored_roles", {}),
        )
        for i, mutate in enumerate(mutations):
            bad = deepcopy(data)
            mutate(bad)
            path = self.workspace / f"坏项目 {i}.cad.json"
            path.write_text(json.dumps(bad), encoding="utf-8")
            self.refuse("open_project", {"path": path.name, **c.guard()}, "INVALID_FILE")
        self.tool(_REMOVE, self.identity(plan) | {"confirmed": True})
        self.assertEqual(self.save("移除后仍是 v13.cad.json")["schema_version"], 13)

        antique = self.workspace / "旧 v1.cad.json"
        antique.write_text(json.dumps({"schema_version": 1, "units": "mm",
                                       "layers": [{"name": "0", "color": 7}], "entities": []}), encoding="utf-8")
        self.open(antique.name)
        self.assertEqual(self.inspect()["status"], "empty")
