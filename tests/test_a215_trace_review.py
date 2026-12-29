"""Deterministic queue interleavings; Qt stdio/mouse acceptance is tested separately."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import WorkbenchError
from engraving.geometry import Polyline
from engraving.image_trace import TracePath
from engraving.raster import RasterSource, build_calibration
from engraving.trace_session import TraceSession, _edge_geometry, _settings


def synthetic_ring():
    w, h = 16, 11
    ink = {(x, y) for x in range(2, 11) for y in range(2, 8)
           if not (4 <= x <= 6 and 4 <= y <= 5)}
    gray = bytes(0 if (x, y) in ink else 255 for y in range(h) for x in range(w))
    return RasterSource(w, h, b"".join(bytes([n, n, n, 255]) for n in gray), gray)


class Queued(TraceSession):
    def __init__(self, commands):
        super().__init__(commands)
        self.queue = []

    def _submit(self, job, stage, action):
        self.queue.append((job.id, stage, action))

    def advance(self):
        job_id, stage, action = self.queue.pop(0)
        try:
            value, error = action(), None
        except WorkbenchError as exc:
            value, error = None, exc
        self._finished(job_id, stage, value, error)


class TraceReviewTests(unittest.TestCase):
    def setUp(self):
        self.commands = Commands()
        self.s = Queued(self.commands)
        self.commands.trace_session = self.s
        self.addCleanup(self.s.close)
        self.src = synthetic_ring()
        self.g = self.commands.guard()
        self.cfg = dict(mode="both", threshold=0, calibration=dict(
            p0_px=[1, 1], p1_px=[9, 1], length_mm=16, origin_mm=[20, 30]))
        self.load()
    def load(self):
        with patch("engraving.trace_session.load_raster", return_value=self.src):
            self.j = self.s.start_image_trace("synthetic.png", **self.g, settings=self.cfg)["job_id"]
            self.s.advance()
        self.s.advance()
    def prep(self):
        job = self.s.job
        response = self.s.apply_image_trace(self.j, **self.g, expected_review_revision=job.review_revision)
        self.s.advance()
        return response
    def confirm(self):
        return self.s.confirm_local_trace(self.j, **self.g, expected_review_revision=self.s.job.review_revision,
                                          confirm_issues=True)
    def test_frozen_edges_do_not_fit_or_infer_pockets(self):
        with patch("engraving.trace_session.fit_reviewed_paths", side_effect=AssertionError("no smoothing")):
            self.prep()
            frozen = tuple(g for _,g in self.s.job.prepared_items)
            self.assertEqual(len(frozen), 2)
            self.assertTrue(all(isinstance(g, Polyline) and g.closed for g in frozen))
            self.assertEqual(self.g, self.commands.guard())
            self.confirm()
        drawing = self.commands.document.drawing
        self.assertEqual(tuple(e.geometry for e in drawing.entities), frozen)
        self.assertFalse(drawing.contour_roles)
        self.commands.undo(**self.commands.guard())
        self.assertFalse(self.commands.document.drawing.entities)
        self.commands.redo(**self.commands.guard())
        self.assertEqual(self.commands.document.drawing, drawing)
    def test_external_approval_cannot_commit_and_private_method_not_registered(self):
        self.prep()
        self.assertNotIn("confirm_local_trace", PUBLIC_TOOLS)
        with self.assertRaises(WorkbenchError):
            self.commands.call_local("confirm_local_trace", {}, Path.cwd())
        self.assertFalse(self.commands.document.drawing.entities)
        self.assertTrue(self.s.get_image_trace(self.j)["awaiting_local_confirmation"])
        self.assertNotIn("trace_proposal_id", self.s.get_image_trace(self.j))
    def test_preparation_is_required_and_cancel_before_completion_leaves_no_entities(self):
        with self.assertRaises(WorkbenchError):
            self.confirm()
        self.s.prepare_local_trace(self.j, **self.g, expected_review_revision=0)
        self.s.cancel()
        self.s.advance()
        self.assertEqual(self.s.job.status, "cancelled")
        self.assertEqual(self.g, self.commands.guard())
    def test_review_change_invalidates_prepared_results(self):
        self.prep()
        saved = self.s.job.review_revision
        self.s.change_roles({next(iter(self.s.job.paths)): "ignored"})
        with self.assertRaises(WorkbenchError):
            self.s.confirm_local_trace(self.j, **self.g, expected_review_revision=saved, confirm_issues=True)
        self.assertIsNone(self.s.job.prepared_items)
    def test_withdrawal_must_match_current_request_or_shutdown(self):
        r = self.prep()
        self.s.withdraw_external("old")
        self.assertTrue(self.s.job.prepared_items)
        self.s.withdraw_external(r["trace_proposal_id"])
        with self.assertRaises(WorkbenchError):
            self.confirm()
        self.assertEqual(self.g, self.commands.guard())
    def test_expired_and_changed_project_do_not_commit(self):
        self.prep()
        self.s.job.expires = 0
        with self.assertRaises(WorkbenchError):
            self.confirm()
        self.assertIsNone(self.s.job.prepared_items)
        self.prep()
        self.commands.create_line((1, 1), (2, 2), **self.g)
        with self.assertRaises(WorkbenchError):
            self.confirm()
        self.assertEqual(len(self.commands.document.drawing.entities), 1)
    def test_persisted_geometry_has_no_raster_or_source_path(self):
        self.prep()
        self.confirm()
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "reviewed.cad.json"
            self.commands.save_project_as(target, **self.commands.guard())
            text = target.read_text(encoding="utf-8")
            self.assertNotIn("synthetic.png", text)
            self.assertNotIn("trace_proposal_id", text)
            other = Commands()
            other.open_project(target, **other.guard())
            self.assertEqual(other.document.drawing.entities, self.commands.document.drawing.entities)
    def test_far_origin_collapse_rejects_ring(self):
        ring = TracePath("outer:1", ((.5, .5), (1.5, .5), (1.5, 1.5), (.5, 1.5)), True)
        with self.assertRaises(WorkbenchError) as ctx:
            build_calibration((0, 0), (1, 0), 1, origin_mm=(1e18, 1e18))
        self.assertEqual(ctx.exception.code, "INVALID_CALIBRATION")
        c = build_calibration((0, 0), (1000, 0), 1000, origin_mm=(1e18, 1e18))
        with self.assertRaises(WorkbenchError):
            _edge_geometry([ring], {ring.id: "body"}, c, lambda: False)
    def test_bad_options_cannot_replace_existing_review(self):
        for extra in ({"flip_x": 1}, {"mode": "pocket"}, {"image_view":"auto"},
                      {"roi":[True,0,1,2]}, {"checks":[{}] * 65}):
            with self.subTest(extra=extra), self.assertRaises(WorkbenchError):
                self.s.start_image_trace("unused.png", **self.g, settings=extra)
            self.assertEqual(self.j, self.s.job.id)
    def test_settings_copy_detaches_nested_parameters(self):
        o, tracing = _settings({"roi":[1, 1, 10, 6], "checks":[]})
        self.assertEqual(tracing.roi, (1, 1, 10, 6))
        o["roi"][2] = 11
        self.assertEqual(tracing.roi[2], 10)
