"""Independent saved-v17 point histories with real registered dual-tool pages."""

from dataclasses import replace
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
from math import inf, nextafter
from struct import pack
import unittest
from unittest.mock import patch

from engraving import relief_job, relief_playback, relief_process, relief_two_tool_playback, relief_two_tools
from engraving.document import WorkbenchError
import test_s19_relief_rectangular_keepout as geom
import test_s20_two_tool_relief as process
import test_s21_saved_two_tool_relief as archive
from test_s22_relief_playback import event_depth as independent_depth

_INSPECT = "inspect_relief_playback_two_tools"
_READ = "read_relief_playback_two_tools_frame"
_CASES = (((0., 0.), False), ((573_381.875, -631_022.125), True))


class S22TwoToolReliefPlaybackTests(unittest.TestCase):
    fixture = archive.SavedTwoToolReviewTests
    setUp = fixture.setUp
    state = fixture.state
    install = fixture.install
    tool = fixture.tool
    save = fixture.save
    create = fixture.create
    declare = fixture.declare
    old_relief = fixture.old_relief

    def case(self, anchor=(0., 0.), mirrored=False):
        grid, setup, _, values = geom.fixture(anchor, mirrored=mirrored, inside_high=False)
        self.install(grid)
        spec = process.two_tools(setup)
        oid, _, _ = self.create(grid, spec, "two-tool-probe-native")
        return grid, setup, values, oid

    def query(self, oid, points):
        return {"operation_id": oid, "spec": {"points_work_mm": points}, **self.c.guard()}

    def refused(self, name, args, code):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            getattr(self.c, name)(**args)
        self.assertEqual(error.exception.code, code, error)
        reply = self.tool(name, args, error=True)
        self.assertEqual(reply["code"], code, reply)
        self.assertFalse(set(reply) & {"samples", "frames", "phases", "cited_actions"})
        self.assertEqual(self.state(), before)
        return error.exception

    @staticmethod
    def virtual_only(operand):
        params = operand.source.parameters
        left, low, right, _ = params["bounds_work_mm"]
        radius = D.from_float(params["tool"]["diameter_mm"]) / 2
        steps = [step.line for step in operand.steps]
        with localcontext() as ctx:
            ctx.prec = 80
            for line in steps:
                a, b = line.start_mm, line.end_mm
                if line.motion != "connect" or a[0] != b[0] or not low < a[1] < b[1]:
                    continue
                x = left + 1/64 if a[0] - left < right - a[0] else right - 1/64
                point = x, (a[1]+b[1])/2
                projected = replace(line, motion="cut", start_mm=(*a[:2], -1.), end_mm=(*b[:2], -1.))
                if (independent_depth(point, projected, radius) is not None
                        and all(independent_depth(point, step, radius) is None for step in steps)):
                    return list(point)
        raise AssertionError("Test stock needs a sample in a virtual traverse but outside all real material actions")

    def exact_frames(self, snapshot, source, summary):
        frames_by_phase = {}
        for j, phase in enumerate(source.preview.phases):
            actual = phase.snapshot
            metadata = summary["phases"][j]
            tag = metadata["phase"]
            radius = D.from_float(actual.source.parameters["tool"]["diameter_mm"]) / 2
            checks = sum(step.line.motion in ("cut", "approach") for step in actual.steps)
            checks *= len(snapshot.points_work_mm)
            self.assertEqual(metadata["candidate_checks"], checks)
            self.assertEqual(metadata["phase_hash"], phase.phase_hash)
            self.assertEqual(metadata["source_s19_plan_hash"], actual.source.plan_hash)
            self.assertTrue(any(step.line.motion == "cut" and step.line.start_mm[2] != step.line.end_mm[2]
                                for step in actual.steps))
            original_frames = []
            checksum = sha256()
            with localcontext() as ctx:
                ctx.prec = 80
                events = [
                    [(n, d) for n, step in enumerate(actual.steps)
                     if (d := independent_depth(point, step.line, radius)) is not None]
                    for point in snapshot.points_work_mm
                ]
                for i, meta in enumerate(metadata["frames"]):
                    frame = snapshot.page(tag, i, 0, 64)
                    self.assertEqual(frame["frame"], meta)
                    self.assertEqual(frame["phase"], tag)
                    self.assertEqual(frame["phases"][j]["tool"], actual.source.parameters["tool"])
                    self.assertEqual([point["xy_mm"] for point in frame["samples"]], summary["sampling"]["points_work_mm"])
                    if i == 0:
                        self.assertIsNone(meta["first_action_index"])
                        self.assertFalse(frame["cited_actions"])
                    else:
                        layer = actual.stages[0].layers[i-1]
                        self.assertEqual(meta["first_action_index"], layer.first_step_index)
                        self.assertEqual(meta["last_action_index"], layer.first_step_index + layer.step_count - 1)
                    refs = set()
                    for point in frame["samples"]:
                        z, first, last = (point["z_mm"], point["first_contact_action_index"],
                                          point["last_lowering_action_index"])
                        applicable = [(n, d) for n, d in events[point["index"]]
                                      if n < meta["completed_action_count"]]
                        ideal = min((d for _, d in applicable), default=D(0))
                        self.assertEqual(point["status"], "lowered" if ideal < 0 else
                                         "contact_only" if applicable else "unreached")
                        self.assertGreaterEqual(D.from_float(z) - ideal, -D("1e-60"))
                        self.assertLess(D.from_float(z) - ideal, D("1e-9"))
                        self.assertEqual(first, applicable[0][0] if applicable else None)
                        if last is not None:
                            self.assertEqual(last, next(n for n, d in applicable if abs(d - ideal) < D("1e-9")))
                        else:
                            self.assertEqual(z, 0.)
                        refs.update(x for x in (first, last) if x is not None)
                        checksum.update(pack("<dii", z, -1 if first is None else first, -1 if last is None else last))
                    self.assertEqual([row["index"] for row in frame["cited_actions"]], sorted(refs))
                    for row in frame["cited_actions"]:
                        index = row["index"]
                        step = actual.steps[index]
                        layer = actual.stages[0].layers[step.layer_index]
                        original = index - layer.first_step_index - (layer.step_count - len(actual.source.steps))
                        self.assertGreaterEqual(original, 0)
                        expected = step.report(index, actual.source.grid_id, actual.source.boundary_id)
                        self.assertEqual(row, expected | {"source_s19_action_index": original})
                        self.assertIn(row["motion"], ("cut", "approach"))
                        self.assertEqual(row["stage_kind"], tag)
                        self.assertEqual(actual.source.steps[original].start_mm[:2], step.line.start_mm[:2])
                        self.assertEqual(actual.source.steps[original].end_mm[:2], step.line.end_mm[:2])
                    original_frames.append(frame)
            self.assertEqual(checksum.hexdigest(), metadata["sample_state_sha256"])
            frames_by_phase[tag] = original_frames
        return frames_by_phase

    def test_saved_near_and_mirrored_far_same_work_xy_distinct_reach_and_exact_independent_evidence(self):
        for i, (anchor, mirrored) in enumerate(_CASES):
            with self.subTest(anchor=anchor):
                _, setup, _, oid = self.case(anchor, mirrored)
                project = self.save(f"名义双刀{i}.cad.json")
                saved_bytes = project.read_bytes()
                self.assertEqual(json.loads(saved_bytes)["schema_version"], 17)
                self.tool("open_project", {"path": project.name, **self.c.guard()})
                source = self.c._read_saved_two_tool_relief(oid, **self.c.guard())
                left, low, _, _ = setup["bounds_work_mm"]
                points = [[left, low], [left+.25, low+.25], [left+.0625, low+1.],
                          [5., 5.], [7., 4.], [10., 7.], self.virtual_only(source.preview.phases[1].snapshot)]
                self.assertEqual(len(points), len(set(map(tuple, points))))
                args = self.query(oid, points)
                before = self.state()
                summary = self.tool(_INSPECT, args)
                self.assertEqual(summary, getattr(self.c, _INSPECT)(**args))
                self.assertEqual(summary["scope"], relief_two_tool_playback.SCOPE)
                self.assertEqual(summary["sampling"]["points_work_mm"], points)
                self.assertEqual(summary["work_frame"], setup["frame"])
                self.assertEqual(summary["phase_order"], ["rough", "finish"])
                self.assertEqual(summary["source_plan_hash"], source.plan_hash)
                self.assertEqual(summary["preview_plan_hash"], source.preview.plan_hash)
                self.assertEqual(summary["candidate_checks"], sum(p["candidate_checks"] for p in summary["phases"]))
                self.assertIsNone(summary["inter_phase_connection"])
                for key in ("stock_transition_verified", "machine_ready", "writes_files", "physical_verified",
                            "coverage_verified", "tool_change_planned"):
                    self.assertIs(summary[key], False)
                snapshot = self.c._relief_playback_two_tools_snapshot(**args)
                self.assertEqual(summary, snapshot.summary())
                frames = self.exact_frames(snapshot, source, summary)
                r, f = (frames[tag][-1]["samples"] for tag in ("rough", "finish"))
                self.assertEqual(r[1]["status"], "unreached")
                self.assertEqual(f[1]["status"], "lowered")
                self.assertEqual(r[2]["status"], "lowered")
                self.assertEqual(f[2]["status"], "unreached")  # No cross-cutter material credit.
                self.assertEqual(f[-1]["status"], "unreached")  # Virtual footprint is not cut.
                self.assertNotEqual(r[3]["z_mm"], f[3]["z_mm"])
                for phase in ("rough", "finish"):
                    for frame_no in (0, len(frames[phase])-1):
                        for offset in (0, 2, len(points)):
                            query = args | {"phase": phase, "frame_index": frame_no, "offset": offset, "limit": 2,
                                            "playback_hash": summary["playback_hash"]}
                            reply = self.tool(_READ, query)
                            self.assertEqual(reply, snapshot.page(phase, frame_no, offset, 2))
                self.assertEqual(self.state(), before)
                self.assertEqual(project.read_bytes(), saved_bytes)
                self.c.document.edit(replace(self.c.document.drawing, cam_operations=()))

    def test_strict_inputs_wrong_source_and_combined_budget_fail_before_evaluation(self):
        grid, setup, _, oid = self.case()
        left, low, _, _ = setup["bounds_work_mm"]
        args = self.query(oid, [[left+1., low+1.], [left+2., low+2.]])
        self.refused(_INSPECT, args | {"spec": {}}, "INVALID_ARGUMENT")
        for points in ([], [[True, 2.]], [[.01]], [[2., 2.], [2., 2.]], [[left, nextafter(low, -inf)]],
                       [[10**1000, 1.]], [[left+i/128, low] for i in range(65)]):
            with self.subTest(count=len(points)):
                with patch.object(self.c, "_read_saved_two_tool_relief", side_effect=AssertionError("early refusal")):
                    self.refused(_INSPECT, self.query(oid, points), "INVALID_ARGUMENT")
        self.refused(_INSPECT, args | {"spec": {"points_work_mm": [[1., 2.]], "tool_id": "unauthorized"}},
                     "INVALID_ARGUMENT")
        info = self.tool(_INSPECT, args)
        valid = args | {"phase": "rough", "frame_index": 0, "playback_hash": info["playback_hash"]}
        for extra in ({"frame_index": 64}, {"offset": 3}):
            self.refused(_READ, valid | extra, "INVALID_ARGUMENT")
        self.refused(_READ, valid | {"playback_hash": info["source_plan_hash"]}, "PREVIEW_MISMATCH")
        self.refused(_READ, valid | self.query(oid, list(reversed(args["spec"]["points_work_mm"]))),
                     "PREVIEW_MISMATCH")
        # Neither phase alone exceeds this cap. The pair must still fail *before* any point is calculated.
        limit = info["candidate_checks"] - 1
        self.assertGreaterEqual(limit, max(phase["candidate_checks"] for phase in info["phases"]))
        with (patch.object(relief_playback, "MAX_POINT_TESTS", limit),
              patch.object(relief_playback, "_explicit_frames", side_effect=AssertionError("no one-phase output"))):
            self.refused(_INSPECT, args, "RELIEF_PLAYBACK_LIMIT")
            self.refused(_READ, valid, "RELIEF_PLAYBACK_LIMIT")
        other = self.old_relief(grid, setup, "rect", "not-v17")
        self.refused(_INSPECT, self.query(other, [[1., 1.]]), "UNSUPPORTED_OPERATION_TYPE")
        self.refused("inspect_relief_playback", dict(operation_id=oid, spec={"sample_spacing_mm": [1., 1.]},
                     **self.c.guard()), "UNSUPPORTED_OPERATION_TYPE")
        self.refused("inspect_eng_write_preflight", dict(operation_ids=[oid], **self.c.guard()), "UNSUPPORTED_OPERATION_TYPE")

    def test_full_group_late_corrupt_tail_and_old_same_id_never_return_first_frame(self):
        grid, setup, heights, oid = self.case()
        args = self.query(oid, [[1., 1.]])
        info = self.tool(_INSPECT, args)
        first = args | {"phase": "rough", "frame_index": 0, "playback_hash": info["playback_hash"]}
        actual = self.c._read_saved_two_tool_relief(oid, **self.c.guard())
        rough, finish = actual.preview.phases
        snapshot = finish.snapshot
        tail = snapshot.steps[-1]
        corrupted = replace(tail, line=replace(tail.line, end_mm=(*tail.line.end_mm[:2], 0.)))
        motions = (*snapshot.steps[:-1], corrupted)
        bad = replace(snapshot, steps=motions, plan_hash=relief_process.plan_identity(
            snapshot.source, snapshot.stages, motions))
        resealed = relief_two_tools.assemble(actual.preview.stock_id, actual.preview.material_id, rough,
                    replace(finish, snapshot=bad, phase_hash=relief_two_tools.phase_identity(bad)))
        with (patch.object(self.c, "_relief_two_tool_snapshot", return_value=resealed),
              patch.object(relief_playback, "_explicit_frames", side_effect=AssertionError("no partial evaluation"))):
            self.refused(_READ, first, "PREVIEW_MISMATCH")
            self.refused(_INSPECT, args, "PREVIEW_MISMATCH")

        # In addition to the upstream seal, exercise the S22 independent finite path gate with a damaged
        # already-projected read. Still reject before writing or sweeping the selected rough phase.
        record = self.c.document.drawing.cam_operations[0]
        altered = relief_job.SavedTwoToolReliefSnapshot(resealed, oid, relief_job.saved_plan_identity(
            record, resealed.plan_hash, relief_job.TWO_TOOL_SAVED_SCOPE))
        with (patch.object(self.c, "_read_saved_two_tool_relief", return_value=altered),
              patch.object(relief_playback, "_explicit_frames", side_effect=AssertionError("no partial evaluation"))):
            problem = self.refused(_READ, first, "INVALID_RELIEF_PLAYBACK_PATH")
            self.assertEqual(problem.location.stage_id, tail.stage.stage_id)
            self.assertEqual(problem.location.action_index, len(snapshot.steps)-1)
        self.tool("cam_set_enabled", dict(operation_id=oid, enabled=False, **self.c.guard()))
        self.refused(_INSPECT, args | self.c.guard(), "DISABLED_OPERATION")
        self.refused(_READ, first | self.c.guard(), "DISABLED_OPERATION")
        self.c.undo(**self.c.guard())
        self.refused(_READ, first, "STALE_DOCUMENT")
        self.refused(_READ, first | self.c.guard(), "PREVIEW_MISMATCH")
        self.install()
        self.refused(_INSPECT, args | self.c.guard(), "MISSING_OPERATION_GRID")
        heights[6] -= .125
        self.install(replace(grid, elevations=pack(f"<{len(heights)}f", *heights)))
        self.refused(_INSPECT, args | self.c.guard(), "STALE_OPERATION")
        self.refused(_READ, first | self.c.guard(), "STALE_OPERATION")
        self.assertEqual(setup["frame"]["z_zero"], "stock_top")


    def test_revision_changes_during_output_reject_the_entire_page(self):
        _, _, _, oid = self.case()
        args = self.query(oid, [[1., 1.]])
        info = self.tool(_INSPECT, args)
        original = relief_two_tool_playback.TwoToolPlaybackSnapshot.page
        identities = self.c.document.drawing.cam_operations
        files = self.state()[-1]

        def provide_then_switch(snapshot, *page_args):
            page = original(snapshot, *page_args)
            changed = self.c.create_line([1., 2.], [3., 5.], **self.c.guard())
            self.assertIn("entity_id", changed)
            return page

        request = args | {"phase": "finish", "frame_index": 0, "playback_hash": info["playback_hash"]}
        with patch.object(relief_two_tool_playback.TwoToolPlaybackSnapshot, "page", provide_then_switch):
            reply = self.tool(_READ, request, error=True)
        self.assertEqual(reply["code"], "STALE_DOCUMENT")
        self.assertNotIn("samples", reply)
        self.assertEqual(self.c.document.drawing.cam_operations, identities)
        self.assertEqual(self.state()[-1], files)
        self.refused(_READ, request | self.c.guard(), "PREVIEW_MISMATCH")


if __name__ == "__main__":
    unittest.main()
