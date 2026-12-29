"""Synthetic independent node-edit expectations through the registered tool and source store."""
from dataclasses import replace
from fractions import Fraction as F
import json
import unittest

from engraving import storage
from engraving.document import Document, Drawing, DrawingGroup, DrawingSource, Entity, IDENTITY_XY, WorkbenchError
from engraving.geometry import BezierPath, Circle, CurveChain, CurveStep, DesignPoint, Ellipse, Line, Polyline, Vertex
from engraving.node_design import edit
import test_s17_split_convex_line_toolpath as registered


def cubics():
    return CurveChain((0,0),(CurveStep((6,0),handles=((0,6),(4,4))),
                             CurveStep((12,0),handles=((9,0),(12,-4)))),False)


def req(op,i,**fields):
    return {"operation":op,"index":i,**fields}


def evaluate(points,t):
    """Bernstein form, independent of production's triangular subdivision."""
    coeff=((1-t)**3,3*(1-t)**2*t,3*(1-t)*t*t,t**3)
    return tuple(sum(w*p[k] for p,w in zip(points,coeff)) for k in (0,1))


class NodeDesignTests(unittest.TestCase):
    tool=registered.SplitConvexLineToolpathTests.tool
    setUp=registered.SplitConvexLineToolpathTests.setUp

    def doc(self,*geometries):
        entities=tuple(Entity("piece"+str(i),p) for i,p in enumerate(geometries))
        self.c.document=Document(Drawing(entities=entities))
        self.c.select_entities([e.id for e in entities])
        return self.c.document

    def propose(self,spec):
        d=self.c.document
        return self.tool("preview_node_edit",{"entity_ids":list(d.selection),"selection_epoch":d.selection_epoch,
                                               "specification":spec,**self.c.guard()})

    def apply(self,spec):
        t=self.propose(spec)
        self.assertTrue(t["requires_local_confirmation"])
        self.c._confirm_node_edit(t["node_preview_id"])
        return self.c.document.drawing.entities

    def test_cubic_subdivision_preserves_independent_positions_and_legacy_type(self):
        old=BezierPath(((0,0),(0,6),(4,4),(6,0)))
        g,=edit([old],req("insert",0,t=.25))
        self.assertIsInstance(g,BezierPath)
        left,right=tuple(g.spans())
        for t in (F(0),F(1,4),F(1,2),F(1)):
            expected=evaluate(old.points,t/4)
            self.assertEqual(evaluate(left,t),expected)
            self.assertEqual(evaluate(right,t),evaluate(old.points,F(1,4)+3*t/4))

    def test_true_signed_arc_is_not_a_chord_or_retraced(self):
        old=Polyline((Vertex(0,0,-1),Vertex(4,0)))
        d=self.doc(old); state=d.drawing
        t=self.propose(req("insert",0,t=.5))
        self.assertIs(state,d.drawing)
        self.c._confirm_node_edit(t["node_preview_id"])
        g=d.drawing.entities[0].geometry
        a,m,b=g.vertices
        self.assertAlmostEqual(m.x,2);self.assertAlmostEqual(m.y,2)
        self.assertAlmostEqual(a.bulge,1-2**.5);self.assertAlmostEqual(m.bulge,a.bulge)
        self.assertEqual(b.xy,(4,0))
        self.c.undo(**self.c.guard());self.assertIs(state,d.drawing)

    def test_split_and_exact_fuse_preserve_origin_relations_and_order(self):
        source=DrawingSource("source","jdp","mm","known_format",IDENTITY_XY,("piece0",))
        group=DrawingGroup("G","test",("piece0",))
        g=cubics(); d=self.doc(g)
        self.c.document=d=Document(replace(d.drawing,groups=(group,),sources=(source,),contour_roles=(("piece0","ignore"),)))
        self.c.select_entities(["piece0"])
        original=d.drawing
        a,b=self.apply(req("separate",1))
        self.assertEqual(a.id,"piece0");self.assertNotEqual(b.id,a.id)
        self.assertEqual(a.geometry.steps[-1].end,b.geometry.start)
        self.assertEqual(d.drawing.groups[0].entity_ids,(a.id,b.id))
        self.assertEqual(d.drawing.sources[0].entity_ids,(a.id,b.id))
        self.assertEqual(dict(d.drawing.contour_roles),{a.id:"ignore",b.id:"ignore"})
        merged,=self.apply(req("fuse",1,other_index=0))
        self.assertEqual(merged.geometry,g);self.assertEqual(d.drawing,original)
        self.c.undo(**self.c.guard());self.assertEqual(len(d.drawing.entities),2)

    def test_closed_split_rotates_seam_but_does_not_heal_coincident_open_ends(self):
        original=Polyline((Vertex(0,0),Vertex(3,0),Vertex(2,4)),True)
        opened,=edit([original],req("separate",1))
        self.assertFalse(opened.closed);self.assertEqual([v.xy for v in opened.vertices],[(3,0),(2,4),(0,0),(3,0)])
        shut,=edit([opened],req("fuse",0,other_index=3))
        self.assertTrue(shut.closed);self.assertEqual(len(shut.vertices),3)
        with self.assertRaises(ValueError):edit([opened],req("fuse",1,other_index=3))

    def test_fusion_direction_reverses_bulge_and_exchanges_cubic_handles(self):
        rail=Polyline((Vertex(0,0,.5),Vertex(5,0)))
        shape=BezierPath(((4,5),(2,3),(0,4),(0,0)))
        out,=edit([rail,shape],req("fuse",0,other_index=1))
        self.assertEqual(out.start,(5,0));self.assertEqual(out.steps[0].bulge,-.5)
        self.assertEqual(out.steps[1].handles,((0,4),(2,3)))
        self.assertEqual(out.steps[-1].end,(4,5))
        with self.assertRaises(ValueError):edit([rail,shape],req("fuse",1,other_index=0))

    def test_fusion_requires_same_style_and_membership(self):
        d=self.doc(Line((0,0),(2,0)),Line((2,0),(2,3)))
        self.c.document=d=Document(replace(d.drawing,groups=(DrawingGroup("g","first",("piece0",)),)))
        self.c.select_entities(["piece0","piece1"])
        old=d.drawing
        with self.assertRaises(WorkbenchError):self.c.preview_node_edit(list(d.selection),req("fuse",1,other_index=0),
                                                        d.selection_epoch,**self.c.guard())
        self.assertIs(d.drawing,old)

    def test_replacing_incident_curves_with_chord_is_not_implicit(self):
        c=cubics()
        with self.assertRaises(ValueError):edit([c],req("delete",1))
        p,=edit([c],req("delete_chord",1))
        self.assertEqual([v.xy for v in p.vertices],[(0,0),(12,0)])
        out,=edit([c],req("to_line",0))
        self.assertFalse(out.steps[0].handles);self.assertEqual(out.steps[1],c.steps[1])
        out,=edit([out],req("to_arc",0,sweep_deg=-90))
        self.assertLess(out.steps[0].bulge,0)
        again,=edit([out],req("to_cubic",0,out_mm=(0,6),in_mm=(4,4)))
        self.assertEqual(again,c)
        with self.assertRaises(ValueError): edit([c],req("to_line",2))

    def test_persistent_symmetric_and_corner_are_not_the_same_as_two_collinear_handles(self):
        g,=edit([cubics()],req("join",1,mode="symmetric",side="out"))
        self.assertEqual(g.steps[0].handles[1],(3,0))
        self.assertEqual(g.joins,((1,"symmetric"),))
        d=self.doc(g)
        path=self.workspace/"node.cad.json"
        storage.save_project(d.drawing,path); stored=storage.read_project(path)
        data=json.loads(path.read_text(encoding="utf8"));self.assertEqual(data["schema_version"],26)
        g2=stored.entities[0].geometry
        changed,=edit([g2],req("handle",1,side="out",point_mm=(8,3)))
        self.assertEqual(changed.steps[0].handles[1],(4,-3))
        corner,=edit([changed],req("join",1,side="out",mode="corner"))
        independent,=edit([corner],req("handle",1,side="out",point_mm=(8,8)))
        self.assertEqual(independent.steps[0].handles[1],(4,-3))
        data["entities"][0]["steps"][0]["in_control"]=[2,2]
        p=self.workspace/"invalid.cad.json";p.write_text(json.dumps(data),encoding="utf8")
        with self.assertRaises(WorkbenchError): storage.read_project(p)

    def test_smooth_preserves_opposite_handle_length_and_unrelated_anchor(self):
        g,=edit([cubics()],req("join",1,mode="smooth",side="out"))
        self.assertNotEqual(g.steps[0].handles[1],(3,0))
        moved,=edit([g],req("handle",1,side="out",point_mm=(6,6)))
        self.assertAlmostEqual(moved.steps[0].handles[1][0],6)
        self.assertAlmostEqual(moved.steps[0].handles[1][1],-(20**.5))
        self.assertEqual(moved.steps[0].end,(6,0));self.assertEqual(moved.steps[1].end,(12,0))
        with self.assertRaises(ValueError): edit([g],req("handle",1,side="out",point_mm=(6,0)))

    def test_modify_and_move_are_genuine_dimensional_primitives(self):
        ellipse=Ellipse((1,2),(4,0),.5)
        g,=edit([ellipse],req("move",2,point_mm=(1,5)))
        self.assertIsInstance(g,Ellipse);self.assertEqual(g.ratio,.75)
        with self.assertRaises(ValueError):edit([ellipse],req("move",2,point_mm=(3,5)))
        with self.assertRaises(ValueError):edit([ellipse],req("separate",1))
        c,=edit([Circle((1,2),5)],req("move",1,point_mm=(8,2)))
        self.assertEqual(c,Circle((1,2),7))
        p,=edit([DesignPoint((0,0))],req("move",0,point_mm=(9,3)))
        self.assertEqual(p.location,(9,3))

    def test_stale_selection_aba_replay_and_no_public_commit(self):
        d=self.doc(cubics())
        before=d.drawing
        x=self.propose(req("separate",1));self.c.select_entities([]);self.c.select_entities(["piece0"])
        with self.assertRaises(WorkbenchError):self.c._confirm_node_edit(x["node_preview_id"])
        self.assertIs(d.drawing,before)
        y=self.propose(req("separate",1))
        with self.assertRaises(WorkbenchError):
            self.c.call_local("_confirm_node_edit",{"token":y["node_preview_id"]},self.workspace)
        self.c._confirm_node_edit(y["node_preview_id"])
        with self.assertRaises(WorkbenchError):self.c._confirm_node_edit(y["node_preview_id"])

    def test_degenerate_split_parameter_close_and_legacy_bad_spans_rejected(self):
        for t in (False,0,1,1.2,float("nan")):
            with self.assertRaises(ValueError):edit([cubics()],req("insert",0,t=t))
        a=2**52
        with self.assertRaises(ValueError):edit([Line((a,0),(a+1,0))],req("insert",0,t=.5))
        with self.assertRaises(ValueError):edit([Line((0,0),(1,0))],req("delete",0))
        with self.assertRaises(ValueError):edit([Polyline((Vertex(0,0),Vertex(3,0,.1)))],req("move",0,point_mm=(1,1)))

    def test_mixed_tangent_never_bends_a_fixed_arc_or_line(self):
        arc=CurveStep((4,0),-1)
        old=CurveChain((0,0),(arc,CurveStep((8,5),handles=((6,0),(8,2)))),False)
        out,=edit([old],req("align_tangent",1))
        self.assertEqual(out.steps[0],arc)
        self.assertEqual(out.steps[1].handles[0],(4,-2))
        self.assertEqual(out.joins,())
        with self.assertRaises(ValueError):edit([old],req("join",1,side="out",mode="symmetric"))
