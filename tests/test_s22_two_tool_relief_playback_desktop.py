"""Actual saved v17 menu, explicit two-frame selection and immutable point evidence."""

from dataclasses import replace
from struct import pack
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QTabWidget

from engraving.document import WorkbenchError
from engraving.relief_two_tool_playback import TwoToolPlaybackSnapshot
from engraving.relief_two_tool_probe_panel import TwoToolProbePanel
import test_s19_relief_rectangular_keepout as geom
import test_s20_two_tool_relief as process
import test_s21_saved_two_tool_relief_desktop as saved
from test_s22_two_tool_relief_playback import _INSPECT, _READ

_PREFIX = "reliefTwoToolProbe"


class TwoToolProbeDesktopTests(unittest.TestCase):
    fixture = saved.SavedTwoToolDesktopTests

    @classmethod
    def setUpClass(cls):
        cls.fixture.setUpClass()
        cls.application = cls.fixture.application

    setUp = fixture.setUp
    close_window = fixture.close_window
    action = fixture.action
    install = fixture.install
    state = fixture.state
    tool = fixture.tool
    open = fixture.open
    open_saved = fixture.open_saved
    fill = fixture.fill
    input = fixture.input
    label = fixture.label
    error = staticmethod(fixture.error)
    trial = fixture.trial
    button = fixture.button
    prepare = fixture.prepare
    control = staticmethod(fixture.control)
    review = staticmethod(fixture.review)
    select_phase = fixture.select_phase
    phase = fixture.phase

    def create(self, anchor=(0., 0.), mirrored=False):
        grid, setup, _, heights = geom.fixture(anchor, mirrored=mirrored, inside_high=False)
        self.install(grid)
        trial = self.trial(grid, process.two_tools(setup))
        self.assertIsNone(trial.findChild(TwoToolProbePanel))
        self.button(trial, "Save").click()
        record, = self.c.document.drawing.cam_operations
        return grid, setup, heights, record.id

    def probe(self, dialog):
        tabs = dialog.findChild(QTabWidget, "reliefTwoToolSavedTabs")
        panel = dialog.findChild(TwoToolProbePanel, f"{_PREFIX}Panel")
        return tabs, panel

    def open_probe(self, oid):
        dialog = self.open_saved(oid)
        tabs, panel = self.probe(dialog)
        self.assertTrue(tabs.isTabEnabled(1))
        self.assertEqual(tabs.tabText(1), "同点独立名义对照")
        tabs.setCurrentIndex(1)
        self.assertIs(panel, tabs.currentWidget())
        return dialog, tabs, panel

    @staticmethod
    def select_frames(panel, rough, finish):
        for control, index in zip(panel.frames, (rough, finish), strict=True):
            control.setCurrentIndex(control.findData(index))

    def empty(self, panel):
        self.assertIsNone(panel.snapshot)
        self.assertIsNone(panel._pages)
        self.assertTrue(all(not frame.isEnabled() and frame.currentData() is None for frame in panel.frames))
        self.assertEqual(panel.table.rowCount(), 0)
        self.assertTrue(all(not label.text() for label in panel.details))

    @staticmethod
    def text(points):
        return "\n".join(f"{x}, {y}" for x, y in points)

    def test_real_saved_menu_near_and_mirrored_far_exact_mcp_two_frame_table_and_source_evidence(self):
        line = self.c.create_line([2., 4.], [5., 8.], **self.c.guard())["entity_id"]
        self.c.select_entities([line])
        for anchor, mirrored in (((0., 0.), False), ((588_204.25, -612_035.625), True)):
            with self.subTest(anchor=anchor):
                _, setup, _, oid = self.create(anchor, mirrored)
                if mirrored:
                    path = self.workspace / "镜像名义复核.cad.json"
                    with patch("engraving.desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
                        self.action("另存为").trigger()
                    with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(path), "")):
                        self.action("打开工程").trigger()
                    self.assertEqual(self.c.document.project_path, path)
                    self.c.select_entities([line])
                before = self.state()
                dialog, tabs, panel = self.open_probe(oid)
                self.assertEqual(panel.input.toPlainText(), "")
                self.assertFalse(panel.prepare.isEnabled())
                self.assertTrue(all(frame.currentData() is None for frame in panel.frames))
                self.assertEqual(panel.prepare.objectName(), _PREFIX + "Prepare")
                self.assertIn(str(anchor[0]), dialog.findChild(QLabel, _PREFIX + "Source").text())
                self.assertIn("不合并去料", panel.source.text())
                left, low, _, _ = setup["bounds_work_mm"]
                points = [[left+.0625, low+1.], [left+.25, low+.25], [5., 5.], [left, low]]
                query = dict(operation_id=oid, spec={"points_work_mm": points}, **self.c.guard())
                with (patch.object(self.c, "_read_saved_two_tool_relief", side_effect=AssertionError("frozen v17 source")),
                      patch.object(self.c, "_relief_two_tool_snapshot", side_effect=AssertionError("do not solve again")),
                      patch.object(self.c, "_relief_playback_two_tools_snapshot",
                                   wraps=self.c._relief_playback_two_tools_snapshot) as build):
                    panel.input.setPlainText(self.text(points))
                    QTest.mouseClick(panel.prepare, Qt.MouseButton.LeftButton)
                    self.assertIsNotNone(panel.snapshot)
                    self.assertIs(panel.snapshot.source, panel._source)
                    build.assert_called_once_with(oid, query["spec"], reviewed=panel._source, **self.c.guard())
                    self.assertIsNone(panel.frames[0].currentData())
                    self.assertIsNone(panel.frames[1].currentData())
                    r0, f0 = (len(phase.frames)-1 for phase in panel.snapshot.phases)
                    panel.frames[0].setCurrentIndex(panel.frames[0].findData(r0))
                    self.assertEqual(panel.table.rowCount(), 0)
                    self.select_frames(panel, r0, f0)
                    self.assertEqual(panel.table.rowCount(), len(points))
                    self.assertEqual(panel.table.item(0, 0).text(), str(tuple(points[0])))
                    self.assertIn("名义高度降低", panel.table.item(0, 1).text())
                    self.assertIn("未到达 / 0.0", panel.table.item(0, 3).text())
                    self.assertIn("未到达 / 0.0", panel.table.item(1, 1).text())
                    self.assertIn("名义高度降低", panel.table.item(1, 3).text())
                    panel.table.setCurrentCell(1, 0)
                    self.assertIn("无可定位动作", panel.details[0].text())
                    self.assertNotIn("XYZ", panel.details[0].text())
                    self.assertIn("S19 来源", panel.details[1].text())
                    both = panel._pages
                    self.select_frames(panel, r0, 0)
                    self.assertEqual(panel._pages[0], both[0])
                    self.assertIsNone(panel._pages[1]["frame"]["stage_id"])
                    self.assertIn("未到达 / 0.0", panel.table.item(1, 3).text())
                    self.assertFalse(any(label.text() for label in panel.details))
                    panel.frames[1].setCurrentIndex(0)
                    self.assertEqual(panel.table.rowCount(), 0)
                    self.assertIn("分别明确选择", panel.status.text())
                    self.select_frames(panel, r0, f0)
                    self.assertEqual(panel._pages, both)
                    build.assert_called_once()
                summary = self.tool(_INSPECT, query)
                self.assertEqual(summary, panel.snapshot.summary())
                for i, (kind, frame) in enumerate((("rough", r0), ("finish", f0))):
                    actual = self.tool(_READ, query | {"phase": kind, "frame_index": frame,
                                                       "playback_hash": summary["playback_hash"], "limit": 64})
                    self.assertEqual(panel._pages[i], actual)
                    sample = actual["samples"][i]
                    panel.table.setCurrentCell(i, 0)
                    action = next(ref for ref in actual["cited_actions"]
                                  if ref["index"] == sample["last_lowering_action_index"])
                    text = panel.details[i].text()
                    self.assertIn(f"S20 动作 {action['index']}／S19 来源 {action['source_s19_action_index']}", text)
                    for term in ("start_mm", "end_mm"):
                        self.assertIn(str(tuple(action[term])), text)
                    self.assertIn(f"层 {action['layer_index']}", text)
                panel.table.setCurrentCell(2, 0)
                for width, height in ((975, 570), (820, 540)):
                    dialog.resize(width, height)
                    self.application.processEvents()
                    self.assertGreaterEqual(panel.table.viewport().height(), 2 * panel.table.rowHeight(0))
                    for scroll, detail in zip(panel.detail_scrollers, panel.details, strict=True):
                        self.assertTrue(scroll.isVisible())
                        self.assertIs(scroll.widget(), detail)
                        self.assertTrue(detail.text())
                        self.assertEqual(scroll.minimumHeight(), scroll.maximumHeight())
                tabs.setCurrentIndex(0)
                self.empty(panel)
                self.select_phase(dialog, "rough")
                self.assertIsNotNone(self.review(dialog).snapshot)
                self.assertEqual(self.state(), before)
                self.assertEqual(self.c.document.selection, (line,))
                self.assertEqual(self.window.canvas._cam_paths, ())
                dialog.reject()
                self.c.cam_delete(oid, **self.c.guard())

    def test_input_tab_and_late_bad_second_page_clear_both_columns_and_never_keep_details(self):
        _, _, _, oid = self.create()
        dialog, tabs, panel = self.open_probe(oid)
        before = self.state()
        original_input = "5, 5\n7, 4"
        panel.input.setPlainText(original_input)
        panel.prepare.click()
        self.select_frames(panel, 1, 1)
        panel.table.setCurrentCell(0, 0)
        self.assertEqual(panel.table.rowCount(), 2)
        self.assertTrue(all(label.text() for label in panel.details))
        panel.input.setPlainText("not an XY")
        self.empty(panel)
        panel.prepare.click()
        self.assertIn("须明确输入", panel.status.text())
        self.empty(panel)
        panel.input.setPlainText(original_input)
        self.empty(panel)
        panel.prepare.click()
        self.select_frames(panel, 1, 1)
        self.assertEqual(panel.table.rowCount(), 2)

        original = TwoToolPlaybackSnapshot.page

        def forged(snapshot, phase, *args):
            page = original(snapshot, phase, *args)
            if phase == "finish":
                page["samples"][0]["z_mm"] += 1
            return page

        with patch.object(TwoToolPlaybackSnapshot, "page", forged):
            self.select_frames(panel, 2, 1)
        self.assertIn("PREVIEW_MISMATCH", panel.status.text())
        self.empty(panel)
        panel.prepare.click()

        def aba(snapshot, phase, *args):
            page = original(snapshot, phase, *args)
            if phase == "finish":
                panel.input.setPlainText("6, 5")
                panel.input.setPlainText(original_input)
            return page

        with patch.object(TwoToolPlaybackSnapshot, "page", aba):
            self.select_frames(panel, 1, 1)
        self.empty(panel)
        panel.prepare.click()
        self.select_frames(panel, 1, 1)
        tabs.setCurrentIndex(0)
        tabs.setCurrentIndex(1)
        self.empty(panel)
        with patch.object(self.c, "_relief_playback_two_tools_snapshot",
                          wraps=self.c._relief_playback_two_tools_snapshot) as build:
            panel.prepare.click()
            self.select_frames(panel, 1, 1)
            build.assert_called_once()
        self.assertEqual(panel.table.rowCount(), 2)
        dialog.hide()
        dialog.open()
        self.empty(panel)
        self.assertFalse(tabs.isTabEnabled(1))
        self.assertFalse(panel.prepare.isEnabled())
        self.assertEqual(self.state(), before)

    def test_only_current_complete_saved_group_can_enable_tab_and_final_revision_guard_wins(self):
        grid, _, heights, oid = self.create()
        dialog, tabs, panel = self.open_probe(oid)
        request = dict(operation_id=oid, spec={"points_work_mm": [[5., 5.]]}, **self.c.guard())
        native = panel._source
        for wrong in (native.preview, replace(native, plan_hash="0"*64)):
            with self.assertRaises(WorkbenchError) as error:
                self.c._relief_playback_two_tools_snapshot(**request, reviewed=wrong)
            self.assertEqual(error.exception.code, "PREVIEW_MISMATCH")
        panel.input.setPlainText("5, 5")
        build = self.c._relief_playback_two_tools_snapshot
        previous_files = self.state()[-1]

        def changed(*args, **kwargs):
            result = build(*args, **kwargs)
            self.c.create_line([0., 1.], [2., 4.], **self.c.guard())
            return result

        with patch.object(self.c, "_relief_playback_two_tools_snapshot", side_effect=changed):
            panel.prepare.click()
        self.empty(panel)
        self.assertFalse(tabs.isTabEnabled(1))
        self.assertFalse(panel.prepare.isEnabled())
        self.assertIn("工程、版本或选区已变化", dialog.findChild(QLabel, "error").text())
        self.assertEqual(previous_files, self.state()[-1])
        dialog.reject()

        self.tool("cam_set_enabled", dict(operation_id=oid, enabled=False, **self.c.guard()))
        dialog = self.open_saved(oid)
        tabs, panel = self.probe(dialog)
        self.assertFalse(tabs.isTabEnabled(1))
        self.assertFalse(panel.input.isEnabled())
        self.assertFalse(panel.prepare.isEnabled())
        with patch.object(self.c, "_relief_playback_two_tools_snapshot", side_effect=AssertionError("inactive")):
            panel.prepare.clicked.emit()
        dialog.reject()
        self.tool("cam_set_enabled", dict(operation_id=oid, enabled=True, **self.c.guard()))
        heights[7] -= .125
        self.install(replace(grid, elevations=pack(f"<{len(heights)}f", *heights)))
        dialog = self.open_saved(oid)
        tabs, panel = self.probe(dialog)
        self.assertTrue(self.button(dialog, "Refresh").isEnabled())
        self.button(dialog, "Refresh").click()
        self.assertTrue(self.button(dialog, "ApplyRefresh").isEnabled())
        self.assertFalse(tabs.isTabEnabled(1))
        self.assertFalse(panel.input.isEnabled())
        self.empty(panel)
        dialog.reject()
        self.assertEqual(previous_files, self.state()[-1])


if __name__ == "__main__":
    unittest.main()
