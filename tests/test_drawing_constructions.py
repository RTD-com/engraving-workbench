from math import dist, hypot, sqrt
import unittest

from engraving.commands import Commands
from engraving.document import WorkbenchError


class ConstructionTests(unittest.TestCase):
    def setUp(self):
        self.commands = Commands()

    def construct(self, mode, *, preview=False, **parameters):
        result = self.commands.construct_line({"mode": mode, **parameters},
                                              preview=preview, **self.commands.guard())
        return result if preview else self.entity(result["entity_id"])

    def entity(self, key):
        return self.commands.get_entity(self.commands.document.id, key)

    def line(self, first, second):
        return {"entity_id": self.commands.create_line(first, second, **self.commands.guard())["entity_id"]}

    def circle(self, center, radius):
        return {"entity_id": self.commands.create_circle(center, radius, **self.commands.guard())["entity_id"]}

    def assertPointAlmostEqual(self, actual, expected):
        self.assertLess(dist(actual, expected), 1e-9, (actual, expected))

    def test_angle_line_preview_and_undo(self):
        preview = self.construct("angle", preview=True, start_mm=[1, 2], angle_deg=30, length_mm=10)
        self.assertPointAlmostEqual(preview["preview"][0]["end"], (1 + 5 * sqrt(3), 7))
        self.assertEqual(self.commands.document.revision, 0)
        line = self.construct("angle", start_mm=[1, 2], angle_deg=30, length_mm=10)
        self.assertPointAlmostEqual(line["end"], (1 + 5 * sqrt(3), 7))
        self.commands.undo(**self.commands.guard())
        self.assertFalse(self.commands.document.drawing.entities)

    def test_parallel_line_distance_and_through_point(self):
        source = self.line([1, 2], [7, 10])
        for line in (
            self.construct("parallel_distance", line=source, distance_mm=5),
            self.construct("parallel_point", line=source, point_mm=[0, 9]),
        ):
            self.assertPointAlmostEqual(line["start"], (-3, 5))
            self.assertPointAlmostEqual(line["end"], (3, 13))
            self.assertAlmostEqual(dist(line["start"], line["end"]), 10)

    def test_angle_bisector_uses_the_selected_rays(self):
        first = {**self.line([1, 2], [5, 2]), "pick_mm": [4, 2]}
        second = {**self.line([1, 2], [1, -2]), "pick_mm": [1, -1]}
        line = self.construct("bisector", first=first, second=second, length_mm=10, solution=0)
        self.assertPointAlmostEqual(line["start"], (1, 2))
        self.assertPointAlmostEqual(line["end"], (1 + 5 * sqrt(2), 2 - 5 * sqrt(2)))

    def test_common_tangents_return_all_contact_pairs_and_explicit_choice(self):
        first, second = self.circle([0, 0], 4), self.circle([14, 0], 3)
        spec = {"first": first, "second": second}
        revision = self.commands.document.revision
        preview = self.construct("common_tangent", preview=True, **spec)
        self.assertEqual(self.commands.document.revision, revision)
        self.assertEqual(len(preview["preview"]), 4)
        for row in preview["preview"]:
            # The original saves its common tangent from the second curve to the first.
            a, b = row["end"], row["start"]
            self.assertAlmostEqual(hypot(*a), 4)
            self.assertAlmostEqual(hypot(b[0] - 14, b[1]), 3)
            self.assertAlmostEqual(a[0] * (b[0] - a[0]) + a[1] * (b[1] - a[1]), 0)
        chosen = self.construct("common_tangent", solution=2, **spec)
        self.assertEqual(chosen["start"], preview["preview"][2]["start"])

    def test_nested_circles_have_no_common_tangent(self):
        first, second = self.circle([1, 0], 1), self.circle([0, 0], 3)
        revision = self.commands.document.revision
        with self.assertRaises(WorkbenchError):
            self.construct("common_tangent", first=first, second=second)
        self.assertEqual(self.commands.document.revision, revision)

    def test_perpendicular_line_touches_circle_at_its_side_and_line_at_the_foot(self):
        base = self.line([-10, 0], [10, 0])
        curve = {**self.circle([3, 5], 2), "pick_mm": [5, 5]}
        line = self.construct("arc_perpendicular", line=base, curve=curve, solution=0)
        self.assertEqual((line["start"], line["end"]), ([5, 5], [5, 0]))

    def test_parallel_arc_preserves_length_and_selects_the_nearest_tangent(self):
        base = self.line([0, 0], [12, 0])
        curve = {**self.circle([20, 7], 2), "pick_mm": [20, 9]}
        line = self.construct("parallel_arc", line=base, curve=curve, solution=0)
        self.assertEqual((line["start"], line["end"]), ([0, 9], [12, 9]))

    def test_reference_segment_index_preserves_skipped_degenerate_segments(self):
        source = self.commands.create_polyline([[0, 0], [0, 0], [5, 0], [5, 8]], **self.commands.guard())
        line = self.construct("parallel_distance", line={"entity_id": source["entity_id"], "segment_index": 2},
                              distance_mm=2)
        self.assertEqual((line["start"], line["end"]), ([3, 0], [3, 8]))

    def test_mixed_polyline_uses_signed_bulges_in_drawing_order(self):
        segments = [
            {"mode": "line", "end_mm": [20, 0]},
            {"mode": "center_sweep", "center_mm": [20, 10], "sweep_deg": 90},
            {"mode": "chord_radius", "end_mm": [40, 20], "radius_mm": 10, "direction": "clockwise"},
        ]
        result = self.commands.create_polyline_from_segments([0, 0], segments, **self.commands.guard())
        model = self.entity(result["entity_id"])
        self.assertFalse(model["closed"])
        for built, expected in zip(model["vertices"], ([0, 0], [20, 0], [30, 10], [40, 20]), strict=True):
            self.assertPointAlmostEqual(built[:2], expected)
        self.assertAlmostEqual(model["vertices"][1][2], sqrt(2) - 1)
        self.assertAlmostEqual(model["vertices"][2][2], 1 - sqrt(2))
        self.assertEqual(self.commands.document.revision, 1)

    def test_impossible_segment_radius_leaves_the_drawing_blank(self):
        segments = [{"mode": "line", "end_mm": [10, 0]},
                    {"mode": "chord_radius", "end_mm": [18, 0], "radius_mm": 3}]
        with self.assertRaises(WorkbenchError):
            self.commands.create_polyline_from_segments([0, 0], segments, **self.commands.guard())
        self.assertEqual(self.commands.document.revision, 0)

    def test_mixed_polyline_can_smooth_a_new_arc_against_the_previous_line(self):
        from engraving.geometry import bulge_span

        segments = [{"mode": "line", "end_mm": [10, 0]},
                    {"mode": "chord_sweep", "end_mm": [20, 10], "sweep_deg": 60}]
        self.commands.create_polyline_from_segments([0, 0], segments, smooth=True, **self.commands.guard())
        shape, = self.commands.document.drawing.entities
        first, last = shape.geometry.vertices[1:]
        circle = bulge_span(first, last)
        self.assertPointAlmostEqual(circle.center, (10, 10))
        self.assertAlmostEqual(circle.sweep, 90)

    def test_smooth_radius_arcs_need_only_an_endpoint_after_a_previous_segment(self):
        from engraving.segments import segments_of

        specs = [
            {"mode": "line", "end_mm": [20, 0]},
            {"mode": "chord_radius", "end_mm": [28, 6]},
            {"mode": "chord_radius", "end_mm": [36, 5]},
        ]
        try:
            self.commands.create_polyline_from_segments([0, 0], specs, smooth=True, **self.commands.guard())
        except WorkbenchError as error:
            self.fail(f"A previous segment supplies the direction for a smooth radius arc. {error}")
        entity, = self.commands.document.drawing.entities
        line, first, second = segments_of(entity.geometry)
        self.assertPointAlmostEqual(line.end, (20, 0))
        self.assertPointAlmostEqual(first.arc.center, (20, 25 / 3))
        self.assertPointAlmostEqual(first.end, (28, 6))
        self.assertPointAlmostEqual(second.arc.center, (28 + 780 / 199, 6 - 455 / 398))
        self.assertPointAlmostEqual(second.end, (36, 5))

    def test_smooth_endpoint_arc_rejects_explicit_direction_or_size(self):
        for override in ({"direction": "clockwise"}, {"major": True}, {"direction": "wrong"}):
            with self.subTest(override=override):
                specs = [
                    {"mode": "line", "end_mm": [20, 0]},
                    {"mode": "chord_radius", "end_mm": [28, 6], **override},
                ]
                with self.assertRaises(WorkbenchError):
                    self.commands.create_polyline_from_segments(
                        [0, 0], specs, smooth=True, **self.commands.guard()
                    )
                self.assertEqual(self.commands.document.revision, 0)

    def test_auto_connected_polyline_merges_open_endpoint_atomically(self):
        existing = self.commands.create_polyline([[20, 5], [10, 0]], **self.commands.guard())["entity_id"]
        segments = [{"mode": "line", "end_mm": [10, 0]}]
        preview = self.commands.create_polyline_from_segments([0, 0], segments,
            auto_connect=True, preview=True, **self.commands.guard())
        self.assertEqual(preview["consumed_entity_ids"], [existing])
        self.assertEqual(self.commands.document.revision, 1)
        result = self.commands.create_polyline_from_segments([0, 0], segments,
            auto_connect=True, **self.commands.guard())
        self.assertEqual(self.entity(result["entity_id"])["vertices"][-1], [20, 5, 0])
        self.assertEqual(len(self.commands.document.drawing.entities), 1)
        self.commands.undo(**self.commands.guard())
        self.assertEqual(self.commands.document.drawing.entities[0].id, existing)

    def test_auto_connect_leaves_locked_path_and_creates_a_separate_segment(self):
        self.commands.create_layer("LOCKED_EDGE", **self.commands.guard())
        original = self.commands.create_polyline(
            [[30, 60], [50, 60]], layer="LOCKED_EDGE", **self.commands.guard()
        )["entity_id"]
        self.commands.update_layer("LOCKED_EDGE", locked=True, **self.commands.guard())
        before = self.commands.guard()
        original_record = self.entity(original)
        specs = [{"mode": "line", "end_mm": [30, 60]}]
        try:
            preview = self.commands.create_polyline_from_segments(
                [25, 60], specs, auto_connect=True, preview=True, **before
            )
        except WorkbenchError as error:
            self.fail(f"A locked reference must allow an independent line. {error}")
        self.assertEqual(preview["consumed_entity_ids"], [])
        self.assertEqual(self.commands.guard(), before)
        drawn = self.commands.create_polyline_from_segments([25, 60], specs, auto_connect=True, **before)
        self.assertEqual(self.entity(drawn["entity_id"])["vertices"], [[25, 60, 0], [30, 60, 0]])
        self.assertEqual(self.entity(original), original_record)

    def test_radius_arc_proposes_four_choices_and_two_at_a_semicircle(self):
        for radius, count in ((10, 4), (5, 2)):
            result = self.commands.construct_arc(
                {"mode": "two_point", "start_mm": [0, 0], "end_mm": [10, 0], "radius_mm": radius},
                preview=True, **self.commands.guard()
            )
            self.assertEqual(len(result["preview"]), count)

    def test_arc_through_angles_can_sweep_clockwise_and_length_is_exact(self):
        for params, angles in (
            ({"mode": "center_angles", "start_deg": 350, "end_deg": 10}, (10, 350)),
            ({"mode": "center_length", "start_deg": 0, "length_mm": -5 * 3.141592653589793}, (270, 360)),
        ):
            result = self.commands.construct_arc({"center_mm": [5, 8], "radius_mm": 10, **params},
                                                 **self.commands.guard())
            row = self.entity(result["entity_id"])
            self.assertAlmostEqual(row["start_angle"], angles[0])
            self.assertAlmostEqual(row["end_angle"], angles[1])

    def test_arc_length_accepts_the_original_start_point_and_direction_pick(self):
        result = self.commands.construct_arc(
            {"mode": "center_length", "center_mm": [60, 10], "radius_mm": 10,
             "length_mm": 15.707963267948966, "start_mm": [70, 10], "direction_point_mm": [62, 19]},
            **self.commands.guard()
        )
        shape = self.entity(result["entity_id"])
        self.assertEqual(shape["center"], [60, 10])
        self.assertAlmostEqual(shape["start_angle"], 0)
        self.assertAlmostEqual(shape["end_angle"], 90)

    def test_tangent_radius_circle_between_two_lines_has_correct_offset(self):
        first = self.line([0, 0], [20, 0])
        second = self.line([0, 0], [0, 20])
        options = self.commands.construct_arc({"mode": "tangent_two", "first": first, "second": second,
            "radius_mm": 4, "circle": True}, preview=True, **self.commands.guard())["preview"]
        self.assertEqual({tuple(row["center"]) for row in options}, {(4, 4), (-4, 4), (4, -4), (-4, -4)})

    def test_one_figure_tangency_excludes_a_coincident_circle(self):
        reference = self.circle([0, 0], 10)
        reply = self.commands.construct_arc({"mode": "tangent_one", "first": reference, "point_mm": [10, 0],
            "radius_mm": 10, "circle": True}, preview=True, **self.commands.guard())
        self.assertEqual([row["center"] for row in reply["preview"]], [[20, 0]])

    def test_three_line_tangency_includes_the_triangle_incircle(self):
        first = self.line([0, 0], [10, 0])
        second = self.line([0, 0], [0, 10])
        third = self.line([10, 0], [0, 10])
        options = self.commands.construct_arc({"mode": "tangent_three", "first": first, "second": second,
            "third": third, "circle": True}, preview=True, **self.commands.guard())["preview"]
        radius = 10 / (2 + sqrt(2))
        incircle = min(options, key=lambda row: abs(row["radius"] - radius))
        self.assertAlmostEqual(incircle["radius"], radius)
        self.assertPointAlmostEqual(incircle["center"], (radius, radius))

    def test_double_line_places_two_edges_at_half_width_with_one_undo(self):
        result = self.commands.create_double_line([[0, 0], [10, 0]], 4, **self.commands.guard())
        shapes = [self.entity(key) for key in result["entity_ids"]]
        self.assertEqual({shape["vertices"][0][1] for shape in shapes}, {2.0, -2.0})
        self.assertEqual(self.commands.document.revision, 1)
        self.commands.undo(**self.commands.guard())
        self.assertFalse(self.commands.document.drawing.entities)

    def test_spline_ends_at_final_fit_point_and_preserves_open_flag(self):
        result = self.commands.create_spline([[0, 0], [10, 4], [20, 0]], **self.commands.guard())
        shape = self.entity(result["entity_id"])
        self.assertFalse(shape["closed"])
        self.assertPointAlmostEqual(shape["vertices"][0][:2], (0, 0))
        self.assertPointAlmostEqual(shape["vertices"][-1][:2], (20, 0))
        self.assertGreater(len(shape["vertices"]), 3)

    def test_open_spline_matches_native_bezier_spans(self):
        from ezdxf.math import Bezier4P, Vec3

        from engraving.segments import segments_of

        # Control points recorded by JDPaint 5.21 with the default Bézier option.
        controls = [(48, 38), (50.04361725, 42.24804306), (53.62924957, 48.06819153),
                    (58, 48), (61.90932083, 47.93901062), (66.44673920, 43.16734695),
                    (70, 44), (72.80909729, 44.65826797), (75.00308990, 48.81923294), (76, 52)]
        self.commands.create_spline(controls[::3], **self.commands.guard())
        pieces = segments_of(self.commands.document.drawing.entities[0].geometry)
        for index in range(0, len(controls) - 1, 3):
            native = Bezier4P(Vec3.list(controls[index:index + 4]))
            for sample in range(21):
                spot = native.point(sample / 20)
                at = (spot.x, spot.y)
                error = min(dist(at, edge.at(edge.closest_parameter(at))) for edge in pieces)
                self.assertLessEqual(error, 0.00501, (at, error))

    def test_closed_spline_matches_anchors_and_shared_seam_tangent(self):
        from engraving.drawing_curves import _closed_beziers, spline_shape
        from ezdxf.math import Vec3

        points = [(0, 0), (7, 0), (9, 5), (-2, 8)]
        spans = list(_closed_beziers(points))
        self.assertEqual(len(spans), len(points))
        for i, (a, b, c, d) in enumerate(spans):
            self.assertEqual(a, Vec3(points[i]))
            self.assertEqual(d, Vec3(points[(i+1) % len(points)]))
            e, f, _, h = spans[(i+1) % len(points)]
            self.assertTrue(((d-c)/d.distance(a)).isclose((f-e)/h.distance(e)))
        tangent = ((spans[0][0]-spans[-1][0]).normalize() +
                   (spans[1][0]-spans[0][0]).normalize()).normalize()
        self.assertTrue((spans[0][1]-spans[0][0]).normalize().isclose(tangent))

        shape = spline_shape(points, closed=True)
        self.assertTrue(shape.closed)
        self.assertEqual(shape, spline_shape([*points, points[0]], closed=True))
        self.assertNotEqual(shape.vertices[0].xy, shape.vertices[-1].xy)

    def test_closed_spline_stays_within_linear_memory_for_many_points(self):
        from math import cos, sin, tau
        from tracemalloc import get_traced_memory, start, stop

        from engraving.drawing_curves import _closed_beziers

        count = 1536
        points = [(100 * cos(tau * i / count), 100 * sin(tau * i / count)) for i in range(count)]
        start()
        try:
            spans = sum(1 for _ in _closed_beziers(points))
            _, peak = get_traced_memory()
        finally:
            stop()
        self.assertEqual(spans, count)
        self.assertLess(peak, 6 * 1024 * 1024)

    def test_zero_spline_tangent_is_rejected_without_a_partial_edit(self):
        with self.assertRaises(WorkbenchError):
            self.commands.create_spline([[0, 0], [20, 0]], start_tangent_mm=[0, 0], end_tangent_mm=[1, 0],
                                        **self.commands.guard())
        self.assertEqual(self.commands.document.revision, 0)

    def test_spline_preserves_turns_collinear_with_the_chord(self):
        result = self.commands.create_spline([[0, 0], [100, 0]], start_tangent_mm=[-1, 0], end_tangent_mm=[-1, 0],
                                             **self.commands.guard())
        xs = [row[0] for row in self.entity(result["entity_id"])["vertices"]]
        self.assertLess(xs[1], 0)
        self.assertGreater(xs[-2], 100)
        self.assertAlmostEqual(min(xs), -4.433105395, delta=0.005)
        self.assertAlmostEqual(max(xs), 104.433105395, delta=0.005)
