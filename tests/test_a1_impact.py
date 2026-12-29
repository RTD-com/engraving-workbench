"""A-114 local acceptance: dependency evidence and explicit independent refresh."""

from dataclasses import replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QPushButton

from engraving import cam
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.edit_transaction_panel import _details
from test_a1_confirm import args as managed_args, approval, context as handoff_context, refuse, state
from test_s13_machining_setup import SPEC, attach_existing
import test_s17_r12_trace_toolpath as trace
import test_s17_split_convex_line_toolpath as convex
import test_s21_project_split_convex_recipe_pair_plan as split
import test_s21_saved_relief as relief
import test_s22_project_rectangle_contour_plan_points as rectangle


def line(c, x):
    return c.create_line((x, 10), (x+2, 12), **c.guard())["entity_id"]


def move(ids, x):
    return {"operation": "move_entities", "entity_ids": ids, "delta_mm": [x, 0]}


def preview(c, steps):
    return c.preview_edit_transaction(steps, **c.guard())


def current(c):
    return c.read_operation_impact(**c.guard(), expected_selection_epoch=c.document.selection_epoch)


class ImpactTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()

    def saved(self, count=1):
        ids = [line(self.c, -5 + 5*i) for i in range(count)]
        operations = [attach_existing(self.c, [key], SPEC, request_id=f"a114-{i}") for i,key in enumerate(ids)]
        return ids, operations

    def helper(self, kind):
        h = kind()
        self.addCleanup(h.doCleanups)
        h.setUp()
        return h

    def test_every_operation_in_order_with_real_dependencies_and_no_path_calculation(self):
        c = self.c
        ids, ops = self.saved(7)
        a,b,older,legacy,unrelated,unrelated_stale,restore = ids
        c.cam_set_enabled(ops[1], False, **c.guard())
        c.move_entities([older, unrelated_stale, restore], [.25, 0], **c.guard())
        c.document.edit(replace(c.document.drawing, cam_operations=tuple(
            replace(op, dependency_hash=None) if op.id == ops[3] else op
            for op in c.document.drawing.cam_operations)))
        before = state(c)
        transitions = ["newly_stale", "newly_stale", "already_stale", "unknown_dependency",
                       "unchanged", "already_stale", "restored_current"]
        with patch("engraving.cam.preview", side_effect=AssertionError("edit computed a path")):
            p = preview(c, [move([a,b,older,legacy], .25), move([restore], -.25)])
            rows = p["operation_impact"]["operations"]
            self.assertEqual([row["operation_id"] for row in rows], ops)
            self.assertEqual([row["transition"] for row in rows], transitions)
            self.assertEqual([row["relationship"] for row in rows],
                             ["related","related","related","related","unrelated","unrelated","related"])
            self.assertEqual([row["operation_id"] for row in p["related_operation_reviews"]],
                             [*ops[:4], ops[-1]])
            self.assertEqual([row["operation_id"] for row in p["newly_stale_operations"]], ops[:2])
            self.assertFalse(rows[1]["enabled"])
            self.assertEqual(rows[1]["next_action"], "enable_first")
            self.assertEqual(rows[3]["before"]["dependency_status"], "unknown")
            self.assertTrue(rows[3]["after"]["stale"])
            self.assertEqual(rows[4]["before"], rows[4]["after"])
            self.assertTrue(rows[5]["after"]["stale"])
            self.assertEqual(rows[-1]["after"]["dependency_status"], "current")
            self.assertFalse(rows[-1]["after"]["stale"])
            self.assertFalse(p["operation_impact"]["recalculation_performed"])
            self.assertFalse(p["operation_impact"]["machine_ready"])
            self.assertFalse(p["operation_impact"]["writes_files"])
            for text in ("本次新增过期", "原来已过期", "历史依赖未知", "与本次净编辑无关", "重新匹配，未重算"):
                self.assertIn(text, _details(p))
            body = {k:v for k,v in p.items() if k not in ("preview_id","plan_hash",
                                                        "confirmation_required","expires_in_seconds")}
            self.assertEqual(p["plan_hash"], cam.canonical_digest(body))
            self.assertEqual(state(c), before)
            answer = c.confirm_edit_transaction(**approval(p))
            self.assertEqual(set(answer), {"document_id","revision","selection_epoch","plan_hash",
                                          "changed","affected_entity_ids","newly_stale_operations"})
            self.assertIs(c.document.drawing.cam_operations, before[1].cam_operations)
            actual = current(c)
            self.assertEqual([row["stale"] for row in actual["operations"]], [True,True,True,True,False,True,False])
            self.assertEqual(actual["scope"], "current_operation_status")
            self.assertNotIn("transition", actual["operations"][0])
        c.undo(**c.guard())
        self.assertIs(c.document.drawing, before[1])

    def test_unrelated_and_net_zero_are_not_newly_stale_and_keep_history(self):
        c = self.c
        ids, ops = self.saved()
        a = ids[0]
        c.move_entities([a],[.25,0],**c.guard())
        c.undo(**c.guard())  # Real redo branch.
        before = state(c)
        p = preview(c, [move([a],.25),move([a],-.25)])
        self.assertFalse(p["changed"])
        self.assertEqual(p["newly_stale_operations"], [])
        self.assertNotIn("related_operation_reviews",p)
        row, = p["operation_impact"]["operations"]
        self.assertEqual((row["operation_id"],row["relationship"],row["transition"]),
                         (ops[0],"unrelated","unchanged"))
        c.confirm_edit_transaction(**approval(p))
        self.assertEqual(state(c), before)
        empty = Commands()
        self.assertNotIn("operation_impact",preview(empty,[move([line(empty,0)],0)]))

    def test_named_r12_and_rectangle_new_old_unrelated_and_restored(self):
        h = self.helper(trace.R12TraceToolpathTests)
        h.load(trace.FAR)
        h.assign([(n,"on_line") if n==2 else (n,role) for n,role in trace.ROLES])
        c = h.c
        named = c.confirm_project_r12_trace_plan(**h.request(name="A114 synthetic R12", confirmed=True,
                                                            model_hash=h.read()["model_hash"]))["plan"]
        a = named["r12_source"]["members"][0]["entity_id"]
        other = line(c, 0)
        before = state(c)
        with patch.object(Commands, "read_project_r12_trace_plan", side_effect=AssertionError("recomputed R12")):
            p = preview(c,[move([a],.125)])
            plan, = p["operation_impact"]["project_plans"]
            self.assertEqual((plan["kind"],plan["plan_id"],plan["record_hash"],plan["relationship"],plan["transition"]),
                             ("r12_trace",named["id"],named["record_hash"],"related","newly_stale"))
            self.assertEqual(plan["affected_entity_ids"],[a])
            self.assertEqual(plan["before"]["status"],"ready_to_recalculate")
            self.assertEqual(plan["after"]["source_issues"],p["newly_stale_project_plans"][0]["source_issues"])
            self.assertTrue(any(issue["entity_id"]==a and "ordinal" in issue for issue in plan["after"]["source_issues"]))
            self.assertEqual(p["newly_stale_operations"],[])
            self.assertEqual(state(c),before)
            c.confirm_edit_transaction(**approval(p))
            self.assertIs(c.document.drawing.r12_trace_plan,before[1].r12_trace_plan)
            p = preview(c,[move([other],.125)])
            plan, = p["operation_impact"]["project_plans"]
            self.assertEqual((plan["relationship"],plan["transition"]),("unrelated","already_stale"))
            self.assertNotIn("newly_stale_project_plans",p)
            p = preview(c,[move([a],-.125)])
            plan, = p["operation_impact"]["project_plans"]
            self.assertEqual(plan["transition"],"restored_current")
            self.assertEqual(plan["after"]["status"],"ready_to_recalculate")

        h = self.helper(rectangle.RectangleContourPointTests)
        _, _, named, receipt, *_ = h._project()
        c = h.c
        edge = named["recipe"]["edges"][0]["entity_id"]
        unrelated = receipt["entities"][-1]["id"]
        with patch.object(Commands, "_rectangle_contour_toolpath_snapshot", side_effect=AssertionError("computed rectangle")):
            p = preview(c,[move([unrelated],2)])
            plan, = p["operation_impact"]["project_plans"]
            self.assertEqual((plan["kind"],plan["relationship"],plan["transition"]),
                             ("rectangle_contour","unrelated","unchanged"))
            p = preview(c,[move([edge],2)])
            plan, = p["operation_impact"]["project_plans"]
            self.assertEqual((plan["plan_id"],plan["transition"],plan["after"]["source_issues"][0]["edge_index"]),
                             (named["id"],"newly_stale",0))

    def test_same_original_edge_affects_two_named_plans_but_no_active_operation(self):
        h = self.helper(split.ProjectSplitConvexRecipePairPlanTests)
        raw, _ = h.declaration(mirror=True)
        c = h.c
        rim = next(row for row in raw["operations"] if row["kind"] == split._KIND)
        edges = rim["edges"]
        outline = convex.SplitConvexLineToolpathTests.request(
            h, edges, tuple(rim["recipe"]["frame"]["origin_drawing_xy_mm"]))
        trial = h.tool("preview_convex_line_contour_toolpath", outline)
        first = h.tool("confirm_project_convex_line_contour_plan", outline | {
            "name": "synthetic outline", "confirmed": True, "model_hash": trial["model_hash"]})["plan"]
        args, _ = h.trial(raw)
        second = h.tool(split._CONFIRM, args)["plan"]
        key = edges[-1]["entity_id"]
        before = state(c)
        with patch.object(Commands, "_engraving_recipe_pair_snapshot",side_effect=AssertionError("computed pair")):
            p = preview(c,[{"operation":"set_contour_roles","assignments":[{"entity_id":key,"role":"ignore"}]}])
            plans = p["operation_impact"]["project_plans"]
            self.assertEqual([row["plan_id"] for row in plans],[first["id"],second["id"]])
            self.assertEqual([row["relationship"] for row in plans],["related","related"])
            self.assertEqual([row["transition"] for row in plans],["newly_stale","newly_stale"])
            self.assertEqual([row["affected_entity_ids"] for row in plans],[[key],[key]])
            self.assertEqual(p["operation_impact"]["operations"],[])
            self.assertEqual(p["newly_stale_operations"],[])
            self.assertEqual(state(c),before)
            c.confirm_edit_transaction(**approval(p))
            self.assertIs(c.document.drawing.convex_line_contour_plan,before[1].convex_line_contour_plan)
            self.assertIs(c.document.drawing.split_convex_recipe_pair_plan,before[1].split_convex_recipe_pair_plan)

    def test_relief_is_unrelated_even_if_previously_stale(self):
        h = self.helper(relief.S21SavedReliefTests)
        c = h.c
        a = line(c, -4)
        planar = attach_existing(c,[a],SPEC)
        first,_ = h.save_relief(h.a,relief.specification())
        second,_ = h.save_relief(h.b,relief.other_spec(),"second-relief")
        h.update_grids(h.a,relief.bumped(h.b))
        before = state(c)
        with patch("engraving.cam.preview",side_effect=AssertionError("planar path")), \
             patch.object(Commands,"cam_read_relief_process",side_effect=AssertionError("relief path")):
            p = preview(c,[move([a],.25)])
            rows = p["operation_impact"]["operations"]
            self.assertEqual([row["operation_id"] for row in rows],[planar,first,second])
            self.assertEqual([row["relationship"] for row in rows],["related","unrelated","unrelated"])
            self.assertEqual([row["transition"] for row in rows],["newly_stale","unchanged","already_stale"])
            self.assertTrue(rows[-1]["before"]["stale"])
            self.assertEqual(rows[-1]["before"],rows[-1]["after"])
            self.assertEqual(rows[-1]["next_action"],"inspect_typed_relief")
            c.confirm_edit_transaction(**approval(p))
            self.assertIs(c.document.drawing.height_grids,before[1].height_grids)
            self.assertIs(c.document.drawing.cam_operations,before[1].cam_operations)

    def test_managed_ticket_contains_same_frozen_impact_and_requires_local_confirmation(self):
        c = self.c
        ids,ops = self.saved(2)
        c.select_entities([ids[0]])
        before = state(c)
        with patch("engraving.cam.preview",side_effect=AssertionError("managed preview calculated path")):
            arguments = managed_args(c,self.workspace,[move([ids[0]],2)])
            p = c.call_local("preview_edit_transaction",arguments,self.workspace)
            ticket = c._read_managed_edit_handoff(self.workspace,handoff_context(c,self.workspace))
            frozen = json.loads(ticket.report_json)
            self.assertEqual(frozen["operation_impact"],p["operation_impact"])
            p["operation_impact"]["operations"][0]["transition"] = "unchanged"
            self.assertEqual(json.loads(ticket.report_json)["operation_impact"]["operations"][0]["transition"],"newly_stale")
            refuse(self,"LOCAL_CONFIRMATION_REQUIRED",lambda:c.confirm_edit_transaction(**approval(p)))
            self.assertEqual(state(c),before)
            self.assertIs(c._edit_transaction_ticket,ticket)
            result = c._confirm_managed_edit_handoff(ticket,self.workspace)
            self.assertNotIn("operation_impact",result)
            self.assertEqual([r["operation_id"] for r in result["newly_stale_operations"]],[ops[0]])
            self.assertEqual([r["stale"] for r in current(c)["operations"]],[True,False])
        self.assertIsNone(c._edit_transaction_ticket)

    def test_late_geometry_edit_and_reopen_during_independent_recalculation_refuse(self):
        c = self.c
        ids,ops = self.saved()
        a,op = ids[0],ops[0]
        c.move_entities([a],[.25,0],**c.guard())
        stored = c.document.drawing.cam_operations
        original = cam.preview

        def late_edit(*values):
            result = original(*values)
            c.move_entities([a],[.25,0],**c.guard())
            return result

        with patch("engraving.cam.preview",side_effect=late_edit):
            refuse(self,"STALE_DOCUMENT",lambda:c.cam_refresh_preview(op,**c.guard()))
        self.assertIs(c.document.drawing.cam_operations,stored)
        result = c.cam_refresh_preview(op,**c.guard())
        old = c.document

        def late_reopen(*values):
            actual = original(*values)
            c.new_blank_project(**c.guard(),discard_unsaved=True)
            return actual

        with patch("engraving.cam.preview",side_effect=late_reopen):
            refuse(self,"STALE_DOCUMENT",lambda:c.cam_refresh_commit(op,**c.guard(),
                                                                      refresh_hash=result["refresh_hash"]))
        self.assertIsNot(c.document,old)
        self.assertEqual(c.document.drawing.cam_operations,())
        self.assertIs(old.drawing.cam_operations,stored)

    def test_current_read_is_atomic_and_not_an_extra_remote_tool(self):
        c = self.c
        ids,ops = self.saved(2)
        c.select_entities([ids[0]])
        original = c.cam_list

        def late(*args,**kwargs):
            rows = original(*args,**kwargs)
            c.select_entities([ids[1]])
            c.select_entities([ids[0]])
            return rows

        with patch.object(c,"cam_list",side_effect=late):
            refuse(self,"STALE_SELECTION",lambda:current(c))
        self.assertNotIn("read_operation_impact",PUBLIC_TOOLS)
        refuse(self,"UNKNOWN_TOOL",lambda:c.call_local("read_operation_impact",{},self.workspace))


class ImpactDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.w = WorkbenchWindow(self.workspace)
        self.w.show()
        self.app.processEvents()
        self.c = self.w.commands
        self.addCleanup(self.dispose)

    def dispose(self):
        if self.w._operation_impact_review is not None:
            self.w._operation_impact_review.close()
        self.w.hide()
        self.w.deleteLater()
        self.app.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def opened(self):
        action = next(a for a in self.w.actions() if a.property("catalogEntryId")=="view.operation_impact")
        action.trigger()
        self.app.processEvents()
        return self.w._operation_impact_review

    def test_exact_independent_entry_only_calculates_and_writes_on_separate_clicks(self):
        c,w = self.c,self.w
        a,b,d = (line(c,x) for x in (-5,5,15))
        ops = [attach_existing(c,[k],SPEC,request_id=f"ui-{i}") for i,k in enumerate((a,b,d))]
        c.move_entities([a,b],[.25,0],**c.guard())
        c.cam_set_enabled(ops[1],False,**c.guard())
        before = state(c)
        with patch("engraving.cam.preview",side_effect=AssertionError("opening calculated a path")):
            panel = self.opened()
            self.assertEqual(panel.snapshot,current(c))
            self.assertIsNone(w._cam_dock)
            self.assertFalse(panel.rows.cellWidget(1,0).isEnabled())
            self.assertFalse(panel.rows.cellWidget(2,0).isEnabled())
            button = panel.rows.cellWidget(0,0)
            self.assertEqual(button.property("operation_id"),ops[0])
            button.click()
            self.assertEqual(state(c),before)
            self.assertFalse(panel.isVisible())
            self.assertIsNotNone(w._cam_dock)
            calculate = w._cam_dock.findChild(QPushButton,"savedCamRecalculate")
            confirm = w._cam_dock.findChild(QPushButton,"savedCamConfirmRefresh")
            self.assertIsNotNone(calculate)
            self.assertFalse(confirm.isEnabled())
        calculate.click()
        self.assertTrue(confirm.isEnabled())
        self.assertEqual(state(c),before)
        confirm.click()
        after = current(c)["operations"]
        self.assertEqual([row["stale"] for row in after],[False,True,False])
        self.assertFalse(after[1]["enabled"])
        self.assertIs(c.document.drawing.cam_operations[1],before[1].cam_operations[1])
        self.assertIs(c.document.drawing.cam_operations[2],before[1].cam_operations[2])
        c.undo(**c.guard())
        self.assertIs(c.document.drawing,before[1])

    def test_passive_review_does_not_consume_managed_ticket_or_revive_old_target(self):
        c,w = self.c,self.w
        a,b = (line(c,x) for x in (-5,5))
        op = attach_existing(c,[a],SPEC)
        c.move_entities([a],[.25,0],**c.guard())
        c.select_entities([a])
        p = c.call_local("preview_edit_transaction",managed_args(c,self.workspace,[move([a],2)]),self.workspace)
        ticket = c._edit_transaction_ticket
        serial = w._command_serial
        with patch("engraving.cam.preview",side_effect=AssertionError("read calculated")):
            panel = self.opened()
            self.assertIs(c._edit_transaction_ticket,ticket)
            self.assertEqual(w._command_serial,serial)
            self.assertEqual(json.loads(ticket.report_json)["plan_hash"],p["plan_hash"])
            generation = panel.generation
            c.select_entities([b])
            c.select_entities([a])
            self.assertIsNone(panel.snapshot)
            panel.refresh()
            panel.open_recalculate(op,generation)
            self.assertIsNone(w._cam_dock)
            self.assertEqual(w.command_catalog()["desktop"]["view.operation_impact"]["effect"],"read")
            panel.hide()
            self.assertIsNone(panel.snapshot)


if __name__ == "__main__":
    unittest.main()
