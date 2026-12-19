"""Native v16 reopen and actual ordered explicit S22 points; no reference machining data."""

from collections import Counter
from dataclasses import replace
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
from math import inf, nextafter
from struct import pack
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import relief_job, relief_playback, relief_process
from engraving.document import KeepoutReliefOperation, WorkbenchError
import test_s21_saved_rectangular_keepout_relief as archive
from test_s22_relief_playback import event_depth as independent_depth

_INSPECT = "inspect_relief_playback_rectangular_keepout"
_READ = "read_relief_playback_rectangular_keepout_frame"
_CASES = (((0., 0.), False), ((589_613.125, -603_710.375), True))


class S22KeepoutPlaybackTests(unittest.TestCase):
    base = archive.SavedRectangularKeepoutTests
    setUp = base.setUp
    install = base.install
    state = base.state
    tool = base.tool
    create = base.create
    create_args = base.create_args
    save = base.save
    guard = base.guard

    def query(self, oid, points, **extra):
        return self.guard(oid, spec={"points_work_mm": points}, **extra)

    def refused(self, tool, args, code, *, mcp=True):
        before = self.state()
        with self.assertRaises(WorkbenchError) as err:
            getattr(self.c, tool)(**args)
        self.assertEqual(err.exception.code, code)
        if mcp:
            self.assertEqual(self.tool(tool, args, error=True)["code"], code)
        self.assertEqual(self.state(), before)
        return err.exception

    def source(self, oid):
        return self.c._read_saved_relief_snapshot(oid, **self.c.guard(), expected_type=KeepoutReliefOperation)

    def points_for(self, saved, keepout):
        a, b, c, d = keepout
        left, low, _, _ = saved.preview.source.parameters["bounds_work_mm"]
        it = saved.preview.source.steps
        crossing = next(step for step in it if step.motion == "connect"
                        and step.start_mm[1] == step.end_mm[1] and b <= step.start_mm[1] <= d
                        and min(step.start_mm[0], step.end_mm[0]) < a < c < max(step.start_mm[0], step.end_mm[0]))
        points = [[a, b], [c, d], [(a+c)/2, crossing.start_mm[1]],
                  [a, (b+d)/2], [nextafter(a, -inf), (b+d)/2], [nextafter(a, inf), (b+d)/2], [left, low]]
        vari_z_points = [[(s.start_mm[0] + s.end_mm[0])/2, s.start_mm[1]]
                         for s in it if s.motion == "cut" and s.start_mm[2] != s.end_mm[2]]
        self.assertTrue(vari_z_points)
        for i in saved.preview.source.keepout_witnesses:
            s = it[i]
            points.append([(s.start_mm[0] + s.end_mm[0])/2, s.start_mm[1]])
        points.extend(vari_z_points[::max(1, len(vari_z_points)//8)])
        return [list(p) for p in dict.fromkeys(map(tuple, points))]

    def check_frames(self, snapshot, points):
        saved = snapshot.source
        a, b, c, d = snapshot.keepout
        radius = D.from_float(saved.preview.source.parameters["tool"]["diameter_mm"])/2
        report = snapshot.summary()
        checksum = sha256()
        all_rows = [snapshot.page(i, 0, 100) for i in range(len(snapshot.frames))]
        with localcontext() as ctx:
            ctx.prec = 80
            contacts = []
            for x, y in points:
                exact = [(j, depth) for j, step in enumerate(saved.steps)
                         if (depth := independent_depth((x, y), step.line, radius)) is not None]
                excluded = a <= x <= c and b <= y <= d
                if excluded:
                    self.assertEqual(exact, [], "the cutter never nominally sweeps the original closed box")
                contacts.append((excluded, exact))
            observed_variable = False
            for i, row in enumerate(all_rows):
                frame = report["frames"][i]
                self.assertEqual(row["frame"], frame)
                self.assertEqual([sample["xy_mm"] for sample in row["samples"]], points)
                actual_evidence = set()
                for j, sample in enumerate(row["samples"]):
                    self.assertEqual(sample["index"], j)
                    excluded, exact = contacts[j]
                    f, l = sample["first_contact_action_index"], sample["last_lowering_action_index"]
                    continue_before = [(j, z) for j, z in exact if j < frame["completed_action_count"]]
                    if excluded:
                        self.assertEqual((sample["status"], sample["z_mm"], f, l), ("excluded_keepout", None, None, None))
                        checksum.update(pack("<dii", 0., -2, -2))
                        continue
                    ideal = min((z for _, z in continue_before), default=D(0))
                    status = "lowered" if ideal < 0 else "contact_only" if continue_before else "unreached"
                    self.assertEqual(sample["status"], status)
                    self.assertEqual(f, continue_before[0][0] if continue_before else None)
                    depth = D.from_float(sample["z_mm"])
                    self.assertGreaterEqual(depth, ideal - D("1e-65"))
                    self.assertLess(depth - ideal, D("1e-9"))
                    if l is not None:
                        self.assertIn(l, dict(continue_before))
                        self.assertLess(abs(depth - dict(continue_before)[l]), D("1e-9"))
                        motion = saved.steps[l].line
                        observed_variable |= motion.motion == "cut" and motion.start_mm[2] != motion.end_mm[2]
                    checksum.update(pack("<dii", sample["z_mm"], -1 if f is None else f, -1 if l is None else l))
                    actual_evidence.update(index for index in (f, l) if index is not None)
                self.assertEqual([item["index"] for item in row["cited_actions"]], sorted(actual_evidence))
                for evidence in row["cited_actions"]:
                    at = evidence["index"]
                    step = saved.steps[at]
                    sub = saved.preview.stages[0] if step.stage.kind == "rough" else saved.preview.stages[-1]
                    layer = sub.layers[step.layer_index]
                    self.assertIn(step.line.motion, ("approach", "cut"))
                    self.assertEqual(evidence["stage_id"], step.stage.stage_id)
                    self.assertEqual(evidence["start_mm"], list(step.line.start_mm))
                    self.assertEqual(evidence["end_mm"], list(step.line.end_mm))
                    origin = (at - layer.first_step_index - (layer.step_count - len(saved.preview.source.steps)))
                    self.assertEqual(evidence["source_s19_action_index"], origin)
                    self.assertEqual(saved.preview.source.steps[origin].end_mm[:2], step.line.end_mm[:2])
                tally = Counter(sample["status"] for sample in row["samples"])
                for status in ("lowered", "contact_only", "unreached"):
                    self.assertEqual(frame[f"{status}_count"], tally[status])
                self.assertEqual(frame["excluded_count"], tally["excluded_keepout"])
                self.assertEqual(frame["evaluated_count"], len(points)-tally["excluded_keepout"])
                z = [sample["z_mm"] for sample in row["samples"] if sample["z_mm"] is not None]
                self.assertEqual(frame["min_z_mm"], min(z, default=None))
        self.assertEqual(checksum.hexdigest(), snapshot.sample_state_sha256)
        self.assertTrue(observed_variable)
        self.assertGreater(report["frames"][-1]["lowered_count"], 0)
        self.assertEqual(all_rows[-1]["samples"][4]["status"], "unreached")

    def test_native_v16_near_and_mirror_reopen_exact_sweeps_cited_actions_and_bounded_pages(self):
        pairs = [(replace(grid, id=f"explicit-probe-grid-{i}"), setup, box)
                 for i, (anchor, mirror) in enumerate(_CASES)
                 for grid, setup, box, _ in [archive.fixture(anchor, mirrored=mirror)]]
        self.install(*(grid for grid, *_ in pairs))
        ops = [self.create(*pair, f"probe-{i}")[0] for i, pair in enumerate(pairs)]
        old = self.c._relief_playback_keepout_snapshot(**self.query(ops[0], self.points_for(self.source(ops[0]), pairs[0][2])))
        native = self.save("合成框样点.cad.json")
        self.assertEqual(json.loads(native.read_bytes())["schema_version"], 16)
        self.tool("open_project", self.c.guard() | {"path": native.name})
        before = self.state()
        for oid, (_, _, keepout) in zip(ops, pairs, strict=True):
            with self.subTest(oid=oid):
                source = self.source(oid)
                points = self.points_for(source, keepout)
                query = self.query(oid, points)
                snapshot = self.c._relief_playback_keepout_snapshot(**query)
                report = self.tool(_INSPECT, query)
                self.assertEqual(report, snapshot.summary())
                self.assertEqual(report["source_plan_hash"], source.plan_hash)
                self.assertEqual(report["source_s19_plan_hash"], source.preview.source.plan_hash)
                self.assertEqual(report["preview_plan_hash"], source.preview.plan_hash)
                self.assertEqual(report["scope"], relief_playback.KEEP_OUT_SCOPE)
                self.assertEqual(report["source_scope"], relief_job.KEEP_OUT_SAVED_SCOPE)
                self.assertEqual(report["keepout_work_mm"], keepout)
                self.assertEqual(report["work_frame"], source.preview.source.parameters["frame"])
                self.assertEqual(report["sampling"]["points_work_mm"], points)
                self.assertNotEqual(report["playback_hash"], old.playback_hash)
                self.assertFalse(any(report[k] for k in ("coverage_verified", "physical_verified", "machine_ready", "writes_files")))
                self.check_frames(snapshot, points)
                end = report["frame_count"] - 1
                for offset in (0, 5, len(points)):
                    paged = query | {"frame_index": end, "playback_hash": report["playback_hash"], "offset": offset, "limit": 5}
                    page = self.tool(_READ, paged)
                    self.assertEqual(page, snapshot.page(end, offset, 5))
                    self.assertEqual(page["work_frame"], report["work_frame"])
                self.assertEqual(self.state(), before)

    def test_exact_inputs_mask_only_wrong_scope_and_old_digests(self):
        grid, setup, box, _ = archive.fixture(inside_high=False)
        self.install(grid)
        oid, _ = self.create(grid, setup, box, "closed-boundary")
        a, b, c, d = box
        all_excluded = self.query(oid, [[a, d], [(a+c)/2, (b+d)/2], [c, b]])
        summary = self.tool(_INSPECT, all_excluded)
        self.assertEqual(summary["candidate_checks"], 0)
        self.assertTrue(all(row["min_z_mm"] is None and row["excluded_count"] == 3 for row in summary["frames"]))
        at_frame = all_excluded | {"frame_index": summary["frame_count"]-1, "playback_hash": summary["playback_hash"]}
        masked_page = self.tool(_READ, at_frame)
        self.assertEqual(masked_page["cited_actions"], [])
        self.assertTrue(all(p["status"] == "excluded_keepout" for p in masked_page["samples"]))
        self.refused(_READ, at_frame | {"offset": 4}, "INVALID_ARGUMENT")
        self.refused(_READ, at_frame | {"frame_index": summary["frame_count"]}, "INVALID_ARGUMENT")
        self.refused(_READ, at_frame | {"spec":{"points_work_mm": all_excluded["spec"]["points_work_mm"][::-1]}},
                     "PREVIEW_MISMATCH")
        self.refused(_READ, at_frame | {"playback_hash": summary["source_plan_hash"]}, "PREVIEW_MISMATCH")
        invalid = [[], [[a, b], [a, b]], [[a, b], [True, 1.]], [[a, b], [2**54+1, 1.]],
                   [[a, b], [nextafter(setup["bounds_work_mm"][0], -inf), b]], [[a, b]] * 65]
        for points in invalid:
            self.refused(_INSPECT, self.query(oid, points), "INVALID_ARGUMENT")
        with patch.object(self.c, "_read_saved_relief_snapshot", side_effect=AssertionError("outside workpiece")):
            self.refused(_INSPECT, self.query(oid, invalid[-2]), "INVALID_ARGUMENT")
        self.refused(_INSPECT, all_excluded | {"spec": {"sample_spacing_mm":[3.,4.]}}, "INVALID_ARGUMENT")
        with self.assertRaises(ToolError):
            self.tool(_INSPECT, all_excluded | {"output_path": "unused.txt"})
        with patch.object(relief_playback, "MAX_POINT_TESTS", 1):
            self.refused(_INSPECT, self.query(oid, [[nextafter(a, -inf), b]]), "RELIEF_PLAYBACK_LIMIT")

        ordinary_spec = archive.process(setup)
        trial = self.c.preview_relief_process(grid.id, ordinary_spec, **self.c.guard(), limit=1)
        ordinary = self.c.cam_commit_relief_process(grid.id, ordinary_spec, **self.c.guard(),
            plan_hash=trial["plan_hash"], request_id="original-rectangle")["operation_id"]
        l_box = [9.875, 7.75, *setup["bounds_work_mm"][2:]]
        trial = self.c.preview_relief_process_l_boundary(grid.id, ordinary_spec, l_box, **self.c.guard(), limit=1)
        shaped = self.c.cam_commit_relief_process_l_boundary(grid.id, ordinary_spec, l_box, **self.c.guard(),
            plan_hash=trial["plan_hash"], request_id="old-corner")["operation_id"]
        for old in (ordinary, shaped):
            self.refused(_INSPECT, self.query(old, [[a, b]]), "UNSUPPORTED_OPERATION_TYPE")
        for old_endpoint, old_id in (("inspect_relief_playback", ordinary), ("inspect_relief_playback_l_boundary", shaped)):
            args = self.guard(old_id, spec={"sample_spacing_mm":[5., 5.]})
            legacy = self.tool(old_endpoint, args)
            self.assertEqual(legacy, getattr(self.c, old_endpoint)(**args))
            self.refused(old_endpoint, args | {"operation_id": oid}, "UNSUPPORTED_OPERATION_TYPE")
            self.refused(_READ, self.query(oid, [[a, b]], frame_index=0, playback_hash=legacy["playback_hash"]),
                         "PREVIEW_MISMATCH")
        for blocked in ("inspect_toolpath_model", "inspect_eng_write_preflight"):
            self.refused(blocked, self.c.guard() | {"operation_ids": [oid]}, "UNSUPPORTED_OPERATION_TYPE")

    def test_validly_resealed_bad_tail_or_foreign_source_rejects_even_excluded_initial_frame(self):
        grid, setup, box, values = archive.fixture()
        self.install(grid)
        oid, _ = self.create(grid, setup, box, "bad-path-source")
        second, _ = self.create(grid, setup, box, "different-saved-op")
        request = self.query(oid, [box[:2]])
        report = self.tool(_INSPECT, request)
        read = request | {"frame_index": 0, "playback_hash": report["playback_hash"]}
        saved = self.source(oid)
        step = saved.steps[-1]
        bad_line = replace(step.line, end_mm=(step.line.end_mm[0], step.line.end_mm[1], 0.))
        bad = replace(saved.preview, steps=(*saved.steps[:-1], replace(step, line=bad_line)))
        seal = relief_process.plan_identity(bad.source, bad.stages, bad.steps)
        operation = self.c.document.drawing.cam_operations[0]
        forged = replace(saved, preview=replace(bad, plan_hash=seal),
                         plan_hash=relief_job.saved_plan_identity(operation, seal, saved.scope))
        with patch.object(self.c, "_read_saved_relief_snapshot", return_value=forged):
            issue = self.refused(_READ, read, "INVALID_RELIEF_PLAYBACK_PATH")
            self.assertEqual(issue.location.operation_id, oid)
            self.assertEqual(issue.location.action_index, len(saved.steps)-1)
        with patch.object(self.c, "_read_saved_relief_snapshot", return_value=self.source(second)):
            self.refused(_READ, read, "PREVIEW_MISMATCH")

        self.c.cam_set_enabled(oid, False, **self.c.guard())
        self.refused(_READ, read, "STALE_DOCUMENT")
        self.refused(_INSPECT, self.query(oid, [box[:2]]), "DISABLED_OPERATION")
        self.c.cam_set_enabled(oid, True, **self.c.guard())
        self.refused(_READ, read | self.c.guard(), "PREVIEW_MISMATCH")
        values[0] += .25
        self.install(replace(grid, elevations=pack(f"<{len(values)}f", *values)))
        self.refused(_INSPECT, self.query(oid, [box[:2]]), "STALE_OPERATION")
        self.install()
        self.refused(_INSPECT, self.query(oid, [box[:2]]), "MISSING_OPERATION_GRID")
        self.install(grid)
        current = self.tool(_INSPECT, self.query(oid, [box[:2]]))
        latest_read = self.query(oid, [box[:2]], playback_hash=current["playback_hash"], frame_index=0)
        real_page = relief_playback.KeepoutPlaybackSnapshot.page
        old_state = self.state()

        def late(snapshot, *args):
            result = real_page(snapshot, *args)
            self.install()
            return result
        with patch.object(relief_playback.KeepoutPlaybackSnapshot, "page", late):
            self.assertEqual(self.tool(_READ, latest_read, error=True)["code"], "STALE_DOCUMENT")
        self.assertEqual(self.state()[-1], old_state[-1])


if __name__ == "__main__":
    unittest.main()
