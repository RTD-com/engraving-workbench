"""A106 local-only synthetic acceptance. Qt offscreen is not a Windows multi-screen proof."""

from math import hypot, ulp
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from engraving.desktop import WorkbenchWindow
from engraving.view_geometry import (ANCHOR_ERROR_PX, ViewState, anchored_zoom, coordinate_text,
                                     fit_state, scroll_bounds, valid_state)


class ViewArithmeticTests(unittest.TestCase):
    def test_navigation_envelope_is_finite_even_for_a_distant_other_object(self):
        view = ViewState((1e9 + 0.125, -2e9 + 0.75), 324.0)
        self.assertTrue(valid_state(view, (800, 600)))
        left, top, right, bottom = scroll_bounds(view, (800, 600), (-1e20, -1e20, 1e20, 1e20))
        for lo, hi, center in zip((left, top), (right, bottom), view.center, strict=True):
            self.assertLess(lo, center)
            self.assertLess(center, hi)
            self.assertLessEqual((hi-lo) * view.scale, 2e8 + 0.01)
        self.assertFalse(valid_state(ViewState((1e20, 0), 1000), (800, 600)))
        self.assertIsNone(fit_state((-1e20, -1, 1e20, 1), (800, 600)))

    def test_zoom_center_is_computed_from_actual_anchor_and_format_is_not_geometry(self):
        before = ViewState((10, -20), 2)
        after = anchored_zoom(before, 4, (100, 200), (-140, -70), (800, 600))
        self.assertEqual(after, ViewState((-65, -45), 4))
        self.assertEqual(coordinate_text(-0.00000001, 2), "0.00")
        self.assertEqual(coordinate_text(12.34567, 1000), "12.3457")
        self.assertEqual(coordinate_text(float("nan"), 100), "—")


