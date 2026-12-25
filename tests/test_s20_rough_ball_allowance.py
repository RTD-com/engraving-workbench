"""Real v20 and registered MCP plus independent rational whole-box witnesses."""

from dataclasses import replace
from fractions import Fraction as F
from math import inf, nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, relief_rough_ball_allowance as allowance, storage
from engraving.document import WorkbenchError
import test_s19_relief_ball_finishing as ball
import test_s20_relief_rough_ball as trial
import test_s21_saved_rough_ball_relief as saved

_TOOL = "inspect_relief_rough_ball_finish_allowance"


def _val(row):
    return F(int(row["numerator"]), int(row["denominator"]))


class RoughBallAllowanceTests(unittest.TestCase):
    Support = saved.SavedRoughBallTests
    setUp, tool, state, install, save = Support.setUp, Support.tool, Support.state, Support.install, Support.save

    def _all(self, op, phase):
        req = self.c.guard() | {"operation_id": op, "phase": phase, "limit": 100}
        first = self.tool(saved._READ, req)
        page, lines = first, []
        while True:
            lines.extend(page["steps"])
            if page["next_offset"] is None:
                break
            page = self.tool(saved._READ, req | {"offset": page["next_offset"], "plan_hash": first["plan_hash"]})
        self.assertEqual([line["index"] for line in lines], list(range(first["step_count"])))
        return first, lines

    def _project(self, *, shift=(0., 0.), mirrored=False, flat=7.):
        grid, setup = ball.fixture(shift, mirrored=mirrored, flat=flat)
        self.install(grid)
        spec = trial.spec_pair(setup | {"max_span_mm": 2.5})
        spec["phases"][0]["setup"]["max_span_mm"] = .65
        args = self.c.guard() | {"grid_id": grid.id, "spec": spec}
        proof = self.tool(saved._PREVIEW, args | {"phase": "rough", "limit": 1})
        op = self.tool(saved._COMMIT, args | {"request_id": "独立合成", "plan_hash": proof["plan_hash"]})["operation_id"]
        early = self.tool(saved._READ, self.c.guard() | {"operation_id": op, "phase": "finish", "limit": 1})
        archive = self.save("名义余量合成声明.cad.json")
        self.tool("open_project", self.c.guard() | {"path": archive.name})
        f, finish = self._all(op, "finish")
        r, rough = self._all(op, "rough")
        self.assertNotEqual(early["plan_hash"], f["plan_hash"])
        self.assertEqual(r["plan_hash"], f["plan_hash"])
        selected = sorted((s for s in finish if s["motion"] == "cut"),
                          key=lambda s: (abs(s["start_mm"][1]-2.475), abs(sum(p[0] for p in
                                         (s["start_mm"], s["end_mm"]))/2-3.75)))
        request = self.c.guard() | {"operation_id": op, "source_plan_hash": f["plan_hash"],
                                    "action_indices": [selected[0]["index"]], "max_nominal_vertical_allowance_mm": .75}
        return request, finish, rough, early, grid, spec

    def _reject(self, req, code):
        before = self.state()
        failure = self.tool(_TOOL, req, error=True)
        self.assertEqual(failure["code"], code, failure)
        self.assertTrue({"results", "evidence_hash", "proof"}.isdisjoint(failure))
        self.assertEqual(before, self.state())

    def _verify(self, row, rough, finish, allowed, rough_diameter, ball_diameter):
        result_action = row["finish_action"]
        track = finish[result_action["action_index"]]
        self.assertEqual(track["motion"], "cut")
        a, b = (tuple(map(F, track[k])) for k in ("start_mm", "end_mm"))
        self.assertEqual(result_action["start_work_xyz_mm"], track["start_mm"])
        self.assertEqual(result_action["end_work_xyz_mm"], track["end_mm"])
        self.assertEqual(result_action["source_s19_action_index"], track["source_s19_action_index"])
        tip = min(a[2], b[2])
        self.assertEqual(row["lowest_ball_tip_mm"], tip)
        rad, rflat = F(ball_diameter)/2, F(rough_diameter)/2
        box = min(a[0], b[0])-rad, a[1]-rad, max(a[0], b[0])+rad, a[1]+rad
        self.assertEqual(tuple(map(_val, row["ball_sweep_bounds_work_xy_mm_exact"])), box)
        threshold = min(0, tip+F(allowed))
        self.assertEqual(_val(row["required_rough_surface_z_mm_exact"]), threshold)
        self.assertLessEqual(row["certified_nominal_vertical_allowance_upper_mm"], allowed)
        self.assertGreaterEqual(row["certified_nominal_vertical_allowance_upper_mm"], threshold-tip)
        proof = row["proof"]
        denominator = proof["dyadic_denominator"]
        witnesses = {r["action_index"]: r for r in proof["rough_witnesses"]}
        boxes, used = [], set()
        for leaf in proof["leaves"]:
            indices = leaf["dyadic_bounds"]
            u, v, w, h = indices
            self.assertTrue(0 <= u < w <= denominator and 0 <= v < h <= denominator)
            self.assertFalse(any(max(u, l) < min(w, r) and max(v, d) < min(h, t) for l, d, r, t in boxes))
            boxes.append(indices)
            xs = [box[0] + (box[2]-box[0])*F(k, denominator) for k in (u, w)]
            ys = [box[1] + (box[3]-box[1])*F(k, denominator) for k in (v, h)]
            i = leaf["rough_action_index"]
            used.add(i)
            witness = witnesses[i]
            line = rough[i]
            self.assertEqual(line["motion"], "cut")
            self.assertEqual(witness["source_s19_action_index"], line["source_s19_action_index"])
            self.assertEqual(witness["layer_index"], line["layer_index"])
            self.assertEqual(witness["start_work_xyz_mm"], line["start_mm"])
            self.assertEqual(witness["end_work_xyz_mm"], line["end_mm"])
            a0, b0 = (tuple(map(F, line[k])) for k in ("start_mm", "end_mm"))
            p, q = map(_val, witness["clip_t"])
            self.assertTrue(0 <= p <= q <= 1)
            dz = b0[2]-a0[2]
            for t in (p, q):
                self.assertLessEqual(a0[2]+t*dz, threshold)
            if p:
                self.assertTrue(dz < 0 and a0[2]+p*dz == threshold)
            if q < 1:
                self.assertTrue(dz > 0 and a0[2]+q*dz == threshold)
            segment = tuple(tuple(a+t*(b-a) for a, b in zip(a0, b0, strict=True)) for t in (p, q))
            u0, v0 = segment[0][:2]
            u1, v1 = segment[1][:2]
            for x in xs:
                for y in ys:
                    if u0 != u1:
                        foot = max(0, min(1, (x-u0)/(u1-u0)))
                    else:
                        foot = 0
                    self.assertLessEqual((x-u0-foot*(u1-u0))**2+(y-v0-foot*(v1-v0))**2, rflat**2)
        self.assertEqual(sum((r-l)*(t-d) for l, d, r, t in boxes), denominator**2)
        self.assertEqual(used, witnesses.keys())

    def test_actual_flat_surface_requires_full_multi_cut_union_after_normal_reopen(self):
        req, finish, rough, early, _, spec = self._project()
        prior = self.state()
        with patch.object(storage, "save_project", side_effect=AssertionError("diagnostic wrote project")):
            report = self.tool(_TOOL, req)
        self.assertEqual(report, self.c.inspect_relief_rough_ball_finish_allowance(**req))
        self.assertEqual(self.state(), prior)
        self.assertEqual(report["scope"], allowance.SCOPE)
        self.assertEqual(report["source_plan_hash"], req["source_plan_hash"])
        self.assertEqual(report["evidence_hash"], cam.canonical_digest({k: v for k, v in report.items() if k != "evidence_hash"}))
        self.assertTrue(report["review_only"])
        self.assertTrue(all(report[k] is False for k in ("stock_transition_verified", "coverage_verified",
            "physical_verified", "machine_ready", "tool_change_planned", "supports_save", "supports_export", "writes_files",
            "can_write_eng")))
        result, = report["results"]
        self.assertEqual(result["status"], "proven_nominal_rough_bound", result)
        self.assertGreater(len(result["proof"]["rough_witnesses"]), 1)
        self._verify(result, rough, finish, .75, 1.75, 1.25)
        self.assertEqual(self._all(req["operation_id"], "finish")[0]["phases"][1]["stepdown_basis"],
                         "unmodified_stock_top_no_cross_tool_credit")
        self.assertGreater(finish[req["action_indices"][0]]["nominal_engaged_drop_upper_mm"], .75)
        self._reject(req | {"source_plan_hash": early["plan_hash"]}, "PREVIEW_MISMATCH")
        self._reject(req | {"source_plan_hash": early["preview_plan_hash"]}, "PREVIEW_MISMATCH")
        lowered_stage = spec["phases"][1]["stage"] | {"max_stepdown_mm": .75}
        with self.assertRaises(WorkbenchError) as error:
            self.c.preview_relief_process_rough_ball_finish(
                self.c.document.drawing.height_grids[0].id, spec | {"phases": [spec["phases"][0],
                    spec["phases"][1] | {"stage": lowered_stage}]}, "finish", **self.c.guard(),
            )
        self.assertEqual(error.exception.code, "RELIEF_PROCESS_STEPDOWN")

    def test_far_real_variable_z_clip_witnesses_and_statuses(self):
        req, finish, rough, _, _, _ = self._project(shift=ball._FAR, mirrored=True, flat=None)
        self.assertTrue(any(s["start_mm"][2] != s["end_mm"][2] for s in rough if s["motion"] == "cut"))
        self.assertTrue(any(s["start_mm"][2] != s["end_mm"][2] for s in finish if s["motion"] == "cut"))
        actions = sorted((s for s in finish if s["motion"] == "cut" and 1.65 <= s["start_mm"][1] <= 3.75),
                         key=lambda item: (abs((item["start_mm"][0]+item["end_mm"][0])/2-3.75), item["index"]))[:5]
        req |= {"action_indices": [s["index"] for s in actions], "max_nominal_vertical_allowance_mm": 1.25}
        result = self.tool(_TOOL, req)
        self.assertEqual([r["finish_action"]["action_index"] for r in result["results"]], req["action_indices"])
        proved = [r for r in result["results"] if r["status"] == "proven_nominal_rough_bound"]
        self.assertTrue(proved and len(proved) < len(actions), result)
        for row in proved:
            self._verify(row, rough, finish, 1.25, 1.75, 1.25)
        self.assertTrue(any(tuple(map(_val, witness["clip_t"])) != (0, 1)
                            for row in proved for witness in row["proof"]["rough_witnesses"]))
        self.assertTrue(all(row["proof"] is None and row["status"] == "unknown"
                            for row in result["results"] if row not in proved))
        tight = self.tool(_TOOL, req | {"max_nominal_vertical_allowance_mm": 0.})
        self.assertTrue(all(r["status"] == "unknown" and r["proof"] is None for r in tight["results"]))
        original = self.tool(_TOOL, req | {"max_nominal_vertical_allowance_mm": 10.})
        self.assertTrue(all(r["status"] == "proven_original_stock_bound" and r["proof"] is None
                            for r in original["results"]))

    def test_exact_variable_clipping_both_x_directions_and_finite_corner_holes(self):
        def cut(i, a, b):
            return allowance._Cut(i, 2, tuple(map(F, a)), tuple(map(F, b)))

        asc = allowance._at_depth(cut(0, (0, 0, -4), (6, 0, -1)), F(-3))
        desc = allowance._at_depth(cut(1, (8, 0, -5), (2, 0, -2)), F(-3))
        self.assertEqual((asc.t0, asc.t1, asc.left, asc.right), (0, F(1,3), 0, 2))
        self.assertEqual((desc.t0, desc.t1, desc.left, desc.right), (0, F(2,3), 4, 8))
        rev = allowance._at_depth(cut(2, (6, 0, -1), (0, 0, -4)), F(-3))
        self.assertEqual((rev.t0, rev.t1, rev.left, rev.right), (F(2,3), 1, 0, 2))
        tangency = allowance._at_depth(cut(3, (0, 0, -3), (2, 0, -1)), F(-3))
        self.assertEqual((tangency.t0, tangency.t1, tangency.left, tangency.right), (0, 0, 0, 0))
        budget = allowance._Budget()
        _, proof, reason = budget.prove(tuple(map(F, (.5, -.5, 2.5, .5))), (asc, rev), F(1))
        self.assertIsNone(reason)
        self.assertTrue(proof)
        _, proof, reason = budget.prove(tuple(map(F, (3., -.5, 3.5, .5))), (asc, rev), F(1))
        self.assertTrue(reason and not proof)
        rows = tuple(allowance._at_depth(cut(i, (-2, y, -4), (2, y, -4)), F(-3)) for i, y in enumerate((-2, 2)))
        # Both upper and lower corners are individually covered. The interior
        # between two disjoint finite footprints is not, even after subdivision.
        _, box_proof, reason = budget.prove(tuple(map(F, (-1, -2, 1, 2))), rows, F(1))
        self.assertTrue(reason and not box_proof)

    def test_input_status_budget_bad_late_path_and_reentrant_revision_fail_closed(self):
        req, finish, _, _, grid, _ = self._project()
        invalid = next(s["index"] for s in finish if s["motion"] != "cut")
        self._reject(req | {"action_indices": [req["action_indices"][0], invalid]}, "INVALID_ARGUMENT")
        self._reject(req | {"action_indices": req["action_indices"]*2}, "INVALID_ARGUMENT")
        self._reject(req | {"max_nominal_vertical_allowance_mm": -1}, "INVALID_ARGUMENT")
        self._reject(req | {"max_nominal_vertical_allowance_mm": 100}, "INVALID_ARGUMENT")
        for bad in ({"action_indices": [True]}, {"max_nominal_vertical_allowance_mm": inf}):
            with self.assertRaises(ToolError):
                self.tool(_TOOL, req | bad)
        self._reject(req | {"max_nominal_vertical_allowance_mm": 9007199254740993}, "INVALID_ARGUMENT")
        with patch.object(allowance, "_MAX_CHECKS", 0):
            report = self.tool(_TOOL, req)
            row, = report["results"]
            self.assertEqual((row["status"], row["reason"], row["proof"]), ("unknown", "PROOF_CHECK_LIMIT", None))
        with patch.object(allowance, "_MAX_PROOF_BYTES", 1):
            row, = self.tool(_TOOL, req)["results"]
            self.assertEqual((row["status"], row["reason"], row["proof"]), ("unknown", "PROOF_REPORT_LIMIT", None))

        base = self.c._read_saved_rough_ball_relief

        def bad_tail(*a):
            success = base(*a)
            rough_part, ball_part = success.preview.operands
            path = ball_part.ball.path
            tail = path.steps[-1]
            changed = replace(tail, end_mm=(tail.end_mm[0], tail.end_mm[1], nextafter(tail.end_mm[2], inf)))
            ball_part = replace(ball_part, ball=replace(ball_part.ball, path=replace(path, steps=(*path.steps[:-1], changed))))
            return replace(success, preview=replace(success.preview, operands=(rough_part, ball_part)))

        with patch.object(self.c, "_read_saved_rough_ball_relief", side_effect=bad_tail):
            self._reject(req, "PREVIEW_MISMATCH")
        op = req["operation_id"]
        self.tool("cam_set_enabled", self.c.guard() | {"operation_id": op, "enabled": False})
        self._reject(req | self.c.guard(), "DISABLED_OPERATION")
        self.c.undo(**self.c.guard())
        req |= self.c.guard() | {"source_plan_hash": self._all(op, "finish")[0]["plan_hash"]}

        build = allowance.build

        def changed(*a):
            result = build(*a)
            self.install(replace(grid, name="晚期工程改变"))
            return result

        with patch.object(allowance, "build", side_effect=changed):
            error = self.tool(_TOOL, req, error=True)
        self.assertEqual(error["code"], "STALE_DOCUMENT")
        self.assertNotIn("results", error)


if __name__ == "__main__":
    unittest.main()
