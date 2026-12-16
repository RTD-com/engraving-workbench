"""Actual desktop review of original oblique LINEs plus one explicitly chosen CIRCLE."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QScrollArea

from engraving.capsule_contour_panel import (
    CONVEX_LINE_REGION_MENU_TITLE, CONVEX_LINE_ROUND_ISLAND_REGION_DIALOG_TITLE,
    CONVEX_LINE_ROUND_ISLAND_REGION_MENU_TITLE, _RegionReview,
)
import test_s18_split_convex_line_region_desktop as desktop
import test_s18_split_convex_line_round_island as core

_PREFIX = "convexLineRoundIslandRegion"


class SplitConvexRoundIslandDesktopTests(unittest.TestCase):
    helpers = desktop.SplitConvexRegionDesktopTests
    setUpClass = classmethod(helpers.setUpClass.__func__)
    setUp = helpers.setUp
    action, tool, state, native = helpers.action, helpers.tool, helpers.state, helpers.native
    combo, button, line, text, rows = helpers.combo, helpers.button, helpers.line, helpers.text, helpers.rows
    click, pick_layer = helpers.click, helpers.pick_layer
    request = core.SplitConvexLineRoundIslandTests.request
    import_original = core.SplitConvexLineRoundIslandTests.import_original

    @staticmethod
    def widget(dialog, cls, key):
        return dialog.findChild(cls, _PREFIX + key)

    def open(self):
        self.action(CONVEX_LINE_ROUND_ISLAND_REGION_MENU_TITLE).trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual((dialog.objectName(), dialog.windowTitle()),
                         (_PREFIX + "Dialog", CONVEX_LINE_ROUND_ISLAND_REGION_DIALOG_TITLE))
        self.assertIsNone(self.button(dialog, "PlanPrepare"))
        self.assertIsNone(self.combo(dialog, "Compensation"))
        self.assertIsNone(self.combo(dialog, "EdgeCount").currentData())
        self.assertEqual(self.combo(dialog, "Island").currentText(), "")
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        for key in ("Diameter", "OriginX", "OriginY", "Stepover", "Depth", "Stepdown", "SafeZ"):
            self.assertEqual(self.line(dialog, key).text(), "")
        self.blank(dialog)
        return dialog

    def blank(self, dialog):
        self.helpers.blank(self, dialog)
        self.assertFalse(self.window.canvas._preview_references)

    def fill(self, dialog, args, *, choose=True):
        self.helpers.fill(self, dialog, args)
        if choose:
            self.choose(dialog, args["island_id"])

    def choose(self, dialog, entity_id):
        field = self.combo(dialog, "Island")
        index = field.findData(entity_id)
        if index >= 0:
            field.setCurrentIndex(index)
        else:
            field.setEditText(entity_id)

    def test_actual_near_r12_circle_and_both_limits_in_frozen_registered_pages(self):
        self.review_case(far=False)

    def test_actual_far_mirrored_r12_circle_and_both_limits_in_frozen_registered_pages(self):
        self.review_case(far=True)

    def review_case(self, *, far):
        edges, _, island, ignored, center, origin, _ = self.import_original(far=far)
        args = self.request(edges, island, origin)
        before, scene = self.state(), dict(self.window.canvas.items_by_id)
        dialog = self.open()
        self.fill(dialog, args, choose=False)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        circle_field = self.combo(dialog, "Island")
        self.assertEqual(circle_field.currentText(), "")
        self.assertGreaterEqual(circle_field.findData(ignored), 0)
        self.assertTrue(all(circle_field.findData(e["entity_id"]) < 0 for e in edges))
        self.assertEqual(self.combo(dialog, "Edge1").findData(island), -1)
        self.choose(dialog, island)

        c = self.c
        read = c._convex_line_round_island_toolpath_snapshot
        operation, report = read(**args)
        parts = {}
        for level in (0, 2):
            found = [i for i, m in enumerate(operation.steps) if m.path_ref[0] == level]
            for start in range(found[0], found[-1]+1, 64):
                parts[start] = self.tool(core._TOOL, args | {
                    "offset": start, "limit": min(found[-1]+1-start, 64), "model_hash": report["model_hash"],
                })

        with (patch.object(c, "_convex_line_round_island_toolpath_snapshot", wraps=read) as compute,
              patch.object(c, "_convex_line_region_toolpath_snapshot", side_effect=AssertionError("no-island scope"))):
            self.click(dialog, "Prepare")
            compute.assert_called_once_with(**(args | {"spec": args["spec"] | {"compensation": "none"}}))
            for value in (report["model_hash"], island, str(tuple(report["island"]["work_center_mm"])), "圆两侧"):
                self.assertIn(value, self.text(dialog, "Summary"))
            self.assertIn("原圆（非刀路）", self.text(dialog, "Limits"))
            self.assertIn("不保证完整去料", self.text(dialog, "Limits"))
            self.assertFalse(self.window.canvas._preview)
            self.assertFalse(self.window.canvas._preview_references)
            self.assertEqual(self.combo(dialog, "Layer").count(), 4)

            selected_fragments = set()
            for level in (0, 2):
                self.pick_layer(dialog, level)
                part = self.combo(dialog, "Page")
                self.assertGreaterEqual(part.count(), 2)
                for i in range(part.count()):
                    part.setCurrentIndex(i)
                    expected = parts[part.currentData()]
                    self.assertEqual(dialog.findChild(_RegionReview).page, expected)
                    table = self.rows(dialog)
                    self.assertEqual(table.rowCount(), len(expected["steps"]))
                    for i, move in enumerate(expected["steps"]):
                        self.assertEqual(table.item(i, 0).text(), str(move["index"]))
                        if move["motion"] != "cut":
                            self.assertIn("非切段", table.item(i, 2).text())
                            if move["motion"] == "connect":
                                self.assertIn("非切削", table.item(i, 1).text())
                            continue
                        span = expected["scan_spans"][move["path_ref"][1]]
                        label = table.item(i, 2).text()
                        self.assertIn(f"扫描第 {span['scan_row'] + 1} 行", label)
                        for key, title in (("start_limits", "起点限制"), ("end_limits", "终点限制")):
                            clause = next(s for s in label.splitlines() if s.startswith(title))
                            for limit in span[key]:
                                if limit["kind"] == "island":
                                    self.assertIn("原圆形保留区", clause)
                                    self.assertIn(island, clause)
                                else:
                                    self.assertIn(edges[limit["edge_index"]]["entity_id"], clause)
                                    self.assertIn("反向" if limit["reverse"] else "原向", clause)
                        if span["fragment"] != "whole" and span["fragment"] not in selected_fragments:
                            table.scrollToItem(table.item(i, 2))
                            self.app.processEvents()
                            QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton,
                                             pos=table.visualItemRect(table.item(i, 2)).center())
                            detail = self.text(dialog, "Detail")
                            self.assertIn(str(tuple(move["start_mm"])), detail)
                            self.assertIn(str(tuple(move["end_mm"])), detail)
                            self.assertIn("圆岛左侧切段" if span["fragment"] == "left_of_island" else "圆岛右侧切段",
                                          detail)
                            selected_fragments.add(span["fragment"])

                    plot, = self.window.canvas._preview_references
                    box = plot.boundingRect()
                    self.assertEqual((box.center().x(), -box.center().y(), box.width(), box.height()),
                                     (*center, 13.75, 13.75))
                    cuts = [m for m in operation.steps if m.path_ref[0] == level and m.motion == "cut"]
                    paths = self.window.canvas._preview
                    self.assertEqual(len(paths), len(cuts))
                    ox, oy = origin
                    for rendered, action in zip(paths, cuts, strict=True):
                        self.assertEqual(rendered.elementCount(), 2)
                        for j, pos in enumerate((action.start, action.end)):
                            got = rendered.elementAt(j)
                            self.assertEqual((got.x, got.y), (pos[0]+ox, -(pos[1]+oy)))
            self.assertEqual(selected_fragments, {"left_of_island", "right_of_island"})
            compute.assert_called_once()
        self.assertEqual(scene, self.window.canvas.items_by_id)
        self.assertEqual(before, self.state())
        self.action(CONVEX_LINE_REGION_MENU_TITLE).trigger()
        self.assertEqual(self.window._operation_form.objectName(), "convexLineRegionDialog")
        self.assertFalse(self.window.canvas._preview_references)
        self.assertFalse(self.window.canvas._preview)

    def test_source_rejection_close_and_exact_corridor_leave_no_old_or_partial_model(self):
        edges, _, island, ignored, _, origin, _ = self.import_original(far=False)
        tight = self.c.create_circle((origin[0]+24., origin[1]+5.25), 3., **self.c.guard())["entity_id"]
        args = self.request(edges, island, origin)
        before = self.state()
        dialog = self.open()
        self.fill(dialog, args)
        self.click(dialog, "Prepare")
        self.pick_layer(dialog, 0)
        self.assertTrue(self.window.canvas._preview_references)

        self.choose(dialog, tight)
        self.blank(dialog)
        self.click(dialog, "Prepare")
        self.blank(dialog)
        self.assertIn("POCKET_CLEARANCE", self.text(dialog, "Status"))
        self.choose(dialog, ignored)
        self.click(dialog, "Prepare")
        self.blank(dialog)
        self.assertIn("INVALID_SPLIT_CONVEX_ROUND_ISLAND_SOURCE", self.text(dialog, "Status"))
        self.choose(dialog, edges[0]["entity_id"])
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.assertIn("独立", self.text(dialog, "Status"))

        self.choose(dialog, island)
        self.click(dialog, "Prepare")
        self.pick_layer(dialog, 1)
        self.assertEqual(before, self.state())
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.assertIsNone(self.window._operation_form)
        self.assertFalse(self.window.canvas._preview)
        self.assertFalse(self.window.canvas._preview_references)
        self.assertEqual(before, self.state())

    def test_late_tail_and_pagination_tamper_reject_any_overlay_and_aba_never_restores(self):
        edges, _, island, ignored, _, origin, _ = self.import_original(far=False)
        args = self.request(edges, island, origin)
        dialog = self.open()
        self.fill(dialog, args)
        c = self.c
        compute, read = c._convex_line_round_island_toolpath_snapshot, c._page_convex_line_region_toolpath

        def broken_tail(**kwargs):
            operation, report = compute(**kwargs)
            return replace(operation, steps=operation.steps[:-1]), report

        with patch.object(c, "_convex_line_round_island_toolpath_snapshot", side_effect=broken_tail):
            self.click(dialog, "Prepare")
        self.blank(dialog)
        self.assertIn("PREVIEW_MISMATCH", self.text(dialog, "Status"))

        def wrong_original(**kwargs):
            operation, report = compute(**kwargs)
            report["island"]["drawing_center_mm"][0] += 1.
            return operation, report

        with patch.object(c, "_convex_line_round_island_toolpath_snapshot", side_effect=wrong_original):
            self.click(dialog, "Prepare")
        self.blank(dialog)
        self.assertIn("PREVIEW_MISMATCH", self.text(dialog, "Status"))

        def forged_endpoint(*args):
            result = read(*args)
            # The underlying motion bytes remain identical; even a different
            # plausible original source at the opposite end invalidates the page.
            span = result["scan_spans"][-1]
            span["end_limits"] = [{"kind": "outer_edge", "edge_index": 1, **edges[1]}]
            return result

        self.click(dialog, "Prepare")
        self.pick_layer(dialog, 0)
        self.assertTrue(self.window.canvas._preview)
        with patch.object(c, "_page_convex_line_region_toolpath", side_effect=forged_endpoint):
            part = self.combo(dialog, "Page")
            part.setCurrentIndex(part.count()-1)
        self.blank(dialog)
        self.assertIn("PREVIEW_MISMATCH", self.text(dialog, "Status"))

        def late_aba(*args):
            result = read(*args)
            self.choose(dialog, ignored)
            self.choose(dialog, island)
            return result

        self.click(dialog, "Prepare")
        self.pick_layer(dialog, 0)
        with patch.object(c, "_page_convex_line_region_toolpath", side_effect=late_aba):
            self.combo(dialog, "Page").setCurrentIndex(1)
        self.blank(dialog)
        self.click(dialog, "Prepare")
        self.pick_layer(dialog, 0)
        dialog.hide()
        dialog.show()
        self.blank(dialog)

        def late_hiding(**kwargs):
            result = compute(**kwargs)
            dialog.hide()
            dialog.show()
            return result

        with patch.object(c, "_convex_line_round_island_toolpath_snapshot", side_effect=late_hiding):
            self.click(dialog, "Prepare")
        self.blank(dialog)
        self.click(dialog, "Prepare")
        self.pick_layer(dialog, 0)
        original_selection = c.document.selection
        c.select_entities([])
        c.select_entities(list(original_selection))
        self.blank(dialog)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())

        dialog = self.open()
        self.fill(dialog, args)
        self.click(dialog, "Prepare")
        self.pick_layer(dialog, 0)
        dialog.showMinimized()
        self.app.processEvents()
        dialog.showNormal()
        self.app.processEvents()
        self.blank(dialog)
        self.click(dialog, "Prepare")
        self.pick_layer(dialog, 0)
        c.create_circle((origin[0], origin[1]), 1., **c.guard())
        c.undo(**c.guard())
        self.blank(dialog)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.assertIn("重开", self.text(dialog, "Status"))

    def test_compact_dialog_reaches_island_last_edge_and_layer_page(self):
        ring = tuple((2.*i, i*i/4.) for i in range(-7, 8)) + ((0., 51.),)
        edges = self.native(ring)
        island = self.c.create_circle((1., 23.), 3., **self.c.guard())["entity_id"]
        args = self.request(edges, island, tool_diameter_mm=1.25, stepover_mm=.75, depth_mm=.625)
        before = self.state()
        dialog = self.open()
        dialog.resize(820, 460)
        self.fill(dialog, args)
        self.app.processEvents()
        scroll = self.widget(dialog, QScrollArea, "SetupScroll")
        for field in (self.combo(dialog, "Island"), self.combo(dialog, "Edge16"), self.line(dialog, "SafeZ")):
            scroll.ensureWidgetVisible(field)
            self.app.processEvents()
            self.assertTrue(scroll.viewport().rect().contains(field.mapTo(scroll.viewport(), field.rect().center())))
        self.click(dialog, "Prepare")
        self.pick_layer(dialog, 0)
        part = self.combo(dialog, "Page")
        part.setCurrentIndex(part.count()-1)
        self.app.processEvents()
        self.assertGreater(part.count(), 1)
        self.assertGreater(self.rows(dialog).rowCount(), 0)
        self.assertTrue(self.window.canvas._preview_references)
        self.assertLessEqual(dialog.width(), 820)
        self.assertLessEqual(dialog.height(), 460)
        for widget in (part, self.button(dialog, "Prepare"), self.rows(dialog)):
            self.assertTrue(dialog.rect().contains(widget.mapTo(dialog, widget.rect().center())))
        self.assertEqual(before, self.state())


if __name__ == "__main__":
    unittest.main()
