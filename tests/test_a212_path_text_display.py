"""Local-only acceptance: real Qt outlines; synthetic faces exercise uncommon outcomes."""
from dataclasses import replace
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF
from PySide6.QtGui import QPainterPath
from PySide6.QtWidgets import QApplication
from engraving import path_text_display as render
from engraving.editable_text import EditableText
from engraving.geometry import Line
from engraving.path_text import bind_text
from outline_support import OutlineTestCase


def label(family="A212 deliberately not installed",text="AB",*,size=10,spacing=2,
          baseline=None,reverse=False,fallback=None):
    plain = EditableText((100,300),text,family,fallback,"horizontal",size,spacing,0)
    baseline = baseline or Line((12.,7.),(186.,7.))
    return bind_text(plain,"label-guide",baseline,dict(distance_mm=1,offset_mm=0,alignment="start",
                                                       reverse=reverse,orientation="tangent"))


def box_glyph(master,family,budget):
    # Deliberately different glyph coordinate origin from workpiece anchor.
    h=master.height_mm
    q=QPainterPath()
    q.addRect(QRectF(.2*h,.3*h,.4*h,.5*h))
    return q


def signed(ring):
    return sum(a.x*b.y-b.x*a.y for a,b in ring.segments())


class MockInkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def face(self,shape):
        self.enterContext(patch.object(render,"_shape",shape))
        db=self.enterContext(patch.object(render,"QFontDatabase"))
        db.families.return_value=["Synthetic","Alternate"]

    def test_same_face_whole_string_when_last_glyph_missing_in_primary(self):
        attempts=[]
        def stub(probe,family,budget):
            attempts.append((probe.text,family))
            if probe.text=="竹" and family=="Synthetic":
                raise render._Unavailable("missing_glyph","缺字",(ord("竹"),))
            return box_glyph(probe,family,budget)
        self.face(stub)
        d=render.render_path_text(label("Synthetic","9竹",fallback="Alternate"))
        self.assertEqual(d.report["status"],"substituted")
        self.assertEqual(d.report["used_family"],"Alternate")
        self.assertEqual(d.report["attempts"][0]["missing_codepoints"],["U+7AF9"])
        self.assertEqual(attempts,[("9","Synthetic"),("竹","Synthetic"),("9","Alternate"),("竹","Alternate")])
        self.assertEqual(d.report["license_status"],"not_checked")

    def test_missing_faces_and_complex_script_never_make_copy_of_placeholder(self):
        self.face(box_glyph)
        for source, status in ((label(), "missing_font"),
                               (label("Synthetic","e\N{COMBINING ACUTE ACCENT}"), "unsupported_layout"),
                               (label("Synthetic","A\u200dB"), "unsupported_layout")):
            with self.subTest(s=status):
                shown=render.render_path_text(source)
                self.assertEqual(shown.report["status"],status)
                self.assertFalse(shown.path.isEmpty())
                self.assertIsNone(shown.report["ink_sha256"])
                with self.assertRaises(ValueError):
                    render.outline_copies(source)

    def test_non_gui_thread_and_scene_budget_do_not_request_a_font_face(self):
        with patch.object(render,"QFontDatabase") as db, patch.object(render,"QThread") as thread:
            thread.currentThread.return_value=object()
            obj=label()
            self.assertEqual(render.render_path_text(obj).report["status"],"unavailable")
            self.assertEqual(render.render_path_text(obj,available_elements=0).report["status"],"display_limit")
            db.families.assert_not_called()

    def test_touching_conservative_ink_boxes_block_copy_but_preserve_review(self):
        def full(master,family,budget):
            h=master.height_mm
            p=QPainterPath()
            p.addRect(QRectF(0,0,h,h))
            return p
        self.face(full)
        source=label("Synthetic",spacing=0)
        d=render.render_path_text(source)
        self.assertEqual(d.report["collision_status"],"ink_boxes_may_touch")
        self.assertEqual(d.report["collision_indices"],[0,1])
        self.assertEqual(d.report["used_family"],"Synthetic")
        with self.assertRaises(ValueError):
            render.outline_copies(source)

    def test_retains_separate_outer_and_hole_paths_and_original_order(self):
        def shell(probe,family,budget):
            q=box_glyph(probe,family,budget)
            hole=QPainterPath()
            h=probe.height_mm
            hole.addRect(QRectF(.3*h,.4*h,.2*h,.2*h))
            q.addPath(hole.toReversed())
            return q
        self.face(shell)
        obj=label("Synthetic","A8")
        d=render.render_path_text(obj)
        rings,report=render.outline_copies(obj)
        self.assertEqual(len(rings),4)
        self.assertEqual(report["copy_ring_count"],4)
        self.assertEqual(report["copy_vertex_count"],16)
        self.assertTrue(all(r.closed and len(r.vertices)==4 for r in rings))
        self.assertLess(signed(rings[0])*signed(rings[1]),0)
        self.assertEqual(report["ink_sha256"],d.report["ink_sha256"])
        self.assertFalse(report["topology_verified"])
        rev=label("Synthetic","A8",reverse=True)
        _,changed=render.outline_copies(rev)
        self.assertNotEqual(changed["copy_sha256"],report["copy_sha256"])
        self.assertEqual(obj.text,rev.text)
        self.assertEqual(obj.baseline_id,"label-guide")

    def test_no_automatic_closure_or_repair_of_degenerate_contours(self):
        for vertices in (((0,0),(2,0),(1,1)), ((0,0),(1,0),(2,0),(0,0)),
                         ((0,0),(1,0),(1,1),(1,0),(0,0))):
            p=QPainterPath()
            p.moveTo(*vertices[0])
            for xy in vertices[1:]:
                p.lineTo(*xy)
            with self.subTest(vertices=vertices), self.assertRaises(ValueError):
                tuple(render._subpaths(p,.005,100))

    def test_bounded_subdivision_of_cubic_uses_mm_and_does_not_join_subpaths(self):
        p=QPainterPath()
        p.moveTo(0,0)
        p.cubicTo(0,10,10,10,10,0)
        p.lineTo(0,0)
        ring,=tuple(render._subpaths(p,.003,1000))
        self.assertTrue(ring.closed)
        self.assertGreater(len(ring.vertices),8)
        self.assertAlmostEqual(min(v.y for v in ring.vertices),-7.5,delta=.003)
        with self.assertRaises(ValueError):
            tuple(render._subpaths(p,.003,4))


