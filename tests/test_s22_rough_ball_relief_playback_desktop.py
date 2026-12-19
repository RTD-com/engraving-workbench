"""Real saved S21 menu with a checked S22 v20 paired nominal point view."""

from dataclasses import replace
from fractions import Fraction as F
from math import inf, nextafter
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QTabWidget

from engraving import relief_rough_ball_playback as point_model
from engraving.rectangular_island_probe_panel import _STATES
import test_s19_relief_ball_finishing as geom
import test_s20_relief_rough_ball as core
import test_s21_saved_rough_ball_relief as archive
import test_s21_saved_rough_ball_relief_desktop as gui
import test_s22_rough_ball_relief_playback as api


class RoughBallProbeDesktopTests(unittest.TestCase):
    helper = gui.SavedRoughBallDesktopTests

    @classmethod
    def setUpClass(cls):
        cls.helper.setUpClass()
        cls.application = cls.helper.application

    setUp, install, state, tool = helper.setUp, helper.install, helper.state, helper.tool
    close_window, open_saved, trial, button = helper.close_window, helper.open_saved, helper.trial, helper.button
    control, error, review = staticmethod(helper.control), staticmethod(helper.error), staticmethod(helper.review)
    action, label, assert_cleared = helper.action, helper.label, helper.assert_cleared
    open, fill, prepare = helper.open, helper.fill, helper.prepare
    phase, input, tabs = helper.phase, helper.input, helper.tabs
    args, create, save = archive.SavedRoughBallTests.args, archive.SavedRoughBallTests.create, archive.SavedRoughBallTests.save

    @staticmethod
    def ui(dialog):
        tabs = dialog.findChild(QTabWidget, "reliefRoughBallSavedTabs")
        return tabs, tabs.widget(1)

    def open_probe(self, oid):
        dialog = self.open_saved(oid)
        tabs, probe = self.ui(dialog)
        self.assertEqual(tabs.tabText(1), "同点独立名义复核")
        self.assertFalse(tabs.isTabEnabled(1))
        self.assertFalse(probe.prepare.isEnabled())
        self.button(dialog, "LoadSaved").click()
        self.assertTrue(tabs.isTabEnabled(1))
        tabs.setCurrentIndex(1)
        self.assertEqual(probe.input.toPlainText(), "")
        self.assertFalse(probe.prepare.isEnabled())
        return dialog, probe

    @staticmethod
    def fill_points(probe, points):
        probe.input.setPlainText("\n".join(", ".join(map(repr, point)) for point in points))

    def choose(self, probe, rough=0, finish=1):
        probe.frames[0].setCurrentIndex(probe.frames[0].findData(rough))
        self.assertIsNone(probe._pages)
        probe.frames[1].setCurrentIndex(probe.frames[1].findData(finish))
        self.assertIsNotNone(probe._pages)

    def blank(self, probe):
        self.assertIsNone(probe.snapshot)
        self.assertIsNone(probe._pages)
        self.assertEqual(probe.table.rowCount(), 0)
        self.assertTrue(all(c.currentData() is None and not c.isEnabled() for c in probe.frames))
        self.assertTrue(all(not detail.text() for detail in probe.details))
        self.assertTrue(all(not b.isEnabled() for pair in probe.steppers for b in pair))
        self.assertTrue(all(not b.isEnabled() for b in probe.pager[1:]))

    @staticmethod
    def virtual_point(steps, setup):
        r = F(setup["tool"]["diameter_mm"])/2
        left, _, right, _ = setup["bounds_work_mm"]
        for motion in steps:
            a, b = motion.start_mm, motion.end_mm
            if motion.motion != "connect" or a[0] != b[0] or a[1] == b[1]:
                continue
            x, y = (left+1/64 if a[0]-left < right-a[0] else right-1/64), (a[1]+b[1])/2
            if abs(F(x)-F(a[0])) >= r:
                continue

            def contains(step):
                low, high = sorted((F(step.start_mm[0]), F(step.end_mm[0])))
                px = min(high, max(low, F(x)))
                return (F(x)-px)**2 + (F(y)-F(step.start_mm[1]))**2 <= r*r

            if not any(contains(step) for step in steps if step.motion in ("approach", "cut")):
                return [x, y]
        raise AssertionError("Expected a public synthetic point reached only by the virtual footprint")

    def assert_rows(self, probe, pages):
        self.assertEqual(probe.table.rowCount(), len(pages[0]["samples"]))
        self.assertEqual(pages[0]["offset"], pages[1]["offset"])
        for i, (rough, finish) in enumerate(zip(*(page["samples"] for page in pages), strict=True)):
            self.assertEqual(rough["xy_mm"], finish["xy_mm"])
            texts = [probe.table.item(i, col).text() for col in range(5)]
            self.assertEqual(texts[0], "(" + ", ".join(map(str, rough["xy_mm"])) + ")")
            self.assertEqual(texts[1], f"{_STATES[rough['status']]} / 上界 {rough['nominal_z_upper_mm']}")
            self.assertEqual(texts[3], f"{_STATES[finish['status']]} / "
                                      f"[{finish['nominal_z_lower_mm']}, {finish['nominal_z_upper_mm']}]")
            for sample, col in ((rough, 2), (finish, 4)):
                first, last = sample["first_contact_action_index"], sample["last_lowering_action_index"]
                self.assertEqual(texts[col], " / ".join("无" if n is None else str(n) for n in (first, last)))

    def compare_registry(self, oid, probe, pages, points):
        for page in pages:
            args = self.c.guard() | dict(operation_id=oid, source_plan_hash=page["source_plan_hash"],
                                        spec={"points_work_mm": points}, phase=page["phase"],
                                        frame_index=page["frame"]["frame_index"], playback_hash=page["playback_hash"],
                                        offset=page["offset"], limit=probe.page_size)
            self.assertEqual(page, self.tool(api._READ, args))

    def test_actual_saved_menu_near_and_far_frame_steps_points_paging_and_registry_same_frozen(self):
        for i, (shift, mirror) in enumerate((((0., 0.), False), (geom._FAR, True))):
            with self.subTest(mirror=mirror):
                grid, setup = geom.fixture(shift, mirrored=mirror, flat=11.875 if mirror else None, crest=not mirror)
                self.install(grid)
                marker = self.c.create_line([3., 5.], [5., 7.], **self.c.guard())["entity_id"]
                self.c.select_entities([marker])
                oid, _ = self.create(grid, setup, f"independent-v20-{i}")
                archive_file = self.save(f"双相样点 {i}.cad.json")
                self.tool("open_project", self.c.guard() | {"path": archive_file.name})
                _, finish = self.c._read_saved_rough_ball_relief(oid, **self.c.guard()).preview.operands
                current = self.state()
                dialog, probe = self.open_probe(oid)
                dialog.resize(975, 570)
                self.application.processEvents()
                self.assertLessEqual(dialog.height(), 570)
                for control in (*probe.frames, *probe.details, *probe.pager, *(c for pair in probe.steppers for c in pair)):
                    self.assertTrue(control.isVisible())
                    center = control.mapTo(dialog, control.rect().center())
                    self.assertTrue(dialog.rect().contains(center), control.objectName())
                self.assertIn(setup["frame"]["frame_id"], probe.source.text())
                self.assertIn("分别从原料顶", probe.source.text())
                self.assertIn("不代表真实材料", probe.source.text())

                first = next(step for step in finish.ball.steps if step.motion == "cut")
                x, y = ((first.start_mm[0]+first.end_mm[0])/2, first.start_mm[1])
                radius = setup["tool"]["diameter_mm"]/2
                left, low, _, _ = setup["bounds_work_mm"]
                points = [[x, y], [x, y-radius], [x, nextafter(y-radius, -inf)],
                          self.virtual_point(finish.ball.steps, setup)]
                points.extend([[left+.0625*k, low] for k in range(1, 15)])
                self.fill_points(probe, points)
                real = self.c._relief_playback_rough_ball_snapshot
                with (patch.object(self.c, "_relief_playback_rough_ball_snapshot", wraps=real) as solve,
                      patch.object(self.c, "_solve_bound_rough_ball_relief",
                                   side_effect=AssertionError("preserve already read native paths"))):
                    QTest.mouseClick(probe.prepare, Qt.MouseButton.LeftButton)
                    self.assertIsNotNone(probe.snapshot, probe.status.text())
                    self.assertTrue(all(combo.currentData() is None for combo in probe.frames))
                    self.choose(probe)
                    start = probe._pages
                    self.assert_rows(probe, start)
                    self.assertEqual([row["status"] for row in start[1]["samples"][2:4]], ["unreached", "unreached"])
                    if mirror:
                        self.assertEqual(start[1]["samples"][1]["status"], "contact_only")
                    probe.steppers[0][1].click()
                    self.assertEqual((probe._pages[0]["frame"]["frame_index"], probe._pages[1]["frame"]["frame_index"]),
                                     (1, 1))
                    active = probe._pages
                    self.assert_rows(probe, active)
                    probe.table.setCurrentCell(0, 0)
                    self.assertIn("球头精相", probe.details[1].text())
                    for row in active[1]["cited_actions"]:
                        if row["index"] == active[1]["samples"][0]["last_lowering_action_index"]:
                            self.assertIn(f"S20 动作 {row['index']}／S19 来源 {row['source_s19_action_index']}",
                                          probe.details[1].text())
                            self.assertIn(", ".join(map(str, row["end_mm"])), probe.details[1].text())
                    probe.pager[2].click()
                    second = probe._pages
                    self.assert_rows(probe, second)
                    self.assertEqual(second[0]["offset"], 16)
                    self.assertEqual(probe.table.rowCount(), 2)
                    self.assertEqual(probe.pager[0].text(), "样点 17–18 / 18")
                    self.assertTrue(all(not label.text() for label in probe.details))
                    probe.pager[1].click()
                    self.assertEqual(probe._pages, active)
                    probe.steppers[1][0].click()
                    initial_ball = probe._pages
                    self.assert_rows(probe, initial_ball)
                    self.application.processEvents()
                    self.assertLessEqual(dialog.height(), 570)
                    self.assertEqual((initial_ball[0]["frame"]["frame_index"], initial_ball[1]["frame"]["frame_index"]),
                                     (1, 0))
                    self.assertEqual(initial_ball[1]["cited_actions"], [])
                    solve.assert_called_once()
                for pair in (start, active, second, initial_ball):
                    self.compare_registry(oid, probe, pair, points)
                self.assertEqual(self.state(), current)
                dialog.reject()

    def test_input_aba_bad_finish_page_and_visibility_reject_entire_group(self):
        grid, setup = geom.fixture()
        self.install(grid)
        oid, _ = self.create(grid, setup, "v20-desktop-boundary")
        dialog, probe = self.open_probe(oid)
        points = [[2., 2.], [3., 2.]]
        self.fill_points(probe, points)
        old = probe.input.toPlainText()
        state = self.state()
        actual = self.c._relief_playback_rough_ball_snapshot

        def altered(*args, **kwargs):
            frozen = actual(*args, **kwargs)
            probe.input.setPlainText("2.5, 2")
            probe.input.setPlainText(old)
            return frozen

        with patch.object(self.c, "_relief_playback_rough_ball_snapshot", side_effect=altered):
            probe.prepare.click()
        self.blank(probe)
        probe.prepare.click()
        self.choose(probe)
        valid = point_model.RoughBallPlaybackSnapshot.page

        def wrong_finished(snapshot, phase, frame, offset, limit):
            page = valid(snapshot, phase, frame, offset, limit)
            if phase == "finish":
                page["samples"][0]["nominal_z_upper_mm"] = 99.
            return page

        with patch.object(point_model.RoughBallPlaybackSnapshot, "page", wrong_finished):
            probe.steppers[0][1].click()
        self.blank(probe)
        self.assertIn("PREVIEW_MISMATCH", probe.status.text())
        probe.prepare.click()
        self.choose(probe)

        def frame_aba(snapshot, phase, frame, offset, limit):
            page = valid(snapshot, phase, frame, offset, limit)
            probe.frames[1].setCurrentIndex(probe.frames[1].findData(0))
            probe.frames[1].setCurrentIndex(probe.frames[1].findData(1))
            return page

        with patch.object(point_model.RoughBallPlaybackSnapshot, "page", frame_aba):
            probe.steppers[0][1].click()
        self.blank(probe)
        probe.prepare.click()
        self.choose(probe)
        tabs, _ = self.ui(dialog)
        tabs.setCurrentIndex(0)
        self.blank(probe)
        tabs.setCurrentIndex(1)
        self.blank(probe)
        probe.prepare.click()
        self.choose(probe)

        def hidden(snapshot, phase, frame, offset, limit):
            page = valid(snapshot, phase, frame, offset, limit)
            dialog.hide()
            dialog.show()
            return page

        with patch.object(point_model.RoughBallPlaybackSnapshot, "page", hidden):
            probe.steppers[0][1].click()
        self.blank(probe)
        self.assertFalse(tabs.isTabEnabled(1))
        self.assertEqual(self.state(), state)
        self.button(dialog, "LoadSaved").click()
        tabs.setCurrentIndex(1)
        probe.prepare.click()
        self.choose(probe)
        self.c.create_line([1., 2.], [2., 3.], **self.c.guard())
        self.c.undo(**self.c.guard())
        self.application.processEvents()
        self.blank(probe)
        self.assertFalse(tabs.isTabEnabled(1))
        self.assertEqual(self.state()[-1], state[-1])

    def test_stale_refresh_candidate_disabled_and_trial_never_supply_a_source(self):
        grid, setup = geom.fixture()
        self.install(grid)
        oid, _ = self.create(grid, setup, "v20-ineligible")
        trial = self.trial(grid, core.spec_pair(setup))
        self.assertIsNone(trial.findChild(QTabWidget, "reliefRoughBallSavedTabs"))
        trial.reject()
        self.install(replace(grid, z_datum_mm=grid.z_datum_mm+.25))
        before = self.state()
        dialog = self.open_saved(oid)
        tabs, probe = self.ui(dialog)
        self.button(dialog, "Refresh").click()
        self.assertTrue(self.button(dialog, "ApplyRefresh").isEnabled())
        self.assertFalse(tabs.isTabEnabled(1))
        self.assertIsNone(probe._source)
        self.blank(probe)
        self.assertEqual(self.state(), before)
        dialog.reject()
        self.tool("cam_set_enabled", self.c.guard() | dict(operation_id=oid, enabled=False))
        dialog = self.open_saved(oid)
        tabs, probe = self.ui(dialog)
        self.assertFalse(tabs.isTabEnabled(1))
        self.assertFalse(self.button(dialog, "LoadSaved").isEnabled())
        self.blank(probe)
