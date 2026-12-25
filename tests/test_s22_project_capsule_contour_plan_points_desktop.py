"""Actual saved-contour QAction and explicit point table use the registered S22 result."""

import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QPlainTextEdit, QPushButton, QTableWidget, QTabWidget

from engraving import storage
from engraving.relief_playback_panel import PLANAR_MENU_TITLE
import test_s21_project_capsule_contour_plan as archive
import test_s21_project_capsule_contour_plan_desktop as old
import test_s22_project_capsule_contour_plan_points as core


class CapsuleContourPointDesktopTests(unittest.TestCase):
    setUpClass = classmethod(old.CapsulePlanDesktopTests.setUpClass.__func__)
    action = old.CapsulePlanDesktopTests.action
    setUp = old.CapsulePlanDesktopTests.setUp
    tool = old.CapsulePlanDesktopTests.tool
    fixture = old.CapsulePlanDesktopTests.fixture
    request = old.CapsulePlanDesktopTests.request
    spec = old.CapsulePlanDesktopTests.spec
    state = old.CapsulePlanDesktopTests.state
    open = old.CapsulePlanDesktopTests.open
    widget = staticmethod(old.CapsulePlanDesktopTests.widget)
    combo = old.CapsulePlanDesktopTests.combo
    button = old.CapsulePlanDesktopTests.button
    line = old.CapsulePlanDesktopTests.line
    text = old.CapsulePlanDesktopTests.text
    rows = old.CapsulePlanDesktopTests.rows
    fill = old.CapsulePlanDesktopTests.fill
    blank = old.CapsulePlanDesktopTests.blank
    choose_layer = old.CapsulePlanDesktopTests.choose_layer
    click = old.CapsulePlanDesktopTests.click
    saved_view = old.CapsulePlanDesktopTests.saved_view
    stored = old.CapsulePlanDesktopTests.stored
    displayed_request = old.CapsulePlanDesktopTests.displayed_request
    store_preview = old.CapsulePlanDesktopTests.store_preview
    identity = old.CapsulePlanDesktopTests.identity
    slot = old.CapsulePlanDesktopTests.slot
    samples = core.CapsuleContourPointTests._samples

    @staticmethod
    def point_widget(dialog, cls, key):
        return dialog.findChild(cls, "capsuleContourSavedProbe" + key)

    def sample_table(self, dialog):
        return self.point_widget(dialog, QTableWidget, "Table")

    def note(self, dialog, key="Status"):
        return self.point_widget(dialog, QLabel, key).text()

    def sample_input(self, dialog):
        return self.point_widget(dialog, QPlainTextEdit, "Input")

    def sample_frame(self, dialog):
        return self.point_widget(dialog, QComboBox, "Frame")

    def tabs(self, dialog):
        return self.widget(dialog, QTabWidget, "Tabs")

    def probe_button(self, dialog):
        return self.point_widget(dialog, QPushButton, "Inspect")

    def probe(self, dialog):
        inspect = self.probe_button(dialog)
        self.assertTrue(inspect.isEnabled() and inspect.isVisible())
        QTest.mouseClick(inspect, Qt.MouseButton.LeftButton)

    def no_rows(self, dialog):
        self.assertEqual(self.sample_table(dialog).rowCount(), 0)
        self.assertIsNone(self.sample_frame(dialog).currentData())
        self.assertEqual(self.note(dialog, "Detail"), "")
        self.assertFalse(self.window.canvas._preview)

    def make(self, mirror=False):
        self.store_preview(self.displayed_request(mirror), "镜像归档" if mirror else "近处归档")
        plan = self.slot()["plan"]
        path = "镜像样件.cad.json" if mirror else "近处样件.cad.json"
        self.tool("save_project_as", {"path": path, **self.c.guard()})
        self.tool("open_project", {"path": path, **self.c.guard()})
        return plan

    def set_points(self, dialog, points):
        self.sample_input(dialog).setPlainText("\n".join(f"{x!r}, {y!r}" for x, y in points))

    def choose_frame(self, dialog, index):
        box = self.sample_frame(dialog)
        box.setCurrentIndex(box.findData(index))
        return self.sample_table(dialog)

    def test_actual_near_and_far_mirrored_manual_samples_true_arc_detail_and_no_redo_or_overlay(self):
        for mirror in (False, True):
            with self.subTest(mirror=mirror):
                c = self.c
                plan = self.make(mirror)
                source = self.tool(archive._READ, self.identity(plan) | {"limit": 100})
                points = self.samples(source)
                request = self.identity(plan) | {"review_hash": source["review_hash"], "points_work_xy_mm": points}
                expected = self.tool(core._TOOL, request)
                state = self.state()
                dialog = self.saved_view()
                self.assertFalse(self.tabs(dialog).isTabEnabled(1))
                self.assertFalse(self.probe_button(dialog).isEnabled())
                with (patch.object(c, "_project_capsule_contour_plan_snapshot",
                                   wraps=c._project_capsule_contour_plan_snapshot) as build,
                      patch.object(c, "_probe_project_capsule_contour_snapshot",
                                   wraps=c._probe_project_capsule_contour_snapshot) as check,
                      patch.object(storage, "save_project", side_effect=AssertionError("sample view saved")),
                      patch.object(storage, "read_dxf", side_effect=AssertionError("sample view read source file"))):
                    self.click(dialog, "Inspect")
                    self.assertFalse(self.tabs(dialog).isTabEnabled(1))
                    build.assert_not_called()
                    self.click(dialog, "Recalculate")
                    build.assert_called_once()
                    self.assertTrue(self.tabs(dialog).isTabEnabled(1))
                    self.choose_layer(dialog, 1)
                    self.assertEqual(len(self.window.canvas._preview), 4)
                    self.tabs(dialog).setCurrentIndex(1)
                    self.assertEqual(self.sample_input(dialog).toPlainText(), "")
                    self.assertFalse(self.probe_button(dialog).isEnabled())
                    self.assertIn(source["review_hash"], self.note(dialog, "Source"))
                    self.no_rows(dialog)
                    self.assertIn("尚未复核", self.note(dialog))
                    self.set_points(dialog, points)
                    self.no_rows(dialog)
                    check.assert_not_called()
                    self.probe(dialog)
                    check.assert_called_once()
                    self.no_rows(dialog)
                    self.assertTrue(self.sample_frame(dialog).isEnabled())
                    self.assertIn("未选择帧", self.note(dialog))
                    self.assertEqual(self.sample_frame(dialog).count(), expected["frame_count"] + 1)
                    for index in (0, 1, 3, 2):
                        table = self.choose_frame(dialog, index)
                        samples = [table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in range(table.rowCount())]
                        self.assertEqual(samples, expected["frames"][index]["samples"])
                        self.assertEqual(len(samples), len(points))
                        self.assertEqual(self.note(dialog, "Detail"), "")
                        self.assertFalse(self.window.canvas._preview)
                    table = self.choose_frame(dialog, 3)
                    first_arc = expected["frames"][-1]["samples"][0]["first_contact_action_index"]
                    deepest_arc = expected["frames"][-1]["samples"][0]["last_lowering_action_index"]
                    self.assertNotEqual(first_arc, deepest_arc)
                    item = table.item(0, 1)
                    table.scrollToItem(item)
                    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualItemRect(item).center())
                    detail = self.note(dialog, "Detail")
                    self.assertIn("首次接触", detail)
                    self.assertIn("最后降低", detail)
                    for index in (first_arc, deepest_arc):
                        arc = source["steps"][index]
                        identifier = next(s["entity_id"] for s in source["cut_sources"] if s["action_index"] == index)
                        for fragment in (f"动作 {index}", identifier, str(tuple(arc["start_mm"])),
                                         str(tuple(arc["end_mm"])), str(tuple(arc["center_mm"])), f"{arc['sweep_deg']:+g}°"):
                            self.assertIn(fragment, detail)
                    self.assertEqual(table.item(0, 3).text(), "名义高度降低")
                    # Midpoint of the arc's chord is not a witnessed cut.
                    self.assertEqual(table.item(3, 3).text(), "未获名义触达证据")
                    table.setCurrentCell(3, 0)
                    self.assertIn("没有可定位", self.note(dialog, "Detail"))
                    self.assertNotIn("工件 XYZ", self.note(dialog, "Detail"))
                    self.tabs(dialog).setCurrentIndex(0)
                    self.assertEqual(len(self.window.canvas._preview), 4)
                    self.tabs(dialog).setCurrentIndex(1)
                    self.no_rows(dialog)
                    self.assertEqual(self.sample_input(dialog).toPlainText().count("\n") + 1, len(points))
                    self.assertFalse(self.sample_frame(dialog).isEnabled())
                    self.assertIn("尚未复核", self.note(dialog))
                    build.assert_called_once()
                    check.assert_called_once()
                self.assertFalse(self.window.canvas._cam_paths)
                self.assertEqual(self.state(), state)

    def test_outside_exact_input_failure_and_late_results_never_show_old_samples(self):
        c = self.c
        plan = self.make(mirror=True)
        source = self.tool(archive._READ, self.identity(plan) | {"limit": 100})
        points = self.samples(source)
        before = self.state()
        dialog = self.saved_view()
        self.click(dialog, "Inspect")
        self.click(dialog, "Recalculate")
        self.tabs(dialog).setCurrentIndex(1)
        self.set_points(dialog, points)
        self.probe(dialog)
        self.choose_frame(dialog, 1)
        self.assertEqual(self.sample_table(dialog).rowCount(), len(points))

        xmax = source["stock"]["bounds_work_mm"][2]
        self.set_points(dialog, [points[0], [xmax+1.0, 0.0]])
        self.no_rows(dialog)
        self.probe(dialog)
        self.no_rows(dialog)
        self.assertIn("PLANAR_PROBE_OUTSIDE_STOCK", self.note(dialog))
        check = c._probe_project_capsule_contour_snapshot
        with patch.object(c, "_probe_project_capsule_contour_snapshot", wraps=check) as probe:
            for invalid in ("9007199254740993, 0", "1e-9000, 0", "true, 0", "0, 0\n-0, 0"):
                with self.subTest(invalid=invalid):
                    self.sample_input(dialog).setPlainText(invalid)
                    self.probe(dialog)
                    self.no_rows(dialog)
                    self.assertIn("未复核样点", self.note(dialog))
            probe.assert_not_called()
        self.set_points(dialog, points)

        def input_aba(*args):
            result = check(*args)
            edit = self.sample_input(dialog)
            raw = edit.toPlainText()
            edit.setPlainText("0, 0")
            edit.setPlainText(raw)
            return result

        def tab_aba(*args):
            result = check(*args)
            self.tabs(dialog).setCurrentIndex(0)
            self.tabs(dialog).setCurrentIndex(1)
            return result

        def wrong_report(*args):
            return check(*args) | {"record_hash": "0"*64}

        for interrupted in (input_aba, tab_aba, wrong_report):
            with self.subTest(interrupted=interrupted.__name__):
                with patch.object(c, "_probe_project_capsule_contour_snapshot", side_effect=interrupted):
                    self.probe(dialog)
                self.no_rows(dialog)
                self.assertFalse(self.sample_frame(dialog).isEnabled())
        self.assertIn("PREVIEW_MISMATCH", self.note(dialog))
        self.assertEqual(self.state(), before)

        def hide_and_return(*args):
            result = check(*args)
            dialog.hide()
            dialog.show()
            return result

        with patch.object(c, "_probe_project_capsule_contour_snapshot", side_effect=hide_and_return):
            self.probe(dialog)
        self.no_rows(dialog)
        self.assertFalse(self.tabs(dialog).isTabEnabled(1))
        self.assertEqual(self.sample_input(dialog).toPlainText(), "")
        self.assertEqual(self.state(), before)
        self.click(dialog, "Inspect")
        self.click(dialog, "Recalculate")
        self.tabs(dialog).setCurrentIndex(1)
        self.set_points(dialog, points)
        self.probe(dialog)
        self.choose_frame(dialog, 2)
        self.window.showMinimized()
        self.app.processEvents()
        self.window.showNormal()
        dialog.showNormal()
        self.app.processEvents()
        self.no_rows(dialog)
        self.assertFalse(self.tabs(dialog).isTabEnabled(1))
        self.assertEqual(self.sample_input(dialog).toPlainText(), "")
        self.click(dialog, "Inspect")
        self.click(dialog, "Recalculate")
        self.tabs(dialog).setCurrentIndex(1)
        self.set_points(dialog, points)
        c.update_layer("Original right half", locked=True, **c.guard())
        self.assertFalse(self.tabs(dialog).isTabEnabled(1))
        self.no_rows(dialog)
        self.assertEqual(self.sample_input(dialog).toPlainText(), "")
        c.undo(**c.guard())
        self.assertFalse(self.tabs(dialog).isTabEnabled(1))
        remaining_files = self.state()[-1]
        self.assertEqual(remaining_files, before[-1])

        dialog = self.saved_view()
        self.click(dialog, "Inspect")
        self.click(dialog, "Recalculate")
        self.tabs(dialog).setCurrentIndex(1)
        self.set_points(dialog, points)

        def switch(*args):
            result = check(*args)
            self.action(PLANAR_MENU_TITLE).trigger()
            return result

        with patch.object(c, "_probe_project_capsule_contour_snapshot", side_effect=switch):
            self.probe(dialog)
        self.no_rows(dialog)
        self.assertFalse(self.tabs(dialog).isTabEnabled(1))
        self.assertEqual(remaining_files, self.state()[-1])


if __name__ == "__main__":
    unittest.main()
