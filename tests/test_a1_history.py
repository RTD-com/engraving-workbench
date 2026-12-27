"""A-110 local acceptance: net effects, atomic history and related CAM evidence."""

from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTabWidget

from engraving.cam import canonical_digest
from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.edit_transaction import net_effects
from engraving.edit_transaction_panel import _details
from test_s10_r12_source_index import write_drawing
from test_s13_machining_setup import SPEC, attach_existing
from test_s29_edit_transaction import move, roles
import test_s17_r12_trace_toolpath as trace


def approval(plan):
    return {"preview_id": plan["preview_id"], "plan_hash": plan["plan_hash"],
            "document_id": plan["document_id"], "expected_revision": plan["revision"],
            "expected_selection_epoch": plan["selection_epoch"], "confirmed": True}


def state(c):
    d = c.document
    return (d, d.drawing, c.get_document(), d.selection, d.selection_epoch, tuple(d._history),
            d._index, d._saved, d.history_status)


def line(c, x, y=9, layer="0"):
    return c.create_line((x,y),(x+2,y+1),layer=layer,**c.guard())["entity_id"]


class TransactionHistoryTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory()))
        self.c = Commands()

    def preview(self, steps):
        return self.c.preview_edit_transaction(steps, **self.c.guard())

    def refuse(self, code, operation):
        before = state(self.c)
        with self.assertRaises(WorkbenchError) as issue:
            operation()
        self.assertEqual(issue.exception.code, code, str(issue.exception))
        self.assertEqual(state(self.c),before)
        return str(issue.exception)

    def test_three_steps_second_lock_failure_preserves_redo_and_retires_old_preview(self):
        c = self.c
        a = line(c,-5)
        c.create_layer("locked",**c.guard())
        b = line(c,4,layer="locked")
        c.update_layer("locked",locked=True,**c.guard())
        line(c,20)
        c.undo(**c.guard())
        c.select_entities([a])
        c.save_project_as(self.workspace/"unchanged.cad.json",**c.guard())
        old = self.preview([move([a],1,0)])
        data = (self.workspace/"unchanged.cad.json").read_bytes()
        before = state(c)
        message = self.refuse("LAYER_NOT_EDITABLE",
                              lambda:self.preview([move([a],1,0),move([b],2,0),roles((a,"outline"))]))
        self.assertIn("步骤 2",message)
        self.assertEqual(state(c),before)
        self.assertGreater(c.document.history_status["redo_steps"],0)
        self.assertEqual((self.workspace/"unchanged.cad.json").read_bytes(),data)
        self.refuse("EDIT_PREVIEW_UNAVAILABLE",lambda:c.confirm_edit_transaction(**approval(old)))

    def test_second_step_failure_on_confirmation_consumes_ticket_with_zero_live_edits(self):
        c=self.c
        a,b=line(c,-4),line(c,8)
        plan=self.preview([move([a],1,0),move([b],2,0),roles((a,"outline"))])
        original=Commands.move_entities
        def fail_second(shadow, entity_ids, delta_mm, **guard):
            if shadow is not c and entity_ids == [b]:
                raise WorkbenchError("INVALID_ARGUMENT","synthetic late second-step failure")
            return original(shadow,entity_ids,delta_mm,**guard)
        with patch.object(Commands,"move_entities",autospec=True,side_effect=fail_second):
            with patch.object(c.document,"edit",wraps=c.document.edit) as live:
                message=self.refuse("INVALID_ARGUMENT",lambda:c.confirm_edit_transaction(**approval(plan)))
                self.assertIn("步骤 2",message)
                live.assert_not_called()
        self.refuse("EDIT_PREVIEW_UNAVAILABLE",lambda:c.confirm_edit_transaction(**approval(plan)))

    def test_net_first_last_values_exact_cancellation_and_single_history_entry(self):
        c=self.c
        a,b,d=line(c,-6),line(c,2),line(c,15)
        c.select_entities([d,a])
        before=state(c)
        plan=self.preview([move([a],1,0),roles((b,"outline"),(d,None)),move([a],-1,0)])
        rows=net_effects(plan)
        self.assertEqual([r["entity_id"] for r in rows],[a,b,d])
        self.assertEqual([r["changed"] for r in rows],[False,True,False])
        self.assertEqual([r["intermediate_changed"] for r in rows],[True,True,False])
        self.assertEqual(rows[0]["before"],rows[0]["after"])
        self.assertIs(rows[0]["before"],plan["steps"][0]["effects"][0]["before"])
        self.assertIs(rows[0]["after"],plan["steps"][2]["effects"][0]["after"])
        self.assertEqual(rows[1]["after"]["role"],"outline")
        self.assertIn("中间变化最终抵消",_details(plan))
        self.assertIn("始终无变化",_details(plan))
        self.assertEqual(state(c),before)
        with patch.object(c.document,"edit",wraps=c.document.edit) as edit:
            outcome=c.confirm_edit_transaction(**approval(plan))
            edit.assert_called_once()
        self.assertEqual(outcome["affected_entity_ids"],[b])
        self.assertEqual(c.document.history_status["undo_steps"],before[-1]["undo_steps"]+1)
        self.assertEqual(c.document.selection,(d,a))
        edited=c.document.drawing
        c.undo(**c.guard())
        self.assertIs(c.document.drawing,before[1])
        c.redo(**c.guard())
        self.assertIs(c.document.drawing,edited)

    def test_net_noop_preserves_savepoint_and_existing_redo_branch(self):
        c=self.c
        a=line(c,-3)
        path=self.workspace/"saved.cad.json"
        c.save_project_as(path,**c.guard())
        c.move_entities([a],[2,0],**c.guard())
        c.undo(**c.guard())
        self.assertFalse(c.document.history_status["dirty"])
        self.assertEqual(c.document.history_status["redo_steps"],1)
        before=state(c)
        file_before=path.read_bytes()
        plan=self.preview([move([a],1,0),move([a],-1,0),roles((a,None))])
        self.assertFalse(plan["changed"])
        self.assertNotIn("related_operation_reviews",plan)
        self.assertFalse(c.confirm_edit_transaction(**approval(plan))["changed"])
        self.assertEqual(state(c),before)
        self.assertEqual(path.read_bytes(),file_before)
        c.redo(**c.guard())
        self.assertTrue(c.document.history_status["dirty"])

    def test_scope_rejects_stage_removal_of_real_r12_source_index(self):
        c=self.c
        path=write_drawing(self.workspace/"synthetic-r12.dxf")
        c.import_dxf(path,source_unit="mm",track_r12_source_ordinals=True,**c.guard())
        a=c.document.drawing.entities[0].id
        self.assertIsNotNone(c.document.drawing.r12_source_index)
        normal=Commands.move_entities
        def rogue(shadow,entity_ids,delta_mm,**guard):
            result=normal(shadow,entity_ids,delta_mm,**guard)
            self.assertIsNot(shadow,c)
            shadow.document.edit(replace(shadow.document.drawing,r12_source_index=None))
            return result
        with patch.object(Commands,"move_entities",autospec=True,side_effect=rogue):
            msg=self.refuse("EDIT_SCOPE_CHANGED",lambda:self.preview([move([a],1,0)]))
            self.assertIn("r12_source_index",msg)
        self.assertEqual(self.preview([move([a],1,0)])["affected_entity_ids"],[a])

    def test_scope_rejects_stage_removal_of_real_named_r12_trace_plan(self):
        h=trace.R12TraceToolpathTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.load(trace.FAR)
        h.assign([(n,"on_line") if n==2 else (n,role) for n,role in trace.ROLES])
        h.c.confirm_project_r12_trace_plan(**h.request(name="synthetic-named-trace",confirmed=True,
                                                      model_hash=h.read()["model_hash"]))
        self.c=c=h.c
        a=h.ids[1]
        self.assertIsNotNone(c.document.drawing.r12_trace_plan)
        normal=Commands.move_entities
        def rogue(shadow,entity_ids,delta_mm,**guard):
            result=normal(shadow,entity_ids,delta_mm,**guard)
            self.assertIsNot(shadow,c)
            shadow.document.edit(replace(shadow.document.drawing,r12_trace_plan=None))
            return result
        with patch.object(Commands,"move_entities",autospec=True,side_effect=rogue):
            msg=self.refuse("EDIT_SCOPE_CHANGED",lambda:self.preview([move([a],.125,0)]))
            self.assertIn("r12_trace_plan",msg)
        fresh=self.preview([move([a],.125,0)])
        self.assertTrue(fresh["newly_stale_project_plans"])

    def test_related_dependencies_current_disabled_already_stale_unknown_and_unrelated(self):
        c=self.c
        a,b,old,legacy,unrelated=[line(c,x) for x in (-5,1,8,15,22)]
        ops=[attach_existing(c,[key],SPEC,request_id=f"a110-op-{i}")
             for i,key in enumerate((a,b,old,legacy,unrelated))]
        c.cam_set_enabled(ops[1],False,**c.guard())
        c.move_entities([old],[.125,0],**c.guard())
        # Synthetic legacy saved dependency, rather than pretending it is current.
        drawing=c.document.drawing
        c.document.edit(replace(drawing,cam_operations=tuple(
            replace(op,dependency_hash=None) if op.id==ops[3] else op for op in drawing.cam_operations)))
        before=state(c)
        with patch.object(c,"cam_preview",side_effect=AssertionError("no path recalculation during edit")):
            plan=self.preview([move([a,b,old,legacy],.25,0)])
            rows=plan["related_operation_reviews"]
            self.assertEqual([row["operation_id"] for row in rows],ops[:4])
            self.assertEqual([row["newly_stale"] for row in rows],[True,True,False,False])
            self.assertFalse(rows[1]["enabled"])
            self.assertTrue(rows[2]["before"]["stale"])
            self.assertEqual(rows[3]["before"]["dependency_status"],"unknown")
            self.assertTrue(rows[3]["after"]["stale"])
            self.assertEqual([row["operation_id"] for row in plan["newly_stale_operations"]],ops[:2])
            detail=_details(plan)
            self.assertIn("原历史依赖未知",detail)
            self.assertIn("原来已过期",detail)
            self.assertIn("停用",detail)
            body={k:v for k,v in plan.items() if k not in ("plan_hash","preview_id","confirmation_required","expires_in_seconds")}
            self.assertEqual(plan["plan_hash"],canonical_digest(body))
            self.assertEqual(state(c),before)
            result=c.confirm_edit_transaction(**approval(plan))
        self.assertNotIn("related_operation_reviews",result)  # Confirmation shape stays compatible.
        self.assertIs(c.document.drawing.cam_operations,before[1].cam_operations)
        c.undo(**c.guard())
        self.assertIs(c.document.drawing,before[1])
        self.refuse("STALE_DOCUMENT",lambda:c.confirm_edit_transaction(**approval(plan)))


class HistoryDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace=Path(self.enterContext(TemporaryDirectory()))
        self.window=WorkbenchWindow(self.workspace)
        self.c=self.window.commands
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def action(self,key):
        return next(a for a in self.window.actions() if a.property("catalogEntryId")==key)

    def open_form(self):
        self.action("edit.transaction").trigger()
        self.app.processEvents()
        dialog=self.window._operation_form
        return dialog,dialog.findChild(QTabWidget,"editTransactionSteps")

    @staticmethod
    def button(dialog,name):
        return dialog.findChild(QPushButton,"editTransaction"+name)

    @staticmethod
    def set_move(tab,ids,dx,dy):
        tab.operation.setCurrentIndex(tab.operation.findData("move_entities"))
        tab.ids.setPlainText("\n".join(ids))
        tab.dx.setText(str(dx))
        tab.dy.setText(str(dy))

    def test_real_desktop_preview_cancel_commit_undo_redo_and_net_zero(self):
        c=self.c
        a=line(c,-4)
        c.move_entities([a],[2,0],**c.guard())
        self.action("history.undo").trigger()
        baseline=state(c)
        dialog,tabs=self.open_form()
        self.set_move(tabs.widget(0),[a],1,0)
        self.button(dialog,"AddStep").click()
        self.set_move(tabs.widget(1),[a],-1,0)
        self.button(dialog,"Prepare").click()
        label=dialog.findChild(QLabel,"editTransactionHistory")
        self.assertIn("新增 0 步，保留现有重做",label.text())
        self.assertIn("可重做 1 步",self.window.redo_action.toolTip())
        self.button(dialog,"Confirm").click()
        self.assertEqual(state(c),baseline)
        dialog,tabs=self.open_form()
        self.set_move(tabs.widget(0),[a],2,0)
        self.button(dialog,"Prepare").click()
        label=dialog.findChild(QLabel,"editTransactionHistory")
        self.assertIn("替换现有重做分支",label.text())
        self.button(dialog,"Cancel").click()
        self.assertEqual(state(c),baseline)
        dialog,tabs=self.open_form()
        self.set_move(tabs.widget(0),[a],3,0)
        self.button(dialog,"Prepare").click()
        self.button(dialog,"Confirm").click()
        self.assertEqual(c.document.history_status["undo_steps"],baseline[-1]["undo_steps"]+1)
        self.assertFalse(c.document.can_redo)
        committed=c.document.drawing
        self.action("history.undo").trigger()
        self.assertIs(c.document.drawing,baseline[1])
        self.action("history.redo").trigger()
        self.assertIs(c.document.drawing,committed)

    def test_legal_save_updates_live_history_label_without_consuming_preview(self):
        c=self.c
        a=line(c,-3)
        dialog,tabs=self.open_form()
        self.set_move(tabs.widget(0),[a],1,0)
        self.button(dialog,"Prepare").click()
        label=dialog.findChild(QLabel,"editTransactionHistory")
        self.assertIn("未保存",label.text())
        c.save_project_as(self.workspace/"saved.cad.json",**c.guard())
        self.window.refresh()
        self.assertIn("已保存状态",label.text())
        self.assertTrue(self.button(dialog,"Confirm").isEnabled())
        saved=(self.workspace/"saved.cad.json").read_bytes()
        self.button(dialog,"Confirm").click()
        self.assertTrue(c.document.dirty)
        self.assertEqual((self.workspace/"saved.cad.json").read_bytes(),saved)
