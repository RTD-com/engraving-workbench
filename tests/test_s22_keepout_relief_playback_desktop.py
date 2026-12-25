"""Open a real saved v16 process and explicitly review its same frozen path at typed XY points."""

from dataclasses import replace
from struct import pack
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QTabWidget, QWidget

import test_s21_relief_keepout_desktop as saved_ui
import test_s22_keepout_relief_playback as core
import test_s21_saved_rectangular_keepout_relief as archive

_PREFIX = "reliefKeepoutPlayback"


class S22KeepoutReliefDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        saved_ui.SavedKeepoutDesktopTests.setUpClass()
        cls.application = saved_ui.SavedKeepoutDesktopTests.application

    base = saved_ui.SavedKeepoutDesktopTests
    setUp = base.setUp
    close_window = base.close_window
    install = base.install
    action = base.action
    core_create = base.core_create
    control = base.control
    review = base.review
    widget = base.widget
    label = base.label
    button = base.button
    click = base.click
    state_of = base.state_of
    state = base.state
    choose = base.choose
    saved = base.saved
    tool = base.tool
    points_for = core.S22KeepoutPlaybackTests.points_for

    def panel(self, dialog):
        tabs = dialog.findChild(QTabWidget, "reliefProcessSavedTabs")
        probes = dialog.findChild(QWidget, f"{_PREFIX}Panel")
        self.assertIs(tabs.widget(1), probes)
        return tabs, probes

    @staticmethod
    def type_points(probes, points):
        probes.input.setPlainText("\n".join(", ".join(map(str, xy)) for xy in points))

    def reset(self, probes):
        self.assertIsNone(probes.review.snapshot)
        self.assertIsNone(probes.review.plot.snapshot)
        self.assertIsNone(probes.review.point_index)
        self.assertFalse(probes.review.timer.isActive())
        self.assertFalse(probes.review.first.isEnabled())
        self.assertFalse(probes.review.last.isEnabled())
        self.assertEqual(probes.review.action_detail.text(), "")

    def test_real_saved_v16_near_and_far_reopened_scope_matches_registered_read_and_does_not_reload_path(self):
        cases = [(replace(grid, id=f"explicit-desktop-grid-{i}"), setup, box)
                 for i, (anchor, mirror) in enumerate(core._CASES)
                 for grid, setup, box, _ in [archive.fixture(anchor, mirrored=mirror)]]
        self.install(*(grid for grid, *_ in cases))
        ids = [self.core_create(grid, setup, box, f"fresh-s22-{i}") for i, (grid, setup, box) in enumerate(cases)]
        self.tool("save_project_as", self.c.guard() | {"path": "点复核工程.cad.json"})
        self.tool("open_project", self.c.guard() | {"path": "点复核工程.cad.json"})
        before = self.state()

        for oid, (_, setup, box) in zip(ids, cases, strict=True):
            with self.subTest(oid=oid):
                with patch.object(self.c, "_read_saved_relief_snapshot", wraps=self.c._read_saved_relief_snapshot) as read:
                    dialog = self.saved(oid)
                    read.assert_called_once()
                frozen = self.review(dialog).snapshot
                tabs, probes = self.panel(dialog)
                self.assertEqual(tabs.currentIndex(), 0)
                self.assertTrue(tabs.isTabEnabled(1))
                tabs.setCurrentIndex(1)
                self.application.processEvents()
                self.reset(probes)
                self.assertFalse(probes.prepare.isEnabled())
                self.assertEqual(probes.input.toPlainText(), "")
                self.assertIn("工件原点在图纸 XY", probes.source_label.text())
                frame = setup["frame"]
                self.assertIn(frame["frame_id"], probes.source_label.text())
                self.assertIn(", ".join(map(str, frame["origin_drawing_xy_mm"])), probes.source_label.text())
                self.assertIn(frozen.plan_hash, probes.source_label.toolTip())
                self.assertFalse(self.button(dialog, "LoadSaved").isEnabled())
                points = self.points_for(frozen, box)
                first_entry = list(next(step.line.end_mm[:2] for step in frozen.steps if step.line.motion == "approach"))
                if first_entry not in points:
                    points.append(first_entry)
                self.type_points(probes, points)
                with (patch.object(self.c, "_read_saved_relief_snapshot", side_effect=AssertionError("duplicate solve")),
                      patch.object(self.c, "_relief_process_keepout_snapshot", side_effect=AssertionError("duplicate CAM")),
                      patch.object(self.c, "_relief_playback_keepout_snapshot",
                                   wraps=self.c._relief_playback_keepout_snapshot) as evaluate):
                    self.click(probes.prepare)
                    self.assertEqual(probes.status.text(), "")
                    evaluate.assert_called_once()
                    self.assertIs(evaluate.call_args.kwargs["reviewed"], frozen)
                    reviewed = probes.review
                    playback = reviewed.snapshot
                    self.assertIs(playback.source, frozen)
                    self.assertEqual(reviewed.frame_index, 0)
                    self.assertEqual(reviewed.points.count(), len(points) + 1)
                    self.assertIn("闭框未评估", reviewed.summary.text())
                    self.assertIn("不绘制样点", reviewed.legend.text())
                    last = len(playback.frames)-1
                    reviewed.frames.setCurrentIndex(last)
                    ui_page = playback.page(last, 0, 100)
                    self.assertEqual(reviewed.frame_index, last)
                    masked = reviewed.points.findData(0)  # Literally on a boundary corner.
                    reviewed.points.setCurrentIndex(masked)
                    self.assertEqual(ui_page["samples"][0]["status"], "excluded_keepout")
                    self.assertIn("闭保留框未评估", reviewed.detail.text())
                    self.assertNotIn("工件 XYZ", reviewed.detail.text())
                    self.assertFalse(reviewed.first.isEnabled() or reviewed.last.isEnabled())
                    self.assertIsNone(reviewed.plot.selected_index)

                    plot = reviewed.plot
                    image = plot.grab().toImage()
                    pixel = plot._view().to_pixels((box[0]+box[2])/2, (box[1]+box[3])/2)
                    scale = image.devicePixelRatio()
                    self.assertEqual(image.pixelColor(round(pixel.x()*scale), round(pixel.y()*scale)).name(), "#e8e0ee")
                    QTest.mouseClick(plot, Qt.MouseButton.LeftButton, pos=pixel.toPoint())
                    self.assertIn("闭保留框未评估", reviewed.detail.text())
                    self.assertEqual(reviewed.action_detail.text(), "")

                    # Two points almost coincide in screen pixels, but the exact outside point is selectable.
                    outside = reviewed.points.findData(4)
                    reviewed.points.setCurrentIndex(outside)
                    self.assertEqual(reviewed.point_index, 4)
                    self.assertIn("未到达", reviewed.detail.text())
                    self.assertIn(str(points[4][0]), reviewed.detail.text())

                    evidence = {a["index"]: a for a in ui_page["cited_actions"]}
                    wet = next(row for row in ui_page["samples"] if row["last_lowering_action_index"] is not None
                               and evidence[row["first_contact_action_index"]]["motion"] == "approach")
                    reviewed.points.setCurrentIndex(reviewed.points.findData(wet["index"]))
                    self.assertEqual(reviewed.action_index, wet["last_lowering_action_index"])
                    self.assertTrue(reviewed.first.isEnabled())
                    self.click(reviewed.first)
                    cited = evidence[reviewed.action_index]
                    self.assertEqual(cited["index"], wet["first_contact_action_index"])
                    self.assertIn("首次接触 · 垂直进入", reviewed.action_detail.text())
                    self.assertIn(cited["stage_id"], reviewed.action_detail.text())
                    self.assertIn(f"层 {cited['layer_index']}", reviewed.action_detail.text())
                    self.assertIn(f"S19 来源动作 {cited['source_s19_action_index']}", reviewed.action_detail.text())
                    self.assertIn(", ".join(map(str, cited["start_mm"])), reviewed.action_detail.text())
                    self.assertIn(", ".join(map(str, cited["end_mm"])), reviewed.action_detail.text())
                    self.assertNotIn("虚拟横移", reviewed.action_detail.text())
                    evaluate.assert_called_once()
                arguments = {"operation_id": oid, "spec": {"points_work_mm": points}, **self.c.guard()}
                registered = self.tool(core._INSPECT, arguments)
                self.assertEqual(registered, playback.summary())
                self.assertEqual(ui_page, self.tool(core._READ, arguments | {"frame_index": last,
                    "playback_hash": registered["playback_hash"], "limit": 100}))
                self.assertEqual(self.state(), before)
                dialog.reject()
                self.reset(probes)

    def test_only_current_read_source_all_stale_modes_and_late_results_are_cleared(self):
        grid, setup, box, values = archive.fixture()
        self.install(grid)
        oid = self.core_create(grid, setup, box, "late")
        saved_path = self.root / "保存原工程.cad.json"
        self.tool("save_project_as", {"path": saved_path.name, **self.c.guard()})
        original = saved_path.read_bytes()
        dialog = self.saved(oid)
        tabs, probes = self.panel(dialog)
        tabs.setCurrentIndex(1)
        self.type_points(probes, [box[:2]])
        real = self.c._relief_playback_keepout_snapshot
        current = self.state()

        def late(*args, **kwargs):
            model = real(*args, **kwargs)
            tabs.setCurrentIndex(0)
            tabs.setCurrentIndex(1)
            probes.prepare.clicked.emit()
            return model

        with patch.object(self.c, "_relief_playback_keepout_snapshot", side_effect=late) as observed:
            self.click(probes.prepare)
            observed.assert_called_once()
        self.reset(probes)
        self.assertEqual(self.state(), current)
        self.click(probes.prepare)
        self.assertIsNotNone(probes.review.snapshot)
        probes.input.setPlainText("故障")
        self.click(probes.prepare)
        self.assertIn("第 1 行", probes.status.text())
        self.reset(probes)
        self.type_points(probes, [box[:2]])
        self.click(probes.prepare)
        self.click(probes.review.play)
        self.assertTrue(probes.review.timer.isActive())
        dialog.hide()
        dialog.open()
        self.assertFalse(tabs.isTabEnabled(1))
        self.reset(probes)
        self.click(self.button(dialog, "LoadSaved"))
        self.assertTrue(tabs.isTabEnabled(1))
        tabs.setCurrentIndex(1)
        self.click(probes.prepare)
        self.assertIsNotNone(probes.review.snapshot)
        dialog.reject()

        self.c.cam_set_enabled(oid, False, **self.c.guard())
        off = self.saved(oid)
        off_tabs, off_points = self.panel(off)
        self.assertFalse(off_tabs.isTabEnabled(1))
        self.assertFalse(off_points.prepare.isEnabled())
        off.reject()
        self.c.cam_set_enabled(oid, True, **self.c.guard())
        self.install()
        missing = self.saved(oid)
        self.assertFalse(self.panel(missing)[0].isTabEnabled(1))
        self.assertIn("缺失", self.label(missing, "SavedStatus"))
        missing.reject()
        values[2] += .25
        self.install(replace(grid, elevations=pack(f"<{len(values)}f", *values)))
        stale = self.saved(oid)
        other_tabs, other_probes = self.panel(stale)
        self.assertFalse(other_tabs.isTabEnabled(1))
        self.click(self.button(stale, "Refresh"))
        self.assertIsNotNone(self.review(stale).snapshot)
        self.assertFalse(other_tabs.isTabEnabled(1))
        self.assertFalse(other_probes.prepare.isEnabled())
        self.assertTrue(self.button(stale, "Apply").isEnabled())
        self.assertEqual(saved_path.read_bytes(), original)
        stale.reject()


if __name__ == "__main__":
    unittest.main()
