"""Actual Qt S18 entry, source evidence and layer paging matching registered MCP."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from menu_test_support import entries
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QComboBox, QMenu, QScrollArea

from engraving.capsule_contour_panel import CONVEX_LINE_MENU_TITLE, CONVEX_LINE_REGION_DIALOG_TITLE, CONVEX_LINE_REGION_MENU_TITLE
from test_engraving_intent import mark
import test_s17_split_convex_line_toolpath_desktop as old
import test_s18_split_convex_line_region as core

_PREFIX = "convexLineRegion"


class SplitConvexRegionDesktopTests(unittest.TestCase):
    helpers = old.SplitConvexLineDesktopTests
    setUpClass = classmethod(helpers.setUpClass.__func__)
    setUp = helpers.setUp
    fixture = helpers.fixture
    native = helpers.native
    action = helpers.action
    state = helpers.state
    tool = helpers.tool
    line = helpers.line
    combo = helpers.combo
    button = helpers.button
    text = helpers.text
    rows = helpers.rows
    request = core.SplitConvexLineRegionTests.request

    @staticmethod
    def widget(dialog, cls, key):
        return dialog.findChild(cls, _PREFIX + key)

    def open(self):
        action = self.action(CONVEX_LINE_REGION_MENU_TITLE)
        self.assertTrue(any(path[0].text() == "刀具路径" and path[-1] is action
                            for path in entries(self.window.menuBar())))
        action.trigger()
        self.app.processEvents()
        dialog = self.window._operation_form
        self.assertEqual((dialog.objectName(), dialog.windowTitle()),
                         (_PREFIX + "Dialog", CONVEX_LINE_REGION_DIALOG_TITLE))
        self.assertIsNone(self.combo(dialog, "Compensation"))
        self.assertIsNone(self.combo(dialog, "Intent"))
        self.assertIsNone(self.button(dialog, "PlanPrepare"))
        self.assertIsNone(self.button(dialog, "Save"))
        self.assertFalse(self.widget(dialog, QComboBox, "Edge1").isVisible())
        self.assertIsNone(self.combo(dialog, "EdgeCount").currentData())
        self.assertEqual(self.line(dialog, "Stepover").text(), "")
        self.assertFalse(self.button(dialog, "Prepare").isEnabled())
        self.blank(dialog)
        return dialog

    def blank(self, dialog):
        self.assertFalse(self.combo(dialog, "Layer").isEnabled())
        self.assertFalse(self.combo(dialog, "Page").isEnabled())
        self.assertEqual(self.rows(dialog).rowCount(), 0)
        self.assertFalse(self.window.canvas._preview)
        for key in ("Detail", "Summary"):
            self.assertEqual(self.text(dialog, key), "")

    def click(self, dialog, key):
        widget = self.button(dialog, key)
        self.assertTrue(widget.isVisible() and widget.isEnabled(), key)
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)

    def fill(self, dialog, args, *, step=True):
        count = self.combo(dialog, "EdgeCount")
        count.setCurrentIndex(count.findData(len(args["edges"])))
        for i, row in enumerate(args["edges"], 1):
            pick, reverse = (self.combo(dialog, key) for key in (f"Edge{i}", f"Reverse{i}"))
            self.assertEqual(pick.currentText(), "")
            self.assertIsNone(reverse.currentData())
            pick.setCurrentIndex(pick.findData(row["entity_id"]))
            reverse.setCurrentIndex(reverse.findData(row["reverse"]))
        src = self.combo(dialog, "Sources")
        setup, spec = args["setup"], args["spec"]
        src.setCurrentIndex(src.findData(setup["sources"]["tool"]))
        self.widget(dialog, QCheckBox, "Axes").setChecked(True)
        keys = ("Left", "Bottom", "Right", "Top", "OriginX", "OriginY", "StockId", "ToolId", "FrameId",
                "Thickness", "Diameter", "Depth", "Stepdown", "SafeZ")
        values = (*spec["stock_bounds_mm"], *spec["work_origin_mm"], setup["stock"]["stock_id"],
                  setup["tool"]["tool_id"], setup["frame"]["frame_id"], setup["stock"]["thickness_mm"],
                  spec["tool_diameter_mm"], spec["depth_mm"], spec["max_stepdown_mm"],spec["safety_z_mm"])
        for key, value in zip(keys,values,strict=True):
            self.line(dialog, key).setText(str(value))
        if step:
            self.line(dialog,"Stepover").setText(str(spec["stepover_mm"]))

    def pick_layer(self, dialog, index):
        layer = self.combo(dialog, "Layer")
        layer.setCurrentIndex(layer.findData(index))
        self.assertEqual(layer.currentData(), index)

    def test_actual_r12_near_layers_and_registered_mcp_page_identical(self):
        self.review_case(core._TRIANGLE, (14., -19.25), False)

    def test_actual_r12_far_mirrored_layers_and_registered_mcp_page_identical(self):
        self.review_case(core._PENTAGON, (554_612.125, -478_184.25), True)

    def review_case(self, points, anchor, mirror):
        edges, _ = self.fixture(points, anchor, mirror=mirror)
        if mirror:
            edges = edges[2:]+edges[:2]
        other = self.c.create_circle(anchor,1.125,**self.c.guard())["entity_id"]
        self.c.select_entities([other,edges[-1]["entity_id"]])
        args = self.request(edges, (anchor[0]-.75,anchor[1]+.375),stepover_mm=.75)
        opening = self.state()
        dialog = self.open()

        # Compare actual Qt table pages against the actual registered MCP tool.
        operation, whole = self.c._convex_line_region_toolpath_snapshot(**args)
        self.assertGreater(whole["row_count"], 16)
        reference = {}
        for level in (0,2):
            indices = [i for i,m in enumerate(operation.steps) if m.path_ref[0] == level]
            for start in range(indices[0], indices[-1]+1, 64):
                reference[start] = self.tool(core._TOOL, args | {"offset":start,"limit":min(indices[-1]+1-start,64),
                                                                "model_hash":whole["model_hash"]})
        self.fill(dialog,args,step=False)
        self.assertFalse(self.button(dialog,"Prepare").isEnabled())
        self.assertEqual(self.combo(dialog,"Edge1").findData(other), -1)
        self.line(dialog,"Stepover").setText(".75")
        c = self.c
        with (patch.object(c,"_convex_line_region_toolpath_snapshot",wraps=c._convex_line_region_toolpath_snapshot) as compute,
              patch.object(c,"_convex_line_contour_toolpath_snapshot",side_effect=AssertionError("不是 S17"))):
            self.click(dialog,"Prepare")
            compute.assert_called_once_with(**(args | {"spec": args["spec"] | {"compensation":"none"}}))
            self.assertIn(whole["model_hash"],self.text(dialog,"Summary"))
            self.assertIn("完整去料",self.text(dialog,"Limits"))
            self.assertEqual(self.combo(dialog,"Layer").count(),4)
            self.assertFalse(self.combo(dialog,"Page").isEnabled())
            self.assertFalse(self.window.canvas._preview)
            for level in (0,2):
                self.pick_layer(dialog,level)
                part = self.combo(dialog,"Page")
                self.assertGreaterEqual(part.count(), 2)
                cuts = [m for m in operation.steps if m.path_ref[0] == level and m.motion == "cut"]
                for i in (0,part.count()-1):
                    part.setCurrentIndex(i)
                    expected = reference[part.currentData()]
                    table = self.rows(dialog)
                    self.assertEqual(table.rowCount(),len(expected["steps"]))
                    self.assertEqual([table.item(j,0).text() for j in range(table.rowCount())],
                                     [str(row["index"]) for row in expected["steps"]])
                    for index, row in enumerate(expected["steps"]):
                        if row["motion"] == "connect":
                            self.assertIn("非切削", table.item(index,1).text())
                        if row["motion"] != "cut":
                            self.assertIn("非切段", table.item(index,2).text())
                            continue
                        src = expected["scan_rows"][row["path_ref"][1]]
                        label = table.item(index,2).text()
                        for key, name in (("start_edge_indices","起点限边"),("end_edge_indices","终点限边")):
                            self.assertIn(name,label)
                            for j in src[key]:
                                self.assertIn(edges[j]["entity_id"],label)
                        table.setCurrentCell(index,2)
                        details = self.text(dialog,"Detail")
                        self.assertIn(str(tuple(row["start_mm"])),details)
                        self.assertIn(str(tuple(row["end_mm"])),details)
                        self.assertIn("起点限边",details)
                    paths = self.window.canvas._preview
                    self.assertEqual(len(paths),len(cuts))
                    for curve,motion in zip(paths,cuts,strict=True):
                        self.assertEqual(curve.elementCount(),2)
                        ox,oy = args["spec"]["work_origin_mm"]
                        self.assertEqual((curve.elementAt(0).x,curve.elementAt(0).y),
                                         (motion.start[0]+ox,-(motion.start[1]+oy)))
                        self.assertEqual((curve.elementAt(1).x,curve.elementAt(1).y),
                                         (motion.end[0]+ox,-(motion.end[1]+oy)))
            compute.assert_called_once()
        self.assertEqual(opening,self.state())
        self.action(CONVEX_LINE_MENU_TITLE).trigger()
        self.assertFalse(self.window.canvas._preview)
        self.assertEqual(self.window._operation_form.objectName(),"convexLineContourDialog")

    def test_late_wrong_tail_malformed_model_page_aba_and_hide_retire_output(self):
        edges, _ = self.fixture(core._PENTAGON)
        args = self.request(edges, stepover_mm=.75)
        original = self.state()
        dialog = self.open()
        self.fill(dialog,args)
        real_page = self.c._page_convex_line_region_toolpath
        real_compute = self.c._convex_line_region_toolpath_snapshot

        def bad_model(**kw):
            operation, report = real_compute(**kw)
            return replace(operation,steps=operation.steps[:-1]), report

        with patch.object(self.c,"_convex_line_region_toolpath_snapshot",side_effect=bad_model):
            self.click(dialog,"Prepare")
        self.blank(dialog)
        self.assertIn("PREVIEW_MISMATCH",self.text(dialog,"Status"))
        self.click(dialog,"Prepare")
        self.pick_layer(dialog,0)
        self.assertTrue(self.window.canvas._preview)

        def poisoned_page(*a):
            result = real_page(*a)
            result["scan_rows"][-1]["end_edge_indices"][:] = [0,1,2]
            return result

        with patch.object(self.c,"_page_convex_line_region_toolpath",side_effect=poisoned_page):
            self.combo(dialog,"Page").setCurrentIndex(self.combo(dialog,"Page").count()-1)
        self.blank(dialog)
        self.assertIn("PREVIEW_MISMATCH",self.text(dialog,"Status"))
        self.click(dialog,"Prepare")
        self.pick_layer(dialog,0)

        def late_aba(*a):
            result = real_page(*a)
            stepover = self.line(dialog,"Stepover")
            old = stepover.text()
            stepover.setText("1.25")
            stepover.setText(old)
            return result

        with patch.object(self.c,"_page_convex_line_region_toolpath",side_effect=late_aba):
            self.combo(dialog,"Page").setCurrentIndex(1)
        self.blank(dialog)

        def late_hidden(**kw):
            result = real_compute(**kw)
            dialog.hide()
            dialog.show()
            return result

        with patch.object(self.c,"_convex_line_region_toolpath_snapshot",side_effect=late_hidden):
            self.click(dialog,"Prepare")
        self.blank(dialog)
        self.click(dialog,"Prepare")
        self.pick_layer(dialog,1)
        self.c.select_entities([edges[0]["entity_id"]])
        self.c.select_entities([])
        self.blank(dialog)
        self.assertFalse(self.button(dialog,"Prepare").isEnabled())
        self.assertEqual(original[-1], self.state()[-1])
        self.assertEqual(original[1], self.state()[1])

    def test_compact_window_sixteenth_edge_settings_and_page_controls(self):
        ring = tuple((2.*i,i*i/4.) for i in range(-7,8)) + ((0., 51.),)
        edges = self.native(ring)
        args = self.request(edges, tool_diameter_mm=1.25, stepover_mm=.75, depth_mm=.625)
        before = self.state()
        dialog = self.open()
        dialog.resize(820,460)
        self.fill(dialog,args)
        self.app.processEvents()
        scroll = self.widget(dialog,QScrollArea,"SetupScroll")
        for field in (self.combo(dialog,"Edge16"),self.line(dialog,"Stepover"),self.line(dialog,"SafeZ")):
            scroll.ensureWidgetVisible(field)
            self.app.processEvents()
            self.assertTrue(scroll.viewport().rect().contains(field.mapTo(scroll.viewport(),field.rect().center())))
        self.click(dialog,"Prepare")
        self.pick_layer(dialog,0)
        part = self.combo(dialog,"Page")
        self.assertGreaterEqual(part.count(),2)
        part.setCurrentIndex(part.count()-1)
        self.app.processEvents()
        self.assertLessEqual(dialog.width(),820)
        self.assertLessEqual(dialog.height(),460)
        for widget in (part,self.button(dialog,"Prepare"),self.rows(dialog)):
            self.assertTrue(dialog.rect().contains(widget.mapTo(dialog,widget.rect().center())))
        self.assertEqual(before,self.state())
        count = self.combo(dialog,"EdgeCount")
        count.setCurrentIndex(count.findData(3))
        self.blank(dialog)
        self.assertFalse(self.combo(dialog,"Edge16").isVisible())
        count.setCurrentIndex(count.findData(16))
        self.assertEqual(self.combo(dialog,"Edge16").currentText(),"")
        self.assertFalse(self.button(dialog,"Prepare").isEnabled())
        # A semantic change while open retires the input's old proof; a fresh
        # attempt names the forbidden original LINE rather than drawing a prefix.
        self.c.set_contour_roles([mark(edges[-1]["entity_id"],"on_line")],**self.c.guard())
        request = args | self.c.guard()
        dialog = self.open()
        self.fill(dialog,request)
        self.click(dialog,"Prepare")
        self.blank(dialog)
        self.assertIn("INVALID_SPLIT_CONVEX_POCKET_SOURCE",self.text(dialog,"Status"))


if __name__ == "__main__":
    unittest.main()
