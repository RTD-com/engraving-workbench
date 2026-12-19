"""S29 desktop submits the same one-use bound preview reviewed through real MCP."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTabWidget

from engraving.desktop import WorkbenchWindow
from engraving.edit_transaction_panel import DIALOG_TITLE, MENU_TITLE
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s13_machining_setup import SPEC, attach_existing
import test_s29_edit_transaction as core_transaction
from test_s29_edit_transaction import move, roles


class EditTransactionDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "baseline.txt").write_bytes(b"public developer workspace")
        self.window = WorkbenchWindow(self.workspace)
        self.c = self.window.commands
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def fixture(self):
        c = self.c
        c.create_layer("近区公开试样", **c.guard())
        c.create_layer("锁定", **c.guard())
        a = c.create_line((4.125, -7.25), (23.75, 11.125), layer="近区公开试样", **c.guard())["entity_id"]
        x, y = 610_000.5, -450_000.25
        arc = c.create_arc((x+5, y+2), (x+8, y+5), (x+11, y+2), **c.guard())["entity_id"]
        locked = c.create_line((33, 17), (36, 27), layer="锁定", **c.guard())["entity_id"]
        c.update_layer("锁定", locked=True, **c.guard())
        c.set_contour_roles([{"entity_id": a, "role": "on_line"}], **c.guard())
        operation = attach_existing(c, [a], SPEC | {"work_origin_mm": [0, -10]}, request_id="desktop-near")
        far = attach_existing(c, [arc], SPEC | {"work_origin_mm": [x+2, y-1]}, request_id="desktop-far")
        c.select_entities([a])
        return a, arc, locked, operation, far

    def action(self, title):
        return next(action for action in self.window.actions() if action.text() == title)

    def open_form(self):
        self.action(MENU_TITLE).trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), DIALOG_TITLE)
        return dialog, dialog.findChild(QTabWidget, "editTransactionSteps")

    @staticmethod
    def button(widget, suffix):
        return widget.findChild(QPushButton, "editTransaction" + suffix)

    @staticmethod
    def review(dialog):
        return next(child for child in dialog.children() if child.objectName() == "editTransactionReview")

    @staticmethod
    def choose(combo, value):
        index = combo.findData(value)
        if index < 0:
            raise AssertionError(f"No control value {value}")
        combo.setCurrentIndex(index)

    def set_move(self, page, ids, x, y):
        self.choose(page.operation, "move_entities")
        page.ids.setPlainText("\n".join(ids))
        page.dx.setText(str(x))
        page.dy.setText(str(y))

    def prepare(self, dialog):
        self.button(dialog, "Prepare").click()
        return self.review(dialog)

    def state(self):
        d = self.c.document
        return (self.c.get_document(), d.drawing, tuple(d._history), d._index, d.selection, d.selection_epoch,
                {path.name: path.read_bytes() for path in self.workspace.iterdir()})

    def mcp(self, name, arguments):
        def request(ws, target, args):
            previous = self.c.on_change
            self.c.on_change = None  # Do not drive Qt widgets from the stdio tool's worker.
            try:
                return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=ws),
                                                   json.dumps({"tool": target, "arguments": args}).encode())
            finally:
                self.c.on_change = previous
        async def call():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                server = make_server(self.workspace)
                return (await server.call_tool(name, arguments)).structured_content
        return asyncio.run(call())

    def still_current(self, snapshot):
        return self.c._edit_transaction_preview_is_current(snapshot["preview_id"], snapshot["plan_hash"],
                        snapshot["document_id"], snapshot["revision"], snapshot["selection_epoch"])

    def test_action_explicit_fields_order_full_review_matches_mcp_and_one_click_undo(self):
        a, arc, _, planar, far = self.fixture()
        c = self.c
        before = self.state()
        dialog, tabs = self.open_form()
        page = tabs.widget(0)
        self.assertIsNone(page.operation.currentData())
        self.assertEqual(page.ids.toPlainText(), "")
        self.assertIsNone(page.role.currentData())
        self.assertEqual((page.dx.text(), page.dy.text()), ("", ""))
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.assertFalse(self.button(dialog, "Confirm").isEnabled())
        self.set_move(page, [arc], .125, -.375)
        self.button(dialog, "AddStep").click()
        role_step = tabs.widget(1)
        self.choose(role_step.operation, "set_contour_roles")
        self.button(role_step, "LoadSelection").click()
        self.assertEqual(role_step.ids.toPlainText(), a)
        self.assertIsNone(role_step.role.currentData())
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.choose(role_step.role, "clear")
        self.button(dialog, "AddStep").click()
        self.set_move(tabs.widget(2), [a], .1, -.3)
        self.button(dialog, "MoveEarlier").click()
        self.assertIs(tabs.widget(2), role_step)
        self.assertEqual([tabs.tabText(i) for i in range(3)], ["步骤 1", "步骤 2", "步骤 3"])
        self.button(dialog, "AddStep").click()
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.button(dialog, "RemoveStep").click()
        steps = [move([arc], .125, -.375), move([a], .1, -.3), roles((a, None))]
        mcp = self.mcp("preview_edit_transaction", dict(steps=steps, **c.guard()))["result"]
        self.assertEqual(self.state(), before)
        with patch.object(c, "preview_edit_transaction", wraps=c.preview_edit_transaction) as preview:
            review = self.prepare(dialog)
            preview.assert_called_once_with(steps, **c.guard())
        p = review.snapshot
        self.assertNotEqual(p["preview_id"], mcp["preview_id"])
        self.assertEqual({key: value for key, value in p.items() if key != "preview_id"},
                         {key: value for key, value in mcp.items() if key != "preview_id"})
        self.assertTrue(review.details.isReadOnly())
        self.assertIn(p["plan_hash"], review.summary.text())
        self.assertIn("3 条逐步对象明细（全量）", review.summary.text())
        detail = review.details.toPlainText()
        for value in ("步骤 1", "步骤 2", "步骤 3", a, arc, planar, far, "ARC", "LINE", "XY 外框 (mm)",
                      "OPERATION_DEPENDENCIES_CHANGED", "OPERATION_GEOMETRY_CHANGED", "拟改角色：未指定", "610008.625"):
            self.assertIn(value, detail)
        self.assertEqual([item["operation_id"] for item in p["newly_stale_operations"]], [planar, far])
        self.assertEqual(self.state(), before)
        button = self.button(dialog, "Confirm")
        with patch.object(c, "confirm_edit_transaction", wraps=c.confirm_edit_transaction) as confirm:
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            button.clicked.emit()
            confirm.assert_called_once_with(p["preview_id"], p["plan_hash"], p["document_id"], p["revision"],
                                            p["selection_epoch"], confirmed=True)
        self.assertIsNone(self.window._operation_form)
        self.assertFalse(self.still_current(p))
        self.assertIn("未重算刀路", self.window.status.text())
        self.assertEqual(c.document.revision, before[0]["revision"]+1)
        self.assertEqual(self.state()[4:], before[4:])
        after = c.document.drawing
        self.action("撤销").trigger()
        self.assertIs(c.document.drawing, before[1])
        self.action("重做").trigger()
        self.assertIs(c.document.drawing, after)

    def test_late_lock_and_field_aba_clear_and_no_change_preserves_history(self):
        a, b, locked, *_ = self.fixture()
        dialog, tabs = self.open_form()
        self.set_move(tabs.widget(0), [b], .125, .375)
        review = self.prepare(dialog)
        original = review.snapshot
        before = self.state()
        self.button(dialog, "AddStep").click()
        self.assertIsNone(review.snapshot)
        self.assertFalse(self.still_current(original))
        self.set_move(tabs.widget(1), [locked], .25, 0.)
        self.prepare(dialog)
        self.assertIn("步骤 2", dialog.findChild(QLabel, "error").text())
        self.assertIn("LAYER_NOT_EDITABLE", dialog.findChild(QLabel, "error").text())
        self.assertIsNone(review.snapshot)
        self.assertEqual(review.details.toPlainText(), "")
        self.assertFalse(self.button(dialog, "Confirm").isEnabled())
        self.button(dialog, "Confirm").clicked.emit()
        self.assertEqual(self.state(), before)
        self.button(dialog, "RemoveStep").click()
        self.set_move(tabs.widget(0), [a], 0., 0.)
        original = self.prepare(dialog).snapshot
        self.assertFalse(original["changed"])
        tabs.widget(0).dx.setText(".5")
        tabs.widget(0).dx.setText("0.0")
        self.assertIsNone(review.snapshot)
        self.assertFalse(self.still_current(original))
        new = self.prepare(dialog).snapshot
        self.assertNotEqual(new["preview_id"], original["preview_id"])
        self.assertEqual(new["plan_hash"], original["plan_hash"])
        self.button(dialog, "Confirm").click()
        self.assertIn("无净变化", self.window.status.text())
        self.assertEqual(self.state(), before)

    def test_external_replacement_even_same_digest_keeps_MCP_ticket_when_dialog_clears(self):
        a, b, *_ = self.fixture()
        dialog, tabs = self.open_form()
        self.set_move(tabs.widget(0), [b], .125, .375)
        review = self.prepare(dialog)
        old = review.snapshot
        timer = dialog.findChild(QTimer, "editTransactionWatch")
        self.assertTrue(timer.isActive())
        fresh = self.mcp("preview_edit_transaction", dict(steps=[move([b], .125, .375)], **self.c.guard()))["result"]
        self.assertEqual(fresh["plan_hash"], old["plan_hash"])
        self.assertNotEqual(fresh["preview_id"], old["preview_id"])
        self.assertTrue(self.still_current(fresh))
        prior = self.state()
        QTest.qWait(timer.interval()+150)
        self.assertIsNone(review.snapshot)
        self.assertFalse(timer.isActive())
        self.assertIn("被替换", dialog.findChild(QLabel, "error").text())
        self.button(dialog, "Confirm").clicked.emit()
        self.button(dialog, "Cancel").click()
        self.assertEqual(self.state(), prior)
        self.assertTrue(self.still_current(fresh))
        self.assertFalse(self.still_current(old))
        result = self.mcp("confirm_edit_transaction", core_transaction.EditTransactionTests.confirm_args(fresh))["result"]
        self.assertEqual(result["affected_entity_ids"], [b])
        self.assertEqual(self.state()[4:], prior[4:])

    def test_hidden_minimized_escape_expired_switched_and_selection_ABA_retire_owned_ticket(self):
        c = self.c
        a, b, *_ = self.fixture()
        dialog, tabs = self.open_form()
        self.set_move(tabs.widget(0), [b], .125, .375)
        review = self.review(dialog)
        button = self.button(dialog, "Confirm")
        prior = self.state()
        for hide, show in ((dialog.hide, dialog.show), (dialog.showMinimized, dialog.showNormal),
                           (self.window.hide, self.window.show), (self.window.showMinimized, self.window.showNormal)):
            if not dialog.isVisible():
                dialog.show()
            snap = self.prepare(dialog).snapshot
            self.assertTrue(self.still_current(snap))
            hide()
            self.app.processEvents()
            self.assertIsNone(review.snapshot)
            self.assertFalse(self.still_current(snap))
            button.clicked.emit()
            show()
            self.app.processEvents()
            self.assertIsNone(review.snapshot)
        old = self.prepare(dialog).snapshot
        expiry = c._edit_transaction_ticket.expires_at
        with patch("engraving.commands.monotonic", return_value=expiry):
            button.clicked.emit()
        self.assertIsNone(review.snapshot)
        self.assertFalse(self.still_current(old))
        old = self.prepare(dialog).snapshot
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertFalse(self.still_current(old))
        self.assertEqual(self.state(), prior)
        dialog, tabs = self.open_form()
        self.set_move(tabs.widget(0), [b], .125, .375)
        old = self.prepare(dialog).snapshot
        self.action("查找和确认候选对象…").trigger()
        self.assertFalse(self.still_current(old))
        self.assertIsNone(self.review(dialog).snapshot)
        self.assertEqual(self.state(), prior)
        dialog, tabs = self.open_form()
        self.set_move(tabs.widget(0), [b], .125, .375)
        old = self.prepare(dialog).snapshot
        c.select_entities([b])
        c.select_entities([a])
        self.assertFalse(self.still_current(old))
        self.assertIsNone(self.review(dialog).snapshot)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.button(dialog, "Confirm").clicked.emit()
        self.assertEqual(self.state()[:5], prior[:5])
        self.assertEqual(self.state()[-1], prior[-1])

    def test_edit_revision_and_opened_project_refuse_old_confirmation(self):
        c = self.c
        a, b, *_ = self.fixture()
        dialog, tabs = self.open_form()
        self.set_move(tabs.widget(0), [b], .125, .375)
        old = self.prepare(dialog).snapshot
        c.move_entities([a], [.125, 0.], **c.guard())
        self.assertFalse(self.still_current(old))
        self.assertIsNone(self.review(dialog).snapshot)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.assertIn("版本", dialog.findChild(QLabel, "error").text())
        revision = c.document.revision
        self.button(dialog, "Confirm").clicked.emit()
        self.assertEqual(c.document.revision, revision)

        path = self.workspace / "手工保存公开工程.cad.json"
        c.save_project_as(path, **c.guard())
        dialog, tabs = self.open_form()
        self.set_move(tabs.widget(0), [b], .125, .375)
        old = self.prepare(dialog).snapshot
        saved = path.read_bytes()
        c.open_project(path, **c.guard())
        self.assertNotEqual(c.document.id, old["document_id"])
        self.assertFalse(self.still_current(old))
        self.assertIsNone(self.review(dialog).snapshot)
        self.button(dialog, "Confirm").clicked.emit()
        self.assertEqual(c.document.revision, 0)
        self.assertEqual(c.document.selection, ())
        self.assertEqual(path.read_bytes(), saved)

    def test_synchronous_close_during_core_calculation_cannot_apply_or_revoke_new_owner(self):
        c = self.c
        a, b, *_ = self.fixture()
        dialog, tabs = self.open_form()
        self.set_move(tabs.widget(0), [b], .125, .375)
        prior = self.state()
        original = c.preview_edit_transaction
        deferred = []
        def finish_preview(*args, **kwargs):
            value = original(*args, **kwargs)
            deferred.append(value)
            dialog.hide()
            return value
        with patch.object(c, "preview_edit_transaction", side_effect=finish_preview):
            review = self.prepare(dialog)
        self.assertIsNone(review.snapshot)
        self.assertFalse(self.still_current(deferred[0]))
        dialog.show()
        self.assertIsNotNone(self.prepare(dialog).snapshot)
        build = c._build_edit_transaction
        def cancel_confirm(*args, **kwargs):
            value = build(*args, **kwargs)
            dialog.hide()
            return value
        with patch.object(c, "_build_edit_transaction", side_effect=cancel_confirm):
            self.button(dialog, "Confirm").click()
        self.assertEqual(self.state(), prior)
        self.assertIsNone(review.snapshot)
        dialog.show()
        p = self.prepare(dialog).snapshot
        newer = []
        def replacement(*args, **kwargs):
            value = build(*args, **kwargs)
            if not newer:
                newer.append(None)
                newer[-1] = original([move([b], .125, .375)], **c.guard())
                dialog.close()
            return value
        with patch.object(c, "_build_edit_transaction", side_effect=replacement):
            self.button(dialog, "Confirm").click()
        self.assertEqual(self.state(), prior)
        self.assertEqual(p["plan_hash"], newer[0]["plan_hash"])
        self.assertTrue(self.still_current(newer[0]))
        self.assertIsNone(self.window._operation_form)
