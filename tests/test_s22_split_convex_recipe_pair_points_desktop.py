"""Actual temporary split-convex pair uses its own two-frame point review in Qt."""

from math import dist
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QTableWidget

from engraving import cam, planar_playback, storage
from engraving.document import Drawing
import test_engraving_recipe_pair_desktop as base
import test_s18_r12_split_convex_pair_desktop as desktop
import test_s22_split_convex_recipe_pair_points as core

_POINT = "engravingRecipePairSplitConvexProbe"
_SPLIT = core._REGION
_TOOL = core._TOOL
_ADAPTER = "_probe_engraving_split_convex_recipe_pair_snapshot"


class SplitPairPointDesktopTests(unittest.TestCase):
    setUp = desktop.R12SplitConvexPairDesktopTests.setUp
    close_window = desktop.R12SplitConvexPairDesktopTests.close_window
    open = desktop.R12SplitConvexPairDesktopTests.open
    state = desktop.R12SplitConvexPairDesktopTests.state
    read_mcp = desktop.R12SplitConvexPairDesktopTests.read_mcp
    read_rows = desktop.R12SplitConvexPairDesktopTests.read_rows
    input = desktop.R12SplitConvexPairDesktopTests.input
    tool = desktop.R12SplitConvexPairDesktopTests.tool
    fixture = desktop.R12SplitConvexPairDesktopTests.fixture
    builder = desktop.R12SplitConvexPairDesktopTests.builder
    click = desktop.R12SplitConvexPairDesktopTests.click
    widget = desktop.R12SplitConvexPairDesktopTests.widget
    params = desktop.R12SplitConvexPairDesktopTests.params
    setup_pair = desktop.R12SplitConvexPairDesktopTests.setup_pair
    form = desktop.R12SplitConvexPairDesktopTests.form
    load_form = desktop.R12SplitConvexPairDesktopTests.load_form
    pane = desktop.R12SplitConvexPairDesktopTests.pane

    def point_widget(self, key, kind):
        found = self.dialog.findChild(kind, _POINT + key)
        self.assertIsNotNone(found, key)
        return found

    def start(self, far=False):
        raw, trace, rim = self.setup_pair(far=far)
        handoff = self.read_mcp(raw, tool="prepare_engraving_recipe_pair")["handoff"]
        whole = self.read_mcp(handoff, limit=1)
        ticket = whole["batch_hash"]
        witness = {}
        inputs = []
        for i, lane in enumerate(whole["operations"]):
            steps = self.read_mcp(handoff, batch_hash=ticket, operation_index=i, limit=100)["page"]["steps"]
            moves = [step for step in steps if step["motion"] == "cut"]
            if lane["kind"] == _SPLIT:
                cut = moves[0]
                samples = [core._interpolate(cut), [30., -20.]]
            else:
                plus = next(row for row in moves if row["sweep_deg"] > 0)
                minus = next(row for row in moves if row["sweep_deg"] < 0)
                samples = [core._arc_midpoint(plus), core._arc_midpoint(minus), core._interpolate(minus)]
                self.assertGreater(dist(samples[1], samples[2]), lane["tool"]["diameter_mm"]/2)
            inputs.append({key: lane[key] for key in core._LANE_KEYS} | {"points_work_xy_mm": samples})
            witness[lane["kind"]] = lane
        self.form(raw, trace, rim, far=far)
        self.load_form(handoff)
        self.samples_button = self.pane("SplitConvexSamples")
        self.assertTrue(self.samples_button.isHidden())
        self.w_Calculate.click()
        self.app.processEvents()
        self.assertEqual(self.w_Tabs.currentIndex(), 1, self.w_Status.text())
        self.assertTrue(self.samples_button.isVisible())
        self.assertFalse(self.w_EngInspect.isEnabled())
        self.samples_button.click()
        self.app.processEvents()
        self.points_tab = self.w_Tabs.currentIndex()
        self.assertEqual(self.w_Tabs.tabText(self.points_tab), "斜凸双道样点")
        for name, cls in (("Inspect", QPushButton), ("Review", QLabel), ("Status", QLabel),
                          ("Lane", QComboBox), ("Frame", QComboBox), ("Table", QTableWidget),
                          ("Input1", QPlainTextEdit), ("Input2", QPlainTextEdit), ("Detail", QPlainTextEdit),
                          ("Source1", QLabel), ("Source2", QLabel)):
            setattr(self, "p_" + name, self.point_widget(name, cls))
        self.assertIn(ticket, self.p_Review.text())
        self.assertEqual([self.p_Input1.toPlainText(), self.p_Input2.toPlainText()], ["", ""])
        self.assertFalse(self.p_Inspect.isEnabled())
        self.assertEqual(self.p_Lane.currentIndex(), -1)
        self.assertEqual(self.p_Frame.currentIndex(), -1)
        for i, field in enumerate((self.p_Source1, self.p_Source2)):
            frame = whole["operations"][i]["frame"]
            self.assertIn(frame["frame_id"], field.text())
            self.assertTrue(all(str(x) in field.text() for x in frame["origin_drawing_xy_mm"]))
        return handoff | {"batch_hash": ticket, "lanes": inputs}, witness

    def set_points(self, request):
        for field, lane in zip((self.p_Input1, self.p_Input2), request["lanes"], strict=True):
            field.setPlainText("\n".join(",".join(map(str, xy)) for xy in lane["points_work_xy_mm"]))

    def choose(self, lane, frame):
        self.p_Lane.setCurrentIndex(self.p_Lane.findData(lane))
        self.assertEqual(self.p_Frame.currentIndex(), -1)
        self.p_Frame.setCurrentIndex(self.p_Frame.findData(frame))
        return [self.p_Table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(self.p_Table.rowCount())]

    def assert_cleared(self, *, whole):
        self.assertEqual(self.p_Table.rowCount(), 0)
        self.assertEqual(self.p_Detail.toPlainText(), "")
        self.assertEqual(self.p_Lane.currentIndex(), -1)
        self.assertEqual(self.p_Frame.currentIndex(), -1)
        if whole:
            self.assertEqual(self.read_rows(), [])
            self.assertTrue(self.samples_button.isHidden())
            self.assertFalse(self.w_Tabs.isTabVisible(self.points_tab))
            self.assertEqual([self.p_Input1.toPlainText(), self.p_Input2.toPlainText()], ["", ""])

    def compare(self, *, far):
        request, witness = self.start(far=far)
        expected = self.read_mcp(request, tool=_TOOL)
        before, transform = self.state(), self.window.canvas.transform()
        self.set_points(request)
        with (patch.object(self.c, "_engraving_recipe_pair_snapshot",
                           side_effect=AssertionError("样点不重新生成两道")) as calculate,
              patch.object(self.c, _ADAPTER, wraps=getattr(self.c, _ADAPTER)) as inspect):
            scroll = self.pane("SplitConvexSamplesScroll", QScrollArea)
            self.dialog.resize(825, 460)
            self.app.processEvents()
            scroll.ensureWidgetVisible(self.p_Inspect)
            self.app.processEvents()
            self.assertTrue(scroll.viewport().rect().contains(self.p_Inspect.mapTo(
                scroll.viewport(), self.p_Inspect.rect().center())))
            QTest.mouseClick(self.p_Inspect, Qt.MouseButton.LeftButton)
            self.assertTrue(self.p_Lane.isEnabled(), self.p_Status.text())
            self.assertEqual(self.p_Lane.currentIndex(), -1)
            for i, report in enumerate(expected["lanes"]):
                rows = self.choose(i, len(report["frames"])-1)
                self.assertEqual(rows, report["frames"][-1]["samples"])
                self.p_Table.setCurrentCell(0, 0)
                detail = self.p_Detail.toPlainText()
                self.assertIn("首次接触", detail)
                self.assertIn("最后降低", detail)
                self.assertIn("工件 XYZ", detail)
                self.assertIn(report["frame"]["frame_id"], detail)
                if report["kind"] == _SPLIT:
                    self.assertIn("扫描行", detail)
                    self.assertIn("起点限制原边", detail)
                    self.assertIn("末点限制原边", detail)
                    first = report["frames"][-1]["samples"][0]["first_contact_action_index"]
                    cut = next(row for row in report["cut_actions"] if row["index"] == first)
                    for side in ("start_edges", "end_edges"):
                        self.assertTrue(all(edge["entity_id"] in detail for edge in cut["scan_witness"][side]))
                    self.assertIn(witness[_SPLIT]["frame"]["frame_id"], detail)
                else:
                    self.assertIn("有向扫角 +", detail)
                    self.p_Table.setCurrentCell(1, 0)
                    self.assertIn("有向扫角 -", self.p_Detail.toPlainText())
                    self.p_Table.setCurrentCell(2, 0)
                    self.assertIn("无可定位", self.p_Detail.toPlainText())
                self.p_Frame.setCurrentIndex(self.p_Frame.findData(0))
                self.assertEqual(self.p_Table.item(0, 0).data(Qt.ItemDataRole.UserRole), report["frames"][0]["samples"][0])
            calculate.assert_not_called()
            inspect.assert_called_once()
        self.assertEqual(self.state(), before)
        self.assertEqual(self.window.canvas.transform(), transform)

    def test_actual_menu_near_both_signed_arcs_and_scan_witness_match_registered_tool(self):
        self.compare(far=False)

    def test_actual_menu_mirrored_independent_frames_compact_result_matches_registered_tool(self):
        self.compare(far=True)

    def test_partial_input_late_reply_aba_and_tab_return_do_not_revive_points(self):
        request, _ = self.start()
        before = self.state()
        self.set_points(request)
        self.p_Inspect.click()
        self.choose(0, 1)
        one, two = self.p_Input1.toPlainText(), self.p_Input2.toPlainText()
        self.p_Input2.setPlainText("")
        self.assert_cleared(whole=False)
        self.assertFalse(self.p_Inspect.isEnabled())
        self.p_Input2.setPlainText("20000, 20000")
        with patch.object(planar_playback._PreparedProbe, "evaluate", side_effect=AssertionError("不得返回早道")):
            self.p_Inspect.click()
        self.assertIn("第 2 道", self.p_Status.text())
        self.assert_cleared(whole=False)
        self.assertTrue(self.w_Tabs.isTabEnabled(1))
        self.p_Input2.setPlainText(two)
        actual = getattr(self.c, _ADAPTER)

        def late(*args):
            result = actual(*args)
            self.p_Input1.setPlainText("19, 28")
            self.p_Input1.setPlainText(one)
            return result

        with patch.object(self.c, _ADAPTER, side_effect=late) as verify:
            self.p_Inspect.click()
            verify.assert_called_once()
        self.assert_cleared(whole=False)
        self.w_Tabs.setCurrentIndex(1)
        self.samples_button.click()
        self.assertEqual([self.p_Input1.toPlainText(), self.p_Input2.toPlainText()], ["", ""])
        self.set_points(request)
        self.p_Inspect.click()
        self.choose(0, 1)
        initial = self.c.document.selection
        self.c.select_entities([])
        self.c.select_entities(list(initial))
        self.app.processEvents()
        self.assert_cleared(whole=True)
        self.assertEqual(before[:3], self.state()[:3])
        self.assertEqual(before[4:], self.state()[4:])

    def test_late_corrupted_scan_row_retires_both_sample_and_original_trial(self):
        request, _ = self.start()
        before = self.state()
        self.set_points(request)
        self.p_Inspect.click()
        self.choose(0, 1)
        original = getattr(self.c, _ADAPTER)

        def late_damage(frozen, *args):
            result = original(frozen, *args)
            frozen[1]["operations"][1]["scan_rows"][-1]["end_edge_indices"] = [-1]
            return result

        with patch.object(self.c, _ADAPTER, side_effect=late_damage):
            self.p_Inspect.click()
        self.assert_cleared(whole=True)
        self.assertEqual(self.w_Tabs.currentIndex(), 0)
        self.assertIn("原两道试算已清除", self.w_Status.text())
        self.assertFalse(self.w_Calculate.isEnabled())
        self.assertEqual(before, self.state())

    def test_rehashed_late_missing_other_lane_frame_does_not_show_any_points(self):
        request, _ = self.start()
        before = self.state()
        self.set_points(request)
        original = getattr(self.c, _ADAPTER)

        def incomplete(*args):
            result = original(*args)
            result["lanes"][1]["frames"].pop()
            result["lanes"][1]["frame_count"] -= 1
            result.pop("probe_hash")
            result["probe_hash"] = cam.canonical_digest(result)
            return result

        with patch.object(self.c, _ADAPTER, side_effect=incomplete):
            self.p_Inspect.click()
        self.assert_cleared(whole=True)
        self.assertIn("缺少实际切深层", self.w_Status.text())
        self.assertEqual(self.state(), before)

    def test_late_hide_during_probe_and_restore_cannot_repopulate_either_lane(self):
        request, _ = self.start()
        before = self.state()
        self.set_points(request)
        actual = getattr(self.c, _ADAPTER)

        def hide_restore(*args):
            result = actual(*args)
            self.dialog.hide()
            self.app.processEvents()
            self.dialog.show()
            self.app.processEvents()
            return result

        with patch.object(self.c, _ADAPTER, side_effect=hide_restore) as run:
            self.p_Inspect.click()
            run.assert_called_once()
        self.assert_cleared(whole=True)
        self.assertEqual(self.state(), before)

    def test_opening_another_synthetic_project_retires_the_full_trial(self):
        request, _ = self.start()
        # Two explicit fixture files. The point review itself must make no
        # filesystem or model mutation, even during a real replacement.
        home = self.workspace / "当前图纸.cad.json"
        other = self.workspace / "另一图纸.cad.json"
        self.c.save_project_as(home, **self.c.guard())
        storage.save_project(Drawing(), other)
        before = self.state()[-1]
        self.set_points(request)
        actual = getattr(self.c, _ADAPTER)
        old_id = self.c.document.id

        def late_open(*args):
            result = actual(*args)
            self.c.open_project(other, **self.c.guard())
            self.app.processEvents()
            return result

        with patch.object(self.c, _ADAPTER, side_effect=late_open) as run:
            self.p_Inspect.click()
            run.assert_called_once()
        self.assertNotEqual(self.c.document.id, old_id)
        self.assert_cleared(whole=True)
        self.assertEqual(self.state()[-1], before)

    def test_existing_single_rectangle_pair_does_not_admit_temporary_point_scope(self):
        request = base.EngravingRecipePairDesktopTests.fixture(self)
        self.open()
        self.input(request)
        self.w_Inspect.click()
        self.w_Calculate.click()
        self.assertTrue(self.read_rows())
        self.assertTrue(self.w_EngInspect.isEnabled())
        self.assertTrue(self.pane("SplitConvexSamples").isHidden())
        index = next(i for i in range(self.w_Tabs.count()) if self.w_Tabs.tabText(i) == "斜凸双道样点")
        self.assertFalse(self.w_Tabs.isTabVisible(index))


if __name__ == "__main__":
    unittest.main()