class LocalFaceTests(OutlineTestCase):
    def test_local_font_copy_is_independent_closed_geometry_with_repeatable_identity(self):
        obj=label(self.family,"8O")
        a,meta=render.outline_copies(obj)
        b,repeat=render.outline_copies(obj)
        self.assertGreaterEqual(len(a),5)  # counters: 8 has two, O has one
        self.assertTrue(all(s.closed for s in a))
        self.assertTrue(any(signed(s)>0 for s in a) and any(signed(s)<0 for s in a))
        self.assertEqual((a,meta["copy_sha256"]),(b,repeat["copy_sha256"]))
        self.assertTrue(0<meta["chord_error_mm"]<=.005)
        self.assertEqual(meta["used_family"],self.family)
        self.assertNotIn("ink_sha256",obj.as_fields())

    def test_vertical_line_rotates_rigid_ink_instead_of_reusing_unrotated_bounds(self):
        horizontal=label(self.family,"I")
        vertical=label(self.family,"I",baseline=Line((12.,7.),(12.,181.)))
        a=render.render_path_text(horizontal)
        b=render.render_path_text(vertical)
        self.assertEqual(a.report["status"],"primary")
        self.assertEqual(b.report["status"],"primary")
        self.assertAlmostEqual(a.path.boundingRect().width(),b.path.boundingRect().height(),places=7)
        self.assertAlmostEqual(a.path.boundingRect().height(),b.path.boundingRect().width(),places=7)
        self.assertNotEqual(a.report["ink_sha256"],b.report["ink_sha256"])
