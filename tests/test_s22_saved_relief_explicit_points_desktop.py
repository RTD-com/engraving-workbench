"""Qt saved same-tool rectangular relief, manual work XY and actual S19/S20 evidence."""

from dataclasses import replace
from math import inf, nextafter
from unittest.mock import patch
import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QLineEdit, QPushButton, QScrollArea, QTabWidget, QWidget

from engraving.document import WorkbenchError
from engraving.relief_playback import ExplicitPlaybackSnapshot
from engraving.relief_playback_panel import PlaybackReview
import test_s21_relief_desktop as desktop
import test_s22_l_relief_playback as registered
import test_s22_saved_relief_explicit_points as explicit


class S22SavedReliefExplicitPointDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        desktop.S21ReliefDesktopTests.setUpClass()
        cls.app = desktop.S21ReliefDesktopTests.app

    base = desktop.S21ReliefDesktopTests
    setUp, action, saved, dialog, button, review = (
        base.setUp, base.action, base.saved, base.dialog, base.button, base.review,
    )
    control = staticmethod(base.control)
    state, call = registered.S22LReliefPlaybackTests.state, registered.S22LReliefPlaybackTests.call
    fixture, mcp = explicit.S22SavedReliefExplicitPointTests.fixture, explicit.S22SavedReliefExplicitPointTests.mcp

    def panel(self, dialog):
        tabs = dialog.findChild(QTabWidget, "reliefProcessSavedTabs")
        panel = dialog.findChild(QWidget, "reliefExplicitPlaybackPanel")
        scroll = dialog.findChild(QScrollArea, "reliefExplicitPlaybackScroll")
        self.assertIs(tabs.widget(1), scroll)
        self.assertIs(scroll.widget(), panel)
        return tabs, panel

    @staticmethod
    def fill(panel, *points):
        panel.input.setPlainText("\n".join(f"{x}, {y}" for x, y in points))

    @staticmethod
    def click(control):
        QTest.mouseClick(control, Qt.MouseButton.LeftButton)

    def cleared(self, panel):
        review = panel.review
        self.assertIsNone(review.snapshot)
        self.assertIsNone(review.plot.snapshot)
        self.assertIsNone(review.frame_index)
        self.assertIsNone(review.point_index)
        self.assertIsNone(review.action_index)
        self.assertEqual(review.action_detail.text(), "")
        self.assertFalse(review.timer.isActive())
        self.assertFalse(review.frames.isEnabled())

    def test_real_menus_reopened_gray_peak_near_far_and_mcp_no_second_solve(self):
        final_by_origin = []
        empty = "空白起始工程.cad.json"
        self.mcp("save_project_as", path=empty)
        for origin in ((0., 0.), explicit._FAR):
            with self.subTest(origin=origin):
                self.mcp("open_project", path=empty)
                native, _, setup = self.fixture(shift=origin)
                row = native["operation_id"]
                before = self.state()
                with patch.object(self.c, "_read_saved_relief_snapshot", wraps=self.c._read_saved_relief_snapshot) as read:
                    dlg = self.saved(row)
                    read.assert_called_once_with(row, **self.c.guard())
                process = self.review(dlg)
                frozen = process.snapshot
                self.assertEqual(frozen.plan_hash, native["plan_hash"])
                tabs, panel = self.panel(dlg)
                self.assertEqual(tabs.currentIndex(), 0)
                self.assertTrue(tabs.isTabEnabled(1))
                tabs.setCurrentIndex(1)
                dlg.resize(930, 550)
                self.app.processEvents()
                self.assertLessEqual(dlg.height(), 570)
                self.assertEqual(panel.input.toPlainText(), "")
                self.assertFalse(panel.prepare.isEnabled())
                self.assertFalse(self.button(dlg, "LoadSaved").isEnabled())
                self.assertIn(setup["setup"]["frame"]["frame_id"], panel.source_label.text())
                self.assertIn(", ".join(map(str, setup["setup"]["frame"]["origin_drawing_xy_mm"])), panel.source_label.text())
                self.assertIn("粗、精帧从原料顶累计", panel.source_label.text())
                self.assertIn(frozen.plan_hash, panel.source_label.toolTip())
                self.cleared(panel)

                points = [[4., 1.], [4., .375], [5.75, 2.5],
                          explicit.S22SavedReliefExplicitPointTests.virtual_exclusive(frozen)]
                self.fill(panel, *points)
                with (patch.object(self.c, "_read_saved_relief_snapshot", side_effect=AssertionError("duplicate read")),
                      patch.object(self.c, "_relief_process_snapshot", side_effect=AssertionError("duplicate solve")),
                      patch.object(self.c, "_relief_playback_explicit_points_snapshot",
                                   wraps=self.c._relief_playback_explicit_points_snapshot) as build):
                    self.click(panel.prepare)
                    actual = panel.review
                    snap = actual.snapshot
                    self.assertIs(type(snap), ExplicitPlaybackSnapshot)
                    self.assertIs(snap.source, frozen)
                    build.assert_called_once_with(row, {"points_work_mm": points}, frozen.plan_hash,
                                                  **self.c.guard(), reviewed=frozen)
                    self.assertEqual(actual.frame_index, 0)
                    self.assertEqual(actual.points.count(), len(points)+1)
                    self.assertEqual(snap.frames[0].points[0].z_mm, 0.)
                    self.assertIsNone(snap.frames[0].points[0].first_contact_action_index)
                    rough_index = next(i for i, row in enumerate(snap.frames) if row.stage_kind == "rough")
                    actual.frames.setCurrentIndex(rough_index)
                    self.assertIn("粗加工", actual.frames.currentText())
                    final = len(snap.frames)-1
                    actual.frames.setCurrentIndex(final)
                    self.assertIn("精加工", actual.frames.currentText())
                    final_page = snap.page(final, 0, 100)
                    samples = final_page["samples"]
                    self.assertGreater(samples[0]["z_mm"], samples[2]["z_mm"])
                    final_by_origin.append([point["z_mm"] for point in samples])
                    for j, sample in enumerate(samples):
                        actual.points.setCurrentIndex(actual.points.findData(j))
                        self.assertIn(", ".join(map(str, (*sample["xy_mm"], sample["z_mm"]))), actual.detail.text())
                        if sample["status"] == "unreached":
                            self.assertIn("未到达", actual.detail.text())
                            self.assertEqual(actual.action_detail.text(), "")
                            self.assertFalse(actual.first.isEnabled() or actual.last.isEnabled())
                            continue
                        for key, tool in (("last_lowering_action_index", actual.last),
                                          ("first_contact_action_index", actual.first)):
                            self.click(tool)
                            self.assertEqual(actual.action_index, sample[key])
                            cite = next(action for action in final_page["cited_actions"] if action["index"] == sample[key])
                            self.assertIn(cite["motion"], ("cut", "approach"))
                            self.assertIn(f"S19 来源动作 {cite['source_s19_action_index']}", actual.action_detail.text())
                            self.assertIn(f"动作 {sample[key]}", actual.action_detail.text())
                            self.assertIn(cite["stage_id"], actual.action_detail.text())
                            self.assertIn(", ".join(map(str, cite["start_mm"])), actual.action_detail.text())
                            self.assertIn(", ".join(map(str, cite["end_mm"])), actual.action_detail.text())
                    self.assertEqual(samples[-1]["status"], "unreached")
                    self.assertTrue(any(a["motion"] == "cut" and a["start_mm"][2] != a["end_mm"][2]
                                        for a in final_page["cited_actions"]))
                    view = actual.plot._view()
                    middle = view.to_pixels(3., -.8)
                    QTest.mouseClick(actual.plot, Qt.MouseButton.LeftButton, pos=middle.toPoint())
                    self.assertIn("未采样背景", actual.detail.text())
                    self.assertEqual(build.call_count, 1)
                    scroll = tabs.widget(1)
                    scroll.ensureWidgetVisible(actual.last)
                    self.app.processEvents()
                    marker = actual.last.mapTo(scroll.viewport(), actual.last.rect().center())
                    self.assertTrue(scroll.viewport().rect().contains(marker))
                    self.assertLessEqual(dlg.height(), 570)
                args = self.c.guard() | {"operation_id": row, "spec": {"points_work_mm": points},
                                         "source_plan_hash": frozen.plan_hash}
                report = self.call(explicit._INSPECT, args)
                self.assertEqual(snap.summary(), report)
                self.assertEqual(final_page, self.call(explicit._READ, args | {"frame_index": final,
                    "playback_hash": report["playback_hash"], "limit": 100}))
                self.assertEqual(self.state(), before)
                dlg.reject()
                self.cleared(panel)

        for a, b in zip(*final_by_origin, strict=True):
            self.assertAlmostEqual(a, b, delta=1e-9)

    def test_old_spacing_stays_distinct_and_pending_results_retire_on_every_live_change(self):
        native, _, _ = self.fixture()
        oid = native["operation_id"]
        entity = self.mcp("create_line", start_mm=[0., 0.], end_mm=[1., 1.])["entity_id"]
        self.c.select_entities([entity])
        before = self.state()
        dlg = self.saved(oid)
        tabs, panel = self.panel(dlg)
        tabs.setCurrentIndex(1)
        points = [[4., 1.], [5.75, 2.5]]
        self.fill(panel, *points)
        real = self.c._relief_playback_explicit_points_snapshot

        for callback in (lambda: (self.fill(panel, [0., 0.]), self.fill(panel, *points)),
                         lambda: (tabs.setCurrentIndex(0), tabs.setCurrentIndex(1))):
            def late(*args, **kwargs):
                data = real(*args, **kwargs)
                callback()
                panel.prepare.clicked.emit()
                return data
            with patch.object(self.c, "_relief_playback_explicit_points_snapshot", side_effect=late) as calculate:
                self.click(panel.prepare)
                calculate.assert_called_once()
            self.cleared(panel)
            self.assertEqual(self.state(), before)

        self.click(panel.prepare)
        self.assertIsNotNone(panel.review.snapshot)
        panel.review.play.click()
        self.assertTrue(panel.review.timer.isActive())
        dlg.hide()
        dlg.open()
        self.cleared(panel)
        self.assertFalse(tabs.isTabEnabled(1))
        self.click(self.button(dlg, "LoadSaved"))
        tabs.setCurrentIndex(1)
        self.click(panel.prepare)
        self.assertIsNotNone(panel.review.snapshot)
        self.c.select_entities([])
        self.c.select_entities([entity])
        self.cleared(panel)
        self.assertFalse(tabs.isTabEnabled(1))
        panel.prepare.clicked.emit()
        self.cleared(panel)
        self.assertEqual(self.state()[:-4], before[:-4])  # State, drawing and original selected entity.
        self.assertEqual(self.state()[-1], before[-1])  # Every file unchanged.

        self.action("浮雕分层播放…").trigger()
        spacing = self.dialog("浮雕分层播放（只读）")
        picker = spacing.findChild(QComboBox, "reliefPlaybackOperation")
        picker.setCurrentIndex(next(i for i in range(1, picker.count()) if picker.itemData(i)["operation_id"] == oid))
        spec = {"sample_spacing_mm": [1., 1.25]}
        for axis, value in zip("XY", spec["sample_spacing_mm"], strict=True):
            spacing.findChild(QLineEdit, f"reliefPlaybackSpacing{axis}").setText(str(value))
        self.click(spacing.findChild(QPushButton, "reliefPlaybackPrepare"))
        legacy = spacing.findChild(PlaybackReview, "reliefPlaybackReview").snapshot
        self.assertEqual(legacy.summary(), self.mcp("inspect_relief_playback", operation_id=oid, spec=spec))
        self.assertNotIn("points_work_mm", legacy.summary()["sampling"])
        self.assertIsNone(spacing.findChild(QWidget, "reliefExplicitPlaybackPanel"))

    def test_late_bad_actions_bad_input_disabled_missing_and_refresh_candidate_no_frame(self):
        native, grid, _ = self.fixture()
        oid = native["operation_id"]
        real = self.c._read_saved_relief_snapshot

        def bad_tail(*args, **kwargs):
            frozen = real(*args, **kwargs)
            last = frozen.steps[-1]
            broken = replace(last, line=replace(last.line, motion="connect"))
            return replace(frozen, preview=replace(frozen.preview, steps=(*frozen.steps[:-1], broken)))

        before = self.state()
        with patch.object(self.c, "_read_saved_relief_snapshot", side_effect=bad_tail):
            dlg = self.saved(oid)
        tabs, panel = self.panel(dlg)
        tabs.setCurrentIndex(1)
        self.fill(panel, [4., 1.])
        self.click(panel.prepare)
        self.cleared(panel)
        self.assertIn("INVALID_RELIEF_PLAYBACK_PATH", panel.status.text())
        self.assertIn(str(native["step_count"]-1), panel.status.text())
        self.assertIn("final-surface", panel.status.text())
        dlg.reject()
        self.assertEqual(self.state(), before)

        dlg = self.saved(oid)
        tabs, panel = self.panel(dlg)
        tabs.setCurrentIndex(1)
        for row in (f"{nextafter(native['setup']['bounds_work_mm'][0], -inf)}, 0", "9007199254740993, 0"):
            panel.input.setPlainText(row)
            self.click(panel.prepare)
            self.cleared(panel)
            self.assertTrue(panel.status.text())
        self.fill(panel, [4., 1.])
        self.click(panel.prepare)
        self.assertIsNotNone(panel.review.snapshot)
        tabs.setCurrentIndex(0)
        with patch.object(type(self.review(dlg).snapshot), "page",
                          side_effect=WorkbenchError("PREVIEW_MISMATCH", "晚页不是当前分层")):
            self.click(self.review(dlg).next)
        self.assertIn("晚页不是当前分层", dlg.findChild(QLabel, "error").text())
        self.assertFalse(tabs.isTabEnabled(1))
        self.cleared(panel)
        dlg.reject()
        self.assertEqual(self.state(), before)

        self.mcp("cam_set_enabled", operation_id=oid, enabled=False)
        off = self.saved(oid)
        off_tabs, off_panel = self.panel(off)
        self.assertFalse(off_tabs.isTabEnabled(1))
        self.assertFalse(off_panel.prepare.isEnabled())
        off.reject()
        self.mcp("cam_set_enabled", operation_id=oid, enabled=True)
        original = self.c.document.drawing.height_grids
        self.c.document.edit(replace(self.c.document.drawing, height_grids=()))
        self.window.refresh()
        gone = self.saved(oid)
        self.assertFalse(self.panel(gone)[0].isTabEnabled(1))
        gone.reject()
        self.c.document.edit(replace(self.c.document.drawing, height_grids=original))
        self.window.refresh()
        edit = {"grid_id": grid["id"], "region": [1, 1, 2, 2], "operation": "add", "amount_mm": .125}
        model = self.mcp("edit_height_grid", **edit)
        self.mcp("edit_height_grid", **edit, preview=False, plan_hash=model["plan_hash"])
        changed = self.state()
        stale = self.saved(oid)
        stale_tabs, stale_panel = self.panel(stale)
        self.assertFalse(stale_tabs.isTabEnabled(1))
        self.click(self.button(stale, "Refresh"))
        self.assertIsNotNone(self.review(stale).snapshot)
        self.assertTrue(self.button(stale, "Apply").isEnabled())
        self.assertFalse(stale_tabs.isTabEnabled(1))
        self.assertFalse(stale_panel.prepare.isEnabled())
        stale.reject()
        self.assertEqual(changed, self.state())
