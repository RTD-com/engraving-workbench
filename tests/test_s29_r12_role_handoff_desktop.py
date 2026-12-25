"""Actual S11-to-S29 desktop handoff; generated DXF and ordinary transaction only."""

import asyncio
from hashlib import sha256
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
from PySide6.QtWidgets import QLabel, QPushButton, QTabWidget

from engraving import cam, storage
from engraving.edit_transaction_panel import DIALOG_TITLE, EditReview
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.r12_source_panel import LOOKUP_TITLE
import test_s11_r12_role_review_desktop as s11_desktop
from test_s13_machining_setup import attach_existing, declare
from test_s29_edit_transaction import move


class DesktopR12RoleHandoffTests(unittest.TestCase):
    Support = s11_desktop.DesktopR12RoleReviewTests
    setUp, close_window, action, load, snapshot, form, fill = (
        Support.setUp, Support.close_window, Support.action, Support.load, Support.snapshot, Support.form, Support.fill,
    )

    def prepare_button(self, dialog):
        return dialog.findChild(QPushButton, "r12RoleReviewPrepareEdit")

    def confirm_button(self, dialog):
        return dialog.findChild(QPushButton, "editTransactionConfirm")

    def current_ticket(self, ticket):
        return self.c._edit_transaction_preview_is_current(
            ticket["preview_id"], ticket["plan_hash"], ticket["document_id"], ticket["revision"], ticket["selection_epoch"])

    def start(self, text="3 outline"):
        p = self.form()
        self.fill(p, text)
        p.query.click()
        self.assertTrue(self.prepare_button(p.dialog).isEnabled(), p.status.text())
        return p

    def handoff(self, p):
        self.prepare_button(p.dialog).click()
        next_form = self.window._operation_form
        if next_form is p.dialog:
            self.fail(p.status.text())
        self.assertEqual(next_form.windowTitle(), DIALOG_TITLE)
        self.assertEqual(next_form.objectName(), "editTransactionR12Dialog")
        self.assertIsNone(next_form.findChild(QTabWidget, "editTransactionSteps"))
        self.assertIsNone(next_form.findChild(QPushButton, "editTransactionPrepare"))
        return next_form, next_form.findChild(EditReview)

    def source_arguments(self, proposals):
        c = self.c
        h = c.inspect_r12_source_index(**c.guard())
        return dict(**c.guard(), source_id=h["source_id"], source_sha256=self.sha, proposals=proposals)

    def prepare_mcp(self, proposals):
        def request(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                result = await make_server(self.root).call_tool("preview_r12_contour_role_edit",
                                                               self.source_arguments(proposals))
                return result.structured_content["result"]["preview"]

        return asyncio.run(run())

    def named_plan_and_operation(self, ids):
        c = self.c
        spec = dict(mode="closed_profile", compensation="outside", direction="counterclockwise",
                    tool_diameter_mm=3.75, depth_mm=2.375, max_stepdown_mm=.875, safety_z_mm=4.125,
                    stock_bounds_mm=[-70., -48., 70., 72.], work_origin_mm=[0., 0.])
        args = {"spec": spec, "setup": declare(cam.parameters(spec), "synthetic"),
                "edges": [{"entity_id": key, "reverse": False} for key in ids[:4]], "intent": "profile"}
        trial = c.preview_rectangle_contour_toolpath(**args, **c.guard())
        named = c.confirm_project_rectangle_contour_plan(**args, **c.guard(), name="已存四线合成方案",
                                                        model_hash=trial["model_hash"], confirmed=True)["plan"]
        along = {k: v for k, v in spec.items() if k not in ("compensation", "direction")} | {"mode": "on_line"}
        op = attach_existing(c, [ids[1]], along, request_id="old-active-synthetic")
        return named, op

    def test_menu_separate_ordinary_confirmation_shows_exact_preview_newly_stale_and_one_undo(self):
        c = self.c
        dxf = ezdxf.new("R12")
        corners = [(3, 5), (39, 5), (39, 23), (3, 23)]
        for a, b in zip(corners, corners[1:] + corners[:1], strict=True):
            dxf.modelspace().add_line(a, b)
        for _ in range(2):
            dxf.modelspace().add_circle((13, 19), 1.25)
        dxf.saveas(self.path)
        self.sha = sha256(self.path.read_bytes()).hexdigest()
        ids = self.load()
        named, op = self.named_plan_and_operation(ids)
        c.set_contour_roles([{"entity_id": ids[4], "role": "outline"}], **c.guard())
        c.select_entities([ids[4], ids[2]])
        before = self.snapshot()
        selected = c.document.selection
        entries = [{"ordinal": 6, "role": "on_line"}, {"ordinal": 5, "role": "outline"}, {"ordinal": 2, "role": "ignore"}]
        p = self.form()
        self.fill(p, "6 on_line\n5 outline\n2 ignore")
        self.assertFalse(self.prepare_button(p.dialog).isEnabled())
        with patch.object(c, "preview_r12_contour_role_edit", side_effect=AssertionError("S11 query must not prepare")):
            p.query.click()
        self.assertIsNone(c._edit_transaction_ticket)
        self.assertEqual(before, self.snapshot())
        self.assertIn("可另行准备 2 项", p.status.text())

        mcp = self.prepare_mcp(entries)
        before_present = self.snapshot()
        with (patch.object(c, "review_r12_contour_roles", wraps=c.review_r12_contour_roles) as recheck,
              patch.object(c, "confirm_edit_transaction", wraps=c.confirm_edit_transaction) as confirm,
              patch.object(c, "cam_preview", side_effect=AssertionError("handoff does not recompute paths")),
              patch.object(storage, "save_project", side_effect=AssertionError("handoff does not write"))):
            dialog, review = self.handoff(p)
            recheck.assert_called_once()
            confirm.assert_not_called()
            self.assertEqual(self.snapshot()[:9], before_present[:9])
            self.assertEqual(self.snapshot()[-1], before_present[-1])
            preview = review.snapshot
            self.assertIsNotNone(preview)
            self.assertNotEqual(preview["preview_id"], mcp["preview_id"])
            self.assertEqual({k: v for k, v in preview.items() if k != "preview_id"},
                             {k: v for k, v in mcp.items() if k != "preview_id"})
            self.assertEqual(preview["targeted_entity_ids"], [ids[5], ids[1]])
            msg = review.details.toPlainText()
            self.assertIn("各对象的明确角色", msg)
            self.assertIn("原值角色：未指定", msg)
            self.assertIn("拟改角色：沿线 (on_line)", msg)
            self.assertIn("拟改角色：忽略 (ignore)", msg)
            self.assertIn(named["id"], msg)
            self.assertIn(op, msg)
            self.assertEqual(preview["newly_stale_project_plans"][0]["plan_id"], named["id"])
            self.assertEqual(preview["newly_stale_operations"][0]["operation_id"], op)
            self.assertTrue(self.confirm_button(dialog).isEnabled())
            self.confirm_button(dialog).click()
            confirm.assert_called_once_with(preview["preview_id"], preview["plan_hash"], preview["document_id"],
                                            preview["revision"], preview["selection_epoch"], confirmed=True)
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(c.document.drawing.contour_roles, ((ids[1], "ignore"), (ids[4], "outline"), (ids[5], "on_line")))
        self.assertEqual(c.document._index, before[4] + 1)
        self.assertEqual(c.document.revision, before[1]["expected_revision"] + 1)
        self.assertEqual(c.document.selection, selected)
        self.assertEqual(self.snapshot()[-1], before[-1])
        self.window.undo_action.trigger()
        self.assertEqual(c.document.drawing.contour_roles, ((ids[4], "outline"),))
        self.assertEqual(c.document._index, before[4])
        self.assertEqual(c.inspect_project_rectangle_contour_plan(**c.guard())["status"], "ready_to_recalculate")

    def test_blocked_and_noop_only_cannot_prepare_even_on_emitted_click(self):
        c = self.c
        ids = self.load()
        c.set_contour_roles([{"entity_id": ids[2], "role": "ignore"}], **c.guard())
        prior = c.preview_edit_transaction([move([ids[4]], 1., 0.)], **c.guard())
        p = self.form()
        records = [("3 null\n4 on_line", "整批尚不可复核", None),
                   ("3 outline\n4 on_line", "整批尚不可复核", None),
                   ("3 ignore\n4 null", "没有需要新增", None),
                   ("4 on_line", "R12_SOURCE_MISMATCH", "0" * 64)]
        with patch.object(c, "preview_r12_contour_role_edit", side_effect=AssertionError("blocked must not stage")):
            for text, reason, digest in records:
                with self.subTest(reason=reason):
                    self.fill(p, text, digest)
                    p.query.click()
                    self.assertIn(reason, p.status.text())
                    button = self.prepare_button(p.dialog)
                    self.assertFalse(button.isEnabled())
                    button.clicked.emit()
                    self.assertIs(self.window._operation_form, p.dialog)
                    self.assertTrue(self.current_ticket(prior))

    def test_modified_removed_hidden_and_locked_whole_batch_do_not_enable_handoff(self):
        c = self.c
        ids = self.load()
        join = {"operation": "join", "entity_ids": ids[:2]}
        repair = c.preview_contour_repair(join, **c.guard())
        c.confirm_contour_repair(join, repair["confirmation_token"], **c.guard())
        for n, name, flags in ((5, "hidden", {"off": True}), (6, "locked", {"locked": True})):
            c.create_layer(name, **c.guard())
            c.set_entity_style([ids[n - 1]], layer=name, **c.guard())
            c.update_layer(name, **flags, **c.guard())
        p = self.form()
        before = self.snapshot()
        with patch.object(c, "preview_r12_contour_role_edit", side_effect=AssertionError("blocked must not stage")):
            for number, reason in ((1, "原几何已改"), (2, "原对象已移除"),
                                   (5, "图层隐藏或冻结"), (6, "图层已锁定")):
                with self.subTest(reason=reason):
                    self.fill(p, f"4 region\n{number} on_line")
                    p.query.click()
                    self.assertIn(reason, p.report.toPlainText())
                    button = self.prepare_button(p.dialog)
                    self.assertFalse(button.isEnabled())
                    button.clicked.emit()
        self.assertEqual(self.snapshot(), before)

    def test_late_handoff_after_input_aba_does_not_open_and_retires_its_exact_ticket(self):
        self.load()
        c = self.c
        p = self.start()
        actual = c.preview_r12_contour_role_edit
        called = []

        def edited(**args):
            value = actual(**args)
            called.append(value["preview"])
            p.proposals.setPlainText("4 ignore")
            p.proposals.setPlainText("3 outline")
            return value

        with (patch.object(c, "preview_r12_contour_role_edit", side_effect=edited),
              patch.object(c, "confirm_edit_transaction", side_effect=AssertionError("must not confirm"))):
            self.prepare_button(p.dialog).click()
        self.assertIs(self.window._operation_form, p.dialog)
        self.assertEqual(p.report.toPlainText(), "")
        self.assertFalse(self.prepare_button(p.dialog).isEnabled())
        self.assertEqual(len(called), 1)
        self.assertFalse(self.current_ticket(called[0]))
        self.assertIsNone(c._edit_transaction_ticket)
        self.assertEqual(c.document.drawing.contour_roles, ())

    def test_late_handoff_with_newer_identical_ordinary_ticket_never_retires_the_new_ticket(self):
        c = self.c
        self.load()
        p = self.start()
        actual = c.preview_r12_contour_role_edit
        pending = []

        def replaced(**args):
            value = actual(**args)
            old = value["preview"]
            steps = [dict(operation=row["operation"], **row["parameters"]) for row in old["steps"]]
            new = c.preview_edit_transaction(steps, **c.guard())
            pending.extend((old, new))
            return value

        with patch.object(c, "preview_r12_contour_role_edit", side_effect=replaced):
            self.prepare_button(p.dialog).click()
        self.assertIs(self.window._operation_form, p.dialog)
        self.assertIn("失效或被替换", p.status.text())
        self.assertEqual(pending[0]["plan_hash"], pending[1]["plan_hash"])
        self.assertNotEqual(pending[0]["preview_id"], pending[1]["preview_id"])
        self.assertTrue(self.current_ticket(pending[1]))
        self.assertEqual(c.document.drawing.contour_roles, ())

    def test_fresh_recheck_refuses_after_selection_or_changed_adapter_response(self):
        c = self.c
        ids = self.load()
        p = self.start()
        original_guard = c.guard()
        c.select_entities([ids[0]])
        c.select_entities([])
        self.assertEqual(c.guard(), original_guard)
        self.assertFalse(self.prepare_button(p.dialog).isEnabled())
        p = self.start()
        real = c.preview_r12_contour_role_edit
        results = []

        def altered(**args):
            result = real(**args)
            results.append(result["preview"])
            return result | {"planned_ordinals": [4]}

        with patch.object(c, "preview_r12_contour_role_edit", side_effect=altered):
            self.prepare_button(p.dialog).click()
        self.assertIs(self.window._operation_form, p.dialog)
        self.assertIn("PREVIEW_MISMATCH", p.status.text())
        self.assertFalse(self.current_ticket(results[0]))
        self.assertEqual(c.document.drawing.contour_roles, ())

    def test_ordinary_owner_cancel_hide_and_switch_only_retire_their_ticket(self):
        c = self.c
        ids = self.load()
        p = self.start()
        dialog, review = self.handoff(p)
        old = review.snapshot
        dialog.hide()
        self.assertFalse(self.current_ticket(old))
        self.assertIsNone(review.snapshot)
        dialog.show()
        self.assertFalse(self.confirm_button(dialog).isEnabled())
        p = self.start()
        dialog, review = self.handoff(p)
        another = c.preview_edit_transaction([move([ids[5]], 1., 0.)], **c.guard())
        dialog.findChild(QPushButton, "editTransactionCancel").click()
        self.assertTrue(self.current_ticket(another))
        self.assertIsNone(self.window._operation_form)
        p = self.start()
        dialog, review = self.handoff(p)
        staged = review.snapshot
        self.action(LOOKUP_TITLE).trigger()
        self.assertFalse(self.current_ticket(staged))
        self.assertIsNone(review.snapshot)
        self.assertEqual(self.window._operation_form.objectName(), "r12SourceLookupDialog")
        self.assertEqual(c.document.drawing.contour_roles, ())


if __name__ == "__main__":
    unittest.main()
