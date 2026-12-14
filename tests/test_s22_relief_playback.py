"""Independent synthetic nominal playback: continuous disk intersection, frames and gates."""

import asyncio
from dataclasses import replace
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
import json
from math import inf, nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving import relief_playback, relief_process
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from engraving.relief_finishing import ReliefStep
from test_s20_relief_process import grid_at, specification
from test_s21_cam_state import attached
from test_s21_saved_relief import bumped

SAMPLE = {"sample_spacing_mm": [1.25, .94]}


def save(c, grid, spec=None):
    spec = spec or specification()
    c.document.edit(replace(c.document.drawing, height_grids=(grid,)))
    setup = c.guard()
    preview = c.preview_relief_process(grid.id, spec, **setup, limit=1)
    return c.cam_commit_relief_process(grid.id, spec, **setup, plan_hash=preview["plan_hash"],
                                       request_id="nominal-relief")["operation_id"]


def event_depth(point, motion, radius):
    """Independent 80-digit quadratic interval for a traversing disk along any line."""
    if motion.motion not in ("approach", "cut"):
        return None
    p, q = map(D.from_float, point)
    x, y, z = map(D.from_float, motion.start_mm)
    end_x, end_y, end_z = map(D.from_float, motion.end_mm)
    vx, vy = end_x - x, end_y - y
    a = vx * vx + vy * vy
    c = (x - p) ** 2 + (y - q) ** 2 - radius * radius
    if a == 0:
        return min(z, end_z) if c <= 0 else None
    b = 2 * ((x - p) * vx + (y - q) * vy)
    disc = b * b - 4 * a * c
    if disc < 0:
        return None
    root = disc.sqrt()
    t0, t1 = max(D(0), (-b - root) / (2 * a)), min(D(1), (-b + root) / (2 * a))
    if t0 > t1:
        return None
    return z + (end_z - z) * (t1 if end_z < z else t0)


