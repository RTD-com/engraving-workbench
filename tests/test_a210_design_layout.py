"""Public synthetic A210 examples; no original workpieces or machine parameters."""
from dataclasses import replace
from unittest import TestCase

from engraving.document import DrawingGroup, DrawingSource, Layer, WorkbenchError
from engraving.geometry import Arc, Circle, DesignPoint, Line, Polyline, Vertex, bounds_of
import test_a207_design_repair as base


class LayoutTests(TestCase):
    setUp = base.DesignRepairTests.setUp
    tool = base.DesignRepairTests.tool
    design = base.DesignRepairTests.design
    propose = base.DesignRepairTests.propose
    apply = base.DesignRepairTests.apply
    invalid = base.DesignRepairTests.invalid

    def align(self, **changes):
        return dict(mode="align", reference_id="shape2", x="center", y="max", as_group=True) | changes

    def nesting(self, **changes):
        return dict(mode="nest", corner1_mm=[0, 0], corner2_mm=[14, 15], gap_mm=1, margin_mm=1,
                    row_axis="x") | changes

    def test_whole_nested_target_and_locked_reference(self):
        src = DrawingSource("source", "dxf", "mm", "explicit", (1., 0., 0., 0., 1., 0.),
                            ("shape0", "shape1"))
        groups = (DrawingGroup("group1", "outer", ("shape1",)),
                  DrawingGroup("group2", "inner", ("shape0",), "group1"))
        d = self.design(Circle((0, 0), 1), Circle((6, 0), 1), Circle((20, 20), 2),
                        groups=groups, sources=(src,))
        ref = replace(d.drawing.entities[-1], layer="locked")
        d.edit(replace(d.drawing, entities=d.drawing.entities[:2]+(ref,),
                       layers=d.drawing.layers+(Layer("locked", locked=True),)))
        self.c.select_entities(["shape0", "shape1", "shape2"])
        before = d.drawing
        after = self.apply("layout", **self.align())
        self.assertIs(after.entities[2], ref)
        self.assertEqual([r.geometry.center for r in after.entities], [(17, 21), (23, 21), (20, 20)])
        self.assertEqual((after.groups, after.sources), (before.groups, before.sources))
        self.c.undo(**self.c.guard()); self.assertEqual(d.drawing, before)
        self.c.redo(**self.c.guard()); self.assertEqual(d.drawing, after)

    def test_ref_must_be_selected_no_partial_locked_write_or_unknown_fields(self):
        groups = (DrawingGroup("g", "保护组", ("shape0", "shape1")),)
        d = self.design(DesignPoint((1, 3)), DesignPoint((4, 5)), DesignPoint((6, 8)), groups=groups)
        self.c.select_entities(["shape0", "shape2"])
        self.invalid("layout", **self.align())
        self.c.select_entities(["shape0", "shape1", "shape2"])
        for options in (self.align(reference_id="outside"), self.align(as_group=1),
                        self.align(x="none", y="none"), self.align(copies=2)):
            self.invalid("layout", **options)
        d.edit(replace(d.drawing, layers=(Layer("0", locked=True),)))
        self.invalid("layout", **self.align())

    def test_independent_axis_distribution_anchor_locations_not_stream_order(self):
        d = self.design(Circle((24, 17), 1), Circle((0, 15), 2), Circle((7, 3), 3))
        spec = dict(mode="distribute", x="gap", y="center")
        r = self.propose("layout", **spec)
        axis = r["layout_diagnostics"]["distribution"]
        self.assertEqual(axis["x"]["order"], [["shape1"], ["shape2"], ["shape0"]])
        self.assertEqual(axis["x"]["spacing_mm"], 7.5)  # (23 - 2 - 6) / 2
        self.assertEqual(axis["y"]["order"], [["shape2"], ["shape1"], ["shape0"]])
        self.c._confirm_design_repair(r["repair_preview_id"])
        self.assertEqual([e.geometry.center for e in d.drawing.entities], [(24, 17), (0, 10), (12.5, 3)])
        self.assertEqual(d.selection, ("shape0", "shape1", "shape2"))

    def test_equal_edge_positions_not_equal_clearance_and_fail_if_room_is_negative(self):
        self.design(Circle((0, 0), 2), Circle((7, 8), 1), Circle((20, 2), 3))
        after = self.apply("layout", mode="distribute", x="max", y="none")
        self.assertEqual(after.entities[1].geometry.center, (11.5, 8))
        self.design(Circle((0, 0), 4), Circle((3, 6), 4), Circle((6, 3), 4))
        self.invalid("layout", mode="distribute", x="gap", y="none")

    def test_size_match_actual_whole_bounds_and_reject_nonrepresentable_arc(self):
        d = self.design(Line((0, 0), (4, 2)), Circle((12, 13), 4))
        out = self.apply("layout", mode="match_size", reference_id="shape1", axes="both", as_group=False)
        self.assertEqual(out.entities[0].geometry, Line((-2, -3), (6, 5)))
        self.assertEqual(out.entities[1].geometry, Circle((12, 13), 4))
        self.design(Arc((0, 0), 2, 0, 90), Circle((12, 13), 4))
        self.invalid("layout", mode="match_size", reference_id="shape1", axes="x", as_group=False)

    def test_ordered_rectangular_nesting_rechecks_holes_and_real_clearance(self):
        groups = (DrawingGroup("piece", "有孔", ("shape0", "shape1")),)
        d = self.design(Circle((10, 13), 2), Circle((10, 13), 1),
                        Circle((31, 3), 3), Circle((41, 0), 2), groups=groups)
        ref = d.drawing
        r = self.propose("layout", **self.nesting())
        layout = r["layout_diagnostics"]
        self.assertEqual(layout["usable_mm"], [1, 1, 13, 14])
        self.assertFalse(layout["holes_filled"]); self.assertFalse(layout["optimality_proven"])
        self.assertEqual([[x["role"] for x in unit] for unit in layout["topology"]],
                         [["outer", "hole"], ["outer"], ["outer"]])
        self.assertEqual(layout["bbox_overlaps"], [])
        self.c._confirm_design_repair(r["repair_preview_id"])
        self.assertEqual([r.geometry.center for r in d.drawing.entities], [(3, 3), (3, 3), (9, 4), (3, 10)])
        self.assertEqual(d.drawing.groups, groups)
        self.c.undo(**self.c.guard()); self.assertEqual(d.drawing, ref)

    def test_sheet_corner_order_axis_edges_and_no_partial_fit(self):
        self.design(Circle((9, 1), 1), Circle((41, 65), 1))
        good = self.nesting(corner1_mm=[6, 7], corner2_mm=[0, 0], row_axis="y")
        after = self.apply("layout", **good)
        self.assertEqual([e.geometry.center for e in after.entities], [(2, 2), (2, 5)])
        for kw in (dict(corner2_mm=[3, 3]), dict(gap_mm=-1), dict(margin_mm=-1),
                   dict(row_axis="guess"), dict(allow_rotation=True)):
            self.invalid("layout", **self.nesting(**kw))

    def test_open_or_crossing_candidate_cannot_become_bbox_piece(self):
        self.design(Circle((0, 0), 1), Line((2, 1), (3, 2)))
        self.invalid("layout", **self.nesting())
        bow = Polyline((Vertex(0, 0), Vertex(4, 4), Vertex(0, 4), Vertex(4, 0)), True)
        self.design(bow)
        self.invalid("layout", **self.nesting())

    def test_context_replaced_proposal_not_committed_and_atomic_no_change(self):
        d = self.design(DesignPoint((0, 2)), DesignPoint((4, 9)), DesignPoint((8, 2)))
        original = d.drawing
        result = self.propose("layout", **self.align(as_group=False))
        self.c.select_entities(["shape0", "shape2"])
        with self.assertRaises(WorkbenchError):
            self.c._confirm_design_repair(result["repair_preview_id"])
        self.assertIs(d.drawing, original)
        self.c.select_entities(["shape0", "shape1", "shape2"])
        self.invalid("layout", mode="distribute", x="center", y="none")

    def test_precision_constraint_does_not_disappear_at_large_origin(self):
        self.design(DesignPoint((1e17, 2)), DesignPoint((1e17+16, 2)), DesignPoint((1e17+32, 2)),
                    DesignPoint((1e17+48, 2)), DesignPoint((1e17+80, 2)))
        # Desired pitch 20 cannot produce the 4-mm displacement at this origin.
        self.invalid("layout", mode="distribute", x="center", y="none")
