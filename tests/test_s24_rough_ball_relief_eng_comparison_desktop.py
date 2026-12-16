"""Real saved v20 Qt menu and registered S24 parity on synthetic reference files."""

from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QTabWidget

from engraving import eng_reference_compare, storage
from engraving.document import WorkbenchError
from engraving.relief_rough_ball_panel import _Review
from engraving.relief_rough_ball_reference_panel import RoughBallReferencePanel
import test_s21_saved_rough_ball_relief as v20
import test_s21_saved_rough_ball_relief_desktop as gui
import test_s24_rough_ball_relief_eng_comparison as api

_FILE = api._REFERENCE
_PREFIX = "reliefRoughBallReference"


class SavedRoughBallEngComparisonDesktopTests(unittest.TestCase):
    helper = gui.SavedRoughBallDesktopTests
    synthetic = api.SavedRoughBallEngComparisonTests

    @classmethod
    def setUpClass(cls):
        cls.helper.setUpClass()
        cls.application = cls.helper.application

    setUp, close_window, action, install, tool = (
        helper.setUp, helper.close_window, helper.action, helper.install, helper.tool)
    open_saved, label, phase, assert_cleared = helper.open_saved, helper.label, helper.phase, helper.assert_cleared
    control, review = staticmethod(helper.control), staticmethod(helper.review)
    args, create = v20.SavedRoughBallTests.args, v20.SavedRoughBallTests.create
    fixture, state, bind, legacy = synthetic.fixture, synthetic.state, synthetic.bind, synthetic.legacy

    def save(self, filename):
        path = self.workspace / filename
        with patch("engraving.desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.action("另存为").trigger()
        return path

    def case(self, far):
        arguments, *rest = self.fixture(far=far)
        path = self.workspace / "公开两相.cad.json"
        with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            self.action("打开工程").trigger()
        arguments |= self.bind(arguments["operation_id"])
        initial = self.state()
        dialog = self.open_saved(arguments["operation_id"])
        action = dialog.findChild(QPushButton, _PREFIX+"Open")
        self.assertIsNotNone(action)
        self.assertFalse(action.isEnabled())
        dialog.findChild(QPushButton, "reliefRoughBallLoadSaved").click()
        self.assertTrue(action.isEnabled())
        saved = dialog.findChild(_Review, "reliefRoughBallReview").saved
        scope = dialog.findChild(RoughBallReferencePanel, _PREFIX+"View")
        tabs = dialog.findChild(QTabWidget, "reliefRoughBallSavedTabs")
        self.assertEqual(tabs.count(), 3)
        self.assertFalse(scope.isVisible())
        QTest.mouseClick(action, Qt.MouseButton.LeftButton)
        self.assertIs(scope.saved, saved)
        self.assertTrue(scope.isVisible())
        self.assertFalse(tabs.isVisible())
        self.assertFalse(dialog.findChild(QPushButton, "reliefRoughBallEngInspect").isVisible())
        self.assertFalse(scope.path.text())
        self.assertEqual(scope.mappings.count(), 2)
        self.assertFalse(scope.run.isEnabled())
        for i in range(2):
            page = scope.mappings.widget(i)
            self.assertTrue(all(not edit.text() for edit in page.lines.values()))
            self.assertIsNone(page.frame.currentData())
            self.assertFalse(page.aligned.isChecked())
            self.assertNotIn("AngleTolerance", page.lines)
        return dialog, action, scope, saved, arguments, initial

    def fill(self, panel, args, *, picker=False):
        if picker:
            with patch("engraving.relief_rough_ball_reference_panel.QFileDialog.getOpenFileName",
                       return_value=(str(self.workspace / args["path"]), "")):
                QTest.mouseClick(panel.choose, Qt.MouseButton.LeftButton)
        else:
            panel.path.setText(args["path"])
        fields = {"BlockIndex": "block_index", "RecordStart": "record_start", "RecordCount": "record_count",
                  "ActionStart": "action_start", "ActionCount": "action_count", "PositionTolerance": "position_tolerance_mm"}
        for i, data in enumerate(args["spec"]["pairs"]):
            panel.mappings.setCurrentIndex(i)
            form = panel.mappings.widget(i)
            for name, key in fields.items():
                form.lines[name].setText(str(data[key]))
            for axis, number in zip("XYZ", data["reference_to_work_mm"], strict=True):
                form.lines[f"Translate{axis}"].setText(str(number))
            form.frame.setCurrentIndex(form.frame.findData(data["work_frame_id"]))
            form.aligned.setChecked(True)
        self.assertEqual({"units": "mm", "pairs": [panel.mappings.widget(i).spec() for i in range(2)]}, args["spec"])
        self.assertTrue(panel.run.isEnabled())

    def assert_empty(self, panel):
        self.assertIsNone(panel.review.snapshot)
        self.assertIsNone(panel.review.page)
        self.assertEqual(panel.review.rows.rowCount(), 0)
        self.assertEqual(panel.review.detail.toPlainText(), "")
        self.assertFalse(panel.review.timer.isActive())

    def check_real(self, far):
        dialog, action, panel, saved, args, initial = self.case(far)
        self.fill(panel, args, picker=far)
        report = self.tool(api._COMPARE, args)
        params = args | {"comparison_hash": report["comparison_hash"], "limit": 12}
        pages = [self.tool(api._READ, params | {"offset": at}) for at in
                 (0, report["pairs"][1]["first_row_index"])]
        dialog.resize(975, 570)
        self.application.processEvents()
        used = self.c._rough_ball_relief_eng_comparison
        with (patch.object(self.c, "_rough_ball_relief_eng_comparison", wraps=used) as compare,
              patch.object(self.c, "_read_saved_rough_ball_relief", side_effect=AssertionError("already read")),
              patch.object(storage, "save_project", side_effect=AssertionError("purely read-only")),
              patch.object(eng_reference_compare, "read_reference", wraps=eng_reference_compare.read_reference) as read):
            self.assertLessEqual(dialog.height(), 570)
            self.assertTrue(dialog.rect().contains(panel.run.mapTo(dialog, panel.run.rect().center())))
            QTest.mouseClick(panel.run, Qt.MouseButton.LeftButton)
            self.assertEqual(panel.error.text(), "", panel.error.text())
            self.assertEqual(panel.review.snapshot.summary(), report)
            self.assertEqual(panel.review.page, pages[0])
            self.assertIs(compare.call_args.kwargs["reviewed"], saved)
            self.assertIn("平底粗相", panel.review.pairs.itemText(0))
            self.assertIn("球头精相", panel.review.pairs.itemText(1))
            self.assertIn("不验证刀型、换刀", panel.scope.text())
            self.assertIn("虚拟横移不可比", panel.review.summary.text())
            panel.review.pairs.setCurrentIndex(1)
            self.assertEqual(panel.review.page, pages[1])
            self.assertIn("本相位置容差", panel.review.pair_detail.toPlainText())
            i, row = next((i, row) for i, row in enumerate(panel.review.page["rows"])
                          if row["status"] == "difference")
            panel.review.rows.setCurrentCell(i, 0)
            detail = panel.review.detail.toPlainText()
            for word in ("球头精相", "有差异", "计划工件 XYZ", "参考 XYZ", "差 (mm)", "原 S19 动作",
                         "跨度", "阶段", "实机", f"0x{row['reference']['offset']:X}"):
                self.assertIn(word, detail)
            self.assertIn(str(row["plan"]["source_s19_action_index"]), detail)
            panel.review.rows.setCurrentCell(next(i for i, r in enumerate(panel.review.page["rows"])
                                                   if r["status"] == "not_comparable"), 0)
            self.assertIn("不与参考判定匹配", panel.review.detail.toPlainText())
            compare.assert_called_once()
            read.assert_called_once()
            self.assertTrue(dialog.rect().contains(panel.back.mapTo(dialog, panel.back.rect().center())))
            QTest.mouseClick(panel.back, Qt.MouseButton.LeftButton)
            self.assert_empty(panel)
            self.assertIsNone(panel.saved)
            self.assertTrue(action.isEnabled())
            self.assertTrue(dialog.findChild(QPushButton, "reliefRoughBallEngInspect").isEnabled())
        self.assertEqual(self.state(), initial)

    def test_near_saved_desktop_reopen_and_shared_frozen_phase_rows(self):
        self.check_real(False)

    def test_mirrored_far_saved_desktop_reopen_and_shared_frozen_phase_rows(self):
        self.check_real(True)

    def test_file_replacement_malformed_page_and_explicit_input_reload(self):
        dialog, action, panel, _, args, initial = self.case(False)
        self.fill(panel, args)
        panel.run.click()
        self.assertTrue(panel.review.timer.isActive())
        file = self.workspace / _FILE
        same = file.with_suffix(".replacement")
        same.write_bytes(file.read_bytes())
        same.replace(file)
        with patch.object(eng_reference_compare, "read_reference", side_effect=AssertionError("identity check only")):
            panel.review.timer.timeout.emit()
        self.assert_empty(panel)
        self.assertIn("ENG_REFERENCE_CHANGED", panel.error.text())
        QTest.qWait(320)
        self.assert_empty(panel)

        # An explicit fresh compute after a harmless same-byte replacement is valid.
        panel.run.click()
        self.assertEqual(panel.error.text(), "")
        old = panel.review.snapshot
        page = old.page

        def broken(snapshot, offset, limit):
            wire = page(offset, limit)
            if offset:
                wire["rows"][0]["phase"] = "rough"
            return wire

        with patch.object(eng_reference_compare.Snapshot, "page", autospec=True, side_effect=broken):
            panel.review.pairs.setCurrentIndex(1)
        self.assert_empty(panel)
        self.assertIn("PREVIEW_MISMATCH", panel.error.text())
        panel.run.click()
        self.assertIsNotNone(panel.review.snapshot)
        panel.edit.click()
        self.assert_empty(panel)
        edit = panel.mappings.widget(0).lines["TranslateZ"]
        original = edit.text()
        edit.setText("")
        self.assertFalse(panel.run.isEnabled())
        edit.setText(original)
        self.assertTrue(panel.run.isEnabled())
        self.assert_empty(panel)
        panel.back.click()
        self.assertTrue(action.isEnabled())
        self.assertEqual(self.state(), initial)

    def test_late_phase_fault_no_read_and_reentry_cannot_restore_older_report(self):
        dialog, action, panel, saved, args, initial = self.case(True)
        self.fill(panel, args)
        actual = self.c._rough_ball_relief_eng_comparison

        def bad(path, spec, *positionals, reviewed, **keywords):
            rough, finish = reviewed.preview.operands
            last = finish.ball.steps[-1]
            bad_tail = replace(last, end_mm=(last.end_mm[0]+.25, *last.end_mm[1:]))
            new_path = replace(finish.source, steps=(*finish.ball.steps[:-1], bad_tail))
            altered = replace(reviewed, preview=replace(reviewed.preview, operands=(
                rough, replace(finish, ball=replace(finish.ball, path=new_path)),
            )))
            return actual(path, spec, *positionals, reviewed=altered, **keywords)

        with (patch.object(self.c, "_rough_ball_relief_eng_comparison", side_effect=bad),
              patch.object(eng_reference_compare, "read_reference", side_effect=AssertionError("whole path first"))):
            panel.run.click()
        self.assert_empty(panel)
        self.assertIn("INVALID_ENG_COMPARE_SOURCE", panel.error.text())

        def aba(*a, **kw):
            result = actual(*a, **kw)
            field = panel.mappings.widget(1).lines["TranslateY"]
            old = field.text()
            field.setText("99")
            field.setText(old)
            return result

        with patch.object(self.c, "_rough_ball_relief_eng_comparison", side_effect=aba):
            panel.run.click()
        self.assert_empty(panel)
        self.assertTrue(panel.run.isEnabled())

        panel.run.click()
        self.assertIsNotNone(panel.review.snapshot)
        source = dialog.findChild(_Review, "reliefRoughBallReview")
        source.phase.setCurrentIndex(source.phase.findData("finish"))
        self.assert_empty(panel)
        self.assertFalse(panel.isVisible())
        self.assertTrue(action.isEnabled())
        action.click()
        self.fill(panel, args)

        def late(*a, **kw):
            result = actual(*a, **kw)
            dialog.hide()
            dialog.show()
            return result

        with patch.object(self.c, "_rough_ball_relief_eng_comparison", side_effect=late):
            panel.run.click()
        self.assert_empty(panel)
        self.assertIsNone(panel.saved)
        self.assertFalse(action.isEnabled())

        dialog.findChild(QPushButton, "reliefRoughBallLoadSaved").click()
        action.click()
        self.fill(panel, args)
        panel.run.click()
        self.assertIsNotNone(panel.review.snapshot)
        dialog.showMinimized()
        self.application.processEvents()
        dialog.showNormal()
        self.application.processEvents()
        self.assert_empty(panel)
        self.assertIsNone(panel.saved)
        self.assertFalse(action.isEnabled())
        self.assertEqual(self.state(), initial)

    def test_unconfirmed_refresh_disabled_wrong_report_and_document_turnover(self):
        dialog, action, panel, _, args, _ = self.case(False)
        self.fill(panel, args)
        actual = self.c._rough_ball_relief_eng_comparison

        def wrong(*a, **kw):
            result = actual(*a, **kw)
            meta = json.loads(result.metadata) | {"tool_change_verified": True}
            return replace(result, metadata=json.dumps(meta))

        with patch.object(self.c, "_rough_ball_relief_eng_comparison", side_effect=wrong):
            panel.run.click()
        self.assert_empty(panel)
        self.assertIn("PREVIEW_MISMATCH", panel.error.text())
        panel.run.click()
        self.assertIsNotNone(panel.review.snapshot)
        reopen = self.workspace / "公开两相.cad.json"
        with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(reopen), "")):
            self.action("打开工程").trigger()
        self.assert_empty(panel)
        self.assertIsNone(panel.saved)
        self.assertNotEqual(self.c.document.id, args["document_id"])

        uid = args["operation_id"]
        grid, = self.c.document.drawing.height_grids
        self.c.document.edit(replace(self.c.document.drawing, height_grids=(
            replace(grid, origin_xy_mm=(grid.origin_xy_mm[0]+.125, grid.origin_xy_mm[1])),)))
        stale = self.open_saved(uid)
        cannot = stale.findChild(QPushButton, _PREFIX+"Open")
        with patch.object(self.c, "_rough_ball_relief_eng_comparison", side_effect=AssertionError("expired source")):
            cannot.clicked.emit()
            self.assertFalse(cannot.isEnabled())
            stale.findChild(QPushButton, "reliefRoughBallRefresh").click()
            self.assertFalse(cannot.isEnabled())
            cannot.clicked.emit()
        self.tool("cam_set_enabled", self.c.guard() | dict(operation_id=uid, enabled=False))
        stopped = self.open_saved(uid)
        self.assertFalse(stopped.findChild(QPushButton, _PREFIX+"Open").isEnabled())
        with patch.object(self.c, "_rough_ball_relief_eng_comparison",
                          side_effect=WorkbenchError("INVALID_ENG_COMPARE_SOURCE", "not available")) as forbidden:
            stopped.findChild(QPushButton, _PREFIX+"Open").clicked.emit()
            forbidden.assert_not_called()
