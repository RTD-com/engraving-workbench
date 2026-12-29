"""Local acceptance sources for one-sheet screen proofs; no printer/file/physical assertion."""
from dataclasses import replace
import json
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from engraving.design_paint import DesignPaint, geometry_digest
from engraving.dimension_records import Dimension
from engraving.document import CamOperation, Document, Drawing, Entity, Layer, WorkbenchError
from engraving.editable_text import EditableText
from engraving.geometry import Arc, Circle, DesignPoint, Line, Polyline, Vertex
from engraving.paper_preview import MAX_OBJECTS, PaperPreviewWidget, build_paper_preview


def art():
    return Drawing(layers=(Layer("0"), Layer("marks",locked=True), Layer("hidden",off=True),
                           Layer("iced",frozen=True)),
                   entities=(Entity("edge",Line((10.,20.),(50.,40.))),
                             Entity("round",Circle((14.,22.),1.),"marks"),
                             Entity("hidden",Line((-9.,-9.),(-300.,-300.)),"hidden"),
                             Entity("iced",Circle((0.,0.),400.),"iced")))


def kind(e, rgb):
    return DesignPaint(tuple(obj.id for obj in e),geometry_digest(e),rgb,None,False,100)


class PaperPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_visible_or_exact_selection_including_visible_locked(self):
        doc = Document(art())
        doc.selection = ("round","edge")
        original = (doc.drawing,doc.selection,doc.revision,doc.selection_epoch,doc.history_status)
        all_visible = build_paper_preview(doc.drawing)
        self.assertEqual(all_visible.entity_ids, ("edge","round"))
        self.assertEqual(all_visible.model_bounds_mm,(10.,20.,50.,40.))
        selected = build_paper_preview(doc.drawing,selected_ids=doc.selection)
        self.assertEqual(selected.entity_ids, ("round","edge"))
        self.assertEqual(selected.scope,"selection")
        self.assertEqual(build_paper_preview(doc.drawing,selected_ids=("round",)).model_bounds_mm,
                         (13.,21.,15.,23.))
        self.assertEqual(original,(doc.drawing,doc.selection,doc.revision,doc.selection_epoch,doc.history_status))

    def test_empty_hidden_stale_ambiguous_selection_never_falls_back(self):
        for ids in ((), [], "edge", ("gone",), ("edge","edge"), ("edge","hidden"), ("iced",)):
            with self.subTest(ids=ids), self.assertRaises(WorkbenchError):
                build_paper_preview(art(),selected_ids=ids)
        with self.assertRaises(WorkbenchError):
            build_paper_preview(Drawing())

    def test_page_origin_y_up_to_down_ratio_and_asymmetric_margin(self):
        plan = build_paper_preview(art(),selected_ids=("edge",),page_size_mm=(80.,60.),
                                   margins_mm=(4.,2.,16.,8.),scale_denominator=2.)
        self.assertEqual(plan.paper_bounds_mm,(24.,22.,44.,32.))
        self.assertEqual(plan.project_mm(10.,20.),(24.,32.))
        self.assertEqual(plan.project_mm(50.,40.),(44.,22.))
        self.assertFalse(plan.clipped)
        report = json.loads(json.dumps(plan.as_dict(),allow_nan=False))
        self.assertEqual(report["scale_convention"],"model_mm_per_paper_mm")
        self.assertFalse(report["physical_scale_verified"])
        self.assertFalse(report["device_access"])

    def test_fixed_scale_can_clip_and_fit_requires_explicit_request(self):
        drawing = Drawing(entities=(Entity("line",Line((-30.,4.),(30.,4.))),))
        args = dict(page_size_mm=(50.,20.),margins_mm=(5.,3.,5.,3.))
        fixed = build_paper_preview(drawing,**args)
        fit = build_paper_preview(drawing,**args,fit=True)
        self.assertEqual(fixed.paper_bounds_mm,(-5.,10.,55.,10.))
        self.assertTrue(fixed.clipped)
        self.assertEqual(fixed.scale_denominator,1.)
        self.assertIn("裁切",fixed.summary())
        self.assertAlmostEqual(fit.scale_denominator,1.5)
        self.assertEqual(fit.paper_bounds_mm,(5.,10.,45.,10.))
        self.assertFalse(fit.clipped)
        # Inspect actual sheet painting: the straight source would reach x=1 without clipping.
        image = self._image(fixed)
        self.assertEqual(image.pixelColor(4,40),QColor("white"))
        self.assertTrue(any(image.pixelColor(100,y) != QColor("white") for y in range(38,43)))

    def test_fit_enlargement_and_zero_dimensional_point_no_invented_radius(self):
        drawing = Drawing(entities=(Entity("up",Line((7.,6.),(7.,8.))),))
        plan = build_paper_preview(drawing,page_size_mm=(40.,50.),margins_mm=(0,5,0,5),fit=True)
        self.assertEqual(plan.scale_denominator,.05)
        self.assertEqual(plan.paper_bounds_mm,(20.,5.,20.,45.))
        point = Drawing(entities=(Entity("pt",DesignPoint((130.,-2.))),))
        fixed = build_paper_preview(point)
        self.assertEqual(fixed.point_count,1)
        self.assertEqual(fixed.model_bounds_mm,(130.,-2.,130.,-2.))
        self.assertIn("不是实体直径",fixed.summary())
        with self.assertRaises(WorkbenchError):
            build_paper_preview(point,fit=True)

    def test_invalid_layout_and_finite_but_unrepresentable_inputs_refused(self):
        for args in (dict(page_size_mm=(True,20)),dict(page_size_mm=(0,100)),dict(margins_mm=(10,10,10)),
                     dict(page_size_mm=(210,297),margins_mm=(100,0,110,0)),
                     dict(margins_mm=(-1,0,0,0)),dict(scale_denominator=float("nan")),
                     dict(scale_denominator=0),dict(scale_denominator=1e-320),dict(fit="yes")):
            with self.subTest(args=args), self.assertRaises(WorkbenchError):
                build_paper_preview(art(),**args)

    def test_unavailable_text_is_identified_not_a_replacement_glyph(self):
        family = "A216 deliberately absent family"
        s = EditableText((0.,10.),"A1",family,None,"horizontal",9.,0.,0.)
        drawing = Drawing(entities=(Entity("text",s),))
        plan = build_paper_preview(drawing)
        self.assertEqual(plan.model_bounds_mm,(0.,1.,18.,10.))
        self.assertIn("交叉框",plan.summary())
        self.assertIn(family,plan.summary())
        self.assertEqual(plan.as_dict()["notice_count"],1)
        self.assertNotIn("A1",json.dumps(plan.as_dict()["entity_ids"]))
        self.assertIs(drawing.entities[0].geometry,s)
        self.assertEqual(s.text,"A1")

    def test_live_dimension_recomputes_without_becoming_entity_or_machine_path(self):
        source = Entity("circle",Circle((7.,9.),3.))
        dim = Dimension("measure","diameter",(source.id,),("CIRCLE",),(),(95.,12.),2,"")
        op = CamOperation("op","req","ph","sh",(source.id,),"{}")
        drawing = Drawing(entities=(source,),dimensions=(dim,),cam_operations=(op,))
        plan = build_paper_preview(drawing,page_size_mm=(80.,40.),margins_mm=(2.,2.,2.,2.))
        self.assertEqual(plan.model_bounds_mm,(4.,6.,10.,12.))
        self.assertEqual(plan.entity_ids,(source.id,))
        self.assertEqual(plan.dimension_count,1)
        self.assertIn("6.00 mm",plan._annotations[0].text)
        self.assertTrue(plan._annotations[0].guides)
        self.assertGreater(plan.content_bounds_mm[2],plan.paper_bounds_mm[2])
        self.assertTrue(plan.clipped)
        self.assertIn("toolpath",plan.as_dict()["excluded_types"])
        newer = replace(drawing,entities=(replace(source,geometry=Circle((12.,9.),5.)),))
        updated = build_paper_preview(newer,page_size_mm=(80.,40.),margins_mm=(2.,2.,2.,2.),fit=True)
        self.assertIn("10.00 mm",updated._annotations[0].text)
        self.assertIn("6.00 mm",plan._annotations[0].text)
        self.assertFalse(updated.clipped)
        self.assertLessEqual(updated.content_bounds_mm[2],78.000000001)
        self.assertGreaterEqual(updated.content_bounds_mm[0],1.999999999)
        # Sample independent screen ink in the interior of the label's bounded paper box.
        img = self._image(updated)
        u,v,w,h = updated._annotations[0].paper_rect
        self.assertTrue(any(img.pixelColor(i,j)!=QColor("white")
                            for i in range(int(u*4)+2,int((u+w)*4)-1)
                            for j in range(int(v*4)+1,int((v+h)*4)-1)))
        with self.assertRaises(WorkbenchError):
            build_paper_preview(drawing,selected_ids=(dim.id,))

    def test_hidden_partial_invalid_and_orphan_dimensions_expose_only_counts(self):
        drawing = art()
        def radius(key,prefix):
            return Dimension(key,"radius",(key,),("CIRCLE",),(),(9000.,9000.),0,prefix)
        cross = Dimension("cross","distance",("edge","round"),("LINE","CIRCLE"),("end","center"),
                          (9000.,9000.),0,"private prefix")
        # hidden source is LINE but excluded from evaluation, preceding any type comparison.
        dims = (radius("gone","deleted prefix"),radius("hidden","hidden prefix"),
                radius("edge","incompatible prefix"),cross)
        plan = build_paper_preview(replace(drawing,dimensions=dims),selected_ids=("edge",))
        report = plan.as_dict()
        self.assertEqual((report["dimensions_out_of_scope"],report["dimensions_missing"],
                          report["dimensions_invalid"],report["dimensions_included"]),(2,1,1,0))
        self.assertEqual(plan.paper_bounds_mm,plan.content_bounds_mm)
        self.assertNotIn("prefix",plan.summary()+json.dumps(report))

    def test_true_arc_and_nested_face_rendering_without_hole_fill_or_bbox_fakes(self):
        # Pixel centres in paper space: opaque shell and clear hole, arc never fills its bounds.
        outer = Entity("shell",Circle((20.,20.),15.))
        hole = Entity("void",Circle((20.,20.),5.))
        arc = Entity("arc",Arc((50.,20.),5.,0.,90.))
        drawing = Drawing(entities=(outer,hole,arc),design_paints=(kind((outer,hole),"#BB3355"),))
        plan = build_paper_preview(drawing,page_size_mm=(80.,60.),margins_mm=(0,0,0,0))
        image = self._image(plan)
        def color(x,y):
            u,v = plan.project_mm(x,y)
            return image.pixelColor(round(4*u),round(4*v))
        self.assertEqual(color(20.,20.),QColor("white"))
        self.assertEqual(color(30.,20.),QColor("#BB3355"))
        self.assertEqual(color(52.,22.),QColor("white"))
        self.assertEqual(color(6.,34.),QColor("white"))
        u,v = plan.project_mm(50.+5.*2**-.5,20.+5.*2**-.5)
        self.assertTrue(any(image.pixelColor(round(4*u)+i,round(4*v)+j)!=QColor("white")
                            for i in (-1,0,1) for j in (-1,0,1)))
        with self.assertRaises(WorkbenchError) as e:
            build_paper_preview(drawing,selected_ids=(outer.id,))
        self.assertEqual(e.exception.code,"INCOMPLETE_PAINT_SELECTION")
        with self.assertRaises(WorkbenchError) as e:
            build_paper_preview(replace(drawing,entities=(outer,replace(hole,geometry=Circle((20.,20.),4.)),arc)))
        self.assertEqual(e.exception.code,"STALE_DESIGN_PAINT")

    def test_lost_bulge_unknown_geometry_and_object_limit_refused(self):
        for g in (Polyline((Vertex(0.,0.,1e-16),Vertex(1.,0.))), object()):
            with self.subTest(g=g), self.assertRaises(WorkbenchError):
                build_paper_preview(Drawing(entities=(Entity("bad",g),)))
        many = Drawing(entities=tuple(Entity(str(i),Line((i,0.),(i,1.))) for i in range(MAX_OBJECTS+1)))
        with self.assertRaises(WorkbenchError) as e:
            build_paper_preview(many)
        self.assertEqual(e.exception.code,"TOO_COMPLEX")
        self.assertEqual(build_paper_preview(many,selected_ids=("4",)).entity_ids,("4",))

    def test_far_origin_position_and_status_report_remain_bounded(self):
        far = 2.**45
        drawing = Drawing(entities=tuple(Entity(str(i),Line((far,far+i),(far+4,far+i))) for i in range(70)))
        plan = build_paper_preview(drawing)
        report = plan.as_dict()
        self.assertEqual(plan.model_bounds_mm,(far,far,far+4,far+69))
        x,y = plan.project_mm(far,far)
        self.assertEqual(plan.project_mm(far+4,far+69),(x+4,y-69))
        self.assertEqual(report["entity_count"],70)
        self.assertEqual(len(report["entity_ids"]),64)
        self.assertTrue(report["entity_ids_truncated"])
        self.assertNotIn("_marks",report)

    def test_widget_redraw_and_clear_do_not_change_the_source(self):
        doc = Document(art())
        plan = build_paper_preview(doc.drawing)
        w = PaperPreviewWidget()
        try:
            w.resize(300,300)
            w.set_preview(plan)
            w.show()
            self.app.processEvents()
            first = w.grab().toImage()
            w.set_preview(None)
            self.app.processEvents()
            self.assertNotEqual(first,w.grab().toImage())
            self.assertEqual(doc.history_status,{"undo_steps":0,"redo_steps":0,"dirty":False})
        finally:
            w.close()
            w.deleteLater()
            self.app.sendPostedEvents(None,QEvent.Type.DeferredDelete)

    @staticmethod
    def _image(plan):
        w,h = plan.page_size_mm
        img = QImage(round(4*w),round(4*h),QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.white)
        p = QPainter(img)
        try:
            p.scale(4.,4.)
            plan._draw_sheet(p)
        finally:
            p.end()
        return img
