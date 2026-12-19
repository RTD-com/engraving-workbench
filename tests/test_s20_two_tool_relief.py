"""Independent cutter-envelope check of a neutral two-tool S20 preview."""

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction as F
from math import inf, nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import relief_process, relief_two_tools
from engraving.document import WorkbenchError
import test_s19_relief_rectangular_keepout as geometry
import test_s21_saved_rectangular_keepout_relief as archive

_TOOL = "preview_relief_process_two_tools"
_CASES = (((0., 0.), False), ((572_136.625, -619_890.3125), True))


def two_tools(setup):
    rough = setup | {"tool": {"tool_id": "declared-rough", "kind": "flat_end", "diameter_mm": 2.375},
                     "stepover_mm": 1.375, "max_span_mm": 3.125, "safety_z_mm": 4.375}
    finish = setup | {"tool": {"tool_id": "declared-finish", "kind": "flat_end", "diameter_mm": 1.125},
                      "stepover_mm": .75, "max_span_mm": 1.875, "safety_z_mm": 6.125}
    return {"stock_id": "one-blank", "material_id": "declared-wood", "phases": [
        {"setup": rough, "stage": {"stage_id": "rough-one", "kind": "rough", "enabled": True,
                                   "allowance_mm": .4375, "max_stepdown_mm": 1.875}},
        {"setup": finish, "stage": {"stage_id": "finish-one", "kind": "finish", "enabled": True,
                                   "max_stepdown_mm": 10.5}},
    ]}


