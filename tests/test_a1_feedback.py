"""A117 synthetic local acceptance; no external files, accounts or actual devices."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QTabWidget)

from engraving.chinese_drawing_panel import ChineseDrawingPanel
from engraving.chinese_edit_panel import ChineseTaskPanel
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.handoff_context import context_arguments
from engraving.help_panel import FeedbackLabel
from engraving.help_topics import TOPICS, FieldProblem, feedback


SECRET = "synthetic-secret-token-A117-98354"
PRIVATE = r"D:\private\synthetic-customer\example.jdp"
UNC = r"\\privatehost\client-data\example.cad.json"
POSIX = "/private/materials/synthetic-customer.jdp"
BLOB = f"{SECRET} Authorization: Bearer {SECRET} {PRIVATE} {UNC} {POSIX} https://private.invalid/model"


class FeedbackDataTests(unittest.TestCase):
    def test_allowlist_no_raw_message_or_unrecognized_code_in_new_guidance(self):
        for issue in (WorkbenchError(SECRET, BLOB), WorkbenchError("INVALID_ARGUMENT", BLOB),
                      WorkbenchError("APP_TIMEOUT", BLOB), WorkbenchError("LOCAL_CONFIRMATION_REQUIRED", BLOB),
                      ValueError(BLOB), RuntimeError(BLOB)):
            with self.subTest(type=type(issue)):
                report = feedback(issue)
                for text in (report.text(), report.diagnostic()):
                    for private in (SECRET, PRIVATE, UNC, POSIX, "Authorization:", "private.invalid"):
                        self.assertNotIn(private, text)
                    self.assertIn("下一步", text)
                    self.assertIn(report.code, text)
        unknown = feedback(WorkbenchError(SECRET, BLOB), SECRET, field=SECRET)
        self.assertEqual(unknown.code, "UNKNOWN")
        self.assertEqual(unknown.stage, "桌面操作")
        self.assertEqual(unknown.field, "")

    def test_safe_step_and_exact_field_without_value_or_unbounded_row(self):
        error = FieldProblem("INVALID_EDIT_PLAN", BLOB, object(), "delta_y", step=2)
        report = feedback(error, "edit")
        self.assertIn("步骤 2", report.text())
        self.assertIn("Y 轴位移", report.diagnostic())
        self.assertNotIn(SECRET, report.diagnostic())
        report = feedback(WorkbenchError("UNREPRESENTABLE_EDIT", f"步骤 2：{BLOB}"), "chinese")
        self.assertIn("步骤 2", report.text())
        self.assertNotIn(SECRET, report.diagnostic())
        for issue in (FieldProblem("INVALID_ARGUMENT", BLOB, object(), SECRET, step=True, row=10_000_000),
                      WorkbenchError("UNKNOWN_ID", f"步骤 2：{BLOB}")):
            report = feedback(issue, "edit")
            self.assertIsNone(report.step)
            self.assertIsNone(report.row)
            self.assertEqual(report.field, "")

    def test_connect_local_confirmation_stale_impact_recovery_have_distinct_actions(self):
        for code, phrase in (("APP_TIMEOUT", "不自动重放"), ("LOCAL_CONFIRMATION_REQUIRED", "本机"),
                             ("STALE_DOCUMENT", "重新读取"), ("OPERATION_GRID_CHANGED", "另行"),
                             ("RECOVERY_COPY_READBACK", "不再次覆盖"), ("UNIT_REQUIRED", "不猜单位")):
            self.assertIn(phrase, feedback(WorkbenchError(code, BLOB)).text())
        committed = feedback(WorkbenchError("TASK_RESULT_UNAVAILABLE", BLOB), "confirm", readback_unknown=True)
        self.assertIn("已提交，但当前无法复核", committed.text())
        self.assertIn("不重放", committed.diagnostic())
        self.assertIn("不等于", TOPICS["bridge"].advice)
        self.assertIn("不覆盖原件，不自动打开", TOPICS["files"].advice)
        point = feedback(WorkbenchError("INVALID_ARGUMENT", BLOB), "point", field="point")
        self.assertIn("mm/度", point.text())
        self.assertIn("上一点", point.text())


class FeedbackDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "sentinel.txt").write_bytes(b"synthetic baseline")
        self.w = WorkbenchWindow(self.workspace)
        self.c = self.w.commands
        self.w.resize(1280, 820)
        self.w.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.w.hide()
        self.w.deleteLater()
        self.app.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def action(self, entry):
        hits = [a for a in self.w.actions() if a.property("catalogEntryId") == entry]
        self.assertEqual(len(hits), 1, entry)
        return hits[0]

    def state(self):
        d = self.c.document
        return (d, d.drawing, d.revision, d.selection, d.selection_epoch, tuple(d._history), d._index,
                d._saved, self.c._edit_transaction_ticket, self.w.canvas.pick_generation,
                self.w._operation_form, self.w._operation_context,
                tuple((p.name, p.read_bytes()) for p in sorted(self.workspace.iterdir()) if p.is_file()))

    def assert_private_free(self, text):
        for private in (SECRET, PRIVATE, UNC, POSIX, "Authorization:", str(self.workspace),
                        self.c.document.id, "private.invalid"):
            self.assertNotIn(private, text)

    def test_help_is_catalogued_and_only_locates_current_menu_without_dispatch(self):
        data = self.w.command_catalog()
        self.assertFalse(data["problems"])
        self.assertEqual(data["desktop"]["view.help"]["effect"], "read")
        self.assertFalse(data["desktop"]["view.help"]["mcp"])
        self.action("draw.line.mouse").trigger()
        self.app.processEvents()
        self.assertTrue(self.w.canvas.picking)
        before = self.state()
        viewport = self.w.canvas.viewport().size()
        with patch.object(self.c, "call_local", side_effect=AssertionError("unexpected bridge call")), \
                patch.object(self.c, "create_circle", side_effect=AssertionError("unexpected edit")):
            self.action("view.help").trigger()
            dialog = self.w.findChild(QDialog, "workbenchHelpDialog")
            self.assertTrue(dialog.isVisible())
            self.assertFalse(dialog.isModal())
            topics = dialog.findChild(QListWidget, "helpTopics")
            topics.setCurrentRow(list(TOPICS).index("points"))
            self.assertIn("mm/度", dialog.findChild(QPlainTextEdit, "helpDetails").toPlainText())
            entries = dialog.findChild(QListWidget, "helpEntries")
            self.assertGreater(entries.count(), 0)
            entries.setCurrentRow(1)
            self.assertTrue(dialog.findChild(QPushButton, "helpLocateMenu").isEnabled())
            dialog.findChild(QPushButton, "helpLocateMenu").click()
        for action in self.w.menuBar().actions():
            if action.menu() is not None:
                action.menu().hide()
        self.app.processEvents()
        self.assertEqual(self.state(), before)
        self.assertEqual(self.w.canvas.viewport().size(), viewport)

    def test_recovery_help_only_locates_actual_entry(self):
        before = self.state()
        self.action("view.help").trigger()
        dialog = self.w.findChild(QDialog, "workbenchHelpDialog")
        dialog.findChild(QListWidget, "helpTopics").setCurrentRow(list(TOPICS).index("files"))
        entries = dialog.findChild(QListWidget, "helpEntries")
        matches = [i for i in range(entries.count()) if "查看工程恢复副本" in entries.item(i).text()]
        self.assertEqual(len(matches), 1)
        entries.setCurrentRow(matches[0])
        with patch.object(self.w, "open_recovery_review", side_effect=AssertionError("not a recovery action")):
            dialog.findChild(QPushButton, "helpLocateMenu").click()
        for action in self.w.menuBar().actions():
            if action.menu() is not None:
                action.menu().hide()
        self.assertEqual(self.state(), before)

    def test_generic_numeric_field_correction_and_copy_are_not_an_edit(self):
        self.action("draw.circle.form").trigger()
        dialog = self.w._operation_form
        fields = dialog.findChildren(QLineEdit)
        field = fields[-1]
        field.setText(SECRET)
        before = self.state()
        accept = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        accept.click()
        error = dialog.findChild(FeedbackLabel, "error")
        self.assertIn("INVALID_ARGUMENT", error.text())
        self.assert_private_free(error.text())
        clipboard = QApplication.clipboard()
        clipboard.setText("synthetic initial clipboard")
        error.correct.click()
        self.app.processEvents()
        self.assertIs(dialog.focusWidget(), field)
        self.assertEqual(field.text(), SECRET)
        self.assertEqual(clipboard.text(), "synthetic initial clipboard")
        error.copy.click()
        self.assert_private_free(clipboard.text())
        self.assertIn("数值字段", clipboard.text())
        self.assertEqual(self.state(), before)
        field.setText("6")
        self.assertFalse(error.copy.isEnabled())
        self.assertFalse(error.correct.isEnabled())
        self.assertEqual(self.c.document.revision, before[2])
        accept.click()
        self.assertEqual(self.c.document.revision, before[2] + 1)
        self.assertEqual(len(self.c.document.drawing.entities), 1)

    def test_stale_numeric_error_does_not_refocus_or_copy_old_report(self):
        self.action("draw.circle.form").trigger()
        dialog = self.w._operation_form
        field = dialog.findChildren(QLineEdit)[-1]
        field.setText(SECRET)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        error = dialog.findChild(FeedbackLabel, "error")
        clipboard = QApplication.clipboard()
        clipboard.setText("sentinel clipboard")
        field.setText("5")
        error.correct.clicked.emit()
        error.copy.clicked.emit()
        self.assertEqual(clipboard.text(), "sentinel clipboard")
        self.assertIsNone(error.report)
        self.assertFalse(self.c.document.drawing.entities)

    def test_exact_point_failure_keeps_picker_and_modal_safe_copy(self):
        self.action("draw.line.mouse").trigger()
        before = self.state()
        point = self.w.findChild(QPushButton, "enterCanvasPoint")
        clipboard = QApplication.clipboard()
        clipboard.setText("initial clipboard")

        def message(box):
            self.assertIn("mm/度", box.text())
            self.assert_private_free(box.text())
            self.assertEqual(clipboard.text(), "initial clipboard")
            copy = next(b for b in box.buttons() if b.text() == "复制诊断")
            self.assertFalse(copy.autoDefault())
            copy.click()
            return 0

        with patch.object(QInputDialog, "getText", return_value=("@1,2", True)), \
                patch.object(QMessageBox, "exec", message):
            point.click()
        self.assertEqual(self.state(), before)
        self.assertIn("精确点输入", clipboard.text())
        with patch.object(QInputDialog, "getText", return_value=("1,2", True)):
            point.click()
        with patch.object(QInputDialog, "getText", return_value=("3,4", True)):
            self.w.findChild(QPushButton, "enterCanvasPoint").click()
        self.assertEqual(len(self.c.document.drawing.entities), 1)

    def test_s29_bad_second_step_can_locate_and_correct_without_partial_edit(self):
        c = self.c
        a = c.create_circle((1, 2), 2, **c.guard())["entity_id"]
        b = c.create_circle((11, 4), 1.5, **c.guard())["entity_id"]
        self.action("edit.transaction").trigger()
        dialog = self.w._operation_form
        tabs = dialog.findChild(QTabWidget, "editTransactionSteps")

        def step(index, key, dy):
            form = tabs.widget(index)
            form.operation.setCurrentIndex(form.operation.findData("move_entities"))
            form.ids.setPlainText(key)
            form.dx.setText("2")
            form.dy.setText(dy)
            return form

        step(0, a, "0")
        dialog.findChild(QPushButton, "editTransactionAddStep").click()
        bad = step(1, b, SECRET)
        tabs.setCurrentIndex(0)
        before = self.state()
        prepare = dialog.findChild(QPushButton, "editTransactionPrepare")
        prepare.click()
        error = dialog.findChild(FeedbackLabel, "error")
        self.assertIn("步骤 2", error.text())
        self.assertIn("Y 轴位移", error.text())
        self.assert_private_free(error.text())
        error.correct.click()
        self.app.processEvents()
        self.assertEqual(tabs.currentIndex(), 1)
        self.assertIs(dialog.focusWidget(), bad.dy)
        error.copy.click()
        self.assert_private_free(QApplication.clipboard().text())
        self.assertNotIn(a, QApplication.clipboard().text())
        self.assertNotIn(b, QApplication.clipboard().text())
        self.assertEqual(self.state(), before)
        self.assertFalse(dialog.findChild(QPushButton, "editTransactionConfirm").isEnabled())
        bad.dy.setText("1")
        self.assertFalse(error.copy.isEnabled())
        prepare.click()
        self.assertEqual(c.document.revision, before[2])
        dialog.findChild(QPushButton, "editTransactionConfirm").click()
        self.assertEqual(c.document.revision, before[2] + 1)

    def test_handoff_and_impact_read_errors_copy_only_safe_local_categories(self):
        before = self.state()
        self.w.set_bridge_ready(True)
        for entry, method, dialog_name in (
                ("view.handoff_review", "read_handoff_context", "handoffReview"),
                ("view.operation_impact", "read_operation_impact", "operationImpactReview")):
            with patch.object(self.c, method, side_effect=WorkbenchError("STALE_DOCUMENT", BLOB)):
                self.action(entry).trigger()
                panel = self.w.findChild(QDialog, dialog_name)
                self.assertIsNotNone(panel)
                self.assertIn("STALE_DOCUMENT", panel.summary.text())
                self.assert_private_free(panel.summary.text())
                panel.summary.copy.click()
                self.assert_private_free(QApplication.clipboard().text())
                self.assertIn("重新读取", QApplication.clipboard().text())
                panel.hide()
                self.assertFalse(panel.summary.copy.isEnabled())
        self.assertEqual(self.state(), before)

    def test_help_does_not_consume_managed_external_ticket(self):
        c = self.c
        key = c.create_circle((1, 3), 2, **c.guard())["entity_id"]
        c.select_entities([key])
        self.w.set_bridge_ready(True)
        ctx = context_arguments(c.call_local("get_document", {"review_selection": True}, self.workspace))
        steps = [{"operation": "move_entities", "entity_ids": [key], "delta_mm": [1, 0]}]
        intent = c.call_local("validate_edit_intent", {"steps": steps, "units": "mm", **ctx}, self.workspace)
        p = c.call_local("preview_edit_transaction",
            {"steps": intent["steps"], **c.guard(),
             "handoff": {"expected_workspace_key": ctx["expected_workspace_key"],
                         "expected_selection_epoch": ctx["expected_selection_epoch"],
                         "units": "mm", "intent_hash": intent["intent_hash"]}}, self.workspace)
        before = self.state()
        self.action("view.help").trigger()
        dialog = self.w.findChild(QDialog, "workbenchHelpDialog")
        dialog.findChild(QListWidget, "helpTopics").setCurrentRow(list(TOPICS).index("handoff"))
        self.assertIn("不能代替本机", dialog.findChild(QPlainTextEdit, "helpDetails").toPlainText())
        dialog.reject()
        self.assertEqual(self.state(), before)
        with self.assertRaises(WorkbenchError) as e:
            c.confirm_edit_transaction(p["preview_id"], p["plan_hash"], p["document_id"], p["revision"],
                                       p["selection_epoch"], True)
        self.assertEqual(e.exception.code, "LOCAL_CONFIRMATION_REQUIRED")
        self.assertEqual(self.state(), before)

    def test_chinese_drawing_and_edit_correction_keep_input_private_and_confirm_separate(self):
        self.action("draw.chinese").trigger()
        dialog = self.w._operation_form
        ui = dialog.findChild(ChineseDrawingPanel)
        before = self.state()
        ui.task.setPlainText(SECRET)
        ui.preview_button.click()
        self.assertIn("INVALID_CHINESE_DRAWING_TASK", ui.error.text())
        ui.error.correct.click()
        self.assertIs(dialog.focusWidget(), ui.task)
        ui.error.copy.click()
        self.assert_private_free(QApplication.clipboard().text())
        self.assertEqual(self.state(), before)
        ui.task.setPlainText("在图层「0」画圆，圆心 X3毫米，Y4毫米，半径 2毫米")
        ui.preview_button.click()
        self.assertEqual(self.c.document.revision, before[2])
        ui.confirm_button.click()
        self.assertEqual(self.c.document.revision, before[2] + 1)
        key = self.c.document.drawing.entities[0].id
        self.action("edit.chinese").trigger()
        dialog = self.w._operation_form
        edit = dialog.findChild(ChineseTaskPanel)
        edit.task.setPlainText(SECRET)
        edit.resolve_button.click()
        self.assertIn("INVALID_CHINESE_TASK", edit.error.text())
        edit.error.copy.click()
        self.assert_private_free(QApplication.clipboard().text())
        edit.task.setPlainText(f"把对象「{key}」平移 X1毫米，Y0毫米")
        edit.resolve_button.click()
        edit.preview_button.click()
        self.assertEqual(self.c.document.revision, before[2] + 1)
        self.assertTrue(edit.confirm_button.isEnabled())
        edit.confirm_button.click()
        self.assertEqual(self.c.document.revision, before[2] + 2)
