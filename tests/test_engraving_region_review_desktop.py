"""Actual Qt machining menu; the established read-only region Commands do the work."""

from dataclasses import replace
from decimal import Decimal
from math import inf, nextafter, ulp
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton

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

    def pair_details(self, dialog):
        return self.widget(dialog, QPlainTextEdit, "PairDetails")

    def no_report(self, dialog):
        self.assertEqual([self.text(dialog, key) for key in ("Result", "Candidate", "Clearance")], ["", "", ""])
        self.assertEqual(self.pair_details(dialog).toPlainText(), "")
        self.assertTrue(self.pair_details(dialog).isHidden())

    def make_circle(self, x, y, radius):
        return self.c.create_circle([x, y], radius, **self.c.guard())["entity_id"]

    def add_island(self, dialog, number):
        self.widget(dialog, QPushButton, "AddIsland").click()
        field = self.widget(dialog, QComboBox, f"Island{number}")
        self.assertIsNotNone(field)
        self.assertEqual((field.currentIndex(), field.currentText()), (-1, ""))
        return field

    def test_real_menu_explicit_choices_commands_hash_and_separate_candidate(self):
        rim, straight, circle, *_ = self.geometry()
        self.c.select_entities([rim, straight])
        before = self.state()
        doc_guard = self.c.guard()
        dialog = self.open()
        outer, inner = self.fields(dialog)
        review = self.widget(dialog, QPushButton, "Check")
        scope = self.text(dialog, "Scope")
        self.assertIn("仅核图纸拓扑与边界间距，不生成刀路、未验证可加工", scope)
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

    def test_two_explicit_rectangles_show_only_their_shared_recipe_entry(self):
        rim = self.polygon([(0, 0), (70, 0), (70, 52), (0, 52)])
        a = self.polygon([(9, 11), (24, 11), (24, 27), (9, 27)])
        b = self.polygon([(40, 18), (61, 18), (61, 34), (40, 34)])
        self.c.select_entities([b])
        before = self.state()
        dialog = self.open()
        self.ready(dialog, rim, a)
        second = self.add_island(dialog, 2)
        self.assertFalse(self.widget(dialog, QPushButton, "Check").isEnabled())
        second.setEditText(b)
        self.check(dialog)
        self.assertIn("已核对", self.text(dialog))
        self.assertIn("矩形外框与两个矩形岛", self.text(dialog, "Candidate"))
        details = self.pair_details(dialog).toPlainText()
        self.assertIn(a, details)
        self.assertIn(b, details)
        self.assertIn("相离", details)
        recipe = self.widget(dialog, QPushButton, "OpenRecipe")
        self.assertTrue(recipe.isVisible())
        self.assertEqual(recipe.text(), "双矩形岛离线配方…")
        self.assertFalse(self.diameter(dialog).isEnabled())
        second.setEditText(a)
        self.no_report(dialog)
        self.assertTrue(recipe.isHidden())
        self.assertFalse(self.widget(dialog, QPushButton, "Check").isEnabled())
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
        rim, island, _, crossing, open_ring = self.geometry()
        touching = self.make_circle(3, 20, 3)
        before = self.state()
        dialog = self.open()
        self.ready(dialog, rim, island)
        self.check(dialog)
        self.assertIn("约 5 mm", self.text(dialog, "Clearance"))
        with (patch.object(self.c, "inspect_engraving_linear_island_clearance") as fn,
              patch.object(self.c, "inspect_engraving_round_island_clearance") as round_gap):
            for value in ("abc", "-0.25", "0", "inf", "nan", "1e-999"):
                with self.subTest(value=value):
                    self.diameter(dialog).setText(value)
                    self.no_report(dialog)
                    self.check(dialog)
                    self.assertIn("已核对", self.text(dialog))
                    self.assertIn("须为有限正毫米数", self.text(dialog, "Clearance"))
                    self.assertNotIn("约 5 mm", self.text(dialog, "Clearance"))
            self.diameter(dialog).setText("5")
            for pair, expected in (((rim, touching), "保留岛与外框相切"), ((rim, crossing), "核对未通过"),
                                   ((open_ring, island), "暂不可核对")):
                self.ready(dialog, *pair)
                self.check(dialog)
                self.assertIn(expected, self.text(dialog) + self.text(dialog, "Candidate"))
                self.assertIn("未比较刀径", self.text(dialog, "Clearance"))
            fn.assert_not_called()
            round_gap.assert_not_called()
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

    def test_actual_multiple_disjoint_round_islands_keep_literal_ids_and_submitted_order(self):
        rim = self.polygon([(0, 0), (64, 0), (64, 48), (0, 48)])
        a, b = self.make_circle(12, 15, 3), self.make_circle(33, 25, 5)
        tag, complex_id = "<b>圆甲&</b>", " 乙<em>\n\u202e"
        document = self.c.document
        names = {a: tag, b: complex_id}
        document.edit(replace(document.drawing, entities=tuple(
            replace(row, id=names[row.id]) if row.id in names else row for row in document.drawing.entities
        )))
        self.c.select_entities([rim, tag, complex_id])
        before = self.state()
        guard = self.c.guard()
        dialog = self.open()
        outer, first = self.fields(dialog)
        self.assertEqual((outer.currentText(), first.currentText()), ("", ""))
        self.assertIsNone(self.widget(dialog, QComboBox, "Island2"))
        second = self.add_island(dialog, 2)
        outer.setCurrentIndex(outer.findData(rim))
        first.setCurrentIndex(first.findData(complex_id))
        second.setCurrentIndex(second.findData(tag))
        assignments = [{"entity_id": rim, "role": "pocket"}, {"entity_id": complex_id, "role": "island"},
                       {"entity_id": tag, "role": "island"}]
        real_preview = self.c.preview_engraving_intent
        draft_hash = real_preview(assignments, **guard)["draft_hash"]
        with (patch.object(self.c, "preview_engraving_intent", wraps=real_preview) as preview,
              patch.object(self.c, "inspect_engraving_region", wraps=self.c.inspect_engraving_region) as inspect,
              patch.object(self.c, "inspect_engraving_linear_island_clearance") as clearance):
            preview.assert_not_called()
            self.check(dialog)
            preview.assert_called_once_with(assignments, **guard)
            inspect.assert_called_once_with(assignments, draft_hash, rim, [complex_id, tag], **guard)
            clearance.assert_not_called()
        self.assertIn("已核对：2 个指定保留岛", self.text(dialog))
        self.assertIn("矩形外框与圆岛", self.text(dialog, "Candidate"))
        details = self.pair_details(dialog)
        self.assertFalse(details.isHidden())
        self.assertTrue(details.isReadOnly())
        pair, = [row for row in details.toPlainText().splitlines() if " 与 " in row]
        self.assertIn(r'保留岛 1 ID " 乙<em>\n\u202e"', pair)
        self.assertIn('保留岛 2 ID "<b>圆甲&</b>"：相离。', pair)
        self.assertNotIn("\u202e", details.toPlainText())
        self.assertEqual(self.state(), before)

    def test_invalid_round_pairs_explain_actual_relation_and_mixed_is_unassessed(self):
        rim = self.polygon([(0, 0), (50, 0), (50, 35), (0, 35)])
        first = self.make_circle(11, 13, 4)
        touching = self.make_circle(19, 13, 4)
        overlapping = self.make_circle(18, 13, 4)
        nested = self.make_circle(12, 13, 2)
        wall_contact = self.make_circle(4, 26, 4)
        polygon = self.polygon([(30, 12), (35, 12), (35, 15), (30, 15)])
        before = self.state()
        dialog = self.open()
        self.ready(dialog, rim, first)
        self.diameter(dialog).setText("5")
        second = self.add_island(dialog, 2)
        self.assertFalse(self.diameter(dialog).isEnabled())
        for key, label in ((touching, "相切"), (overlapping, "重叠或套叠"), (nested, "重叠或套叠"),
                           (wall_contact, "相离")):
            second.setEditText(key)
            self.check(dialog)
            text = self.pair_details(dialog).toPlainText()
            self.assertIn(f'与 保留岛 2 ID "{key}"：{label}。', text)
            self.assertIn("核对未通过", self.text(dialog))
            if key == wall_contact:
                self.assertIn("保留岛与外框相切", text)
            self.assertIn("未比较刀径", self.text(dialog, "Clearance"))
            self.assertNotIn("图纸最小边距", self.text(dialog, "Clearance"))
        second.setEditText(polygon)
        self.check(dialog)
        text = self.pair_details(dialog).toPlainText()
        self.assertIn("暂不可核对", self.text(dialog))
        self.assertIn("没有已核对的岛对", text)
        self.assertNotIn("：相离。", text)
        self.assertIn(polygon, text)
        self.assertEqual(self.state(), before)

    def test_scope_cap_and_duplicates_never_dispatch_partial_requests(self):
        rim = self.polygon([(0, 0), (40, 0), (40, 40), (0, 40)])
        nine = [self.make_circle(6 + (i % 3) * 11, 7 + (i // 3) * 10, 1.5) for i in range(9)]
        before = self.state()
        dialog = self.open()
        self.ready(dialog, rim, nine[0])
        last = None
        for number in range(2, 9):
            last = self.add_island(dialog, number)
            last.setEditText(nine[number-1])
        add = self.widget(dialog, QPushButton, "AddIsland")
        self.assertFalse(add.isEnabled())
        add.clicked.emit()
        self.assertIsNone(self.widget(dialog, QComboBox, "Island9"))
        check = self.widget(dialog, QPushButton, "Check")
        with patch.object(self.c, "preview_engraving_intent") as dispatch:
            for invalid in (rim, nine[0], ""):
                last.setEditText(invalid)
                self.assertFalse(check.isEnabled())
                if invalid:
                    self.assertIn("都须不同", self.text(dialog, "SelectionHint"))
                check.clicked.emit()
                self.no_report(dialog)
            dispatch.assert_not_called()
        last.setEditText(nine[7])
        self.check(dialog)
        details = self.pair_details(dialog).toPlainText()
        self.assertEqual(sum(" 与 " in row for row in details.splitlines()), 28)
        self.assertNotIn(nine[8], details)
        self.widget(dialog, QPushButton, "RemoveIsland").click()
        self.no_report(dialog)
        self.assertIsNone(self.widget(dialog, QComboBox, "Island8"))
        self.assertTrue(add.isEnabled())
        self.add_island(dialog, 8)
        self.assertFalse(check.isEnabled())
        self.no_report(dialog)
        self.assertEqual(self.state(), before)

    def test_multiple_details_clear_on_reentrant_aba_hide_and_document_revision(self):
        rim, *_ = self.geometry()
        first, second, third = self.make_circle(12, 9, 2), self.make_circle(23, 21, 2), self.make_circle(30, 25, 2)
        before = self.state()
        dialog = self.open()
        self.ready(dialog, rim, first)
        field = self.add_island(dialog, 2)
        field.setEditText(second)
        self.check(dialog)
        self.assertFalse(self.pair_details(dialog).isHidden())
        field.setEditText(third)
        field.setEditText(second)
        self.no_report(dialog)
        inspect = self.c.inspect_engraving_region

        def change_and_return(*args, **kwargs):
            payload = inspect(*args, **kwargs)
            field.setEditText(third)
            field.setEditText(second)
            return payload

        with patch.object(self.c, "inspect_engraving_region", side_effect=change_and_return):
            self.check(dialog)
            self.no_report(dialog)
        self.check(dialog)
        dialog.hide()
        dialog.show()
        self.no_report(dialog)
        self.check(dialog)
        self.assertIn(second, self.pair_details(dialog).toPlainText())
        self.assertEqual(self.state(), before)
        self.c.create_line([1, 1], [2, 2], **self.c.guard())
        self.no_report(dialog)
        for name in ("Check", "AddIsland", "RemoveIsland"):
            self.assertFalse(self.widget(dialog, QPushButton, name).isEnabled())

    def test_round_gap_for_two_outer_kinds_uses_current_review_and_precise_diameter(self):
        straight_rim = self.polygon([(0, 0), (72, 0), (72, 54)])
        near_island = self.make_circle(30, 15, 2)
        # A separate, translated drawing: the 3-4-5 centre displacement leaves a nine-mm gap.
        circular_rim = self.make_circle(703_250.25, -496_140.5, 17)
        far_island = self.make_circle(703_247.25, -496_136.5, 3)
        self.c.select_entities([near_island, straight_rim])
        before = self.state()
        dialog = self.open()
        self.assertEqual(self.diameter(dialog).text(), "")
        self.assertEqual(self.fields(dialog)[0].currentText(), "")
        self.assertEqual(self.fields(dialog)[1].currentText(), "")
        guard = self.c.guard()
        reader = self.c.inspect_engraving_round_island_clearance
        with (patch.object(self.c, "inspect_engraving_round_island_clearance", wraps=reader) as round_calls,
              patch.object(self.c, "inspect_engraving_linear_island_clearance") as linear_calls):
            for outer, island, distance, witness in ((straight_rim, near_island, 4., "外框第 3 边（原图顺序）"),
                                                     (circular_rim, far_island, 9., "圆形外框没有直边编号。")):
                self.diameter(dialog).clear()
                self.ready(dialog, outer, island)
                self.no_report(dialog)
                assignments = [{"entity_id": outer, "role": "pocket"}, {"entity_id": island, "role": "island"}]
                draft_hash = self.c.preview_engraving_intent(assignments, **guard)["draft_hash"]
                review = self.c.inspect_engraving_region(assignments, draft_hash, outer, [island], **guard)
                for value, relation in ((None, "未声明刀径，未比较"), (nextafter(distance, 0), "大于声明刀径"),
                                        (distance, "等于声明刀径"), (nextafter(distance, inf), "小于声明刀径")):
                    before_click = round_calls.call_count
                    self.diameter(dialog).setText("" if value is None else str(value))
                    self.no_report(dialog)
                    self.assertEqual(round_calls.call_count, before_click)
                    self.check(dialog)
                    round_calls.assert_called_with(assignments, draft_hash, outer, island, review["region_hash"],
                                                   **guard, cutter_diameter_mm=value)
                    self.assertEqual(round_calls.call_count, before_click + 1)
                    visual = self.text(dialog, "Clearance")
                    self.assertIn(f"图纸最小边距：约 {distance:g} mm", visual)
                    self.assertIn(witness, visual)
                    self.assertIn(relation, visual)
                    self.assertNotIn("保留岛第", visual)  # A circle is not a finite straight edge.
                    self.assertIn("未验证可加工", self.text(dialog, "Scope"))
            linear_calls.assert_not_called()
        self.assertEqual(self.state(), before)

    def test_round_gap_keeps_shared_decimal_tiny_positive_value_on_screen(self):
        outer = self.polygon([(0, -40), (46, -40), (46, 36), (-32, 36), (-32, 0), (0, 0)])
        tiny = ulp(0.0)
        island = self.make_circle(1.5, tiny, 1.5)
        assignments = [{"entity_id": outer, "role": "pocket"}, {"entity_id": island, "role": "island"}]
        guard = self.c.guard()
        draft_hash = self.c.preview_engraving_intent(assignments, **guard)["draft_hash"]
        checked = self.c.inspect_engraving_region(assignments, draft_hash, outer, [island], **guard)
        gap = self.c.inspect_engraving_round_island_clearance(
            assignments, draft_hash, outer, island, checked["region_hash"], **guard, cutter_diameter_mm=tiny,
        )
        shown = gap["minimum_gap_mm_approx"]
        self.assertGreater(Decimal(shown), 0)
        self.assertEqual(float(shown), 0.)  # No binary64 rounding of the actual decimal string in the UI.
        before = self.state()
        dialog = self.open()
        self.ready(dialog, outer, island)
        self.diameter(dialog).setText(str(tiny))
        self.check(dialog)
        result = self.text(dialog, "Clearance")
        self.assertIn(f"约 {shown} mm", result)
        self.assertIn("外框第 5 边", result)
        self.assertIn("小于声明刀径", result)
        self.assertEqual(self.state(), before)

    def test_round_gap_rejects_bad_diameter_and_multiple_then_retires_late_or_stale_reply(self):
        rim, _, island, *_ = self.geometry()
        another = self.make_circle(9, 9, 2)
        unchanged = self.state()
        dialog = self.open()
        self.ready(dialog, rim, island)
        diameter = self.diameter(dialog)
        diameter.setText("5")
        self.check(dialog)
        self.assertIn("图纸最小边距", self.text(dialog, "Clearance"))
        reader = self.c.inspect_engraving_round_island_clearance
        with patch.object(self.c, "inspect_engraving_round_island_clearance") as round_calls:
            for invalid in ("NaN", "Inf", "0", "-1", "文本", "1e-999"):
                diameter.setText(invalid)
                self.no_report(dialog)
                self.check(dialog)
                self.assertIn("须为有限正毫米数", self.text(dialog, "Clearance"))
            diameter.setText("5")
            secondary = self.add_island(dialog, 2)
            secondary.setEditText(another)
            self.check(dialog)
            self.assertIn("相离", self.pair_details(dialog).toPlainText())
            self.assertIn("未比较刀径", self.text(dialog, "Clearance"))
            round_calls.assert_not_called()
        self.widget(dialog, QPushButton, "RemoveIsland").click()
        self.no_report(dialog)

        def return_after_aba(*args, **kwargs):
            gap = reader(*args, **kwargs)
            diameter.setText("6")
            diameter.setText("5")
            return gap

        def return_after_hide(*args, **kwargs):
            gap = reader(*args, **kwargs)
            dialog.hide()
            dialog.show()
            return gap

        for event in (return_after_aba, return_after_hide):
            with patch.object(self.c, "inspect_engraving_round_island_clearance", side_effect=event) as seen:
                self.check(dialog)
                seen.assert_called_once()
            self.no_report(dialog)
        self.check(dialog)
        self.assertIn("图纸最小边距", self.text(dialog, "Clearance"))
        self.assertEqual(self.state(), unchanged)

        def return_after_edit(*args, **kwargs):
            gap = reader(*args, **kwargs)
            self.c.create_line([1, 1], [4, 4], **self.c.guard())
            return gap

        with patch.object(self.c, "inspect_engraving_round_island_clearance", side_effect=return_after_edit):
            self.check(dialog)
        self.no_report(dialog)
        self.assertFalse(self.widget(dialog, QPushButton, "Check").isEnabled())
