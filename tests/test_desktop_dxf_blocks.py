"""Drive the desktop's preview/explicit import for the same DXF the AI uses."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QFileDialog, QMessageBox, QPlainTextEdit, QPushButton

from engraving import storage
from engraving.desktop import WorkbenchWindow
from test_dxf_quarter_turn_blocks import FAR_COORDINATE, write_precision_block
from test_dxf_uniform_scale_blocks import fixture as write_scaled_blocks
from test_rotated_block_plate import CAD_HOLES, SOURCE, write_rotated_plate


class DesktopDxfBlockTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = Path(folder.name).resolve()
        self.path = self.workspace / SOURCE
        write_rotated_plate(self.path)
        self.original = self.path.read_bytes()
        self.app = QApplication.instance() or QApplication([])
        self.window = WorkbenchWindow(self.workspace)
        self.commands = self.window.commands
        self.addCleanup(self.dispose_window)

    def dispose_window(self):
        if self.window._operation_form is not None:
            self.window._operation_form.reject()
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def dialog(self):
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "DXF")):
            next(action for action in self.window.actions() if action.text() == "预检 DXF…").trigger()
        self.form = self.window._operation_form
        self.report = self.form.findChild(QPlainTextEdit, "dxfPreflightReport")
        self.blocks = self.form.findChild(QCheckBox, "dxfPreflightBlocks")
        self.turns = self.form.findChild(QCheckBox, "dxfPreflightQuarterTurns")
        self.scaling = self.form.findChild(QCheckBox, "dxfPreflightUniformScale")
        self.inspect = self.form.findChild(QPushButton, "dxfPreflightInspect")
        self.apply = self.form.findChild(QPushButton, "dxfPreflightImport")

    def ready(self):
        self.blocks.setChecked(True)
        self.turns.setChecked(True)
        self.inspect.click()
        self.assertTrue(self.apply.isEnabled(), self.report.toPlainText())

    def set_rotation(self, angle):
        drawing = ezdxf.readfile(self.path)
        drawing.modelspace()[-1].dxf.rotation = angle
        drawing.saveas(self.path)

    def test_default_and_translation_reject_explicit_desktop_import_matches_mcp_core(self):
        c = self.commands
        before = c.get_document()
        self.dialog()
        self.assertFalse(self.blocks.isChecked())
        self.assertFalse(self.turns.isEnabled())
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("可导入 0，不支持 5", self.report.toPlainText())

        self.blocks.setChecked(True)
        self.assertIn("重新预检", self.report.toPlainText())
        self.inspect.click()
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("可导入 1，不支持 4", self.report.toPlainText())
        self.assertIn("旋转需要显式允许", self.report.toPlainText())

        self.ready()
        report = self.report.toPlainText()
        self.assertIn("模型空间 5 个对象", report)
        self.assertIn("5 个源图块引用展开为 5 个图形", report)
        for angle in (0, 90, 180, 270):
            self.assertIn(f"旋转 {angle}°", report)
        self.assertIn("插入 (90, 50) mm", report)
        self.assertEqual(c.get_document(), before)
        self.assertEqual(self.path.read_bytes(), self.original)

        for option in ("state", "unit", "blocks"):
            with self.subTest(option=option):
                if option == "state":
                    state = self.form.findChild(QCheckBox, "dxfPreflightPreserve")
                    state.setChecked(False)
                elif option == "unit":
                    units = self.form.findChild(QComboBox, "dxfPreflightUnit")
                    units.setCurrentIndex(units.findData("mm"))
                else:
                    self.blocks.setChecked(False)
                    self.assertFalse(self.turns.isEnabled())
                    self.assertFalse(self.turns.isChecked())
                self.assertFalse(self.apply.isEnabled())
                self.assertIn("重新预检", self.report.toPlainText())
                self.ready()

        with patch.object(c, "import_dxf", wraps=c.import_dxf) as invoked:
            self.apply.click()
        args, settings = invoked.call_args
        self.assertEqual(args, (self.path,))
        self.assertEqual({key: settings[key] for key in
                          ("source_unit", "preserve_layer_state", "flatten_translated_blocks", "allow_quarter_turn_blocks")},
                         {"source_unit": "mm", "preserve_layer_state": False,
                          "flatten_translated_blocks": True, "allow_quarter_turn_blocks": True})
        self.assertEqual((settings["document_id"], settings["expected_revision"]),
                         (before["document_id"], before["revision"]))
        self.assertIsNone(self.window._operation_form)
        holes = c.list_entities(**c.guard(), layer="HOLES")["entities"]
        snapshots = [c.get_entity(c.document.id, h["id"]) for h in holes]
        self.assertEqual([(s["center"], s["radius"]) for s in snapshots], [(list(p), 5) for p in CAD_HOLES])
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_rounded_away_circle_disables_real_desktop_confirmation(self):
        c = self.commands
        c.create_line((0, 0), (6, 5), **c.guard())
        before = c.get_document()
        write_precision_block(self.path, "circle", (FAR_COORDINATE, 20), rotation=90)
        original = self.path.read_bytes()
        self.dialog()
        self.blocks.setChecked(True)
        self.turns.setChecked(True)
        self.inspect.click()
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("退化", self.report.toPlainText())
        self.assertEqual(c.get_document(), before)
        self.assertEqual(self.path.read_bytes(), original)

    def test_changed_source_is_rejected_even_while_import_parses_and_new_defect_is_shown(self):
        c = self.commands
        before = c.get_document()
        self.dialog()
        self.ready()
        self.set_rotation(180)  # Remains valid, but the checked hole is now in a different position.
        self.apply.click()
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("DXF_SOURCE_CHANGED", self.report.toPlainText())
        self.assertEqual(c.get_document(), before)

        self.ready()
        read = storage.read_dxf

        def change_after_read(*args, **kwargs):
            result = read(*args, **kwargs)
            self.set_rotation(89.999999)
            return result

        with patch.object(storage, "read_dxf", side_effect=change_after_read):
            self.apply.click()
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("DXF_SOURCE_CHANGED", self.report.toPlainText())
        self.assertEqual(c.get_document(), before)
        self.inspect.click()
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("仅支持精确", self.report.toPlainText())
        self.assertIn("可导入 4，不支持 1", self.report.toPlainText())

    def test_document_change_invalidates_old_approval_and_escape_never_imports(self):
        c = self.commands
        other = self.workspace / "another.cad.json"
        c.save_project_as(other, **c.guard())
        self.dialog()
        self.ready()
        loaded = c.open_project(other, **c.guard())
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("当前工程已变化", self.report.toPlainText())
        self.assertEqual(c.get_document(), loaded)
        self.ready()
        c.create_line((0, 0), (3, 2), **c.guard())
        edited = c.get_document()
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("重新预检", self.report.toPlainText())
        self.ready()
        QTest.keyClick(self.form, Qt.Key.Key_Escape)
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(c.get_document(), edited)
        self.assertTrue(c.document.dirty)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.dialog()
        self.assertFalse(self.blocks.isChecked())
        self.assertFalse(self.apply.isEnabled())

    def test_cancelling_save_keeps_edits_and_saving_then_confirming_imports(self):
        c = self.commands
        existing = self.workspace / "existing.cad.json"
        c.save_project_as(existing, **c.guard())
        old_file = existing.read_bytes()
        c.create_line((0, 0), (3, 2), **c.guard())
        edited = c.get_document()
        self.dialog()
        self.ready()
        save_choices = []

        def answer_save(text):
            modal = self.app.activeModalWidget()
            if isinstance(modal, QMessageBox):
                save_choices.append(modal.windowTitle())
                next(button for button in modal.buttons() if button.text() == text).click()

        # Patch only the nested event loop entry; exercise the real QMessageBox and callbacks.
        original_exec = QMessageBox.exec
        for choice in ("取消", "保存"):
            def auto_answer(box):
                QTimer.singleShot(0, lambda: answer_save(choice))
                timeout = QTimer(box)
                timeout.setSingleShot(True)
                timeout.timeout.connect(box.reject)
                timeout.start(1000)
                try:
                    return original_exec(box)
                finally:
                    timeout.stop()
            with patch.object(QMessageBox, "exec", auto_answer):
                self.apply.click()
            if choice == "取消":
                self.assertTrue(self.apply.isEnabled())
                self.assertEqual(c.get_document(), edited)
                self.assertEqual(existing.read_bytes(), old_file)
        self.assertEqual(save_choices, ["保存修改", "保存修改"])
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(c.get_document()["entity_count"], 5)
        saved = storage.read_project(existing)
        self.assertEqual(len(saved.entities), 1)
        self.assertEqual(self.path.read_bytes(), self.original)


    def test_desktop_requires_independent_scale_and_rotation_and_uses_checked_geometry(self):
        write_scaled_blocks(self.path, [((10, 20), (2, 2, 1), 0), ((-10, -20), (0.5, 0.5, 0.5), 90)])
        source = self.path.read_bytes()
        c = self.commands
        prior = c.get_document()
        self.dialog()
        self.assertFalse(self.scaling.isEnabled())
        self.assertFalse(self.scaling.isChecked())
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("可导入 0，不支持 2", self.report.toPlainText())
        self.blocks.setChecked(True)
        self.assertTrue(self.scaling.isEnabled())
        self.assertFalse(self.scaling.isChecked())

        self.turns.setChecked(True)
        self.inspect.click()
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("可导入 0，不支持 2", self.report.toPlainText())
        self.assertIn("不支持缩放", self.report.toPlainText())
        self.turns.setChecked(False)
        self.scaling.setChecked(True)
        self.inspect.click()
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("可导入 1，不支持 1", self.report.toPlainText())
        self.assertIn("旋转需要显式允许", self.report.toPlainText())
        self.assertIn("倍率 ×2", self.report.toPlainText())
        self.assertNotIn("旋转 0°", self.report.toPlainText())

        self.turns.setChecked(True)
        self.inspect.click()
        report = self.report.toPlainText()
        self.assertTrue(self.apply.isEnabled())
        self.assertIn("模型空间 2 个对象", report)
        self.assertIn("2 个源图块引用展开为 8 个图形", report)
        self.assertIn("插入 (10, 20) mm · 旋转 0° · 倍率 ×2", report)
        self.assertIn("插入 (-10, -20) mm · 旋转 90° · 倍率 ×0.5", report)
        self.assertEqual(c.get_document(), prior)
        self.assertEqual(self.path.read_bytes(), source)

        self.scaling.setChecked(False)
        self.assertFalse(self.apply.isEnabled())
        self.scaling.setChecked(True)
        self.assertFalse(self.apply.isEnabled())
        self.assertIn("重新预检", self.report.toPlainText())
        self.blocks.setChecked(False)
        for option in (self.turns, self.scaling):
            self.assertFalse(option.isEnabled())
            self.assertFalse(option.isChecked())
        self.blocks.setChecked(True)
        self.turns.setChecked(True)
        self.scaling.setChecked(True)
        self.inspect.click()
        with patch.object(c, "import_dxf", wraps=c.import_dxf) as invoked:
            self.apply.click()
        flags = invoked.call_args.kwargs
        self.assertTrue(all(flags[key] for key in
                            ("flatten_translated_blocks", "allow_quarter_turn_blocks", "allow_uniform_scale_blocks")))
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(c.get_document()["entity_count"], 8)
        curves = (c.get_entity(c.document.id, e["id"]) for e in c.list_entities(**c.guard(), layer="DETAILS")["entities"])
        self.assertEqual([(r["center"], r["radius"]) for r in curves if r["type"] == "CIRCLE"],
                         [([12, 22], 1), ([-10.5, -19.5], 0.25)])
        self.assertEqual(self.path.read_bytes(), source)

    def test_desktop_shows_exact_factor_and_still_rejects_nonuniform_import(self):
        factor = 0.500000123
        write_scaled_blocks(self.path, [((10, 20), (factor, factor, 1), 0)])
        self.dialog()
        self.blocks.setChecked(True)
        self.scaling.setChecked(True)
        self.inspect.click()
        self.assertTrue(self.apply.isEnabled())
        self.assertIn("倍率 ×0.500000123", self.report.toPlainText())
        # The direct entry stays opt-out, even while a separate preflight is open.
        prior = self.commands.get_document()
        with patch.object(self.window, "show_error") as show:
            self.window.load_dxf(self.path, self.commands.guard())
        self.assertEqual(show.call_args.args[0].code, "UNSUPPORTED_GEOMETRY")
        self.assertEqual(self.commands.get_document(), prior)

        write_scaled_blocks(self.path, [((10, 20), (factor, 0.5, 1), 0)])
        source = self.path.read_bytes()
        self.apply.click()
        self.assertIn("DXF_SOURCE_CHANGED", self.report.toPlainText())
        self.inspect.click()
        self.assertIn("严格等比", self.report.toPlainText())
        self.assertFalse(self.apply.isEnabled())
        self.assertEqual(self.commands.get_document(), prior)
        self.assertEqual(self.path.read_bytes(), source)
