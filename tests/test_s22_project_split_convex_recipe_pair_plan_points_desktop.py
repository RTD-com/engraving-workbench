"""Real saved v19 menu: explicit separate point inputs, current replay and original cut evidence."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QScrollArea, QTabWidget

from engraving import cam, split_convex_recipe_pair_probe
import test_s21_project_split_convex_recipe_pair_plan_desktop as desktop
import test_s22_project_split_convex_recipe_pair_plan_points as core
import test_s22_split_convex_recipe_pair_points as point_geometry

_PREFIX = "engravingRecipePairSplitConvexPlanProbe"
_ADAPTER = "_probe_project_split_convex_recipe_pair_snapshot"


class SavedV19PointDesktopTests(unittest.TestCase):
    _base = desktop.ProjectSplitConvexPairDesktopTests
    setUp, close_window, state, tool, read_mcp = _base.setUp, _base.close_window, _base.state, _base.tool, _base.read_mcp
    fixture, builder, click, widget, params, setup_pair, form, load_form, pane = (
        _base.fixture, _base.builder, _base.click, _base.widget, _base.params,
        _base.setup_pair, _base.form, _base.load_form, _base.pane,
    )
    identity, open, tab, action, rows, entry, declared, stage, stored = (
        _base.identity, _base.open, _base.tab, _base.action, _base.rows, _base.entry, _base.declared, _base.stage, _base.stored,
    )

    def open_saved(self, *, far=False):
        record, _, _, _ = self.stored(far=far)
        previous = self.c.document.id
        self.dialog.reject()
        path = self.workspace / "斜凸两道样点复核.cad.json"
        with patch("engraving.desktop.QFileDialog.getSaveFileName", return_value=(str(path), "")):
            self.action("另存为")
        self.assertEqual(json.loads(path.read_bytes())["schema_version"], 19)
        with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            self.action("打开工程")
        self.assertNotEqual(self.c.document.id, previous)
        self.open()
        self.tab()
        self.p_Inspect.click()
        self.result_tabs = self.pane("SplitConvexPlanResultTabs", QTabWidget)
        self.scroll = self.dialog.findChild(QScrollArea, _PREFIX + "Scroll")
        self.assertIs(self.result_tabs.widget(1), self.scroll)
        self.probe = self.scroll.widget()
        self.assertEqual(self.probe.objectName(), _PREFIX + "Panel")
        self.assertFalse(self.probe.isVisible())
        self.assertFalse(self.probe.inspect.isEnabled())
        bound = self.identity(record)
        with patch.object(self.c, core._SNAPSHOT, wraps=getattr(self.c, core._SNAPSHOT)) as solve:
            self.p_Recalculate.click()
            solve.assert_called_once_with(record["id"], record["name"], record["record_hash"], **self.c.guard())
        self.assertTrue(self.rows())
        self.assertEqual(self.result_tabs.currentIndex(), 0)
        self.result_tabs.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(self.result_tabs.tabText(1), "两道样点")
        self.assertTrue(self.probe.isVisible())
        self.assertFalse(self.pane("SplitConvexPlanEngInspect", QPushButton).isEnabled())
        self.assertIn(record["id"], self.probe.review.text())
        self.assertIn(record["name"], self.probe.review.text())
        self.assertEqual([field.toPlainText() for field in self.probe.inputs], ["", ""])
        self.assertFalse(self.probe.inspect.isEnabled())
        frozen = self.probe._frozen
        self.assertIsNotNone(frozen)
        summary = frozen[1]
        lanes = []
        for i, (op, report) in enumerate(zip(frozen[0][0], summary["operations"], strict=True)):
            self.assertIn(report["frame"]["frame_id"], self.probe.sources[i].text())
            self.assertTrue(all(str(x) in self.probe.sources[i].text() for x in report["frame"]["origin_drawing_xy_mm"]))
            cuts = [step.as_dict() for step in op.steps if step.motion == "cut" and step.path_ref[0] == 0]
            if report["kind"] == core._EDGE_SCOPE:
                points = [point_geometry._interpolate(cuts[0]), [30., -20.]]
            else:
                plus = next(cut for cut in cuts if cut["sweep_deg"] > 0)
                minus = next(cut for cut in cuts if cut["sweep_deg"] < 0)
                points = [point_geometry._arc_midpoint(plus), point_geometry._arc_midpoint(minus),
                          point_geometry._interpolate(minus)]
            lanes.append({key: report[key] for key in point_geometry._LANE_KEYS} | {"points_work_xy_mm": points})
        self.assertIn(summary["review_hash"], self.probe.review.text())
        self.assertNotEqual(lanes[0]["frame"], lanes[1]["frame"])
        self.assertNotEqual(lanes[0]["points_work_xy_mm"], lanes[1]["points_work_xy_mm"])
        return bound | {"review_hash": summary["review_hash"], "lanes": lanes}, frozen

    def fill(self, request):
        for field, lane in zip(self.probe.inputs, request["lanes"], strict=True):
            field.setPlainText("\n".join(",".join(map(str, xy)) for xy in lane["points_work_xy_mm"]))

    def choose(self, lane, frame):
        ui = self.probe
        ui.lane.setCurrentIndex(ui.lane.findData(lane))
        self.assertEqual(ui.frame.currentIndex(), -1)
        ui.frame.setCurrentIndex(ui.frame.findData(frame))
        return [ui.table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(ui.table.rowCount())]

    def empty(self, *, whole=False):
        self.assertEqual(self.probe.table.rowCount(), 0)
        self.assertEqual(self.probe.detail.toPlainText(), "")
        self.assertEqual(self.probe.lane.currentIndex(), -1)
        self.assertEqual(self.probe.frame.currentIndex(), -1)
        self.assertFalse(self.probe.lane.isEnabled())
        if whole:
            self.assertEqual(self.rows(), [])
            self.assertIsNone(self.probe._frozen)
            self.assertFalse(self.probe.isVisible())
            self.assertEqual([field.toPlainText() for field in self.probe.inputs], ["", ""])

    def compare(self, *, far):
        request, frozen = self.open_saved(far=far)
        expected = self.read_mcp(request, tool=core._TOOL)
        self.assertEqual(expected["scope"], split_convex_recipe_pair_probe.SAVED_SCOPE)
        self.assertEqual(expected["source_review_hash"], request["review_hash"])
        self.assertFalse(expected["can_write_eng"])
        before, transform = self.state(), self.window.canvas.transform()
        self.dialog.resize(825, 480)
        self.app.processEvents()
        self.fill(request)
        self.scroll.ensureWidgetVisible(self.probe.inspect, 8, 8)
        self.app.processEvents()
        self.assertTrue(self.scroll.viewport().rect().contains(
            self.probe.inspect.mapTo(self.scroll.viewport(), self.probe.inspect.rect().center())))
        # The unchanged older v15 pane still contributes to the shared
        # window minimum. Verify the new shorter-than-content tab scrolls.
        self.assertLessEqual(self.dialog.height(), 650)
        self.assertGreater(self.scroll.verticalScrollBar().maximum(), 0)
        with (patch.object(self.c, core._SNAPSHOT, side_effect=AssertionError("duplicate archive replay")),
              patch.object(self.c, "_engraving_recipe_pair_snapshot", side_effect=AssertionError("duplicate lane solve")),
              patch.object(self.c, _ADAPTER, wraps=getattr(self.c, _ADAPTER)) as read):
            QTest.mouseClick(self.probe.inspect, Qt.MouseButton.LeftButton)
            self.assertTrue(self.probe.lane.isEnabled(), self.probe.status.text())
            self.assertEqual(self.probe.lane.currentIndex(), -1)
            self.assertEqual(self.probe.table.rowCount(), 0)
            self.assertEqual(self.probe._result, expected)
            self.assertIs(read.call_args.args[0], frozen)
            self.assertEqual(read.call_args.kwargs, {key: value for key, value in request.items() if key != "lanes"})
            for i, lane in enumerate(expected["lanes"]):
                samples = self.choose(i, len(lane["frames"])-1)
                self.assertEqual(samples, lane["frames"][-1]["samples"])
                self.probe.table.setCurrentCell(0, 0)
                self.assertIn(lane["frame"]["frame_id"], self.probe.detail.toPlainText())
                self.assertIn("工件 XYZ", self.probe.detail.toPlainText())
                first = samples[0]["first_contact_action_index"]
                self.assertIsNotNone(first)
                if lane["kind"] == core._EDGE_SCOPE:
                    actual = next(move for move in lane["cut_actions"] if move["index"] == first)
                    self.assertIn("扫描行", self.probe.detail.toPlainText())
                    self.assertIn("起点限制原边", self.probe.detail.toPlainText())
                    self.assertIn("末点限制原边", self.probe.detail.toPlainText())
                    for end in ("start_edges", "end_edges"):
                        for edge in actual["scan_witness"][end]:
                            self.assertIn(edge["entity_id"], self.probe.detail.toPlainText())
                else:
                    self.assertIn("有向扫角 +", self.probe.detail.toPlainText())
                    self.probe.table.setCurrentCell(1, 0)
                    self.assertIn("有向扫角 -", self.probe.detail.toPlainText())
                    self.probe.table.setCurrentCell(2, 0)
                    self.assertIn("无可定位", self.probe.detail.toPlainText())
                self.probe.frame.setCurrentIndex(0)
                self.assertEqual(self.probe.table.item(0, 0).data(Qt.ItemDataRole.UserRole), lane["frames"][0]["samples"][0])
            read.assert_called_once()
        self.assertEqual(self.state(), before)
        self.assertEqual(self.window.canvas.transform(), transform)

    def test_near_current_saved_plan_menu_and_registered_sample_evidence(self):
        self.compare(far=False)

    def test_mirrored_far_another_lane_order_compact_current_saved_plan(self):
        self.compare(far=True)

    def test_late_second_lane_wrong_scope_and_old_action_page_retire_the_whole_saved_review(self):
        request, frozen = self.open_saved()
        before = self.state()
        adapter = getattr(self.c, _ADAPTER)

        def recover():
            self.p_Inspect.click()
            self.p_Recalculate.click()
            self.result_tabs.setCurrentIndex(1)

        def tampered(kind, *args, **kwargs):
            result = deepcopy(adapter(*args, **kwargs))
            if kind == "scope":
                result["scope"] = split_convex_recipe_pair_probe.SCOPE
            else:
                result["lanes"][1]["frames"].pop()
                result["lanes"][1]["frame_count"] -= 1
            result["probe_hash"] = cam.canonical_digest({key: value for key, value in result.items() if key != "probe_hash"})
            return result

        for variant in ("scope", "last-frame"):
            with self.subTest(variant=variant):
                self.fill(request)
                with patch.object(self.c, _ADAPTER, side_effect=lambda *a, **k: tampered(variant, *a, **k)):
                    self.probe.inspect.click()
                self.empty(whole=True)
                self.assertIn("PREVIEW_MISMATCH", self.p_Status.text())
                self.assertEqual(self.state(), before)
                recover()

        def late_edge(*args, **kwargs):
            result = adapter(*args, **kwargs)
            summary = args[0][1]
            inner = next(r for r in summary["operations"] if r["kind"] == core._EDGE_SCOPE)
            inner["source_edges"][-1]["reverse"] = not inner["source_edges"][-1]["reverse"]
            return result

        self.fill(request)
        with patch.object(self.c, _ADAPTER, side_effect=late_edge):
            self.probe.inspect.click()
        self.empty(whole=True)
        self.assertIn("PREVIEW_MISMATCH", self.p_Status.text())
        self.assertIsNotNone(frozen)
        recover()
        self.fill(request)
        self.probe.inspect.click()
        self.assertTrue(self.probe.lane.isEnabled(), self.probe.status.text())
        self.result_tabs.setCurrentIndex(0)
        self.empty()
        read = self.c._page_project_split_convex_recipe_pair_plan

        def old_page(*args, **kwargs):
            page = read(*args, **kwargs)
            return page | {"review_hash": page["current_batch_hash"]}

        with patch.object(self.c, "_page_project_split_convex_recipe_pair_plan", side_effect=old_page):
            self.p_Operation.setCurrentIndex(1)
        self.empty(whole=True)
        self.assertIn("PREVIEW_MISMATCH", self.p_Status.text())
        self.assertEqual(self.state(), before)

    def test_late_input_tab_hide_and_selection_aba_never_reuse_old_probe(self):
        request, _ = self.open_saved()
        before = self.state()
        real = getattr(self.c, _ADAPTER)
        self.probe.inputs[0].setPlainText("4, 1")
        self.assertFalse(self.probe.inspect.isEnabled())
        for retire in (lambda: (self.probe.inputs[1].setPlainText("0, 0"), self.fill(request)),
                       lambda: (self.result_tabs.setCurrentIndex(0), self.result_tabs.setCurrentIndex(1))):
            self.fill(request)

            def late(*args, **kwargs):
                result = real(*args, **kwargs)
                retire()
                self.probe.inspect.clicked.emit()
                return result

            with patch.object(self.c, _ADAPTER, side_effect=late) as called:
                self.probe.inspect.click()
                called.assert_called_once()
            self.empty()
            self.assertEqual(self.state(), before)

        def hidden(*args, **kwargs):
            original = real(*args, **kwargs)
            self.dialog.hide()
            self.dialog.open()
            return original

        self.fill(request)
        with patch.object(self.c, _ADAPTER, side_effect=hidden):
            self.probe.inspect.click()
        self.empty(whole=True)
        self.app.processEvents()
        self.tab()
        self.p_Inspect.click()
        self.p_Recalculate.click()
        self.assertTrue(self.rows(), self.p_Status.text())
        self.result_tabs.setCurrentIndex(1)
        self.fill(request)
        self.probe.inspect.click()
        self.assertTrue(self.probe.lane.isEnabled(), self.probe.status.text())
        source = request["lanes"][0]["entity_ids"][0]
        self.c.select_entities([source])
        self.c.select_entities([])
        self.empty(whole=True)
        self.probe.inspect.clicked.emit()
        self.empty(whole=True)
        self.assertEqual(before[:3], self.state()[:3])
        self.assertEqual(before[-1], self.state()[-1])