class A1ViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.window = WorkbenchWindow(self.root)
        self.window.resize(1160, 740)
        self.window.show()
        self.app.processEvents()
        self.canvas = self.window.canvas
        self.commands = self.window.commands
        self.addCleanup(self._dispose_window)

    def _dispose_window(self):
        self.window.hide()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def action(self, key):
        return next(a for a in self.window.actions() if a.property("catalogEntryId") == key)

    def snapshot(self):
        d = self.commands.document
        return (d, d.drawing, d.selection, d.selection_epoch, d.revision,
                tuple(d._history), d._index, d._saved, d.dirty, d.project_path,
                self.window.active_layer(), tuple(self.canvas._cam_paths), tuple(self.canvas._preview),
                tuple((p.name,p.read_bytes()) for p in self.root.iterdir() if p.is_file()))

    def seed(self, offset=(0.0, 0.0)):
        tx, ty = offset
        a = self.commands.create_line((tx-47.125, ty-13.25), (tx+12.5, ty+28.75),
                                      **self.commands.guard())["entity_id"]
        b = self.commands.create_circle((tx+37.25, ty-29.25), 3.25, **self.commands.guard())["entity_id"]
        self.commands.select_entities([a])
        self.assertTrue(self.canvas.fit_all())
        self.app.processEvents()
        return a, b

    def pixel(self, point):
        return self.canvas.viewportTransform().map(QPointF(point[0], -point[1]))

    def in_view(self, point):
        return self.canvas.viewport().rect().contains(self.pixel(point).toPoint())

    def assert_roundtrip(self, point):
        result = self.canvas._world_position(self.pixel(point))
        for actual, expected in zip(result, point, strict=True):
            self.assertLessEqual(abs(actual-expected), max(1e-8, 8*ulp(max(1.0, abs(expected)))), (point,result))

    def assert_anchor(self, point, pixel):
        result = self.pixel(point)
        self.assertLessEqual(hypot(result.x()-pixel.x(), result.y()-pixel.y()), ANCHOR_ERROR_PX + 1e-6)

    def test_all_fit_includes_frame_and_selection_fit_excludes_unselected_and_hidden(self):
        a, b = self.seed()
        self.commands.create_layer("other", **self.commands.guard())
        self.commands.create_circle((1200, 1400), 2, layer="other", **self.commands.guard())
        self.commands.update_layer("other", off=True, **self.commands.guard())
        self.commands.select_entities([a])
        self.canvas.set_layout_frame((-90, -70), (100, 80))
        before = self.snapshot()
        self.action("view.fit").trigger()
        for point in ((-90,-70),(100,80), (37.25,-29.25)):
            self.assertTrue(self.in_view(point))
        self.assertFalse(self.in_view((1200,1400)))
        scale = self.canvas.transform().m11()
        self.assertTrue(self.action("view.fit_selection").isEnabled())
        self.action("view.fit_selection").trigger()
        self.assertGreater(self.canvas.transform().m11(), scale)
        self.assertTrue(self.in_view((-47.125,-13.25)))
        self.assertTrue(self.in_view((12.5,28.75)))
        self.assertEqual(self.snapshot(), before)
        self.commands.select_entities([])
        self.assertFalse(self.action("view.fit_selection").isEnabled())
        old = self.canvas.view_summary()
        self.assertFalse(self.canvas.fit_selection())
        self.assertEqual(self.canvas.view_summary(), old)

    def test_negative_and_far_origin_roundtrip_anchors_and_resize(self):
        for offset in ((0.,0.), (1e9+.125,-2e9+.75)):
            with self.subTest(offset=offset):
                self.commands.new_blank_project(discard_unsaved=True, **self.commands.guard())
                self.seed(offset)
                before = self.snapshot()
                point = (offset[0]-47.125, offset[1]-13.25)
                for _ in range(3):
                    self.assert_roundtrip(point)
                    center = self.canvas._viewport_center()
                    pos = self.canvas._world_position(center)
                    self.action("view.zoom_in").trigger()
                    self.assert_anchor(pos,center)
                    self.assertEqual(self.canvas.view_summary()["last_zoom_anchor"]["kind"],"center")
                pixel = QPointF(113, 87)
                pos = self.canvas._world_position(pixel)
                wheel = QWheelEvent(pixel, QPointF(self.canvas.viewport().mapToGlobal(pixel.toPoint())),
                                    QPoint(), QPoint(0,120), Qt.MouseButton.NoButton,
                                    Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
                self.canvas.wheelEvent(wheel)
                self.assert_anchor(pos,pixel)
                self.assertEqual(self.canvas.view_summary()["last_zoom_anchor"]["kind"], "cursor")
                self.window.resize(940,620)
                self.app.processEvents()
                self.assert_roundtrip(point)
                self.action("view.redraw").trigger()
                self.assertEqual(self.snapshot(),before)
                self.window.resize(1160,740)
                self.app.processEvents()

    def test_center_zoom_and_pan_have_an_independent_previous_view(self):
        self.seed()
        self.commands.undo(**self.commands.guard())
        self.canvas.fit_all()
        before = self.snapshot()
        original = self.canvas._current_view()
        self.assertTrue(self.canvas.zoom(1.2))
        enlarged = self.canvas._current_view()
        self.assertGreater(enlarged.scale, original.scale)
        history_len = len(self.canvas._view_history)
        viewport = self.canvas.viewport()
        start = viewport.rect().center()
        end = start + QPoint(56, -23)
        world = self.canvas._world_position(QPointF(start))
        scrollbar_before = self.canvas.horizontalScrollBar().value()
        QTest.mousePress(viewport, Qt.MouseButton.MiddleButton, pos=start)
        QTest.mouseMove(viewport, end)
        QTest.mouseRelease(viewport, Qt.MouseButton.MiddleButton, pos=end)
        self.assert_anchor(world, QPointF(end))
        self.assertNotEqual(self.canvas.horizontalScrollBar().value(), scrollbar_before)
        self.assertEqual(len(self.canvas._view_history), history_len+1)
        self.action("view.previous").trigger()
        self.assertTrue(self.canvas._same_view(enlarged,self.canvas._current_view()))
        self.action("view.previous").trigger()
        self.assertTrue(self.canvas._same_view(original,self.canvas._current_view()))
        self.assertTrue(self.commands.document.can_redo)
        self.assertEqual(self.snapshot(),before)
        self.commands.new_blank_project(discard_unsaved=True, **self.commands.guard())
        self.assertFalse(self.canvas._view_history)

    def test_window_two_corners_zero_size_cancel_and_fresh_pick_ownership(self):
        self.seed()
        before = self.snapshot()
        self.action("view.window").trigger()
        V = self.canvas.viewport()
        corner1 = QPoint(V.width()-100,V.height()-100)
        corner2 = QPoint(V.width()//2,V.height()//2)
        size = self.canvas.transform().m11()
        QTest.mouseClick(V,Qt.MouseButton.LeftButton,pos=corner1)
        QTest.mouseClick(V,Qt.MouseButton.LeftButton,pos=corner1)
        self.assertTrue(self.canvas._window_view)
        self.assertIsNotNone(self.canvas._window_first)
        self.assertEqual(self.canvas.transform().m11(),size)
        QTest.mouseClick(V,Qt.MouseButton.LeftButton,pos=corner2)
        self.assertGreater(self.canvas.transform().m11(),size)
        self.assertIsNone(self.canvas._window_first)
        QTest.keyClick(self.canvas,Qt.Key.Key_Escape)
        self.assertFalse(self.canvas._window_view)
        self.assertEqual(self.snapshot(),before)

        self.action("view.window").trigger()
        QTest.mousePress(V,Qt.MouseButton.LeftButton,pos=corner2)
        self.action("draw.line.mouse").trigger()
        self.assertTrue(self.canvas.picking)
        self.assertFalse(self.canvas._window_view)
        QTest.mouseRelease(V,Qt.MouseButton.LeftButton,pos=corner2)
        self.assertTrue(self.canvas.picking)
        self.assertFalse(self.canvas._preview)
        self.assertEqual(self.commands.document.drawing,before[1])

    def test_zoom_during_active_press_preserves_tool_but_retires_old_release(self):
        self.seed()
        self.action("draw.line.mouse").trigger()
        view = self.canvas.viewport()
        old = self.snapshot()
        at = view.rect().center()
        QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=at)
        self.action("view.window").trigger()
        self.assertFalse(self.canvas._window_view)
        self.assertTrue(self.canvas.picking)
        self.action("view.zoom_in").trigger()
        self.assertTrue(self.canvas.picking)
        QTest.mouseRelease(view,Qt.MouseButton.LeftButton,pos=at)
        self.assertTrue(self.canvas.picking)
        self.assertFalse(self.canvas._preview)
        self.assertEqual(self.snapshot(),old)

    def test_unsupported_view_retains_projection_and_coordinate_feedback_is_current(self):
        self.seed()
        before, projection = self.snapshot(), self.canvas._projection()
        self.assertFalse(self.canvas._apply_view(ViewState((1e20,1e20),1000), record=True))
        self.assertEqual(self.canvas._projection(),projection)
        self.assertIn("精度",self.window.status.text())
        self.window.snap_enabled.setChecked(False)
        at = QPoint(92,138)
        self.canvas._publish_position(QPointF(at))
        self.assertIn("mm",self.window.coordinates.text())
        old = self.window.coordinates.text()
        self.assertTrue(self.canvas.zoom(1.2))
        self.assertNotEqual(self.window.coordinates.text(), old)
        self.assertIn("逻辑像素/mm",self.window.coordinates.toolTip())
        self.canvas.position_cleared.emit()
        self.assertIn("—",self.window.coordinates.text())
        self.assertEqual(self.snapshot(),before)

    def test_view_menu_entries_have_no_mcp_peers_and_redraw_keeps_active_cam(self):
        self.seed()
        for key in ("view.fit_selection", "view.window", "view.previous", "view.redraw"):
            self.assertFalse(self.window.command_catalog()["desktop"][key]["mcp"])
        # Read-only redraw does not rerender or clear existing overlays.
        self.window.open_cam_preview()
        dock = self.window._cam_dock
        self.assertIsNotNone(dock)
        before = self.snapshot()
        self.action("view.redraw").trigger()
        self.action("view.zoom_out").trigger()
        self.assertIs(self.window._cam_dock,dock)
        self.assertEqual(self.snapshot(),before)
