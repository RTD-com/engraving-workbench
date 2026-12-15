"""The actual three-lane S24 form binds genuine sources and pages one frozen comparison."""

import os
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QLabel, QLineEdit, QTabWidget

from engraving import eng_reference_compare as comparison
from engraving.eng_comparison_panel import ORDERED_DIALOG_TITLE, ORDERED_MENU_TITLE
from engraving.mcp_bridge import make_server
from engraving.relief_playback_panel import PLANAR_MENU_TITLE
import test_s24_eng_comparison_desktop as desktop
import test_s24_ordered_job_eng_reference as inputs


class S24OrderedEngComparisonDesktopTests(unittest.TestCase):
    setUpClass = classmethod(desktop.S24EngComparisonDesktopTests.setUpClass.__func__)
    action = desktop.S24EngComparisonDesktopTests.action
    button = desktop.S24EngComparisonDesktopTests.button
    widget = staticmethod(desktop.S24EngComparisonDesktopTests.widget)
    review = desktop.S24EngComparisonDesktopTests.review
    assert_clear = desktop.S24EngComparisonDesktopTests.assert_clear

    state = inputs.S24OrderedEngCompareTests.state
    planar = inputs.S24OrderedEngCompareTests.planar
    fixture = inputs.S24OrderedEngCompareTests.fixture
    commit_pair = inputs.S24OrderedEngCompareTests.commit_pair
    request = inputs.S24OrderedEngCompareTests.request
    all_steps = inputs.S24OrderedEngCompareTests.all_steps
    prepare = inputs.S24OrderedEngCompareTests.prepare

    def setUp(self):
        desktop.S24EngComparisonDesktopTests.setUp(self)
        self.workspace = self.root
        self.path = self.root / "合成 三道设计.dxf"
        self.server = make_server(self.root)

    def tool(self, name, arguments, *, error=False):
        # Fixture mutations invoke real Commands on the native Qt thread.
        # S14 and S24 assertions still traverse the registered MCP dispatcher.
        if name == "import_dxf":
            return self.c.import_dxf(**(arguments | {"path": self.root / arguments["path"]}))
        if name == "confirm_project_recipe_pair_plan":
            return self.c.confirm_project_recipe_pair_plan(**arguments)
        return inputs.S24OrderedEngCompareTests.tool(self, name, arguments, error=error)

    def open(self):
        self.action(ORDERED_MENU_TITLE).trigger()
        self.app.processEvents()
        return next(dialog for dialog in self.window.findChildren(QDialog)
                    if dialog.isVisible() and dialog.windowTitle() == ORDERED_DIALOG_TITLE)

    def sources(self, dialog, args):
        planar = self.widget(dialog, QComboBox, "PlanarSource")
        pair = self.widget(dialog, QComboBox, "PairSource")
        order = self.widget(dialog, QComboBox, "SourceOrder")
        planar.setCurrentIndex(planar.findData(args["planar_operation_id"]))
        pair.setCurrentIndex(next(i for i in range(1, pair.count()) if pair.itemData(i)["id"] == args["plan_id"]))
        order.setCurrentIndex(next(i for i in range(1, order.count()) if order.itemData(i) == args["source_order"]))
        self.assertTrue(self.button(dialog, "BindSources").isEnabled())
        return order

    def fill(self, dialog, args, neutral, *, bind=True):
        if bind:
            self.sources(dialog, args)
            self.button(dialog, "BindSources").click()
        tabs = self.widget(dialog, QTabWidget, "Mappings")
        self.assertEqual(tabs.count(), 3)
        self.assertFalse(tabs.isMovable())
        self.widget(dialog, QLineEdit, "Path").setText(args["path"])
        for i, (mapping, lane) in enumerate(zip(args["spec"]["pairs"], neutral["operations"], strict=True)):
            page = tabs.widget(i)
            self.assertIn(lane["operation_id"], self.widget(page, QLabel, "OperationId").text())
            self.assertIn(lane["frame"]["frame_id"], self.widget(page, QLabel, "OperationNote").text())
            self.assertIn(str(lane["frame"]["origin_drawing_xy_mm"][0]), self.widget(page, QLabel, "OperationNote").text())
            frame = self.widget(page, QComboBox, "WorkFrame")
            self.assertIsNone(frame.currentData())
            self.assertEqual(frame.itemData(1), mapping["work_frame_id"])
            frame.setCurrentIndex(1)
            names = ("BlockIndex", "RecordStart", "RecordCount", "ActionStart", "ActionCount",
                     "TranslateX", "TranslateY", "TranslateZ", "PositionTolerance", "AngleTolerance")
            values = [mapping[key] for key in ("block_index", "record_start", "record_count", "action_start", "action_count")]
            values.extend((*mapping["reference_to_work_mm"], mapping["position_tolerance_mm"],
                           mapping["angle_tolerance_deg"]))
            for name, value in zip(names, values, strict=True):
                field = self.widget(page, QLineEdit, name)
                self.assertFalse(field.text())
                field.setText(str(value))
            accepted = self.widget(page, QCheckBox, "Aligned")
            self.assertFalse(accepted.isChecked())
            accepted.setChecked(True)
        self.assertTrue(self.button(dialog, "Prepare").isEnabled())

    def test_actual_menu_near_planar_first_with_frozen_paging_and_mcp(self):
        self.check_review(far=False)

    def test_actual_menu_far_reversed_sources_keeps_signed_arc_difference(self):
        self.check_review(far=True)

    def check_review(self, *, far):
        args, neutral, _, blocks, _, _, _, _ = self.prepare(
            (-512_923.625, 618_441.375) if far else (16.75, -43.125), reflected=far)
        # Add independently invented repeated observations to a selected
        # block. Keep the planned slice unmodified and make page 2 real.
        tool, mode, mask, anchor, records, trailer = blocks[0]
        blocks[0] = (tool, mode, mask, anchor, (*records, *((7, -15., 9., 4.),) * 15), trailer)
        args["spec"]["pairs"][0]["record_count"] += 15
        raw, _, offsets = inputs.archive(blocks)
        (self.root / args["path"]).write_bytes(raw)
        before = self.state()
        dialog = self.open()
        review = self.review(dialog)
        panels = self.widget(dialog, QTabWidget, "Mappings")
        self.assertEqual(panels.count(), 0)
        self.assertEqual(self.widget(dialog, QLineEdit, "Path").text(), "")
        for name in ("PlanarSource", "PairSource", "SourceOrder"):
            self.assertIsNone(self.widget(dialog, QComboBox, name).currentData())
        self.assertFalse(self.button(dialog, "BindSources").isEnabled())
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.assert_clear(review)
        c = self.c
        with (patch.object(c, "inspect_ordered_offline_job", wraps=c.inspect_ordered_offline_job) as inspect,
              patch.object(c, "_ordered_job_eng_comparison", wraps=c._ordered_job_eng_comparison) as build,
              patch.object(comparison, "read_reference", wraps=comparison.read_reference) as read):
            self.fill(dialog, args, neutral)
            inspect.assert_called_once_with(**{k: v for k, v in args.items()
                                               if k not in {"path", "spec", "review_hash"}})
            self.assertIn(args["review_hash"], self.widget(dialog, QLabel, "SourceSummary").text())
            read.assert_not_called()
            build.assert_not_called()
            QTest.mouseClick(self.button(dialog, "Prepare"), Qt.MouseButton.LeftButton)
            self.assertIsNotNone(review.snapshot, dialog.findChild(QLabel, "error").text())
            build.assert_called_once_with(args["path"], args["spec"],
                                          **{k: v for k, v in args.items() if k not in {"path", "spec"}},
                                          workspace=self.root)
            report = review.snapshot.summary()
            self.assertEqual(report["scope"], comparison.ORDERED_SCOPE)
            self.assertEqual(report["source_order"], args["source_order"])
            self.assertEqual([row["operation_id"] for row in report["pairs"]],
                             [lane["operation_id"] for lane in neutral["operations"]])
            self.assertIn("未验证运动分类", review.summary.text())
            self.assertIn("本道容差", review.pair_detail.toPlainText())
            self.assertIn("块末点：未配到可核的块边界", review.pair_detail.toPlainText())
            pages = [review.page]
            review.next.click()
            self.assertEqual(review.offset, 12)
            pages.append(review.page)
            arc_pair = next(i for i, lane in enumerate(neutral["operations"])
                            if lane["source_kind"] == "reviewed_pair" and lane["mode"] == "on_line")
            review.pairs.setCurrentIndex(arc_pair)
            pages.append(review.page)
            review.rows.setCurrentCell(0, 0)
            text = review.detail.toPlainText()
            for word in ("参考 XYZ", "计划工件 XYZ", "记录 0", "扫角 -180.0°（顺时针）",
                         f"0x{offsets[arc_pair][0]:X}"):
                self.assertIn(word, text)
            if far:
                self.assertIn("扫角 +180.0°（逆时针）", text)
                self.assertIn("弧方向：有差异", text)
            inspect.assert_called_once()
            build.assert_called_once()
            read.assert_called_once()
        self.assertEqual(report, self.tool(inputs._COMPARE, args))
        for page in pages:
            key = args | {"comparison_hash": report["comparison_hash"], "offset": page["offset"], "limit": 12}
            self.assertEqual(self.tool(inputs._READ, key), page)
        self.assertEqual(before, self.state())
        dialog.close()
        self.assert_clear(review)


    def test_reference_replacement_late_edit_and_source_lifecycle_never_return_old_rows(self):
        args, neutral, keepout, blocks, raw, _, _, _ = self.prepare()
        ref = self.root / args["path"]
        dialog = self.open()
        self.fill(dialog, args, neutral)
        review, go = self.review(dialog), self.button(dialog, "Prepare")
        err = dialog.findChild(QLabel, "error")
        tabs = self.widget(dialog, QTabWidget, "Mappings")
        current_x = self.widget(tabs.widget(2), QLineEdit, "TranslateX")
        real = self.c._ordered_job_eng_comparison

        def returns_after_edit(*a, **kw):
            result = real(*a, **kw)
            old = current_x.text()
            current_x.setText("99.125")
            current_x.setText(old)
            return result

        with patch.object(self.c, "_ordered_job_eng_comparison", side_effect=returns_after_edit):
            go.click()
            self.assert_clear(review)
        go.click()
        self.assertIsNotNone(review.snapshot, err.text())
        before = self.state()
        replacement = ref.with_name("同字节换名.ENG")
        replacement.write_bytes(raw)
        old_time = ref.stat()
        os.utime(replacement, ns=(old_time.st_atime_ns, old_time.st_mtime_ns))
        replacement.replace(ref)
        with patch.object(comparison, "read_reference", side_effect=AssertionError("locator reread bytes")):
            review.rows.setCurrentCell(0, 0)
        self.assert_clear(review)
        self.assertIn("ENG_REFERENCE_CHANGED", err.text())
        self.assertEqual(self.state(), before)

        go.click()
        self.assertIsNotNone(review.snapshot, err.text())
        last_block = blocks[-2]
        blocks[-2] = (*last_block[:4], (*last_block[4], (0xB1, 9.)), last_block[-1])
        bad, _, _ = inputs.archive(blocks)
        ref.write_bytes(bad)
        go.click()
        self.assert_clear(review)
        self.assertIn("UNSUPPORTED_ENG_ENCODING", err.text())
        ref.write_bytes(raw)

        order = self.widget(dialog, QComboBox, "SourceOrder")
        original = order.currentIndex()
        order.setCurrentIndex(3 - original)
        order.setCurrentIndex(original)
        self.assertEqual(tabs.count(), 0)
        self.assertFalse(go.isEnabled())
        self.assert_clear(review)
        QTest.keyClick(self.widget(dialog, QLineEdit, "Path"), Qt.Key.Key_Return)
        self.assertTrue(dialog.isVisible())
        self.assert_clear(review)
        self.fill(dialog, args, neutral)
        go.click()
        self.assertIsNotNone(review.snapshot, err.text())
        self.window.showMinimized()
        self.app.processEvents()
        self.assert_clear(review)
        self.window.showNormal()
        dialog.showNormal()
        self.app.processEvents()
        self.assertEqual(tabs.count(), 0)
        self.assertFalse(go.isEnabled())
        self.fill(dialog, args, neutral)
        go.click()
        self.assertIsNotNone(review.snapshot, err.text())
        self.action(PLANAR_MENU_TITLE).trigger()
        self.assert_clear(review)
        self.assertFalse(dialog.isVisible())

        dialog = self.open()
        self.fill(dialog, args, neutral)
        review = self.review(dialog)
        self.button(dialog, "Prepare").click()
        self.assertIsNotNone(review.snapshot)
        self.c.move_entities([keepout], [.375, -.125], **self.c.guard())
        self.assert_clear(review)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        reopened = self.open()
        self.sources(reopened, args)
        self.button(reopened, "BindSources").click()
        self.assertEqual(self.widget(reopened, QTabWidget, "Mappings").count(), 0)
        self.assertIn("STALE_PROJECT_RECIPE_PLAN_SOURCE", reopened.findChild(QLabel, "error").text())
        self.assertEqual(ref.read_bytes(), raw)
