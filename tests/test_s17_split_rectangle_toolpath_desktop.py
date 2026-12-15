"""Real split-contour Qt entry, shared S14 snapshot and the original source of each true corner."""

from math import cos, radians, sin
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QPushButton

from engraving.capsule_contour_panel import MENU_TITLE as CAPSULE_MENU_TITLE
from engraving.capsule_contour_panel import RECTANGLE_DIALOG_TITLE, RECTANGLE_MENU_TITLE
from engraving.mcp_bridge import make_server
import test_engraving_region_review_desktop as desktop
import test_s17_split_capsule_toolpath_desktop as capsule
import test_s17_split_rectangle_toolpath as core


class SplitRectangleDesktopTests(unittest.TestCase):
    setUpClass = classmethod(desktop.EngravingRegionReviewDesktopTests.setUpClass.__func__)
    action = desktop.EngravingRegionReviewDesktopTests.action
    tool = capsule.SplitCapsuleDesktopTests.tool
    fixture = core.SplitRectangleToolpathTests.fixture
    request = core.SplitRectangleToolpathTests.request
    state = core.SplitRectangleToolpathTests.state
    combo = capsule.SplitCapsuleDesktopTests.combo
    button = capsule.SplitCapsuleDesktopTests.button
    line = capsule.SplitCapsuleDesktopTests.line
    text = capsule.SplitCapsuleDesktopTests.text
    rows = capsule.SplitCapsuleDesktopTests.rows
    blank = capsule.SplitCapsuleDesktopTests.blank
    fill = capsule.SplitCapsuleDesktopTests.fill

    def setUp(self):
        desktop.EngravingRegionReviewDesktopTests.setUp(self)
        self.workspace = self.folder
        self.server = make_server(self.workspace)

    @staticmethod
    def widget(dialog, cls, key):
        return dialog.findChild(cls, "rectangleContour" + key)

    def open(self):
        self.action(RECTANGLE_MENU_TITLE).trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), RECTANGLE_DIALOG_TITLE)
        self.assertEqual(dialog.objectName(), "rectangleContourDialog")
        return dialog

    def choose_layer(self, dialog, level, action_count):
        layer = self.combo(dialog, "Layer")
        layer.setCurrentIndex(layer.findData(level))
        self.assertEqual(self.rows(dialog).rowCount(), action_count)

    def check_page(self, dialog, page):
        source = {row["action_index"]: row for row in page["cut_sources"]}
        table = self.rows(dialog)
        self.assertEqual(table.rowCount(), len(page["steps"]))
        actual = self.window.canvas._preview
        cuts = [row for row in page["steps"] if row["motion"] == "cut"]
        self.assertEqual(len(actual), len(cuts))
        origin = page["frame"]["origin_drawing_xy_mm"]

        def scene(xyz):
            return xyz[0] + origin[0], -(xyz[1] + origin[1])

        for i, row in enumerate(page["steps"]):
            self.assertEqual(table.item(i, 0).text(), str(row["index"]))
            if row["motion"] != "cut":
                self.assertIn("非切段", table.item(i, 2).text())
                self.assertIn("垂直", table.item(i, 1).text())
                continue
            path = actual[i - 1]
            start, end = scene(row["start_mm"]), scene(row["end_mm"])
            a, b = path.elementAt(0), path.currentPosition()
            description = table.item(i, 2).text()
            entries = source[row["index"]]
            for index, key, reverse in zip(entries["edge_indices"], entries["entity_ids"], entries["reversals"], strict=True):
                self.assertIn(f'第 {index+1} 件 · "{key}" · {"反向" if reverse else "原向"}', description)
            if row["type"] == "arc":
                self.assertEqual(len(entries["entity_ids"]), 2)
                self.assertIn(f"{row['sweep_deg']:+g}°", table.item(i, 1).text())
                self.assertGreater(path.elementCount(), 2)  # native Qt curve elements, not a two-point chord
                angle = radians(row["start_angle_deg"] + row["sweep_deg"] / 2)
                cx, cy = scene(row["center_mm"])
                radius = row["radius_mm"]
                middle = path.pointAtPercent(.5)
                self.assertAlmostEqual(middle.x(), cx + radius*cos(angle), delta=1e-5)
                self.assertAlmostEqual(middle.y(), cy - radius*sin(angle), delta=1e-5)
                if row["sweep_deg"] < 0:  # drawing Arc stores the same locus CCW
                    start, end = end, start
            else:
                self.assertEqual(path.elementCount(), 2)
                self.assertEqual(len(entries["entity_ids"]), 1)
            self.assertAlmostEqual(a.x, start[0], delta=1e-8)
            self.assertAlmostEqual(a.y, start[1], delta=1e-8)
            self.assertAlmostEqual(b.x(), end[0], delta=1e-8)
            self.assertAlmostEqual(b.y(), end[1], delta=1e-8)
        locate = next((i for i, r in enumerate(page["steps"]) if r["type"] == "arc"), 1)
        table.scrollToItem(table.item(locate, 2))
        self.app.processEvents()
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualItemRect(table.item(locate, 2)).center())
        motion = page["steps"][locate]
        text = self.text(dialog, "Detail")
        for value in (str(tuple(motion["start_mm"])), str(tuple(motion["end_mm"])), *source[motion["index"]]["entity_ids"]):
            self.assertIn(value, text)
        if motion["type"] == "arc":
            for value in (str(tuple(motion["center_mm"])), f"{motion['sweep_deg']:+g}°", "外补偿真四分之一圆弧"):
                self.assertIn(value, text)

    def case(self, *, offset, reflect, side, intent):
        source, _ = self.fixture(offset, reflect=reflect)
        chosen = source[2:] + source[:2] if reflect else source[1:] + source[:1]
        args = self.request(chosen, origin=(offset[0]+1.125, offset[1]-4.25), side=side, intent=intent)
        fake = self.c.create_arc([1., 0.], [1., 1.], [0., 1.], **self.c.guard())["entity_id"]
        self.c.select_entities([e["entity_id"] for e in source[::-1]])
        args |= self.c.guard()
        self.window.canvas.fit_all()
        state = self.state()
        canvas = self.window.canvas
        transform, scene = canvas.transform(), tuple(canvas.scene().items())
        dialog = self.open()
        self.blank(dialog)
        for i in range(1, 5):
            picker = self.combo(dialog, f"Edge{i}")
            self.assertIsNone(self.combo(dialog, f"Reverse{i}").currentData())
            self.assertEqual((picker.currentIndex(), picker.currentText(), picker.findData(fake)), (-1, "", -1))
        for key in ("Compensation", "Intent", "Sources"):
            self.assertIsNone(self.combo(dialog, key).currentData())
        self.assertEqual(self.line(dialog, "OriginX").text(), "")
        self.assertIsNone(self.line(dialog, "PlanName"))
        self.assertIsNone(self.button(dialog, "PlanPrepare"))
        self.assertIsNone(self.button(dialog, "Save"))
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.fill(dialog, args)
        stride = 10 if side == "outside" else 6
        first = self.tool(core._TOOL, args | {"limit": stride})
        last = self.tool(core._TOOL, args | {"offset": stride*2, "limit": stride, "model_hash": first["model_hash"]})
        with (patch.object(self.c, "_rectangle_contour_toolpath_snapshot",
                           wraps=self.c._rectangle_contour_toolpath_snapshot) as freeze,
              patch.object(self.c, "_capsule_contour_toolpath_snapshot", side_effect=AssertionError("wrong source")),
              patch.object(self.c, "_confirm_project_capsule_contour_plan", side_effect=AssertionError("rectangle stored"))):
            QTest.keyClick(self.line(dialog, "OriginX"), Qt.Key.Key_Return)
            freeze.assert_not_called()
            QTest.mouseClick(self.button(dialog, "Prepare"), Qt.MouseButton.LeftButton)
            freeze.assert_called_once_with(**args)
            self.assertEqual(self.combo(dialog, "Layer").count(), 4)
            self.assertIsNone(self.combo(dialog, "Layer").currentData())
            self.assertFalse(canvas._preview)
            self.assertIn(first["model_hash"], self.text(dialog, "Summary"))
            self.assertIn("四个真四分之一圆弧" if side == "outside" else "交点转角", self.text(dialog, "Summary"))
            self.assertIn("到声明料底" if intent == "through_cut" else "普通轮廓", self.text(dialog, "Summary"))
            self.choose_layer(dialog, 0, stride)
            self.check_page(dialog, first)
            self.choose_layer(dialog, 2, stride)
            self.check_page(dialog, last)
            freeze.assert_called_once()
        self.assertEqual(canvas.transform(), transform)
        self.assertEqual(tuple(canvas.scene().items()), scene)
        self.assertFalse(canvas._cam_paths)
        self.assertEqual(self.state(), state)
        dialog.close()
        self.blank(dialog)
        self.assertEqual(self.state(), state)

    def test_actual_menu_near_positive_quarters_and_pair_original_ids(self):
        self.case(offset=(12.75, -4.625), reflect=False, side="outside", intent="profile")

    def test_actual_menu_far_mirrored_negative_quarters(self):
        self.case(offset=(608_524.875, -401_721.625), reflect=True, side="outside", intent="profile")

    def test_actual_menu_far_mirrored_inset_miters_and_declared_bottom(self):
        self.case(offset=(-545_120.125, 692_214.625), reflect=True, side="inside", intent="through_cut")

    def test_two_sizes_late_input_layer_hiding_wrong_sources_and_command_switch(self):
        edges, _ = self.fixture()
        args = self.request(edges)
        c = self.c
        before = self.state()
        dialog = self.open()
        self.fill(dialog, args)
        go, layer = self.button(dialog, "Prepare"), self.combo(dialog, "Layer")
        go.click()
        self.choose_layer(dialog, 0, 10)
        comp = self.combo(dialog, "Compensation")
        comp.setCurrentIndex(comp.findData("inside"))
        self.blank(dialog)
        go.click()
        self.choose_layer(dialog, 1, 6)
        self.line(dialog, "Diameter").setText("20")
        go.click()
        self.blank(dialog)
        self.assertIn("OFFSET_COLLAPSE", self.text(dialog, "Status"))
        self.line(dialog, "Diameter").setText("3.75")
        reverse = self.combo(dialog, "Reverse1")
        original = reverse.currentIndex()
        reverse.setCurrentIndex(3-original)
        go.click()
        self.blank(dialog)
        self.assertIn("INVALID_RECTANGLE_PROFILE_CHAIN", self.text(dialog, "Status"))
        reverse.setCurrentIndex(original)
        comp.setCurrentIndex(comp.findData("outside"))
        actual = c._rectangle_contour_toolpath_snapshot

        def late_input(**config):
            frozen = actual(**config)
            datum = self.line(dialog, "OriginX")
            original_text = datum.text()
            datum.setText("1.125")
            datum.setText(original_text)
            return frozen

        with patch.object(c, "_rectangle_contour_toolpath_snapshot", side_effect=late_input):
            go.click()
            self.blank(dialog)
        go.click()

        def fake_corner(**config):
            op, report, labels = actual(**config)
            ids = labels[1]["entity_ids"]
            return op, report, [labels[0], labels[1] | {"entity_ids": ids[::-1]}, *labels[2:]]

        with patch.object(c, "_rectangle_contour_toolpath_snapshot", side_effect=fake_corner):
            go.click()
            self.blank(dialog)
            self.assertIn("PREVIEW_MISMATCH", self.text(dialog, "Status"))
        go.click()
        page = c._page_rectangle_contour_toolpath

        def bad_page(*a):
            good = page(*a)
            return good | {"steps": [*good["steps"][:-1], good["steps"][-1] | {"motion": "cut"}]}

        with patch.object(c, "_page_rectangle_contour_toolpath", side_effect=bad_page):
            layer.setCurrentIndex(1)
            self.assertFalse(self.window.canvas._preview)
            self.assertEqual(self.rows(dialog).rowCount(), 0)
            self.assertIn("PREVIEW_MISMATCH", self.text(dialog, "Status"))

        def after_hide(*a):
            good = page(*a)
            dialog.hide()
            dialog.show()
            return good

        with patch.object(c, "_page_rectangle_contour_toolpath", side_effect=after_hide):
            layer.setCurrentIndex(2)
            self.blank(dialog)
        go.click()
        self.choose_layer(dialog, 0, 10)
        self.window.showMinimized()
        self.app.processEvents()
        self.blank(dialog)
        self.window.showNormal()
        dialog.showNormal()
        self.app.processEvents()
        self.blank(dialog)
        go.click()
        self.choose_layer(dialog, 0, 10)
        self.action(CAPSULE_MENU_TITLE).trigger()
        self.assertFalse(self.window.canvas._preview)
        self.assertIsNotNone(self.window._operation_form.findChild(QPushButton, "capsuleContourPlanPrepare"))
        self.assertEqual(self.state(), before)

    def test_selection_and_drawing_aba_and_escape_dont_keep_overlay_or_rows(self):
        edges, _ = self.fixture()
        args = self.request(edges)
        c = self.c

        def start():
            dialog = self.open()
            self.fill(dialog, args)
            self.button(dialog, "Prepare").click()
            self.choose_layer(dialog, 0, 10)
            return dialog

        dialog = start()
        original = list(c.document.selection)
        c.select_entities([edges[0]["entity_id"]])
        c.select_entities(original)
        self.blank(dialog)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        dialog.close()

        dialog = start()
        before = self.state()
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.blank(dialog)
        self.assertIsNone(self.window._operation_form)
        self.assertEqual(self.state(), before)

        dialog = start()
        self.c.update_layer(core._LAYERS[3], off=True, **c.guard())
        self.c.undo(**c.guard())
        self.blank(dialog)
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.assertFalse(self.window.canvas._cam_paths)


if __name__ == "__main__":
    unittest.main()
