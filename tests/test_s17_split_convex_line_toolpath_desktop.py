"""Actual S17 menu, explicitly ordered original lines and the proven S14 curve view."""

from math import atan2, degrees, hypot
import unittest
from unittest.mock import patch

from menu_test_support import entries
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QMenu, QScrollArea

from engraving.capsule_contour_panel import CONVEX_LINE_DIALOG_TITLE, CONVEX_LINE_MENU_TITLE
from engraving.capsule_contour_panel import RECTANGLE_DIALOG_TITLE, RECTANGLE_MENU_TITLE
from engraving.mcp_bridge import make_server
import test_engraving_region_review_desktop as desktop
import test_s17_split_capsule_toolpath_desktop as capsule
import test_s17_split_convex_line_toolpath as core

_PREFIX = "convexLineContour"


class SplitConvexLineDesktopTests(unittest.TestCase):
    setUpClass = classmethod(desktop.EngravingRegionReviewDesktopTests.setUpClass.__func__)
    action = desktop.EngravingRegionReviewDesktopTests.action
    tool = capsule.SplitCapsuleDesktopTests.tool
    fixture = core.SplitConvexLineToolpathTests.fixture
    native = core.SplitConvexLineToolpathTests.native
    request = core.SplitConvexLineToolpathTests.request
    state = core.SplitConvexLineToolpathTests.state
    combo = capsule.SplitCapsuleDesktopTests.combo
    button = capsule.SplitCapsuleDesktopTests.button
    line = capsule.SplitCapsuleDesktopTests.line
    text = capsule.SplitCapsuleDesktopTests.text
    rows = capsule.SplitCapsuleDesktopTests.rows
    blank = capsule.SplitCapsuleDesktopTests.blank

    def setUp(self):
        desktop.EngravingRegionReviewDesktopTests.setUp(self)
        self.workspace = self.folder
        self.server = make_server(self.workspace)

    @staticmethod
    def widget(dialog, cls, key):
        return dialog.findChild(cls, _PREFIX + key)

    def open(self):
        action = self.action(CONVEX_LINE_MENU_TITLE)
        self.assertTrue(any(path[0].text() == "刀具路径" and path[-1] is action
                            for path in entries(self.window.menuBar())))
        action.trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual((dialog.windowTitle(), dialog.objectName()), (CONVEX_LINE_DIALOG_TITLE, _PREFIX + "Dialog"))
        return dialog

    def count(self, dialog, n):
        count = self.combo(dialog, "EdgeCount")
        count.setCurrentIndex(count.findData(n))

    def fill(self, dialog, request):
        self.count(dialog, len(request["edges"]))
        capsule.SplitCapsuleDesktopTests.fill(self, dialog, request)

    def show_layer(self, dialog, level, stride):
        layer = self.combo(dialog, "Layer")
        layer.setCurrentIndex(layer.findData(level))
        self.assertEqual(self.rows(dialog).rowCount(), stride)

    def page_check(self, dialog, page):
        lookup = {row["action_index"]: row for row in page["cut_sources"]}
        table = self.rows(dialog)
        paths = self.window.canvas._preview
        cuts = [row for row in page["steps"] if row["motion"] == "cut"]
        self.assertEqual(len(paths), len(cuts))
        self.assertEqual(table.rowCount(), len(page["steps"]))
        ox, oy = page["frame"]["origin_drawing_xy_mm"]
        for i, step in enumerate(page["steps"]):
            self.assertEqual(table.item(i, 0).text(), str(step["index"]))
            if step["motion"] != "cut":
                self.assertIn("非切段", table.item(i, 2).text())
                self.assertIn("垂直", table.item(i, 1).text())
                continue
            evidence = lookup[step["index"]]
            for key, reverse in zip(evidence["entity_ids"], evidence["reversals"], strict=True):
                self.assertIn(key, table.item(i, 2).text())
                self.assertIn("反向" if reverse else "原向", table.item(i, 2).text())
            path = paths[i-1]
            a, b = step["start_mm"], step["end_mm"]
            first, last = path.elementAt(0), path.currentPosition()
            if step["type"] == "arc":
                self.assertEqual(len(evidence["entity_ids"]), 2)
                self.assertGreater(path.elementCount(), 2)  # The real Qt curve, not a chord.
                self.assertIn(f"{step['sweep_deg']:+g}°", table.item(i, 1).text())
                self.assertNotIn("真半圆", table.item(i, 1).text())
                if step["sweep_deg"] < 0:  # The canvas represents the same locus CCW.
                    a, b = b, a
                cx, cy, _ = step["center_mm"]
                cx, cy = cx+ox, -(cy+oy)
                for fraction in (.125, .25, .5, .75, .875):
                    probe = path.pointAtPercent(fraction)
                    # Qt paints circular loci with cubics, independently check
                    # the centre, radial span and signed sector of that locus.
                    self.assertAlmostEqual(hypot(probe.x()-cx, probe.y()-cy), step["radius_mm"], delta=.0015)
                    angle = degrees(atan2(cy-probe.y(), probe.x()-cx))
                    progress = ((angle-step["start_angle_deg"]) *
                                (1 if step["sweep_deg"] > 0 else -1)) % 360
                    self.assertLess(progress, abs(step["sweep_deg"])+.2)
                slack = .002  # raster painter's angular-to-cubic mapping, not model tolerance
            else:
                self.assertEqual(len(evidence["entity_ids"]), 1)
                self.assertEqual(path.elementCount(), 2)
                slack = 1e-8
            for x, y, xyz in ((first.x, first.y, a), (last.x(), last.y(), b)):
                self.assertAlmostEqual(x, xyz[0]+ox, delta=slack)
                self.assertAlmostEqual(y, -(xyz[1]+oy), delta=slack)
        locate = next((i for i, step in reversed(list(enumerate(page["steps"]))) if step["type"] == "arc"), 1)
        table.scrollToItem(table.item(locate, 2))
        self.app.processEvents()
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton,
                         pos=table.visualItemRect(table.item(locate, 2)).center())
        selected = page["steps"][locate]
        text = self.text(dialog, "Detail")
        for value in (str(tuple(selected["start_mm"])), str(tuple(selected["end_mm"])),
                      *lookup[selected["index"]]["entity_ids"]):
            self.assertIn(value, text)
        if selected["type"] == "arc":
            self.assertIn(str(tuple(selected["center_mm"])), text)
            self.assertIn(f"{selected['sweep_deg']:+g}°", text)
            self.assertIn("真圆弧", text)
            self.assertEqual(lookup[selected["index"]]["edge_indices"], [len(page["source_edges"])-1, 0])

    def scenario(self, points, origin, mirror, side):
        original, _ = self.fixture(points, origin, mirror=mirror)
        n = len(original)
        edges = original[1:] + original[:1]
        intention = "profile" if side == "outside" else "through_cut"
        other = self.c.create_arc([1., 0.], [1., 1.], [0., 1.], **self.c.guard())["entity_id"]
        self.c.select_entities([edge["entity_id"] for edge in reversed(original)])
        args = self.request(edges, origin, side, intention)
        self.window.canvas.fit_all()
        canvas = self.window.canvas
        transform, scene = canvas.transform(), tuple(canvas.scene().items())
        before = self.state()
        dialog = self.open()
        self.blank(dialog)
        self.assertIsNone(self.combo(dialog, "EdgeCount").currentData())
        self.assertFalse(self.combo(dialog, "Edge1").isVisible())
        self.assertIsNone(self.button(dialog, "Save"))
        self.assertFalse(self.button(dialog, "PlanPrepare").isEnabled())
        self.assertFalse(self.button(dialog, "PlanConfirm").isVisible())
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.count(dialog, n)
        for i in range(1, n+1):
            picker = self.combo(dialog, f"Edge{i}")
            self.assertEqual((picker.currentIndex(), picker.currentText(), picker.findData(other)), (-1, "", -1))
            self.assertIsNone(self.combo(dialog, f"Reverse{i}").currentData())
        self.fill(dialog, args)
        stride = n*(2 if side == "outside" else 1) + 2
        first = self.tool(core._TOOL, args | {"limit": stride})
        last = self.tool(core._TOOL, args | {"offset": stride*2, "limit": stride, "model_hash": first["model_hash"]})
        with (patch.object(self.c, "_convex_line_contour_toolpath_snapshot",
                           wraps=self.c._convex_line_contour_toolpath_snapshot) as freeze,
              patch.object(self.c, "_rectangle_contour_toolpath_snapshot", side_effect=AssertionError("wrong shape")),
              patch.object(self.c, "_confirm_project_capsule_contour_plan", side_effect=AssertionError("wrong archive")),
              patch.object(self.c, "_confirm_project_convex_line_contour_plan", side_effect=AssertionError("never auto-save"))):
            QTest.keyClick(self.line(dialog, "OriginX"), Qt.Key.Key_Return)
            freeze.assert_not_called()
            QTest.mouseClick(self.button(dialog, "Prepare"), Qt.MouseButton.LeftButton)
            freeze.assert_called_once_with(**args)
            self.assertEqual(self.combo(dialog, "Layer").count(), 4)
            self.assertIsNone(self.combo(dialog, "Layer").currentData())
            self.assertFalse(canvas._preview)
            summary = self.text(dialog, "Summary")
            self.assertIn(first["model_hash"], summary)
            self.assertIn(f"每层 {stride} 动作", summary)
            self.assertIn("真圆弧" if side == "outside" else "交点相接", summary)
            self.show_layer(dialog, 0, stride)
            self.page_check(dialog, first)
            self.show_layer(dialog, 2, stride)
            self.page_check(dialog, last)
            freeze.assert_called_once()
        self.assertEqual(canvas.transform(), transform)
        self.assertEqual(tuple(canvas.scene().items()), scene)
        self.assertFalse(canvas._cam_paths)
        self.assertEqual(self.state(), before)
        dialog.close()
        self.blank(dialog)
        self.assertEqual(self.state(), before)

    def test_actual_menu_near_three_edges_outside_true_nonquarters_registered_mcp(self):
        self.scenario(core._TRIANGLE, (0., 0.), False, "outside")

    def test_actual_menu_far_five_edges_mirrored_outside_and_real_source_order(self):
        self.scenario(core._PENTAGON, (498_632.125, -594_592.375), True, "outside")

    def test_actual_menu_far_five_edges_mirrored_inside_and_declared_bottom(self):
        self.scenario(core._PENTAGON, (517_983.5, -668_003.125), True, "inside")

    def test_bad_geometry_late_page_or_aba_and_old_four_line_route_never_reuses_results(self):
        edges, _ = self.fixture(core._TRIANGLE)
        request = self.request(edges)
        before = self.state()
        dialog = self.open()
        self.fill(dialog, request)
        go = self.button(dialog, "Prepare")
        go.click()
        self.show_layer(dialog, 0, 8)
        right = self.line(dialog, "Right")
        right.setText("21.75")  # The rails fit but not a true arc's interior axis extremum.
        go.click()
        self.blank(dialog)
        self.assertIn("OUT_OF_BOUNDS", self.text(dialog, "Status"))
        right.setText("64")
        comp = self.combo(dialog, "Compensation")
        comp.setCurrentIndex(comp.findData("inside"))
        diameter = self.line(dialog, "Diameter")
        diameter.setText("16")
        go.click()
        self.blank(dialog)
        self.assertIn("OFFSET_COLLAPSE", self.text(dialog, "Status"))
        diameter.setText("3.75")
        go.click()
        self.show_layer(dialog, 1, 5)

        make = self.c._convex_line_contour_toolpath_snapshot
        second = self.combo(dialog, "Edge2")
        old = second.currentIndex()

        def late(**request):
            result = make(**request)
            second.setCurrentIndex(second.findData(edges[0]["entity_id"]))
            second.setCurrentIndex(old)
            return result

        with patch.object(self.c, "_convex_line_contour_toolpath_snapshot", side_effect=late):
            go.click()
        self.blank(dialog)
        go.click()
        self.show_layer(dialog, 0, 5)
        page = self.c._page_convex_line_contour_toolpath

        def wrong_page(*args):
            actual = page(*args)
            actual["cut_sources"][-1]["entity_ids"] = [edges[0]["entity_id"]]
            return actual

        with patch.object(self.c, "_page_convex_line_contour_toolpath", side_effect=wrong_page):
            self.combo(dialog, "Layer").setCurrentIndex(2)
        self.blank(dialog)
        self.assertIn("PREVIEW_MISMATCH", self.text(dialog, "Status"))
        go.click()

        def after_reorder(*args):
            actual = page(*args)
            second.setCurrentIndex(second.findData(edges[0]["entity_id"]))
            second.setCurrentIndex(old)
            return actual

        with patch.object(self.c, "_page_convex_line_contour_toolpath", side_effect=after_reorder):
            self.combo(dialog, "Layer").setCurrentIndex(1)
        self.blank(dialog)
        go.click()
        self.show_layer(dialog, 2, 5)
        self.c.select_entities([edges[0]["entity_id"]])
        self.c.select_entities([])
        self.blank(dialog)
        self.assertFalse(go.isEnabled())
        self.assertEqual(self.c.document.selection, before[2])
        self.assertEqual(self.state()[-1], before[-1])

        self.action(RECTANGLE_MENU_TITLE).trigger()
        rectangular = self.window._operation_form
        self.assertEqual(rectangular.windowTitle(), RECTANGLE_DIALOG_TITLE)
        self.assertIsNone(rectangular.findChild(QComboBox, "rectangleContourEdgeCount"))
        self.assertIsNotNone(rectangular.findChild(QComboBox, "rectangleContourEdge4"))
        self.assertIsNone(rectangular.findChild(QComboBox, "rectangleContourEdge5"))
        self.assertFalse(self.window.canvas._preview)

    def test_small_window_scroll_reaches_sixteenth_source_and_clears_trimmed_rows(self):
        outer = tuple((2.*i, i*i/4.) for i in range(-7, 8)) + ((0., 51.),)
        edges = self.native(outer)
        request = self.request(edges, tool_diameter_mm=1.25, depth_mm=.625)
        before = self.state()
        dialog = self.open()
        dialog.resize(820, 460)
        self.fill(dialog, request)
        self.app.processEvents()
        scroll = self.widget(dialog, QScrollArea, "SetupScroll")
        edge = self.combo(dialog, "Edge16")
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        scroll.ensureWidgetVisible(edge)
        self.app.processEvents()
        self.assertTrue(scroll.viewport().rect().contains(edge.mapTo(scroll.viewport(), edge.rect().center())))
        deepest = self.line(dialog, "SafeZ")
        scroll.ensureWidgetVisible(deepest)
        self.app.processEvents()
        self.assertTrue(scroll.viewport().rect().contains(deepest.mapTo(scroll.viewport(), deepest.rect().center())))
        self.assertTrue(self.button(dialog, "Prepare").isVisible())
        self.button(dialog, "Prepare").click()
        self.show_layer(dialog, 0, 34)
        self.assertEqual(len(self.window.canvas._preview), 32)
        self.assertIn("第 16 件", self.rows(dialog).item(32, 2).text())
        self.count(dialog, 3)
        self.blank(dialog)
        self.assertFalse(edge.isVisible())
        self.count(dialog, 16)
        self.blank(dialog)
        self.assertEqual(edge.currentText(), "")
        self.assertIsNone(self.combo(dialog, "Reverse16").currentData())
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.assertEqual(self.state(), before)


if __name__ == "__main__":
    unittest.main()
