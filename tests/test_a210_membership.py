"""Selection-bound layout membership and direction via the registered MCP proposal."""
import json
from math import pi
from unittest import TestCase

from engraving import storage
from engraving.document import DrawingGroup, DrawingSource, IDENTITY_XY, WorkbenchError
from engraving.geometry import (Arc, BezierPath, Circle, DesignPoint, Ellipse, Line, Polyline, Vertex,
                                make_curve_chain)
from engraving.segments import segments_of
import test_a207_design_repair as base


class LayoutMembershipTests(TestCase):
    setUp = base.DesignRepairTests.setUp
    tool = base.DesignRepairTests.tool
    design = base.DesignRepairTests.design
    propose = base.DesignRepairTests.propose
    apply = base.DesignRepairTests.apply
    invalid = base.DesignRepairTests.invalid

    def test_wrap_full_subtree_and_release_without_flattening(self):
        parent = DrawingGroup("p", "原组", ("shape1",))
        child = DrawingGroup("c", "原子组", ("shape0",), "p")
        src = DrawingSource("src", "dxf", "mm", "explicit", IDENTITY_XY, ("shape0", "shape2"))
        d = self.design(Line((0, 0), (0, 1)), Line((2, 0), (2, 1)), Line((5, 0), (5, 1)),
                        groups=(parent, child), sources=(src,))
        original = d.drawing
        self.c.select_entities(["shape2", "shape0", "shape1"])
        staged = self.apply("layout", mode="group", name="总组")
        top = staged.groups[-1]
        self.assertEqual(top.entity_ids, ("shape2",))
        self.assertEqual((staged.groups[0].parent_id, staged.groups[1]), (top.id, child))
        self.assertEqual((staged.entities, staged.sources), (original.entities, original.sources))
        self.assertEqual(self.apply("layout", mode="ungroup", group_id=top.id), original)
        self.c.undo(**self.c.guard())
        self.assertEqual(d.drawing, staged)

    def test_partial_group_cannot_silently_take_unselected_member(self):
        self.design(Line((0, 0), (1, 0)), Line((2, 0), (3, 0)), Line((4, 0), (5, 0)),
                    groups=(DrawingGroup("p", "父", ("shape0", "shape1")),))
        self.c.select_entities(["shape0", "shape2"])
        self.invalid("layout", mode="group", name="少一个")
        self.invalid("layout", mode="ungroup", group_id="p")

    def test_dissolve_nested_group_promotes_its_direct_members_and_child_groups(self):
        groups = (DrawingGroup("p", "父", ("shape0",)), DrawingGroup("c", "中", ("shape1",), "p"),
                  DrawingGroup("s", "叶", ("shape2",), "c"))
        self.design(Line((0, 0), (1, 0)), Line((2, 0), (3, 0)), Line((4, 0), (5, 0)), groups=groups)
        self.c.select_entities(["shape2", "shape1"])
        self.assertEqual(self.apply("layout", mode="ungroup", group_id="c").groups,
                         (DrawingGroup("p", "父", ("shape0", "shape1")), DrawingGroup("s", "叶", ("shape2",), "p")))

    def test_closed_collection_current_topology_undo_and_native_roundtrip(self):
        d = self.design(Circle((1, 2), 9), Circle((1, 2), 3), Circle((1, 2), 1),
                        contour_roles=(("shape1", "ignore"),))
        t = self.propose("layout", mode="collection", name="牌与孔")
        self.assertFalse(d.drawing.groups)
        diag = t["layout_diagnostics"]["topology"]
        self.assertTrue(diag["valid"])
        self.assertEqual([r["role"] for r in diag["rings"]], ["outer", "hole", "island"])
        self.assertAlmostEqual(diag["net_area_mm2"], 73*pi)
        self.c._confirm_design_repair(t["repair_preview_id"])
        group, = d.drawing.groups
        self.assertEqual(group.kind, "collection")
        self.assertEqual(d.drawing.contour_roles, (("shape1", "ignore"),))
        path = self.workspace/"boundary-set.cad.json"
        storage.save_project(d.drawing, path)
        wire = json.loads(path.read_text("utf-8"))
        self.assertEqual((wire["schema_version"], wire["design_collection_ids"]), (27, [group.id]))
        self.assertEqual(storage.read_project(path), d.drawing)
        ungrouped = self.apply("layout", mode="ungroup", group_id=group.id)
        self.assertFalse(ungrouped.groups)
        self.c.undo(**self.c.guard())
        self.assertEqual(d.drawing, storage.read_project(path))

    def test_bad_collection_wire_is_rejected_no_promotion_of_old_schemas(self):
        d = self.design(Circle((0, 0), 2), Circle((8, 1), 1))
        self.apply("layout", mode="collection", name="两个面域")
        path = self.workspace/"invalid-set.cad.json"
        storage.save_project(d.drawing, path)
        wire = json.loads(path.read_text("utf-8"))
        for delta in (dict(design_collection_ids=["absent"]), dict(design_collection_ids=[]),
                      dict(design_collection_ids=2*wire["design_collection_ids"]), dict(layout_base_schema_version=27),
                      dict(schema_version=wire["layout_base_schema_version"])):
            with self.subTest(delta=delta):
                path.write_text(json.dumps(wire | delta), "utf-8")
                with self.assertRaises(WorkbenchError):
                    storage.read_project(path)

    def test_touching_or_open_rings_not_promoted_to_boundary_sets(self):
        self.design(Circle((0, 0), 2), Circle((4, 0), 2))
        self.invalid("layout", mode="collection", name="相切")
        self.design(Line((1, 0), (0, 1)), Circle((0, 0), 2))
        self.invalid("layout", mode="collection", name="开放")
        # The same open geometry may still be an ordinary organization group (v4).
        simple = self.apply("layout", mode="group", name="普通组")
        path = self.workspace/"plain-group.cad.json"
        storage.save_project(simple, path)
        wire = json.loads(path.read_text("utf-8"))
        self.assertEqual(wire["schema_version"], 4)
        self.assertNotIn("design_collection_ids", wire)

    def test_directed_reversal_retains_native_join_seam_and_bulge(self):
        c = make_curve_chain((0, 0), [
            {"kind": "cubic", "out_control": (1, 2), "in_control": (2, 3), "end": (3, 3)},
            {"kind": "cubic", "out_control": (4, 3), "in_control": (5, 2), "end": (6, 0)},
            {"kind": "line", "end": (0, 0)}], True, joins=[(1, "symmetric")])
        g = Polyline((Vertex(0, 1, .5), Vertex(5, 0), Vertex(2, 5)), True)
        s = BezierPath(((0, 0), (3, 1), (5, 1), (6, 2)))
        self.design(c, g, s)
        rows = self.apply("layout", mode="reverse").entities
        rc, rg, rs = [x.geometry for x in rows]
        self.assertEqual((rc.start, rc.closed, rc.joins), (c.start, True, ((2, "symmetric"),)))
        self.assertEqual((rg.vertices[0].xy, rg.vertices[-1].bulge), ((0, 1), -.5))
        self.assertEqual(rs.points, s.points[::-1])
        self.assertEqual(tuple(e.geometry for e in self.apply("layout", mode="reverse").entities), (c, g, s))

    def test_directed_arc_uses_true_clockwise_span_not_swapped_ccw_angles(self):
        self.design(Arc((0, 0), 4, 0, 90))
        g = self.apply("layout", mode="reverse").entities[0].geometry
        edge, = segments_of(g)
        self.assertEqual((edge.start, edge.end), ((0, 4), (4, 0)))
        self.assertAlmostEqual(edge.arc.sweep, -90)
        self.assertAlmostEqual(edge.arc.radius, 4)
        for g in (DesignPoint((0, 0)), Circle((0, 0), 4), Ellipse((0, 0), (3, 0), .5)):
            self.design(Line((0, 0), (2, 0)), g)
            self.invalid("layout", mode="reverse")