class S22ReliefPlaybackTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.c = Commands()

    def state(self):
        c = self.c
        return (c.get_document(), c.document.drawing, c.document.selection,
                {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()})

    def reject(self, code, fn, *args, detail=(), **options):
        before = self.state()
        with self.assertRaises(WorkbenchError) as err:
            fn(*args, **options)
        self.assertEqual(err.exception.code, code)
        for expected in detail:
            self.assertIn(expected, str(err.exception))
        self.assertEqual(before, self.state())

    def picture(self, c, oid, model, i, settings=SAMPLE):
        all_points = []
        offset = 0
        while offset is not None:
            page = c.read_relief_playback_frame(oid, settings, i, model["playback_hash"], **c.guard(),
                                                offset=offset, limit=65)
            self.assertEqual(model["frames"][i], page["frame"])
            all_points.extend(page["samples"])
            offset = page["next_offset"]
        return all_points

    def test_saved_path_initial_mid_and_last_match_independent_disk_depth_in_two_frames(self):
        frames = []
        for shift in ((0., 0.), (685_000.125, -531_000.5)):
            with self.subTest(shift=shift):
                c = self.c = Commands()
                g, spec = grid_at(shift), specification(shift)
                oid = save(c, g, spec)
                frozen = c._read_saved_relief_snapshot(oid, **c.guard())
                expected_source = frozen.plan_hash
                before = self.state()
                model = c.inspect_relief_playback(oid, SAMPLE, **c.guard())
                self.assertEqual(model["scope"], "offline_saved_relief_point_playback")
                self.assertFalse(model["physical_verified"])
                self.assertFalse(model["coverage_verified"])
                self.assertEqual(model["source_plan_hash"], expected_source)
                self.assertGreater(model["frame_count"], 4)
                self.assertEqual(model["frames"][0]["completed_action_count"], 0)
                self.assertIsNone(model["frames"][0]["last_action_index"])
                self.assertEqual(model["frames"][-1]["last_action_index"], len(frozen.steps) - 1)
                self.assertEqual(model["frames"][-1]["stage_id"], "final-surface")
                self.assertEqual(model["frames"][-1]["layer_index"], 0)
                nx, ny = model["sampling"]["shape"]
                self.assertEqual(nx * ny, model["sampling"]["point_count"])
                self.assertNotEqual(nx, ny)
                self.assertTrue(any(step.line.motion == "cut" and step.line.start_mm[2] != step.line.end_mm[2]
                                    for step in frozen.steps))
                previous = None
                for i in (0, 2, model["frame_count"] - 1):
                    picture = self.picture(c, oid, model, i)
                    meta = model["frames"][i]
                    self.assertEqual([point["index"] for point in picture], list(range(nx * ny)))
                    self.assertEqual(len(picture), nx * ny)
                    self.assertEqual(meta["lowered_count"], sum(p["status"] == "lowered" for p in picture))
                    if previous is not None:
                        self.assertTrue(all(p["z_mm"] <= old["z_mm"] for p, old in zip(picture, previous, strict=True)))
                    previous = picture
                    with localcontext() as ctx:
                        ctx.prec = 80
                        radius = D.from_float(spec["setup"]["tool"]["diameter_mm"]) / 2
                        for point in picture:
                            x, y = point["xy_mm"]
                            self.assertEqual((point["y_index"], point["x_index"]), divmod(point["index"], nx))
                            xy = (x, y)
                            covered = [(n, z) for n, item in enumerate(frozen.steps[:meta["completed_action_count"]])
                                       if (z := event_depth(xy, item.line, radius)) is not None]
                            if covered:
                                status = "lowered" if min(z for _, z in covered) < 0 else "contact_only"
                                self.assertEqual(point["status"], status)
                                self.assertEqual(point["first_contact_action_index"], covered[0][0])
                                exact = min(D(0), *(z for _, z in covered))
                                nominal = D.from_float(point["z_mm"])
                                self.assertGreaterEqual(nominal + D("1e-65"), exact)
                                self.assertLessEqual(nominal - exact, D("1e-9"))
                                last = point["last_lowering_action_index"]
                                if status == "lowered":
                                    self.assertIn(last, [n for n, _ in covered])
                                    self.assertLess(event_depth(xy, frozen.steps[last].line, radius), 0)
                            else:
                                self.assertEqual((point["status"], point["z_mm"], point["first_contact_action_index"],
                                                  point["last_lowering_action_index"]),
                                                 ("unreached", 0, None, None))
                frames.append(previous)
                self.assertEqual(before, self.state())
        for first, second in zip(*frames, strict=True):
            self.assertEqual(first["xy_mm"], second["xy_mm"])
            self.assertAlmostEqual(first["z_mm"], second["z_mm"], places=9)

    def test_contact_without_lowering_and_strict_tangent_and_virtual_air(self):
        grid = grid_at(heights=(10.,) * grid_at().count)
        spec = specification()
        spec["stages"] = [spec["stages"][1]]  # Flat surface exactly at stock top.
        oid = save(self.c, grid, spec)
        spec_points = {"sample_spacing_mm": [.31, .31]}
        model = self.c.inspect_relief_playback(oid, spec_points, **self.c.guard())
        last = model["frames"][-1]
        self.assertGreater(last["contact_only_count"], 0)
        self.assertGreater(last["unreached_count"], 0)  # Interior sample near a corner misses the round cutter.
        self.assertEqual(last["lowered_count"], 0)
        self.assertEqual(last["min_z_mm"], 0.)
        a, b = (F(0), F(0), F(-1)), (F(4), F(0), F(-3))
        self.assertEqual(relief_playback._covered_depth("cut", a, b, F(2), F(1), F(1)), F(-2))
        self.assertIsNone(relief_playback._covered_depth("cut", a, b, F(2), F(nextafter(1., inf)), F(1)))
        self.assertEqual(relief_playback._covered_depth("approach", a, b, F(4), F(1), F(1)), F(-3))
        self.assertIsNone(relief_playback._covered_depth("approach", a, b, F(4), F(nextafter(1., inf)), F(1)))

        # Defense of the air-only interpreter; normal S20 rows also contain real cuts.
        saved = self.c._read_saved_relief_snapshot(oid, **self.c.guard())
        phase = saved.preview.stages[0].stage
        z = spec["setup"]["safety_z_mm"]
        simulated = relief_process.ProcessStep(ReliefStep("connect", (0., 0., z), (5., 0., z), 0), phase, 0)
        air = replace(saved, preview=replace(saved.preview,
                      stages=(relief_process.StagePlan(phase, (relief_process.Layer(0, None, 0, 1),)),),
                      steps=(simulated,)))
        result = relief_playback.build(air, (.7, .7)).summary()
        self.assertEqual(result["frames"][-1]["unreached_count"], result["sampling"]["point_count"])
        self.assertEqual(result["candidate_checks"], 0)

    def test_faults_are_localized_and_never_return_prefix_frames(self):
        c = self.c
        g = grid_at()
        oid = save(c, g)
        actual = c._read_saved_relief_snapshot(oid, **c.guard())
        idx = len(actual.steps) - 1
        original = actual.steps[idx]
        replacements = (
            ({"end_mm": (*original.line.end_mm[:2], -1)}, "抬刀必须"),
            ({"motion": "tool_change"}, "不支持的动作"),
            ({"start_mm": (float("nan"), *original.line.start_mm[1:])}, "有限"),
            ({"start_mm": (100., *original.line.start_mm[1:])}, "路径不相接"),
        )
        for updates, clue in replacements:
            with self.subTest(clue=clue):
                bad = replace(actual, preview=replace(actual.preview, steps=(*actual.steps[:-1],
                              replace(original, line=replace(original.line, **updates)))))
                with patch.object(c, "_read_saved_relief_snapshot", return_value=bad):
                    self.reject("INVALID_RELIEF_PLAYBACK_PATH", c.inspect_relief_playback, oid, SAMPLE, **c.guard(),
                                detail=(oid, "final-surface", f"动作 {idx}", "工件 XYZ", clue))
        cut_index = next(i for i, step in enumerate(actual.steps) if step.line.motion == "cut")
        start = actual.steps[cut_index].line.start_mm
        below = (start[0], start[1], -20.)
        old = actual.steps[cut_index]
        corrupted_steps = list(actual.steps)
        corrupted_steps[cut_index - 1] = replace(corrupted_steps[cut_index - 1],
                                                line=replace(corrupted_steps[cut_index - 1].line, end_mm=below))
        corrupted_steps[cut_index] = replace(old, line=replace(old.line, start_mm=below))
        bad = replace(actual, preview=replace(actual.preview, steps=tuple(corrupted_steps)))
        with patch.object(c, "_read_saved_relief_snapshot", return_value=bad):
            self.reject("INVALID_RELIEF_PLAYBACK_PATH", c.inspect_relief_playback, oid, SAMPLE, **c.guard(),
                        detail=(f"动作 {cut_index - 1}", "料底", "-20.0"))
        with patch("engraving.relief_playback.MAX_POINT_TESTS", 1):
            self.reject("RELIEF_PLAYBACK_LIMIT", c.inspect_relief_playback, oid, SAMPLE, **c.guard(),
                        detail=(oid, "upper-roughing", "动作"))
        self.reject("RELIEF_PLAYBACK_LIMIT", c.inspect_relief_playback, oid, {"sample_spacing_mm": [.001, .001]}, **c.guard())

    def test_offsets_schema_disabled_stale_wrong_kind_pages_and_real_registered_mcp(self):
        c = self.c
        grid = grid_at()
        oid = save(c, grid)
        line = c.create_line((-2, 9), (5, 11), **c.guard())["entity_id"]
        planar = attached(c, line, "only-planar")
        self.reject("UNSUPPORTED_OPERATION_TYPE", c.inspect_relief_playback, planar, SAMPLE, **c.guard())
        for opt in ({}, {"sample_spacing_mm": [True, .1]}, {"sample_spacing_mm": [.2, 0]},
                    {"sample_spacing_mm": [.2, inf]}, {"sample_spacing_mm": [.2]}, SAMPLE | {"naive": True}):
            self.reject("INVALID_RELIEF_PLAYBACK_SETUP", c.inspect_relief_playback, oid, opt, **c.guard())
        first = c.inspect_relief_playback(oid, SAMPLE, **c.guard())
        h, old_guard = first["playback_hash"], c.guard()
        self.reject("INVALID_ARGUMENT", c.read_relief_playback_frame, oid, SAMPLE, True, h, **old_guard)
        self.reject("INVALID_ARGUMENT", c.read_relief_playback_frame, oid, SAMPLE, first["frame_count"], h, **old_guard)
        self.reject("INVALID_ARGUMENT", c.read_relief_playback_frame, oid, SAMPLE, 0, h, **old_guard,
                    offset=first["sampling"]["point_count"] + 1)
        self.reject("PREVIEW_MISMATCH", c.read_relief_playback_frame, oid, {"sample_spacing_mm": [1., 1.]}, 0, h,
                    **old_guard)
        c.cam_set_enabled(oid, False, **c.guard())
        self.reject("DISABLED_OPERATION", c.inspect_relief_playback, oid, SAMPLE, **c.guard())
        c.cam_set_enabled(oid, True, **c.guard())
        self.reject("STALE_DOCUMENT", c.read_relief_playback_frame, oid, SAMPLE, 0, h, **old_guard)
        self.reject("PREVIEW_MISMATCH", c.read_relief_playback_frame, oid, SAMPLE, 0, h, **c.guard())

        def request(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        before = self.state()
        async def wire():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.root)
                kw = dict(operation_id=oid, spec=SAMPLE, **c.guard())
                summary = await api.call_tool("inspect_relief_playback", kw)
                result = summary.structured_content["result"]
                self.assertEqual(c.inspect_relief_playback(**kw), result)
                args = kw | {"frame_index": 1, "playback_hash": result["playback_hash"], "offset": 3, "limit": 5}
                page = await api.call_tool("read_relief_playback_frame", args)
                self.assertEqual(c.read_relief_playback_frame(**args), page.structured_content["result"])
        asyncio.run(wire())
        self.assertEqual(self.state(), before)
        c.document.edit(replace(c.document.drawing, height_grids=(bumped(grid),)))
        self.reject("STALE_OPERATION", c.inspect_relief_playback, oid, SAMPLE, **c.guard())
        c.document.edit(replace(c.document.drawing, height_grids=()))
        self.reject("MISSING_OPERATION_GRID", c.inspect_relief_playback, oid, SAMPLE, **c.guard())
