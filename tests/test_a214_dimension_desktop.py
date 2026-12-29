"""Local handoff: real Qt forms/canvas for temporary reading versus persistent dimensions."""
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QLabel, QLineEdit, QPushButton, QSpinBox

from engraving.canvas import Canvas
from engraving.desktop import WorkbenchWindow
from engraving.dimension_display import Overlay, guide_segments
from engraving.document import WorkbenchError


class DimensionDesktopTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        ws = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.w = WorkbenchWindow(ws)
        self.w.resize(1120, 760)
        self.w.show()
        self.c = self.w.commands
        self.key = self.c.create_circle((0, 0), 5.125, **self.c.guard())["entity_id"]
        self.c.select_entities([])
        self.w.canvas.set_layout_frame((-20, -20), (20, 20))
        self.w.canvas.fit_all()
        self.app.processEvents()

        def dispose():
            if self.w._operation_form is not None:
                self.w._operation_form.reject()
            self.w.hide()
            self.w.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        self.addCleanup(dispose)

    def action(self, catalog_id):
        action = next(a for a in self.w.actions() if a.property("catalogEntryId") == catalog_id)
        self.assertTrue(action.isEnabled(), action.text())
        action.trigger()
        self.app.processEvents()
        form = self.w._operation_form
        self.assertIsNotNone(form)
        return form

    def click(self, w):
        self.assertTrue(w.isVisible() and w.isEnabled())
        QTest.mouseClick(w, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def button(self, f, name):
        return f.findChild(QDialogButtonBox).button(getattr(QDialogButtonBox.StandardButton, name))

    def preview(self, f):
        self.click(f.findChild(QPushButton, "commandPreview"))

    def select_by_mouse(self):
        view = self.w.canvas
        start = view.mapFromScene(QPointF(-7, -7))
        stop = view.mapFromScene(QPointF(7, 7))
        self.assertTrue(all(view.viewport().rect().contains(p) for p in (start, stop)))
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(view.viewport(), stop)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=stop)
        self.app.processEvents()
        self.assertEqual(self.c.document.selection, (self.key,))

    def test_mouse_read_is_transient_create_requires_preview_and_position(self):
        self.select_by_mouse()
        before, revision = self.c.document.drawing, self.c.document.revision
        read = self.action("measure.associative.read")
        self.preview(read)
        self.assertIn("5.125", read.findChild(QLabel, "measurementResult").text())
        self.click(self.button(read, "Cancel"))
        self.assertIs(self.c.document.drawing, before)
        self.assertEqual(self.c.document.revision, revision)

        form = self.action("draw.dimension.create")
        self.assertFalse(self.button(form, "Ok").isEnabled())
        self.preview(form)  # no silent (0, 0) label if user did not place one
        self.assertFalse(self.button(form, "Ok").isEnabled())
        pick = next(b for b in form.findChildren(QPushButton) if b.accessibleName() == "拾取标注位置")
        self.click(pick)
        self.assertTrue(self.w.canvas.point_picking)
        point = self.w.canvas.mapFromScene(QPointF(11, -9))
        QTest.mouseClick(self.w.canvas.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        self.assertTrue(form.isVisible())
        self.preview(form)
        self.assertTrue(self.button(form, "Ok").isEnabled())
        self.assertTrue(form.findChild(Canvas, "dimensionProof")._dimension_overlays)
        form.findChild(QSpinBox, "dimensionDecimals").setValue(1)
        self.assertFalse(self.button(form, "Ok").isEnabled())
        self.assertIs(self.c.document.drawing, before)
        self.preview(form)
        self.click(self.button(form, "Ok"))
        dim, = self.c.document.drawing.dimensions
        self.assertEqual((dim.ids, dim.kind, dim.decimals), ((self.key,), "radius", 1))
        self.assertEqual(self.w.canvas._dimension_overlays[0].text, "半径 5.1 mm")
        self.assertEqual(set(self.w.canvas.items_by_id), {self.key})
        self.assertEqual(self.c.document.drawing.entities, before.entities)
        self.c.undo(**self.c.guard())
        self.assertFalse(self.w.canvas._dimension_overlays)

    def external(self, decimals=4):
        self.c.select_entities([self.key])
        return self.c.preview_design_dimension([self.key], "create", dict(kind="diameter", anchors=[],
                    placement_mm=[7.5, 9.25], decimals=decimals, prefix="检图"), self.c.document.selection_epoch,
                    **self.c.guard())

    def test_external_tile_cannot_accept_replaced_ticket(self):
        before = self.c.document.drawing
        a = self.external()
        form = self.action("edit.dimension.review")
        self.preview(form)
        b = self.external(2)
        self.assertNotEqual(a["dimension_preview_id"], b["dimension_preview_id"])
        self.click(self.button(form, "Ok"))
        self.assertIs(self.c.document.drawing, before)
        self.click(self.button(form, "Cancel"))
        self.assertEqual(self.c.review_design_dimension_preview()["dimension_preview_id"], b["dimension_preview_id"])
        form = self.action("edit.dimension.review")
        self.preview(form)
        self.assertIn("检图", form.findChild(QLabel, "dimensionReport").text())
        self.click(self.button(form, "Ok"))
        self.assertEqual(len(self.c.document.drawing.dimensions), 1)
        with self.assertRaises(WorkbenchError):
            self.c.review_design_dimension_preview()

    def test_style_update_and_orphan_remove_are_separate_undoable_actions(self):
        p = self.external()
        self.c._confirm_design_dimension(p["dimension_preview_id"])
        form = self.action("edit.dimension.update")
        form.findChild(QLineEdit, "dimensionPrefix").setText("另注")
        self.preview(form)
        self.click(self.button(form, "Ok"))
        dimension, = self.c.document.drawing.dimensions
        self.assertEqual(dimension.prefix, "另注")
        self.assertEqual(dimension.placement_mm, (7.5, 9.25))
        drawing = self.c.document.drawing
        self.c.select_entities([])
        self.c.document.edit(replace(drawing, entities=()))
        self.w.refresh()
        self.assertEqual(self.w.canvas._dimension_overlays[0].state, "missing")
        form = self.action("edit.dimension.remove")
        self.assertEqual(form.findChild(QComboBox, "dimensionTarget").currentData(), dimension.id)
        self.preview(form)
        self.assertIn("失联", form.findChild(QLabel, "dimensionReport").text())
        self.click(self.button(form, "Ok"))
        self.assertFalse(self.c.document.drawing.dimensions)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.dimensions, (dimension,))
        self.assertFalse(self.c.document.drawing.entities)  # undo removal doesn't recreate a lost object

    def test_non_axis_distance_guide_is_parallel_without_rounding_source(self):
        a, b = (1.0, 2.0), (4.0, 6.0)
        row = Overlay("plain", "distance", "current", "5.00 mm", (4.0, 2.0), (a,b))
        segments = guide_segments(row)
        c, d = segments[1]
        self.assertAlmostEqual(d[0]-c[0], 3.0)
        self.assertAlmostEqual(d[1]-c[1], 4.0)
        self.assertEqual((segments[0][0], segments[-1][1]), (a,b))
        self.assertEqual(guide_segments(replace(row, state="missing")), ())
