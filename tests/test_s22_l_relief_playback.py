"""Real typed v12 L-operation playback with an independent continuous-disk/closed-mask oracle."""

import asyncio
from dataclasses import replace
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from hashlib import sha256
from math import inf, nextafter
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import relief_job, relief_playback, relief_process
from engraving.commands import Commands
from engraving.document import LReliefOperation, WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s19_relief_l_boundary import _VALUES, box_for, heights
from test_s20_relief_l_process import spec as recipe
from test_s22_relief_playback import event_depth as independent_depth

_INSPECT = "inspect_relief_playback_l_boundary"
_READ = "read_relief_playback_l_boundary_frame"
_SPACING = {"sample_spacing_mm": [1.9, 1.3]}
_CORNER = [5.25, 3., 13., 7.5]
_MIRRORED = [-2.5, 3., 5.25, 7.5]
_FAR = (-583_173.375, 637_541.125)


class S22LReliefPlaybackTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.c = Commands()

    def install(self, *grids):
        self.c.document.edit(replace(self.c.document.drawing, height_grids=grids))

    def state(self):
        c, doc = self.c, self.c.document
        return (c.get_document(), doc.drawing, doc.selection, doc.selection_epoch, doc._index,
                tuple(doc._history), {path.name: path.read_bytes() for path in self.root.iterdir()})

    def create(self, grid, settings, corner, request):
        t = (grid.id, settings, corner)
        preview = self.c.preview_relief_process_l_boundary(*t, **self.c.guard(), limit=1)
        return self.c.cam_commit_relief_process_l_boundary(*t, **self.c.guard(), plan_hash=preview["plan_hash"],
                                                           request_id=request)["operation_id"]

    def call(self, tool, args, *, error=False):
        def dispatch(workspace, name, arguments):
            call = json.dumps({"tool": name, "arguments": arguments}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), call)

        async def go():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch) as called:
                response = await make_server(self.root).call_tool(tool, args)
                called.assert_called_once()
                return response.structured_content["error" if error else "result"]
        return asyncio.run(go())

    def args(self, oid, **extra):
        return {"operation_id": oid, "spec": _SPACING, **self.c.guard(), **extra}

    def refuses(self, code, tool, args, *, mcp=False):
        before = self.state()
        with self.assertRaises(WorkbenchError) as err:
            getattr(self.c, tool)(**args)
        self.assertEqual(err.exception.code, code, str(err.exception))
        if mcp:
            self.assertEqual(self.call(tool, args, error=True)["code"], code)
        self.assertEqual(self.state(), before)
        return err.exception

    def source(self, oid):
        return self.c._read_saved_relief_snapshot(oid, **self.c.guard(), expected_type=LReliefOperation)

    def test_v12_reopened_near_and_far_opposite_missing_corners_true_exact_position_and_layers(self):
        near, far = heights(), replace(heights(anchor=_FAR), id="transformed-second-grid")
        self.install(near, far)
        a = self.create(near, recipe(), _CORNER, "near")
        b = self.create(far, recipe(_FAR), _MIRRORED, "translated")
        a_summary = self.call(_INSPECT, self.args(a))
        archive = self.root / "explicit-L-workpiece.cad.json"
        self.call("save_project_as", {"path": archive.name, **self.c.guard()})
        self.assertEqual(json.loads(archive.read_bytes())["schema_version"], 12)
        self.call("open_project", {"path": archive.name, **self.c.guard()})
        before = self.state()
        for oid, corner in ((a, _CORNER), (b, _MIRRORED)):
            with self.subTest(corner=corner):
                with patch("engraving.relief_playback._covered_depth", wraps=relief_playback._covered_depth) as sweep:
                    model = self.c._relief_playback_l_boundary_snapshot(**self.args(oid))
                    self.assertGreater(sweep.call_count, 1)
                    self.assertEqual({call.args[0] for call in sweep.call_args_list}, {"approach", "cut"})
                self.assertTrue(any(step.line.motion == "connect" for step in model.source.steps))
                report = self.call(_INSPECT, self.args(oid))
                self.assertEqual(report, model.summary())
                self.assertEqual(report["scope"], "offline_saved_relief_l_boundary_point_playback")
                self.assertEqual(report["source_scope"], relief_job.L_SAVED_SCOPE)
                self.assertFalse(report["coverage_verified"] or report["physical_verified"])
                self.assertEqual(report["source_plan_hash"], self.source(oid).plan_hash)
                self.assertNotEqual(report["playback_hash"], a_summary["playback_hash"])
                self.assertEqual(report["corner_cutout_work_mm"], corner)
                sampling = report["sampling"]
                self.assertEqual(sampling["shape"], [9, 7])
                self.assertEqual(sampling["point_count"], 63)
                self.assertEqual(sampling["domain"], "outer_rectangle_minus_closed_corner")
                self.assertGreater(sampling["evaluated_point_count"], 0)
                self.assertGreater(sampling["excluded_point_count"], 0)
                self.assertEqual(sampling["point_count"], sampling["evaluated_point_count"] + sampling["excluded_point_count"])
                self.assertTrue(any(step.line.motion == "cut" and step.line.start_mm[2] != step.line.end_mm[2]
                                    for step in model.source.steps))
                self.assertGreater(report["frame_count"], 4)
                self.assertEqual(report["frames"][-1]["last_action_index"], len(model.source.steps) - 1)
                self.assert_independent_frames(model, corner)
                paged = []
                for offset in (0, 17, 34, 51):
                    read_args = self.args(oid, frame_index=report["frame_count"]-1,
                                          playback_hash=report["playback_hash"], offset=offset, limit=17)
                    page = self.call(_READ, read_args)
                    self.assertEqual(page, self.c.read_relief_playback_l_boundary_frame(**read_args))
                    self.assertEqual(report["frames"][-1], page["frame"])
                    paged.extend(page["samples"])
                self.assertEqual([p["index"] for p in paged], list(range(63)))
                at_corner = next(p for p in paged if p["xy_mm"] == [5.25, 3.])
                self.assertEqual(at_corner["status"], "excluded_cutout")
                # A point aligned with an extension of the edge, but below the closed box, remains evaluable.
                aligned = next(p for p in paged if p["xy_mm"][0] == 5.25 and p["xy_mm"][1] < 3.)
                self.assertNotEqual(aligned["status"], "excluded_cutout")
        self.assertEqual(self.state(), before)
        one_ulp = [nextafter(_CORNER[0], inf), *_CORNER[1:]]
        third = self.create(near, recipe(), one_ulp, "just-outside-closed-corner")
        model = self.call(_INSPECT, self.args(third))
        same_xy = self.call(_READ, self.args(third, frame_index=0, playback_hash=model["playback_hash"],
                                             offset=31, limit=1))["samples"][0]
        self.assertEqual(same_xy["xy_mm"], [5.25, 3.])
        self.assertEqual((same_xy["status"], same_xy["z_mm"]), ("unreached", 0.))

    def assert_independent_frames(self, model, corner):
        a, b, c, d = map(F, corner)
        digester = sha256()
        actions = model.source.steps
        frames = [model.page(i, 0, 100) for i in range(len(model.frames))]
        expected_per_frame = [{"lowered": 0, "contact_only": 0, "unreached": 0, "excluded_cutout": 0}
                              for _ in frames]
        radius = D.from_float(model.source.preview.source.parameters["tool"]["diameter_mm"]) / 2
        with localcontext() as ctx:
            ctx.prec = 80
            for i in range(63):
                xy = frames[0]["samples"][i]["xy_mm"]
                x, y = map(F, xy)
                masked = a <= x <= c and b <= y <= d
                proven = [(index, depth) for index, step in enumerate(actions)
                          if (depth := independent_depth(xy, step.line, radius)) is not None]
                if masked:
                    self.assertEqual(proven, [], "the S20 cutter has no actual contact in the masked domain")
                previous = 0.
                for frame_index, pane in enumerate(frames):
                    p, frame = pane["samples"][i], pane["frame"]
                    self.assertEqual(p["xy_mm"], xy)
                    self.assertEqual(p["index"], i)
                    self.assertEqual((p["y_index"], p["x_index"]), divmod(i, 9))
                    if masked:
                        self.assertEqual((p["status"], p["z_mm"], p["first_contact_action_index"],
                                          p["last_lowering_action_index"]), ("excluded_cutout", None, None, None))
                    else:
                        prefix = [(n, z) for n, z in proven if n < frame["completed_action_count"]]
                        ideal = min((z for _, z in prefix), default=D(0))
                        status = "lowered" if ideal < 0 else "contact_only" if prefix else "unreached"
                        self.assertEqual(p["status"], status)
                        self.assertEqual(p["first_contact_action_index"], prefix[0][0] if prefix else None)
                        self.assertTrue(ideal - D("1e-65") <= D.from_float(p["z_mm"]) < ideal + D("1e-9"))
                        self.assertLessEqual(p["z_mm"], previous)
                        previous = p["z_mm"]
                        if status == "lowered":
                            n = p["last_lowering_action_index"]
                            self.assertLessEqual(frame["first_action_index"], frame["last_action_index"])
                            self.assertIn(actions[n].line.motion, ("approach", "cut"))
                            depth = dict(prefix)[n]
                            self.assertLess(abs(D.from_float(p["z_mm"]) - depth), D("1e-9"))
                        else:
                            self.assertIsNone(p["last_lowering_action_index"])
                    expected_per_frame[frame_index][p["status"]] += 1
        for pane, expected in zip(frames, expected_per_frame, strict=True):
            report = pane["frame"]
            for status in ("lowered", "contact_only", "unreached"):
                self.assertEqual(report[f"{status}_count"], expected[status])
            self.assertEqual(report["excluded_count"], expected["excluded_cutout"])
            self.assertEqual(report["evaluated_count"], 63 - expected["excluded_cutout"])
            self.assertEqual(report["min_z_mm"], min(p["z_mm"] for p in pane["samples"] if p["z_mm"] is not None))
            for sample in pane["samples"]:
                first, last = sample["first_contact_action_index"], sample["last_lowering_action_index"]
                if sample["status"] == "excluded_cutout":
                    digester.update(pack("<dii", 0., -2, -2))
                else:
                    digester.update(pack("<dii", sample["z_mm"], -1 if first is None else first, -1 if last is None else last))
        self.assertEqual(digester.hexdigest(), model.sample_state_sha256)
        self.assertGreater(frames[-1]["frame"]["lowered_count"], 0)

    def test_full_mask_exact_limit_without_fabricated_stock_and_cross_scope_refusal(self):
        grid = heights()
        self.install(grid)
        oid = self.create(grid, recipe(), [0., 0., 13., 7.5], "wide-cutout")
        coarse = {"sample_spacing_mm": [20, 20]}
        summary = self.call(_INSPECT, self.args(oid, spec=coarse))
        self.assertEqual(summary["sampling"]["shape"], [1, 1])
        self.assertEqual(summary["sampling"]["evaluated_point_count"], 0)
        for frame in summary["frames"]:
            self.assertIsNone(frame["min_z_mm"])
            self.assertEqual((frame["unreached_count"], frame["lowered_count"], frame["contact_only_count"]), (0, 0, 0))
            self.assertEqual(frame["excluded_count"], 1)
        last_args = self.args(oid, spec=coarse, frame_index=summary["frame_count"]-1,
                              playback_hash=summary["playback_hash"])
        final = self.call(_READ, last_args)
        self.assertEqual(final["samples"], [{"index": 0, "x_index": 0, "y_index": 0, "xy_mm": [5.25, 3.0],
                                             "z_mm": None, "status": "excluded_cutout",
                                             "first_contact_action_index": None, "last_lowering_action_index": None}])
        self.assertEqual(self.call(_READ, last_args | {"offset": 1})["samples"], [])
        self.refuses("INVALID_ARGUMENT", _READ, last_args | {"offset": 2})
        self.refuses("INVALID_ARGUMENT", _READ, last_args | {"frame_index": summary["frame_count"]})
        self.refuses("PREVIEW_MISMATCH", _READ, last_args | {"spec": {"sample_spacing_mm": [19, 20]}})
        self.refuses("INVALID_RELIEF_PLAYBACK_SETUP", _INSPECT, self.args(oid, spec={"sample_spacing_mm": [True, 1]}))
        self.refuses("RELIEF_PLAYBACK_LIMIT", _INSPECT, self.args(oid, spec={"sample_spacing_mm": [.001, .001]}), mcp=True)
        with patch.object(relief_playback, "MAX_POINT_TESTS", 1):
            self.refuses("RELIEF_PLAYBACK_LIMIT", _READ, self.args(oid, frame_index=0,
                         playback_hash=summary["playback_hash"]))
        self.refuses("UNSUPPORTED_OPERATION_TYPE", "inspect_relief_playback", self.args(oid))
        with self.assertRaises(WorkbenchError) as old_reader:
            relief_playback.build(self.source(oid), (20., 20.))
        self.assertEqual(old_reader.exception.code, "UNSUPPORTED_OPERATION_TYPE")
        old = self.c.preview_relief_process(grid.id, recipe(), **self.c.guard(), limit=1)
        rect = self.c.cam_commit_relief_process(grid.id, recipe(), **self.c.guard(),
                                                plan_hash=old["plan_hash"], request_id="real-rectangle")["operation_id"]
        self.refuses("UNSUPPORTED_OPERATION_TYPE", _INSPECT, self.args(rect), mcp=True)
        self.refuses("UNSUPPORTED_OPERATION_TYPE", "inspect_toolpath_model", {"operation_ids": [oid], **self.c.guard()})
        self.refuses("UNSUPPORTED_OPERATION_TYPE", "inspect_eng_write_preflight", {"operation_ids": [oid], **self.c.guard()})
        legacy = self.c.inspect_relief_playback(**self.args(rect))
        self.assertEqual(legacy["scope"], "offline_saved_relief_point_playback")
        self.assertEqual(set(legacy["sampling"]), {"sample_spacing_mm", "bounds_work_mm", "shape", "point_count"})
        self.assertNotIn("excluded_count", legacy["frames"][0])
        self.assertIsNone(legacy["frames"][0]["first_action_index"])
        self.refuses("PREVIEW_MISMATCH", _READ, self.args(oid, frame_index=0, playback_hash=legacy["playback_hash"]))
        with self.assertRaises(ToolError):
            self.call(_INSPECT, self.args(oid, destination="unasked.eng"))

    def test_whole_tail_source_version_and_virtual_identity_fail_before_a_page(self):
        grid, far = heights(), replace(heights(anchor=_FAR), id="other-saved-grid")
        self.install(grid, far)
        one = self.create(grid, recipe(), _CORNER, "older")
        two = self.create(far, recipe(_FAR), _MIRRORED, "another")
        first = self.call(_INSPECT, self.args(one))
        read = self.args(one, frame_index=0, playback_hash=first["playback_hash"], limit=1)
        saved = self.source(one)
        foreign = self.source(two)
        for wrong in (replace(saved, plan_hash="0"*64), foreign):
            with patch.object(self.c, "_read_saved_relief_snapshot", return_value=wrong):
                self.refuses("PREVIEW_MISMATCH", _READ, read, mcp=True)
        wrong_model = self.c._relief_playback_l_boundary_snapshot(**self.args(two))
        with patch("engraving.relief_playback.build_l", return_value=wrong_model):
            self.refuses("PREVIEW_MISMATCH", _READ, read)
        steps = list(saved.steps)
        ix = len(steps) - 1
        steps[ix] = replace(steps[ix], line=replace(steps[ix].line, motion="connect"))
        bad_tail = replace(saved, preview=replace(saved.preview, steps=tuple(steps)))
        with patch.object(self.c, "_read_saved_relief_snapshot", return_value=bad_tail):
            error = self.refuses("INVALID_RELIEF_PLAYBACK_PATH", _READ, read, mcp=True)
            self.assertEqual((error.location.action_index, error.location.operation_id), (ix, one))

        # The last approach is moved to a point whose center is left of the
        # corner but whose radius grazes the original closed left edge. Keep
        # the preceding move linked and purely virtual so the precise failing
        # action is the approach, not simply a disconnected forged path.
        steps = list(saved.steps)
        ix = max(i for i, step in enumerate(steps) if step.line.motion == "approach")
        xy = (4.625, 4.25)  # r=.625, so the full disk reaches x=5.25 exactly.
        old = steps[ix].line
        start, end = (*xy, old.start_mm[2]), (*xy, old.end_mm[2])
        self.assertEqual(steps[ix-1].line.motion, "connect")
        steps[ix-1] = replace(steps[ix-1], line=replace(steps[ix-1].line, end_mm=start))
        steps[ix] = replace(steps[ix], line=replace(old, start_mm=start, end_mm=end))
        coast_into_cutout = replace(saved, preview=replace(saved.preview, steps=tuple(steps)))
        with patch.object(self.c, "_read_saved_relief_snapshot", return_value=coast_into_cutout):
            error = self.refuses("INVALID_RELIEF_PLAYBACK_PATH", _READ, read)
            self.assertEqual(error.location.action_index, ix)
            self.assertIn("闭缺角", error.reason)

        # Even after re-sealing the two digests, moving an internal cut knot
        # while preserving horizontal continuity and the original L boundary
        # cannot pass as the actual same S19 XY swept segments.
        steps = list(saved.steps)
        ix = next(i for i in range(len(steps)-2, -1, -1) if steps[i].line.motion == steps[i+1].line.motion == "cut")
        left, right = steps[ix].line, steps[ix+1].line
        knot = ((left.start_mm[0] + left.end_mm[0]) / 2, left.end_mm[1], left.end_mm[2])
        steps[ix] = replace(steps[ix], line=replace(left, end_mm=knot))
        steps[ix+1] = replace(steps[ix+1], line=replace(right, start_mm=knot))
        process = replace(saved.preview, steps=tuple(steps))
        process = replace(process, plan_hash=relief_process.plan_identity(process.source, process.stages, process.steps))
        operation = next(row for row in self.c.document.drawing.cam_operations if row.id == one)
        resigned = replace(saved, preview=process, plan_hash=relief_job.saved_plan_identity(operation, process.plan_hash, saved.scope))
        with patch.object(self.c, "_read_saved_relief_snapshot", return_value=resigned):
            error = self.refuses("INVALID_RELIEF_PLAYBACK_PATH", _READ, read)
            self.assertEqual(error.location.action_index, ix)
            self.assertIn("原 S19", error.reason)
        builder = relief_playback.build_l

        def edit_before_return(*args):
            result = builder(*args)
            self.c.document.edit(replace(self.c.document.drawing, height_grids=(heights(values=(*_VALUES[:-1], 6.5)), far)))
            return result

        with patch("engraving.relief_playback.build_l", side_effect=edit_before_return):
            error = self.call(_READ, read, error=True)
            self.assertEqual(error["code"], "STALE_DOCUMENT")
        self.refuses("STALE_DOCUMENT", _READ, read)
        self.refuses("STALE_OPERATION", _INSPECT, self.args(one))
        self.c.cam_set_enabled(one, False, **self.c.guard())
        self.refuses("DISABLED_OPERATION", _INSPECT, self.args(one), mcp=True)
        self.c.cam_set_enabled(one, True, **self.c.guard())
        self.install(far)
        self.refuses("MISSING_OPERATION_GRID", _INSPECT, self.args(one))


if __name__ == "__main__":
    unittest.main()
