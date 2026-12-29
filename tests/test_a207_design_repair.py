"""Synthetic design geometry through the registered preview and the checked desktop transaction."""
from unittest import TestCase

from engraving import storage
from engraving.commands import PUBLIC_TOOLS
from engraving.document import Document, Drawing, DrawingGroup, DrawingSource, Entity, IDENTITY_XY, Layer, WorkbenchError
from engraving.geometry import Arc, BezierPath, Circle, Ellipse, Line, Polyline, Vertex
from engraving.segments import segments_of
import test_s17_split_convex_line_toolpath as registered


class DesignRepairTests(TestCase):
    tool=registered.SplitConvexLineToolpathTests.tool
    setUp=registered.SplitConvexLineToolpathTests.setUp

    def design(self,*shapes,**metadata):
        ids=[f"shape{i}" for i in range(len(shapes))]
        self.c.document=Document(Drawing(entities=tuple(Entity(k,g) for k,g in zip(ids,shapes)),**metadata))
        self.c.select_entities(ids)
        return self.c.document

    def propose(self,op,**args):
        d=self.c.document
        return self.tool("preview_design_repair",dict(entity_ids=list(d.selection),selection_epoch=d.selection_epoch,
                        specification=dict(operation=op,**args),**self.c.guard()))

    def apply(self,op,**args):
        original=self.c.document.drawing
        result=self.propose(op,**args)
        self.assertIs(self.c.document.drawing,original)
        self.assertTrue(result["requires_local_confirmation"])
        self.c._confirm_design_repair(result["repair_preview_id"])
        return self.c.document.drawing

    def invalid(self,op,**args):
        d=self.c.document
        original=d.drawing
        with self.assertRaises(WorkbenchError):
            self.c.preview_design_repair(list(d.selection),dict(operation=op,**args),d.selection_epoch,**self.c.guard())
        self.assertIs(d.drawing,original)

    def test_two_crossing_lines_independent_direction_and_undo(self):
        d=self.design(Line((-10,0),(7,0)),Line((0,-8),(0,12)))
        first=d.drawing
        after=self.apply("chamfer",first_keep_mm=[-8,0],second_keep_mm=[0,9],
                         distances_mm=[2,3],trim_inputs=True)
        self.assertEqual([e.geometry for e in after.entities],
                         [Line((-10,0),(-2,0)),Line((0,3),(0,12)),Line((-2,0),(0,3))])
        self.c.undo(**self.c.guard());self.assertEqual(d.drawing,first)
        self.c.redo(**self.c.guard());self.assertEqual(d.drawing,after)

    def test_transition_only_retains_both_sources_and_handed_cap(self):
        d=self.design(Line((-10,0),(10,0)),Line((0,-10),(0,10)))
        old=d.drawing
        after=self.apply("fillet",first_keep_mm=[8,0],second_keep_mm=[0,8],radius_mm=2,trim_inputs=False)
        self.assertEqual(after.entities[:2],old.entities)
        span,=segments_of(after.entities[-1].geometry)
        self.assertAlmostEqual(span.arc.sweep,-90)
        for actual,expected in zip((*span.start,*span.end),(2,0,0,2)):
            self.assertAlmostEqual(actual,expected)
        self.assertAlmostEqual(span.arc.radius,2)

    def test_invalid_corner_keeps_original_and_requires_two_real_keep_points(self):
        self.design(Line((-8,0),(8,0)),Line((0,-6),(0,6)))
        for p in ([0,0],[1,0],[4,3]):
            self.invalid("chamfer",first_keep_mm=p,second_keep_mm=[0,4],distances_mm=[2,3],trim_inputs=True)
        self.design(Line((4,0),(8,0)),Line((0,4),(0,8)))
        self.invalid("fillet",first_keep_mm=[8,0],second_keep_mm=[0,8],radius_mm=1,trim_inputs=True)

    def test_arc_boundary_is_finite_extension_chooses_near_end_not_input_order(self):
        d=self.design(Arc((10,0),3,0,180),Line((0,0),(5,0)))
        self.invalid("extend",pick_mm=[2.5,0])
        self.invalid("extend",pick_mm=[1,0])
        after=self.apply("extend",pick_mm=[4,0])
        self.assertEqual(after.entities[0].geometry,Arc((10,0),3,0,180))
        self.assertEqual(after.entities[-1].geometry,Line((0,0),(7,0)))
        self.assertEqual(d.revision,1)

    def test_split_binds_all_group_source_members_and_preserves_ignored_roles(self):
        cuts=(Line((2,-1),(2,1)),Line((5,-1),(5,1)));target=Line((0,0),(8,0))
        group=DrawingGroup("g","组",("shape2",))
        src=DrawingSource("source","jdp","mm","known_format",IDENTITY_XY,("shape2",))
        d=self.design(*cuts,target,groups=(group,),sources=(src,),contour_roles=(("shape2","ignore"),))
        after=self.apply("trim",pick_mm=[4,0])
        self.assertEqual([e.geometry for e in after.entities],[*cuts,Line((0,0),(2,0)),Line((5,0),(8,0))])
        ids=tuple(e.id for e in after.entities[2:])
        self.assertEqual(after.groups[0].entity_ids,ids);self.assertEqual(after.sources[0].entity_ids,ids)
        self.assertEqual(dict(after.contour_roles),dict.fromkeys(ids,"ignore"))
        path=self.workspace/"two-offcuts.cad.json";storage.save_project(d.drawing,path)
        self.assertEqual(storage.read_project(path),after)

    def test_collinear_boundary_and_explicit_crossing_point_are_not_a_trim_side(self):
        self.design(Line((2,0),(6,0)),Line((0,0),(8,0)))
        self.invalid("trim",pick_mm=[3,0])
        self.design(Line((3,-2),(3,2)),Line((0,0),(8,0)))
        self.invalid("trim",pick_mm=[3,0])

    def test_join_does_not_invent_bridges_branches_or_close_permission(self):
        a,b=Line((0,0),(2,0)),Line((2.1,0),(3,1))
        self.design(a,b)
        self.invalid("join",tolerance_mm=.2,allow_bridge=False,allow_close=False)
        out=self.apply("join",tolerance_mm=.2,allow_bridge=True,allow_close=False)
        self.assertEqual([v.xy for v in out.entities[0].geometry.vertices],[(0,0),(2,0),(2.1,0),(3,1)])
        self.design(Line((0,0),(2,0)),Line((2,0),(0,2)),Line((0,2),(0,0)))
        self.invalid("join",tolerance_mm=0,allow_bridge=False,allow_close=False)
        out=self.apply("join",tolerance_mm=0,allow_bridge=False,allow_close=True)
        self.assertTrue(out.entities[0].geometry.closed)
        self.design(a,Line((2,0),(3,1)),Line((2,0),(3,-1)))
        self.invalid("join",tolerance_mm=0,allow_bridge=True,allow_close=True)

    def test_join_different_groups_and_cubic_ellipse_rejected_without_discretization(self):
        self.design(Line((0,0),(2,0)),Line((2,0),(4,1)),groups=(DrawingGroup("g","组",("shape1",)),))
        self.invalid("join",tolerance_mm=0,allow_bridge=False,allow_close=False)
        for shape in (Ellipse((1,1),(3,0),.5),BezierPath(((0,0),(0,2),(4,2),(4,0)))):
            self.design(shape)
            self.invalid("offset",distance_mm=1,side="left",join="round")

    def test_radius_change_independent_of_an_offset_replay_and_source_is_not_replaced(self):
        d=self.design(Circle((11,-7),4))
        old=d.drawing
        out=self.apply("offset",distance_mm=.75,side="outside",join="round")
        self.assertEqual(out.entities[0],old.entities[0])
        self.assertNotEqual(out.entities[-1].id,old.entities[0].id)
        self.assertEqual(out.entities[-1].geometry,Circle((11,-7),4.75))
        self.assertEqual(d.revision,1)

    def test_a_different_ticket_or_selection_epoch_cannot_commit(self):
        d=self.design(Line((0,0),(8,0)))
        args=dict(distance_mm=1,side="left",join="round")
        t=self.propose("offset",**args)
        t2=self.propose("offset",**args)
        self.assertNotEqual(t["repair_preview_id"],t2["repair_preview_id"])
        with self.assertRaises(WorkbenchError):self.c._confirm_design_repair(t["repair_preview_id"])
        self.c.select_entities([]);self.c.select_entities(["shape0"])
        with self.assertRaises(WorkbenchError):self.c._confirm_design_repair(t2["repair_preview_id"])
        self.assertNotIn("_confirm_design_repair",PUBLIC_TOOLS)
        self.assertEqual(d.revision,0)


    def test_locked_visible_boundary_is_read_only_locked_target_cannot_be_modified(self):
        boundary=Entity("bound",Line((4,-2),(4,2)),layer="ref")
        drawn=Entity("part",Line((0,0),(8,0)))
        base=Drawing(layers=(Layer("0"),Layer("ref",locked=True)),entities=(boundary,drawn))
        self.c.document=Document(base)
        self.c.select_entities(["part","bound"])
        self.invalid("trim",pick_mm=[4,1])
        self.c.select_entities(["bound","part"])
        output=self.apply("trim",pick_mm=[6,0])
        self.assertIs(output.entities[0],boundary)
        self.assertEqual(output.entities[1].geometry,Line((0,0),(4,0)))

    def test_clockwise_single_bulge_offset_retains_order_and_ignores_new_copy(self):
        shape=Polyline((Vertex(-2,0,-1),Vertex(2,0)))
        self.design(shape,contour_roles=(("shape0","ignore"),))
        after=self.apply("offset",distance_mm=1,side="left",join="round")
        seg,=segments_of(after.entities[-1].geometry)
        self.assertLess(seg.arc.sweep,0)
        self.assertAlmostEqual(seg.arc.radius,3)
        self.assertAlmostEqual(seg.start[0],-3);self.assertAlmostEqual(seg.end[0],3)
        self.assertEqual(dict(after.contour_roles)[after.entities[-1].id],"ignore")

    def test_early_rejection_of_nonzero_but_unrepresentable_dimension(self):
        self.design(Line((2**54,0),(2**54,8)))
        self.invalid("offset",distance_mm=.1,side="left",join="miter")
        self.design(Polyline((Vertex(0,0),Vertex(0,1e-10),Vertex(6,0))))
        self.invalid("offset",distance_mm=1,side="left",join="miter")
