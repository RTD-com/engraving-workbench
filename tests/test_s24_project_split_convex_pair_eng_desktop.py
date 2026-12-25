"""Actual dedicated S24 machining menu, v19 reopen, scope and frozen Qt demarcation."""

from dataclasses import replace
import json
import os
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QLabel, QLineEdit, QScrollArea, QTabWidget

from engraving import eng_reference_compare as compare
from engraving.eng_comparison_panel import ORDERED_MENU_TITLE, SPLIT_CONVEX_DIALOG_TITLE, SPLIT_CONVEX_MENU_TITLE
from engraving.mcp_bridge import make_server
from test_s24_eng_reference_compare import archive
import test_s24_eng_comparison_desktop as desktop
import test_s24_project_split_convex_recipe_pair_eng as core

_BUILD = "_split_convex_recipe_pair_eng_comparison"
_BIND = "read_project_split_convex_recipe_pair_plan"
_MAP = {"BlockIndex": "block_index", "RecordStart": "record_start", "RecordCount": "record_count",
        "ActionStart": "action_start", "ActionCount": "action_count",
        "PositionTolerance": "position_tolerance_mm", "AngleTolerance": "angle_tolerance_deg"}
_AXES = ("TranslateX", "TranslateY", "TranslateZ")


class SplitConvexPairComparisonDesktopTests(unittest.TestCase):
    setUpClass = classmethod(desktop.S24EngComparisonDesktopTests.setUpClass.__func__)
    action = desktop.S24EngComparisonDesktopTests.action
    button = desktop.S24EngComparisonDesktopTests.button
    widget = staticmethod(desktop.S24EngComparisonDesktopTests.widget)
    review = desktop.S24EngComparisonDesktopTests.review
    assert_clear = desktop.S24EngComparisonDesktopTests.assert_clear

    state = core.SavedSplitPairEngCompareTests.state
    draft = core.SavedSplitPairEngCompareTests.draft
    comparison_case = core.SavedSplitPairEngCompareTests.comparison_case
    identity = core.SavedSplitPairEngCompareTests.identity
    trial = core.SavedSplitPairEngCompareTests.trial
    prepare = core.SavedSplitPairEngCompareTests.prepare

    def setUp(self):
        desktop.S24EngComparisonDesktopTests.setUp(self)
        self.workspace = self.root
        self.server = make_server(self.root)

    def act(self, text):
        next(action for action in self.window.actions() if action.text() == text).trigger()
        self.app.processEvents()

    def save(self, name):
        path = self.workspace / name
        with patch("engraving.desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.act("另存为")
        return json.loads(path.read_bytes())

    def reopen(self, name):
        with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(self.workspace / name), "")):
            self.act("打开工程")

    def tool(self, name, arguments, *, error=False):
        if name == "import_dxf":
            return self.c.import_dxf(**(arguments | {"path": self.root / arguments["path"]}))
        if name == core.v19._CONFIRM:
            return self.c.confirm_project_split_convex_recipe_pair_plan(**arguments)
        return core.SavedSplitPairEngCompareTests.tool(self, name, arguments, error=error)

    def open(self):
        self.action(SPLIT_CONVEX_MENU_TITLE).trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertIsInstance(dialog, QDialog)
        self.assertEqual(dialog.windowTitle(), SPLIT_CONVEX_DIALOG_TITLE)
        return dialog

    def selectors(self, dialog):
        return self.widget(dialog, QComboBox, "PairSource"), self.widget(dialog, QTabWidget, "Mappings")

    def bind(self, dialog, record):
        selector, tabs = self.selectors(dialog)
        selector.setCurrentIndex(next(i for i in range(1, selector.count())
                                      if selector.itemData(i)["id"] == record["id"]))
        self.assertTrue(self.button(dialog, "BindSources").isEnabled())
        self.button(dialog, "BindSources").click()
        self.assertEqual(tabs.count(), 2, dialog.findChild(QLabel, "error").text())
        self.assertFalse(tabs.isMovable())
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        return tabs

    def fields(self, dialog, request, current):
        _, tabs = self.selectors(dialog)
        self.widget(dialog, QLineEdit, "Path").setText(request["path"])
        for i, (mapping, lane) in enumerate(zip(request["spec"]["pairs"], current["operations"], strict=True)):
            panel = tabs.widget(i)
            self.assertIn(lane["operation_id"], self.widget(panel, QLabel, "OperationId").text())
            details = self.widget(panel, QLabel, "OperationNote").text()
            self.assertIn(lane["frame"]["frame_id"], details)
            self.assertTrue(all(str(value) in details for value in lane["frame"]["origin_drawing_xy_mm"]))
            self.assertIn("无岛清料" if lane["kind"] == core._KIND else "沿线", tabs.tabText(i))
            frame = self.widget(panel, QComboBox, "WorkFrame")
            self.assertIsNone(frame.currentData())
            self.assertEqual(frame.itemData(1), mapping["work_frame_id"])
            frame.setCurrentIndex(1)
            for field, value in ({key: mapping[name] for key,name in _MAP.items()} |
                                 dict(zip(_AXES,mapping["reference_to_work_mm"],strict=True))).items():
                entry = self.widget(panel, QLineEdit, field)
                self.assertEqual(entry.text(), "")
                entry.setText(str(value))
            aligned = self.widget(panel,QCheckBox,"Aligned")
            self.assertFalse(aligned.isChecked())
            self.assertFalse(self.button(dialog, "Prepare").isEnabled())
            aligned.setChecked(True)
        self.assertTrue(self.button(dialog, "Prepare").isEnabled())

    def check_preview(self, *, far):
        args, record, current, _, blocks, _, _, _, _, _ = self.comparison_case(far=far)
        # Additional independently stipulated repeated positions allow real
        # page navigation without changing any planned action or approach.
        tool, mode, key, anchor, records, trailer = blocks[0]
        raw_coords = (3., 9., 1.25)
        blocks[0] = tool, mode, key, anchor, (*records, *((0x07, *raw_coords),)*16), trailer
        args["spec"]["pairs"][0]["record_count"] += 16
        raw, _, offsets = archive(blocks)
        (self.root / args["path"]).write_bytes(raw)
        before, view = self.state(), self.window.canvas.transform()
        dialog = self.open()
        selector, tabs = self.selectors(dialog)
        reviewer = self.review(dialog)
        self.assertEqual(selector.currentIndex(), 0)
        self.assertIsNone(selector.currentData())
        self.assertEqual(tabs.count(), 0)
        self.assertFalse(self.button(dialog, "BindSources").isEnabled())
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.assertEqual(self.widget(dialog, QLineEdit, "Path").text(), "")
        self.assertIsNone(self.widget(dialog, QComboBox, "PlanarSource"))
        self.assertIsNone(self.widget(dialog, QComboBox, "SourceOrder"))
        self.assert_clear(reviewer)
        with (patch.object(self.c, _BIND, wraps=getattr(self.c, _BIND)) as bind,
              patch.object(self.c, _BUILD, wraps=getattr(self.c, _BUILD)) as compute,
              patch.object(compare, "read_reference", wraps=compare.read_reference) as read):
            self.bind(dialog, record)
            bind.assert_called_once_with(**self.identity(record), limit=1)
            compute.assert_not_called()
            read.assert_not_called()
            self.assertIn(args["review_hash"], self.widget(dialog, QLabel, "SourceSummary").text())
            self.fields(dialog, args, current)
            go = self.button(dialog, "Prepare")
            dialog.resize(870, 600)
            self.app.processEvents()
            self.assertTrue(dialog.rect().contains(go.mapTo(dialog, go.rect().center())))
            scroll = dialog.findChild(QScrollArea)
            tabs.setCurrentIndex(1)
            last = self.widget(tabs.widget(1), QCheckBox, "Aligned")
            scroll.ensureWidgetVisible(last)
            self.app.processEvents()
            self.assertTrue(scroll.viewport().rect().contains(last.mapTo(scroll.viewport(), last.rect().center())))
            QTest.mouseClick(go, Qt.MouseButton.LeftButton)
            self.assertIsNotNone(reviewer.snapshot, dialog.findChild(QLabel, "error").text())
            compute.assert_called_once_with(args["path"], args["spec"],
                                           **{k:v for k,v in args.items() if k not in ("path","spec")},
                                           workspace=self.workspace)
            report = reviewer.snapshot.summary()
            self.assertEqual(report["scope"], compare.SPLIT_CONVEX_SCOPE)
            self.assertIn("虚拟横移、进退不判定匹配", reviewer.summary.text())
            self.assertIn("本道容差", reviewer.pair_detail.toPlainText())
            pages = [reviewer.page]
            reviewer.next.click()
            self.assertEqual(reviewer.page["offset"], 12)
            pages.append(reviewer.page)
            trace = int(far)
            if reviewer.pairs.currentIndex() == trace:
                reviewer.pairs.setCurrentIndex(1-trace)
            reviewer.pairs.setCurrentIndex(trace)
            pages.append(reviewer.page)
            reviewer.rows.setCurrentCell(1, 0)
            trace_note = reviewer.detail.toPlainText()
            self.assertIn("参考 XYZ", trace_note)
            self.assertIn("计划工件 XYZ", trace_note)
            self.assertIn(f"0x{offsets[trace][1]:X}", trace_note)
            self.assertIn("扫角 -180.0°（顺时针）", trace_note)
            if far:
                self.assertIn("扫角 +180.0°（逆时针）", trace_note)
                self.assertIn("弧方向：有差异", trace_note)
            reviewer.rows.setCurrentCell(2, 0)
            self.assertIn("不可比", reviewer.detail.toPlainText())
            self.assertIn("保留位置，不与参考判定匹配", reviewer.detail.toPlainText())
            self.assertNotIn("辅助事件", reviewer.detail.toPlainText())
            reviewer.pairs.setCurrentIndex(1-trace)
            pages.append(reviewer.page)
            reviewer.rows.setCurrentCell(0, 0)
            note = reviewer.detail.toPlainText()
            row = reviewer.page["rows"][0]
            self.assertIn("真实清料 · 层 0 · 扫描行 0（零基）", note)
            self.assertIn("见证属于计划", note)
            for side in ("start_edges","end_edges"):
                for edge in row["plan_scan_witness"][side]:
                    self.assertIn(f"原边 {edge['edge_index']} {edge['entity_id']}", note)
            compute.assert_called_once()
            bind.assert_called_once()
            read.assert_called_once()
        self.assertEqual(self.tool(core._COMPARE,args),report)
        for page in pages:
            self.assertEqual(self.tool(core._READ,args | {"comparison_hash":report["comparison_hash"],
                                                         "offset":page["offset"],"limit":12}),page)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.window.canvas.transform(), view)
        dialog.close()
        self.assert_clear(reviewer)

    def test_near_actual_qt_and_registered_page_parity_true_arcs_and_scan_origin(self):
        self.check_preview(far=False)

    def test_mirrored_far_real_saved_order_independent_differences_and_no_reread(self):
        self.check_preview(far=True)

    def test_late_binding_comparison_late_page_and_same_bytes_invalidation(self):
        args, record, current, _, blocks, raw, _, _, _, rail = self.comparison_case()
        dialog = self.open()
        selector, tabs = self.selectors(dialog)
        review = self.review(dialog)
        go, bind = self.button(dialog, "Prepare"), self.button(dialog,"BindSources")
        err = dialog.findChild(QLabel, "error")
        selector.setCurrentIndex(1)
        real_bind = getattr(self.c,_BIND)

        def binding_aba(*a,**kw):
            original = real_bind(*a,**kw)
            selector.setCurrentIndex(0)
            selector.setCurrentIndex(1)
            return original

        with patch.object(self.c,_BIND,side_effect=binding_aba):
            bind.click()
        self.assertEqual(tabs.count(),0)
        self.assertFalse(go.isEnabled())
        self.bind(dialog, record)
        self.fields(dialog, args, current)
        field = self.widget(tabs.widget(1), QLineEdit, "TranslateX")
        text = field.text()
        field.setText("1e-400")
        with patch.object(self.c, _BUILD, side_effect=AssertionError("Invalid nonzero may not be rounded to zero.")):
            go.click()
        self.assertIn("有效数字",err.text())
        self.assert_clear(review)
        field.setText(text)
        real_compute = getattr(self.c,_BUILD)

        def edit_aba(*a, **kw):
            result = real_compute(*a,**kw)
            field.setText("5.625")
            field.setText(text)
            return result

        with patch.object(self.c,_BUILD,side_effect=edit_aba):
            go.click()
        self.assert_clear(review)
        go.click()
        self.assertIsNotNone(review.snapshot,err.text())
        saved_page = compare.Snapshot.page

        def reply_after_revert(snapshot,*a,**kw):
            result = saved_page(snapshot,*a,**kw)
            field.setText("4.25")
            field.setText(text)
            return result

        with patch.object(compare.Snapshot,"page",reply_after_revert):
            review.pairs.setCurrentIndex(1)
        self.assert_clear(review)
        go.click()
        self.assertIsNotNone(review.snapshot,err.text())
        reference = self.workspace / args["path"]
        replacement = reference.with_name("同字节晚替换.ENG")
        replacement.write_bytes(raw)
        info = reference.stat()
        os.utime(replacement,ns=(info.st_atime_ns,info.st_mtime_ns))
        replacement.replace(reference)
        with patch.object(compare, "read_reference", side_effect=AssertionError("Retiring must not read bytes again.")):
            review.rows.setCurrentCell(0,0)
        self.assert_clear(review)
        self.assertIn("ENG_REFERENCE_CHANGED",err.text())
        go.click()
        self.assertIsNotNone(review.snapshot,err.text())
        bad = blocks[1]
        blocks[1] = (*bad[:4], (*bad[4],(0xB1,1.)),bad[-1])
        reference.write_bytes(archive(blocks)[0])
        go.click()
        self.assert_clear(review)
        self.assertIn("UNSUPPORTED_ENG_ENCODING",err.text())
        reference.write_bytes(raw)
        go.click()
        self.assertIsNotNone(review.snapshot,err.text())
        dialog.showMinimized()
        self.app.processEvents()
        dialog.showNormal()
        self.app.processEvents()
        self.assert_clear(review)
        self.assertEqual(tabs.count(),0)
        self.bind(dialog,record)
        self.fields(dialog,args,current)
        go.click()
        self.assertIsNotNone(review.snapshot,err.text())
        self.c.select_entities([rail[0]["entity_id"]])
        self.c.select_entities([])
        self.assert_clear(review)
        self.assertEqual(tabs.count(),0)
        self.assertFalse(bind.isEnabled())

        dialog.close()
        self.c.set_contour_roles([{"entity_id":rail[-1]["entity_id"],"role":"ignore"}], **self.c.guard())
        dialog = self.open()
        selector, tabs = self.selectors(dialog)
        selector.setCurrentIndex(1)
        self.assertIn("来源已变化",selector.currentText())
        self.button(dialog,"BindSources").click()
        self.assertIn("STALE_PROJECT_RECIPE_PLAN_SOURCE",dialog.findChild(QLabel,"error").text())
        self.assertFalse(self.button(dialog,"Prepare").isEnabled())
        self.assertEqual(tabs.count(),0)
        self.assert_clear(self.review(dialog))

    def test_typed_source_scope_and_wrong_returned_report_cannot_leak_rows(self):
        args, record, current, _, _, _, _, _, _, _ = self.comparison_case(far=True)
        dialog = self.open()
        selector, tabs = self.selectors(dialog)
        selector.setCurrentIndex(1)
        ordinary = getattr(self.c,_BIND)
        with patch.object(self.c,_BIND,side_effect=lambda *a,**kw: ordinary(*a,**kw) | {"scope":"not-v19"}):
            self.button(dialog,"BindSources").click()
        self.assertIn("PREVIEW_MISMATCH",dialog.findChild(QLabel,"error").text())
        self.assertEqual(tabs.count(),0)
        self.bind(dialog,record)
        self.fields(dialog,args,current)
        real = getattr(self.c,_BUILD)

        def mismatched(*a,**kw):
            answer = real(*a,**kw)
            info = json.loads(answer.metadata)
            return replace(answer,metadata=json.dumps(info | {"source_review_hash":"0"*64}))

        with patch.object(self.c,_BUILD,side_effect=mismatched):
            self.button(dialog,"Prepare").click()
        self.assert_clear(self.review(dialog))
        self.assertIn("PREVIEW_MISMATCH",dialog.findChild(QLabel,"error").text())
        self.button(dialog,"Prepare").click()
        review = self.review(dialog)
        self.assertIsNotNone(review.snapshot)
        self.action(ORDERED_MENU_TITLE).trigger()
        self.assert_clear(review)
        old = self.window._operation_form
        self.assertEqual(self.widget(old,QComboBox,"PairSource").count(),1,"Old S14 picker cannot expose the v19 record.")
        self.assertFalse(self.button(old,"BindSources").isEnabled())


if __name__ == "__main__":
    unittest.main()
