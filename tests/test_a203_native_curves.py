"""A-203 public synthetic checks through the installed bridge schema and application commands."""
import json
import unittest

from engraving import cam, storage
from engraving.document import WorkbenchError
from engraving.geometry import CurveChain, Polyline, bounds_of, geometry_dict, mirror
from engraving.geometry_review import review_geometry
from engraving.segments import is_closed, segments_of
from test_s05_drawing_batch import confirm_input, read_input
import test_s17_split_convex_line_toolpath as registered


def chain(steps, closure="open", start=(0, 0)):
    return {"kind": "curve", "layer": "0", "spec":
            {"mode": "segments", "start_mm": list(start), "steps": steps, "closure": closure}}


def fit(points, closed=False, **extras):
    return {"kind": "curve", "layer": "0", "spec":
            {"mode": "fit", "points_mm": points, "closed": closed, **extras}}


def mixed():
    return [{"kind": "line", "end": [6, 0]},
            {"kind": "arc", "end": [6, 4], "bulge": -1},
            {"kind": "cubic", "end": [0, 0], "out_control": [4, 7], "in_control": [-2, 4]}]


class NativeCurveTests(unittest.TestCase):
    tool = registered.SplitConvexLineToolpathTests.tool
    setUp = registered.SplitConvexLineToolpathTests.setUp

    def make(self, *items):
        before = self.c.document.drawing
        preview = self.tool("preview_drawing_batch", {"items": list(items), **self.c.guard()})
        self.assertIs(self.c.document.drawing, before)
        result = self.tool("confirm_drawing_batch", confirm_input(preview))
        self.assertEqual(result["entities"], self.tool("read_drawing_batch_result", read_input(result))["entities"])
        return self.c.document.drawing.entities[-len(items):]

    def test_single_ordered_entity_chooses_analytic_bulge_and_exact_cubic_controls(self):
        e, = self.make(chain(mixed(), "joined"))
        self.assertIsInstance(e.geometry, CurveChain)
        g = e.geometry
        self.assertTrue(is_closed(g))
        self.assertEqual(geometry_dict(g)["steps"], mixed())
        report = review_geometry(g)
        self.assertEqual(report["source_segment_counts"], {"line": 1, "cw": 1, "cubic": 1})
        self.assertEqual(report["seam_anchor_mm"], [0, 0])
        # Reflection changes the handedness of the arc, not traversal order or handle roles.
        flipped = mirror(g, (0, 0), (0, 1))
        self.assertEqual(flipped.steps[1].bulge, 1)
        self.assertEqual(flipped.steps[2].handles, ((-4, 7), (2, 4)))
        self.c.move_entities([e.id], [3, -1], **self.c.guard())
        moved, = self.c.document.drawing.entities
        self.assertEqual(moved.geometry.start, (3, -1))
        self.assertEqual(moved.geometry.steps[2].handles, ((7, 6), (1, 3)))
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.entities, (e,))
        self.c.undo(**self.c.guard())
        self.assertFalse(self.c.document.drawing.entities)

    def test_close_flag_is_not_endpoint_equality_and_no_tolerance_bridge(self):
        opened, loop, with_line = self.make(chain(mixed()), chain(mixed(), "joined"),
                                             chain(mixed()[:2], "line"))
        self.assertFalse(is_closed(opened.geometry))
        self.assertTrue(review_geometry(opened.geometry)["ends_coincident"])
        self.assertTrue(is_closed(loop.geometry))
        self.assertIsInstance(with_line.geometry, Polyline)
        closing = list(with_line.geometry.segments())[-1]
        self.assertEqual((closing[0].xy, closing[0].bulge, closing[1].xy), ((6, 4), 0, (0, 0)))
        nearly = mixed()
        nearly[-1]["end"] = [1e-12, 0]
        with self.assertRaises(WorkbenchError):
            self.c.preview_drawing_batch([chain(nearly, "joined")], **self.c.guard())

    def test_fit_passes_through_points_and_periodic_seam_tangents(self):
        pts = [[-2, 0], [3, 4], [7, -1], [5, -5]]
        a, b = self.make(fit(pts, directions=[[0, 1], [-1, 0]]), fit(pts, True))
        self.assertEqual([s.end for s in a.geometry.steps], list(map(tuple, pts[1:])))
        self.assertEqual(a.geometry.steps[0].handles[0][0], -2)
        self.assertGreater(a.geometry.steps[0].handles[0][1], 0)
        self.assertEqual(a.geometry.steps[-1].handles[1][1], -5)
        self.assertGreater(a.geometry.steps[-1].handles[1][0], 5)
        g = b.geometry
        self.assertEqual(len(g.steps), len(pts))
        self.assertEqual(g.steps[-1].end, g.start)
        for axis in (0, 1):
            self.assertAlmostEqual(g.steps[0].handles[0][axis] - g.start[axis],
                                   g.start[axis] - g.steps[-1].handles[1][axis])
        self.assertEqual(review_geometry(g)["source_segment_counts"], {"cubic": 4})

    def test_one_object_from_three_point_arc_interpolated_spans_and_clockwise_sweep(self):
        steps = [{"kind": "three_point", "through": [2, -2], "end": [4, 0]},
                 {"kind": "fit", "through": [[6, 4], [10, 2], [12, 5]]},
                 {"kind": "chord_sweep", "end": [20, 8], "sweep_deg": -120}]
        e, = self.make(chain(steps))
        g = e.geometry
        self.assertEqual(len(g.steps), 5)
        self.assertAlmostEqual(g.steps[0].bulge, 1)
        self.assertLess(g.steps[-1].bulge, 0)
        self.assertEqual([q.end for q in g.steps[1:4]], [(6, 4), (10, 2), (12, 5)])
        self.assertTrue(all(len(q.handles) == 2 for q in g.steps[1:4]))
        self.assertFalse(is_closed(g))

    def test_plain_line_and_arc_keep_old_geometry_and_project_schema(self):
        e, = self.make(chain(mixed()[:2]))
        self.assertIsInstance(e.geometry, Polyline)
        self.assertEqual(segments_of(e.geometry)[1].arc.sweep, -180)
        path = self.workspace/"plain.cad.json"
        storage.save_project(self.c.document.drawing, path)
        self.assertEqual(json.loads(path.read_text("utf-8"))["schema_version"], 2)
        self.assertEqual(storage.read_project(path).entities, (e,))

    def test_native_mixed_persistence_handles_and_strict_old_version_boundary(self):
        e, p = self.make(chain(mixed(), "joined"), {"kind": "basic", "layer": "0",
                                                    "spec": {"mode": "point", "position_mm": [6, 8]}})
        path = self.workspace/"mixed.cad.json"
        storage.save_project(self.c.document.drawing, path)
        data = json.loads(path.read_text("utf-8"))
        self.assertEqual((data["schema_version"], data["curve_base_schema_version"], data["base_schema_version"]),
                         (25, 24, 2))
        self.assertEqual(storage.read_project(path).entities, (e, p))
        for damage in ("downgrade", "gap", "extra", "hidden"):
            bad = json.loads(path.read_text("utf-8"))
            if damage == "downgrade":
                bad["schema_version"] = bad.pop("curve_base_schema_version")
            elif damage == "gap":
                bad["entities"][0]["steps"][-1]["end"] = [0, 1e-12]
            elif damage == "extra":
                bad["entities"][0]["steps"][1]["out_control"] = [0, 1]
            else:
                bad["entities"] = bad["entities"][1:]
            broken = self.workspace/(damage+".cad.json")
            broken.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(WorkbenchError):
                storage.read_project(broken)

    def test_native_never_turns_into_r12_or_cam_chords(self):
        e, = self.make(chain(mixed(), "joined"))
        target = self.workspace/"would-overwrite.dxf"
        target.write_bytes(b"keep-target")
        with self.assertRaises(WorkbenchError):
            storage.export_dxf(self.c.document.drawing, target)
        self.assertEqual(target.read_bytes(), b"keep-target")
        with self.assertRaises(WorkbenchError) as ctx:
            cam.preview([e], {})
        self.assertEqual(ctx.exception.code, "UNSUPPORTED_GEOMETRY")

    def test_control_hull_is_not_curve_bounds(self):
        e, = self.make(chain([{"kind": "cubic", "out_control": [0, 16], "in_control": [8, 16], "end": [8, 0]}]))
        self.assertAlmostEqual(bounds_of(e.geometry).max_y, 12)

    def test_closed_fit_and_unrepresentable_options_reject_without_history(self):
        bad = (fit([[0, 0], [2, 2]], True), fit([[0, 0], [1, 2], [0, 0]], True),
               fit([[0, 0], [1, 1], [2, 4]], True, directions=[[1, 0], [-1, 0]]),
               fit([[0, 0], [4, 4]], directions=[[0, 0], [2, 1]]),
               chain([{"kind": "arc", "end": [5, 4], "bulge": 1e-24}]),
               chain([{"kind":"line", "end":[1, 0], "bulge":1}]),
               fit([[10**12, 0], [10**12 + 2**-13, 2]]),
               chain([{"kind":"line","end":[1, 0]}]*257))
        for row in bad:
            with self.subTest(row=row), self.assertRaises(WorkbenchError):
                self.c.preview_drawing_batch([chain(mixed()), row], **self.c.guard())
            self.assertFalse(self.c.document.can_undo)

    def test_ticket_decline_and_supersession_neither_replays_nor_writes(self):
        args = {"items": [chain(mixed())], **self.c.guard()}
        first = self.c.preview_drawing_batch(**args)
        second = self.c.preview_drawing_batch(**args)
        with self.assertRaises(WorkbenchError):
            self.c.confirm_drawing_batch(**confirm_input(first))
        self.c.confirm_drawing_batch(**(confirm_input(second) | {"confirmed": False}))
        with self.assertRaises(WorkbenchError):
            self.c.confirm_drawing_batch(**confirm_input(second))
        self.assertFalse(self.c.document.can_undo)