class TwoToolReliefTests(unittest.TestCase):
    base = archive.SavedRectangularKeepoutTests
    setUp = base.setUp
    install = base.install
    state = base.state
    tool = base.tool

    def query(self, grid, spec, phase="rough", **extras):
        return {"grid_id": grid.id, "spec": spec, "phase": phase, **self.c.guard(), **extras}

    def refuse(self, request, code, *, tool=_TOOL):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            getattr(self.c, tool)(**request)
        self.assertEqual(error.exception.code, code)
        reply = self.tool(tool, request, error=True)
        self.assertEqual(reply["code"], code, reply)
        self.assertFalse(set(reply).intersection(("steps", "phases")))
        self.assertEqual(self.state(), before)
        return error.exception

    def independent_sweep(self, metadata, steps, values):
        setup, stage = (metadata[key] for key in ("setup", "stage"))
        radius = F(setup["tool"]["diameter_mm"])/2
        left, low, right, high = map(F, setup["bounds_work_mm"])
        ox, oy = setup["frame"]["origin_drawing_xy_mm"]
        safe = setup["safety_z_mm"]
        prev = {}
        any_ramp = False

        def variants(value, origin):
            return F(value), F(value + origin) - F(origin)
        for layer in stage["layers"]:
            cursor = layer["first_step_index"]
            now = {}
            current_layer = steps[cursor:cursor + layer["step_count"]]
            self.assertEqual(current_layer[0]["start_mm"][2], safe)
            self.assertEqual(current_layer[-1]["end_mm"][2], safe)
            self.assertEqual({step["stage_id"] for step in current_layer}, {stage["stage_id"]})
            self.assertEqual({step["layer_index"] for step in current_layer}, {layer["layer_index"]})
            for act in current_layer:
                a, b = act["start_mm"], act["end_mm"]
                kind = act["motion"]
                self.assertIn(kind, ("approach", "cut", "retract", "connect"))
                if kind in ("cut", "approach"):
                    ab = (b, b) if kind == "approach" else (a, b)
                    previous = tuple(prev.get(tuple(p[:2]), 0.) for p in ab)
                    self.assertEqual(act["previous_nominal_z_mm"], list(previous))
                    exact_drop = max(F(prior) - F(p[2]) for prior, p in zip(previous, ab, strict=True))
                    self.assertTrue(0 <= exact_drop <= F(act["nominal_engaged_drop_upper_mm"])
                                    <= F(stage["max_stepdown_mm"]))
                    if kind == "cut":
                        self.assertEqual(a[1], b[1])
                        self.assertNotEqual(a[0], b[0])
                        self.assertTrue(-setup["stock_thickness_mm"] <= min(a[2], b[2]) <= max(a[2], b[2]) <= 0)
                        xx = [coordinate for x in (a[0], b[0]) for coordinate in variants(x, ox)]
                        yy = variants(a[1], oy)
                        edge_x, edge_y, end_x, end_y = min(xx)-radius, min(yy)-radius, max(xx)+radius, max(yy)+radius
                        self.assertTrue(left <= edge_x < end_x <= right and low <= edge_y < end_y <= high)
                        _, peak = geometry.envelope(edge_x, edge_y, end_x, end_y, values)
                        allowance = F(stage.get("allowance_mm", 0.))
                        self.assertGreaterEqual(min(map(F, (a[2], b[2]))), peak + allowance)
                        any_ramp |= a[2] != b[2]
                        now[tuple(a[:2])] = a[2]
                        now[tuple(b[:2])] = b[2]
                    else:
                        self.assertEqual(a[:2], b[:2])
                        self.assertEqual(a[2], safe)
                else:
                    self.assertIsNone(act["previous_nominal_z_mm"])
                    self.assertIsNone(act["nominal_engaged_drop_upper_mm"])
                    self.assertEqual(b[2], safe)
                    if kind == "connect":
                        self.assertEqual(a[2], safe)
            prev = now
        return any_ramp

    def test_real_distinct_s19_sweeps_and_standalone_layers_on_near_and_mirrored_far_grid(self):
        for frame, mirror in _CASES:
            grid, setup, _, values = geometry.fixture(frame, mirrored=mirror, inside_high=False)
            self.install(grid)
            spec = two_tools(setup)
            before = self.state()
            request = self.query(grid, spec, limit=100)
            with patch.object(self.c, "_relief_finishing_snapshot", wraps=self.c._relief_finishing_snapshot) as solve:
                first = self.tool(_TOOL, request)
                self.assertEqual(solve.call_count, 2)
                self.assertEqual([call.args[1] for call in solve.call_args_list], [p["setup"] for p in spec["phases"]])
            self.assertEqual(first, self.c.preview_relief_process_two_tools(**request))
            self.assertEqual(first["scope"], relief_two_tools.SCOPE)
            self.assertEqual(first["phase_order"], ["rough", "finish"])
            self.assertEqual(first["stock_id"], spec["stock_id"])
            self.assertEqual(first["material_id"], spec["material_id"])
            self.assertFalse(any(first[key] for key in ("tool_change_planned", "physical_verified", "writes_files",
                                                        "stock_transition_verified", "machine_ready", "coverage_verified")))
            self.assertIsNone(first["inter_phase_connection"])
            metadata = first["phases"]
            self.assertEqual([item["setup"] for item in metadata], [p["setup"] for p in spec["phases"]])
            self.assertEqual({item["boundary_id"] for item in metadata}, {first["boundary_id"]})
            self.assertEqual(metadata[1]["stepdown_basis"], "unmodified_stock_top_no_cross_tool_credit")
            lines = []
            for i, (phase, phase_spec) in enumerate(zip(first["phase_order"], spec["phases"], strict=True)):
                args = request | {"phase": phase, "plan_hash": first["plan_hash"]}
                one_stage = {"setup": phase_spec["setup"], "connection": relief_process.CONNECTION,
                             "stages": [phase_spec["stage"]]}
                golden = self.c._relief_process_snapshot(grid.id, one_stage, **self.c.guard())
                self.assertNotEqual(golden.plan_hash, metadata[i]["phase_hash"])
                self.assertEqual(golden.source.plan_hash, metadata[i]["s19_source_hash"])
                offset, rows = 0, []
                while offset is not None:
                    page = self.tool(_TOOL, args | {"offset": offset})
                    self.assertEqual(page["phases"], metadata)
                    self.assertEqual(page["phase"], phase)
                    self.assertEqual(page["steps"], golden.page(offset, 100)["steps"])
                    rows.extend(page["steps"])
                    offset = page["next_offset"]
                self.assertEqual([step["index"] for step in rows], list(range(len(golden.steps))))
                self.assertEqual(rows[0]["motion"], "approach")
                self.assertEqual(rows[-1]["motion"], "retract")
                self.assertEqual(rows[0]["start_mm"][2], phase_spec["setup"]["safety_z_mm"])
                self.assertEqual(rows[-1]["end_mm"][2], phase_spec["setup"]["safety_z_mm"])
                ramp = self.independent_sweep(metadata[i], rows, values)
                if phase == "finish":
                    self.assertTrue(ramp)
                lines.append({tuple(row["start_mm"][:2]) for row in rows if row["motion"] == "cut"})
            self.assertNotEqual(lines[0], lines[1])
            self.assertTrue(lines[0] and lines[1])
            self.assertEqual(self.state(), before)

    def test_declaration_transition_token_and_actual_late_second_phase_refusals(self):
        grid, setup, _, _ = geometry.fixture(inside_high=False)
        self.install(grid)
        spec = two_tools(setup)
        request = self.query(grid, spec)
        valid = self.tool(_TOOL, request)

        def change(field, value):
            altered = deepcopy(spec)
            altered["phases"][1]["setup"][field] = value
            return request | {"spec": altered}

        different_origin = setup["frame"] | {"origin_drawing_xy_mm": [.125, 0.]}
        different_datum = setup["frame"] | {"design_height_at_stock_top_mm": nextafter(
            setup["frame"]["design_height_at_stock_top_mm"], inf)}
        with patch.object(self.c, "_relief_finishing_snapshot", side_effect=AssertionError("invalid declaration solved")):
            for key, val in (("frame", different_origin), ("frame", different_datum),
                             ("stock_thickness_mm", nextafter(setup["stock_thickness_mm"], inf)),
                             ("bounds_work_mm", [-1.5, *setup["bounds_work_mm"][1:]]),
                             ("tool", spec["phases"][0]["setup"]["tool"])):
                self.refuse(change(key, val), "INVALID_RELIEF_TWO_TOOL_SETUP")
            self.refuse(request | {"spec": spec | {"material_id": None}}, "INVALID_RELIEF_TWO_TOOL_SETUP")
            self.refuse(request | {"spec": spec | {"phases": spec["phases"][::-1]}}, "INVALID_RELIEF_TWO_TOOL_SETUP")
            disabled = deepcopy(spec)
            disabled["phases"][1]["stage"]["enabled"] = False
            self.refuse(request | {"spec": disabled}, "INVALID_RELIEF_TWO_TOOL_SETUP")

        not_yet_safe = deepcopy(spec)
        not_yet_safe["phases"][1]["stage"]["max_stepdown_mm"] = .125
        with patch.object(self.c, "_relief_finishing_snapshot", wraps=self.c._relief_finishing_snapshot) as real:
            answer = self.refuse(request | {"spec": not_yet_safe}, "RELIEF_PROCESS_STEPDOWN")
            self.assertIn("finish", str(answer))
            self.assertEqual(real.call_count, 4)  # direct and registered calls both reached the second tool
        no_fit = change("tool", {"tool_id": "explicit-wide", "kind": "flat_end", "diameter_mm": 20.})
        self.refuse(no_fit, "RELIEF_TOOL_CLEARANCE")
        rough_count, finish_count = [phase["step_count"] for phase in valid["phases"]]
        with patch.object(relief_process, "MAX_STEPS", max(rough_count, finish_count) + 1):
            self.refuse(request, "RELIEF_PROCESS_LIMIT")
        self.refuse(request | {"offset": 1}, "PREVIEW_MISMATCH")
        for new_spec in (spec | {"material_id": "different-label"},
                         deepcopy(spec)):
            if new_spec is not spec and new_spec["material_id"] == spec["material_id"]:
                new_spec["phases"][1]["setup"]["safety_z_mm"] += .125
            self.refuse(request | {"plan_hash": valid["plan_hash"], "spec": new_spec}, "PREVIEW_MISMATCH")
        self.refuse(request | {"offset": rough_count+1, "plan_hash": valid["plan_hash"]}, "INVALID_ARGUMENT")
        with self.assertRaises(ToolError):
            self.tool(_TOOL, request | {"output_path": "unused.txt"})

        rough = spec["phases"][0]
        old_spec = {"setup": rough["setup"], "connection": relief_process.CONNECTION, "stages": [rough["stage"]]}
        for hash_value in (valid["plan_hash"], valid["phases"][0]["phase_hash"]):
            self.refuse(self.c.guard() | {"grid_id": grid.id, "spec": old_spec,
                        "plan_hash": hash_value, "request_id": "must-not-save-group"},
                        "PREVIEW_MISMATCH", tool="cam_commit_relief_process")
        self.refuse(self.c.guard() | {"grid_id": grid.id, "spec": spec},
                    "INVALID_RELIEF_PROCESS_SETUP", tool="preview_relief_process")

    def test_cross_wired_tools_or_resealed_final_phase_actions_never_yield_one_partial_page(self):
        grid, setup, _, _ = geometry.fixture(inside_high=False)
        self.install(grid)
        spec = two_tools(setup)
        request = self.query(grid, spec, limit=1)
        original_solve = self.c._relief_finishing_snapshot

        def reused(grid_id, setup, **kwargs):
            return original_solve(grid_id, spec["phases"][0]["setup"], **kwargs)

        with patch.object(self.c, "_relief_finishing_snapshot",
                          side_effect=lambda grid_id, setup, document_id, expected_revision:
                          reused(grid_id, setup, document_id=document_id, expected_revision=expected_revision)):
            self.refuse(request, "PREVIEW_MISMATCH")

        original_generate = relief_process.generate

        def late(source, stages):
            plan = original_generate(source, stages)
            if stages[0].kind != "finish":
                return plan
            step = plan.steps[-1]
            bogus = replace(step.line, end_mm=(*step.line.end_mm[:2], 0.))
            rows = (*plan.steps[:-1], replace(step, line=bogus))
            return replace(plan, steps=rows, plan_hash=relief_process.plan_identity(source, plan.stages, rows))

        with patch.object(relief_process, "generate", side_effect=late):
            self.refuse(request, "PREVIEW_MISMATCH")
        group = self.tool(_TOOL, request)
        self.install(replace(grid, name="same grid new revision"))
        self.refuse(request | {"plan_hash": group["plan_hash"]}, "STALE_DOCUMENT")
        self.refuse(request | self.c.guard() | {"plan_hash": group["plan_hash"]}, "PREVIEW_MISMATCH")
        self.assertEqual(len(self.c.document.drawing.cam_operations), 0)


if __name__ == "__main__":
    unittest.main()
