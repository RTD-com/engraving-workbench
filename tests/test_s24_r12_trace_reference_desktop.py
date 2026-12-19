"""Qt-offscreen review of explicit named R12 references, never machine acceptance."""

from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QTabWidget
from shiboken6 import isValid

from engraving import eng_reference_compare as compare, storage
from engraving.r12_source_panel import LOOKUP_TITLE
from engraving.r12_trace_reference_panel import R12TraceReferencePanel
import test_s17_r12_trace_toolpath as trace
import test_s22_r12_trace_points_desktop as point_ui
from test_s24_eng_reference_compare import archive
from test_s24_project_r12_trace_eng_reference import reference_blocks


_PATH = "示例参考.ENG"
_SNAPSHOT = "_project_r12_trace_eng_comparison_snapshot"
_FIELDS = ("BlockIndex", "RecordStart", "RecordCount", "ActionStart", "ActionCount", "TranslateX", "TranslateY", "TranslateZ")
_MAPPINGS = ((0, 0, 12, 0, 3, 2., -2., .5), (1, 0, 2, 5, 1, -6., 5., -.25),
             (2, 0, 3, 7, 4, 2., -2., 0.), (3, 0, 1, 14, 1, 0., 0., 0.))


class R12TraceReferenceDesktopTests(unittest.TestCase):
    def project(self, origin=trace.FAR, *, stale=False):
        helper = point_ui.DesktopR12TracePointsTests()
        self.addCleanup(helper.doCleanups)
        h, record, support = helper.project(origin, stale=stale)
        blocks = reference_blocks()
        first, cw = blocks[0], blocks[2]
        # Additional repeats force pagination. Same CW geometry but wrong
        # reference direction gives an explicit difference on the next page.
        blocks[0] = (*first[:4], (*first[4], *((7, 14., 17., -2.5),) * 9), first[5])
        blocks[2] = (*cw[:4], (*cw[4][:-1], (17, *cw[4][-1][1:])), cw[5])
        self.raw = archive(blocks)[0]
        self.file = h.root / _PATH
        self.file.write_bytes(self.raw)
        return h, record, support

    def form(self, h, support, *, bind=True):
        p = support.saved(h)
        p.tabs = p.dialog.findChild(QTabWidget, "r12SavedTraceReviewTabs")
        p.reference = p.tabs.findChild(R12TraceReferencePanel, "r12TraceReferencePanel")
        self.assertIsNotNone(p.reference)
        p.s24 = p.tabs.indexOf(p.reference)
        self.assertGreater(p.s24, 0)
        self.assertFalse(p.tabs.isTabEnabled(p.s24))
        self.assertFalse(p.reference.run.isEnabled())
        self.empty(p.reference)
        if bind:
            p.recalculate.click()
            self.assertTrue(p.tabs.isTabEnabled(p.s24), p.status.text())
            p.tabs.setCurrentIndex(p.s24)
            h.app.processEvents()
            self.assertTrue(p.reference.isVisible())
            self.blank(p.reference)
        return p

    def empty(self, panel):
        view = panel.review
        self.assertIsNone(view.snapshot)
        self.assertFalse(view.timer.isActive())
        self.assertFalse(view.next.isEnabled() or view.previous.isEnabled())
        self.assertEqual(view.rows.rowCount(), 0)
        self.assertEqual(view.pairs.count(), 0)
        self.assertEqual(view.summary.text(), "")
        self.assertEqual(view.detail.toPlainText(), "")

    def blank(self, panel):
        self.assertEqual([f.text() for f in (panel.path, panel.position, panel.angle)], ["", "", ""])
        self.assertFalse(panel.units.isChecked())
        self.assertEqual(panel.mappings.count(), 1)
        self.blank_mapping(panel.mappings.widget(0))
        self.assertFalse(panel.run.isEnabled())

    def blank_mapping(self, mapping):
        self.assertTrue(all(mapping.lines[field].text() == "" for field in _FIELDS))
        self.assertIsNone(mapping.frame.currentData())
        self.assertFalse(mapping.aligned.isChecked())

    def populate(self, panel, *, path=True):
        if path:
            panel.path.setText(_PATH)
        panel.position.setText("0")
        panel.angle.setText("0")
        panel.units.setChecked(True)
        for i, values in enumerate(_MAPPINGS):
            if i >= panel.mappings.count():
                panel.add.click()
            form = panel.mappings.widget(i)
            self.blank_mapping(form)
            for key, value in zip(_FIELDS, values, strict=True):
                form.lines[key].setText(str(value))
            form.frame.setCurrentIndex(1)
            form.aligned.setChecked(True)
        self.assertTrue(panel.run.isEnabled())

    def test_actual_saved_menu_explicit_mapping_and_true_original_rows_on_two_pages(self):
        for origin in ([11.25, -9.5], trace.FAR):
            with self.subTest(origin=origin):
                h, record, support = self.project(origin)
                c = h.c
                c.select_entities([h.ids[2], h.ids[7]])  # The coincident twin is not a saved source.
                before = h.snapshot()
                with (patch.object(compare, "read_reference", wraps=compare.read_reference) as opened,
                      patch.object(storage, "save_project", side_effect=AssertionError("unexpected project write"))):
                    p = self.form(h, support)
                    v, view = p.reference, p.reference.review
                    v.run.clicked.emit()
                    opened.assert_not_called()
                    self.assertIn(str(origin[0]), v.source.text())
                    self.populate(v)
                    v.units.setChecked(False)
                    self.assertFalse(v.run.isEnabled())
                    v.units.setChecked(True)
                    opened.assert_not_called()
                    v.run.click()
                    opened.assert_called_once()
                    self.assertIsNotNone(view.snapshot, v.error.text())
                    self.assertEqual(view.rows.rowCount(), 12)
                    self.assertIn("几何在容差内 3", view.summary.text())
                    self.assertIn("有差异 1", view.summary.text())
                    self.assertIn("不可比 4", view.summary.text())
                    self.assertIn("仅参考有记录 10", view.summary.text())
                    self.assertIn("仅计划有动作 1", view.summary.text())
                    self.assertIn("不判定匹配", view.summary.text())
                    self.assertEqual(view.rows.item(0, 1).text(), "不可比")
                    view.rows.setCurrentCell(0, 0)
                    self.assertIn("进刀（非比较切段）", view.detail.toPlainText())
                    self.assertNotIn("实际切段见证：", view.detail.toPlainText())
                    view.rows.setCurrentCell(1, 0)
                    self.assertIn("R12 原 #3", view.detail.toPlainText())
                    self.assertIn("+90.0°", view.detail.toPlainText())
                    self.assertIn("原 #3", view.rows.item(1, 3).text())
                    view.rows.setCurrentCell(3, 0)
                    self.assertIn("原地重复", view.detail.toPlainText())
                    self.assertIn("计划：本区间无对应动作", view.detail.toPlainText())

                    view.next.click()
                    self.assertEqual((view.offset, view.rows.rowCount()), (12, 7))
                    view.rows.setCurrentCell(0, 0)
                    self.assertIn("原 #1", view.detail.toPlainText())
                    self.assertNotIn(h.ids[2], view.detail.toPlainText())
                    view.rows.setCurrentCell(4, 0)
                    reversed_arc = view.detail.toPlainText()
                    for value in ("R12 原 #8", h.ids[8], "+180.0°", "-180.0°", "弧方向：有差异"):
                        self.assertIn(value, reversed_arc)
                    view.rows.setCurrentCell(5, 0)
                    self.assertIn("仅计划有动作", view.detail.toPlainText())
                    view.previous.click()
                    view.pairs.setCurrentIndex(3)
                    self.assertEqual(view.offset, 18)
                    opened.assert_called_once()  # No S24 body re-read on roll, jump or locate.

                    guard = {"plan_id": record["id"], "name": record["name"], "record_hash": record["record_hash"],
                             **c.guard(), "review_hash": v.source.toolTip()}
                    spec = {"units": "mm", "position_tolerance_mm": 0., "angle_tolerance_deg": 0.,
                            "pairs": [v.mappings.widget(i).spec() for i in range(v.mappings.count())]}
                    expected = c.call_local("compare_eng_reference_to_project_r12_trace_plan",
                                            guard | {"path": _PATH, "spec": spec}, h.root)
                    self.assertEqual(view.snapshot.summary(), expected)
                    self.assertEqual(expected["interblock_motion"], "not_inferred")
                    self.assertFalse(expected["can_write_eng"])
                self.assertEqual(h.snapshot(), before)
                self.assertEqual((h.window.canvas._preview, h.window.canvas._preview_references), ((), ()))

    def test_invalid_literals_mapping_order_and_paths_never_open_reference_payload(self):
        h, _, support = self.project()
        v = self.form(h, support).reference
        with patch.object(compare, "read_reference", wraps=compare.read_reference) as opened:
            with patch("engraving.r12_trace_reference_panel.QFileDialog.getOpenFileName",
                       return_value=(str(h.root.parent / "outside.ENG"), "")):
                v.pick.click()
            self.assertIn("PATH_OUTSIDE_WORKSPACE", v.error.text())
            self.assertEqual(v.path.text(), "")
            with patch("engraving.r12_trace_reference_panel.QFileDialog.getOpenFileName",
                       return_value=(str(self.file), "")):
                v.pick.click()
            self.assertEqual(v.path.text(), _PATH)
            self.populate(v, path=False)
            last = v.mappings.widget(3)
            last.aligned.setChecked(False)
            self.assertFalse(v.run.isEnabled())
            last.aligned.setChecked(True)
            for field, bad in ((v.position, "1e-5000"), (v.angle, "NaN"),
                               (last.lines["ActionCount"], "1.5"), (last.lines["ActionStart"], "1")):
                good = field.text()
                field.setText(bad)
                v.run.click()
                self.assertIn("未显示参考对照", v.error.text())
                self.empty(v)
                field.setText(good)
            v.mappings.tabBar().moveTab(0, 1)
            v.run.click()
            self.assertIn("INVALID_ENG_COMPARE_SPEC", v.error.text())
            v.mappings.tabBar().moveTab(1, 0)
            opened.assert_not_called()
            for path in ("../outside.ENG", _PATH + ":stream"):
                v.path.setText(path)
                v.run.click()
                self.assertIn("PATH_OUTSIDE_WORKSPACE", v.error.text())
                self.empty(v)
        v.path.setText(_PATH)
        v.run.click()
        self.assertIsNotNone(v.review.snapshot, v.error.text())

    def test_same_byte_replacement_and_wrong_page_clear_existing_view_without_recompute(self):
        h, _, support = self.project()
        v = self.form(h, support).reference
        self.populate(v)
        v.run.click()
        self.assertIsNotNone(v.review.snapshot, v.error.text())
        replacement = self.file.with_name("同内容.ENG")
        replacement.write_bytes(self.raw)
        replacement.replace(self.file)
        with patch.object(compare, "read_reference", side_effect=AssertionError("old page re-read reference body")):
            v.review.next.click()
        self.assertIn("ENG_REFERENCE_CHANGED", v.error.text())
        self.empty(v)
        v.run.click()
        self.assertIsNotNone(v.review.snapshot, v.error.text())
        parse = compare.Snapshot.page

        def wrong_page(snap, offset, limit):
            page = parse(snap, offset, limit)
            page["rows"][0]["plan_r12_witness"]["ordinal"] = 2
            return page

        with patch.object(compare.Snapshot, "page", wrong_page):
            v.review.next.click()
        self.assertIn("PREVIEW_MISMATCH", v.error.text())
        self.empty(v)

        v.run.click()
        self.assertIsNotNone(v.review.snapshot, v.error.text())

        def changed_mapping(snap, offset, limit):
            page = parse(snap, offset, limit)
            v.position.setText("1")
            v.position.setText("0")
            return page

        with (patch.object(compare.Snapshot, "page", changed_mapping),
              patch.object(compare, "read_reference", side_effect=AssertionError("changed input auto-recomputed"))):
            v.review.next.click()
        self.empty(v)
        self.assertTrue(v.run.isEnabled())  # Fresh explicit compare only.
        self.assertEqual(self.file.read_bytes(), self.raw)

    def test_recompute_input_or_tab_aba_has_no_reference_read_and_no_late_page(self):
        for change in ("input", "tab"):
            with self.subTest(change=change):
                h, _, support = self.project()
                p = self.form(h, support)
                v, c = p.reference, h.c
                self.populate(v)
                genuine = c._r12_trace_toolpath_snapshot
                before = h.snapshot()

                def late(*args, **kwargs):
                    snapshot = genuine(*args, **kwargs)
                    v.run.clicked.emit()
                    if change == "input":
                        v.angle.setText("1")
                        v.angle.setText("0")
                    else:
                        p.tabs.setCurrentIndex(0)
                        p.tabs.setCurrentIndex(p.s24)
                    return snapshot

                with (patch.object(c, "_r12_trace_toolpath_snapshot", side_effect=late) as recomputed,
                      patch.object(compare, "read_reference") as unread):
                    v.run.click()
                    recomputed.assert_called_once()
                    unread.assert_not_called()
                self.empty(v)
                self.assertEqual(h.snapshot(), before)
                if change == "tab":
                    self.blank(v)

    def test_late_selection_command_or_hide_never_reopens_outgoing_comparison(self):
        for change in ("selection", "menu", "hide"):
            with self.subTest(change=change):
                h, _, support = self.project()
                p = self.form(h, support)
                v, c = p.reference, h.c
                self.populate(v)
                genuine = getattr(c, _SNAPSHOT)
                before, drawing = c.guard(), c.document.drawing

                def late(*args, **kwargs):
                    snapshot = genuine(*args, **kwargs)
                    if change == "selection":
                        c.select_entities([h.ids[7]])
                        c.select_entities([])
                    elif change == "menu":
                        h.action("文件", LOOKUP_TITLE).trigger()
                    else:
                        p.dialog.hide()
                        p.dialog.show()
                    return snapshot

                with patch.object(c, _SNAPSHOT, side_effect=late) as invoked:
                    v.run.click()
                    if isValid(v):
                        v.run.clicked.emit()
                invoked.assert_called_once()
                if change == "menu":
                    self.assertEqual(h.window._operation_form.objectName(), "r12SourceLookupDialog")
                if isValid(v):
                    self.empty(v)
                    self.assertFalse(p.tabs.isTabEnabled(p.s24))
                self.assertEqual(c.guard(), before)
                self.assertIs(c.document.drawing, drawing)

    def test_foreign_report_and_unrecalculated_or_stale_plan_do_not_open_comparison(self):
        h, _, support = self.project()
        p = self.form(h, support)
        v = p.reference
        self.populate(v)
        genuine = getattr(h.c, _SNAPSHOT)

        def foreign(*args, **kwargs):
            snapshot = genuine(*args, **kwargs)
            metadata = json.loads(snapshot.metadata)
            metadata["source_review_hash"] = "0"*64
            return replace(snapshot, metadata=json.dumps(metadata))

        with patch.object(h.c, _SNAPSHOT, side_effect=foreign):
            v.run.click()
        self.empty(v)
        self.assertIn("PREVIEW_MISMATCH", v.error.text())

        h.c.set_contour_roles([{"entity_id": h.ids[1], "role": "outline"}], **h.c.guard())
        p = self.form(h, support, bind=False)
        self.assertIn("ROLE_NOT_ON_LINE", p.evidence.toPlainText())
        self.assertFalse(p.recalculate.isEnabled())
        with patch.object(h.c, _SNAPSHOT) as unopened:
            p.reference.run.clicked.emit()
        unopened.assert_not_called()
        self.empty(p.reference)
