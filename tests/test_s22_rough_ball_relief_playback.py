"""Registered v20 point samples and independent continuous spherical-envelope checks."""

from dataclasses import replace
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from math import inf, nextafter
import unittest
from unittest.mock import patch

from engraving import relief_rough_ball_playback as signed
import test_s19_relief_ball_finishing as geom
import test_s21_saved_rough_ball_relief as stored

_INSPECT = "inspect_relief_playback_rough_ball_finish"
_READ = "read_relief_playback_rough_ball_finish_frame"


def dec(value):
    return D(value.numerator)/D(value.denominator) if isinstance(value, F) else D(value)


def flat_reference(point, motion, radius):
    if motion.motion not in ("approach", "cut"):
        return None
    x, y = map(F, point)
    a, b = (tuple(map(F, coords)) for coords in (motion.start_mm, motion.end_mm))
    projected = F(radius)**2-(y-a[1])**2
    left, right = sorted((a[0], b[0]))
    if (min(right, max(left, x))-x)**2 > projected:
        return None
    if a[0] == b[0]:
        return dec(b[2])
    radius_x = dec(projected).sqrt()
    lo, hi = max(dec(left), dec(x)-radius_x), min(dec(right), dec(x)+radius_x)
    slope = dec((b[2]-a[2])/(b[0]-a[0]))
    return dec(a[2]) + ((lo if slope >= 0 else hi)-dec(a[0]))*slope


def sphere_reference(kind, start, end, point, radius):
    """Decimal clipped chord + convex minimizer by independent trisection."""
    if kind not in ("approach", "cut"):
        return None
    a, b = (tuple(map(dec, row)) for row in (start, end))
    x, y = map(dec, point)
    r = dec(radius)
    available = r*r - (a[1]-y)**2
    if available < 0:
        return None
    root = available.sqrt()
    i, j = sorted((a[0], b[0]))
    lo, hi = max(i, x-root), min(j, x+root)
    if lo > hi:
        return None

    def v(at):
        z = b[2] if a[0] == b[0] else a[2] + (at-a[0])*(b[2]-a[2])/(b[0]-a[0])
        return z + r - max(available-(at-x)**2, D(0)).sqrt()

    best = min(v(lo), v(hi))
    for _ in range(245):
        if lo == hi:
            break
        x1, x2 = (2*lo + hi)/3, (lo + 2*hi)/3
        a1, a2 = v(x1), v(x2)
        best = min(best, a1, a2)
        if a1 < a2:
            hi = x2
        else:
            lo = x1
    return best


