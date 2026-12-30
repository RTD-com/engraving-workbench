"""Public, synthetic regressions through the actual MCP trial and local confirmation."""
from unittest import TestCase

from engraving.document import DrawingGroup, DrawingSource, WorkbenchError
from engraving.geometry import (Arc, BezierPath, Circle, DesignPoint, EditableText, Ellipse, Line, Polyline, Vertex,
                                arc_span, make_curve_chain)
from engraving.segments import segments_of
import test_a207_design_repair as base


class TransformTests(TestCase):
    setUp=base.DesignRepairTests.setUp
    tool=base.DesignRepairTests.tool
    design=base.DesignRepairTests.design
    propose=base.DesignRepairTests.propose
    apply=base.DesignRepairTests.apply
    invalid=base.DesignRepairTests.invalid

    def run_mode(self, mode, keep=False, **kw):
        return self.apply("transform",mode=mode,keep_original=keep,**kw)

    def bad(self,mode,keep=False,**kw):
        self.invalid("transform",mode=mode,keep_original=keep,**kw)

    def test_base_target_move_undo_redo_preserves_source_selection_style(self):
        group=DrawingGroup("g","一组",("shape1","shape0"))
        src=DrawingSource("src","dxf","mm","explicit",(1.,0.,0.,0.,1.,0.),("shape0","shape1"))
        d=self.design(DesignPoint((1,2)),Line((3,4),(8,0)),groups=(group,),sources=(src,))
        old=d.drawing
        result=self.run_mode("move",base_mm=[5,4],target_mm=[1,10])
        self.assertEqual([e.geometry for e in result.entities],[DesignPoint((-3,8)),Line((-1,10),(4,6))])
        self.assertEqual((result.groups,result.sources),(old.groups,old.sources))
        self.assertEqual(d.selection,("shape0","shape1"))
        self.c.undo(**self.c.guard());self.assertEqual(old,d.drawing)
        self.c.redo(**self.c.guard());self.assertEqual(result,d.drawing)

    def test_rectangular_preserves_selected_group_subtree_no_forged_sources_or_roles(self):
        groups=(DrawingGroup("a","父",()),DrawingGroup("b","子",("shape0",),"a"))
        src=DrawingSource("src","dxf","mm","explicit",(1.,0.,0.,0.,1.,0.),("shape0",))
        d=self.design(Line((1,2),(2,3)),groups=groups,sources=(src,),contour_roles=(("shape0","ignore"),))
        old=d.drawing
        new=self.run_mode("rectangular",True,rows=2,columns=2,step_mm=[-5,7])
        self.assertEqual(new.entities[:1],old.entities)
        self.assertEqual(new.sources,(src,));self.assertEqual(new.groups[:2],groups)
        self.assertEqual(len(new.groups),8)
        for i,e in enumerate(new.entities[1:]):
            parent,child=new.groups[2+i*2:4+i*2]
            self.assertEqual((child.entity_ids,child.parent_id),((e.id,),parent.id))
            self.assertEqual(dict(new.contour_roles)[e.id],"ignore")
        self.assertEqual([e.geometry.start for e in new.entities[1:]],[(-4,2),(1,9),(-4,9)])

    def test_shear_axis_and_nonuniform_scale_preserve_handles_closure_and_constraint(self):
        shape=make_curve_chain((0,0),[{"kind":"cubic","out_control":(1,0),"in_control":(2,1),"end":(3,1)},
            {"kind":"cubic","out_control":(4,1),"in_control":(5,0),"end":(6,0)}],False,joins=[(1,"symmetric")])
        self.design(shape)
        result=self.run_mode("shear",base_mm=[0,0],reference_mm=[1,0],angle_deg=45).entities[0].geometry
        self.assertEqual(result.joins,shape.joins)
        self.assertAlmostEqual(result.steps[0].end[1],4)
        self.assertEqual(result.start,shape.start)
        self.design(shape);out=self.run_mode("scale",base_mm=[0,0],factors=[2,3]).entities[0].geometry
        self.assertEqual(out.steps[1].handles,((8,3),(10,0)))
        self.assertFalse(out.closed);self.assertEqual(out.joins,shape.joins)

    def test_circle_scales_to_analytic_ellipse_but_arc_does_not_flatten(self):
        self.design(Circle((3,2),2))
        e=self.run_mode("scale",base_mm=[1,0],factors=[1,3]).entities[0].geometry
        self.assertEqual(e,Ellipse((3,6),(0,6),1/3))
        for shape in (Arc((0,0),2,20,210),Ellipse((0,0),(3,2),.7),
                      Polyline((Vertex(0,0,.3),Vertex(3,1)))):
            self.design(Line((0,0),(1,1)),shape)
            self.bad("scale",base_mm=[0,0],factors=[1,2])
            self.bad("shear",base_mm=[0,0],reference_mm=[1,2],angle_deg=12)

    def test_mirrored_native_arc_preserves_directed_start_and_negative_sweep(self):
        self.design(Arc((0,0),5,0,90))
        g=self.run_mode("mirror",base_mm=[0,0],target_mm=[3,0]).entities[0].geometry
        s,=segments_of(g);self.assertEqual((s.start,s.end),((5,0),(0,-5)))
        self.assertAlmostEqual(s.arc.sweep,-90)
        self.design(Arc((0,0),4,90,450))
        ring=self.run_mode("mirror",base_mm=[0,0],target_mm=[3,0]).entities[0].geometry
        self.assertTrue(ring.closed);self.assertEqual(ring.vertices[0].xy,(0,-4))
        self.assertTrue(all(v.bulge<0 for v in ring.vertices))

    def test_signed_reference_rotate_and_full_polar_do_not_duplicate_seam(self):
        self.design(DesignPoint((2,4)))
        g=self.run_mode("rotate",base_mm=[2,2],reference_mm=[2,5],target_mm=[6,2]).entities[0].geometry
        self.assertEqual(g,DesignPoint((4,2)))
        self.design(Line((2,1),(3,1)))
        rows=self.run_mode("polar",True,base_mm=[1,1],rotate_items=False,anchor_mm=[2,1],
                           count=4,sweep_deg=-360).entities
        self.assertEqual([e.geometry.start for e in rows],[(2,1),(1,0),(0,1),(1,2)])
        self.assertTrue(all(e.geometry.end[0]-e.geometry.start[0]==1 for e in rows))

    def test_rotated_whole_arc_keeps_station_zero_for_next_array(self):
        self.design(Arc((10, 0), 4, 90, 450))
        guide = self.run_mode("rotate", base_mm=[0, 0], reference_mm=[1, 0],
                              angle_deg=90).entities[0].geometry
        self.design(DesignPoint((0, 0)), guide)
        result = self.run_mode("along", True, anchor_mm=[0, 0], count=1, start_mm=0,
                               spacing_mm=0, reverse=False, rotate_items=False)
        self.assertEqual(result.entities[-1].geometry, DesignPoint((-4, 10)))
        self.assertEqual(arc_span(guide).sweep, 360)

    def test_polar_budget_excludes_original_but_along_counts_every_copy(self):
        d = self.design(DesignPoint((1, 0)))
        args = dict(base_mm=[0, 0], rotate_items=True, sweep_deg=360)
        self.bad("polar", True, count=130, **args)
        result = self.run_mode("polar", True, count=129, **args)
        self.assertEqual(len(set(e.geometry for e in result.entities)), 129)
        self.c.undo(**self.c.guard())
        self.assertEqual(len(d.drawing.entities), 1)
        self.design(DesignPoint((1, 0)), DesignPoint((2, 0)))
        self.bad("polar", True, count=66, **args)
        self.design(DesignPoint((0, 0)), Line((1, 0), (150, 0)))
        self.bad("along", True, anchor_mm=[0, 0], count=129, start_mm=0,
                 spacing_mm=1, reverse=False, rotate_items=False)

    def test_identity_transform_with_text_is_a_controlled_rejection(self):
        self.design(Line((1, 0), (2, 0)), EditableText((1, 2), "A", "Arial", None, "horizontal", 4, 0, 0))
        self.bad("rotate", base_mm=[0, 0], reference_mm=[1, 0], angle_deg=360)
        self.bad("scale", base_mm=[0, 0], factors=[1, 1])

    def test_one_cell_array_does_not_issue_an_empty_ticket(self):
        self.design(DesignPoint((1, 2)))
        self.bad("rectangular", True, rows=1, columns=1, step_mm=[5, 7])
        self.assertIsNone(self.c._repair_proposal)

    def test_asymmetric_object_along_reverse_arc_with_known_tangent_and_guide_untouched(self):
        d=self.design(Line((0,0),(0,1)),Arc((10,10),4,0,90))
        oldguide=d.drawing.entities[-1]
        r=self.run_mode("along",True,anchor_mm=[0,0],count=1,start_mm=0,spacing_mm=0,
                        rotate_items=True,reverse=True)
        self.assertEqual(oldguide,r.entities[1])
        self.assertEqual(r.entities[-1].geometry,Line((10,14),(10,15)))

    def test_budget_stations_duplicate_axis_and_imprecise_moves_are_atomic(self):
        self.design(DesignPoint((2,4)))
        self.bad("rectangular",True,rows=20,columns=20,step_mm=[1,1])
        self.bad("rectangular",True,rows=1,columns=2,step_mm=[0,0])
        self.bad("polar",True,base_mm=[2,4],rotate_items=True,count=4,sweep_deg=360)
        self.bad("mirror",base_mm=[2,4],target_mm=[2,4])
        self.design(DesignPoint((1e17,0)))
        self.bad("move",base_mm=[0,0],target_mm=[1,1])
        self.design(DesignPoint((0,0)),Line((1,0),(3,0)))
        self.bad("along",True,anchor_mm=[0,0],count=3,start_mm=0,spacing_mm=2,rotate_items=False,reverse=False)
        self.bad("along",False,anchor_mm=[0,0],count=1,start_mm=0,spacing_mm=0,rotate_items=False,reverse=False)

    def test_selection_epoch_and_single_use_ticket(self):
        d=self.design(DesignPoint((0,0)))
        kw=dict(mode="move",keep_original=False,base_mm=[0,0],target_mm=[3,4])
        t=self.propose("transform",**kw)
        self.c.select_entities([]);self.c.select_entities(["shape0"])
        with self.assertRaises(WorkbenchError):self.c._confirm_design_repair(t["repair_preview_id"])
        self.assertEqual(d.revision,0)
        t=self.propose("transform",**kw);self.c._confirm_design_repair(t["repair_preview_id"])
        with self.assertRaises(WorkbenchError):self.c._confirm_design_repair(t["repair_preview_id"])
