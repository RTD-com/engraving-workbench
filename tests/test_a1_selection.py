"""A-107 local acceptance: bounded overlap, ordered selection and raw object colour."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton, QSpinBox
from pydantic import ValidationError

from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.mcp_bridge import SelectionCandidateQuery
from engraving.selection_candidates import MAX_CANDIDATES


class A107SelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory()))
        self.w = WorkbenchWindow(self.workspace)
        self.c, self.canvas = self.w.commands, self.w.canvas
        self.w.show()
        self.focus_canvas()
        self.addCleanup(self.dispose)

    def dispose(self):
        if self.w._operation_form is not None:
            self.w._operation_form.reject()
        self.w.hide()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def focus_canvas(self):
        self.app.setActiveWindow(self.w)
        self.canvas.setFocus()
        self.app.processEvents()

    def action(self, entry):
        return next(a for a in self.w.actions() if a.property("catalogEntryId") == entry)

    def point(self, x, y):
        p = self.canvas.mapFromScene(QPointF(x, -y))
        self.assertTrue(self.canvas.viewport().rect().contains(p), p)
        return p

    def immutable(self):
        d = self.c.document
        return (d, d.drawing, d.revision, d.dirty, tuple(d._history), d._index,
                d.project_path, list(self.workspace.iterdir()))

    def circle(self, center, layer="0"):
        return self.c.create_circle(center, 3, layer=layer, **self.c.guard())["entity_id"]

    def area(self, first, second, modifier=Qt.KeyboardModifier.NoModifier):
        self.focus_canvas()
        a, b = self.point(*first), self.point(*second)
        view = self.canvas.viewport()
        QTest.mousePress(view, Qt.MouseButton.LeftButton, modifier, a)
        QTest.mouseMove(view, b)
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, modifier, b)

    def area_fixture(self, x=0, y=0):
        a = self.circle((x, y))
        b = self.c.create_line((x-17, y+9), (x+17, y+9), **self.c.guard())["entity_id"]
        outside = self.circle((x+26, y))
        self.canvas.set_layout_frame((x-38, y-22), (x+38, y+23))
        self.canvas.fit_all()
        self.app.processEvents()
        return a, b, outside

    def overlap_fixture(self, x=0, y=0):
        for layer in ("raw", "bylayer", "locked", "hidden", "frozen"):
            self.c.create_layer(layer, 7, **self.c.guard())
        ids = [self.circle((x,y), layer) for layer in ("raw","bylayer","locked","hidden","frozen")]
        self.c.set_entity_style([ids[0]], color=7, **self.c.guard())
        self.c.update_layer("locked", locked=True, **self.c.guard())
        self.c.update_layer("hidden", off=True, **self.c.guard())
        self.c.update_layer("frozen", frozen=True, **self.c.guard())
        outside = self.circle((x+24,y+4))
        self.canvas.fit_all()
        self.app.processEvents()
        return ids, outside

    def open_panel(self):
        self.action("selection.candidates").trigger()
        self.app.processEvents()
        dialog = self.w._operation_form
        self.combo(dialog, "Scope", "drawing")
        return dialog

    @staticmethod
    def widget(dialog, typ, suffix):
        return dialog.findChild(typ, "selectionCandidates" + suffix)

    def combo(self, dialog, suffix, choice):
        w = self.widget(dialog, QComboBox, suffix)
        i = w.findData(choice)
        self.assertGreaterEqual(i, 0)
        w.setCurrentIndex(i)

    def button(self, dialog, suffix):
        return self.widget(dialog, QPushButton, suffix)

    def prepare(self, dialog):
        self.button(dialog, "Prepare").click()
        return next(
            child for child in dialog.children() if child.objectName() == "selectionCandidatesReview")

    def click_overlap(self, dialog, where):
        self.button(dialog, "PickOverlap").click()
        self.assertTrue(self.canvas.picking)
        self.assertFalse(dialog.isVisible())
        self.focus_canvas()
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, pos=self.point(*where))
        self.app.processEvents()
        self.assertFalse(self.canvas.picking)
        self.assertTrue(dialog.isVisible())

    def query(self, query):
        return self.c.query_selection_candidates(query, **self.c.guard())

    def mode(self, snap, ids, mode):
        return self.c._confirm_selection_candidates_mode(snap["query"], ids, snap["candidate_hash"],
                                                         snap["document_id"], snap["revision"],
                                                         snap["selection_epoch"], mode=mode)

    def test_native_directions_and_ctrl_compatibility_at_far_origin(self):
        x,y = 536000.125,-312000.75
        a,b,outside = self.area_fixture(x,y)
        before = self.immutable()
        self.area((x-10,y+16),(x+10,y-12))
        self.assertEqual(self.c.document.selection, (a,))
        self.area((x+10,y+16),(x-10,y-12))
        self.assertEqual(self.c.document.selection, (a,b))
        self.c.select_entities([outside])
        self.area((x+10,y+16),(x-10,y-12),Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.c.document.selection, (a,outside))
        self.assertEqual(self.immutable(), before)

    def test_shift_point_and_directional_box_add_never_toggle_existing(self):
        a,b,outside = self.area_fixture()
        self.c.select_entities([outside])
        before = self.immutable()
        shift = Qt.KeyboardModifier.ShiftModifier
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, shift, self.point(3,0))
        self.assertEqual(self.c.document.selection,(a,outside))
        epoch = self.c.document.selection_epoch
        QTest.mouseClick(self.canvas.viewport(), Qt.MouseButton.LeftButton, shift, self.point(3,0))
        self.assertEqual(self.c.document.selection_epoch,epoch)
        self.area((10,16),(-10,-12),shift)
        self.assertEqual(self.c.document.selection,(a,b,outside))
        self.assertEqual(self.immutable(),before)

    def test_shift_old_release_after_selection_aba_or_projection_change(self):
        a,b,outside = self.area_fixture()
        self.c.select_entities([outside])
        before = self.immutable()
        shift = Qt.KeyboardModifier.ShiftModifier
        view = self.canvas.viewport()
        start,end = self.point(10,16),self.point(-10,-12)
        QTest.mousePress(view, Qt.MouseButton.LeftButton, shift, start)
        self.c.select_entities([a])
        self.c.select_entities([outside])
        epoch = self.c.document.selection_epoch
        QTest.mouseMove(view,end)
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, shift,end)
        self.assertEqual(self.c.document.selection_epoch,epoch)
        QTest.mousePress(view, Qt.MouseButton.LeftButton, shift,start)
        self.canvas.zoom(1.15)
        QTest.mouseRelease(view,Qt.MouseButton.LeftButton,shift,end)
        self.assertEqual(self.c.document.selection,(outside,))
        self.assertEqual(self.immutable(),before)

    def test_overlap_mouse_limits_candidate_ids_and_preserves_reference_lock(self):
        x,y = -12000.5,26000.75
        (a,b,lock,hidden,frozen),outside = self.overlap_fixture(x,y)
        self.c.select_entities([outside,lock])
        before = self.immutable()
        dialog = self.open_panel()
        self.click_overlap(dialog,(x+3,y))
        review = self.prepare(dialog)
        rows = review.page["candidates"]
        self.assertEqual([row["entity_id"] for row in rows],[a,b,lock])
        self.assertEqual(review.page["query"]["entity_ids"],[a,b,lock])
        self.assertFalse(review.rows.cellWidget(2,0).isEnabled())
        self.assertFalse(review.confirm.isEnabled())
        self.assertEqual(self.c.document.selection,(outside,lock))
        review.rows.cellWidget(1,0).click()
        review.confirm.click()
        self.assertEqual(self.c.document.selection,(b,))
        self.assertEqual(self.immutable(),before)

    def test_empty_stroke_hit_not_expanded_to_full_drawing(self):
        ids,outside = self.overlap_fixture()
        self.c.select_entities([outside])
        dialog = self.open_panel()
        self.click_overlap(dialog,(0,0))  # Circle interior, not the outline.
        review = self.prepare(dialog)
        self.assertEqual(review.page["query"]["entity_ids"],[])
        self.assertEqual(review.page["total"],0)
        self.assertFalse(review.confirm.isEnabled())
        self.assertEqual(self.c.document.selection,(outside,))
        self.button(dialog,"ClearOverlap").click()
        review = self.prepare(dialog)
        self.assertEqual(review.page["total"],4)

    def test_color_filter_raw_not_display_and_strict_empty_id_list(self):
        (a,b,lock,hidden,frozen),outside = self.overlap_fixture()
        q = {"scope":"drawing","entity_ids":[a,b],"entity_type":"CIRCLE","color":7}
        before = self.immutable()
        snap = self.query(q)
        self.assertEqual([row["entity_id"] for row in snap["candidates"]],[a])
        self.assertEqual(snap["candidates"][0]["color"],7)
        inherited = self.query(q | {"color":256})
        self.assertEqual([row["entity_id"] for row in inherited["candidates"]],[b])
        self.assertEqual(self.query(q | {"entity_ids":[]})["total"],0)
        model = SelectionCandidateQuery.model_validate(q)
        self.assertEqual(model.model_dump(exclude_none=True,exclude_unset=True),q)
        for bad in ({"color":True},{"color":-1},{"color":257},{"entity_ids":[a,a]},
                    {"entity_ids":[True]},{"entity_ids":[str(i) for i in range(MAX_CANDIDATES+1)]}):
            with self.assertRaises(WorkbenchError):
                self.query(q | bad)
        with self.assertRaises(ValidationError):
            SelectionCandidateQuery.model_validate(q | {"color":True})
        self.assertEqual(self.immutable(),before)

    def test_explicit_add_remove_order_noop_and_stale_aba(self):
        (a,b,lock,hidden,frozen),outside = self.overlap_fixture()
        self.c.select_entities([outside,lock])
        q={"scope":"drawing","entity_ids":[b,a]}
        before=self.immutable()
        snap=self.query(q)
        self.assertEqual(self.mode(snap,[b,a],"add")["entity_ids"],[outside,lock,b,a])
        current = self.query(q)
        epoch = self.c.document.selection_epoch
        self.assertFalse(self.mode(current,[a],"add")["changed"])
        self.assertEqual(self.c.document.selection_epoch,epoch)
        self.c.select_entities([outside])
        self.c.select_entities([outside,lock,b,a])
        with self.assertRaises(WorkbenchError) as error:
            self.mode(current,[b],"remove")
        self.assertEqual(error.exception.code,"STALE_SELECTION")
        self.assertEqual(self.mode(self.query(q),[b],"remove")["entity_ids"],[outside,lock,a])
        self.assertEqual(self.immutable(),before)

    def test_panel_color_page_check_and_add_remove_are_explicit(self):
        (a,b,lock,hidden,frozen),outside = self.overlap_fixture()
        self.c.select_entities([outside])
        dialog=self.open_panel()
        self.widget(dialog,QSpinBox,"Color").setValue(7)
        self.combo(dialog,"Mode","add")
        review=self.prepare(dialog)
        self.assertEqual(review.page["total"],1)
        review.all_page.click()
        self.assertTrue(review.confirm.isEnabled())
        review.none_page.click()
        self.assertFalse(review.confirm.isEnabled())
        review.all_page.click()
        self.assertEqual(self.c.document.selection,(outside,))
        review.confirm.click()
        self.assertEqual(self.c.document.selection,(outside,a))
        dialog=self.open_panel()
        self.widget(dialog,QSpinBox,"Color").setValue(7)
        self.combo(dialog,"Mode","remove")
        review=self.prepare(dialog)
        review.all_page.click()
        review.confirm.click()
        self.assertEqual(self.c.document.selection,(outside,))

    def test_old_overlap_release_cannot_fill_later_tool(self):
        ids,outside=self.overlap_fixture()
        self.c.select_entities([outside])
        dialog=self.open_panel()
        self.button(dialog,"PickOverlap").click()
        view=self.canvas.viewport()
        pos=self.point(3,0)
        QTest.mousePress(view,Qt.MouseButton.LeftButton,pos=pos)
        self.action("draw.circle.mouse").trigger()
        self.assertTrue(self.canvas.picking)
        QTest.mouseRelease(view,Qt.MouseButton.LeftButton,pos=pos)
        self.assertTrue(self.canvas.picking)
        self.assertFalse(self.canvas.selection_candidate_marks)
        self.assertEqual(self.c.document.selection,(outside,))
        self.action("selection.cancel_or_clear").trigger()
        self.assertFalse(self.canvas.picking)
