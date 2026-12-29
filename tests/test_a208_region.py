"""Synthetic inputs through the registered read/trial and the real local transaction."""
from unittest import TestCase
from unittest.mock import patch
from math import pi
from engraving import region_topology
from engraving.document import DrawingGroup, WorkbenchError
from engraving.geometry import Arc, BezierPath, Circle, Ellipse, Polyline, Vertex, make_polyline
import test_a207_design_repair as base


def box(x,y,w,h,reverse=False):
    pts=[(x,y),(x+w,y),(x+w,y+h),(x,y+h)]
    return make_polyline(pts[::-1] if reverse else pts, True)


class RegionTests(TestCase):
    setUp=base.DesignRepairTests.setUp
    tool=base.DesignRepairTests.tool
    design=base.DesignRepairTests.design
    propose=base.DesignRepairTests.propose

    def params(self):
        d=self.c.document
        return dict(entity_ids=list(d.selection),selection_epoch=d.selection_epoch,**self.c.guard())

    def read(self,**extra):
        return self.tool("review_design_region",self.params()|extra)

    def test_concavity_nesting_island_and_independent_outline(self):
        elbow=make_polyline([(0,0),(20,0),(20,7),(7,7),(7,20),(0,20)],True)
        d=self.design(box(1,1,4,4,True),Circle((3,3),.5),elbow,box(11,11,2,3))
        old=d.drawing
        r=self.read()
        self.assertTrue(r["valid"])
        self.assertEqual([(q["role"],q["parent_id"]) for q in r["rings"]],
                         [("hole","shape2"),("island","shape0"),("outer",None),("outer",None)])
        self.assertEqual(r["component_count"],3)
        self.assertAlmostEqual(r["net_area_mm2"],231-16+.25*pi+6)
        self.assertIs(d.drawing,old)
        self.assertIsNone(self.c._repair_proposal)

    def test_true_tangent_crossing_corner_contact_and_near_gap(self):
        for x,kind in ((10,"tangent_contact"),(6,"crossing"),(12,"separate"),(10+1e-10,"precision_unresolved")):
            self.design(Circle((0,0),5),Circle((x,0),5))
            r=self.read()
            self.assertEqual(r["relations"][0]["kind"],kind)
            self.assertEqual(r["valid"], kind=="separate")
        self.design(box(0,0,2,2),box(2,2,2,2))
        self.assertEqual(self.read()["relations"][0]["kind"],"point_contact")

    def test_whole_and_partial_shared_edge(self):
        for shape,kind in ((box(4,0,1,3),"duplicate_edge"),(box(4,1,1,1),"edge_overlap")):
            self.design(box(0,0,4,3),shape)
            p=self.read()["relations"][0]
            self.assertEqual(p["kind"],kind)
            self.assertEqual(len(p["points_mm"]),2)
            self.assertTrue(all(k>0 for k in p["segments"]))

    def test_self_crossing_is_localized(self):
        self.design(make_polyline([(0,0),(4,4),(0,4),(4,0)],True))
        r=self.read()
        hit=next(x for x in r["rings"][0]["issues"] if x["code"]=="self_intersection")
        self.assertEqual(hit["segments"],[1,3])
        self.assertEqual(hit["points_mm"],[[2.0,2.0]])
        self.assertIsNone(r["net_area_mm2"])

    def test_does_not_join_or_repair_legacy_inputs(self):
        d=self.design(make_polyline([(0,0),(4,0),(4,0),(4,2),(0,2)],True),
                      make_polyline([(0,0),(2,0),(1,1),(0,1e-11)],False),
                      make_polyline([(0,0),(2,0),(1,1),(0,0)],False))
        old=d.drawing
        self.assertEqual([q["issues"][0]["code"] for q in self.read()["rings"]],
                         ["repeated_vertex","open_boundary","open_boundary"])
        self.assertIs(d.drawing,old)

    def test_native_unsupported_distinct_from_zero_or_full_sweep(self):
        self.design(Ellipse((0,0),(2,1),.7),BezierPath(((0,0),(0,5),(1,7),(8,5))),
                    Arc((0,0),3,10,10),Arc((0,0),3,15,375))
        rows=self.read()["rings"]
        self.assertEqual([x["issues"][0]["code"] for x in rows[:3]],
                         ["unsupported_native_type","unsupported_native_type","zero_sweep"])
        self.assertAlmostEqual(rows[3]["area_mm2"],9*pi)

    def test_hole_preserves_source_memberships_exclusions_and_undo(self):
        d=self.design(box(-5,-5,10,10),Circle((0,0),2),groups=(DrawingGroup("g","边界",("shape0","shape1")),),
                      contour_roles=(("shape1","ignore"),))
        old=d.drawing
        t=self.propose("region_boolean",mode="difference",subject_ids=["shape0"])
        self.assertIs(d.drawing,old)
        r=t["region_diagnostics"]["result"]
        self.assertEqual(sorted(q["role"] for q in r["rings"]),["hole","outer"])
        self.assertAlmostEqual(r["net_area_mm2"],100-4*pi)
        self.c._confirm_design_repair(t["repair_preview_id"])
        self.assertEqual(d.drawing.entities[:2],old.entities)
        self.assertEqual(d.drawing.groups,old.groups)
        self.assertTrue(all(dict(d.drawing.contour_roles)[i]=="ignore" for i in t["result_ids"]))
        self.c.undo(**self.c.guard())
        self.assertEqual(d.drawing,old)

    def test_circle_lens_keeps_analytic_arcs(self):
        d=self.design(Circle((0,0),5),Circle((6,0),5))
        t=self.propose("region_boolean",mode="intersection",subject_ids=["shape0"])
        self.assertTrue(t["requires_local_confirmation"])
        self.c._confirm_design_repair(t["repair_preview_id"])
        shape=d.drawing.entities[-1].geometry
        self.assertIsInstance(shape,Polyline)
        self.assertTrue(all(v.bulge for v in shape.vertices))

    def test_same_group_overlap_vs_cross_group(self):
        self.design(box(0,0,3,3),box(3,0,3,3),box(8,0,1,1))
        self.assertEqual(self.read(operation="union",subject_ids=["shape0","shape1"])["status"],"invalid_operand")
        r=self.read(operation="union",subject_ids=["shape0"])
        self.assertEqual(r["status"],"reviewable")
        self.assertEqual(r["result"]["component_count"],2)

    def test_empty_is_distinct_from_failure_no_ticket(self):
        d=self.design(Circle((0,0),1),Circle((10,10),1))
        self.assertEqual(self.read(operation="intersection",subject_ids=["shape0"])["status"],"empty_result")
        with self.assertRaises(WorkbenchError):
            self.c.preview_design_repair(**self.params(),specification=dict(operation="region_boolean",
                                     subject_ids=["shape0"],mode="intersection"))
        self.assertIsNone(self.c._repair_proposal)
        with patch.object(region_topology.regions,"boolean_contours",return_value=()):
            self.assertEqual(self.c.review_design_region(**self.params(),operation="union",
                                                        subject_ids=["shape0"])["status"],"unresolved_result")
        self.assertEqual(d.revision,0)

    def test_stale_selection_ticket_and_raw_edge_budget(self):
        d=self.design(box(0,0,10,10),Circle((3,3),1))
        t=self.propose("region_boolean",mode="difference",subject_ids=["shape0"])
        args=self.params()
        self.c.select_entities([]);self.c.select_entities(args["entity_ids"])
        with self.assertRaises(WorkbenchError): self.c.review_design_region(**args)
        with self.assertRaises(WorkbenchError): self.c._confirm_design_repair(t["repair_preview_id"])
        self.assertEqual(d.revision,0)
        self.design(Polyline(tuple(Vertex(i,i%2) for i in range(193)),True))
        with self.assertRaisesRegex(WorkbenchError,"预算"):
            self.c.review_design_region(**self.params())
