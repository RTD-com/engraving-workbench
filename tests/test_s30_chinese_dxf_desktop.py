"""Exercise explicit DXF approval in the actual editor and registered MCP tools."""

from hashlib import sha256
from math import cos, radians, sin
from unittest.mock import patch
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

import ezdxf
from engraving import chinese_edit_dxf as dxf, storage
import test_s30_chinese_edit_desktop as edit
from test_s30_chinese_edit_dxf import authored_open_polyline, export_args, read_args
from test_s30_chinese_edit_task import moving, role


class ChineseEditDxfDesktopTests(unittest.TestCase):
    setUp = edit.ChineseEditDesktopTests.setUp
    dispose = edit.ChineseEditDesktopTests.dispose
    open = edit.ChineseEditDesktopTests.open
    action = edit.ChineseEditDesktopTests.action
    state = edit.ChineseEditDesktopTests.state
    load = edit.ChineseEditDesktopTests.load
    mcp = edit.ChineseEditDesktopTests.mcp

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def drawing(self, x=0, y=0, variation=0):
        c = self.c
        layer = f"木纹 {variation}"
        c.create_layer(layer, 3, **c.guard())
        a = c.create_line((x-2.75, y-1.5), (x+17.625, y+8.25), layer=layer, **c.guard())["entity_id"]
        c.set_entity_style([a], color=6, **c.guard())
        h, k, r = x+27.75, y+9.375, 5.75+variation
        def point(angle):
            return h+r*cos(radians(angle)), k+r*sin(radians(angle))
        b = c.create_arc(point(325-variation*10), point(357), point(46+variation*22), layer=layer, **c.guard())["entity_id"]
        circle = c.create_circle((x+7.25, y-2.875), 2.25+variation, **c.guard())["entity_id"]
        poly = c.create_polyline([(x-4, y+9), (x-3, y+11), (x-2, y+9)], closed=True, **c.guard())["entity_id"]
        other = c.create_line((x-7., y-7.), (x-9., y-6.), **c.guard())["entity_id"]
        c.select_entities([other])
        return a, b, circle, poly, other

    def current(self, *, x=0, y=0, variation=0, dialog_and_panel=None):
        ids = self.drawing(x, y, variation)
        dialog, panel = self.open() if dialog_and_panel is None else dialog_and_panel
        panel.tabs.setCurrentIndex(0)
        a, b, circle, poly, _ = ids
        self.load(panel, moving(b, ".125", "-.375")+"；"+role(poly, "区域")+"；"+moving(a, "-.375", ".125")+"；"+role(circle, "外框"))
        panel.confirm_button.click()
        self.assertIsNotNone(panel.result)
        panel.tabs.setCurrentIndex(1)
        self.assertIs(panel.dxf.source, panel.result)
        return dialog, panel, ids

    @staticmethod
    def choice(handoff, entity_id):
        return next((choice for row in range(handoff.subset.rowCount())
                     if (choice := handoff.subset.cellWidget(row, 0)) is not None
                     and choice.property("entity_id") == entity_id), None)

    @staticmethod
    def args(h, filename, entity_ids):
        row = h.source
        return dict(result_id=row["result_id"], result_hash=row["result_hash"], filename=filename, entity_ids=entity_ids,
                    format="dxf-r12", document_id=row["document_id"], expected_revision=row["revision"],
                    expected_selection_epoch=row["selection_epoch"])

    def stage(self, h, filename, *ids):
        h.filename.setText(filename)
        for i in range(h.subset.rowCount()):
            if check := h.subset.cellWidget(i, 0):
                check.setChecked(check.property("entity_id") in ids)
        h.preview_button.click()
        return h.preview

    def test_actual_action_both_drawings_mcp_and_r12_only_after_independent_confirm(self):
        dialog, panel = self.open()
        empty = panel.dxf
        panel.tabs.setCurrentIndex(1)
        self.assertFalse(empty.filename.isEnabled())
        self.assertFalse(empty.confirm_button.isEnabled())
        self.assertEqual(empty.filename.text(), "")
        dialog.close()
        for spread, x, y, name in ((0, 0, 0, "第一块 纹样.dxf"), (1, 680_000.125, -483_000.75, "第二块 弧纹.DXF")):
            dialog, panel, (a, b, circle, poly, other) = self.current(x=x, y=y, variation=spread)
            h = panel.dxf
            before = self.state()
            self.assertIn("无内嵌单位", dialog.findChild(QLabel, "chineseTaskDxfFormat").text())
            self.assertEqual(h.subset.rowCount(), 4)
            self.assertEqual(h.filename.text(), "")
            self.assertIsNone(self.choice(h, poly))
            self.assertIsNone(self.choice(h, other))
            self.assertTrue(all(not self.choice(h, entity).isChecked() for entity in (a, b, circle)))
            h.confirm_button.clicked.emit()
            self.assertEqual(self.state(), before)
            requested = [circle, b, a] if spread else [b, a]
            # An actual registered MCP call proves the same ordered geometry.
            # R12 header metadata can differ between separately serialized drafts;
            # the byte digest here belongs to this exact once-approved draft.
            anticipated = self.mcp("preview_chinese_edit_dxf", self.args(h, name, requested))["result"]
            with patch.object(dxf, "_publish", side_effect=AssertionError("preflight must not publish")):
                draft = self.stage(h, name, *requested)
            byte_binding = {"export_preview_id", "export_hash", "planned_file_sha256", "bytes_planned"}
            self.assertEqual({k: v for k, v in anticipated.items() if k not in byte_binding},
                             {k: v for k, v in draft.items() if k not in byte_binding})
            self.assertEqual(draft["entity_ids"], [a, b, circle] if spread else [a, b])
            self.assertIn("XY 逆时针扫角", h.plan_text.toPlainText())
            self.assertIn(draft["planned_file_sha256"], h.plan_text.toPlainText())
            self.assertEqual(self.state(), before)
            with patch.object(self.c, "confirm_chinese_edit_dxf", wraps=self.c.confirm_chinese_edit_dxf) as confirm:
                QTest.mouseClick(h.confirm_button, Qt.MouseButton.LeftButton)
                h.confirm_button.clicked.emit()  # A duplicate Qt callback is not new consent.
                confirm.assert_called_once_with(**export_args(draft), workspace=self.workspace)
            path = self.workspace / name
            self.assertEqual(self.state()[:-1], before[:-1])
            self.assertEqual(set(self.state()[-1]), set(before[-1]) | {name})
            self.assertIsNone(h.preview)
            self.assertEqual(h.result["readback_status"], "verified")
            self.assertEqual(h.result["file_sha256"], sha256(path.read_bytes()).hexdigest())
            self.assertEqual(h.result["file_sha256"], draft["planned_file_sha256"])
            self.assertIn(h.result["file_sha256"], h.result_text.toPlainText())
            native = ezdxf.readfile(path)
            self.assertEqual(native.dxfversion, "AC1009")
            self.assertEqual(native.header.get("$INSUNITS", 0), 0)
            rows = list(native.modelspace())
            self.assertEqual([row.dxftype() for row in rows], ["LINE", "ARC", "CIRCLE"] if spread else ["LINE", "ARC"])
            self.assertEqual(tuple(rows[0].dxf.start)[:2], (x-3.125, y-1.375))
            self.assertAlmostEqual(rows[1].dxf.start_angle, 325-spread*10, places=7)
            self.assertAlmostEqual(rows[1].dxf.end_angle, 406+spread*22, places=7)
            self.assertAlmostEqual(h.result["readback"]["entities"][1]["arc"]["sweep_deg"], 81+spread*32, places=7)
            genuine = self.mcp("read_chinese_edit_dxf", read_args(h.result))["result"]
            with patch.object(dxf, "_publish", side_effect=AssertionError("read must not publish")):
                h.read_button.click()
            self.assertEqual(h.result, genuine)
            self.assertIn("这次独立复核通过", h.result_text.toPlainText())
            self.assertFalse(h.result["writes_files"])
            dialog.close()

    def test_actual_menu_exports_only_explicit_open_stroke_and_reports_both_true_directions(self):
        for x, y, orientation, stem in ((-4.25, 7.5, 1, "近笔画"), (636_010.5, -464_614.25, -1, "远镜笔画")):
            with self.subTest(orientation=orientation):
                c = self.c
                source = self.workspace / f"{stem} 原图.dxf"
                expected = authored_open_polyline(source, x, y, orientation)
                c.import_dxf(source, source_unit="mm", **c.guard())
                line, stroke = (entity.id for entity in c.document.drawing.entities)
                c.select_entities([line])
                dialog, panel = self.open()
                self.load(panel, moving(stroke, ".125", ".375"))
                panel.confirm_button.click()
                panel.tabs.setCurrentIndex(1)
                h = panel.dxf
                self.assertEqual(h.subset.rowCount(), 1)
                check = self.choice(h, stroke)
                self.assertIsNotNone(check)
                self.assertFalse(check.isChecked())
                self.assertIsNone(self.choice(h, line))
                filename = f"{stem} 开口定稿.dxf"
                h.filename.setText(filename)
                self.assertFalse(h.preview_button.isEnabled())
                stable = self.state()
                expected_report = self.mcp("preview_chinese_edit_dxf", self.args(h, filename, [stroke]))["result"]
                draft = self.stage(h, filename, stroke)
                self.assertEqual(draft["format_check"], expected_report["format_check"])
                self.assertIn("开口多段线第 2 段 · 真圆弧", h.plan_text.toPlainText())
                self.assertIn("逆时针有符号扫角", h.plan_text.toPlainText())
                self.assertIn("顺时针有符号扫角", h.plan_text.toPlainText())
                self.assertEqual(self.state(), stable)
                # Remove and restore the same checkbox: old consent cannot revive.
                check.setChecked(False)
                check.setChecked(True)
                self.assertIsNone(h.preview)
                h.confirm_button.clicked.emit()
                self.assertEqual(self.state(), stable)
                draft = self.stage(h, filename, stroke)
                QTest.mouseClick(h.confirm_button, Qt.MouseButton.LeftButton)
                self.assertEqual(h.result["readback_status"], "verified")
                self.assertEqual(h.result["readback"], draft["format_check"])
                output = self.workspace / filename
                poly, = ezdxf.readfile(output).modelspace()
                self.assertEqual(poly.dxftype(), "POLYLINE")
                self.assertFalse(poly.is_closed)
                self.assertEqual([(v.dxf.location.x, v.dxf.location.y, v.dxf.bulge) for v in poly.vertices],
                                 [(vx+.125, vy+.375, bulge) for vx, vy, bulge in expected])
                self.assertEqual(self.mcp("read_chinese_edit_dxf", read_args(h.result))["result"],
                                 h.result | {"writes_files": False})
                self.assertEqual(self.state()[:-1], stable[:-1])
                self.assertEqual(set(self.state()[-1]), set(stable[-1]) | {filename})
                dialog.close()
                c.undo(**c.guard())

    def test_bad_name_and_exact_no_replace_collisions_never_undo_or_discard_others(self):
        _, panel, (a, *_rest) = self.current()
        h = panel.dxf
        before = self.state()
        self.assertIsNone(self.stage(h, "../越界.dxf", a))
        self.assertIn("INVALID_DXF_FILENAME", h.error.text())
        self.assertEqual(self.state(), before)
        name = "已有 图纸.dxf"
        (self.workspace / name).write_bytes(b"original file")
        self.assertIsNone(self.stage(h, name, a))
        self.assertIn("OUTPUT_EXISTS", h.error.text())
        self.assertEqual((self.workspace / name).read_bytes(), b"original file")
        name = "并发 图纸.dxf"
        p = self.stage(h, name, a)
        original = storage._install_new_file
        def collision(source, target, **kwargs):
            (self.workspace / name).write_bytes(b"occupied during publication")
            return original(source, target, **kwargs)
        with patch.object(storage, "_install_new_file", side_effect=collision):
            h.confirm_button.click()
        self.assertIn("OUTPUT_EXISTS", h.error.text())
        self.assertIn("本次未发布", h.error.text())
        self.assertEqual((self.workspace / name).read_bytes(), b"occupied during publication")
        self.assertIsNone(h.preview)
        self.assertIsNone(h.result)
        self.assertFalse(self.c._chinese_edit_dxf_preview_is_current(p["export_preview_id"], p["export_hash"]))
        self.assertEqual(self.state()[:-1], before[:-1])
        self.assertFalse(list(self.workspace.glob(".engraving-s30-*")))

    def test_input_and_selection_aba_tab_hide_minimize_and_external_undo_retire(self):
        dialog, panel, (a, b, _, _, other) = self.current()
        h = panel.dxf
        name = "尚未 发布.dxf"
        p = self.stage(h, name, a)
        h.filename.setText("文字改动.dxf")
        h.filename.setText(name)
        self.assertIsNone(h.preview)
        self.assertFalse(self.c._chinese_edit_dxf_preview_is_current(p["export_preview_id"], p["export_hash"]))
        p = self.stage(h, name, a)
        self.choice(h, b).setChecked(True)
        self.choice(h, b).setChecked(False)
        self.assertIsNone(h.preview)
        self.assertFalse(self.c._chinese_edit_dxf_preview_is_current(p["export_preview_id"], p["export_hash"]))
        p = self.stage(h, name, a)
        panel.task.setPlainText(panel.task.toPlainText()+" ")
        panel.task.setPlainText(panel.task.toPlainText().rstrip())
        self.assertIsNone(h.preview)
        self.assertFalse(self.c._chinese_edit_dxf_preview_is_current(p["export_preview_id"], p["export_hash"]))
        for move, restore in ((lambda: panel.tabs.setCurrentIndex(0), lambda: panel.tabs.setCurrentIndex(1)),
                              (dialog.hide, dialog.show), (dialog.showMinimized, dialog.showNormal),
                              (self.window.hide, self.window.show), (self.window.showMinimized, self.window.showNormal)):
            p = self.stage(h, name, a)
            move()
            self.app.processEvents()
            self.assertIsNone(h.preview)
            self.assertFalse(self.c._chinese_edit_dxf_preview_is_current(p["export_preview_id"], p["export_hash"]))
            restore()
            self.app.processEvents()
            h.confirm_button.clicked.emit()
            self.assertFalse((self.workspace / name).exists())
        p = self.stage(h, name, a)
        c = self.c
        c.select_entities([a])
        c.select_entities([other])
        self.assertIsNone(h.source)
        self.assertFalse(c._chinese_edit_dxf_preview_is_current(p["export_preview_id"], p["export_hash"]))
        h.confirm_button.clicked.emit()
        self.action("撤销").trigger()
        self.action("重做").trigger()
        self.assertIsNone(h.source)
        self.assertFalse((self.workspace / name).exists())

    def test_same_digest_new_mcp_ticket_survives_old_window_retirement(self):
        dialog, panel, (a, *_rest) = self.current()
        h = panel.dxf
        name = "另一调用 者.dxf"
        p = self.stage(h, name, a)
        frozen = self.c._chinese_edit_exports.draft.raw
        with patch.object(storage, "_r12_bytes", return_value=frozen):
            external = self.mcp("preview_chinese_edit_dxf", self.args(h, name, [a]))["result"]
        self.assertEqual(external["export_hash"], p["export_hash"])
        self.assertNotEqual(external["export_preview_id"], p["export_preview_id"])
        QTest.qWait(panel._watch.interval()+180)
        self.assertIsNone(h.preview)
        self.assertIn("被替换", h.error.text())
        h.confirm_button.clicked.emit()
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertTrue(self.c._chinese_edit_dxf_preview_is_current(external["export_preview_id"], external["export_hash"]))
        self.assertFalse((self.workspace / name).exists())
        actual = self.mcp("confirm_chinese_edit_dxf", export_args(external))
        self.assertEqual(actual["result"]["status"], "written")

    def test_reentrant_hide_during_staging_cancels_only_pre_install_and_cleans_own_temp(self):
        dialog, panel, (a, *_rest) = self.current()
        h = panel.dxf
        name = "取消时未发布.dxf"
        old = self.stage(h, name, a)
        original = self.c.read_chinese_edit_result
        stopped = []
        def late_read(*args, **kwargs):
            result = original(*args, **kwargs)
            if not stopped and list(self.workspace.glob(".engraving-s30-*")):
                stopped.append(True)
                dialog.hide()
                h.confirm_button.clicked.emit()
            return result
        before = self.state()
        with patch.object(self.c, "read_chinese_edit_result", side_effect=late_read):
            h.confirm_button.click()
        self.assertEqual(stopped, [True])
        self.assertIsNone(h.result)
        self.assertEqual(self.state(), before)
        self.assertFalse(self.c._chinese_edit_dxf_preview_is_current(old["export_preview_id"], old["export_hash"]))
        self.assertFalse(list(self.workspace.glob(".engraving-s30-*")))
        dialog.show()
        h.confirm_button.clicked.emit()
        self.assertEqual(self.state(), before)

    def test_after_install_retire_preserves_written_and_unavailable_is_not_verified(self):
        dialog, panel, (a, *_rest) = self.current()
        h = panel.dxf
        name = "已发布但被替代.dxf"
        old = self.stage(h, name, a)
        before = self.state()
        original = dxf._file_report
        def altered(raw, filename, drawing):
            on_disk = self.workspace / filename
            if on_disk.is_file():
                replacement = self.workspace / "外部占位.bin"
                replacement.write_bytes(b"different user's file")
                replacement.replace(on_disk)
                dialog.hide()
            return original(raw, filename, drawing)
        with patch.object(dxf, "_file_report", side_effect=altered):
            h.confirm_button.click()
        dialog.show()
        self.assertEqual(h.result["status"], "written")
        self.assertEqual(h.result["readback_status"], "unavailable")
        self.assertIsNone(h.result["file_sha256"])
        self.assertEqual(h.result["planned_file_sha256"], old["planned_file_sha256"])
        self.assertIn("已实际发布", h.result_text.toPlainText())
        self.assertIn("暂无法读回", h.result_text.toPlainText())
        self.assertFalse(h.read_button.isEnabled())
        self.assertTrue(panel.result_is_current())
        self.assertEqual(self.state()[:-1], before[:-1])
        self.assertEqual((self.workspace / name).read_bytes(), b"different user's file")
        self.assertFalse(list(self.workspace.glob(".engraving-s30-*")))

    def test_same_byte_file_replacement_fails_live_read_without_disclaiming_actual_prior_write(self):
        _, panel, (a, *_rest) = self.current()
        h = panel.dxf
        name = "读回 源.dxf"
        self.stage(h, name, a)
        h.confirm_button.click()
        verified = h.result
        path = self.workspace / name
        same = self.workspace / "副本.bin"
        same.write_bytes(path.read_bytes())
        same.replace(path)
        h.read_button.click()
        self.assertIs(h.result, verified)
        rendered = h.result_text.toPlainText()
        self.assertIn("已实际发布", rendered)
        self.assertIn("最新复核未通过", rendered)
        self.assertIn("DXF_OUTPUT_CHANGED", rendered)
        self.assertNotIn("这次独立复核通过", rendered)
        self.assertTrue(panel.result_is_current())