class RoughBallPlaybackTests(unittest.TestCase):
    fixture = stored.SavedRoughBallTests
    setUp, install, tool, state, save, args, create = (
        fixture.setUp, fixture.install, fixture.tool, fixture.state, fixture.save, fixture.args, fixture.create)

    def bind(self, oid, points):
        first = self.tool(stored._READ, self.c.guard() | dict(operation_id=oid, phase="rough", limit=1))
        return self.c.guard() | dict(operation_id=oid, source_plan_hash=first["plan_hash"], spec={"points_work_mm": points})

    def rejected(self, api, args, code):
        state = self.state()
        error = self.tool(api, args, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertTrue({"samples", "cited_actions", "frames", "phases", "playback_hash"}.isdisjoint(error), error)
        self.assertEqual(self.state(), state)

    def test_exact_algebra_positive_negative_slope_endpoints_tangency_vertical_and_strict_contact(self):
        r = F(5, 8)
        origin = F(347422)
        origin_y = F(-712421)
        for h in (F(0), origin):
            for s in (F(3, 5), F(-2, 3), F(0)):
                first, last = (h+1, origin_y, F(-2)), (h+3, origin_y, -2+2*s)
                for rev in (False, True):
                    start, end = (last, first) if rev else (first, last)
                    for x, y in ((h+F(7, 8), origin_y+F(1, 16)),
                                 (h+F(9, 4), origin_y+F(7, 16)),
                                 (h+4, origin_y),
                                 (h+2, origin_y+r),
                                 (h+F(17, 8), origin_y+r+F(1, 2**50))):
                        found = signed._sphere_minimum("cut", start, end, x, y, r)
                        with localcontext() as ctx:
                            ctx.prec = 95
                            expect = sphere_reference("cut", start, end, (x, y), r)
                            if expect is None:
                                self.assertIsNone(found)
                                continue
                            lo, hi = found.outward_bounds()
                            self.assertLessEqual(D(lo)-D("1e-37"), expect)
                            self.assertGreaterEqual(D(hi)+D("1e-37"), expect)
                            self.assertLess(hi-lo, 4e-15)

        a, b = (F(2),F(3),F(4)), (F(2),F(3),-r)
        state = signed._BallPoint()
        for later, expect in ((b, "contact_only"), ((*b[:2], -r+F(1, 2**70)), "unreached"),
                              ((*b[:2], -r-F(1, 2**70)), "lowered")):
            floor = signed._sphere_minimum("approach", a, later, a[0], a[1]+r, r)
            self.assertEqual(state.after_motion(floor, 9).status, expect)
        self.assertEqual(signed._Height(F(6), F(25)).compare(signed._Height(F(4), F(9))), 0)
        self.assertEqual(signed._Height(F(17, 16), F(2)).compare(signed._Height(F(7, 16), F(1))), 1)
        # Exact sub-binary64 ordering is not decided by rounded display.
        old = signed._Height(F(1, 4), F(1))
        shallow = signed._Height(F(1, 4), F(1)-F(1, 2**160))
        deep = signed._Height(F(1, 4), F(1)+F(1, 2**160))
        result = state.after_motion(old, 1).after_motion(shallow, 2).after_motion(deep, 3)
        self.assertEqual((result.first_contact_action_index, result.last_lowering_action_index), (1, 3))

    def test_actual_near_far_same_explicit_xy_reopen_each_frame_with_independent_sphere_not_tip(self):
        for index, (shift, mirror) in enumerate((((0., 0.), False), (geom._FAR, True))):
            with self.subTest(mirror=mirror):
                grid, setup = geom.fixture(shift, mirrored=mirror, crest=True)
                self.install(grid)
                oid, _ = self.create(grid, setup, f"physical-review-declared-{index}")
                path = self.save(f"两相分析 {index}.cad.json")
                self.tool("open_project", self.c.guard() | {"path": path.name})
                native = self.c._read_saved_rough_ball_relief(oid, **self.c.guard())
                rough, finish = native.preview.operands
                first = next(move for move in finish.ball.steps if move.motion == "cut")
                x = (first.start_mm[0]+first.end_mm[0])/2
                y = first.start_mm[1]
                radius = setup["tool"]["diameter_mm"]/2
                xmin, ymin, xmax, ymax = setup["bounds_work_mm"]
                points = [[x, y], [x, y-.5], [x, y-radius], [x, nextafter(y-radius, -inf)],
                          [xmin, ymin], [xmax, ymax], [x+1.125, y+.75]]
                args = self.bind(oid, points)
                before = self.state()
                report = self.tool(_INSPECT, args)
                self.assertEqual(report["scope"], signed.SCOPE)
                self.assertEqual(report["phase_order"], ["rough", "finish"])
                self.assertEqual(report["sampling"]["points_work_mm"], points)
                self.assertEqual(report["source_plan_hash"], native.plan_hash)
                self.assertFalse(any(report[key] for key in ("stock_transition_verified", "writes_files",
                                                             "machine_ready", "coverage_verified", "can_write_eng")))
                for phase, operand, meta in zip(("rough", "finish"), (rough, finish), report["phases"], strict=True):
                    self.assertEqual(meta["phase_hash"], operand.phase_hash)
                    self.assertEqual(meta["source_s19_plan_hash"], operand.source.plan_hash)
                    self.assertEqual(meta["source_s19_boundary_id"], operand.source.boundary_id)
                    self.assertEqual(meta["stock_basis"], signed.STOCK_BASIS)
                    self.assertEqual(meta["model"], signed.BALL_MODEL if phase == "finish" else signed.FLAT_MODEL)
                    steps = (tuple(step.line for step in rough.process.steps) if phase == "rough" else finish.ball.steps)
                    with localcontext() as ctx:
                        ctx.prec = 95
                        r = dec(operand.source.parameters["tool"]["diameter_mm"])/2
                        events = [tuple(
                            (k, sphere_reference(step.motion, step.start_mm, step.end_mm, p, r) if phase == "finish"
                             else flat_reference(p, step, r))
                            for k, step in enumerate(steps)) for p in points]
                        for frame in meta["frames"]:
                            frame_args = args | dict(phase=phase, frame_index=frame["frame_index"],
                                                     playback_hash=report["playback_hash"])
                            count = frame["completed_action_count"]
                            responses = (self.tool(_READ, frame_args | {"limit": 3}),
                                         self.tool(_READ, frame_args | {"offset": 3}))
                            rows = [row for page in responses for row in page["samples"]]
                            self.assertEqual(responses[0]["frame"], frame)
                            self.assertEqual(responses[0]["next_offset"], 3)
                            self.assertIsNone(responses[1]["next_offset"])
                            for p, row in enumerate(rows):
                                first_contact = last_lowering = None
                                depth = D(0)
                                for k, val in events[p][:count]:
                                    if val is not None and val <= 0:
                                        if first_contact is None:
                                            first_contact = k
                                        if val < depth-D("1e-39"):
                                            depth, last_lowering = val, k
                                self.assertEqual((row["first_contact_action_index"], row["last_lowering_action_index"]),
                                                 (first_contact, last_lowering), (phase, p, frame))
                                self.assertEqual(row["status"], "lowered" if last_lowering is not None else
                                                 "contact_only" if first_contact is not None else "unreached")
                                self.assertLessEqual(depth, D(row["nominal_z_upper_mm"])+D("1e-37"))
                                self.assertLess(abs(D(row["nominal_z_upper_mm"])-depth), D("1e-10"))
                                if phase == "finish":
                                    self.assertGreaterEqual(depth, D(row["nominal_z_lower_mm"])-D("1e-37"))
                                else:
                                    self.assertIsNone(row["nominal_z_lower_mm"])
                            for page in responses:
                                for event in page["cited_actions"]:
                                    action = event["index"]
                                    self.assertIn(event["motion"], ("cut", "approach"))
                                    self.assertEqual(event, operand.rows(action, 1)[0])
                        if phase == "finish":
                            self.assertEqual(rows[3]["status"], "unreached")
                            self.assertEqual(rows[4]["status"], "unreached")
                            self.assertNotEqual(rows[2]["status"], "unreached")
                            # This edge only touches the side of an actual ball sweep.
                            # Its nominal floor is radius above the corresponding center tip.
                            k = rows[2]["last_lowering_action_index"]
                            cutter = steps[k]
                            self.assertGreater(rows[2]["nominal_z_lower_mm"],
                                               min(cutter.start_mm[2], cutter.end_mm[2])+.5)
                self.assertEqual(self.state(), before)

    def test_registered_side_tangency_contact_without_lowering_and_virtual_sweep_has_no_witness(self):
        grid, setup = geom.fixture(flat=11.875)
        self.install(grid)
        oid, _ = self.create(grid, setup, "exact-side")
        _, finish = self.c._read_saved_rough_ball_relief(oid, **self.c.guard()).preview.operands
        moves = finish.ball.steps
        cut = next(step for step in moves if step.motion == "cut")
        x = (cut.start_mm[0]+cut.end_mm[0])/2
        y = cut.start_mm[1]
        r = setup["tool"]["diameter_mm"]/2
        self.assertEqual(cut.start_mm[2], -r)
        self.assertEqual(F(y)-F(y-r), F(r))
        left, _, right, _ = setup["bounds_work_mm"]

        def virtual_point():
            for move in moves:
                a, b = move.start_mm, move.end_mm
                if not (move.motion == "connect" and a[0] == b[0] and a[1] != b[1]):
                    continue
                xx = left+1/64 if a[0] - left < right - a[0] else right-1/64
                yy = (a[1]+b[1])/2
                if abs(xx-a[0]) >= r:
                    continue
                with localcontext() as ctx:
                    ctx.prec = 95
                    if all(sphere_reference(step.motion, step.start_mm, step.end_mm, [xx, yy], r) is None
                           for step in moves):
                        return [xx, yy]
            raise AssertionError("Expected one evaluated point inside a virtual-only footprint.")

        args = self.bind(oid, [[x, y], [x, y-r], [x, nextafter(y-r, -inf)], virtual_point()])
        report = self.tool(_INSPECT, args)
        page = self.tool(_READ, args | dict(phase="finish", frame_index=1, playback_hash=report["playback_hash"]))
        tip, tangent, outside, air = page["samples"]
        self.assertEqual([row["status"] for row in (tip, tangent, outside, air)],
                         ["lowered", "contact_only", "unreached", "unreached"])
        self.assertEqual((tip["nominal_z_lower_mm"], tip["nominal_z_upper_mm"]), (-r, -r))
        self.assertEqual((tangent["nominal_z_lower_mm"], tangent["nominal_z_upper_mm"]), (0., 0.))
        self.assertIsNone(tangent["last_lowering_action_index"])
        self.assertIsNotNone(tangent["first_contact_action_index"])
        self.assertIsNone(air["first_contact_action_index"])

    def test_mixed_scope_budget_bounds_stale_tampered_finished_path_and_earliest_page_are_atomic(self):
        grid, setup = geom.fixture()
        self.install(grid)
        oid, request = self.create(grid, setup, "guard")
        args = self.bind(oid, [[2., 2.], [3., 3.]])
        report = self.tool(_INSPECT, args)
        query = args | dict(phase="rough", frame_index=0, playback_hash=report["playback_hash"])
        for points in ([[.125, 1.]], [[2., 2.], [2., 2.]], [[2., 2.]] * 33):
            self.rejected(_INSPECT, args | {"spec": {"points_work_mm": points}}, "INVALID_ARGUMENT")
        self.rejected(_INSPECT, args | {"source_plan_hash": request["plan_hash"]}, "PREVIEW_MISMATCH")
        self.rejected(_READ, query | {"phase": "finish", "frame_index": 2}, "INVALID_ARGUMENT")
        self.rejected(_READ, query | {"spec": {"points_work_mm": [[2., 2.]]}}, "PREVIEW_MISMATCH")
        with patch.object(signed, "MAX_CHECKS", 1):
            self.rejected(_READ, query, "RELIEF_PLAYBACK_LIMIT")
        saved = self.c._read_saved_rough_ball_relief(oid, **self.c.guard())
        rough, finish = saved.preview.operands
        last = finish.ball.steps[-1]
        bad = replace(last, end_mm=(last.end_mm[0]+.5, *last.end_mm[1:]))
        broken = replace(finish.ball, path=replace(finish.ball.path, steps=(*finish.ball.steps[:-1], bad)))
        forged = replace(saved, preview=replace(saved.preview, operands=(rough, replace(finish, ball=broken))))
        with patch.object(self.c, "_read_saved_rough_ball_relief", return_value=forged):
            self.rejected(_READ, query, "PREVIEW_MISMATCH")
        real_page = signed.RoughBallPlaybackSnapshot.page
        def wrong_phase(snapshot, phase, frame, offset, limit):
            return real_page(snapshot, "finish", frame, offset, limit)
        with patch.object(signed.RoughBallPlaybackSnapshot, "page", wrong_phase):
            self.rejected(_READ, query, "PREVIEW_MISMATCH")

        self.tool("cam_set_enabled", self.c.guard() | dict(operation_id=oid, enabled=False))
        self.rejected(_INSPECT, args | self.c.guard(), "DISABLED_OPERATION")
        self.c.undo(**self.c.guard())
        self.rejected(_READ, query, "STALE_DOCUMENT")
        self.rejected(_INSPECT, args | self.c.guard(), "PREVIEW_MISMATCH")
        self.install(replace(grid, z_datum_mm=grid.z_datum_mm+.25))
        self.rejected(_INSPECT, args | self.c.guard(), "STALE_OPERATION")
