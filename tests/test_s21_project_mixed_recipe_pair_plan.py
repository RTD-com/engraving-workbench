"""Strictly private-to-project S21 mixed plan: author from R12, never save paths."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, mixed_recipe_pair_plan as archive
from engraving.commands import Commands
from engraving.document import SavedMixedRecipePairPlan
from test_engraving_intent import mark
import test_s14_ordered_offline_job as ordered
import test_s18_r12_l_recipe_pair as registered
import test_s18_r12_mixed_island_pair as mixed
import test_s21_project_capsule_contour_plan as capsule

_INSPECT = "inspect_project_mixed_recipe_pair_plan"
_CONFIRM = "confirm_project_mixed_recipe_pair_plan"
_READ = "read_project_mixed_recipe_pair_plan"
_REMOVE = "remove_project_mixed_recipe_pair_plan"


class S21MixedRecipePairPlanTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    state = mixed.MixedIslandsPairTests.state
    planar = ordered.S14OrderedOfflineJobTests.planar
    preview = capsule.S21ProjectCapsuleContourPlanTests.preview
    request = capsule.S21ProjectCapsuleContourPlanTests.request
    spec = capsule.S21ProjectCapsuleContourPlanTests.spec

    def prepare(self, declaration, name="两道原图复核"):
        handoff = self.tool(mixed._PREPARE, declaration | self.c.guard())["handoff"]
        self.assertIsNotNone(handoff)
        report = self.tool(mixed._PAIR, handoff | {"limit": 3})
        return dict(name=name, handoff=handoff, batch_hash=report["batch_hash"], confirmed=True,
                    **self.c.guard()), report

    def identity(self, record):
        return dict(plan_id=record["id"], name=record["name"], record_hash=record["record_hash"], **self.c.guard())

    def refuse(self, tool, request, code):
        before = self.state()
        error = self.tool(tool, request, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertNotIn("page", error)
        self.assertEqual(self.state(), before)

    def save(self, name):
        self.tool("save_project_as", {"path":name, **self.c.guard()})
        return json.loads((self.workspace / name).read_bytes())

    @staticmethod
    def rect_declaration(raw):
        draft = deepcopy(raw)
        row = archive.mixed_operation(draft["operations"])
        rect = row.pop("island_ids")[0]
        row["kind"] = row["recipe"]["mode"] = "rectangular_island_pocket"
        row["island_id"] = rect
        draft["assignments"] = [item for item in draft["assignments"]
                                if item["role"] != "island" or item["entity_id"] == rect]
        return draft

    def test_true_r12_two_orders_save_as_reopen_and_recompute_from_declarations_only(self):
        for far in (False, True):
            with self.subTest(far=far):
                self.c = Commands()
                raw, _, (l_id, rect_id) = mixed.fixture(self, far=far)
                lane = int(not far)
                trace = raw["operations"][1-lane]["recipe"]["entity_ids"]
                self.c.set_contour_roles([mark(trace[0], "on_line"),
                                          mark(raw["operations"][lane]["pocket_id"], "region")], **self.c.guard())
                self.c.select_entities([l_id, trace[1]])
                request, first = self.prepare(raw)
                self.refuse(_CONFIRM, request | {"confirmed":False}, "PROJECT_RECIPE_PLAN_CONFIRMATION_REQUIRED")
                self.refuse(_CONFIRM, request | {"batch_hash":"0"*64}, "PREVIEW_MISMATCH")
                before = self.state()
                saved = self.tool(_CONFIRM, request)
                self.assertTrue(saved["changed"])
                self.assertEqual(self.c.document.selection, before[1])
                self.assertEqual(self.state()[-1], before[-1])
                record = saved["plan"]
                self.assertEqual(set(record), {"id","name","variant","assignments","operations",
                                               "source_geometry","stored_roles","islands","record_hash"})
                self.assertEqual(record["variant"], archive.VARIANT)
                self.assertEqual(record["stored_roles"][trace[0]], "on_line")
                self.assertEqual(record["islands"], [{"entity_id":key, "shape": "orthogonal_l" if key == l_id else "rectangle"}
                                                     for key in ([l_id,rect_id] if far else [rect_id,l_id])])
                self.assertFalse(any({"region_hash","recipe_hash","model_hash","steps"} & row.keys()
                                     for row in record["operations"]))
                self.assertFalse(self.c.cam_list(self.c.document.id)["operations"])
                self.assertIs(type(self.c.document.drawing.recipe_pair_plan), SavedMixedRecipePairPlan)
                ref = self.identity(record)
                initial = self.tool(_READ, ref | {"limit": 3})
                self.assertEqual(initial, self.c.read_project_mixed_recipe_pair_plan(**ref, limit=3))
                self.assertEqual(initial["page"]["steps"], first["page"]["steps"])
                self.assertNotEqual(initial["current_batch_hash"], first["batch_hash"])
                self.assertEqual(initial["scope"], archive.REVIEW_SCOPE)
                self.assertTrue(initial["toolpath_generated"])
                self.assertFalse(any(initial[key] for key in ("machine_ready", "active_cam_operation", "supports_export",
                                                              "writes_files", "inter_operation_motions_generated")))
                native = self.save(f"已核混合 {far}.cad.json")
                self.assertEqual((native["schema_version"], native["recipe_pair_plan"]), (15,record))
                archived = json.dumps(native["recipe_pair_plan"])
                for absent in ("witness", "steps", "batch_hash", "document_id", "feed_mm_min", "spindle_rpm"):
                    self.assertNotIn(absent, archived)
                self.tool("open_project", {"path":f"已核混合 {far}.cad.json", **self.c.guard()})
                self.assertEqual(self.tool(_INSPECT,self.c.guard())["plan"], record)
                ref = self.identity(record)
                self.refuse(_READ, ref | {"operation_index":1,"review_hash":initial["review_hash"]}, "PREVIEW_MISMATCH")
                new = self.tool(_READ, ref | {"limit":3})
                self.assertNotEqual(new["review_hash"], initial["review_hash"])
                self.assertEqual(new["page"]["steps"], initial["page"]["steps"])
                current_request, current = self.prepare(raw)
                self.assertEqual(new["current_batch_hash"], current_request["batch_hash"])
                self.assertEqual(new["operations"][lane]["mixed_island_pair_witnesses"]["layers"],
                                 current["operations"][lane]["mixed_island_pair_witnesses"]["layers"])
                trace_page = self.tool(_READ, ref | {"operation_index":1-lane, "review_hash":new["review_hash"], "limit":100})
                self.assertEqual({step["sweep_deg"] for step in trace_page["page"]["steps"] if step["type"] == "arc"},
                                 {-180.,53.})
                self.assertEqual(trace_page["same_declared_context"], {"stock":False, "tool":False, "frame":False})
                self.refuse(_CONFIRM, current_request, "PROJECT_RECIPE_PLAN_EXISTS")
                same = self.tool(_CONFIRM, current_request | {"expected_plan_id":record["id"],
                                                               "expected_record_hash":record["record_hash"]})
                self.assertFalse(same["changed"])
                replaced = self.tool(_CONFIRM, current_request | {"name":"新明确名称","expected_plan_id":record["id"],
                                                                  "expected_record_hash":record["record_hash"]})["plan"]
                self.assertEqual(replaced["id"], record["id"])
                self.assertNotEqual(replaced["record_hash"], record["record_hash"])
                self.refuse(_REMOVE, self.identity(record), "STALE_PROJECT_RECIPE_PLAN")
                self.tool(_REMOVE, self.identity(replaced))
                self.assertEqual(self.tool(_INSPECT, self.c.guard())["status"],"empty")
                self.tool("undo", self.c.guard())
                self.assertEqual(self.tool(_INSPECT, self.c.guard())["plan"], replaced)

    def test_route_isolation_role_lock_and_bad_tail_cannot_yield_earlier_trace(self):
        raw, _, (_, rect_id) = mixed.fixture(self)
        op_id, _ = self.planar((190., 140.))
        args, _ = self.prepare(raw)
        stored = self.tool(_CONFIRM,args)["plan"]
        ref = self.identity(stored)
        old = self.tool("inspect_project_recipe_pair_plan", self.c.guard())
        self.assertEqual((old["status"],old["plan"]), ("different_variant",None))
        for name in ("read_project_recipe_pair_plan","remove_project_recipe_pair_plan"):
            self.refuse(name, ref, "UNSUPPORTED_PROJECT_RECIPE_PLAN")
        self.refuse("inspect_ordered_offline_job", ref | {"planar_operation_id":op_id,
                    "source_order":["saved_planar","reviewed_pair"]}, "UNSUPPORTED_PROJECT_RECIPE_PLAN")
        self.refuse("inspect_toolpath_model", {"operation_ids":[stored["id"]], **self.c.guard()}, "UNKNOWN_OPERATION")
        handoff = self.tool(mixed._PREPARE, raw | self.c.guard())["handoff"]
        for tool, request in (
            ("capture_engraving_recipe_pair_preset", {"handoff":handoff, **self.c.guard()}),
            ("store_project_recipe_pair_draft", {"name":"不可草稿", "handoff":handoff,"preset_hash":"0"*64, **self.c.guard()}),
            ("inspect_engraving_recipe_pair_eng_requirements", handoff | {"batch_hash":"0"*64}),
        ):
            with self.assertRaises(ToolError):
                self.tool(tool, request)
        self.assertIsNone(self.c.document.drawing.recipe_pair_draft)

        current = self.c._engraving_recipe_pair_snapshot

        def late_tail(**kwargs):
            paths, report = current(**kwargs)
            last = paths[1]
            return (paths[0], replace(last, steps=last.steps[:-1])), report

        with patch.object(self.c,"_engraving_recipe_pair_snapshot",side_effect=late_tail):
            self.refuse(_READ,ref,"PREVIEW_MISMATCH")

        def falsified_witness(**kwargs):
            paths, report = current(**kwargs)
            report = deepcopy(report)
            lane = report["operations"][1]
            witness = lane["mixed_island_pair_witnesses"]
            witness["layers"].pop()
            lane["mixed_island_pair_witness_hash"] = cam.canonical_digest(witness)
            identity = {key:report[key] for key in ("scope","schema_version","document_id","revision","draft_hash")}
            report["batch_hash"] = self.c._engraving_recipe_pair_batch_digest(identity,report["operations"])
            return paths, report

        replace_request, _ = self.prepare(raw)
        with patch.object(self.c,"_engraving_recipe_pair_snapshot",side_effect=falsified_witness):
            self.refuse(_READ,ref,"PREVIEW_MISMATCH")
            self.refuse(_CONFIRM,replace_request | {"expected_plan_id":stored["id"],
                        "expected_record_hash":stored["record_hash"]},"PREVIEW_MISMATCH")
        prepare_current = self.c.prepare_engraving_recipe_pair

        def wrong_order(*args, **kwargs):
            rebound = prepare_current(*args, **kwargs)
            rebound["handoff"]["operations"].reverse()
            return rebound

        with (patch.object(self.c,"prepare_engraving_recipe_pair",side_effect=wrong_order),
              patch.object(self.c,"_engraving_recipe_pair_snapshot") as compute):
            self.refuse(_READ,ref,"PREVIEW_MISMATCH")
            compute.assert_not_called()
        reread = self.tool(_READ,ref)
        self.assertEqual(reread["page"]["operation_index"],0)
        role_id = raw["operations"][0]["recipe"]["entity_ids"][0]
        self.c.set_contour_roles([mark(role_id,"on_line")], **self.c.guard())
        status = self.tool(_INSPECT,self.c.guard())
        self.assertEqual(status["status"],"stale")
        self.assertIn({"code":"PROJECT_RECIPE_SOURCE_ROLE_CHANGED","entity_id":role_id},status["source_issues"])
        self.refuse(_READ,self.identity(stored),"STALE_PROJECT_RECIPE_PLAN_SOURCE")
        self.c.undo(**self.c.guard())
        self.c.update_layer("Rectangle",locked=True,**self.c.guard())
        self.assertIn({"code":"PROJECT_RECIPE_SOURCE_LOCKED","entity_id":rect_id},
                      self.tool(_INSPECT,self.c.guard())["source_issues"])
        self.refuse(_READ,self.identity(stored),"STALE_PROJECT_RECIPE_PLAN_SOURCE")

    def test_native_v15_with_unrelated_v11_draft_and_v14_capsule_rejects_tampered_archive(self):
        raw, _, (l_id, rect_id) = mixed.fixture(self)
        rectangular = self.rect_declaration(raw)
        h = self.tool(mixed._PREPARE, rectangular)["handoff"]
        preset = self.tool("capture_engraving_recipe_pair_preset", {"handoff":h, **self.c.guard()})["preset"]
        self.tool("store_project_recipe_pair_draft", {"name":"独立原草稿","handoff":h,
                                                      "preset_hash":preset["preset_hash"],**self.c.guard()})
        c = self.c

        def create(name,*args):
            return getattr(c,name)(*args,**c.guard())["entity_id"]

        x,y = 241.125,251.25
        ids = [create("create_line",(x+8,y),(x+42,y)),create("create_arc",(x+42,y),(x+50,y+8),(x+42,y+16)),
               create("create_line",(x+42,y+16),(x+8,y+16)),create("create_arc",(x+8,y+16),(x,y+8),(x+8,y))]
        cap_req, _ = self.preview([dict(entity_id=key,reverse=False) for key in ids],self.spec((x,y)))
        cap = self.tool(capsule._CONFIRM,cap_req)["plan"]
        v14 = self.save("旧长圆工程.cad.json")
        self.assertEqual((v14["schema_version"],v14["capsule_contour_plan"]),(14,cap))
        rect_req,_ = self.prepare(rectangular)
        old_plan = self.tool("confirm_project_recipe_pair_plan",rect_req)["plan"]
        mixed_req,_ = self.prepare(raw)
        self.refuse(_CONFIRM,mixed_req | {"expected_plan_id":old_plan["id"],
                    "expected_record_hash":old_plan["record_hash"]},"UNSUPPORTED_PROJECT_RECIPE_PLAN")
        self.tool("remove_project_recipe_pair_plan",self.identity(old_plan))
        raw_with_feed = deepcopy(raw)
        raw_with_feed["operations"][1]["recipe"]["feed_mm_min"] = 100.
        observed,_ = self.prepare(raw_with_feed)
        self.refuse(_CONFIRM,observed,"PROJECT_RECIPE_PLAN_MACHINE_PARAMETERS")
        args,_ = self.prepare(raw)
        record = self.tool(_CONFIRM,args)["plan"]
        native = self.save("混合与长圆共存.cad.json")
        self.assertEqual(native["schema_version"],15)
        self.assertEqual(native["recipe_pair_draft"],v14["recipe_pair_draft"])
        self.assertEqual(native["capsule_contour_plan"],cap)
        self.tool("open_project",{"path":"混合与长圆共存.cad.json",**c.guard()})
        self.assertEqual(self.tool(_INSPECT,c.guard())["plan"],record)
        self.assertEqual(self.tool(capsule._INSPECT,c.guard())["plan"],cap)

        def digest(row):
            row["record_hash"] = cam.canonical_digest({"scope":archive.SCOPE,"schema_version":1,
                **{key:value for key,value in row.items() if key != "record_hash"}})

        def tamper(native, mutation):
            trial = deepcopy(native)
            mutation(trial)
            if "recipe_pair_plan" in trial:
                digest(trial["recipe_pair_plan"])
            return trial

        for index, change in enumerate((
            lambda doc: doc.update(schema_version=14),
            lambda doc: doc.pop("recipe_pair_plan"),
            lambda doc: doc["recipe_pair_plan"].update(steps=[]),
            lambda doc: doc["recipe_pair_plan"]["islands"].reverse(),
            lambda doc: doc["recipe_pair_plan"]["operations"][1]["recipe"].update(spindle_rpm=None),
            lambda doc: doc["recipe_pair_plan"]["stored_roles"].pop(l_id),
        )):
            path = self.workspace / f"合成坏档 {index}.cad.json"
            path.write_text(json.dumps(tamper(native,change)),encoding="utf-8")
            self.refuse("open_project",{"path":path.name,**c.guard()},"INVALID_FILE")

        # A self-consistent digest isn't authority for falsifying original shape attribution.
        def flip_labels(doc):
            rows = doc["recipe_pair_plan"]["islands"]
            rows[0]["shape"], rows[1]["shape"] = rows[1]["shape"], rows[0]["shape"]

        path = self.workspace / "错误原岛归属.cad.json"
        path.write_text(json.dumps(tamper(native,flip_labels)),encoding="utf-8")
        self.tool("open_project",{"path":path.name,**c.guard()})
        status = self.tool(_INSPECT,c.guard())
        self.assertEqual(status["status"],"stale")
        self.assertEqual(status["source_issues"][0]["code"],"PROJECT_RECIPE_SOURCE_MIXED_SHAPE_CHANGED")
        self.refuse(_READ,self.identity(status["plan"]),"STALE_PROJECT_RECIPE_PLAN_SOURCE")
        self.tool(_REMOVE,self.identity(status["plan"]))
        self.assertEqual(self.save("还原到旧长圆格式.cad.json")["schema_version"],14)


if __name__ == "__main__":
    unittest.main()
