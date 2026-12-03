import math
import unittest

from engraving.commands import Commands
from engraving.document import WorkbenchError


class ContourWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.commands = Commands()

    def line(self, start, end):
        return self.commands.create_line(start, end, **self.commands.guard())["entity_id"]

    def path(self, vertices, closed=False):
        return self.commands.create_polyline(vertices, closed, **self.commands.guard())["entity_id"]

    def entity(self, key):
        return self.commands.get_entity(self.commands.document.id, key)

    def test_three_point_arc_passes_through_the_middle_point(self):
        result = self.commands.create_arc((5, 0), (0, -5), (-5, 0), **self.commands.guard())
        arc = self.entity(result["entity_id"])
        self.assertEqual((arc["center"], arc["radius"]), ([0.0, 0.0], 5.0))
        self.assertEqual(arc["start_angle"], 180.0)
        self.assertEqual(arc["end_angle"], 360.0)

    def test_join_bridges_short_gap_without_moving_endpoints(self):
        first = self.line((0, 0), (10, 0))
        second = self.line((10.005, 8), (10.005, 0))
        third = self.line((0, 8), (10.005, 8))
        last = self.line((0, 8), (0, 0))
        guard = self.commands.guard()
        before = self.commands.document.drawing
        preview = self.commands.join_contours([first, third, second, last], preview=True, **guard)
        self.assertIs(self.commands.document.drawing, before)
        self.assertTrue(preview["preview"][0]["closed"])
        self.assertEqual(len(preview["preview"][0]["vertices"]), 5)
        result = self.commands.join_contours([first, third, second, last], **guard)
        self.assertEqual(result["entity_ids"], [first])
        self.assertEqual(self.entity(first)["vertices"], preview["preview"][0]["vertices"])
        self.commands.undo(**self.commands.guard())
        self.assertIs(self.commands.document.drawing, before)

    def test_join_refuses_an_ambiguous_branch(self):
        branch = [self.line((0, 0), end) for end in ((1, 0), (0, 1), (0, -1))]
        guard = self.commands.guard()
        report = self.commands.inspect_contours(self.commands.document.id, branch)
        self.assertEqual(report["branches"][0]["point_mm"], [0.0, 0.0])
        with self.assertRaises(WorkbenchError):
            self.commands.join_contours(branch, **guard)
        self.assertEqual(self.commands.guard(), guard)

    def test_short_straight_segment_never_joins_its_own_two_ends(self):
        source = self.line((0, 0), (0.005, 0))
        report = self.commands.inspect_contours(self.commands.document.id, [source])
        self.assertEqual(report["gaps"], [])
        joined = self.commands.join_contours([source], **self.commands.guard())
        self.assertFalse(self.entity(joined["entity_ids"][0])["closed"])

    def test_identity_transform_does_not_create_undo_or_truncate_redo(self):
        line = self.line((2, 3), (10, 3))
        self.commands.move_entities([line], (2, 0), **self.commands.guard())
        self.commands.undo(**self.commands.guard())
        guard = self.commands.guard()
        self.commands.move_entities([line], (0, 0), **guard)
        self.commands.rotate_entities([line], (0, 0), 360, **guard)
        self.commands.scale_entities([line], (100, 300), 1, **guard)
        self.assertEqual(self.commands.guard(), guard)
        self.commands.redo(**guard)
        self.assertEqual(self.entity(line)["start"], [4.0, 3.0])

    def test_node_insertion_splits_a_semicircle_without_changing_its_shape(self):
        source = self.path(((0, 0, 1), (10, 0)))
        self.commands.edit_node(source, "insert", 0, (5, -5), **self.commands.guard())
        points = self.entity(source)["vertices"]
        self.assertAlmostEqual(points[1][0], 5)
        self.assertAlmostEqual(points[1][1], -5)
        self.assertAlmostEqual(points[0][2], math.tan(math.pi / 8))
        self.assertAlmostEqual(points[1][2], math.tan(math.pi / 8))

    def test_cutting_a_closed_shape_opens_the_path_at_the_pick(self):
        source = self.path(((0, 0), (10, 0), (10, 5), (0, 5)), closed=True)
        result = self.commands.break_contour(source, (5, 0), **self.commands.guard())
        self.assertEqual(result["entity_ids"], [source])
        opened = self.entity(source)
        self.assertFalse(opened["closed"])
        self.assertEqual(opened["vertices"][0][:2], [5.0, 0.0])
        self.assertEqual(opened["vertices"][-1][:2], [5.0, 0.0])

    def test_trim_then_extend_uses_the_clicked_interval_and_end(self):
        target = self.line((0, 0), (10, 0))
        cutter = self.line((4, -5), (4, 5))
        stop = self.line((7, -5), (7, 5))
        self.commands.trim_contour(target, [cutter], (8, 0), **self.commands.guard())
        self.assertEqual(self.entity(target)["end"], [4.0, 0.0])
        self.commands.extend_contour(target, [cutter, stop], "end", **self.commands.guard())
        self.assertEqual(self.entity(target)["end"], [7.0, 0.0])

    def test_trim_a_circle_against_a_line_preserves_a_circular_arc(self):
        target = self.commands.create_circle((0, 0), 5, **self.commands.guard())["entity_id"]
        cutter = self.line((0, -8), (0, 8))
        self.commands.trim_contour(target, [cutter], (5, 0), **self.commands.guard())
        arc = self.entity(target)
        self.assertEqual((arc["type"], arc["radius"]), ("ARC", 5.0))
        self.assertAlmostEqual(arc["start_angle"], 90)
        self.assertAlmostEqual(arc["end_angle"], 270)

    def test_corner_produces_analytic_round_cap(self):
        first = self.line((0, 0), (10, 0))
        second = self.line((10, 0), (10, 10))
        result = self.commands.edit_corner(first, second, (10, 0), radius_mm=2, **self.commands.guard())
        self.assertEqual(self.entity(first)["end"], [8.0, 0.0])
        self.assertEqual(self.entity(second)["start"], [10.0, 2.0])
        cap = self.entity(result["entity_ids"][-1])
        self.assertEqual((cap["type"], cap["center"], cap["radius"]), ("ARC", [8.0, 2.0], 2.0))

    def test_intersection_snap_returns_exact_crossing_and_both_ids(self):
        first = self.line((0, 0), (10, 10))
        second = self.line((0, 10), (10, 0))
        reply = self.commands.snap_point(self.commands.document.id, (4.9, 5), 0.2, ["intersection"])
        self.assertEqual(reply["hit"]["point_mm"], [5.0, 5.0])
        self.assertEqual(reply["hit"]["entity_ids"], [first, second])
