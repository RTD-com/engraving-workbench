"""V1 File New is a guarded desktop-only document replacement."""

from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from engraving import storage
from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.geometry import Line


class FileNewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.window = WorkbenchWindow(self.workspace)
        self.window.resize(1120, 720)
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.dispose)
        self.c = self.window.commands
        self.canvas = self.window.canvas
        self.set_view()

    def dispose(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def set_view(self):
        self.canvas.resetTransform()
        # Dyadic view scale gives exact round trips for these integer coordinates.
        self.canvas.scale(8, 8)
        self.canvas.centerOn(QPointF(10, -3))

    def action(self, name):
        next(action for action in self.window.actions() if action.text() == name).trigger()
        self.app.processEvents()

    def file_menu(self, name):
        bar = self.window.menuBar()
        file_item = next(action for action in bar.actions() if action.text() == "文件")
        QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.actionGeometry(file_item).center())
        menu = file_item.menu()
        self.app.processEvents()
        self.assertTrue(menu.isVisible())
        item = next(action for action in menu.actions() if action.text() == name)
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(item).center())
        self.app.processEvents()

    def xy(self, x, y):
        pixel = self.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(self.canvas.viewport().rect().contains(pixel), pixel)
        return pixel

    def click(self, x, y):
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=self.xy(x, y))
        self.app.processEvents()

    def line(self, a=(0, 0), b=(8, 0), **options):
        return self.c.create_line(a, b, **options, **self.c.guard())["entity_id"]

    @contextmanager
    def prompt(self, answer, *, before_answer=None, new=True):
        original_exec = QMessageBox.exec
        observed = []
        errors = []

        def respond(box):
            try:
                choices = {button.text(): button for button in box.buttons()}
                self.assertEqual(set(choices), {"保存", "不保存并新建", "取消"} if new else {"保存", "取消"})
                if new:
                    self.assertIs(box.defaultButton(), choices["取消"])
                    self.assertIs(box.escapeButton(), choices["取消"])
                    self.assertEqual(box.buttonRole(choices["不保存并新建"]), QMessageBox.ButtonRole.DestructiveRole)
                if before_answer is not None:
                    before_answer()
                if answer is None:
                    box.close()  # Native window close must never choose Discard.
                else:
                    QTest.mouseClick(choices[answer], Qt.MouseButton.LeftButton)
                observed.append(box.windowTitle())
            except Exception as error:
                errors.append(error)
                box.reject()

        def timed_exec(box):
            timer = QTimer(box)
            timer.setSingleShot(True)
            timer.timeout.connect(box.reject)
            timer.start(1500)
            QTimer.singleShot(0, lambda: respond(box))
            try:
                return original_exec(box)
            finally:
                timer.stop()

        with patch.object(QMessageBox, "exec", timed_exec):
            yield
        if errors:
            raise errors[0]
        self.assertEqual(observed, ["新建工程" if new else "保存修改"])

    def assert_blank(self, previous):
        now = self.c.document
        self.assertIsNot(now, previous)
        self.assertNotEqual(now.id, previous.id)
        self.assertEqual((now.revision, now.selection_epoch, now.selection), (0, 0, ()))
        self.assertEqual((now.source_path, now.project_path), (None, None))
        self.assertEqual((now.dirty, now.can_undo, now.can_redo), (False, False, False))
        self.assertEqual(now.drawing.entities, ())
        self.assertEqual(now.drawing.groups, ())
        self.assertEqual(now.drawing.sources, ())
        self.assertEqual(tuple(layer.name for layer in now.drawing.layers), ("0",))
        self.assertEqual(self.window.active_layer(), "0")
        self.assertFalse(self.window.undo_action.isEnabled())
        self.assertFalse(self.window.redo_action.isEnabled())
        self.assertIn("未命名工程", self.window.windowTitle())
        self.assertEqual(self.canvas.items_by_id, {})
        self.assertFalse(self.canvas.picking)
        self.assertIsNone(self.canvas._frame)
        self.assertFalse(self.canvas._preview)
        self.assertFalse(self.canvas._preview_references)
        self.assertIsNone(self.window._operation_form)

    def test_real_file_new_in_same_window_resets_context_and_allows_mouse_draw(self):
        self.c.create_layer("previous", **self.c.guard())
        old_id = self.line(layer="previous")
        self.window.active_layer_box.setCurrentText("previous")
        source = self.workspace / "existing.cad.json"
        self.c.save_project_as(source, **self.c.guard())
        original = source.read_bytes()
        self.canvas.set_layout_frame((0, -1), (10, 5))
        self.assertIsNotNone(self.canvas._frame)
        old = self.c.document
        self.assertTrue(old.can_undo)
        self.assertEqual(old.selection, (old_id,))
        self.assertFalse(old.dirty)

        with patch.object(QMessageBox, "exec", side_effect=AssertionError("clean New should not prompt")):
            self.file_menu("新建工程")
        self.assert_blank(old)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(old.drawing.entities[0].geometry, Line((0, 0), (8, 0)))
        self.set_view()
        self.action("鼠标画直线")
        self.click(2, 3)
        self.click(9, 3)
        item, = self.c.document.drawing.entities
        self.assertEqual((item.geometry, item.layer), (Line((2, 3), (9, 3)), "0"))
        self.assertEqual(self.c.document.revision, 1)
        self.assertTrue(self.c.document.can_undo)
        self.assertEqual(source.read_bytes(), original)

    def test_dirty_cancel_and_window_close_keep_document_history_selection_and_picker(self):
        first = self.line()
        original = self.c.document
        old_drawing = original.drawing
        snapshot = self.c.get_document()
        self.action("鼠标画直线")
        self.click(2, 4)
        owner = self.canvas._pick_callback
        self.assertIsNotNone(owner)
        with self.prompt("取消"):
            self.file_menu("新建工程")
        with self.prompt(None):
            self.file_menu("新建工程")
        self.assertIs(self.canvas._pick_callback, owner)
        self.assertIs(self.c.document, original)
        self.assertIs(self.c.document.drawing, old_drawing)
        self.assertEqual(self.c.get_document(), snapshot)
        self.assertEqual(self.c.document.selection, (first,))
        self.click(8, 4)
        self.assertEqual(self.c.document.drawing.entities[-1].geometry, Line((2, 4), (8, 4)))

    def test_cancel_save_as_does_not_create_or_discard_the_dirty_drawing(self):
        self.line()
        initial = self.c.document
        drawing = initial.drawing
        metadata = self.c.get_document()
        with self.prompt("保存"), patch.object(QFileDialog, "getSaveFileName", return_value=("", "")) as ask:
            self.file_menu("新建工程")
        ask.assert_called_once()
        self.assertIs(self.c.document, initial)
        self.assertIs(self.c.document.drawing, drawing)
        self.assertEqual(self.c.get_document(), metadata)
        self.assertEqual(tuple(self.workspace.iterdir()), ())

    def test_failed_save_as_neither_overwrites_nor_disposes_the_dirty_drawing(self):
        self.line()
        existing = self.workspace / "already.cad.json"
        existing.write_bytes(b"original bytes")
        initial = self.c.document
        metadata = self.c.get_document()
        with (self.prompt("保存"),
              patch.object(QFileDialog, "getSaveFileName", return_value=(str(existing), "")),
              patch.object(self.window, "show_error") as alert):
            self.file_menu("新建工程")
        alert.assert_called_once()
        self.assertEqual(alert.call_args.args[0].code, "OUTPUT_EXISTS")
        self.assertEqual(existing.read_bytes(), b"original bytes")
        self.assertIs(self.c.document, initial)
        self.assertEqual(self.c.get_document(), metadata)

    def test_successful_save_as_before_new_keeps_the_original_drawing_file(self):
        key = self.line((-2, 1), (7, 3))
        initial = self.c.document
        saved = self.workspace / "remember.cad.json"
        with self.prompt("保存"), patch.object(QFileDialog, "getSaveFileName", return_value=(str(saved), "")) as ask:
            self.file_menu("新建工程")
        ask.assert_called_once()
        self.assert_blank(initial)
        self.assertTrue(saved.is_file())
        geometry, = storage.read_project(saved).entities
        self.assertEqual((geometry.id, geometry.geometry), (key, Line((-2, 1), (7, 3))))
        self.assertFalse(initial.dirty)

    def test_dirty_previously_saved_project_saves_in_place_only_if_requested(self):
        path = self.workspace / "with-history.cad.json"
        self.line()
        self.c.save_project_as(path, **self.c.guard())
        bytes_before = path.read_bytes()
        new_line = self.line((2, 5), (7, 5))
        old = self.c.document
        with (self.prompt("保存"),
              patch.object(QFileDialog, "getSaveFileName", side_effect=AssertionError("use existing path"))):
            self.file_menu("新建工程")
        self.assert_blank(old)
        self.assertNotEqual(path.read_bytes(), bytes_before)
        rows = storage.read_project(path).entities
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[-1].id, rows[-1].geometry), (new_line, Line((2, 5), (7, 5))))

    def test_explicit_discard_starts_blank_without_ever_touching_the_saved_file(self):
        path = self.workspace / "saved.cad.json"
        self.line()
        self.c.save_project_as(path, **self.c.guard())
        contents = path.read_bytes()
        self.line((2, 5), (9, 5))
        original = self.c.document
        self.assertTrue(original.dirty)
        with (self.prompt("不保存并新建"),
              patch.object(QFileDialog, "getSaveFileName", side_effect=AssertionError("discard must not save"))):
            self.file_menu("新建工程")
        self.assert_blank(original)
        self.assertEqual(path.read_bytes(), contents)
        self.assertEqual(len(storage.read_project(path).entities), 1)

    def test_revision_change_during_prompt_or_save_as_invalidates_new_decision(self):
        first = self.line()
        initial = self.c.document
        with (self.prompt("不保存并新建", before_answer=lambda: self.line((10, 1), (13, 2))),
              patch.object(self.window, "show_error") as alert):
            self.file_menu("新建工程")
        alert.assert_called_once()
        self.assertEqual(alert.call_args.args[0].code, "STALE_DOCUMENT")
        self.assertIs(self.c.document, initial)
        self.assertEqual(self.c.document.drawing.entities[0].id, first)
        self.assertEqual(len(self.c.document.drawing.entities), 2)

        output = self.workspace / "stale-save.cad.json"

        def changed_during_save(*args, **kwargs):
            self.line((20, 1), (26, 4))
            return str(output), ""

        with (self.prompt("保存"), patch.object(QFileDialog, "getSaveFileName", side_effect=changed_during_save),
              patch.object(self.window, "show_error") as alert):
            self.file_menu("新建工程")
        alert.assert_called_once()
        self.assertEqual(alert.call_args.args[0].code, "STALE_DOCUMENT")
        self.assertIs(self.c.document, initial)
        self.assertEqual(len(self.c.document.drawing.entities), 3)
        self.assertFalse(output.exists())

    def test_selection_aba_invalidates_an_explicit_discard_without_an_edit(self):
        key = self.line()
        initial = self.c.document
        stamp = self.c.guard()
        epoch = initial.selection_epoch

        def change():
            self.c.select_entities([])
            self.c.select_entities([key])

        with (self.prompt("不保存并新建", before_answer=change), patch.object(self.window, "show_error") as alert):
            self.file_menu("新建工程")
        alert.assert_called_once()
        self.assertEqual(alert.call_args.args[0].code, "STALE_DOCUMENT")
        self.assertIs(self.c.document, initial)
        self.assertEqual(self.c.guard(), stamp)
        self.assertEqual(self.c.document.selection, (key,))
        self.assertGreater(self.c.document.selection_epoch, epoch)

    def test_new_invalidates_outgoing_held_pick_and_old_core_guards(self):
        self.line()
        path = self.workspace / "old.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        old = self.c.document
        old_guard = self.c.guard()
        self.action("鼠标画直线")
        viewport = self.canvas.viewport()
        held = self.xy(4, 4)
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=held)
        self.action("新建工程")
        self.assert_blank(old)
        with self.assertRaises(WorkbenchError) as error:
            self.c.create_line((0, 0), (2, 2), **old_guard)
        self.assertEqual(error.exception.code, "STALE_DOCUMENT")
        self.set_view()
        self.action("鼠标画直线")
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=held)
        self.click(12, -3)
        self.assertTrue(self.canvas.picking)
        self.assertEqual(self.c.document.drawing.entities, ())
        self.click(18, -3)
        shape, = self.c.document.drawing.entities
        self.assertEqual(shape.geometry, Line((12, -3), (18, -3)))

    def test_core_default_refuses_dirty_and_old_open_does_not_offer_discard(self):
        self.line()
        initial = self.c.document
        stamp = self.c.guard()
        with self.assertRaises(WorkbenchError) as error:
            self.c.new_blank_project(**stamp)
        self.assertEqual(error.exception.code, "UNSAVED_CHANGES")
        with self.assertRaises(WorkbenchError) as error:
            self.c.new_blank_project(discard_unsaved=1, **stamp)
        self.assertEqual(error.exception.code, "INVALID_ARGUMENT")
        with self.assertRaises(WorkbenchError) as error:
            self.c.call_local("new_blank_project", stamp | {"discard_unsaved": True}, workspace=self.workspace)
        self.assertEqual(error.exception.code, "UNKNOWN_TOOL")
        self.assertIs(self.c.document, initial)
        with (self.prompt("取消", new=False),
              patch.object(QFileDialog, "getOpenFileName", side_effect=AssertionError("cancel before file chooser"))):
            self.file_menu("打开工程")
        self.assertIs(self.c.document, initial)
        self.assertTrue(initial.dirty)

    def test_legacy_open_still_saves_old_edits_and_reads_the_selected_independent_file(self):
        pending = self.line((3, 1), (11, 6))
        current = self.c.document
        old_path = self.workspace / "from-save.cad.json"
        to_open = self.workspace / "next-project.cad.json"
        author = Commands()
        other = author.create_line((30, 9), (35, 9), **author.guard())["entity_id"]
        author.save_project_as(to_open, **author.guard())
        original_bytes = to_open.read_bytes()
        with (self.prompt("保存", new=False),
              patch.object(QFileDialog, "getSaveFileName", return_value=(str(old_path), "")),
              patch.object(QFileDialog, "getOpenFileName", return_value=(str(to_open), ""))):
            self.file_menu("打开工程")
        self.assertIsNot(self.c.document, current)
        self.assertTrue(to_open.samefile(self.c.document.project_path))
        preexisting, = self.c.document.drawing.entities
        self.assertEqual((preexisting.id, preexisting.geometry), (other, Line((30, 9), (35, 9))))
        retained, = storage.read_project(old_path).entities
        self.assertEqual((retained.id, retained.geometry), (pending, Line((3, 1), (11, 6))))
        self.assertEqual(to_open.read_bytes(), original_bytes)


if __name__ == "__main__":
    unittest.main()
