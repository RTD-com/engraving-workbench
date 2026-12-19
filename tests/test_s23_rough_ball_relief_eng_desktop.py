"""Actual saved-v20 Qt diagnosis agrees with the registered read-only S23 report."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPlainTextEdit, QTabWidget

from engraving import cam, storage
from engraving.relief_rough_ball_panel import _Review
import test_s19_relief_ball_finishing as geom
import test_s20_relief_rough_ball as process
import test_s21_saved_rough_ball_relief as archive
import test_s21_saved_rough_ball_relief_desktop as gui
import test_s23_rough_ball_relief_eng_requirements as api


class RoughBallEngDesktopTests(unittest.TestCase):
    helper = gui.SavedRoughBallDesktopTests

    @classmethod
    def setUpClass(cls):
        cls.helper.setUpClass()
        cls.application = cls.helper.application

    setUp, install, state, tool = helper.setUp, helper.install, helper.state, helper.tool
    close_window, open_saved, trial, button = helper.close_window, helper.open_saved, helper.trial, helper.button
    control, error, review = staticmethod(helper.control), staticmethod(helper.error), staticmethod(helper.review)
    action, label = helper.action, helper.label
    open, fill, prepare = helper.open, helper.fill, helper.prepare
    input, assert_cleared = helper.input, helper.assert_cleared
    phase, select_phase = helper.phase, helper.select_phase
    args, create = archive.SavedRoughBallTests.args, archive.SavedRoughBallTests.create

    def fixture(self, *, far=False):
        grid, setup = geom.fixture(geom._FAR if far else (0., 0.), mirrored=far, crest=True)
        self.install(grid)
        uid, _ = self.create(grid, setup, f"synthetic-s23-{far}")
        return uid, grid, setup

    def controls(self, dialog):
        tabs = self.control(dialog, QTabWidget, "SavedTabs")
        self.assertEqual([tabs.tabText(i) for i in range(tabs.count())],
                         ["独立动作对照", "同点独立名义复核", "ENG 导出缺项（只读）"])
        report = self.control(dialog, QPlainTextEdit, "EngReport")
        self.assertTrue(report.isReadOnly())
        return tabs, report, self.button(dialog, "EngInspect"), self.button(dialog, "EngBack")

    def read(self, uid):
        dialog = self.open_saved(uid)
        tabs, report, diagnose, back = self.controls(dialog)
        self.assertFalse(tabs.isTabEnabled(2))
        self.assertFalse(diagnose.isEnabled())
        with patch.object(self.c, "_rough_ball_eng_requirements", side_effect=AssertionError("only explicit diagnosis")):
            diagnose.clicked.emit()
            self.button(dialog, "LoadSaved").click()
        self.assertFalse(tabs.isTabEnabled(2))
        self.assertTrue(diagnose.isEnabled())
        self.assertEqual(report.toPlainText(), "")
        view = dialog.findChild(_Review, "reliefRoughBallReview")
        self.assertIsNotNone(view.saved)
        return dialog, view.saved, tabs, report, diagnose, back

    def binding(self, native):
        return self.c.guard() | dict(operation_id=native.operation_id, source_plan_hash=native.plan_hash,
                                     preview_plan_hash=native.preview.plan_hash)

    def verify_text(self, text, wire):
        for key in ("source_plan_hash", "preview_plan_hash", "diagnostic_hash"):
            self.assertIn(wire[key], text)
        for word in ("写出阻断", "平底粗相", "球头精相", "真变 Z 切段", "虚拟横移",
                     "共用但没有验证", "两个独立端点，不是连接", "独立从名义原料顶计算",
                     "ENG_TOOL_TABLE_UNVERIFIED", "ENG_TARGET_COMPATIBILITY_UNVERIFIED",
                     "ENG_INTER_PHASE_TOOL_CHANGE_UNVERIFIED", "ENG_INTER_PHASE_STOCK_STATE_UNVERIFIED"):
            self.assertIn(word, text)
        for phase in wire["phases"]:
            self.assertIn(phase["tool"]["tool_id"], text)
            self.assertIn(f"Ø{phase['tool']['diameter_mm']} mm", text)
            self.assertIn(phase["frame"]["frame_id"], text)
            facts = phase["observed_motion"]
            self.assertIn(f"真变 Z 切段 {facts['variable_z_cut_count']}", text)
            self.assertIn(f"虚拟横移 {facts['virtual_connection_count']}", text)
            for source in (facts["first_cut"], facts["last_cut"]):
                for point in ("start_mm", "end_mm"):
                    self.assertIn("(" + ", ".join(map(str, source[point])) + ")", text)
                for word in (f"动作 {source['action_index']+1}", f"阶段 {source['stage_id']}",
                             f"层 {source['layer_index']+1}", f"行 {source['row_index']+1}"):
                    self.assertIn(word, text)

    def check_reopen(self, far):
        uid, grid, _ = self.fixture(far=far)
        path = self.workspace / f"独立双相证据 {far}.cad.json"
        with patch("engraving.desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.action("另存为").trigger()
        with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            self.action("打开工程").trigger()
        initial = self.state()
        dialog, saved, tabs, report, diagnose, back = self.read(uid)
        dialog.resize(975, 570)
        self.application.processEvents()
        self.assertLessEqual(dialog.height(), 570)
        wire = self.tool(api._TOOL, self.binding(saved))
        captured, actual = [], self.c._rough_ball_eng_requirements

        def inspect(*args, **kw):
            self.assertEqual(args, (uid, saved.plan_hash, saved.preview.plan_hash))
            self.assertIs(kw.pop("reviewed"), saved)
            self.assertEqual(kw, self.c.guard())
            result = actual(*args, **kw, reviewed=saved)
            captured.append(result)
            return result

        with (patch.object(self.c, "_rough_ball_eng_requirements", side_effect=inspect) as used,
              patch.object(self.c, "_read_saved_rough_ball_relief", side_effect=AssertionError("already read")),
              patch.object(self.c, "_relief_rough_ball_snapshot", side_effect=AssertionError("no path recalculation")),
              patch.object(storage, "save_project", side_effect=AssertionError("forbidden save in report"))):
            QTest.mouseClick(diagnose, Qt.MouseButton.LeftButton)
            self.assertEqual(tabs.currentIndex(), 2, self.error(dialog))
            self.verify_text(report.toPlainText(), wire)
            self.assertEqual(captured, [wire])
            self.assertTrue(back.isVisible())
            self.assertTrue(dialog.rect().contains(back.mapTo(dialog, back.rect().center())))
            self.assertFalse(diagnose.isVisible())
            back.click()
            self.assertEqual(tabs.currentIndex(), 0)
            self.assertFalse(tabs.isTabEnabled(2))
            self.assertEqual(report.toPlainText(), "")
            self.assertTrue(diagnose.isEnabled())
            self.assertTrue(tabs.isTabEnabled(1))
            tabs.setCurrentIndex(1)
            self.assertFalse(diagnose.isVisible())
            diagnose.clicked.emit()
            used.assert_called_once()
        self.assertEqual(self.state(), initial)
        self.assertEqual(saved.preview.operands[0].source.grid_id, grid.id)

    def test_actual_near_saved_menu_reopen_and_registered_report(self):
        self.check_reopen(False)

    def test_actual_far_mirrored_saved_menu_reopen_and_registered_report(self):
        self.check_reopen(True)

    def test_bad_late_ball_and_rehashed_wrong_witness_never_show_partial_report(self):
        uid, _, _ = self.fixture(far=True)
        for bad in ("tail", "witness"):
            with self.subTest(bad=bad):
                dialog, saved, tabs, report, diagnose, _ = self.read(uid)
                initial = self.state()
                actual = self.c._rough_ball_eng_requirements

                def fail(*args, **kw):
                    if bad == "tail":
                        rough, finish = saved.preview.operands
                        step = finish.ball.steps[-1]
                        end = (finish.source.parameters["bounds_work_mm"][2]+1, *step.end_mm[1:])
                        path = replace(finish.source, steps=(*finish.ball.steps[:-1], replace(step, end_mm=end)))
                        changed = replace(finish, ball=replace(finish.ball, path=path))
                        return actual(*args, **(kw | {"reviewed": replace(saved, preview=replace(
                            saved.preview, operands=(rough, changed)))}))
                    report = actual(*args, **kw)
                    report["phases"][1]["observed_motion"]["last_cut"]["end_mm"][0] += 1
                    report.pop("diagnostic_hash")
                    return report | {"diagnostic_hash": cam.canonical_digest(report)}

                with patch.object(self.c, "_rough_ball_eng_requirements", side_effect=fail):
                    diagnose.click()
                self.assertFalse(tabs.isTabEnabled(2))
                self.assertFalse(diagnose.isEnabled())
                self.assertEqual(report.toPlainText(), "")
                self.assertIn("未显示任何写出缺项", self.error(dialog))
                if bad == "tail":
                    self.assertIn("独立相 finish", self.error(dialog))
                    self.assertIn("刀具 XY 投影圆盘", self.error(dialog))
                    self.assertNotIn("平底圆盘", self.error(dialog))
                else:
                    self.assertIn("PREVIEW_MISMATCH", self.error(dialog))
                self.assertEqual(self.state(), initial)
                dialog.reject()

    def test_late_tab_and_phase_aba_hide_and_document_reopen_discard_result(self):
        uid, _, _ = self.fixture()
        path = self.workspace / "当前归档.cad.json"
        self.c.save_project_as(path, **self.c.guard())
        for case in ("tab", "phase", "hide", "reopen"):
            with self.subTest(case=case):
                dialog, _, tabs, report, diagnose, _ = self.read(uid)
                actual = self.c._rough_ball_eng_requirements
                doc_id = self.c.document.id

                def late(*a, **kw):
                    result = actual(*a, **kw)
                    if case == "tab":
                        tabs.setCurrentIndex(1)
                        tabs.setCurrentIndex(0)
                    elif case == "phase":
                        self.phase(dialog).setCurrentIndex(2)
                        self.phase(dialog).setCurrentIndex(0)
                    elif case == "hide":
                        dialog.hide()
                        dialog.show()
                    else:
                        self.c.open_project(path, **self.c.guard())
                    return result

                with patch.object(self.c, "_rough_ball_eng_requirements", side_effect=late):
                    diagnose.click()
                self.assertEqual(report.toPlainText(), "")
                self.assertFalse(tabs.isTabEnabled(2))
                if case == "reopen":
                    self.assertNotEqual(self.c.document.id, doc_id)
                dialog.reject()

    def test_no_trial_stale_disabled_or_refresh_candidate_route(self):
        uid, grid, setup = self.fixture()
        dialog = self.trial(grid, process.spec_pair(setup))
        self.assertIsNone(dialog.findChild(QPlainTextEdit, "reliefRoughBallEngReport"))
        dialog.reject()
        self.install(replace(grid, z_datum_mm=grid.z_datum_mm+.125))
        for disabled in (False, True):
            with self.subTest(disabled=disabled):
                if disabled:
                    self.c.cam_set_enabled(uid, False, **self.c.guard())
                initial = self.state()
                dialog = self.open_saved(uid)
                tabs, report, diagnose, _ = self.controls(dialog)
                self.assertFalse(diagnose.isEnabled())
                self.assertFalse(tabs.isTabEnabled(2))
                with patch.object(self.c, "_rough_ball_eng_requirements", side_effect=AssertionError("no source")):
                    if not disabled:
                        self.button(dialog, "Refresh").click()
                        self.assertTrue(self.button(dialog, "ApplyRefresh").isEnabled())
                        self.assertIn("尚未更新", self.label(dialog, "Binding"))
                    diagnose.clicked.emit()
                self.assertFalse(diagnose.isEnabled())
                self.assertEqual(report.toPlainText(), "")
                self.assertEqual(self.state(), initial)
                dialog.reject()
