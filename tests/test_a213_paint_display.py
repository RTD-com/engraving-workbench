"""Offline Qt acceptance to run locally. Synthetic designs; no reference artwork."""
from dataclasses import replace
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from engraving.canvas import Canvas, drawing_path
from engraving.design_paint import DesignPaint, geometry_digest
from engraving.document import Drawing, Entity, Layer
from engraving.editable_text import EditableText
from engraving.geometry import Circle, DesignPoint, Line, make_polyline


def style(members, fill="#CC2266", stroke=None, visible=False, opacity=100):
    return DesignPaint(tuple(e.id for e in members), geometry_digest(members),
                       fill, stroke, visible, opacity)


def box(name, x1, y1, x2, y2, reverse=False):
    vertices = [(x1,y1),(x1,y2),(x2,y2),(x2,y1)]
    return Entity(name, make_polyline(vertices[::-1] if reverse else vertices, True))


class CanvasPaintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.canvas = Canvas()
        self.canvas.resize(600, 450)
        self.canvas.show()
        self.app.processEvents()

    def tearDown(self):
        self.canvas.close()
        self.canvas.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def project(self, entities, paints, layers=(Layer("0"),)):
        drawing = Drawing(layers=tuple(layers), entities=tuple(entities), design_paints=tuple(paints))
        self.canvas.render(drawing, (), fit=True)
        self.app.processEvents()
        return drawing

    def image(self):
        # Sample the actual QGraphicsScene items, not the view's grid, axes or text.
        image = QImage(200, 200, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor("white"))
        painter = QPainter(image)
        try:
            self.canvas.scene().render(painter, QRectF(0,0,200,200), QRectF(0,-40,40,40))
        finally:
            painter.end()
        return image

    @staticmethod
    def pixel(image, x, y):
        return image.pixelColor(round(x*5), round((40-y)*5))

    def test_nested_hole_island_and_separate_face_are_winding_independent(self):
        inner = box("hole",5,5,15,15)
        nested = box("island",8,8,12,12,True)
        enclosing = box("outer",1,1,22,22)
        separate = Entity("other",Circle((30.,30.),4.))
        members = (inner, nested, enclosing, separate)
        self.project(members,(style(members),))
        image = self.image()
        for x,y,owner in ((3,3,"outer"),(7,7,None),(10,10,"island"),(30,30,"other")):
            self.assertEqual(self.pixel(image,x,y),QColor("#CC2266" if owner else "white"))
            items = self.canvas.scene().items(QPointF(x,-y))
            self.assertEqual([i.entity_id for i in items], [owner] if owner else [])
        self.assertEqual(set(self.canvas.items_by_id),set(e.id for e in members))
        for e in members:
            self.assertEqual(self.canvas.items_by_id[e.id].path(),drawing_path(e.geometry))

    def test_mouse_picks_front_real_id_and_reordering_changes_color(self):
        red, blue = box("red",2,2,20,22),box("blue",8,7,24,18)
        a,b = style((red,),"#FF0000"),style((blue,),"#0000FF")
        for paints, key, color in (((a,b),"blue","#0000FF"),((b,a),"red","#FF0000")):
            self.project((red,blue),paints)
            self.assertEqual(self.pixel(self.image(),12,12),QColor(color))
            pixel = self.canvas.mapFromScene(QPointF(12,-12))
            # A design fill is a normal point-pick target, NOT a new reference edge.
            self.assertEqual(self.canvas._stroke_hits(QPointF(pixel),{"red","blue"}), ())
            QTest.mouseClick(self.canvas.viewport(),Qt.MouseButton.LeftButton,pos=pixel)
            self.assertEqual([e.entity_id for e in self.canvas.scene().selectedItems()],[key])

    def test_stale_missing_hidden_split_layer_never_turn_hole_into_solid(self):
        shell, hole = box("shell",1,1,20,20), box("hole",4,4,16,16)
        paint = style((shell,hole))
        shifted = replace(hole,geometry=Circle((10.,10.),5.))
        for entities,layers in (
                ((shell,), (Layer("0"),)),
                ((shell,shifted),(Layer("0"),)),
                ((shell,replace(hole,layer="other")), (Layer("0"),Layer("other"))),
                ((shell,replace(hole,layer="other")), (Layer("0"),Layer("other",frozen=True))),
                ((shell,hole),(Layer("0",off=True),))):
            self.project(entities,(paint,),layers)
            self.assertEqual(self.pixel(self.image(),3,3),QColor("white"))
            self.assertEqual(self.pixel(self.image(),8,8),QColor("white"))
        self.assertFalse(self.canvas.items_by_id)

    def test_locked_layer_visible_alpha_and_rejected_open_path(self):
        member = box("outer",2,2,18,18)
        self.project((member,),(style((member,),"#000000",opacity=50),),(Layer("0",locked=True),))
        color = self.pixel(self.image(),7,8)
        self.assertIn(color.red(),(127,128))
        self.assertEqual((color.red(),color.red()), (color.green(),color.blue()))
        self.assertIs(self.canvas.scene().items(QPointF(7,-8))[0],self.canvas.items_by_id["outer"])
        # Guard the scene even for an invalid in-memory record not admitted by the loader.
        open_edge = Entity("open",make_polyline([(3,3),(18,3),(18,18)],False))
        self.project((open_edge,),(style((open_edge,)),))
        self.assertEqual(self.pixel(self.image(),14,7),QColor("white"))

    def test_inherited_and_explicit_strokes_and_no_stroke(self):
        line = Entity("edge",Line((2.,11.),(34.,11.)),color=256)
        layer = (Layer("0",color=3),)
        for rgb, visible, wanted in ((None,True,"#247553"),("#CC0044",True,"#CC0044"),(None,False,"white")):
            self.project((line,),(style((line,), None,rgb,visible),),layer)
            image = self.image()
            # Cosmetic subpixel pen rasterization may blend; constrain the dominant channel.
            around = [image.pixelColor(40,k) for k in range(143,148)]
            darkest = min(around,key=lambda c:c.red()+c.green()+c.blue())
            if wanted == "white":
                self.assertEqual(darkest,QColor("white"))
            elif rgb is None:
                self.assertGreater(darkest.green(),darkest.red())
            else:
                self.assertGreater(darkest.red(),darkest.green())
        direct = replace(line,color=1)
        self.project((direct,),(style((direct,),None,None,True),),layer)
        self.assertEqual(self.canvas.items_by_id["edge"].color,QColor("#B54148"))

    def test_design_point_and_unavailable_font_retain_diagnostics(self):
        point = Entity("pt",DesignPoint((2.,2.)))
        text = Entity("txt",EditableText((10.,20.),"AB","A213 deliberately missing family",
                                         None,"horizontal",9.,0.,2.))
        drawing = self.project((point,text),(style((point,text),None,"#FF0000",False,0),))
        self.assertTrue(self.canvas.items_by_id["pt"].is_design_point)
        it = self.canvas.items_by_id["txt"]
        self.assertEqual(it.text_report["status"],"missing_font")
        self.assertIsNone(it.text_report["used_family"])
        self.assertEqual(it.path(),drawing_path(text.geometry))
        image = self.image()
        self.assertTrue(any(image.pixelColor(x,y).red() > image.pixelColor(x,y).blue()
                            for x in range(45,150) for y in range(30,160)),
                        "missing-face amber diagnostic must remain despite 0% design opacity")
        self.assertEqual(drawing.entities,(point,text))
