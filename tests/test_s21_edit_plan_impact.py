"""Real S21 records, S22 samples and S29/S30 edits via registered tools and Qt."""

import unittest
from unittest.mock import patch

from engraving import cam
from engraving.commands import Commands
from test_s13_machining_setup import SPEC, attach_existing
import test_s17_split_convex_line_toolpath as convex
import test_s18_r12_mixed_island_pair as mixed_r12
import test_s21_project_capsule_contour_plan as capsule
import test_s21_project_recipe_pair_plan as basic
import test_s21_project_mixed_recipe_pair_plan as mixed
import test_s21_project_split_convex_recipe_pair_plan as split
import test_s22_project_rectangle_contour_plan_points as rectangle
import test_s29_edit_transaction as edits
import test_s30_chinese_edit_task as chinese
import test_s30_chinese_edit_desktop as desktop

_PLANS = "newly_stale_project_plans"


class SavedPlanImpactTests(unittest.TestCase):
    def case(self, kind):
        helper = kind()
        self.addCleanup(helper.doCleanups)
        helper.setUp()
        return helper

    @staticmethod
    def expected(plan, kind, *issues):
        return {"kind": kind, "name": plan["name"], "plan_id": plan["id"], "record_hash": plan["record_hash"],
                "status": "stale", "source_issue_count": len(issues), "source_issues": list(issues)}

    def test_reopened_rectangle_move_warning_then_s22_stale_undo_recalculate_and_redo(self):
        h = self.case(rectangle.RectangleContourPointTests)
        req, review, plan, receipt, *_ = h._project((-850001.125, 765071.25), mirror=True)
        req["points_work_xy_mm"] = [[-2., 2.], [-10., 11.]]
        samples = h.tool(rectangle._TOOL, req)
        self.assertEqual(samples["frame_count"], 4)
        self.assertEqual([p["status"] for p in samples["frames"][-1]["samples"]], ["lowered", "unreached"])
        edge = plan["recipe"]["edges"][0]["entity_id"]
        circle = receipt["entities"][-1]["id"]
        change = edits.move([edge], 2., 0.)
        prior = h.state()
        with patch.object(Commands, "_rectangle_contour_toolpath_snapshot", side_effect=AssertionError("computed path")):
            for steps in ([edits.move([circle], 2., 0.)], [change, edits.move([edge], -2., 0.)]):
                self.assertNotIn(_PLANS, h.tool("preview_edit_transaction", {"steps": steps, **h.c.guard()}))
            p = h.tool("preview_edit_transaction", {"steps": [change], **h.c.guard()})
            self.assertEqual(p["newly_stale_operations"], [])
            self.assertEqual(p[_PLANS], [self.expected(plan, "rectangle_contour", {
                "entity_id": edge, "edge_index": 0, "code": "RECTANGLE_PLAN_SOURCE_CHANGED"})])
            body = {k: v for k, v in p.items() if k not in {"preview_id", "plan_hash", "expires_in_seconds", "confirmation_required"}}
            self.assertEqual(cam.canonical_digest(body), p["plan_hash"])
            without = cam.canonical_digest({k: v for k, v in body.items() if k != _PLANS})
            args = edits.EditTransactionTests.confirm_args(p)
            self.assertEqual(h.tool("confirm_edit_transaction", args | {"plan_hash": without}, error=True)["code"],
                             "PREVIEW_MISMATCH")
            self.assertEqual(h.state(), prior)
            answer = h.tool("confirm_edit_transaction", args)
            self.assertEqual(answer[_PLANS], p[_PLANS])
            changed = h.tool(rectangle.archive._INSPECT, h.c.guard())
            self.assertEqual(changed["plan"], plan)
            self.assertEqual(changed["status"], "stale")
            self.assertEqual(changed["source_issues"], answer[_PLANS][0]["source_issues"])
            self.assertNotIn(_PLANS, h.tool("preview_edit_transaction", {"steps": [change], **h.c.guard()}))
        h._refuse(req | h.c.guard(), "STALE_PROJECT_RECTANGLE_PLAN_SOURCE")
        h.c.undo(**h.c.guard())
        h._refuse(req | h.c.guard(), "PREVIEW_MISMATCH")
        fresh = h.tool(rectangle.archive._READ, h.identify(plan))
        self.assertNotEqual(fresh["review_hash"], review["review_hash"])
        self.assertEqual(h.tool(rectangle._TOOL, req | h.c.guard() | {"review_hash": fresh["review_hash"]})["frames"],
                         samples["frames"])
        h.c.redo(**h.c.guard())
        h._refuse(req | h.c.guard(), "STALE_PROJECT_RECTANGLE_PLAN_SOURCE")
        self.assertEqual(h.state()[-1], prior[-1])

    @staticmethod
    def prepare(h, text):
        resolution = h.tool("resolve_chinese_edit_task", {"task": text, **h.c.guard()})
        return h.tool("preview_chinese_edit_task", {"task": text, "choices": [], **h.c.guard(),
                      "resolution_hash": resolution["resolution_hash"], "expected_selection_epoch": resolution["selection_epoch"]})

    def test_same_r12_edge_two_named_plans_role_change_chinese_readback_without_replay(self):
        h = self.case(split.ProjectSplitConvexRecipePairPlanTests)
        settings, _ = h.declaration(mirror=True)
        rim = next(row for row in settings["operations"] if row["kind"] == split._KIND)
        edges = rim["edges"]
        outline = convex.SplitConvexLineToolpathTests.request(h, edges, tuple(rim["recipe"]["frame"]["origin_drawing_xy_mm"]))
        trial = h.tool("preview_convex_line_contour_toolpath", outline)
        first = h.tool("confirm_project_convex_line_contour_plan", outline | {
            "name": "原线轮廓", "confirmed": True, "model_hash": trial["model_hash"]})["plan"]
        args, _ = h.trial(settings)
        second = h.tool(split._CONFIRM, args)["plan"]
        name = "双方案原图.cad.json"
        self.assertEqual(h.save(name)["schema_version"], 19)
        h.reopen(name)
        key = edges[-1]["entity_id"]
        expected = [
            self.expected(first, "convex_line_contour", {"entity_id": key, "edge_index": len(edges)-1,
                                                         "code": "CONVEX_LINE_PLAN_SOURCE_ROLE_CHANGED"}),
            self.expected(second, "split_convex_recipe_pair", {"entity_id": key,
                                                               "code": "PROJECT_RECIPE_SOURCE_ROLE_CHANGED"}),
        ]
        before = h.state()
        with patch.object(Commands, "_engraving_recipe_pair_snapshot", side_effect=AssertionError("replayed pair")):
            p = self.prepare(h, chinese.role(key, "忽略"))
            self.assertEqual(p["edit_preview"][_PLANS], expected)
            self.assertEqual(h.state(), before)
            out = h.tool("confirm_chinese_edit_task", chinese.confirmed(p))
            self.assertEqual(out["readback_status"], "current")
            self.assertEqual(out["newly_stale_operations"], [])
            self.assertEqual(out[_PLANS], expected)
            self.assertEqual(h.tool("read_chinese_edit_result", chinese.receipt(out)), out)
            self.assertEqual(h.tool(split._INSPECT, h.c.guard())["status"], "stale")
            self.assertEqual(h.state()[-1], before[-1])
        self.assertEqual(h.tool(split._READ, h.identity(second), error=True)["code"], "STALE_PROJECT_RECIPE_PLAN_SOURCE")
        h.c.undo(**h.c.guard())
        self.assertEqual(h.tool(split._INSPECT, h.c.guard())["status"], "ready_to_recalculate")
        self.assertEqual(h.tool("read_chinese_edit_result", chinese.receipt(out), error=True)["code"], "STALE_DOCUMENT")

    def test_real_operation_and_offline_plan_are_separate_no_double_count_for_two_edges(self):
        h = self.case(rectangle.RectangleContourPointTests)
        _, _, plan, *_ = h._project()
        a, b = [row["entity_id"] for row in plan["recipe"]["edges"][:2]]
        op = attach_existing(h.c, [a], SPEC | {"work_origin_mm": [0., 0.]})
        draft = self.prepare(h, chinese.moving(a) + "；" + chinese.role(b, "忽略"))
        edited = draft["edit_preview"]
        self.assertEqual([row["operation_id"] for row in edited["newly_stale_operations"]], [op])
        self.assertEqual(edited[_PLANS], [self.expected(plan, "rectangle_contour",
            {"entity_id": a, "edge_index": 0, "code": "RECTANGLE_PLAN_SOURCE_CHANGED"},
            {"entity_id": b, "edge_index": 1, "code": "RECTANGLE_PLAN_SOURCE_ROLE_CHANGED"})])
        out = h.c.confirm_chinese_edit_task(**chinese.confirmed(draft))
        self.assertEqual(out[_PLANS], edited[_PLANS])
        self.assertEqual(out["newly_stale_operations"][0]["operation_id"], op)
        self.assertTrue(out["newly_stale_operations"][0]["stale"])
        self.assertEqual(h.c.read_chinese_edit_result(**chinese.receipt(out)), out)

    def test_readback_inspects_actual_plan_and_withholds_evidence_on_mismatch(self):
        h = self.case(rectangle.RectangleContourPointTests)
        _, _, plan, *_ = h._project()
        edge = plan["recipe"]["edges"][1]["entity_id"]
        p = self.prepare(h, chinese.moving(edge))
        self.assertIn(_PLANS, p["edit_preview"])
        inspect = h.c.inspect_project_rectangle_contour_plan

        def mismatch(**kwargs):
            return inspect(**kwargs) | {"source_issues": [{"entity_id": edge, "code": "OTHER"}]}

        with patch.object(h.c, "inspect_project_rectangle_contour_plan", side_effect=mismatch) as actual:
            result = h.tool("confirm_chinese_edit_task", chinese.confirmed(p))
            actual.assert_called_once()
        self.assertEqual((result["status"], result["readback_status"]), ("applied", "unavailable"))
        self.assertEqual(result["readback_error"]["code"], "TASK_READBACK_MISMATCH")
        self.assertIsNone(result["result_id"])
        self.assertNotIn(_PLANS, result)
        self.assertNotIn("newly_stale_operations", result)

    def test_legacy_pair_variants_and_native_capsule_follow_their_own_inspectors(self):
        for kind in ("recipe_pair", "mixed_recipe_pair", "capsule_contour"):
            with self.subTest(kind=kind):
                if kind == "recipe_pair":
                    h = self.case(basic.S21ProjectRecipePairPlanTests)
                    raw, (_, _, key, _), _ = h.fixture()
                    request, _ = h.trial(raw)
                elif kind == "mixed_recipe_pair":
                    h = self.case(mixed.S21MixedRecipePairPlanTests)
                    raw, _, (key, _) = mixed_r12.fixture(h)
                    request, _ = h.prepare(raw)
                else:
                    h = self.case(capsule.S21ProjectCapsuleContourPlanTests)
                    edges, _, _ = h.fixture((16.375, -22.125), ((1, 0), (0, 1)), mirrored=False)
                    key = edges[0]["entity_id"]
                    request, _ = h.preview(edges, h.spec((13.25, -20.25), "outside"))
                plan = h.tool(f"confirm_project_{kind}_plan", request)["plan"]
                review = h.c.preview_edit_transaction([edits.move([key], .125, 0.)], **h.c.guard())
                code = "CAPSULE_PLAN_SOURCE_CHANGED" if kind == "capsule_contour" else "PROJECT_RECIPE_SOURCE_CHANGED"
                self.assertEqual(review[_PLANS], [self.expected(plan, kind, {"entity_id": key, "code": code})])
                h.c.confirm_edit_transaction(**edits.EditTransactionTests.confirm_args(review))
                live = h.tool(f"inspect_project_{kind}_plan", h.c.guard())
                self.assertEqual(live["source_issues"], review[_PLANS][0]["source_issues"])

    def test_qt_chinese_wizard_warns_before_confirm_and_after_independent_readback(self):
        h = self.case(rectangle.RectangleContourPointTests)
        _, _, plan, *_ = h._project()
        desktop.ChineseEditDesktopTests.setUpClass()
        ui = self.case(desktop.ChineseEditDesktopTests)
        ui.c.open_project(next(h.workspace.glob("*.cad.json")), **ui.c.guard())
        edge = plan["recipe"]["edges"][2]["entity_id"]
        _, panel = ui.open()
        preview = ui.load(panel, chinese.moving(edge))
        self.assertIn("1 项离线方案失效", panel.edit_review.summary.text())
        details = panel.edit_review.details.toPlainText()
        panel.confirm_button.click()
        self.assertTrue(panel.read_button.isEnabled())
        panel.read_button.click()
        self.assertEqual(panel.result[_PLANS], preview["edit_preview"][_PLANS])
        for label in (edge, plan["name"], plan["id"], "原件几何改变", "RECTANGLE_PLAN_SOURCE_CHANGED"):
            self.assertIn(label, details)
            self.assertIn(label, panel.result_text.toPlainText())
