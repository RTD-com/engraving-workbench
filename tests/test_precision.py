import unittest

from engraving.commands import Commands
from engraving.document import Document, Drawing, Entity, Layer, WorkbenchError
from engraving.geometry import Arc, Circle, Line, bounds_of, make_polyline


class PrecisionTests(unittest.TestCase):
    def set_up_drawing(self, *entities):
        commands = Commands()
        commands.document = Document(Drawing((Layer("0"), Layer("cut", 3)), entities))
        return commands

    def test_snap_uses_analytic_arc_midpoints_and_centers(self):
        commands = self.set_up_drawing(
            Entity("line", Line((0, 20), (10, 20))),
            Entity("circle", Circle((40, -5), 2)),
            Entity("arc", Arc((0, 0), 5, 350, 10)),
            Entity("curved", make_polyline([(10, 0, 0.5), (20, 0)], False)),
        )
        document_id = commands.document.id
        cases = (
            ([0.1, 20.1], (0, 20), "endpoint", "line"),
            ([5.1, 20.1], (5, 20), "midpoint", "line"),
            ([39.9, -5], (40, -5), "center", "circle"),
            ([5.1, 0.1], (5, 0), "midpoint", "arc"),
            ([0.1, 0], (0, 0), "center", "arc"),
            ([15.1, -2.5], (15, -2.5), "midpoint", "curved"),
            ([15.1, 3.75], (15, 3.75), "center", "curved"),
        )
        for request, point, kind, entity_id in cases:
            with self.subTest(kind=kind, entity_id=entity_id, point=point):
                state = commands.snap_point(document_id, request, 0.2, [kind])
                hit = state["hit"]
                self.assertEqual((hit["entity_id"], hit["kind"]), (entity_id, kind))
                self.assertAlmostEqual(hit["point_mm"][0], point[0])
                self.assertAlmostEqual(hit["point_mm"][1], point[1])
                self.assertEqual(state["revision"], 0)
        self.assertIsNone(commands.snap_point(document_id, [500, 500], 1)["hit"])
        self.assertIsNone(commands.snap_point(document_id, [5, 0], 0.1, [])["hit"])
        self.assertFalse(commands.document.can_undo)

    def test_snap_prefers_the_nearest_point_and_breaks_ties_in_feature_order(self):
        commands = self.set_up_drawing(
            Entity("center", Circle((0, 0), 1)),
            Entity("mid", Line((-4, 0), (4, 0))),
            Entity("first", Line((0, 0), (2, 2))),
            Entity("second", Line((0, 0), (2, 3))),
        )
        doc_id = commands.document.id
        self.assertEqual(commands.snap_point(doc_id, [0, 0], 0)["hit"]["entity_id"], "first")
        self.assertEqual(commands.snap_point(doc_id, [0, 0], 0, ["midpoint", "center"])["hit"]["kind"], "midpoint")
        self.assertEqual(commands.snap_point(doc_id, [1.01, 0.99], 2)["hit"]["kind"], "midpoint")
        for tolerance, kinds in ((-1, None), (True, None), (1, ["quadrant"])):
            with self.assertRaises(WorkbenchError) as issue:
                commands.snap_point(doc_id, [0, 0], tolerance, kinds)
            self.assertEqual(issue.exception.code, "INVALID_ARGUMENT")

    def test_snap_reports_shallow_bulge_midpoint_without_center_cancellation(self):
        commands = self.set_up_drawing(Entity("curve", make_polyline([(0, 0, 1e-13), (1000, 0)], False)))
        result = commands.snap_point(commands.document.id, [500, 0], 0.01, ["midpoint"])
        self.assertIsNotNone(result["hit"])
        x, y = result["hit"]["point_mm"]
        self.assertEqual(x, 500)
        self.assertAlmostEqual(y, -5e-11, places=14)

    def test_cardinal_arc_endpoint_wins_a_tie_with_a_circle_center(self):
        commands = self.set_up_drawing(Entity("circle", Circle((0, 5), 1)),
                                       Entity("arc", Arc((0, 0), 5, 350, 90)))
        for tolerance in (0, 0.1):
            point = commands.snap_point(commands.document.id, [0, 5], tolerance)["hit"]
            self.assertEqual((point["entity_id"], point["kind"], point["point_mm"]), ("arc", "endpoint", [0, 5]))

    def test_alignment_holds_the_reference_and_undoes_each_group(self):
        fixed = Entity("base", make_polyline([(10, 5), (30, 5), (30, 15), (10, 15)], True), "cut", 2)
        curve = Entity("arc", Arc((59, 15), 5, 340, 10), "cut", 6)
        closed = Entity("contour", make_polyline([(64, 20, 0.5), (74, 20), (74, 29), (64, 29)], True))
        cases = (
            ("left", "min_x", 10), ("center_x", "center_x", 20), ("right", "max_x", 30),
            ("bottom", "min_y", 5), ("center_y", "center_y", 10), ("top", "max_y", 15),
        )
        for mode, attribute, expected in cases:
            with self.subTest(mode=mode):
                commands = self.set_up_drawing(fixed, curve, closed)
                commands.select_entities(["base", "arc", "contour"])
                result = commands.align_entities(["base", "arc", "contour"], "base", mode, **commands.guard())
                self.assertEqual(result["entity_ids"], ["arc", "contour"])
                self.assertEqual(result["revision"], 1)
                reference, arc, polyline = commands.document.drawing.entities
                self.assertEqual(reference, fixed)
                self.assertEqual((arc.id, arc.layer, arc.color), ("arc", "cut", 6))
                self.assertEqual((arc.geometry.radius, arc.geometry.start_angle, arc.geometry.end_angle), (5, 340, 10))
                self.assertTrue(polyline.geometry.closed)
                self.assertEqual(polyline.geometry.vertices[0].bulge, 0.5)
                for shape in (arc, polyline):
                    bounds = bounds_of(shape.geometry)
                    coordinates = {**bounds.as_dict(), "center_x": (bounds.min_x + bounds.max_x) / 2,
                                   "center_y": (bounds.min_y + bounds.max_y) / 2}
                    self.assertAlmostEqual(coordinates[attribute], expected)
                commands.undo(**commands.guard())
                self.assertEqual(commands.document.drawing.entities, (fixed, curve, closed))
                self.assertFalse(commands.document.can_undo)

    def test_array_is_row_major_and_preserves_original_ids_and_metadata(self):
        original = Entity("circle", Circle((10, 5), 2), "cut", 4)
        commands = self.set_up_drawing(original)
        result = commands.array_rectangular(["circle"], 2, 3, -12, 8, **commands.guard())
        drawing = commands.document.drawing.entities
        copies = drawing[1:]
        self.assertEqual(drawing[0], original)
        self.assertEqual(result["entity_ids"], [entity.id for entity in copies])
        self.assertEqual(len(set(result["entity_ids"])), 5)
        self.assertEqual([e.geometry.center for e in copies], [(-2, 5), (-14, 5), (10, 13), (-2, 13), (-14, 13)])
        self.assertTrue(all((e.layer, e.color, e.geometry.radius) == ("cut", 4, 2) for e in copies))
        self.assertEqual(commands.undo(**commands.guard())["entity_count"], 1)
        self.assertEqual(commands.redo(**commands.guard())["entity_count"], 6)
        self.assertEqual(commands.document.drawing.entities, drawing)

    def test_alignment_at_an_already_representable_coordinate_does_not_add_history(self):
        commands = self.set_up_drawing(Entity("base", Line((0.1, 0), (5.1, 10))),
                                       Entity("circle", Circle((15, 15), 4.5)))
        commands.align_entities(["base", "circle"], "base", "left", **commands.guard())
        before = commands.get_document()
        after = commands.align_entities(["base", "circle"], "base", "left", **commands.guard())
        self.assertEqual(after["entity_ids"], [])
        self.assertEqual(commands.get_document(), before)

    def test_array_rejects_a_drawing_whose_combined_extents_overflow(self):
        commands = self.set_up_drawing(Entity("line", Line((-1e308, 0), (0, 0))))
        original = commands.get_document()
        with self.assertRaises(WorkbenchError) as error:
            commands.array_rectangular(["line"], 1, 2, 1e308, 0, **commands.guard())
        self.assertEqual(error.exception.code, "INVALID_ARGUMENT")
        self.assertEqual(commands.get_document(), original)
        self.assertEqual(commands.measure_bounds(commands.document.id)["bounds"]["width"], 1e308)

    def test_invalid_precision_edits_do_not_commit_a_partial_result(self):
        commands = self.set_up_drawing(Entity("base", Circle((0, 0), 1)),
                                       Entity("second", Line((1, 50), (1e308, 50))))
        guard = commands.guard()
        operations = (
            (commands.align_entities, (["base"], "base", "left"), "INVALID_ARGUMENT"),
            (commands.align_entities, (["base", "second"], "missing", "left"), "INVALID_ARGUMENT"),
            (commands.align_entities, (["base", "second"], "base", "nearest"), "INVALID_ARGUMENT"),
            (commands.array_rectangular, (["base"], True, 2, 5, 5), "INVALID_ARGUMENT"),
            (commands.array_rectangular, (["base"], 0, 2, 5, 5), "INVALID_ARGUMENT"),
            (commands.array_rectangular, (["base"], 1, 2, 0, 0), "INVALID_ARGUMENT"),
            (commands.array_rectangular, (["base"], 1, 10002, 1, 0), "INVALID_ARGUMENT"),
            (commands.array_rectangular, (["base", "second"], 1, 2, 1e308, 0), "INVALID_ARGUMENT"),
        )
        before = commands.get_document()
        for operation, args, code in operations:
            with self.subTest(operation=operation.__name__, args=args):
                with self.assertRaises(WorkbenchError) as failure:
                    operation(*args, **guard)
                self.assertEqual(failure.exception.code, code)
                self.assertEqual(commands.get_document(), before)
        result = commands.array_rectangular(["base"], 1, 1, 0, 0, **guard)
        self.assertEqual(result["entity_ids"], [])
        self.assertEqual(commands.get_document(), before)
        commands.move_entities(["base"], (0, 2), **guard)
        for operation, args in (
            (commands.align_entities, (["base", "second"], "base", "left")),
            (commands.array_rectangular, (["base"], 2, 1, 0, 10)),
        ):
            with self.assertRaises(WorkbenchError) as stale:
                operation(*args, **guard)
            self.assertEqual(stale.exception.code, "STALE_DOCUMENT")
