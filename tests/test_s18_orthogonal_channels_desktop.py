"""Actual read-only region command, exact MCP table, and isolated foreground marks."""

from dataclasses import replace
from math import nextafter
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton, QTableWidget, QWidget

from engraving.mcp_bridge import make_server
from engraving.relief_playback_panel import PLANAR_MENU_TITLE
import test_engraving_region_review_desktop as base
import test_s18_orthogonal_channels as core


_TOOL = "inspect_engraving_orthogonal_channels"


class S18OrthogonalChannelDesktopTests(unittest.TestCase):
    setUpClass = classmethod(base.EngravingRegionReviewDesktopTests.setUpClass.__func__)
    action = base.EngravingRegionReviewDesktopTests.action
    open = base.EngravingRegionReviewDesktopTests.open
    widget = staticmethod(base.EngravingRegionReviewDesktopTests.widget)
    ready = base.EngravingRegionReviewDesktopTests.ready
    fields = base.EngravingRegionReviewDesktopTests.fields
    polygon = base.EngravingRegionReviewDesktopTests.polygon
    check = base.EngravingRegionReviewDesktopTests.check
    text = base.EngravingRegionReviewDesktopTests.text
    state = base.EngravingRegionReviewDesktopTests.state
    add_island = base.EngravingRegionReviewDesktopTests.add_island

    def setUp(self):
        base.EngravingRegionReviewDesktopTests.setUp(self)
        self.workspace = self.folder
        self.server = make_server(self.workspace)

    def tool(self, *args, **kwargs):
        return core.OrthogonalChannelTests.tool(self, *args, **kwargs)

    def button(self, dialog, key):
        return self.widget(dialog, QPushButton, key)

    def line(self, dialog, key):
        return self.widget(dialog, QLineEdit, "Channel" + key)

    def rows(self, dialog):
        return self.widget(dialog, QTableWidget, "ChannelRows")

    def panel(self, dialog):
        return self.widget(dialog, QWidget, "ChannelPanel")

    def activate(self, dialog):
        gate = self.button(dialog, "OpenChannels")
        self.assertTrue(gate.isVisible())
        self.assertTrue(self.panel(dialog).isHidden())
        QTest.mouseClick(gate, Qt.MouseButton.LeftButton)
        self.assertFalse(self.panel(dialog).isHidden())
        pickers = [self.widget(dialog, QComboBox, "Channel" + name) for name in ("Units", "Axis")]
        self.assertEqual([field.currentData() for field in pickers], [None, None])
        self.assertTrue(all(self.line(dialog, key).text() == "" for key in ("Frame", "OriginX", "OriginY", "Diameter")))
        self.assertFalse(self.button(dialog, "RunChannels").isEnabled())

    def configure(self, dialog, origin, diameter, *, y=False):
        self.widget(dialog, QComboBox, "ChannelUnits").setCurrentIndex(1)
        self.widget(dialog, QComboBox, "ChannelAxis").setCurrentIndex(2 if y else 1)
        for key, value in dict(Frame="合成 工作坐标", OriginX=origin[0], OriginY=origin[1], Diameter=diameter).items():
            self.line(dialog, key).setText(str(value))
        self.assertTrue(self.button(dialog, "RunChannels").isEnabled())

    def blank(self, dialog):
        self.assertEqual(self.rows(dialog).rowCount(), 0)
        self.assertIsNone(self.window.canvas.orthogonal_channel_mark)
        self.assertEqual(self.text(dialog, "ChannelDetail"), "")

    def make_u(self, anchor, sign):
        def points(vertices):
            return [(anchor[0] + sign*x, anchor[1] + y) for x, y in (vertices if sign > 0 else vertices[::-1])]
        shapes = [points(ring) for ring in (core._RIM, core._U)]
        return dict(zip([self.polygon(shape) for shape in shapes], shapes, strict=True))

    def report(self, rim, island_ids, origin, diameter, *, width_axis="x"):
        assignments = [{"entity_id": rim, "role": "pocket"}]
        assignments += [{"entity_id": island, "role": "island"} for island in island_ids]
        draft = self.c.preview_engraving_intent(assignments, **self.c.guard())
        args = dict(assignments=assignments, draft_hash=draft["draft_hash"], pocket_id=rim, island_ids=island_ids,
                    **self.c.guard())
        region = self.c.inspect_engraving_region(**args)
        args.update(region_hash=region["region_hash"], frame_id="合成 工作坐标", units="mm",
                    width_axis=width_axis, origin_drawing_xy_mm=list(origin), cutter_diameter_mm=diameter)
        return args, self.tool(_TOOL, args)

    def click_row(self, dialog, index):
        rows = self.rows(dialog)
        item = rows.item(index, 0)
        rows.scrollToItem(item)
        QTest.mouseClick(rows.viewport(), Qt.MouseButton.LeftButton, pos=rows.visualItemRect(item).center())
        self.assertEqual(rows.currentRow(), index)

    def check_overlay(self, row, shapes):
        self.assertIsNotNone(self.window.canvas.orthogonal_channel_mark)
        state, bounds, walls, point = self.window.canvas.orthogonal_channel_mark
        self.assertEqual(state, row["status"])
        self.assertEqual(bounds, tuple(map(float, core.values(row["open_bounds_xy_mm"]["drawing"]))))
        expected = tuple(core.edges(shapes[w["entity_id"]])[w["edge_index"]] for w in row["walls"])
        self.assertEqual(walls, expected)
        witness = row["nominal_center_witness"]
        self.assertEqual(point, None if witness is None else tuple(map(float, core.values(witness["drawing_roundtrip_xy_mm"]))))

    def test_actual_region_u_near_mirror_far_mcp_and_precise_nonselectable_marks(self):
        for (x, y), sign in (((16.5, -12.375), 1), ((682_193.125, -532_710.75), -1)):
            with self.subTest(x=x):
                shapes = self.make_u((x, y), sign)
                rim, keep = shapes
                other = self.c.create_circle([x+4*sign, y+4], .625, **self.c.guard())["entity_id"]
                self.c.select_entities([other])
                canvas = self.window.canvas
                canvas.fit_all()
                before, items, transform = self.state(), tuple(canvas.scene().items()), canvas.transform()
                dialog = self.open()
                self.assertTrue(self.button(dialog, "OpenChannels").isHidden())
                self.ready(dialog, rim, keep)
                self.check(dialog)
                self.assertIn("正交 U 岛", self.text(dialog, "Candidate"))
                self.assertTrue(self.button(dialog, "OpenRecipe").isVisible())
                self.activate(dialog)
                origin = (x - sign*2.375, y + 1.125)
                actual = self.c.inspect_engraving_orthogonal_channels
                with patch.object(self.c, "inspect_engraving_orthogonal_channels", wraps=actual) as read:
                    self.configure(dialog, origin, 6.25)
                    read.assert_not_called()
                    args, expected = self.report(rim, [keep], origin, 6.25)
                    read.reset_mock()  # Independent registered MCP call above.
                    self.button(dialog, "RunChannels").click()
                    read.assert_called_once_with(**args)
                    ui = self.panel(dialog)
                    self.assertEqual(ui.report, expected)
                    self.assertEqual(self.rows(dialog).currentRow(), -1)
                    self.assertIsNone(canvas.orthogonal_channel_mark)
                    closed, = [row for row in expected["bands"] if row["status"] == "locally_closed"
                               and {wall["entity_id"] for wall in row["walls"]} == {keep}]
                    self.assertIn("局部无严格刀具余量", self.rows(dialog).item(closed["index"], 0).text())
                    image_before = canvas.viewport().grab().toImage()
                    self.click_row(dialog, closed["index"])
                    self.check_overlay(closed, shapes)
                    self.assertIn(keep, self.text(dialog, "ChannelDetail"))
                    self.assertNotEqual(image_before, canvas.viewport().grab().toImage())
                    # Probe the freshly shaded middle of the true strip, not an output-path line.
                    l, b, r, t = canvas.orthogonal_channel_mark[1]
                    pixel = canvas.mapFromScene(QPointF((l+r)/2, -(b+t)/2))
                    self.assertTrue(image_before.rect().contains(pixel))
                    self.assertNotEqual(image_before.pixel(pixel), canvas.viewport().grab().toImage().pixel(pixel))
                    self.assertEqual(tuple(canvas.scene().items()), items)
                    self.assertEqual(canvas.transform(), transform)
                    self.assertFalse(canvas.picking)
                    read.assert_called_once()
                self.assertEqual(self.state(), before)
                new_d = nextafter(6.25, 0)
                arg = self.line(dialog, "Diameter")
                arg.setText(str(new_d))
                self.blank(dialog)
                self.button(dialog, "RunChannels").click()
                cand = self.panel(dialog).report["bands"][closed["index"]]
                self.assertEqual(cand["status"], "candidate")
                self.click_row(dialog, cand["index"])
                self.check_overlay(cand, shapes)
                self.assertIn("不证明可驶入", self.text(dialog, "ChannelDetail"))
                dialog.close()
                self.assertIsNone(canvas.orthogonal_channel_mark)
                self.assertEqual(self.state(), before)

    def test_l_two_order_original_walls_unknown_and_no_stale_event_resurrection(self):
        outer = [(0,0),(72,0),(72,22),(47,22),(47,55),(0,55)]
        # The inner walls are 4 + 1 ULP apart in drawing coordinates. With a
        # far work origin they round to exactly 4 without collapsing the ring.
        edge = nextafter(24., float("inf"))
        a = [(8,6),(20,6),(20,17),(8,17)]
        b = [(edge,9),(35,9),(35,22.75),(edge,22.75)]
        shapes = dict(zip([self.polygon(shape) for shape in (outer,a,b)], (outer,a,b), strict=True))
        rim, first, last = shapes
        literal, controls = "<b>甲&</b>", "乙<em>\n\u202e"
        doc = self.c.document
        names = {first: literal, last: controls}
        doc.edit(replace(doc.drawing, entities=tuple(
            replace(row, id=names[row.id]) if row.id in names else row for row in doc.drawing.entities
        )))
        self.window.refresh()
        shapes = {names.get(key, key): polygon for key, polygon in shapes.items()}
        first, last = literal, controls
        origin = (-620_517., 390_214.)
        before = self.state()
        dialog = self.open()
        self.ready(dialog, rim, first)
        self.fields(dialog)[1].setCurrentIndex(self.fields(dialog)[1].findData(last))
        self.add_island(dialog, 2).setEditText(first)
        self.check(dialog)
        self.assertIn("正交 L 外框与两个矩形岛", self.text(dialog, "Candidate"))
        self.activate(dialog)
        self.configure(dialog, origin, 4.)
        go = self.button(dialog, "RunChannels")
        real = self.c.inspect_engraving_orthogonal_channels
        args, expected = self.report(rim, [last, first], origin, 4.)
        self.assertEqual(expected["island_ids"], [last, first])
        unknown, = [row for row in expected["bands"] if row["reason"] == "represented_width_crosses_diameter_threshold"]
        arg = self.line(dialog, "OriginY")

        def arrives_after_parameter_aba(**context):
            answer = real(**context)
            old = arg.text()
            arg.setText("3.125")
            arg.setText(old)
            return answer

        with patch.object(self.c, "inspect_engraving_orthogonal_channels", side_effect=arrives_after_parameter_aba):
            go.click()
            self.blank(dialog)
        with patch.object(self.c, "inspect_engraving_orthogonal_channels", wraps=real) as event:
            go.click()
            event.assert_called_once_with(**args)
        self.assertEqual(self.panel(dialog).report, expected)
        self.assertIn("未知", self.rows(dialog).item(unknown["index"], 0).text())
        self.click_row(dialog, unknown["index"])
        self.check_overlay(unknown, shapes)
        detail = self.text(dialog, "ChannelDetail")
        self.assertIn(first, detail)
        self.assertIn(r"乙<em>\n\u202e", detail)
        self.assertNotIn("\u202e", detail)
        self.assertIn("&lt;b&gt;甲&amp;&lt;/b&gt;", self.rows(dialog).item(unknown["index"], 2).toolTip())
        second = self.widget(dialog, QComboBox, "Island2")
        second.setEditText("")
        second.setEditText(first)
        self.blank(dialog)
        self.assertTrue(self.button(dialog, "OpenChannels").isHidden())
        self.assertFalse(go.isEnabled())

        self.check(dialog)
        self.activate(dialog)
        self.configure(dialog, origin, 4.)
        go.click()
        self.click_row(dialog, unknown["index"])
        self.window.showMinimized()
        self.app.processEvents()
        self.blank(dialog)
        self.window.showNormal()
        dialog.showNormal()
        self.app.processEvents()
        self.assertTrue(self.button(dialog, "OpenChannels").isHidden())
        go.clicked.emit()
        self.rows(dialog).currentCellChanged.emit(0, 0, -1, -1)
        self.blank(dialog)
        self.check(dialog)
        self.activate(dialog)
        self.configure(dialog, origin, 4.)
        go.click()
        self.click_row(dialog, unknown["index"])
        self.action(PLANAR_MENU_TITLE).trigger()
        self.blank(dialog)
        self.assertEqual(self.state(), before)

    def test_outgoing_reply_cannot_replace_or_remove_the_next_windows_marks(self):
        rim, island = self.make_u((0.0, 0.0), 1)
        origin = (0.0, 0.0)
        before = self.state()

        def fill(dialog, diameter):
            self.ready(dialog, rim, island)
            self.check(dialog)
            self.activate(dialog)
            self.configure(dialog, origin, diameter)

        old = self.open()
        fill(old, 6.25)
        actual = self.c.inspect_engraving_orthogonal_channels
        destination = {}

        def asynchronously_replaced(**params):
            answer = actual(**params)
            if not destination:
                self.action("区域边界复核…").trigger()
                new = self.window._operation_form
                destination["dialog"] = new
                fill(new, 5.)
                self.button(new, "RunChannels").click()
                self.click_row(new, 0)
                destination["mark"] = self.window.canvas.orthogonal_channel_mark
            return answer

        with patch.object(self.c, "inspect_engraving_orthogonal_channels", side_effect=asynchronously_replaced):
            self.button(old, "RunChannels").click()
        self.blank_old_table(old)
        new = destination["dialog"]
        self.assertIsNot(new, old)
        self.assertIs(self.window._operation_form, new)
        self.assertIsNotNone(destination["mark"])
        self.assertEqual(self.window.canvas.orthogonal_channel_mark, destination["mark"])
        self.assertEqual(self.panel(new).report["cutter_diameter_mm"], 5.)
        self.assertEqual(self.state(), before)

    def blank_old_table(self, dialog):
        self.assertEqual(self.rows(dialog).rowCount(), 0)
        self.assertEqual(self.text(dialog, "ChannelDetail"), "")

    def test_invalid_unbound_and_changed_revision_dont_keep_old_highlights(self):
        rim, keep = self.make_u((0., 0.), 1)
        circle = self.c.create_circle([7., 3.], 1., **self.c.guard())["entity_id"]
        oblique = self.polygon([(9,6),(11,4),(13,8)])
        dialog = self.open()
        self.ready(dialog, rim, circle)
        self.check(dialog)
        self.assertTrue(self.button(dialog, "OpenChannels").isHidden())
        self.ready(dialog, rim, oblique)
        self.check(dialog)
        self.activate(dialog)
        self.configure(dialog, [0.,0.], 4.)
        self.button(dialog, "RunChannels").click()
        self.blank(dialog)
        self.assertIn("未诊断", self.text(dialog, "ChannelStatus"))
        self.assertIn("已核对", self.text(dialog))  # Does not erase successful independent topology.
        self.ready(dialog, rim, keep)
        self.check(dialog)
        self.activate(dialog)
        self.configure(dialog, [0.,0.], 6.25)
        go = self.button(dialog, "RunChannels")
        go.click()
        self.click_row(dialog, 0)
        before = self.state()
        panel = self.panel(dialog)
        real = self.c.inspect_engraving_orthogonal_channels

        def arrives_after_hide(**context):
            result = real(**context)
            dialog.hide()
            dialog.show()
            return result

        with patch.object(self.c, "inspect_engraving_orthogonal_channels", side_effect=arrives_after_hide):
            go.click()
            self.blank(dialog)
        self.assertIsNone(panel.report)
        self.assertEqual(self.state(), before)
        self.check(dialog)
        self.activate(dialog)
        self.configure(dialog, [0.,0.], 6.25)
        go.click()
        self.click_row(dialog, 1)
        self.c.move_entities([keep], [.5, .25], **self.c.guard())
        self.blank(dialog)
        self.assertFalse(go.isEnabled())
        self.assertTrue(self.button(dialog, "OpenChannels").isHidden())
