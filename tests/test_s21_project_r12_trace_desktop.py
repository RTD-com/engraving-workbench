"""Actual desktop menus for the confirmed, inactive S21 R12 plan flow."""

from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QLabel, QLineEdit, QPlainTextEdit, QPushButton
from shiboken6 import isValid

from engraving import r12_trace_plan
from engraving.r12_source_panel import LOOKUP_TITLE
from engraving.r12_trace_panel import MENU_TITLE as TRIAL_TITLE, _PAGE
from engraving.r12_trace_plan_panel import MENU_TITLE as SAVED_TITLE
import test_s17_r12_trace_desktop as trace_ui
import test_s17_r12_trace_toolpath as trace

NAME = "木牌 · 原序描线甲"


class DesktopProjectR12TraceTests(unittest.TestCase):
    def example(self, origin=trace.FAR, *, tracked=True):
        h = trace_ui.DesktopR12TraceTests()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.load(origin, tracked=tracked)
        if tracked:
            h.assign()
        return h

    def children(self, dialog, prefix, types):
        controls = {}
        for name, typ in types.items():
            child = dialog.findChild(typ, prefix + name)
            self.assertIsNotNone(child, prefix + name)
            controls[name.lower()] = child
        return SimpleNamespace(dialog=dialog, **controls)

    def trial(self, h, *, ready=True, name=NAME):
        p = h.form()
        actions = self.children(p.dialog, "r12Trace", {
            "PlanName": QLineEdit, "PreparePlan": QPushButton, "PlanConfirm": QPushButton,
            "PlanCancel": QPushButton, "PlanStatus": QLabel,
        })
        self.assertFalse(actions.planname.isEnabled())
        self.assertFalse(actions.prepareplan.isEnabled())
        self.assertFalse(actions.planconfirm.isVisible())
        p.plan = actions
        h.fill(p)
        if ready:
            p.preview.click()
            self.assertTrue(p.plan.planname.isEnabled(), p.status.text())
            p.plan.planname.setText(name)
            self.assertTrue(p.plan.prepareplan.isEnabled())
        return p

    def saved(self, h):
        h.action("加工", SAVED_TITLE).trigger()
        dialog = h.window._operation_form
        self.assertEqual(dialog.objectName(), "r12SavedTraceDialog")
        self.assertTrue(dialog.isVisible())
        p = self.children(dialog, "r12SavedTrace", {
            "Evidence": QPlainTextEdit, "Actions": QPlainTextEdit, "Status": QLabel,
            "Inspect": QPushButton, "Recalculate": QPushButton, "Prev": QPushButton, "Next": QPushButton,
            "PrepareRemove": QPushButton, "RemoveConfirm": QPushButton, "RemoveCancel": QPushButton,
            "RemoveStatus": QLabel,
        })
        self.assertTrue(p.evidence.isReadOnly() and p.actions.isReadOnly())
        self.assertFalse(p.removeconfirm.isVisible())
        self.assertEqual(p.actions.toPlainText(), "")
        return p

    def add_with_commands(self, h, name=NAME):
        model = h.c.preview_r12_trace_toolpath(**h.request())
        return h.c.confirm_project_r12_trace_plan(**h.request(), name=name, model_hash=model["model_hash"],
                                                    confirmed=True)["plan"]

    @staticmethod
    def files(h):
        return {f.name: f.read_bytes() for f in h.root.iterdir()}

    def test_actual_menu_saves_current_confirmed_trace_and_reopens_recalculates_without_dxf(self):
        for origin in ([11.25, -9.5], trace.FAR):
            with self.subTest(origin=origin):
                h = self.example(origin)
                c = h.c
                c.select_entities([h.ids[2], h.ids[7]])
                old_path = h.root / "before.cad.json"
                c.save_project_as(old_path, **c.guard())
                self.assertEqual(json.loads(old_path.read_bytes())["schema_version"], 22)
                p = self.trial(h)
                p.next.click()  # Confirm the same full model from a later page.
                self.assertIn("动作索引 8", p.actions.toPlainText())
                before = h.snapshot()
                p.plan.prepareplan.click()
                self.assertTrue(p.plan.planconfirm.isEnabled())
                self.assertIn(NAME, p.plan.planstatus.text())
                self.assertEqual(h.snapshot(), before)
                p.plan.planconfirm.click()
                self.assertIsNone(h.window._operation_form)
                self.assertIn("未写盘", h.window.status.text())
                self.assertIn("存入", h.window.status.text())
                saved = c.inspect_project_r12_trace_plan(**c.guard())["plan"]
                self.assertEqual(saved["name"], NAME)
                self.assertEqual([row["entity_id"] for row in saved["r12_source"]["members"]],
                                 [h.ids[n] for n in trace.INTENDED])
                self.assertEqual((c.document.revision, c.document.selection),
                                 (before[1]["expected_revision"] + 1, before[5]))
                self.assertEqual((c.document.drawing.entities, c.document.drawing.cam_operations),
                                 (before[2].entities, before[2].cam_operations))
                self.assertEqual(self.files(h), before[-1])

                after = h.root / "after.cad.json"
                c.save_project_as(after, **c.guard())
                self.assertEqual(json.loads(after.read_bytes())["schema_version"], 23)
                expected = c.preview_r12_trace_toolpath(**h.request(limit=100))
                h.path.unlink()
                c.open_project(after, **c.guard())
                selection = [h.ids[7], h.ids[2]]
                c.select_entities(selection)
                before = h.snapshot()
                with patch.object(c, "read_project_r12_trace_plan", wraps=c.read_project_r12_trace_plan) as reader:
                    q = self.saved(h)
                    reader.assert_not_called()
                    self.assertTrue(q.recalculate.isEnabled())
                    self.assertIn("此栏只核对声明", q.evidence.toPlainText())
                    self.assertIn(NAME, q.evidence.toPlainText())
                    self.assertIn(saved["record_hash"], q.evidence.toPlainText())
                    self.assertLess(q.evidence.toPlainText().index("原 #3"), q.evidence.toPlainText().index("原 #1"))
                    self.assertNotIn(h.ids[2], q.evidence.toPlainText())
                    q.recalculate.click()
                    q.next.click()
                    q.prev.click()
                    self.assertEqual([v.kwargs["offset"] for v in reader.call_args_list], [0, _PAGE, 0])
                    self.assertIsNone(reader.call_args_list[0].kwargs["review_hash"])
                    digest = reader.call_args_list[1].kwargs["review_hash"]
                    self.assertEqual(reader.call_args_list[2].kwargs["review_hash"], digest)
                    self.assertIn(digest, q.actions.toPlainText())
                    self.assertIn("真圆弧 +90.0°", q.actions.toPlainText())
                    self.assertIn("虚拟安全面空移（非切削）", q.actions.toPlainText())
                    later = [q.actions.toPlainText()]
                    while q.next.isEnabled():
                        q.next.click()
                        later.append(q.actions.toPlainText())
                    self.assertIn(str(expected["step_count"]), q.actions.toPlainText())
                    self.assertTrue(any("真圆弧 -180.0°" in text for text in later))
                self.assertEqual(h.snapshot(), before)

    def test_cancel_and_input_aba_never_confirm_a_previous_trial(self):
        h = self.example()
        p = self.trial(h, ready=False)
        c = h.c
        before = h.snapshot()
        with patch.object(c, "_confirm_project_r12_trace_plan", side_effect=AssertionError("invalid click called write")):
            p.plan.prepareplan.clicked.emit()
            p.plan.planconfirm.clicked.emit()
            p.preview.click()
            p.plan.planname.setText(NAME)
            p.plan.prepareplan.click()
            p.plan.plancancel.click()
            p.plan.planconfirm.clicked.emit()
            p.plan.prepareplan.click()
            order = p.ordinals.text()
            p.ordinals.setText("1,3")
            p.ordinals.setText(order)
            h.empty(p)
            self.assertFalse(p.plan.planconfirm.isEnabled())
            p.plan.planconfirm.clicked.emit()
            p.preview.click()
            p.plan.prepareplan.click()
            p.actions.setPlainText("不再是刚审阅的动作")
            p.plan.planconfirm.click()
            self.assertIn("STALE_R12_TRACE_PLAN_VIEW", p.plan.planstatus.text())
            p.preview.click()
            p.plan.prepareplan.click()
            self.assertTrue(p.plan.planconfirm.isEnabled())
            p.dialog.hide()
            p.dialog.show()
            h.app.processEvents()
            p.plan.planconfirm.clicked.emit()
            h.empty(p)
            self.assertFalse(p.plan.planconfirm.isEnabled())
        self.assertEqual(h.snapshot(), before)

    def test_save_rechecks_visible_name_and_selection_at_commit_point(self):
        for trigger in ("name", "selection"):
            with self.subTest(trigger=trigger):
                h = self.example()
                p = self.trial(h)
                c = h.c
                p.plan.prepareplan.click()
                model = c._r12_trace_toolpath_snapshot
                before = c.document.revision, c.document.drawing, self.files(h)

                def interfere(*args, **kw):
                    result = model(*args, **kw)
                    if trigger == "name":
                        p.plan.planname.setText("别的名字")
                        p.plan.planname.setText(NAME)
                    else:
                        c.select_entities([h.ids[7]])
                        c.select_entities([])
                    return result

                with patch.object(c, "_r12_trace_toolpath_snapshot", side_effect=interfere) as invoked:
                    p.plan.planconfirm.click()
                invoked.assert_called_once()
                self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["status"], "empty")
                self.assertEqual((c.document.revision, c.document.drawing, self.files(h)), before)
                self.assertFalse(p.plan.planconfirm.isEnabled())

    def test_bad_readback_does_not_claim_save_or_repeat_it(self):
        h = self.example()
        c = h.c
        p = self.trial(h)
        p.plan.prepareplan.click()
        original = c.inspect_project_r12_trace_plan
        before = c.document.revision, self.files(h)
        with patch.object(c, "inspect_project_r12_trace_plan",
                          side_effect=lambda **kw: original(**kw) | {"scope": "other_scope"}):
            p.plan.planconfirm.click()
        self.assertIs(h.window._operation_form, p.dialog)
        self.assertIn("未能复核", p.plan.planstatus.text())
        self.assertFalse(p.plan.planconfirm.isEnabled())
        self.assertEqual((c.document.revision, self.files(h)), (before[0]+1, before[1]))
        p.plan.planconfirm.clicked.emit()
        self.assertEqual(c.document.revision, before[0]+1)
        self.assertIn(NAME, self.saved(h).evidence.toPlainText())

    def test_saved_pages_reject_wrong_plan_and_late_window_reply(self):
        h = self.example()
        c = h.c
        plan = self.add_with_commands(h)
        p = self.saved(h)
        before = h.snapshot()
        p.recalculate.click()
        self.assertIn("本次复算 SHA-256", p.actions.toPlainText())
        reader = c.read_project_r12_trace_plan

        def wrong_plan(**params):
            return reader(**params) | {"plan_id": "0"*32}

        with patch.object(c, "read_project_r12_trace_plan", side_effect=wrong_plan):
            p.next.click()
        self.assertEqual(p.actions.toPlainText(), "")
        self.assertIn("PREVIEW_MISMATCH", p.status.text())
        self.assertFalse(p.next.isEnabled())

        def late_reply(**params):
            result = reader(**params)
            h.action("文件", LOOKUP_TITLE).trigger()
            return result

        with patch.object(c, "read_project_r12_trace_plan", side_effect=late_reply):
            p.recalculate.click()
        self.assertEqual(h.window._operation_form.objectName(), "r12SourceLookupDialog")
        if isValid(p.dialog):
            self.assertEqual(p.actions.toPlainText(), "")
        self.assertEqual(h.snapshot(), before)
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["plan"], plan)

    def test_stale_plan_reports_source_and_remove_requires_exact_current_confirmation(self):
        h = self.example()
        c = h.c
        plan = self.add_with_commands(h)
        path = h.root / "stale-test.cad.json"
        c.save_project_as(path, **c.guard())
        target = h.ids[1]
        c.set_contour_roles([{"entity_id": target, "role": "outline"}], **c.guard())
        with patch.object(c, "read_project_r12_trace_plan", side_effect=AssertionError("stale source used")):
            p = self.saved(h)
            self.assertIn("ROLE_NOT_ON_LINE", p.evidence.toPlainText())
            self.assertIn(target, p.evidence.toPlainText())
            self.assertFalse(p.recalculate.isEnabled())
            p.recalculate.clicked.emit()
        preserved = c.document.drawing.entities, c.document.drawing.contour_roles, self.files(h)
        p.prepareremove.click()
        p.removecancel.click()
        p.removeconfirm.clicked.emit()
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["plan"], plan)
        p.prepareremove.click()
        exact = r12_trace_plan._exact_plan

        def retire(*args, **kw):
            match = exact(*args, **kw)
            h.action("文件", LOOKUP_TITLE).trigger()
            return match

        with patch.object(r12_trace_plan, "_exact_plan", side_effect=retire):
            p.removeconfirm.click()
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["plan"], plan)
        q = self.saved(h)
        q.prepareremove.click()
        self.assertTrue(q.removeconfirm.isEnabled())
        q.removeconfirm.click()
        self.assertIsNone(h.window._operation_form)
        self.assertIn("移除", h.window.status.text())
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["status"], "empty")
        self.assertEqual((c.document.drawing.entities, c.document.drawing.contour_roles, self.files(h)), preserved)
        out = h.root / "without-plan.cad.json"
        c.save_project_as(out, **c.guard())
        self.assertEqual(json.loads(out.read_bytes())["schema_version"], 22)
        self.assertEqual(path.read_bytes(), preserved[2][path.name])
        c.undo(**c.guard())
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["plan"], plan)

    def test_legacy_and_different_metadata_do_not_enable_any_saved_action(self):
        h = self.example()
        c = h.c
        path = h.root / "v22-before.cad.json"
        c.save_project_as(path, **c.guard())
        plan = self.add_with_commands(h)
        copied = deepcopy(c.inspect_project_r12_trace_plan(**c.guard()))
        c.save_project_as(h.root / "present-state.cad.json", **c.guard())
        c.open_project(path, **c.guard())
        self.assertEqual(json.loads(path.read_bytes())["schema_version"], 22)
        for receive in (c.inspect_project_r12_trace_plan(**c.guard()), copied | {
                "document_id": c.document.id, "revision": c.document.revision}):
            with self.subTest(plan=receive["plan"] is not None):
                with patch.object(c, "inspect_project_r12_trace_plan", return_value=receive):
                    p = self.saved(h)
                if receive["plan"] is None:
                    self.assertIn("未存入", p.evidence.toPlainText())
                else:
                    self.assertIn("PREVIEW_MISMATCH", p.status.text())
                    self.assertNotIn(plan["id"], p.evidence.toPlainText())
                self.assertFalse(p.recalculate.isEnabled())
                self.assertFalse(p.prepareremove.isEnabled())
