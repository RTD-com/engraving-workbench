"""A-201, public analytic witnesses and user-facing entry points. No external samples."""

from fractions import Fraction
from math import inf, nextafter, ulp
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from engraving.commands import Commands
from engraving.document import Document, Drawing, Entity, WorkbenchError
from engraving.geometry import Arc, Circle, Line, Polyline, Vertex, make_polyline
from engraving.geometry_review import REVIEW_VERTEX_LIMIT, review_geometry


class GeometryReviewTests(unittest.TestCase):
    def setUp(self):
        self.c = Commands()

    def state(self):
        doc = self.c.document
        return (doc, doc.drawing, self.c.guard(), doc.selection, doc.selection_epoch,
                tuple(doc._history), doc._index, doc._saved)

    def test_signed_far_origins_small_resolved_rounded_and_collapsed_circles(self):
        base = 2.0**30
        for x in (base, -base):
            p = ulp(x)
            before = self.state()
            for preview in (True, False):
                with self.assertRaises(WorkbenchError):
                    self.c.create_circle((x, 0), p / 4, preview=preview, **self.c.guard())
                self.assertEqual(self.state(), before)
            for radius, status in ((8*p, "no_issue_detected"), (1.25*p, "notice"), (.25*p, "loss")):
                info = review_geometry(Circle((x, 0), radius))
                self.assertEqual(info["status"], status)
                expected = max(abs(Fraction(x + sign*radius) - Fraction(x) - sign*Fraction(radius))
                               for sign in (-1, 1))
                self.assertEqual(info["max_axis_radius_error_mm"], float(expected))
                self.assertIsNone(info["physical_tolerance_mm"])
            item = self.c.create_circle((x, 0), 8*p, **self.c.guard())["entity_id"]
            plain = self.c.get_entity(self.c.document.id, item)
            self.assertNotIn("geometry_review", plain)
            report = self.c.get_entity(**self.c.guard(), entity_id=item, review_precision=True)
            self.assertNotIn("radius", report)
            self.assertEqual(report["geometry_review"]["length_unit"], "mm")

    def test_signed_raw_angles_and_readback_do_not_treat_equal_endpoints_as_full_turn(self):
        cases = ((350, 10, 20, False), (10, 350, 340, False), (10, 370, 360, True),
                 (10, -350, 360, True), (10, 10, 0, False), (10, 730, 360, True))
        entities = tuple(Entity(str(i), Arc((-2., 4.), 3., a, b)) for i, (a, b, _, _) in enumerate(cases))
        self.c.document = Document(Drawing(entities=entities))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "angles.cad.json"
            self.c.save_project_as(path, **self.c.guard())
            self.c.open_project(path, **self.c.guard())
            for i, (a, b, sweep, closed) in enumerate(cases):
                before = self.state()
                shape = self.c.get_entity(self.c.document.id, str(i))
                report = self.c.get_entity(**self.c.guard(), entity_id=str(i), review_precision=True)["geometry_review"]
                self.assertEqual((shape["type"], shape["start_angle"], shape["end_angle"]), ("ARC", a, b))
                self.assertEqual((report["sweep_deg"], report["closed"]), (sweep, closed))
                self.assertEqual(report["status"], "loss" if i in (4, 5) else "no_issue_detected")
                self.assertEqual(self.state(), before)

    def test_extreme_partial_span_does_not_pass_as_full_circle(self):
        shape = Arc((0, 0), 3., nextafter(0., inf), 360.)
        report = review_geometry(shape)
        self.assertEqual(report["status"], "loss")
        self.assertIn("sweep_collapsed", [issue["code"] for issue in report["issues"]])

    def test_signed_bulges_and_inactive_tail_count_only_real_source_segments(self):
        vertices = [(1, 1, 1), (9, 1, -1), (9, 5, .5)]
        for closed, counts in ((False, {"ccw": 1, "cw": 1}), (True, {"ccw": 2, "cw": 1})):
            row = review_geometry(make_polyline(vertices, closed))
            self.assertEqual((row["source_segment_counts"], row["closed"]), (counts, closed))
            self.assertEqual([i["code"] for i in row["issues"]], [] if closed else ["inactive_tail"])
        for sign in (-1, 1):
            value = sign * nextafter(1e-14, 0.)
            row = review_geometry(make_polyline([(0, 0, value), (10, 0, 0)], False))
            self.assertEqual(row["issues"], [{"code": "bulge_lost", "count": 1, "first_segment": 0}])
            before = self.state()
            for preview in (True, False):
                with self.assertRaises(WorkbenchError):
                    self.c.create_polyline([(0, 0, value), (10, 0, 0)], preview=preview, **self.c.guard())
                self.assertEqual(before, self.state())
            resolved = review_geometry(make_polyline([(0, 0, sign*1e-13), (10, 0, 0)], False))
            self.assertNotEqual(resolved["status"], "loss")

    def test_no_inferred_closure_or_deletion_of_repeated_source_points(self):
        source = [(0, 0), (0, 0), (2, 2), (0.000001, 0)]
        item = self.c.create_polyline(source, **self.c.guard())["entity_id"]
        report = self.c.get_entity(**self.c.guard(), entity_id=item, review_precision=True)["geometry_review"]
        self.assertFalse(report["closed"])
        self.assertEqual(report["issues"][0], {"code": "repeated_vertex", "count": 1, "first_segment": 0})
        self.c.move_entities([item], (0, 3.), **self.c.guard())
        self.assertEqual(self.c.get_entity(self.c.document.id, item)["vertices"][:2], [[0, 3, 0]]*2)

    def test_one_bad_displacement_cancels_whole_move_and_copy(self):
        x = float(2**30)
        near = self.c.create_line((0, 0), (3, 5), **self.c.guard())["entity_id"]
        far = self.c.create_line((x, 0), (x+2, 1), **self.c.guard())["entity_id"]
        for command in (self.c.move_entities, self.c.copy_entities):
            before = self.state()
            with self.assertRaises(WorkbenchError) as failure:
                command([near, far], (ulp(x)/4, 0), **self.c.guard())
            self.assertEqual(failure.exception.code, "UNREPRESENTABLE_EDIT")
            self.assertEqual(before, self.state())
        self.c.move_entities([far], (ulp(x), 0), **self.c.guard())
        self.assertEqual(self.c.get_entity(self.c.document.id, far)["start"][0], nextafter(x, inf))

    def test_existing_similarity_commands_reject_collapsed_vertices_without_partial_commit(self):
        # Scaling around a far pivot can map distinct near-zero points to one stored float.
        item = self.c.create_line((0., 0.), (1., 0.), **self.c.guard())["entity_id"]
        original = self.state()
        with self.assertRaises(WorkbenchError):
            self.c.scale_entities([item], (2.0**58, 0), .5, **self.c.guard())
        self.assertEqual(original, self.state())
        # A mathematically identical operation must not round-trip through the distant pivot.
        self.c.rotate_entities([item], (2.0**58, 0), 360, **self.c.guard())
        self.assertEqual(original, self.state())

    def test_review_limit_stale_versions_and_late_change_do_not_return_false_success(self):
        shape = Polyline(tuple(Vertex(i, 0) for i in range(REVIEW_VERTEX_LIMIT + 1)), False)
        self.c.document = Document(Drawing(entities=(Entity("long", shape),)))
        report = self.c.get_entity(**self.c.guard(), entity_id="long", review_precision=True)["geometry_review"]
        self.assertEqual(report["status"], "not_checked")
        with self.assertRaises(WorkbenchError):
            self.c.get_entity(self.c.document.id, "long", review_precision=True)
        def swap(geo):
            self.c.document = Document(Drawing(entities=(Entity("long", Line((0,0),(1,1))),)))
            return review_geometry(geo)
        with patch("engraving.geometry_review.review_geometry", side_effect=swap), self.assertRaises(WorkbenchError) as failure:
            self.c.get_entity(**self.c.guard(), entity_id="long", review_precision=True)
        self.assertEqual(failure.exception.code, "STALE_DOCUMENT")

    def test_explicit_inch_dxf_converts_once_then_native_reopen_preserves_mm(self):
        with TemporaryDirectory() as folder:
            source, project = Path(folder) / "units.dxf", Path(folder) / "converted.cad.json"
            raw = ezdxf.new("R2010")
            raw.units = 1
            raw.modelspace().add_line((0, 0), (1, 0))
            raw.saveas(source)
            before = self.state()
            with self.assertRaises(WorkbenchError) as mismatch:
                self.c.import_dxf(source, source_unit="mm", **self.c.guard())
            self.assertEqual(mismatch.exception.code, "UNIT_MISMATCH")
            self.assertEqual(self.state(), before)
            self.c.import_dxf(source, source_unit="in", **self.c.guard())
            key = self.c.document.drawing.entities[0].id
            self.c.save_project_as(project, **self.c.guard())
            self.c.open_project(project, **self.c.guard())
            self.assertEqual(self.c.get_entity(self.c.document.id, key)["end"], [25.4, 0])
            self.assertEqual(self.c.get_entity(**self.c.guard(), entity_id=key,
                                               review_precision=True)["geometry_review"]["length_unit"], "mm")

    def test_cross_zero_dxf_independent_entity_readback(self):
        self.c.document = Document(Drawing(entities=(Entity("curve", Arc((1., 2.), 4., 350., 10.)),)))
        with TemporaryDirectory() as folder:
            target = Path(folder) / "curve.dxf"
            self.c.export_dxf(target, **self.c.guard())
            curve, = ezdxf.readfile(target).modelspace().query("ARC")
            self.assertEqual((tuple(curve.dxf.center)[:2], curve.dxf.radius), ((1., 2.), 4.))
            self.assertEqual((curve.dxf.start_angle, curve.dxf.end_angle), (350., 10.))

    def test_actual_desktop_single_selection_button_and_clear_on_change(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QEvent
        from PySide6.QtWidgets import QApplication
        from engraving.desktop import WorkbenchWindow
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as folder:
            window = WorkbenchWindow(Path(folder))
            try:
                c = window.commands
                item = c.create_circle((1, 2), 3, **c.guard())["entity_id"]
                app.processEvents()
                self.assertTrue(window.geometry_review_button.isEnabled())
                before = c.guard(), c.document.selection_epoch
                window.geometry_review_button.click()
                self.assertIn("毫米", window.geometry_review_text.text())
                expected = c.get_entity(**c.guard(), entity_id=item, review_precision=True)
                self.assertTrue(expected["geometry_review"]["closed"])
                self.assertIn("闭合", window.geometry_review_text.text())
                self.assertEqual((c.guard(), c.document.selection_epoch), before)
                c.select_entities([])
                app.processEvents()
                self.assertTrue(window.geometry_review_text.isHidden())
                self.assertEqual(window.geometry_review_text.text(), "")
            finally:
                window.hide()
                window.deleteLater()
                app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()
