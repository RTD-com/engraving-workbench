"""Offscreen tests of the explicit design-file handoff for a complete new drawing."""

from hashlib import sha256
import unittest
from unittest.mock import patch

import ezdxf
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from engraving import chinese_edit_dxf, storage
from engraving.document import WorkbenchError
import test_s30_chinese_drawing_desktop as desktop
import test_s30_chinese_drawing_dxf as core
from test_s30_chinese_drawing_task import circle, line
from test_s30_chinese_edit_dxf import export_args, read_args


class DrawingDxfDesktopTests(unittest.TestCase):
    setUpClass = classmethod(desktop.ChineseDrawingDesktopTests.setUpClass.__func__)
    setUp = desktop.ChineseDrawingDesktopTests.setUp
    dispose = desktop.ChineseDrawingDesktopTests.dispose
    action = desktop.ChineseDrawingDesktopTests.action
    open = desktop.ChineseDrawingDesktopTests.open
    state = desktop.ChineseDrawingDesktopTests.state
    mcp = desktop.ChineseDrawingDesktopTests.mcp

    def draw(self):
        self.c.create_layer("装饰线", color=3, **self.c.guard())
        dialog, ui = self.open()
        text = circle((.75, -1.25), .375) + "；" + line((-470002.125, 310001.375), (-470011., 310004.5), "装饰线")
        ui.task.setPlainText(text)
        ui.preview_button.click()
        ui.confirm_button.click()
        self.assertIsNotNone(ui.result)
        ui.tabs.setCurrentWidget(ui.dxf)
        self.assertIs(ui.dxf.source, ui.result)
        return dialog, ui, ui.dxf

    def stage(self, h, name="整批 设计.dxf"):
        h.filename.setText(name)
        h.preview_button.click()
        self.assertIsNotNone(h.preview, h.error.text())
        return h.preview

    def unavailable(self, p):
        with self.assertRaises(WorkbenchError):
            self.c.confirm_chinese_drawing_dxf(workspace=self.workspace, **export_args(p))

    def test_whole_live_batch_mm_geometry_and_confirmed_file_readback(self):
        _, ui, h = self.draw()
        stable, source = self.state(), ui.result
        ids = [row["id"] for row in source["entities"]]
        self.assertEqual(self.c.document.selection, ())
        self.assertEqual([h.subset.item(i, 1).text() for i in range(2)], ids)
        self.assertTrue(all(h.subset.cellWidget(i, 0) is None for i in range(2)))
        name = "整批 设计.dxf"
        with patch.object(self.c, "preview_chinese_drawing_dxf", wraps=self.c.preview_chinese_drawing_dxf) as pre:
            p = self.stage(h, name)
            pre.assert_called_once_with(workspace=self.workspace, **core.ChineseDrawingDxfTests.args(source, name))
        self.assertEqual(self.state(), stable)
        self.assertEqual(p["entity_ids"], ids)
        for text in (name, "AC1009", "毫米", "没有内嵌单位", ids[0], ids[1], "装饰线", "-470002.125", "0.375"):
            self.assertIn(text, h.plan_text.toPlainText())
        with patch.object(self.c, "confirm_chinese_drawing_dxf", wraps=self.c.confirm_chinese_drawing_dxf) as once:
            QTest.mouseClick(h.confirm_button, Qt.MouseButton.LeftButton)
            h.confirm_button.clicked.emit()
            once.assert_called_once_with(workspace=self.workspace, **export_args(p))
        r = h.result
        self.assertEqual(r["readback_status"], "verified")
        self.assertEqual(r["readback"], p["format_check"])
        path = self.workspace / name
        self.assertEqual(r["file_sha256"], sha256(path.read_bytes()).hexdigest())
        native = ezdxf.readfile(path)
        self.assertEqual(native.dxfversion, "AC1009")
        a, b = native.modelspace()
        self.assertEqual((a.dxftype(), a.dxf.layer, tuple(a.dxf.center)[:2], a.dxf.radius),
                         ("CIRCLE", "0", (.75, -1.25), .375))
        self.assertEqual((b.dxftype(), b.dxf.layer, tuple(b.dxf.start)[:2], tuple(b.dxf.end)[:2]),
                         ("LINE", "装饰线", (-470002.125, 310001.375), (-470011., 310004.5)))
        with patch.object(self.c, "read_chinese_drawing_dxf", wraps=self.c.read_chinese_drawing_dxf) as read:
            h.read_button.click()
            read.assert_called_once_with(workspace=self.workspace, **read_args(r))
        self.assertEqual(self.mcp("read_chinese_drawing_dxf", read_args(r))["result"], h.result)
        for text in (r["export_id"], r["file_sha256"], name, "这次独立复核通过", *ids):
            self.assertIn(text, h.result_text.toPlainText())
        self.assertEqual(self.state()[:-1], stable[:-1])
        self.assertEqual(set(self.state()[-1]), set(stable[-1]) | {name})
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.entities, ())
        self.assertFalse(h.read_button.isEnabled())
        self.assertIn("历史交接", h.result_text.toPlainText())
        self.assertTrue(path.is_file())

    def test_name_aba_cancel_tab_display_and_selection_aba(self):
        empty, ui = self.open()
        ui.tabs.setCurrentWidget(ui.dxf)
        self.assertFalse(ui.dxf.filename.isEnabled())
        self.assertFalse(ui.dxf.confirm_button.isEnabled())
        empty.close()
        _, ui, h = self.draw()
        for change in ("name", "cancel", "tab", "display", "report"):
            p = self.stage(h)
            name = p["filename"]
            if change == "name":
                h.filename.setText("中间名.dxf")
                h.filename.setText(name)
            elif change == "cancel":
                h.cancel_button.click()
            elif change == "tab":
                ui.tabs.setCurrentWidget(ui.draw_page)
                ui.tabs.setCurrentWidget(h)
            elif change == "display":
                h.plan_text.setPlainText(h.plan_text.toPlainText().replace("0.375", "9.75"))
            else:
                p["format_check"]["entities"][0]["geometry"]["radius"] = 8.5
                h._show_plan()
            h.confirm_button.clicked.emit()
            self.assertIsNone(h.preview)
            self.assertFalse((self.workspace / name).exists())
            self.unavailable(p)
        p = self.stage(h)
        self.c.select_entities([ui.result["entities"][0]["id"]])
        self.c.select_entities([])
        h.confirm_button.clicked.emit()
        self.assertIsNone(h.source)
        self.assertFalse(h.confirm_button.isEnabled())
        self.unavailable(p)
        self.assertFalse((self.workspace / p["filename"]).exists())

    def test_own_ticket_only_and_reopened_document_cannot_rebind(self):
        dialog, ui, h = self.draw()
        p = self.stage(h)
        src, name = ui.result, p["filename"]
        with patch.object(storage, "_r12_bytes", return_value=self.c._chinese_drawing_exports.draft.raw):
            newer = self.mcp("preview_chinese_drawing_dxf", core.ChineseDrawingDxfTests.args(src, name))["result"]
        self.assertEqual(newer["export_hash"], p["export_hash"])
        self.assertNotEqual(newer["export_preview_id"], p["export_preview_id"])
        ui.poll()
        dialog.hide()
        dialog.show()
        self.assertIsNone(h.source)
        h.confirm_button.clicked.emit()
        self.unavailable(p)
        self.assertTrue(self.c._chinese_drawing_exports.preview_is_current(self.c, newer["export_preview_id"], newer["export_hash"]))
        project = self.workspace / "重开合成图.cad.json"
        self.c.save_project_as(project, **self.c.guard())
        self.c.open_project(project, **self.c.guard())
        dialog.close()
        _, new = self.open()
        new.tabs.setCurrentWidget(new.dxf)
        self.assertIsNone(new.dxf.source)
        self.assertFalse(new.dxf.confirm_button.isEnabled())
        self.unavailable(newer)
        self.assertFalse((self.workspace / name).exists())

    def test_late_collision_and_published_but_unverified_never_retry(self):
        _, ui, h = self.draw()
        path = self.workspace / "已有.dxf"
        p = self.stage(h, path.name)
        path.write_bytes(b"other file won the race")
        h.confirm_button.click()
        self.assertIsNone(h.result)
        self.assertIn("OUTPUT_EXISTS", h.error.text())
        h.preview_button.click()
        self.assertIsNone(h.preview)
        self.assertIn("OUTPUT_EXISTS", h.error.text())
        self.assertEqual(path.read_bytes(), b"other file won the race")
        self.unavailable(p)
        p = self.stage(h, "已写但不能读.dxf")
        original_read = chinese_edit_dxf._read_file
        def fail_published_only(directory, filename):
            if filename == p["filename"]:
                raise WorkbenchError("READ_FAIL", "发布后不能读")
            return original_read(directory, filename)  # Temporary file must still pass the normal pre-install validation.
        with (patch.object(chinese_edit_dxf, "_read_file", side_effect=fail_published_only),
              patch.object(self.c, "confirm_chinese_drawing_dxf", wraps=self.c.confirm_chinese_drawing_dxf) as once):
            h.confirm_button.click()
            h.confirm_button.clicked.emit()
            self.assertEqual(once.call_count, 1)
        r = h.result
        path = self.workspace / p["filename"]
        self.assertEqual(sha256(path.read_bytes()).hexdigest(), p["planned_file_sha256"])
        self.assertEqual((r["status"], r["readback_status"], r["export_id"], r["file_sha256"]), ("written", "unavailable", None, None))
        self.assertIn("文件已写入，尚未验证", h.result_text.toPlainText())
        self.assertNotIn("真实文件 SHA-256", h.result_text.toPlainText())
        self.assertFalse(h.read_button.isEnabled())
        self.assertFalse(h.confirm_button.isEnabled())
        self.assertEqual(self.c.document.drawing.entities[0].id, ui.result["entities"][0]["id"])
        self.assertEqual(list(self.workspace.glob(".engraving-s30-*")), [])

    def test_hide_during_staging_prevents_write_and_substituted_source_cannot_start(self):
        dialog, ui, h = self.draw()
        p = self.stage(h)
        original = self.c.read_chinese_drawing_result
        hid = []
        def hide_while_staging(*args, **kwargs):
            if not hid and list(self.workspace.glob(".engraving-s30-*")):
                hid.append(True)
                dialog.hide()
            return original(*args, **kwargs)
        with patch.object(self.c, "read_chinese_drawing_result", side_effect=hide_while_staging):
            h.confirm_button.click()
        self.assertEqual(hid, [True])
        self.assertIsNone(h.result)
        self.assertFalse((self.workspace / p["filename"]).exists())
        self.assertEqual(list(self.workspace.glob(".engraving-s30-*")), [])
        self.unavailable(p)
        dialog.reject()
        self.c.undo(**self.c.guard())
        _, other = self.open()
        other.task.setPlainText(line((0, 0), (2.5, -4.75)))
        other.preview_button.click()
        other.confirm_button.click()
        other.result["entities"][0]["end"] = [5., -4.75]
        other.tabs.setCurrentWidget(other.dxf)
        self.assertIsNone(other.result)
        self.assertFalse(other.dxf.filename.isEnabled())

    def test_changed_preview_is_rejected_and_same_byte_replacement_is_not_current_evidence(self):
        _, ui, h = self.draw()
        name = "同字节换件.dxf"
        h.filename.setText(name)
        real = self.c.preview_chinese_drawing_dxf
        def changed_preview(**kwargs):
            answer = real(**kwargs)
            answer["format_check"]["entities"][0]["geometry"]["center"] = [10., 20.]
            return answer
        with patch.object(self.c, "preview_chinese_drawing_dxf", side_effect=changed_preview):
            h.preview_button.click()
        self.assertIsNone(h.preview)
        self.assertFalse(h.confirm_button.isEnabled())
        self.assertFalse((self.workspace / name).exists())
        p = self.stage(h, name)
        h.confirm_button.click()
        self.assertEqual(h.result["readback_status"], "verified")
        h.read_button.click()
        path = self.workspace / name
        replacement = self.workspace / "合成交换.tmp"
        original = path.read_bytes()
        replacement.write_bytes(original)
        replacement.replace(path)  # A new file can have an identical SHA while not being the confirmed file.
        with patch.object(self.c, "confirm_chinese_drawing_dxf", side_effect=AssertionError("unexpected new publication")):
            h.read_button.click()
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(sha256(original).hexdigest(), p["planned_file_sha256"])
        self.assertIn("DXF_OUTPUT_CHANGED", h.result_text.toPlainText())
        self.assertIn("不是当前文件的证明", h.result_text.toPlainText())
        self.assertNotIn("这次独立复核通过", h.result_text.toPlainText())
