"""Public synthetic tests of saved, directed planar paths; no controller files."""

import asyncio
from dataclasses import replace
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
import json
from math import atan2, cos, degrees, hypot, inf, nextafter, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from engraving import toolpath_model
from engraving.arc_point_sweep import ArcSweep, _ray
from engraving.commands import Commands
from engraving.document import Entity, WorkbenchError
from engraving.geometry import Arc, Circle
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s13_machining_setup import SPEC, attach_existing, declare
from test_s20_relief_process import grid_at
from test_s22_relief_playback import save as save_relief


SAMPLE = {"sample_spacing_mm": [1.65, 1.4]}
BASE = SPEC | {"work_origin_mm": [0, 0], "stock_bounds_mm": [0, 0, 31, 21],
               "depth_mm": 2.625, "max_stepdown_mm": 1.125, "safety_z_mm": 3.25}


def configured(c, ids, params, name, *, thickness=2.625, kind="flat_end"):
    oid = attach_existing(c, ids, params, request_id=name)
    spec = declare(c.get_machining_setup(oid, **c.guard())["parameters"], name, kind)
    spec["stock"]["thickness_mm"] = thickness
    guard = c.guard()
    p = c.preview_machining_setup(oid, spec, **guard)
    c.commit_machining_setup(oid, spec, p["confirmation_token"], **guard)
    return oid


def arc_entity(c, name, arc):
    c.document.edit(replace(c.document.drawing, entities=(*c.document.drawing.entities, Entity(name, arc))))
    return name


def independent_distance(point, step):
    """Angle/tick and endpoint distances from S14 serialization, not sweep code."""
    x, y = point
    (ax, ay, _), (bx, by, _) = step["start_mm"], step["end_mm"]
    if step["type"] == "arc":
        cx, cy, _ = step["center_mm"]
        r, a, w = (step[key] for key in ("radius_mm", "start_angle_deg", "sweep_deg"))
        ang = degrees(atan2(y-cy, x-cx))
        directed = (ang-a) % 360 if w > 0. else (a-ang) % 360
        if directed <= abs(w):
            return abs(hypot(x-cx, y-cy) - r)
        return min(hypot(x-cx-r*cos(radians(t)), y-cy-r*sin(radians(t))) for t in (a, a+w))
    dx, dy = bx-ax, by-ay
    if dx == dy == 0:
        return hypot(x-ax, y-ay)
    tick = max(0., min(1., ((x-ax)*dx + (y-ay)*dy)/(dx*dx+dy*dy)))
    return hypot(x-ax-tick*dx, y-ay-tick*dy)


