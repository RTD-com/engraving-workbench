"""A-102: public, synthetic project-lifecycle cases for local execution."""

import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from engraving import storage
from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import Drawing, WorkbenchError
from engraving.geometry import Line


class ProjectLifetimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.c = Commands()

    def line(self, dx=0):
        return self.c.create_line((1 + dx, -5), (7 + dx, 3), **self.c.guard())["entity_id"]

    def test_blank_import_save_as_reopen_history_and_source_are_distinct(self):
        source = self.root / "two-points.dxf"
        author = Commands()
        author.create_line((-9, 2), (5, 13), **author.guard())
        author.export_dxf(source, **author.guard())
        original = source.read_bytes()
        empty = self.c.document
        self.assertIsNone(empty.project_path)
        self.assertFalse(empty.dirty)
        self.c.call_local("import_dxf", dict(path=source.name, source_unit="mm", **self.c.guard()), self.root)
        imported = self.c.document
        self.assertIsNot(imported, empty)
        self.assertEqual((imported.source_path, imported.project_path, imported.dirty), (source, None, False))
        self.line()
        edited = imported.drawing
        saved = self.root / "my-project.cad.json"
        self.c.call_local("save_project_as", dict(path=saved.name, **self.c.guard()), self.root)
        self.assertIs(self.c.document, imported)
        self.assertEqual((imported.project_path, imported.dirty, imported.can_undo), (saved, False, True))
        self.c.undo(**self.c.guard())
        self.assertTrue(imported.dirty)
        self.assertTrue(imported.can_redo)
        with self.assertRaises(WorkbenchError) as exc:
            self.c.call_local("open_project", dict(path=saved.name, **self.c.guard()), self.root)
        self.assertEqual(exc.exception.code, "UNSAVED_CHANGES")
        self.c.redo(**self.c.guard())
        self.assertFalse(imported.dirty)
        self.c.call_local("open_project", dict(path=saved.name, **self.c.guard()), self.root)
        opened = self.c.document
        self.assertIsNot(opened, imported)
        self.assertEqual((opened.drawing, opened.project_path, opened.revision), (edited, saved, 0))
        self.assertEqual((opened.dirty, opened.can_undo, opened.can_redo, opened.selection), (False, False, False, ()))
        self.assertEqual(source.read_bytes(), original)
        for remote_name in ("new_blank_project", "save_current_project", "close_window"):
            with self.subTest(remote=remote_name), self.assertRaises(WorkbenchError) as exc:
                self.c.call_local(remote_name, {}, self.root)
            self.assertEqual(exc.exception.code, "UNKNOWN_TOOL")

    def test_replacement_rechecks_after_read_and_preserves_even_an_edit_undo_during_io(self):
        cases = (
            ("open_project", "engraving.storage.read_project", "input.cad.json"),
            ("import_dxf", "engraving.storage.read_dxf", "input.dxf"),
            ("import_jdp", "engraving.jdp.read_jdp", "input.jdp"),
            ("import_jdp_design_only", "engraving.jdp_sections.read_jdp_design_only", "input.jdp"),
        )
        for operation, reader, filename in cases:
            for nested in ("edit", "edit_then_undo", "new_at_same_revision"):
                with self.subTest(operation=operation, nested=nested):
                    self.c = Commands()
                    initial, guard = self.c.document, self.c.guard()

                    def read(*args, **kwargs):
                        if nested == "new_at_same_revision":
                            self.c.new_blank_project(**guard)
                        else:
                            self.line()
                            if nested == "edit_then_undo":
                                self.c.undo(**self.c.guard())
                        return (Drawing(), {}) if operation == "import_jdp_design_only" else Drawing()

                    with patch(reader, side_effect=read), self.assertRaises(WorkbenchError) as exc:
                        getattr(self.c, operation)(self.root / filename, **guard)
                    self.assertEqual(exc.exception.code, "STALE_DOCUMENT")
                    if nested == "new_at_same_revision":
                        self.assertIsNot(self.c.document, initial)
                        self.assertIsNone(self.c.document.source_path)
                        self.assertEqual(self.c.document.revision, 0)
                    else:
                        self.assertIs(self.c.document, initial)
                        self.assertEqual(self.c.document.dirty, nested == "edit")
                        self.assertEqual(self.c.document.can_redo, nested == "edit_then_undo")
                        if nested == "edit":
                            self.assertEqual(self.c.document.drawing.entities[0].geometry, Line((1, -5), (7, 3)))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_read_only_current_is_not_replaced_and_save_as_is_a_new_editable_copy(self):
        path = self.root / "original.cad.json"
        self.line()
        self.c.save_project_as(path, **self.c.guard())
        reference = path.read_bytes()
        before_mode = stat.S_IMODE(path.stat().st_mode)
        path.chmod(stat.S_IREAD)
        self.addCleanup(path.chmod, before_mode)
        self.line(8)
        before = self.c.get_document()
        with self.assertRaises(WorkbenchError) as exc:
            self.c.save_current_project()
        self.assertEqual(exc.exception.code, "READ_ONLY_PROJECT")
        self.assertEqual(self.c.get_document(), before)
        self.assertEqual(path.read_bytes(), reference)
        copy = self.root / "copy.cad.json"
        self.c.save_project_as(copy, **self.c.guard())
        self.assertEqual(storage.read_project(copy), self.c.document.drawing)
        self.assertEqual(self.c.document.project_path, copy)
        self.assertFalse(self.c.document.dirty)
        self.assertTrue(self.c.document.can_undo)
        self.assertEqual(path.read_bytes(), reference)

    def test_interrupt_or_late_edit_does_not_publish_partial_save_or_rebind_history(self):
        path = self.root / "checkpoint.cad.json"
        self.line()
        self.c.save_project_as(path, **self.c.guard())
        saved = path.read_bytes()
        self.line(8)
        for in_place in (False, True):
            for mode in ("io_failure", "late_edit", "late_edit_and_undo"):
                with self.subTest(in_place=in_place, mode=mode):
                    doc, before = self.c.document, self.c.get_document()
                    drawing, selection = doc.drawing, doc.selection
                    saved_path = self.root / "never-published.cad.json"

                    def interleave(fd):
                        if mode == "io_failure":
                            raise OSError("synthetic interrupted flush")
                        self.line(20)
                        if mode == "late_edit_and_undo":
                            self.c.undo(**self.c.guard())

                    with patch("engraving.storage.os.fsync", side_effect=interleave), self.assertRaises(WorkbenchError) as exc:
                        if in_place:
                            self.c.save_current_project()
                        else:
                            self.c.save_project_as(saved_path, **self.c.guard())
                    self.assertEqual(exc.exception.code, "IO_ERROR" if mode == "io_failure" else "STALE_DOCUMENT")
                    self.assertIs(self.c.document, doc)
                    self.assertTrue(doc.dirty)
                    self.assertEqual(doc.project_path, path)
                    if mode == "io_failure":
                        self.assertEqual(self.c.get_document(), before)
                        self.assertEqual(doc.selection, selection)
                    elif mode == "late_edit_and_undo":
                        self.assertIs(doc.drawing, drawing)
                        self.assertTrue(doc.can_redo)
                    else:
                        self.assertEqual(doc.drawing.entities[-1].geometry, Line((21, -5), (27, 3)))
                    self.assertEqual(path.read_bytes(), saved)
                    self.assertEqual(set(self.root.iterdir()), {path})


class DesktopProjectLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.w = WorkbenchWindow(self.root)
        self.c = self.w.commands
        self.w.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.w.hide()
        self.w.deleteLater()
        self.app.processEvents()

    def action(self, title):
        next(a for a in self.w.actions() if a.text() == title).trigger()

    def line(self, x=0):
        return self.c.create_line((x, 2), (x + 3, 9), **self.c.guard())["entity_id"]

    def test_dirty_cancel_at_each_actual_file_entry_keeps_file_document_history_and_picker(self):
        self.line()
        saved = self.root / "prior.cad.json"
        self.c.save_project_as(saved, **self.c.guard())
        old_bytes = saved.read_bytes()
        self.line(4)
        self.line(8)
        self.c.undo(**self.c.guard())  # one persisted checkpoint, one dirty edit and one redo
        self.action("鼠标画直线")
        original, state = self.c.document, self.c.get_document()
        drawing, selected, callback = original.drawing, original.selection, self.w.canvas._pick_callback
        self.assertIsNotNone(callback)
        titles = ("新建工程", "打开工程", "导入 DXF", "导入 JDP 5.21", "JDP 5.21：仅导入二维设计…", "退出工作台")
        for title in titles:
            with self.subTest(title=title):
                # Observe the real Qt button policy. Closing the box without choosing
                # a button must behave as Cancel, not as Save or Discard.
                seen = []
                def dismiss(box):
                    choices = {b.text(): b for b in box.buttons()}
                    seen.append((set(choices), box.defaultButton() is choices["取消"],
                                 box.escapeButton() is choices["取消"]))
                    return 0
                with (patch.object(QMessageBox, "exec", new=dismiss),
                      patch.object(QFileDialog, "getOpenFileName", side_effect=AssertionError("not permitted")),
                      patch.object(QFileDialog, "getSaveFileName", side_effect=AssertionError("not permitted"))):
                    self.action(title)
                expected = {"取消", "保存"} | ({"不保存并新建"} if title == "新建工程" else set())
                self.assertEqual(seen, [(expected, True, True)])
                self.assertIs(self.c.document, original)
                self.assertIs(original.drawing, drawing)
                self.assertEqual(self.c.get_document(), state)
                self.assertEqual(original.selection, selected)
                self.assertTrue(original.can_redo)
                self.assertIs(self.w.canvas._pick_callback, callback)
                self.assertTrue(self.w.isVisible())
                self.assertEqual({p: p.read_bytes() for p in self.root.iterdir()}, {saved: old_bytes})

    def test_cancelled_chooser_and_failed_read_keep_tool_successful_open_retires_it(self):
        author = Commands()
        key = author.create_line((-7, 9), (6, 11), **author.guard())["entity_id"]
        path = self.root / "target.cad.json"
        author.save_project_as(path, **author.guard())
        invalid = self.root / "invalid.cad.json"
        invalid.write_text("not a project", encoding="utf-8")
        self.action("鼠标画直线")
        old, callback = self.c.document, self.w.canvas._pick_callback
        with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")):
            self.action("打开工程")
        with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
            self.action("另存为")
        with (patch.object(QFileDialog, "getOpenFileName", return_value=(str(invalid), "")),
              patch.object(self.w, "show_error") as error):
            self.action("打开工程")
        self.assertTrue(error.called)
        self.assertIs(self.c.document, old)
        self.assertIsNone(old.project_path)
        self.assertIs(self.w.canvas._pick_callback, callback)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            self.action("打开工程")
        self.assertIsNot(self.c.document, old)
        self.assertEqual(self.c.document.drawing.entities[0].id, key)
        self.assertIsNone(self.w.canvas._pick_callback)
        self.assertFalse(self.c.document.dirty)

    def test_same_revision_changed_path_inside_save_dialog_rejects_old_request(self):
        old, wanted = self.root / "other-save.cad.json", self.root / "stale.cad.json"
        expected = self.c.guard()
        def choose(*args, **kwargs):
            self.c.save_project_as(old, **expected)  # legitimate separate request, same document and revision
            return str(wanted), ""
        with patch.object(QFileDialog, "getSaveFileName", side_effect=choose), patch.object(self.w, "show_error") as error:
            self.assertFalse(self.w.save_as())
        self.assertEqual(error.call_args.args[0].code, "STALE_DOCUMENT")
        self.assertEqual(self.c.guard(), expected)
        self.assertEqual(self.c.document.project_path, old)
        self.assertFalse(wanted.exists())

    def test_save_then_new_edit_in_refresh_cannot_close_or_mark_that_edit_saved(self):
        saved = self.root / "chosen.cad.json"
        first = self.line()
        did_edit = []
        def intervene():
            if not did_edit and self.c.document.project_path == saved and not self.c.document.dirty:
                did_edit.append(True)
                self.line(10)
        self.w._document_refreshed.connect(intervene)
        with (patch.object(self.w, "_replacement_choice", return_value="save"),
              patch.object(QFileDialog, "getSaveFileName", return_value=(str(saved), "")),
              patch.object(self.w, "show_error") as error):
            self.assertFalse(self.w.close())
        self.assertEqual(did_edit, [True])
        self.assertEqual(error.call_args.args[0].code, "STALE_DOCUMENT")
        self.assertEqual([e.id for e in storage.read_project(saved).entities], [first])
        self.assertEqual(len(self.c.document.drawing.entities), 2)
        self.assertTrue(self.c.document.dirty)
        self.assertTrue(self.w.isVisible())

    def test_window_close_rechecks_changes_from_tool_teardown_then_clean_close_succeeds(self):
        switch = self.w._switch_command
        def nested_edit():
            result = switch()
            self.line(12)
            return result
        with (patch.object(self.w, "_switch_command", side_effect=nested_edit),
              patch.object(self.w, "show_error") as error, patch.object(self.w.trace, "close") as trace_close):
            self.assertFalse(self.w.close())
        self.assertEqual(error.call_args.args[0].code, "STALE_DOCUMENT")
        trace_close.assert_not_called()
        self.assertTrue(self.w.isVisible())
        self.assertTrue(self.c.document.dirty)
        self.c.undo(**self.c.guard())
        self.assertFalse(self.c.document.dirty)
        with patch.object(self.w, "_replacement_choice", side_effect=AssertionError("clean close needs no prompt")):
            self.assertTrue(self.w.close())
        self.assertFalse(self.w.isVisible())


if __name__ == "__main__":
    unittest.main()
