"""A-108 synthetic acceptance cases for local execution."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QPushButton

from engraving.desktop import WorkbenchWindow
from engraving.geometry import Line, Polyline
from engraving.precision import parse_point_entry, resolve_mouse_snap


class PointEntryTests(unittest.TestCase):
    def test_decimal_expressions_keep_exact_offsets_and_cardinal_angles(self):
        self.assertEqual(parse_point_entry("0.3-0.2-0.1,1/3*3"), (0, 1))
        self.assertEqual(parse_point_entry("@0.1+0.2-0.3,2", (100, 100)), (100, 102))
        self.assertEqual(parse_point_entry("~10,(0.1+0.2)*300", (100, 100)), (100, 110))
        self.assertEqual(parse_point_entry("~10,-(0.1+0.2)*300", (100, 100)), (100, 90))
        self.assertLess(parse_point_entry("~10,-1e-15", (0, 0))[1], 0)

    def test_nonzero_input_must_not_underflow_to_zero(self):
        for text in ("1e-999,2", "@1e-300*1e-300,3", "1e-300/1e300,4", "~5e-324,1"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_point_entry(text, (0, 0))
        self.assertEqual(parse_point_entry("0e-999,0/3"), (0, 0))

    def test_absolute_relative_polar_arithmetic_and_exact_cardinals(self):
        cases = (
            ("-1.25，3.125e1", None, (-1.25, 31.25)),
            ("(5+3)*2,10/4", None, (16, 2.5)),
            ("@2.5,-(4-1)", (-12, 6), (-9.5, 3)),
            ("~4,0", (2, 3), (6, 3)), ("~4,90", (2, 3), (2, 7)),
            ("~4,180", (2, 3), (-2, 3)), ("~4,-90", (2, 3), (2, -1)),
            ("~-4,270", (2, 3), (2, 7)),
            ("@.25,.5", (1e9, -1e9), (1e9 + .25, -1e9 + .5)),
        )
        for text, anchor, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(parse_point_entry(text, anchor), expected)

    def test_rejects_missing_base_nonfinite_invalid_expressions_and_precision_loss(self):
        cases = (
            ("", None), ("7", None), ("1,2,3", None), ("@4,5", None), ("~4,90", None),
            ("nan,0", None), ("inf,0", None), ("1e300*1e300,0", None), ("1/0,0", None),
            ("2**8,0", None), ("2//1,0", None), ("(1).real,0", None), ("abs(3),0", None),
            ("name,0", None), ("0x10,0", None), ("1+" * 35 + "1,0", None),
            ("1+" * 81 + "1,0", None), ("@1e-15,0", (1e9, 0)),
            ("@1e308,0", (1e308, 0)), ("@4,5", (float("nan"), 0)),
        )
        for text, anchor in cases:
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_point_entry(text, anchor)

    def test_orthogonal_is_exact_and_does_not_fabricate_an_off_axis_feature(self):
        hit = {"kind": "endpoint", "entity_id": "edge", "point_mm": [10, 1], "distance_mm": .25}
        self.assertIs(resolve_mouse_snap((10, .75), hit), hit)
        self.assertEqual(resolve_mouse_snap((10, .75), hit, (0, 0)),
                         {"kind": "orthogonal", "orthogonal_axis": "horizontal", "point_mm": [10, 0]})
        on_axis = {**hit, "point_mm": [10, 0]}
        self.assertEqual(resolve_mouse_snap((10, .25), on_axis, (0, 0)),
                         {**on_axis, "orthogonal_axis": "horizontal"})
        self.assertEqual(resolve_mouse_snap((2, 5), None, (0, 0))["point_mm"], [0, 5])
        self.assertEqual(resolve_mouse_snap((4, -4), None, (0, 0))["point_mm"], [4, 0])


class SnapWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.w = WorkbenchWindow(directory)
        self.w.resize(1120, 720)
        self.w.show()
        self.app.processEvents()
        self.c = self.w.commands
        self.canvas = self.w.canvas
        self.addCleanup(self.dispose)

    def dispose(self):
        self.w.hide()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def set_view(self):
        self.canvas.resetTransform()
        self.canvas.scale(8, 8)
        self.canvas.centerOn(QPointF(0, 0))
        self.app.processEvents()

    def action(self, title):
        next(a for a in self.w.actions() if a.text() == title).trigger()
        self.app.processEvents()

    def at(self, x, y):
        p = self.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(self.canvas.viewport().rect().contains(p))
        return p

    def move(self, x, y):
        # The QWidget overload can move the system cursor without delivering
        # MouseMove on a non-interactive Windows desktop. Route via Qt's window.
        position = self.canvas.viewport().mapTo(self.w, self.at(x, y))
        QTest.mouseMove(self.w.windowHandle(), position)
        self.app.processEvents()
        return self.canvas.capture_feedback()

    def click(self, x, y):
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=self.at(x, y))
        self.app.processEvents()

    def button(self, name):
        return next(b for b in self.w.findChildren(QPushButton, name) if b.isVisible())

    def enter(self, value):
        with patch.object(QInputDialog, "getText", return_value=(value, True)) as request:
            self.button("enterCanvasPoint").click()
        request.assert_called_once()
        self.app.processEvents()

    def line(self, a, b, **opts):
        return self.c.create_line(a, b, **opts, **self.c.guard())["entity_id"]

    def test_capture_feedback_matches_nearest_feature_at_actual_mouse_release(self):
        c = self.c
        c.create_layer("hidden", **c.guard())
        c.create_layer("reference", **c.guard())
        self.line((-12, -10), (-9, -11), layer="hidden")
        edge = self.line((-12, -10), (-4, -10), layer="reference")
        c.update_layer("hidden", off=True, **c.guard())
        c.update_layer("reference", locked=True, **c.guard())
        circle = c.create_circle((16, 9), 2, **c.guard())["entity_id"]
        v = self.line((4, -7), (4, 8))
        h = self.line((-2, 1), (13, 1))
        c.select_entities([circle, edge])
        selection = c.document.selection
        self.w.intersection_enabled.setChecked(True)
        self.set_view()
        cases = (
            ((-11.75, -10.125), (-12, -10), "endpoint", "端点", {edge}),
            ((-8, -9.75), (-8, -10), "midpoint", "中点", {edge}),
            ((16.125, 9.125), (16, 9), "center", "圆心", {circle}),
            ((4, 1), (4, 1), "intersection", "交点", {v, h}),
        )
        for mouse, target, kind, caption, ids in cases:
            with self.subTest(kind=kind):
                self.action("鼠标画直线")
                self.enter("-25,-20")
                before = c.get_document()
                hit = self.move(*mouse)
                self.assertEqual(hit["kind"], kind)
                self.assertEqual(tuple(hit["point_mm"]), target)
                self.assertEqual(set(hit.get("entity_ids") or [hit["entity_id"]]), ids)
                self.assertIn(caption, self.w.capture_label.text())
                for key in ids:
                    self.assertIn(key, self.w.capture_label.toolTip())
                raw = self.canvas._world_position(QPointF(self.at(*mouse)))
                public = c.snap_point(c.document.id, raw, 8 / self.canvas.transform().m11(),
                                      ["endpoint", "midpoint", "center", "intersection"])["hit"]
                self.assertEqual(tuple(public["point_mm"]), target)
                self.assertEqual(c.get_document(), before)
                self.assertEqual(c.document.selection, selection)
                self.click(*mouse)
                self.assertEqual(c.document.drawing.entities[-1].geometry, Line((-25, -20), target))
                self.assertEqual(c.document.revision, before["revision"] + 1)
                self.assertIsNone(self.canvas.capture_feedback())
                c.undo(**c.guard())
                c.select_entities(list(selection))

    def test_disable_feature_snap_clears_label_and_stale_release_then_free_point_commits(self):
        self.line((4, 4), (10, 4))
        self.set_view()
        self.action("鼠标画直线")
        self.enter("-3,-4")
        hit = self.move(4.25, 4.125)
        self.assertEqual(hit["kind"], "endpoint")
        before = self.c.guard()
        viewport, where = self.canvas.viewport(), self.at(4.25, 4.125)
        actual = self.canvas._world_position(QPointF(where))
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=where)
        self.w.snap_enabled.setChecked(False)
        self.assertIsNone(self.canvas._snap_marker)
        self.assertIsNone(self.canvas.capture_feedback())
        self.assertIn("等待点", self.w.capture_label.text())
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=where)
        self.assertEqual(self.c.guard(), before)
        self.assertTrue(self.canvas.picking)
        self.move(5, 6)
        hit = self.move(4.25, 4.125)
        self.assertEqual(hit["kind"], "free")
        self.assertEqual(tuple(hit["point_mm"]), actual)
        self.assertNotIn("参考", self.w.capture_label.text())
        self.click(4.25, 4.125)
        self.assertEqual(self.c.document.drawing.entities[-1].geometry, Line((-3, -4), actual))

    def test_orthogonal_retains_on_axis_feature_and_rejects_near_off_axis_one(self):
        on = self.line((8, 0), (9, -3))
        self.line((12, 1), (15, 2))
        self.set_view()
        self.w.orthogonal_enabled.setChecked(True)
        self.action("鼠标画直线")
        self.enter("0,0")
        hit = self.move(8, .25)
        self.assertEqual((hit["kind"], hit["entity_id"], hit["orthogonal_axis"]), ("endpoint", on, "horizontal"))
        self.assertIn("水平", self.w.capture_label.text())
        actual = self.canvas._world_position(QPointF(self.at(12, 1)))
        hit = self.move(12, 1)
        self.assertEqual(hit, {"kind": "orthogonal", "orthogonal_axis": "horizontal", "point_mm": [actual[0], 0]})
        self.assertNotIn("参考", self.w.capture_label.text())
        self.w.snap_enabled.setChecked(False)
        vertical = self.canvas._world_position(QPointF(self.at(2, 7)))
        self.assertEqual(self.move(2, 7)["point_mm"], [0, vertical[1]])
        self.click(12, 1)
        self.assertEqual(self.c.document.drawing.entities[-1].geometry, Line((0, 0), (actual[0], 0)))

    def test_rejected_offset_keeps_start_for_corrected_polar_entry_and_undo(self):
        self.action("鼠标画直线")
        self.enter("100,100")
        before = self.c.guard()
        with patch.object(self.w, "show_error") as error:
            self.enter("@1e-999,3")
        self.assertEqual(self.c.guard(), before)
        self.assertEqual(error.call_args.args[0].code, "INVALID_ARGUMENT")
        self.assertTrue(self.canvas.picking)
        self.enter("~10,(0.1+0.2)*300")
        self.assertEqual(self.c.document.drawing.entities[-1].geometry, Line((100, 100), (100, 110)))
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.entities, ())

    def test_exact_typed_point_beats_both_feature_snap_and_orthogonal(self):
        self.line((2.01, 3.01), (10, 10))
        self.set_view()
        self.w.orthogonal_enabled.setChecked(True)
        self.action("鼠标画直线")
        before = self.c.document.revision
        self.enter("-1,-2")
        with patch.object(self.c, "snap_point", side_effect=AssertionError("typed points do not snap")):
            self.enter("@3,5")
        self.assertEqual(self.c.document.drawing.entities[-1].geometry, Line((-1, -2), (2, 3)))
        self.assertEqual(self.c.document.revision, before + 1)

    def test_rectangle_has_unconstrained_diagonal_even_with_orthogonal_preference(self):
        self.set_view()
        self.w.orthogonal_enabled.setChecked(True)
        self.w.snap_enabled.setChecked(False)
        self.action("鼠标画矩形")
        self.enter("-1,-2")
        expected = self.canvas._world_position(QPointF(self.at(5, 7)))
        self.assertEqual(self.move(5, 7)["kind"], "free")
        self.click(5, 7)
        geom = self.c.document.drawing.entities[-1].geometry
        self.assertIsInstance(geom, Polyline)
        self.assertTrue(geom.closed)
        self.assertIn(expected, tuple(v.xy for v in geom.vertices))

    def test_polyline_mixed_typed_and_mouse_points_one_edit_and_undo(self):
        self.set_view()
        self.w.snap_enabled.setChecked(False)
        self.action("连续多段线")
        original = self.c.get_document()
        self.enter("-5,-4")
        expected = self.canvas._world_position(QPointF(self.at(2, 3)))
        self.click(2, 3)
        self.enter("~4,90")
        self.button("finishCanvasDrawing").click()
        geom = self.c.document.drawing.entities[-1].geometry
        self.assertEqual(tuple(v.xy for v in geom.vertices),
                         ((-5, -4), expected, (expected[0], expected[1] + 4)))
        self.assertEqual(self.c.document.revision, original["revision"] + 1)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.entities, ())

    def test_modal_cancel_invalid_input_and_stale_return_preserve_the_right_tool(self):
        self.set_view()
        self.action("鼠标画直线")
        before = self.c.guard()
        with patch.object(QInputDialog, "getText", return_value=("1,2", False)):
            self.button("enterCanvasPoint").click()
        self.assertEqual(self.c.guard(), before)
        self.assertTrue(self.canvas.picking)
        with patch.object(self.w, "show_error") as error:
            self.enter("@1,2")
        self.assertEqual(error.call_args.args[0].code, "INVALID_ARGUMENT")
        self.assertEqual(self.c.guard(), before)
        old = self.button("enterCanvasPoint")

        def switch(*args, **kwargs):
            next(a for a in self.w.actions() if a.text() == "鼠标画圆").trigger()
            return "24,25", True

        with patch.object(QInputDialog, "getText", side_effect=switch):
            old.click()
        self.assertIn("圆", self.w.status.text())
        self.assertEqual(self.c.guard(), before)
        with patch.object(QInputDialog, "getText", side_effect=AssertionError("retired button must not reopen")):
            old.clicked.emit()
        self.app.processEvents()
        self.enter("2,3")
        self.enter("~5,0")
        self.assertEqual(self.c.document.drawing.entities[-1].geometry.center, (2, 3))
        self.assertEqual(self.c.document.drawing.entities[-1].geometry.radius, 5)

    def test_snap_query_that_disables_itself_cannot_republish_stale_hit(self):
        edge = self.line((4, 3), (8, 3))
        self.set_view()
        self.action("鼠标画直线")
        before = self.c.guard()

        def stale(*args):
            self.w.snap_enabled.setChecked(False)
            return {"hit": {"kind": "endpoint", "entity_id": edge, "point_mm": [4, 3], "distance_mm": 0}}

        with patch.object(self.c, "snap_point", side_effect=stale):
            self.canvas._point_feedback((4, 3))
        self.app.processEvents()
        self.assertIsNone(self.canvas.capture_feedback())
        self.assertIsNone(self.canvas._snap_marker)
        self.assertNotIn(edge, self.w.capture_label.toolTip())
        self.assertEqual(self.c.guard(), before)
        self.assertTrue(self.canvas.picking)
        self.w.snap_enabled.setChecked(True)
        self.assertEqual(self.move(4.25, 3)["entity_id"], edge)


if __name__ == "__main__":
    unittest.main()