class S22PlanarPlaybackTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.c = Commands()

    def state(self):
        c = self.c
        return (c.get_document(), c.document.drawing, c.document.selection,
                {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()})

    def reject(self, code, callback, *args, **kwargs):
        state = self.state()
        with self.assertRaises(WorkbenchError) as error:
            callback(*args, **kwargs)
        self.assertEqual(error.exception.code, code)
        self.assertEqual(self.state(), state)
        return error.exception

    def sample(self, origin):
        c = self.c
        def shift(x, y):
            return origin[0]+x, origin[1]+y
        zig = c.create_polyline([shift(3., 4.), shift(8., 11.25), shift(9.5, 6.5)], **c.guard())["entity_id"]
        # A clockwise semicircle and a genuinely asymmetric (long,
        # non-cardinal) CCW arc from distinct polylines/native arcs.
        u, v = shift(24., 13.)
        w, t = shift(16., 13.)
        cw = c.create_polyline([(u, v, -1.), (w, t)], **c.guard())["entity_id"]
        a = arc_entity(c, "slant-long-arc", Arc(shift(16., 9.), 5.5, 332.25, 588.5))
        b = arc_entity(c, "slant-short-arc", Arc(shift(24.5, 10.), 2.625, 221.375, 276.125))
        return (zig, cw, a, b), configured(c, [zig, cw, a, b], BASE | {"work_origin_mm": list(origin)}, "workpiece")

    def test_stored_multilayer_slant_and_signed_true_arcs_near_and_far(self):
        all_samples = []
        for origin in ((0., 0.), (651_000.125, -482_000.25)):
            with self.subTest(origin=origin):
                self.c = c = Commands()
                _, oid = self.sample(origin)
                state = self.state()
                guard = c.guard()
                src = c.inspect_toolpath_model([oid], **guard)
                steps = c.read_toolpath_model_steps([oid], oid, src["model_hash"], **guard, limit=100)["steps"]
                self.assertEqual(len(steps), src["operations"][0]["step_count"])
                self.assertTrue(any(s.get("sweep_deg", 0) < 0 for s in steps))
                self.assertTrue(any(s.get("sweep_deg", 0) > 180 for s in steps))
                self.assertTrue(any(0 < s.get("sweep_deg", 0) < 90 for s in steps))
                self.assertTrue(any(s["type"] == "line" and s["motion"] == "cut"
                                    and all(x != y for x, y in zip(s["start_mm"][:2], s["end_mm"][:2]))
                                    for s in steps))
                summary = c.inspect_planar_playback(oid, SAMPLE, **guard)
                self.assertEqual(summary["scope"], "offline_saved_planar_point_playback")
                self.assertEqual(summary["source_model_hash"], src["model_hash"])
                self.assertEqual(summary["frame"], src["operations"][0]["frame"])
                self.assertEqual(summary["stock"]["thickness_mm"], 2.625)
                self.assertEqual(summary["frame_count"], 4)
                self.assertFalse(summary["coverage_verified"])
                self.assertFalse(summary["physical_verified"])
                self.assertNotEqual(*summary["sampling"]["shape"])
                for i, f in enumerate(summary["frames"]):
                    self.assertIsNone(f["stage_id"])
                    typed = [s for s in steps if s["path_ref"][0] == i - 1]
                    self.assertEqual((f["layer_index"], f["first_action_index"], f["last_action_index"]),
                                     (i-1, typed[0]["index"], typed[-1]["index"]) if i else (None, None, None))
                    samples, next_offset = [], 0
                    while next_offset is not None:
                        page = c.read_planar_playback_frame(oid, SAMPLE, i, summary["playback_hash"], **guard,
                                                            offset=next_offset, limit=100)
                        self.assertEqual(page["frame"], f)
                        self.assertEqual(page["source_model_hash"], src["model_hash"])
                        samples.extend(page["samples"])
                        next_offset = page["next_offset"]
                    self.assertEqual([s["index"] for s in samples], list(range(summary["sampling"]["point_count"])))
                    for sample in samples:
                        point = sample["xy_mm"]
                        candidates = []
                        for step in steps[:f["completed_action_count"]]:
                            if step["motion"] not in ("approach", "cut"):
                                continue
                            distance = independent_distance(point, step)
                            # None of the chosen analytic cases use a point this close
                            # to tangency; a separate exact case covers the limit.
                            self.assertGreater(abs(distance-1), 1e-10)
                            if distance < 1:
                                candidates.append((step["end_mm"][2], step["index"]))
                        if candidates:
                            z = min(depth for depth, _ in candidates)
                            first = candidates[0][1]
                            last = next(j for depth, j in candidates if depth == z)
                            self.assertEqual((sample["z_mm"], sample["status"],
                                              sample["first_contact_action_index"], sample["last_lowering_action_index"]),
                                             (z, "lowered", first, last))
                        else:
                            self.assertEqual((sample["z_mm"], sample["status"],
                                              sample["first_contact_action_index"], sample["last_lowering_action_index"]),
                                             (0., "unreached", None, None))
                self.assertEqual(summary["frames"][-1]["min_z_mm"], -summary["stock"]["thickness_mm"])
                self.assertGreater(summary["frames"][-1]["unreached_count"], 0)  # air and surrounding stock
                self.assertEqual(self.state(), state)
                all_samples.append(samples)
        self.assertEqual(*all_samples)

    def test_exact_analytic_sweep_limits_and_critical_rim_paths(self):
        with localcontext() as ctx:
            ctx.prec = 85
            for deg, expected_x, expected_y in ((30, D(3).sqrt()/2, D(".5")), (45, D(2).sqrt()/2, D(2).sqrt()/2),
                                                (330, D(3).sqrt()/2, -D(".5")), (180, D(-1), D(0))):
                for (lower, upper), truth in zip(_ray(F(deg)), (expected_x, expected_y)):
                    a, b = [D(v.numerator) / D(v.denominator) for v in (lower, upper)]
                    self.assertLessEqual(a, truth)
                    self.assertLessEqual(truth, b)
                    self.assertLess(b-a, D("1e-33"))
        for start, w, north, south in ((0, 180, True, False), (0, -180, False, True),
                                        (270, 140, False, True), (25, -300, True, True), (31, 360, True, True)):
            a = ArcSweep.make((F(0), F(0)), F(4), F(start), F(w))
            with self.subTest(start=start, sweep=w):
                rr = F(1)
                self.assertEqual(a.touches(F(0), F(5), F(1), rr), north)
                self.assertEqual(a.touches(F(0), F(-5), F(1), rr), south)
                self.assertFalse(a.touches(F(0), F(nextafter(-5., -inf)), F(1), rr))

        c = self.c
        center = (11., 9.)
        arc = arc_entity(c, "north-sweep", Arc(center, 4., 340., 550.))
        good = configured(c, [arc], BASE | {"stock_bounds_mm": [0, 0, 31, 14]}, "rim-ok")
        self.assertEqual(c.inspect_planar_playback(good, SAMPLE, **c.guard())["frame_count"], 4)
        one_ulp_shy = nextafter(14., 0.)
        bad = configured(c, [arc], BASE | {"stock_bounds_mm": [0, 0, 31, one_ulp_shy]}, "rim-short")
        fault = self.reject("INVALID_PLANAR_PLAYBACK_PATH", c.inspect_planar_playback, bad, SAMPLE, **c.guard())
        self.assertEqual(fault.location.operation_id, bad)
        self.assertEqual(fault.location.path_ref, (0, 0))
        self.assertIsNotNone(fault.location.start_mm)
        self.assertIn("圆盘扫掠", fault.reason)
        # Endpoints and centers alone would miss the prior arc's extremum;
        # conversely bounding an arc by the entire circle would refuse this.
        corner = arc_entity(c, "east-sweep", Arc(center, 4., 340., 380.))
        trimmed = configured(c, [corner], BASE | {"stock_bounds_mm": [0, 0, 31, 12]}, "arc-cutout")
        self.assertEqual(c.inspect_planar_playback(trimmed, SAMPLE, **c.guard())["frame_count"], 4)

    def test_exact_half_endpoint_contact_keeps_original_stock_bounds_and_other_enclosures(self):
        center, radius = (F(0), F(0)), F(1)
        for start, sweep in ((0, 30), (30, -30)):
            with self.subTest(start=start, sweep=sweep):
                arc = ArcSweep.make(center, radius, F(start), F(sweep))
                enclosure = _ray(F(30))
                self.assertEqual(arc.last, (enclosure[0], (F(1, 2), F(1, 2))))
                self.assertEqual(arc.bounds[3], enclosure[1][1])
                self.assertGreater(arc.bounds[3], F(1, 2))
                self.assertTrue(arc.touches(F(0), F(1), radius, radius**2))
                self.assertFalse(arc.touches(F(0), F(nextafter(1., inf)), radius, radius**2))
        flipped = ArcSweep.make(center, radius, F(180), F(30))
        enclosure = _ray(F(210))
        self.assertEqual(flipped.last, (enclosure[0], (F(-1, 2), F(-1, 2))))
        self.assertEqual(flipped.bounds[1], enclosure[1][0])
        self.assertLess(flipped.bounds[1], F(-1, 2))
        self.assertTrue(flipped.touches(F(0), F(-1), radius, radius**2))
        self.assertFalse(flipped.touches(F(0), F(nextafter(-1., -inf)), radius, radius**2))
        for angle in (30., 60.):
            for towards in (-inf, inf):
                neighbor = F(nextafter(angle, towards))
                nearby = ArcSweep.make(center, radius, F(0), neighbor)
                self.assertEqual(nearby.last, _ray(neighbor))
                component = nearby.last[1 if angle == 30. else 0]
                self.assertNotEqual(component, (F(1, 2), F(1, 2)))

    def test_actual_closed_circle_leaves_center_untouched_and_can_reopen(self):
        c = self.c
        center = (10.5, 9.25)
        cid = arc_entity(c, "full-circle", Circle(center, 5.))
        params = BASE | {"mode": "closed_profile", "compensation": "none", "depth_mm": .75}
        oid = configured(c, [cid], params, "annulus")
        before = c.inspect_planar_playback(oid, SAMPLE, **c.guard())
        path = c.save_project_as(self.root / "annulus.cad.json", **c.guard())["path"]
        c.open_project(path, **c.guard())
        after = c.inspect_planar_playback(oid, SAMPLE, **c.guard())
        for k in ("tool", "frame", "sampling", "frames"):
            self.assertEqual(before[k], after[k])
        raw = Path(path).read_bytes()
        source = c.read_toolpath_model_steps([oid], oid, after["source_model_hash"], **c.guard(), limit=100)
        cuts = [row for row in source["steps"] if row["motion"] == "cut"]
        self.assertTrue(all(row["type"] == "arc" and row["path_closed"] for row in cuts))
        self.assertEqual(sum(abs(row["sweep_deg"]) for row in cuts), 360)
        offset, near_center = 0, []
        while offset is not None:
            page = c.read_planar_playback_frame(oid, SAMPLE, 1, after["playback_hash"], **c.guard(),
                                                offset=offset, limit=100)
            offset = page["next_offset"]
            for point in page["samples"]:
                rad = hypot(*(x - y for x, y in zip(point["xy_mm"], center)))
                self.assertEqual(point["status"], "lowered" if abs(rad - 5.) <= 1. else "unreached")
                if rad < 1:
                    near_center.append(point)
        self.assertTrue(near_center)
        self.assertEqual(Path(path).read_bytes(), raw)

    def test_strict_op_metadata_late_error_and_budgets_never_return_frames(self):
        c = self.c
        ids, oid = self.sample((0., 0.))
        h = c.inspect_planar_playback(oid, SAMPLE, **c.guard())["playback_hash"]
        too_deep = configured(c, [ids[0]], BASE, "past-bottom", thickness=nextafter(2.625, 0.))
        error = self.reject("INVALID_PLANAR_PLAYBACK_PATH", c.inspect_planar_playback, too_deep, SAMPLE, **c.guard())
        self.assertEqual((error.location.layer_index, error.location.path_ref), (2, (2, 0)))
        self.assertEqual(error.location.end_mm[-1], -2.625)
        with patch("engraving.relief_playback.MAX_POINT_TESTS", 1):
            limit = self.reject("RELIEF_PLAYBACK_LIMIT", c.inspect_planar_playback, oid, SAMPLE, **c.guard())
            self.assertIsNotNone(limit.location.action_index)
        with patch("engraving.planar_playback.MAX_LAYERS", 2):
            self.reject("RELIEF_PLAYBACK_LIMIT", c.inspect_planar_playback, oid, SAMPLE, **c.guard())
        self.reject("RELIEF_PLAYBACK_LIMIT", c.inspect_planar_playback, oid,
                    {"sample_spacing_mm": [.001, .001]}, **c.guard())

        model, context = c._offline_toolpath_model([oid], **c.guard())
        path, = model.operations
        bad = replace(path.steps[-1], end=(*path.steps[-1].end[:2], 0.))
        damaged = toolpath_model.Toolpath((replace(path, steps=(*path.steps[:-1], bad)),))
        with patch.object(c, "_offline_toolpath_model", return_value=(damaged, context)):
            late = self.reject("INVALID_PLANAR_PLAYBACK_PATH", c.read_planar_playback_frame,
                               oid, SAMPLE, 0, h, **c.guard())
            self.assertEqual(late.location.action_index, len(path.steps)-1)
            self.assertEqual(late.location.end_mm, bad.end)
            self.assertIn("抬", late.reason)

        unresolved = attach_existing(c, [ids[0]], BASE, request_id="missing")
        self.reject("TOOLPATH_SETUP_REQUIRED", c.inspect_planar_playback, unresolved, SAMPLE, **c.guard())
        ball = configured(c, [ids[0]], BASE, "ball", kind="ball_end")
        self.reject("UNSUPPORTED_PLANAR_PLAYBACK_SETUP", c.inspect_planar_playback, ball, SAMPLE, **c.guard())
        circle = arc_entity(c, "drill-footprint", Circle((10., 10.), 1.))
        hole = configured(c, [circle], BASE | {"mode": "drill_points"}, "not-a-profile")
        self.reject("INVALID_PLANAR_PLAYBACK_PATH", c.inspect_planar_playback, hole, SAMPLE, **c.guard())
        detached = save_relief(c, grid_at())
        self.reject("UNSUPPORTED_OPERATION_TYPE", c.inspect_planar_playback, detached, SAMPLE, **c.guard())
        self.reject("UNKNOWN_OPERATION", c.inspect_planar_playback, "imaginary", SAMPLE, **c.guard())

    def test_mcp_actual_dispatch_wrong_page_and_s21_protection(self):
        c = self.c
        ids, oid = self.sample((0., 0.))
        one = configured(c, [ids[0]], BASE, "other")
        guard = c.guard()
        first = c.inspect_planar_playback(oid, SAMPLE, **guard)
        h = first["playback_hash"]
        self.reject("PREVIEW_MISMATCH", c.read_planar_playback_frame, one, SAMPLE, 0, h, **guard)
        self.reject("PREVIEW_MISMATCH", c.read_planar_playback_frame, oid, {"sample_spacing_mm": [1., 2.]},
                    0, h, **guard)
        self.reject("INVALID_ARGUMENT", c.read_planar_playback_frame, oid, SAMPLE, True, h, **guard)
        self.reject("INVALID_ARGUMENT", c.read_planar_playback_frame, oid, SAMPLE, 0, h,
                    offset=first["sampling"]["point_count"]+1, **guard)
        self.reject("INVALID_ARGUMENT", c.read_planar_playback_frame, oid, SAMPLE, 4, h, **guard)
        for spec in ({}, {"sample_spacing_mm": [True, 1]}, {"sample_spacing_mm": [inf, 1]},
                     {"sample_spacing_mm": [1]}, SAMPLE | {"inflate": 1}):
            self.reject("INVALID_PLANAR_PLAYBACK_SETUP", c.inspect_planar_playback, oid, spec, **guard)

        def request(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def real_dispatch():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.root)
                kw = dict(operation_id=oid, spec=SAMPLE, **guard)
                summary = await api.call_tool("inspect_planar_playback", kw)
                self.assertEqual(summary.structured_content["result"], first)
                args = kw | {"frame_index": 2, "playback_hash": h, "offset": 10, "limit": 30}
                page = await api.call_tool("read_planar_playback_frame", args)
                self.assertEqual(page.structured_content["result"], c.read_planar_playback_frame(**args))
                self.assertEqual(page.structured_content["result"]["next_offset"], 40)

        state = self.state()
        asyncio.run(real_dispatch())
        self.assertEqual(state, self.state())
        c.cam_set_enabled(oid, False, **guard)
        self.reject("DISABLED_OPERATION", c.inspect_planar_playback, oid, SAMPLE, **c.guard())
        c.cam_set_enabled(oid, True, **c.guard())
        self.reject("STALE_DOCUMENT", c.read_planar_playback_frame, oid, SAMPLE, 0, h, **guard)
        self.reject("PREVIEW_MISMATCH", c.read_planar_playback_frame, oid, SAMPLE, 0, h, **c.guard())
        # Simulate a genuine prior saved file's missing dependency binding,
        # preserving known original design hash and S13.
        rows = c.document.drawing.cam_operations
        c.document.edit(replace(c.document.drawing, cam_operations=tuple(
            replace(row, dependency_hash=None) if row.id == one else row for row in rows)))
        self.reject("UNKNOWN_OPERATION_DEPENDENCIES", c.inspect_planar_playback, one, SAMPLE, **c.guard())
        c.document.edit(replace(c.document.drawing, entities=tuple(
            row for row in c.document.drawing.entities if row.id != ids[1])))
        self.reject("STALE_OPERATION", c.inspect_planar_playback, oid, SAMPLE, **c.guard())
