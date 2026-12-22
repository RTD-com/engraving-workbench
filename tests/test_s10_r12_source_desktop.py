"""Exercise the actual file menu, guarded Qt forms and MCP contract on synthetic R12 only."""

import asyncio
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QInputDialog, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton,
)

from engraving import r12_source_index, storage
from engraving.desktop import WorkbenchWindow
from engraving.mcp_bridge import make_server
from engraving.r12_source_panel import IMPORT_TITLE, LOOKUP_TITLE
from test_s10_r12_source_index import write_drawing


class DesktopR12SourceTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.path = write_drawing(self.root / "native-r12.dxf", offset=853971.375)
        self.original_bytes = self.path.read_bytes()
        self.sha = sha256(self.original_bytes).hexdigest()
        self.app = QApplication.instance() or QApplication([])
        self.window = WorkbenchWindow(self.root)
        self.commands = self.window.commands
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.close_window)

    def close_window(self):
        if self.window._operation_form is not None:
            self.window._operation_form.reject()
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def action(self, name):
        menu = next(a.menu() for a in self.window.menuBar().actions() if a.text() == "文件")
        return next(a for a in menu.actions() if a.text() == name)

    def import_form(self, filename=None):
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(filename or self.path), "DXF")):
            self.action(IMPORT_TITLE).trigger()
        dialog = self.window._operation_form
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.objectName(), "r12SourceImportDialog")
        return (dialog, dialog.findChild(QCheckBox, "r12SourceImportMm"),
                dialog.findChild(QPushButton, "r12SourceImportInspect"),
                dialog.findChild(QPushButton, "r12SourceImportConfirm"),
                dialog.findChild(QPlainTextEdit, "r12SourceImportReport"))

    def import_confirmed(self):
        _, mm, probe, confirm, _ = self.import_form()
        mm.click()
        probe.click()
        self.assertTrue(confirm.isEnabled())
        confirm.click()
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(self.commands.inspect_r12_source_index(**self.commands.guard())["source_sha256"], self.sha)

    def lookup(self):
        self.action(LOOKUP_TITLE).trigger()
        dialog = self.window._operation_form
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.objectName(), "r12SourceLookupDialog")
        return (dialog, dialog.findChild(QComboBox, "r12SourceLookupInstance"),
                dialog.findChild(QLineEdit, "r12SourceLookupSha"),
                dialog.findChild(QLineEdit, "r12SourceLookupOrdinals"),
                dialog.findChild(QPushButton, "r12SourceLookupQuery"),
                dialog.findChild(QPlainTextEdit, "r12SourceLookupReport"),
                dialog.findChild(QLabel, "r12SourceLookupStatus"))

    def query(self, requested=("4，3, 1, 2", [4, 3, 1, 2])):
        _, instance, digest, order, submit, report, status = self.lookup()
        self.assertIsNone(instance.currentData())
        self.assertEqual((digest.text(), order.text()), ("", ""))
        self.assertFalse(submit.isEnabled())
        instance.setCurrentIndex(1)
        order.setText(requested[0])
        self.assertFalse(submit.isEnabled())
        digest.setText(self.sha.upper())  # PowerShell commonly uses upper-case hexadecimal.
        submit.click()
        self.assertIn(f"已核对 {len(requested[1])} 个原序号", status.text())
        return report.toPlainText()

    def check_mcp(self, report, ordinals, statuses, original_ids):
        c = self.commands
        index = c.inspect_r12_source_index(**c.guard())

        async def read():
            def invoke(ws, name, args):
                return {"ok": True, "result": c.call_local(name, args, ws)}
            with patch("engraving.mcp_bridge.request_tool", side_effect=invoke):
                mcp = make_server(self.root)
                result = await mcp.call_tool("inspect_r12_source_index",
                                             dict(source_id=index["source_id"], source_sha256=self.sha,
                                                  ordinals=ordinals, **c.guard()))
                return result.structured_content["result"]["rows"]

        rows = asyncio.run(read())
        self.assertEqual([row["status"] for row in rows], statuses)
        self.assertEqual([row["original_id"] for row in rows], original_ids)
        self.assertEqual([int(line.split()[0][1:]) for line in report.splitlines() if line.startswith("#")], ordinals)
        self.assertEqual([line.partition("：")[-1] for line in report.splitlines() if line.startswith("原对象 ID：")],
                         original_ids)
        state_label = {"unchanged": "几何未变", "modified": "几何已改", "missing": "原对象已移除"}
        self.assertEqual([line.split()[-1] for line in report.splitlines() if line.startswith("#")],
                         [state_label[s] for s in statuses])
        return rows

    def test_normal_import_and_standard_preflight_remain_unchanged_and_legacy_unknown(self):
        c = self.commands
        with (patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "DXF")),
              patch.object(QInputDialog, "getItem", return_value=("毫米 (mm)", True)) as unit_prompt):
            self.action("导入 DXF").trigger()
        unit_prompt.assert_called_once()
        self.assertEqual(len(c.document.drawing.entities), 7)
        self.assertIsNone(c.document.drawing.r12_source_index)
        old = self.root / "legacy.cad.json"
        c.save_project_as(old, **c.guard())
        self.assertEqual(json.loads(old.read_bytes())["schema_version"], 4)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(old), "工程")):
            self.action("打开工程").trigger()
        dialog, instance, sha, numbers, submit, report, status = self.lookup()
        self.assertIn("原序号未知", status.text())
        self.assertFalse(any(w.isEnabled() for w in (instance, sha, numbers, submit)))
        self.assertTrue(report.isReadOnly())
        self.assertEqual(report.toPlainText(), "")
        dialog.reject()

        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "DXF")):
            self.action("预检 DXF…").trigger()
        dialog = self.window._operation_form
        units = dialog.findChild(QComboBox, "dxfPreflightUnit")
        units.setCurrentIndex(units.findData("mm"))
        dialog.findChild(QPushButton, "dxfPreflightInspect").click()
        confirm = dialog.findChild(QPushButton, "dxfPreflightImport")
        self.assertTrue(confirm.isEnabled())
        confirm.click()
        self.assertIsNone(c.document.drawing.r12_source_index)
        self.assertEqual(len(c.document.drawing.entities), 7)

    def test_opt_in_defaults_off_and_respects_dirty_project_cancel_and_save(self):
        c = self.commands
        c.create_line((6, 2), (8, 4), **c.guard())
        guard, drawing, doc = c.guard(), c.document.drawing, c.document
        dialog, mm, probe, confirm, report = self.import_form()
        self.assertFalse(mm.isChecked())
        self.assertFalse(probe.isEnabled() or confirm.isEnabled())
        self.assertTrue(report.isReadOnly())
        self.assertIn("毫米", report.toPlainText())
        mm.click()
        self.assertFalse(confirm.isEnabled())
        probe.click()
        self.assertTrue(confirm.isEnabled())
        self.assertIn(self.sha, report.toPlainText())
        self.assertEqual(c.guard(), guard)
        mm.click()
        mm.click()
        self.assertFalse(confirm.isEnabled())
        self.assertNotIn(self.sha, report.toPlainText())
        probe.click()

        real_exec, chosen = QMessageBox.exec, []

        def choose_save_or_cancel(choice):
            def exec_(message):
                def click():
                    chosen.append(choice)
                    next(b for b in message.buttons() if b.text() == choice).click()
                QTimer.singleShot(0, click)
                timeout = QTimer(message)
                timeout.setSingleShot(True)
                timeout.timeout.connect(message.reject)
                timeout.start(1000)
                try:
                    return real_exec(message)
                finally:
                    timeout.stop()
            return exec_

        with patch.object(QMessageBox, "exec", choose_save_or_cancel("取消")):
            confirm.click()
        self.assertEqual(chosen, ["取消"])
        self.assertIs(c.document, doc)
        self.assertIs(c.document.drawing, drawing)
        self.assertTrue(c.document.dirty)
        self.assertIs(self.window._operation_form, dialog)

        archive = self.root / "saved-before-import.cad.json"
        with (patch.object(QMessageBox, "exec", choose_save_or_cancel("保存")),
              patch.object(QFileDialog, "getSaveFileName", return_value=(str(archive), "工程"))):
            confirm.click()
        self.assertEqual(chosen, ["取消", "保存"])
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(storage.read_project(archive), drawing)
        self.assertIsNot(c.document, doc)
        self.assertEqual(c.document.drawing.r12_source_index.source_sha256, self.sha)
        self.assertEqual(self.path.read_bytes(), self.original_bytes)

    def test_mixed_paper_newer_dxf_and_oversize_never_offer_confirmation(self):
        c = self.commands
        c.create_line((6, 2), (8, 4), **c.guard())
        doc, drawing, guard = c.document, c.document.drawing, c.guard()
        for name in ("insert", "paper", "r2000", "oversize"):
            with self.subTest(name=name):
                file = self.root / (name + ".dxf")
                dxf = ezdxf.new("R2000" if name == "r2000" else "R12", units=4)
                model = dxf.modelspace()
                model.add_line((1, 1), (2, 2))
                if name == "insert":
                    b = dxf.blocks.new(name="B")
                    b.add_line((4, 4), (5, 5))
                    model.add_blockref("B", (10, 11))
                if name == "paper":
                    dxf.paperspace().add_circle((8, 9), 2)
                dxf.saveas(file)
                if name == "oversize":
                    with file.open("ab") as stream:
                        stream.truncate(r12_source_index.MAX_BYTES + 1)
                dialog, mm, probe, confirm, report = self.import_form(file)
                mm.click()
                with patch.object(self.window, "_permit_replace") as replace:
                    probe.click()
                    confirm.click()
                replace.assert_not_called()
                self.assertFalse(confirm.isEnabled())
                self.assertIn("未通过原序号预检", report.toPlainText())
                self.assertIs(c.document, doc)
                self.assertIs(c.document.drawing, drawing)
                self.assertEqual(c.guard(), guard)
                dialog.reject()

    def test_file_replacement_before_or_during_save_keeps_the_original_project(self):
        c = self.commands
        dialog, mm, probe, confirm, report = self.import_form()
        mm.click()
        probe.click()
        history = c.document
        altered = b"999\nsame shape but different bytes\n" + self.original_bytes
        self.path.write_bytes(altered)
        with patch.object(self.window, "_permit_replace") as permit:
            confirm.click()
        permit.assert_not_called()
        self.assertIn("DXF_SOURCE_CHANGED", report.toPlainText())
        self.assertFalse(confirm.isEnabled())
        self.assertIs(c.document, history)

        self.path.write_bytes(self.original_bytes)
        probe.click()

        def change_during_prompt():
            with self.path.open("ab") as stream:
                stream.truncate(r12_source_index.MAX_BYTES + 1)
            return True

        with patch.object(self.window, "_permit_replace", side_effect=change_during_prompt):
            confirm.click()
        self.assertIn("超过预检字节上限", report.toPlainText())
        self.assertIs(c.document, history)
        self.assertFalse(confirm.isEnabled())
        self.path.write_bytes(self.original_bytes)
        probe.click()

        def reset_during_prompt():
            mm.click()
            mm.click()
            return True

        with patch.object(self.window, "_permit_replace", side_effect=reset_during_prompt):
            confirm.click()
        self.assertIs(c.document, history)
        self.assertFalse(confirm.isEnabled())
        self.assertNotIn(self.sha, report.toPlainText())
        dialog.reject()

    def test_duplicates_follow_original_ids_across_join_undo_save_and_reopen(self):
        self.import_confirmed()
        c = self.commands
        ids = [e.id for e in c.document.drawing.entities]
        wanted = [4, 3, 1, 2]
        expected_ids = [ids[n - 1] for n in wanted]
        before = self.query()
        rows = self.check_mcp(before, wanted, ["unchanged"] * 4, expected_ids)
        self.assertEqual(rows[0]["geometry_sha256"], rows[1]["geometry_sha256"])
        self.assertNotEqual(rows[0]["original_id"], rows[1]["original_id"])
        self.assertEqual(c.document.selection, ())

        join = {"operation": "join", "entity_ids": ids[:2]}
        if hasattr(c, "preview_contour_repair"):
            ticket = c.preview_contour_repair(join, **c.guard())
            c.confirm_contour_repair(join, ticket["confirmation_token"], **c.guard())
        else:
            c.join_contours(ids[:2], **c.guard())
        self.assertEqual(c.document.drawing.entities[2].id, ids[3])  # Current row 3 is original row 4.
        guard, drawing, selected = c.guard(), c.document.drawing, c.document.selection
        after = self.query()
        self.check_mcp(after, wanted, ["unchanged", "unchanged", "modified", "missing"], expected_ids)
        self.assertIs(c.document.drawing, drawing)
        self.assertEqual(c.guard(), guard)
        self.assertEqual(c.document.selection, selected)
        if hasattr(c, "set_contour_roles"):
            self.assertEqual(drawing.contour_roles, ())
        self.assertEqual(drawing.cam_operations, ())

        c.undo(**c.guard())
        self.assertEqual(self.query(), before)
        c.redo(**c.guard())
        archive = self.root / "reopened.cad.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(archive), "工程")):
            self.action("另存为").trigger()
        self.assertEqual(json.loads(archive.read_bytes())["schema_version"], 22)
        self.path.unlink()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(archive), "工程")):
            self.action("打开工程").trigger()
        with patch.object(storage, "read_dxf", side_effect=AssertionError("lookup must not reopen the original")):
            self.assertEqual(self.query(), after)
        self.check_mcp(after, wanted, ["unchanged", "unchanged", "modified", "missing"], expected_ids)

    def test_field_edits_clear_old_rows_and_invalid_or_wrong_hash_never_returns_any(self):
        self.import_confirmed()
        c = self.commands
        guard, drawing = c.guard(), c.document.drawing
        _, instance, sha, numbers, submit, report, status = self.lookup()
        sha.setText(self.sha)
        numbers.setText("2,1")
        self.assertFalse(submit.isEnabled())
        instance.setCurrentIndex(1)
        submit.click()
        self.assertIn("#2", report.toPlainText())
        wrong = sha256(b"999\nsame geometry\n" + self.original_bytes).hexdigest()
        for digest, error in ((wrong, "R12_SOURCE_MISMATCH"), (self.sha + "0", "INVALID_ARGUMENT"),
                              (self.sha + " ", "INVALID_ARGUMENT"), ("g" * 64, "INVALID_ARGUMENT")):
            sha.setText(digest)
            self.assertEqual(report.toPlainText(), "")
            submit.click()
            self.assertEqual(report.toPlainText(), "")
            self.assertIn(error, status.text())
        sha.setText(self.sha)
        submit.click()
        instance.setCurrentIndex(0)
        self.assertEqual(report.toPlainText(), "")
        self.assertFalse(submit.isEnabled())
        instance.setCurrentIndex(1)
        for text in ("1,1", "0", "2-4", "1,8", "1,", ",".join(map(str, range(1, 34)))):
            with self.subTest(text=text):
                numbers.setText(text)
                submit.click()
                self.assertEqual(report.toPlainText(), "")
                self.assertIn("INVALID_ARGUMENT", status.text())
        self.assertEqual(c.guard(), guard)
        self.assertIs(c.document.drawing, drawing)
        self.assertEqual(c.document.selection, ())

    def test_32_explicit_rows_are_returned_in_input_order_but_33_are_rejected(self):
        file = ezdxf.new("R12")
        for i in range(36):
            file.modelspace().add_line((i * 3, 1), (i * 3 + 1, 2))
        file.saveas(self.path)
        self.sha = sha256(self.path.read_bytes()).hexdigest()
        self.import_confirmed()
        wanted = list(range(34, 2, -1))
        c = self.commands
        ids = [c.document.drawing.entities[n - 1].id for n in wanted]
        report = self.query((", ".join(map(str, wanted)), wanted))
        self.check_mcp(report, wanted, ["unchanged"] * 32, ids)

        dialog = self.window._operation_form
        numbers = dialog.findChild(QLineEdit, "r12SourceLookupOrdinals")
        numbers.setText(numbers.text() + ", 2")
        dialog.findChild(QPushButton, "r12SourceLookupQuery").click()
        self.assertEqual(dialog.findChild(QPlainTextEdit, "r12SourceLookupReport").toPlainText(), "")
        self.assertIn("INVALID_ARGUMENT", dialog.findChild(QLabel, "r12SourceLookupStatus").text())

    def test_edit_selection_aba_reimport_and_command_switch_do_not_leave_stale_rows(self):
        c = self.commands
        self.import_confirmed()
        first_source = c.inspect_r12_source_index(**c.guard())["source_id"]
        self.query()
        dialog = self.window._operation_form
        report = dialog.findChild(QPlainTextEdit, "r12SourceLookupReport")
        submit = dialog.findChild(QPushButton, "r12SourceLookupQuery")
        self.assertTrue(report.toPlainText())

        c.select_entities([c.document.drawing.entities[2].id])
        c.select_entities([])
        self.assertEqual(report.toPlainText(), "")
        self.assertFalse(submit.isEnabled())
        self.query()
        dialog = self.window._operation_form
        report = dialog.findChild(QPlainTextEdit, "r12SourceLookupReport")
        self.action(LOOKUP_TITLE).trigger()
        self.assertEqual(report.toPlainText(), "")
        self.assertTrue(dialog.isHidden())
        self.import_confirmed()
        self.assertNotEqual(first_source, c.inspect_r12_source_index(**c.guard())["source_id"])

        _, instance, sha, numbers, submit, report, _ = self.lookup()
        instance.setCurrentIndex(1)
        sha.setText(self.sha)
        numbers.setText("1")
        actual = c.inspect_r12_source_index

        def late(*args, **kwargs):
            value = actual(*args, **kwargs)
            sha.setText("0" * 64)
            sha.setText(self.sha)
            return value

        with patch.object(c, "inspect_r12_source_index", side_effect=late):
            submit.click()
        self.assertEqual(report.toPlainText(), "")
        submit.click()  # A fresh click can return a fresh result for the exact same inputs.
        self.assertIn("#1", report.toPlainText())

    def test_guarded_import_discards_selection_changes_even_with_same_revision(self):
        self.import_confirmed()
        c = self.commands
        doc, guard = c.document, c.guard()
        dialog, mm, probe, confirm, report = self.import_form()
        mm.click()
        probe.click()
        self.assertTrue(confirm.isEnabled())
        c.select_entities([doc.drawing.entities[1].id])
        c.select_entities([])
        self.assertEqual(guard, c.guard())
        self.assertFalse(probe.isEnabled() or confirm.isEnabled())
        self.assertNotIn(self.sha, report.toPlainText())
        self.assertIs(c.document, doc)
        dialog.reject()


if __name__ == "__main__":
    unittest.main()
