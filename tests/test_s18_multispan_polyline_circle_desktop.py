"""Public synthetic R12 through the region menu and existing registered single-pass command."""
import unittest
from unittest.mock import patch

import test_engraving_region_review_desktop as menu
import test_s18_multispan_polyline_circle_recipe as command
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton

from engraving.canvas import drawing_path
from engraving.geometry import Line
from engraving.mcp_bridge import make_server
from engraving.single_polyline_circle_review import PREFIX, PAGE
from test_s18_multispan_line_region import _FORK, _COMB


class DesktopSingleMultispanTests(unittest.TestCase):
    Menu = menu.EngravingRegionReviewDesktopTests
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    open, ready, check = Menu.open, Menu.ready, Menu.check
    action, fields, widget, state = Menu.action, Menu.fields, staticmethod(Menu.widget), Menu.state
    _source = command.MultispanPolylineCircleTests._source

    def tool(self, name, args):
        # Import/refresh Qt on the GUI thread. Registered MCP parity is for the read-only path.
        if name in ("import_dxf", "preflight_dxf"):
            return getattr(self.c, name)(**(args | {"path": self.folder / args["path"]}))
        return command.MultispanPolylineCircleTests.tool(self, name, args)

    def setUp(self):
        self.Menu.setUp(self)
        self.workspace = self.folder
        self.server = make_server(self.folder)

    def element(self, cls, key):
        return self.window._operation_form.findChild(cls, PREFIX + key)

    def button(self, key):
        return self.element(QPushButton, key)

    def contents(self):
        return self.element(QPlainTextEdit, "Page").toPlainText()

    def status(self):
        return self.element(QLabel, "Status").text()

    def entry(self, context):
        panel = self.open()
        self.ready(panel, context["pocket_id"], context["island_ids"][0])
        self.check(panel)
        button = self.widget(panel, QPushButton, "OpenRecipe")
        self.assertTrue(button.isVisible(), self.widget(panel, QLabel, "Result").text())
        button.click()
        self.assertEqual(self.window._operation_form.objectName(), PREFIX+"Dialog")

    def fill(self, recipe):
        data = {"StockId": recipe["stock"]["stock_id"], "ToolId": recipe["tool"]["tool_id"],
                "FrameId": recipe["frame"]["frame_id"], "Thickness": recipe["stock"]["thickness_mm"],
                "Diameter": recipe["tool"]["diameter_mm"], "Depth": recipe["depth_mm"],
                "Stepdown": recipe["max_stepdown_mm"], "SafeZ": recipe["safety_z_mm"], "Stepover": recipe["stepover_mm"]}
        data.update(zip(("OriginX", "OriginY"), recipe["frame"]["origin_drawing_xy_mm"], strict=True))
        data.update(zip(("Left", "Bottom", "Right", "Top"), recipe["stock"]["bounds_work_mm"], strict=True))
        for k, v in data.items():
            field = self.element(QLineEdit, k)
            self.assertEqual(field.text(), "")
            field.setText(str(v))
        self.element(QCheckBox, "TrialSource").setChecked(True)
        self.button("Check").click()
        self.assertIn("已核对配方", self.status())

    def prep(self, *args, **kwargs):
        context = self._source(*args, **kwargs)[0]
        self.entry(context)
        self.fill(context["recipe"])
        return context

    def assert_empty(self):
        self.assertEqual(self.contents(), "")
        self.assertEqual(self.window.canvas._preview, ())
        self.assertFalse(self.button("Next").isEnabled())
        self.assertFalse(self.button("Previous").isEnabled())

    def assert_page(self, args, page):
        lines = []
        ox, oy = args["recipe"]["frame"]["origin_drawing_xy_mm"]
        rows = self.contents().splitlines()
        self.assertEqual(len(rows), len(page["steps"]), self.status())
        circle_ends = 0
        for row, step in zip(rows, page["steps"], strict=True):
            a, b = step["start_mm"], step["end_mm"]
            self.assertTrue(row.startswith(f"{step['index']+1} · 层 {step['path_ref'][0]+1} · "))
            self.assertIn(f"{tuple(a)} → {tuple(b)}", row)
            if step["motion"] == "cut":
                span = page["scan_spans"][step["path_ref"][1]]
                self.assertIn(f"扫描行 {span['scan_row']+1} 第 {span['span_in_travel_order']+1} 段", row)
                for label in span["start_sources"]+span["end_sources"]:
                    if label["edge_index"] is None:
                        self.assertEqual(label["entity_id"], args["island_ids"][0])
                        self.assertIn("原圆", row)
                        circle_ends += 1
                    else:
                        self.assertIn(f"外框边{label['edge_index']+1}", row)
                lines.append(drawing_path(Line((a[0]+ox, a[1]+oy), (b[0]+ox, b[1]+oy))))
            elif step["motion"] == "connect":
                self.assertIn("虚拟空移（非切削）", row)
        self.assertEqual(self.window.canvas._preview, tuple(lines))
        return circle_ends

    def exam(self, shape, disk, origin, mirrored):
        args = self._source(shape, disk, origin, mirror=mirrored)[0]
        before = self.state()
        self.entry(args)
        self.button("Check").click()
        self.assertIn("离线试算值声明", self.status())
        self.assertFalse(self.button("Preview").isEnabled())
        self.fill(args["recipe"])
        transform = self.window.canvas.transform()
        self.button("Preview").click()
        offset, model_hash, first_text, hits = 0, None, self.contents(), 0
        while True:
            page = self.tool("preview_engraving_region_toolpath", args | {"limit": PAGE, "offset": offset, "model_hash": model_hash})
            self.assertEqual(page["raster_variant"], "standalone_region_recipe_multispan_circle")
            hits += self.assert_page(args, page)
            self.assertEqual(self.button("Next").isEnabled(), page["next_offset"] is not None)
            if page["next_offset"] is None:
                break
            self.button("Next").click()
            model_hash, offset = page["model_hash"], page["next_offset"]
        self.assertGreater(hits, 0)
        while self.button("Previous").isEnabled():
            self.button("Previous").click()
        self.assertEqual(self.contents(), first_text)
        self.assertEqual(self.window.canvas.transform(), transform)
        self.assertEqual(self.state(), before)

    def test_registered_pages_match_near_fork_skip_extra_circle(self):
        self.exam(_FORK, (10.,38.,2.), (0.,0.), False)

    def test_registered_pages_match_far_mirrored_comb(self):
        self.exam(_COMB, (10.,52.,2.), (-850001.125,765071.25), True)

    def test_narrow_and_single_band_do_not_fall_back_to_partial_display(self):
        self.prep(disk=(6.,38.,2.))
        self.button("Preview").click()
        self.assert_empty()
        self.assertIn("未显示切段", self.status())
        self.button("Close").click()
        self.prep(command._LEGACY, command.CIRCLES[0])
        self.button("Preview").click()
        self.assert_empty()
        self.assertIn("普通单带", self.status())

    def test_second_circle_or_wrong_source_is_not_this_entrance(self):
        ctx = self._source(second=True)[0]
        p = self.open()
        self.ready(p, ctx["pocket_id"], ctx["island_ids"][0])
        self.widget(p, QPushButton, "AddIsland").click()
        self.widget(p, QComboBox, "Island2").setEditText(ctx["island_ids"][1])
        self.check(p)
        self.assertTrue(self.widget(p, QPushButton, "OpenRecipe").isHidden())
        self.widget(p, QPushButton, "RemoveIsland").click()
        self.fields(p)[0].setEditText(ctx["island_ids"][1])
        self.check(p)
        self.assertTrue(self.widget(p, QPushButton, "OpenRecipe").isHidden())

    def test_aba_inputs_hide_command_switch_and_selection_retire(self):
        ctx = self.prep()
        self.button("Preview").click()
        self.assertTrue(self.contents(), self.status())
        value = self.element(QLineEdit, "SafeZ")
        original = value.text()
        value.setText("99")
        value.setText(original)
        self.assert_empty()
        self.assertFalse(self.button("Preview").isEnabled())
        self.button("Check").click(); self.button("Preview").click()
        p = self.window._operation_form
        p.hide(); p.show()
        self.assert_empty()
        self.button("Check").click(); self.button("Preview").click()
        self.c.select_entities([ctx["pocket_id"]])
        self.window.refresh()
        self.assert_empty()
        self.assertFalse(self.button("Preview").isEnabled())
        self.entry(ctx)
        self.fill(ctx["recipe"])
        self.button("Preview").click()
        self.assertTrue(self.contents(), self.status())
        self.open()
        self.assertEqual(self.window.canvas._preview, ())

    def test_region_handoff_requires_current_verified_source_digest(self):
        ctx = self._source()[0]
        panel = self.open()
        self.ready(panel, ctx["pocket_id"], ctx["island_ids"][0])
        real = self.c.inspect_engraving_region

        def wrong(*a, **kw):
            return real(*a, **kw) | {"region_hash": "0"*64}

        with patch.object(self.c, "inspect_engraving_region", side_effect=wrong):
            self.check(panel)
        self.assertTrue(self.widget(panel, QPushButton, "OpenRecipe").isHidden())

    def test_returned_reference_or_other_stock_is_never_displayed(self):
        self.prep()
        real = self.c.preview_engraving_region_toolpath
        for kind in ("source", "stock"):
            with self.subTest(kind=kind):
                self.button("Check").click()

                def wrong(**kw):
                    page = real(**kw)
                    if kind == "source":
                        page["source"]["kind"] = "reference_read_only"
                    else:
                        page["stock"]["thickness_mm"] += 1.
                    return page

                with patch.object(self.c, "preview_engraving_region_toolpath", side_effect=wrong):
                    self.button("Preview").click()
                self.assert_empty()
                self.assertIn("未显示切段", self.status())

    def test_revision_change_while_waiting_for_next_page(self):
        ctx = self.prep()
        self.button("Preview").click()
        self.assertTrue(self.contents(), self.status())
        real = self.c.preview_engraving_region_toolpath

        def edited(**kw):
            page = real(**kw)
            self.c.move_entities(ctx["island_ids"], (.125, 0.), **self.c.guard())
            return page

        with patch.object(self.c, "preview_engraving_region_toolpath", side_effect=edited):
            self.button("Next").click()
        self.assert_empty()
        self.assertFalse(self.button("Check").isEnabled())

    def test_late_response_and_mismatched_page_clear_all_results(self):
        self.prep()
        real = self.c.preview_engraving_region_toolpath
        self.button("Preview").click()
        self.assertTrue(self.contents(), self.status())

        def wrong(**kw):
            page = real(**kw)
            self.assertIsNotNone(kw["model_hash"])
            page["scan_spans"][-1]["end_sources"] = []
            return page

        with patch.object(self.c, "preview_engraving_region_toolpath", side_effect=wrong):
            self.button("Next").click()
        self.assert_empty()
        self.assertIn("未显示切段", self.status())
        self.button("Check").click()

        def late(**kw):
            page = real(**kw)
            field = self.element(QLineEdit, "Diameter")
            value = field.text()
            field.setText("9"); field.setText(value)
            return page

        with patch.object(self.c, "preview_engraving_region_toolpath", side_effect=late):
            self.button("Preview").click()
        self.assert_empty()
        self.assertFalse(self.button("Preview").isEnabled())


if __name__ == "__main__":
    unittest.main()
