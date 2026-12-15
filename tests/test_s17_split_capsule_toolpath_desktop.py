"""Actual machining menu: explicit four sources, shared snapshot, true arc display."""

from math import inf, nextafter
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton, QTableWidget

from engraving.capsule_contour_panel import DIALOG_TITLE, MENU_TITLE
from engraving.mcp_bridge import make_server
from engraving.relief_playback_panel import PLANAR_MENU_TITLE
import test_engraving_region_review_desktop as desktop
import test_s17_split_capsule_toolpath as core


class SplitCapsuleDesktopTests(unittest.TestCase):
    setUpClass = classmethod(desktop.EngravingRegionReviewDesktopTests.setUpClass.__func__)
    action = desktop.EngravingRegionReviewDesktopTests.action
    spec = core.SplitCapsuleToolpathTests.spec
    request = core.SplitCapsuleToolpathTests.request
    fixture = core.SplitCapsuleToolpathTests.fixture
    state = core.SplitCapsuleToolpathTests.state

    def setUp(self):
        desktop.EngravingRegionReviewDesktopTests.setUp(self)
        self.workspace = self.folder
        self.server = make_server(self.workspace)

    def tool(self, name, arguments, *, error=False):
        if name == "import_dxf":
            # Mutate only fixture state on the native Qt thread. Actual
            # preview/read comparisons below use the registered MCP dispatcher.
            return self.c.import_dxf(**(arguments | {"path": self.workspace / arguments["path"]}))
        return core.SplitCapsuleToolpathTests.tool(self, name, arguments, error=error)

    def open(self):
        self.action(MENU_TITLE).trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual(dialog.windowTitle(), DIALOG_TITLE)
        return dialog

    @staticmethod
    def widget(dialog, cls, key):
        return dialog.findChild(cls, "capsuleContour" + key)

    def combo(self, dialog, key):
        return self.widget(dialog, QComboBox, key)

    def button(self, dialog, key):
        return self.widget(dialog, QPushButton, key)

    def line(self, dialog, key):
        return self.widget(dialog, QLineEdit, key)

    def text(self, dialog, key):
        return self.widget(dialog, QLabel, key).text()

    def rows(self, dialog):
        return self.widget(dialog, QTableWidget, "Rows")

    def blank(self, dialog):
        self.assertEqual(self.rows(dialog).rowCount(), 0)
        self.assertEqual(self.text(dialog, "Summary"), "")
        self.assertEqual(self.text(dialog, "Detail"), "")
        self.assertIsNone(self.combo(dialog, "Layer").currentData())
        self.assertFalse(self.combo(dialog, "Layer").isEnabled())
        self.assertFalse(self.window.canvas._preview)

    def fill(self, dialog, request):
        for index, edge in enumerate(request["edges"], 1):
            self.combo(dialog, f"Edge{index}").setCurrentIndex(
                self.combo(dialog, f"Edge{index}").findData(edge["entity_id"]))
            self.combo(dialog, f"Reverse{index}").setCurrentIndex(2 if edge["reverse"] else 1)
        spec, setup = request["spec"], request["setup"]
        choices = {"Compensation": spec["compensation"], "Intent": request["intent"],
                   "Sources": setup["sources"]["stock"]}
        for key, value in choices.items():
            control = self.combo(dialog, key)
            control.setCurrentIndex(control.findData(value))
        ids = {"StockId": setup["stock"]["stock_id"], "ToolId": setup["tool"]["tool_id"],
               "FrameId": setup["frame"]["frame_id"]}
        coords = dict(zip(("Left","Bottom","Right","Top","OriginX","OriginY"),
                          (*spec["stock_bounds_mm"],*spec["work_origin_mm"]),strict=True))
        for key, value in (ids | coords | {"Thickness": setup["stock"]["thickness_mm"],
                                          "Diameter": spec["tool_diameter_mm"], "Depth": spec["depth_mm"],
                                          "Stepdown": spec["max_stepdown_mm"], "SafeZ": spec["safety_z_mm"]}).items():
            self.line(dialog, key).setText(str(value))
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())  # Confirmation is not inferred.
        self.widget(dialog, QCheckBox, "Axes").setChecked(True)
        self.assertTrue(self.button(dialog, "Prepare").isEnabled())

    def choose_layer(self, dialog, level):
        layer = self.combo(dialog, "Layer")
        layer.setCurrentIndex(next(i for i in range(1, layer.count()) if layer.itemData(i) == level))
        self.assertEqual(self.rows(dialog).rowCount(), 6)

    def check_true_overlay(self, report):
        origin = report["frame"]["origin_drawing_xy_mm"]
        expected = [row for row in report["steps"] if row["motion"] == "cut"]
        actual = self.window.canvas._preview
        self.assertEqual(len(actual), 4)
        for path, row in zip(actual, expected, strict=True):
            if row["type"] == "arc":
                # QPainterPath ellipse/arc segments, not chord-only lines.
                self.assertGreater(path.elementCount(), 2)
                center = tuple(a+b for a,b in zip(row["center_mm"][:2], origin, strict=True))
                angle = (row["start_angle_deg"]+row["sweep_deg"]/2) % 360
                u, v = {0: (1,0),90: (0,1),180: (-1,0),270: (0,-1)}[angle]
                r = row["radius_mm"]
                px, py = center[0]+u*r, -(center[1]+v*r)
                bounds = path.boundingRect()
                # A wrong conversion of a negative sweep would put this
                # actual exterior midpoint on the opposite side.
                extremum = bounds.right() if u > 0 else bounds.left() if u < 0 else (
                    bounds.top() if v > 0 else bounds.bottom())
                self.assertAlmostEqual(extremum, px if u else py, places=7)
            else:
                self.assertEqual(path.elementCount(), 2)
                for element, xyz in zip((path.elementAt(0),path.elementAt(1)),
                                        (row["start_mm"], row["end_mm"]),strict=True):
                    self.assertAlmostEqual(element.x, xyz[0]+origin[0], places=7)
                    self.assertAlmostEqual(element.y, -(xyz[1]+origin[1]), places=7)

    def check_layer_parity(self, dialog, report):
        sources = {source["action_index"]: source for source in report["cut_sources"]}
        for i, step in enumerate(report["steps"]):
            self.assertEqual(self.rows(dialog).item(i, 0).text(), str(step["index"]))
            if step["motion"] == "cut":
                self.assertIn(sources[step["index"]]["entity_id"], self.rows(dialog).item(i, 2).text())
            else:
                self.assertIn("非切段", self.rows(dialog).item(i, 2).text())
        self.check_true_overlay(report)
        first_arc = next(i for i, row in enumerate(report["steps"]) if row["type"] == "arc")
        r = report["steps"][first_arc]
        table = self.rows(dialog)
        item = table.item(first_arc, 2)
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=table.visualItemRect(item).center())
        detail = self.text(dialog, "Detail")
        for value in (f"{r['sweep_deg']:+g}°", str(tuple(r["center_mm"])), str(tuple(r["start_mm"])),
                      str(tuple(r["end_mm"])), sources[r["index"]]["entity_id"]):
            self.assertIn(value, detail)

    def preview_case(self, anchor, matrix, reflected, side, intention):
        source, _, _ = self.fixture(anchor, matrix, mirrored=reflected)
        order = source[1:] + source[:1] if reflected else source
        origin = (anchor[0]-3.125, anchor[1]+1.875)
        spec = self.spec(origin, side)
        request = self.request(order, spec, intention)
        if intention == "through_cut":
            request["setup"]["stock"]["thickness_mm"] = spec["depth_mm"]
        c = self.c
        c.select_entities([row["entity_id"] for row in source[::-1]])
        self.window.canvas.fit_all()
        before = self.state()
        canvas = self.window.canvas
        transform, scene = canvas.transform(), tuple(canvas.scene().items())
        dialog = self.open()
        self.blank(dialog)
        self.assertFalse(self.button(dialog,"Prepare").isEnabled())
        for i in range(1,5):
            self.assertEqual(self.combo(dialog, f"Edge{i}").currentText(), "")
            self.assertIsNone(self.combo(dialog, f"Reverse{i}").currentData())
        self.assertIsNone(self.combo(dialog,"Compensation").currentData())
        self.assertIsNone(self.combo(dialog,"Intent").currentData())
        self.assertIsNone(self.combo(dialog,"Sources").currentData())
        self.assertEqual(self.line(dialog,"OriginX").text(), "")
        self.assertIsNone(self.button(dialog,"Save"))
        self.fill(dialog, request)
        first = self.tool(core._TOOL, request | {"limit": 6})
        last = self.tool(core._TOOL, request | {"offset": 12, "limit": 6, "model_hash": first["model_hash"]})
        with patch.object(c, "_capsule_contour_toolpath_snapshot", wraps=c._capsule_contour_toolpath_snapshot) as freeze:
            QTest.mouseClick(self.button(dialog,"Prepare"), Qt.MouseButton.LeftButton)
            freeze.assert_called_once_with(**request)
            self.assertEqual(self.combo(dialog,"Layer").count(), 4)
            self.assertFalse(canvas._preview)
            self.assertIn(first["model_hash"], self.text(dialog,"Summary"))
            self.assertIn("到声明料底" if intention == "through_cut" else "普通轮廓", self.text(dialog,"Summary"))
            self.choose_layer(dialog,0)
            self.check_layer_parity(dialog, first)
            self.choose_layer(dialog,2)
            self.check_layer_parity(dialog, last)
            freeze.assert_called_once()  # Layer switching consumes the same typed snapshot.
        self.assertEqual(canvas.transform(), transform)
        self.assertEqual(tuple(canvas.scene().items()), scene)
        self.assertFalse(canvas._cam_paths)
        self.assertEqual(self.state(), before)
        dialog.close()
        self.blank(dialog)
        self.assertEqual(self.state(), before)

    def test_actual_menu_near_outside_and_per_cut_sources(self):
        self.preview_case((16.375,-22.125), ((1,0),(0,1)), False, "outside", "profile")

    def test_actual_menu_mirrored_far_negative_true_semicircles_and_exact_bottom(self):
        self.preview_case((718_443.125,-514_712.875), ((-1,0),(0,1)), True, "inside", "through_cut")

    def test_bad_order_precision_late_preview_and_late_layer_can_never_repaint(self):
        edges, _, _ = self.fixture((0.,0.),((1,0),(0,1)),mirrored=False)
        request = self.request(edges, self.spec((0.,0.),"inside"))
        c = self.c
        dialog = self.open()
        self.fill(dialog, request)
        go = self.button(dialog,"Prepare")
        go.click()
        self.choose_layer(dialog,0)
        before = self.state()
        picker = self.combo(dialog,"Edge2")
        picker.setEditText(edges[0]["entity_id"])
        self.assertFalse(go.isEnabled())
        self.blank(dialog)
        self.assertIn("各不相同", self.text(dialog,"Status"))
        picker.setCurrentIndex(picker.findData(edges[1]["entity_id"]))
        reverse = self.combo(dialog,"Reverse2")
        native_reverse = reverse.currentIndex()
        reverse.setCurrentIndex(3-native_reverse)
        go.click()
        self.blank(dialog)
        self.assertIn("INVALID_CAPSULE_PROFILE_CHAIN", self.text(dialog,"Status"))
        reverse.setCurrentIndex(native_reverse)
        self.line(dialog,"Diameter").setText("12.5")
        go.click()
        self.blank(dialog)
        self.assertIn("OFFSET_COLLAPSE", self.text(dialog,"Status"))
        self.line(dialog,"Diameter").setText(str(request["spec"]["tool_diameter_mm"]))
        actual = c._capsule_contour_toolpath_snapshot

        def preview_after_aba(**config):
            frozen = actual(**config)
            number = self.line(dialog,"OriginY")
            old = number.text()
            number.setText("1.125")
            number.setText(old)
            return frozen

        with patch.object(c,"_capsule_contour_toolpath_snapshot",side_effect=preview_after_aba):
            go.click()
            self.blank(dialog)
        go.click()
        layer = self.combo(dialog,"Layer")
        real_page = c._page_capsule_contour_toolpath

        def page_after_hide(*a,**kwargs):
            frozen = real_page(*a,**kwargs)
            dialog.hide()
            dialog.show()
            return frozen

        with patch.object(c,"_page_capsule_contour_toolpath",side_effect=page_after_hide):
            layer.setCurrentIndex(1)
            self.blank(dialog)
        go.click()
        self.choose_layer(dialog,1)
        self.window.showMinimized()
        self.app.processEvents()
        self.blank(dialog)
        self.window.showNormal()
        dialog.showNormal()
        self.app.processEvents()
        self.blank(dialog)
        go.click()
        self.choose_layer(dialog,0)
        self.action(PLANAR_MENU_TITLE).trigger()
        self.blank(dialog)
        self.assertEqual(self.state(),before)

    def test_actual_source_revision_and_old_dialog_routes_are_separate(self):
        edges, _, _ = self.fixture((0.,0.),((1,0),(0,1)),mirrored=False)
        request = self.request(edges, self.spec((0.,0.)))
        c = self.c
        dialog = self.open()
        self.fill(dialog, request)
        self.button(dialog,"Prepare").click()
        self.choose_layer(dialog,0)
        c.move_entities([edges[0]["entity_id"]], [0.,nextafter(.125,inf)], **c.guard())
        self.blank(dialog)
        self.assertFalse(self.button(dialog,"Prepare").isEnabled())
        self.assertFalse(c.cam_list(c.guard()["document_id"])["operations"])
        # Existing action still uses its own saved/ordinary UI, not this temporary scope.
        c.select_entities([edges[0]["entity_id"]])
        self.action("二维刀路预览…").trigger()
        self.assertNotEqual(self.window._operation_form, dialog)
        self.assertIsNotNone(self.window._cam_dock)
        self.assertIn("保存工序", [b.text() for b in self.window._cam_dock.findChildren(QPushButton)])
        self.assertFalse(c.cam_list(c.guard()["document_id"])["operations"])
