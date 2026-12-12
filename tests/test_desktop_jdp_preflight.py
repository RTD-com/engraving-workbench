"""Check the desktop read-only entry against the existing JDP command report."""

from math import tau
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QFileDialog, QLabel, QPlainTextEdit

from engraving.desktop import WorkbenchWindow
from test_jdp_preflight import drawing, line_record, unknown_composite


class DesktopJdpPreflightTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.source = self.root / "样件 & demo.jdp"
        self.app = QApplication.instance() or QApplication([])
        self.window = WorkbenchWindow(self.root)
        self.addCleanup(self.dispose)
        self.commands = c = self.window.commands
        line = c.create_line((1, 2), (4, 6), **c.guard())
        self.saved = self.root / "prior.cad.json"
        c.save_project_as(self.saved, **c.guard())
        c.create_circle((9, 8), 2, **c.guard())
        c.create_line((13, 0), (13, 5), **c.guard())
        c.undo(**c.guard())
        c.select_entities([line["entity_id"]])
        self.before = c.get_document()
        self.selection = c.get_selection(self.before["document_id"])
        self.geometry = c.document.drawing
        self.saved_bytes = self.saved.read_bytes()
        self.assertTrue(self.before["dirty"] and self.before["can_undo"] and self.before["can_redo"])
        self.assertEqual(self.selection["count"], 1)

    def dispose(self):
        for dialog in self.window.findChildren(QDialog, "jdpPreflightDialog"):
            dialog.reject()
        self.window.hide()
        self.window.deleteLater()
        self.app.processEvents()

    def action(self, path):
        with (patch.object(QFileDialog, "getOpenFileName", return_value=(path, "JDP")) as choose,
              patch.object(self.window, "_permit_replace", side_effect=AssertionError("Preflight asked to replace")),
              patch.object(self.commands, "import_jdp", side_effect=AssertionError("Preflight imported"))):
            action = next(a for a in self.window.actions() if a.text() == "预检 JDP 5.21…")
            action.trigger()
            self.assertEqual(choose.call_args.args[2:], (str(self.root), "JDP (*.jdp)"))
        return self.window.findChild(QDialog, "jdpPreflightDialog")

    def open_report(self):
        dialog = self.action(str(self.source))
        self.assertIsNotNone(dialog)
        name = dialog.findChild(QLabel, "jdpPreflightFile")
        self.assertEqual(name.text(), self.source.name)
        self.assertEqual(name.textFormat(), Qt.TextFormat.PlainText)
        report = dialog.findChild(QPlainTextEdit, "jdpPreflightReport")
        self.assertTrue(report.isReadOnly())
        buttons = dialog.findChild(QDialogButtonBox)
        self.assertEqual(buttons.standardButtons(), QDialogButtonBox.StandardButton.Close)
        self.assertEqual([button.text() for button in buttons.buttons()], ["关闭"])
        return report.toPlainText(), buttons

    def assert_untouched(self, source_bytes=None):
        self.assertEqual(self.commands.get_document(), self.before)
        self.assertEqual(self.commands.get_selection(self.before["document_id"]), self.selection)
        self.assertEqual(self.commands.document.drawing, self.geometry)
        self.assertEqual(self.saved.read_bytes(), self.saved_bytes)
        expected = {self.saved}
        if source_bytes is not None:
            self.assertEqual(self.source.read_bytes(), source_bytes)
            expected.add(self.source)
        self.assertEqual(set(self.root.iterdir()), expected)

    def test_readable_report_and_close_keep_dirty_project_selection_and_history(self):
        raw, _ = drawing([("轮廓", [(1, line_record()), (3, pack("<5f", 10, 5, 2, 0, tau))]), ("", [])])
        self.source.write_bytes(raw)
        expected = self.commands.call_local("preflight_jdp", {"path": self.source.name}, self.root)
        self.assertTrue(expected["importable"])
        self.assertEqual((expected["object_count"], expected["readable_count"], expected["blocked_count"]), (2, 2, 0))
        with patch.object(self.commands, "preflight_jdp", wraps=self.commands.preflight_jdp) as preflight:
            text, buttons = self.open_report()
        preflight.assert_called_once_with(self.source)
        self.assertIn("当前版本可完整导入此二维图纸。", text)
        self.assertIn(f"JDP {expected['jdp_version']} · 单位 {expected['units']}（毫米）", text)
        self.assertIn("顶层对象 2 · 可读 2 · 阻塞 0", text)
        self.assertIn("图层 1（文件声明 2 个图层槽）", text)
        self.assertIn("轮廓：对象 2，可读 2，阻塞 0", text)
        self.assertNotIn("尾部声明", text)
        self.assert_untouched(raw)
        buttons.button(QDialogButtonBox.StandardButton.Close).click()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertIsNone(self.window.findChild(QDialog, "jdpPreflightDialog"))
        self.assert_untouched(raw)

    def test_mixed_objects_and_tail_are_distinct_and_rendered_as_plain_text(self):
        raw, offsets = drawing([
            ("<b>源图</b>", [(1, unknown_composite()), (1, line_record())]),
            ("未知记录", [(19, b"opaque framed record"), (1, line_record(8))]),
        ], [(17, 3)])
        self.source.write_bytes(raw)
        expected = self.commands.call_local("preflight_jdp", {"path": self.source.name}, self.root)
        self.assertFalse(expected["importable"])
        self.assertEqual((expected["object_count"], expected["blocked_count"], expected["issue_count"]), (4, 2, 3))
        text, _ = self.open_report()
        self.assertIn("不能完整导入", text)
        self.assertIn("顶层对象 4 · 可读 2 · 阻塞 2", text)
        self.assertIn("<b>源图</b>：对象 2，可读 1，阻塞 1", text)
        self.assertIn("未知记录：对象 2，可读 1，阻塞 1", text)
        blocks, tail = text.split("尾部声明（非图元、未回读）")
        self.assertIn("诊断共 3 条", blocks)
        self.assertIn(f"对象类型 1 / 子段类型 91 · 字节偏移 {offsets[0] + 44}", blocks)
        self.assertIn(f"对象类型 19 · 字节偏移 {offsets[2]}", blocks)
        self.assertIn(f"文件自报数量 3 · 对象类型 17 · 字节偏移 {expected['issues'][0]['offset']}", tail)
        self.assert_untouched(raw)

    def test_tail_only_refuses_even_when_all_drawing_objects_are_readable(self):
        raw, _ = drawing([("源图", [(1, line_record())])], [(17, 3)])
        self.source.write_bytes(raw)
        text, _ = self.open_report()
        self.assertIn("不能完整导入", text)
        self.assertIn("顶层对象 1 · 可读 1 · 阻塞 0", text)
        self.assertNotIn("阻塞的二维对象", text)
        self.assertIn("尾部声明（非图元、未回读）", text)
        self.assertIn("文件自报数量 3", text)
        self.assert_untouched(raw)

    def test_later_type_has_a_plain_text_location_after_detailed_list_cap(self):
        raw, offsets = drawing([
            ("前面", [(1, unknown_composite())] * 25),
            ("<b>后面</b>", [(19, b"x")]),
        ], [(19, 3)])
        self.source.write_bytes(raw)
        expected = self.commands.call_local("preflight_jdp", {"path": self.source.name}, self.root)
        self.assertNotIn(19, [r["object_type"] for r in expected["issues"] if r["category"] == "blocked_object"])
        text, _ = self.open_report()
        blocks, tail = text.split("尾部声明（非图元、未回读）")
        self.assertIn(f"对象类型 19：1 条诊断 · 首个位置（扫描顺序） · 图层 <b>后面</b> · 偏移 {offsets[-1]} 字节", blocks)
        self.assertIn(f"首个位置（扫描顺序） · 文件自报数量 3 · 偏移 {len(raw) - 8} 字节", tail)
        self.assertEqual(text.count("字节偏移 "), 20)
        self.assert_untouched(raw)

    def test_reports_all_omission_counters_without_claiming_partial_import(self):
        raw, _ = drawing([(f"L{i:02d}", [(90 + i, b"x")]) for i in range(70)])
        self.source.write_bytes(raw)
        text, _ = self.open_report()
        self.assertIn("顶层对象 70 · 可读 0 · 阻塞 70", text)
        self.assertIn("L63：对象", text)
        self.assertNotIn("L64", text)
        self.assertIn("另有 6 个图层未列出。", text)
        self.assertIn("另有 50 条诊断未逐条列出。", text)
        self.assertIn("另有 38 条诊断未按类型列出。", text)
        self.assertEqual(text.count("字节偏移 "), 20)
        self.assert_untouched(raw)

    def test_truncated_or_other_version_never_looks_importable(self):
        raw, _ = drawing([("源图", [(1, line_record())])])
        other = bytearray(raw)
        pack_into("<I", other, 0x14, 0x5020)
        for data, code in ((raw[:-1], "INVALID_FILE"), (other, "UNSUPPORTED_JDP_VERSION")):
            with self.subTest(code=code):
                self.source.write_bytes(data)
                text, buttons = self.open_report()
                self.assertTrue(text.startswith(f"预检未完成，未导入。\n{code}："), text)
                self.assertNotIn("顶层对象", text)
                self.assertNotIn("可完整导入", text)
                self.assert_untouched(data)
                buttons.button(QDialogButtonBox.StandardButton.Close).click()
                self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_cancel_never_reads(self):
        with patch.object(self.commands, "preflight_jdp") as preflight:
            self.assertIsNone(self.action(""))
        preflight.assert_not_called()
        self.assert_untouched()
