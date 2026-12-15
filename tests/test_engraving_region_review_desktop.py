"""Actual Qt machining menu; the established read-only region Commands do the work."""

from math import inf, nextafter
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.document import Document, WorkbenchError


class EngravingRegionReviewDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.folder / "不修改.txt").write_bytes(b"public synthetic state sentinel")
        self.window = WorkbenchWindow(self.folder, model_suggestion_transport=None)
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.Type.DeferredDelete)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.show()
        self.app.processEvents()
        self.c = self.window.commands

    def action(self, label):
        menu = next(action.menu() for action in self.window.menuBar().actions() if action.text() == "加工")
        return next(action for action in menu.actions() if action.text() == label)

    def open(self):
        self.action("区域边界复核…").trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.objectName(), "engravingRegionReviewDialog")
        return dialog

    def polygon(self, points, closed=True):
        return self.c.create_polyline(points, closed, **self.c.guard())["entity_id"]

    def geometry(self):
        rim = self.polygon([(0, 0), (40, 0), (40, 35), (0, 35)])
        straight = self.polygon([(5, 7), (14, 8), (12, 16), (8, 13), (5, 17)])
        circle = self.c.create_circle([24, 17], 3, **self.c.guard())["entity_id"]
        outside = self.polygon([(36, 18), (46, 18), (46, 27), (36, 27)])
        open_ring = self.polygon([(0, 0), (40, 0), (40, 35), (0, 35), (0, .0625)], False)
        return rim, straight, circle, outside, open_ring

    def state(self):
        doc = self.c.document
        return (doc.drawing, doc.selection, doc.selection_epoch, doc.revision, doc._index, tuple(doc._history),
                {p.name: p.read_bytes() for p in self.folder.iterdir()})

    @staticmethod
    def widget(dialog, cls, name):
        return dialog.findChild(cls, "engravingRegionReview" + name)

    def fields(self, dialog):
        return tuple(self.widget(dialog, QComboBox, key) for key in ("Outer", "Island"))

    def ready(self, dialog, outer, island):
        a, b = self.fields(dialog)
        a.setEditText(outer)
        b.setEditText(island)
        self.assertTrue(self.widget(dialog, QPushButton, "Check").isEnabled())

    def check(self, dialog):
        QTest.mouseClick(self.widget(dialog, QPushButton, "Check"), Qt.MouseButton.LeftButton)

    def text(self, dialog, name="Result"):
        return self.widget(dialog, QLabel, name).text()

    def diameter(self, dialog):
        return self.widget(dialog, QLineEdit, "Diameter")

    def no_report(self, dialog):
        self.assertEqual([self.text(dialog, key) for key in ("Result", "Candidate", "Clearance")], ["", "", ""])

    def test_real_menu_explicit_choices_commands_hash_and_separate_candidate(self):
        rim, straight, circle, *_ = self.geometry()
        self.c.select_entities([rim, straight])
        before = self.state()
        doc_guard = self.c.guard()
        dialog = self.open()
        outer, inner = self.fields(dialog)
        review = self.widget(dialog, QPushButton, "Check")
        scope = self.text(dialog, "Scope")
        self.assertIn("仅核图纸拓扑与直边间距，不生成刀路、未验证可加工", scope)
        self.assertEqual((outer.currentIndex(), inner.currentIndex(), outer.currentText(), inner.currentText()),
                         (-1, -1, "", ""))
        self.assertIsNone(outer.completer())
        self.assertIsNone(inner.completer())
        self.assertFalse(review.isEnabled())
        self.no_report(dialog)
        commands = self.c

        real_preview = commands.preview_engraving_intent
        with (patch.object(commands, "preview_engraving_intent", wraps=real_preview) as preview,
              patch.object(commands, "inspect_engraving_region", wraps=commands.inspect_engraving_region) as inspect):
            review.clicked.emit()
            preview.assert_not_called()
            inspect.assert_not_called()
            outer.setCurrentIndex(outer.findData(rim))
            inner.setEditText(rim)   # Same ID is not allowed.
            self.assertFalse(review.isEnabled())
            inner.setEditText(straight)
            self.check(dialog)
            assignments = [{"entity_id": rim, "role": "pocket"}, {"entity_id": straight, "role": "island"}]
            preview.assert_called_once_with(assignments, **doc_guard)
            self.assertEqual(inspect.call_count, 1)
            expected = real_preview(assignments, **doc_guard)
            inspect.assert_called_once_with(assignments, expected["draft_hash"], rim, [straight], **doc_guard)
        self.assertIn("已核对：保留岛严格位于外框内", self.text(dialog))
        self.assertEqual(self.text(dialog, "Candidate"), "S18 形状候选：无。")
        inner.setCurrentIndex(inner.findData(circle))
        self.no_report(dialog)
        self.check(dialog)
        self.assertIn("已核对：保留岛严格位于外框内", self.text(dialog))
        self.assertIn("矩形外框与圆岛", self.text(dialog, "Candidate"))
        self.assertIn("仍需另行复核工艺", self.text(dialog, "Candidate"))
        self.assertIn("最近的外框边：第 ", self.text(dialog))
        self.assertEqual(self.state(), before)

    def test_failed_edge_numbers_unsupported_open_and_bad_id_are_distinct(self):
        rim, straight, _, crossing, open_ring = self.geometry()
        before = self.state()
        dialog = self.open()
        assignments = [{"entity_id": rim, "role": "pocket"}, {"entity_id": crossing, "role": "island"}]
        h = self.c.preview_engraving_intent(assignments, **self.c.guard())["draft_hash"]
        source = self.c.inspect_engraving_region(assignments, h, rim, [crossing], **self.c.guard())["islands"][0]
        self.ready(dialog, rim, crossing)
        self.check(dialog)
        self.assertIn("核对未通过：保留岛与外框有边内交叉", self.text(dialog))
        self.assertIn(f"外框第 {source['perimeter_edge_index'] + 1} 边", self.text(dialog))
        self.assertIn(f"保留岛第 {source['island_edge_index'] + 1} 边", self.text(dialog))
        self.ready(dialog, open_ring, straight)
        self.no_report(dialog)
        self.check(dialog)
        self.assertIn("暂不可核对：外框没有原生闭合；不会自动闭合。", self.text(dialog))
        self.assertEqual(self.text(dialog, "Candidate"), "S18 形状候选：无。")
        self.ready(dialog, rim, "unknown-stable-id")
        self.check(dialog)
        self.assertIn("暂不可核对", self.text(dialog))
        self.assertIn("不在", self.text(dialog))
        self.assertEqual(self.text(dialog, "Candidate"), "")
        self.assertEqual(self.state(), before)

    def test_inputs_hide_minimize_cancel_and_switch_never_revive(self):
        rim, straight, circle, *_ = self.geometry()
        before = self.state()
        dialog = self.open()
        self.ready(dialog, rim, straight)
        self.check(dialog)
        self.assertTrue(self.text(dialog))
        _, inner = self.fields(dialog)
        inner.setEditText(circle)
        inner.setEditText(straight)
        self.no_report(dialog)
        self.check(dialog)
        dialog.hide()
        self.app.processEvents()
        dialog.show()
        self.app.processEvents()
        self.no_report(dialog)
        self.check(dialog)
        self.assertTrue(self.text(dialog))
        self.window.showMinimized()
        self.app.processEvents()
        self.window.showNormal()
        dialog.show()
        self.app.processEvents()
        self.no_report(dialog)
        self.check(dialog)
        self.assertTrue(self.text(dialog))
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(self.state(), before)
        new = self.open()
        self.no_report(new)
        self.ready(new, rim, straight)
        self.check(new)
        self.action("二维刀路预览…").trigger()
        self.assertIsNot(self.window._operation_form, new)
        self.assertFalse(new.isVisible())
        self.no_report(new)
        self.assertEqual(self.state(), before)

    def test_revision_and_document_replacement_forever_disable_old_dialog(self):
        rim, straight, *_ = self.geometry()
        for replace in (False, True):
            with self.subTest(replace=replace):
                dialog = self.open()
                self.ready(dialog, rim, straight)
                self.check(dialog)
                self.assertTrue(self.text(dialog))
                if replace:
                    self.c.document = Document()
                    self.window.refresh()
                else:
                    self.c.create_line([1, 1], [2, 2], **self.c.guard())
                self.no_report(dialog)
                outer, _ = self.fields(dialog)
                outer.setEditText("")
                outer.setEditText(rim)
                check = self.widget(dialog, QPushButton, "Check")
                self.assertFalse(check.isEnabled())
                with patch.object(self.c, "preview_engraving_intent") as calls:
                    check.clicked.emit()
                    calls.assert_not_called()
                self.widget(dialog, QPushButton, "Close").click()
                self.assertIsNone(self.window._operation_form)

    def test_reentrant_hide_or_input_change_discards_both_late_stages(self):
        rim, straight, circle, *_ = self.geometry()
        before = self.state()
        dialog = self.open()
        self.ready(dialog, rim, straight)
        real_intent = self.c.preview_engraving_intent

        def hide_and_restore(*args, **kwargs):
            h = real_intent(*args, **kwargs)
            dialog.hide()
            dialog.show()
            return h

        with (patch.object(self.c, "preview_engraving_intent", side_effect=hide_and_restore),
              patch.object(self.c, "inspect_engraving_region") as inspected):
            self.check(dialog)
        inspected.assert_not_called()
        self.no_report(dialog)
        real_region = self.c.inspect_engraving_region

        def edit_and_restore(*args, **kwargs):
            h = real_region(*args, **kwargs)
            _, field = self.fields(dialog)
            field.setEditText(circle)
            field.setEditText(straight)
            return h

        with patch.object(self.c, "inspect_engraving_region", side_effect=edit_and_restore):
            self.check(dialog)
        self.no_report(dialog)
        self.check(dialog)
        self.assertIn("已核对", self.text(dialog))
        self.assertEqual(self.state(), before)

    def test_actual_desktop_gap_uses_bound_commands_and_exact_diameter_relation(self):
        rim, island, *_ = self.geometry()
        self.c.select_entities([rim, island])
        before = self.state()
        guard = self.c.guard()
        assignments = [{"entity_id": rim, "role": "pocket"}, {"entity_id": island, "role": "island"}]
        draft_hash = self.c.preview_engraving_intent(assignments, **guard)["draft_hash"]
        region_hash = self.c.inspect_engraving_region(assignments, draft_hash, rim, [island], **guard)["region_hash"]
        dialog = self.open()
        self.assertEqual(self.diameter(dialog).text(), "")
        self.ready(dialog, rim, island)
        real = self.c.inspect_engraving_linear_island_clearance
        with patch.object(self.c, "inspect_engraving_linear_island_clearance", wraps=real) as calls:
            calls.assert_not_called()  # Neither the last canvas selection nor field edits trigger calculations.
            self.check(dialog)
            calls.assert_called_once_with(assignments, draft_hash, rim, island, region_hash, **guard,
                                          cutter_diameter_mm=None)
            self.assertIn("未声明刀径，未比较", self.text(dialog, "Clearance"))
            for value, text in ((nextafter(5.0, 0), "大于"), (5.0, "等于"), (nextafter(5.0, inf), "小于")):
                with self.subTest(value=value):
                    self.diameter(dialog).setText(str(value))
                    self.no_report(dialog)
                    self.check(dialog)
                    calls.assert_called_with(assignments, draft_hash, rim, island, region_hash, **guard,
                                              cutter_diameter_mm=value)
                    comparison = self.text(dialog, "Clearance")
                    self.assertIn("图纸最小边距：约 5 mm", comparison)
                    self.assertIn("外框第 4 边 · 保留岛第 1 边（原图顺序）", comparison)
                    self.assertIn(f"间距{text}声明刀径 {value} mm", comparison)
            self.assertEqual(calls.call_count, 4)
        self.assertIn("未验证可加工", self.text(dialog, "Scope"))
        self.assertEqual(self.state(), before)

    def test_gap_not_called_for_ineligible_or_bad_input_and_no_stale_number_after_error(self):
        rim, island, circle, crossing, open_ring = self.geometry()
        before = self.state()
        dialog = self.open()
        self.ready(dialog, rim, island)
        self.check(dialog)
        self.assertIn("约 5 mm", self.text(dialog, "Clearance"))
        with patch.object(self.c, "inspect_engraving_linear_island_clearance") as fn:
            for value in ("abc", "-0.25", "0", "inf", "nan", "1e-999"):
                with self.subTest(value=value):
                    self.diameter(dialog).setText(value)
                    self.no_report(dialog)
                    self.check(dialog)
                    self.assertIn("已核对", self.text(dialog))
                    self.assertIn("须为有限正毫米数", self.text(dialog, "Clearance"))
                    self.assertNotIn("约 5 mm", self.text(dialog, "Clearance"))
            self.diameter(dialog).setText("5")
            for pair, expected in (((rim, circle), "矩形外框与圆岛"), ((rim, crossing), "核对未通过"),
                                   ((open_ring, island), "暂不可核对")):
                self.ready(dialog, *pair)
                self.check(dialog)
                self.assertIn(expected, self.text(dialog) + self.text(dialog, "Candidate"))
                self.assertIn("未比较刀径", self.text(dialog, "Clearance"))
            fn.assert_not_called()
        self.ready(dialog, rim, island)
        with patch.object(self.c, "inspect_engraving_linear_island_clearance",
                          side_effect=WorkbenchError("STALE_ENGRAVING_REGION", "区域需重新复核")):
            self.check(dialog)
        self.assertEqual(self.text(dialog, "Clearance"), "暂未测量：区域需重新复核")
        self.assertEqual(self.state(), before)

    def test_late_gap_after_diameter_aba_or_visibility_change_does_not_show(self):
        rim, island, *_ = self.geometry()
        before = self.state()
        dialog = self.open()
        self.ready(dialog, rim, island)
        self.diameter(dialog).setText("5")
        self.check(dialog)
        self.diameter(dialog).setText("6")
        self.diameter(dialog).setText("5")
        self.no_report(dialog)
        real = self.c.inspect_engraving_linear_island_clearance

        def change_and_return(*args, **kwargs):
            report = real(*args, **kwargs)
            self.diameter(dialog).setText("6")
            self.diameter(dialog).setText("5")
            return report

        def hide_and_return(*args, **kwargs):
            report = real(*args, **kwargs)
            dialog.hide()
            dialog.show()
            return report

        for effect in (change_and_return, hide_and_return):
            with patch.object(self.c, "inspect_engraving_linear_island_clearance", side_effect=effect) as seen:
                self.check(dialog)
                seen.assert_called_once()
            self.no_report(dialog)
        self.check(dialog)
        self.assertIn("等于声明刀径", self.text(dialog, "Clearance"))
        self.assertEqual(self.state(), before)
