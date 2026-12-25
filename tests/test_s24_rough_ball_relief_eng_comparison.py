"""Synthetic existing ENG records versus actually reloaded v20 flat/ball source actions."""

from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
import json
from math import nextafter
from struct import pack, unpack
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import eng_reference_compare as s24, relief_rough_ball_playback, storage
import test_s19_relief_ball_finishing as grid_fixture
import test_s20_two_tool_relief as flat
import test_s21_saved_rough_ball_relief as v20
import test_s21_saved_two_tool_relief as v17
from test_s24_eng_reference_compare import archive, pair

_COMPARE = "compare_eng_reference_to_relief_process_rough_ball_finish"
_READ = "read_rough_ball_relief_eng_comparison_rows"
_REFERENCE = "自建参考/两相 XYZ.ENG"
_CUT = "cut"
_PHASES = ("rough", "finish")


def _f32(point):
    return tuple(unpack("<f", pack("<f", float(x)))[0] for x in point)


class SavedRoughBallEngComparisonTests(unittest.TestCase):
    base = v20.SavedRoughBallTests
    setUp, install, save, tool, args, create = (
        base.setUp, base.install, base.save, base.tool, base.args, base.create)

    def state(self):
        doc = self.c.document
        return (doc.id, doc.revision, doc.drawing, doc.selection, doc.selection_epoch, tuple(doc._history),
                sorted((p.relative_to(self.workspace).as_posix(), p.read_bytes())
                       for p in self.workspace.rglob("*") if p.is_file() and not p.is_symlink()))

    def bind(self, uid):
        view = self.tool(v20._READ, self.c.guard() | dict(operation_id=uid, phase="rough", limit=1))
        return self.c.guard() | dict(operation_id=uid, source_plan_hash=view["plan_hash"],
                                     preview_plan_hash=view["preview_plan_hash"])

    def legacy(self, grid, setup):
        args = self.c.guard() | dict(grid_id=grid.id, spec=flat.two_tools(setup))
        old = self.tool(flat._TOOL, args | dict(phase="rough", limit=1))
        return self.tool(v17._CONFIRM, args | dict(request_id="older-two-flats",
                                                 plan_hash=old["plan_hash"]))["operation_id"]

    def fixture(self, *, far=False, with_legacy=False):
        grid, setup = (grid_fixture.fixture(grid_fixture._FAR, mirrored=True, crest=True)
                       if far else grid_fixture.fixture(crest=True))
        self.install(grid)
        older = self.legacy(grid, setup) if with_legacy else None
        uid, original = self.create(grid, setup, "latest-flat-and-ball")
        name = "公开两相.cad.json"
        before = self.bind(uid)
        self.assertEqual(json.loads(self.save(name).read_bytes())["schema_version"], 20)
        self.tool("open_project", self.c.guard() | {"path": name})
        now = self.bind(uid)
        self.assertNotEqual(before["source_plan_hash"], now["source_plan_hash"])
        native = self.c._read_saved_rough_ball_relief(uid, **self.c.guard())
        actual, blocks, mappings, synthetic = [], [], [], []
        for i, (phase, operand) in enumerate(zip(_PHASES, native.preview.operands, strict=True)):
            span = operand.rows(0, operand.count)
            # Include real approach, one variable-Z cut before a virtual
            # transfer, and that transfer. Use a separately placed reference.
            cut = next(row["index"] for row in span if row["motion"] == _CUT
                       and row["start_mm"][2] != row["end_mm"][2])
            transfer = next(row["index"] for row in span[cut+1:] if row["motion"] == "connect")
            begin = max(0, cut - 2)
            end = transfer + 1
            self.assertTrue(any(row["motion"] == "approach" for row in span[begin:end]))
            dx, dy, dz = ((.5, -2.25, 1.125), (-1.375, .75, -.625))[i]
            shift = (dx, dy, dz)

            def original_position(xyz):
                return _f32(Fraction(a) - Fraction(b) for a, b in zip(xyz, shift, strict=True))

            start = original_position(span[begin]["start_mm"])
            ref = [start]  # One real unselected record; coordinate is inherited.
            for row in span[begin:end]:
                xyz = original_position(row["end_mm"])
                if i == 1 and row["index"] == cut:
                    # Explicit discrepancy, still same record order.
                    xyz = _f32((xyz[0] + .0625, *xyz[1:]))
                ref.append(xyz)
            ref.append(ref[-1])  # Recurring position; v20 must not remove it.
            records = tuple((0x07, x, y, -z) for x, y, z in ref)
            blocks.append((i, 1, (0x46, 0x9E)[i], start, records, b"\x21" * i))
            # In rough the repeated tail is outside the selected slice. In
            # finish it is selected and must get its own reference-only row.
            mapped_count = end-begin+(i == 1)
            settings = original["spec"]["phases"][i]["setup"]
            mappings.append(pair(i, uid, settings["frame"]["frame_id"], begin, shift, record_start=1,
                                 records=mapped_count, actions=end-begin) |
                            {"phase": phase, "position_tolerance_mm": (.0001, .03125)[i]})
            actual.append(span)
            synthetic.append(ref)
        path = self.workspace / _REFERENCE
        path.parent.mkdir()
        raw, starts, offsets = archive(blocks)
        path.write_bytes(raw)
        request = now | {"path": _REFERENCE, "spec": {"units": "mm", "pairs": mappings}}
        return request, actual, blocks, synthetic, starts, offsets, older, grid

    def denied(self, request, code, method=_COMPARE):
        initial = self.state()
        failure = self.tool(method, request, error=True)
        self.assertEqual(failure["code"], code, failure)
        self.assertTrue({"rows", "pairs", "phases", "comparison_hash"}.isdisjoint(failure))
        self.assertEqual(self.state(), initial)
        return failure

    def test_reopened_near_and_far_retains_original_ordinal_xyz_and_phase(self):
        for far in (False, True):
            with self.subTest(far=far):
                if far:
                    self.setUp()
                args, original, _, refs, starts, offsets, older, _ = self.fixture(far=far, with_legacy=far)
                initial = self.state()
                with (patch.object(storage, "save_project", side_effect=AssertionError("only read allowed")),
                      patch.object(relief_rough_ball_playback, "build", side_effect=AssertionError("not playback")),
                      patch.object(self.c, "_relief_rough_ball_snapshot",
                                   wraps=self.c._relief_rough_ball_snapshot) as solve):
                    summary = self.tool(_COMPARE, args)
                    solve.assert_called_once()
                self.assertEqual(summary, self.c.compare_eng_reference_to_relief_process_rough_ball_finish(
                    **args, workspace=self.workspace))
                self.assertEqual(summary["scope"], s24.ROUGH_BALL_SCOPE)
                self.assertEqual(summary["phase_order"], list(_PHASES))
                self.assertEqual(summary["operation_index"], int(older is not None))
                self.assertEqual(summary["reference_sha256"], sha256((self.workspace / _REFERENCE).read_bytes()).hexdigest())
                for key in ("source_plan_hash", "preview_plan_hash", "operation_id", "document_id"):
                    self.assertEqual(summary[key], args[key])
                for key in ("whole_file_integrity_verified", "motion_classification_verified", "supports_export",
                            "can_write_eng", "physical_verified", "tool_change_verified", "stock_transition_verified",
                            "target_format_verified", "machine_ready", "writes_files"):
                    self.assertIs(summary[key], False, key)
                self.assertIsNone(summary["inter_phase_connection"])
                query = args | {"comparison_hash": summary["comparison_hash"]}
                head = self.tool(_READ, query | {"offset": 0, "limit": 1})
                block = self.tool(_READ, query | {"offset": 1, "limit": 100})
                rows = head["rows"] + block["rows"]
                self.assertEqual(head["next_offset"], 1)
                self.assertIsNone(block["next_offset"])
                self.assertEqual(len(rows), summary["row_count"])
                self.assertEqual([row["index"] for row in rows], list(range(len(rows))))
                for i, (phase, mapping, synthetic, acts) in enumerate(
                        zip(summary["phases"], summary["pairs"], refs, original, strict=True)):
                    setup = args["spec"]["pairs"][i]
                    self.assertEqual(phase["phase"], _PHASES[i])
                    self.assertEqual(phase["source_s19_plan_hash"], mapping["source_s19_plan_hash"])
                    self.assertEqual(phase["phase_hash"], mapping["source_hash"])
                    self.assertEqual(mapping["operation_index"], summary["operation_index"])
                    self.assertEqual(mapping["position_tolerance_mm"], setup["position_tolerance_mm"])
                    self.assertEqual(phase["tool"]["kind"], ("flat_end", "ball_end")[i])
                    self.assertFalse(mapping["tool"]["tool_geometry_verified"])
                    self.assertFalse(mapping["tool"]["identity_or_tool_change_verified"])
                    self.assertEqual(mapping["block_offset"], starts[i])
                    self.assertEqual(phase["frame"]["frame_id"], setup["work_frame_id"])
                    var_z_matches, non_cut = 0, set()
                    for local, row in enumerate(r for r in rows if r["phase"] == _PHASES[i]):
                        self.assertEqual(row["phase_index"], i)
                        self.assertEqual(row["operation_id"], args["operation_id"])
                        self.assertEqual(row["motion_classification"], "not_verified")
                        ri = local + 1
                        self.assertEqual(row["record_index"], ri)
                        self.assertEqual(row["reference"]["offset"], offsets[i][ri])
                        self.assertEqual(row["reference"]["start_xyz_mm"], list(synthetic[ri-1]))
                        self.assertEqual(row["reference"]["xyz_mm"], list(synthetic[ri]))
                        if local == mapping["action_count"]:
                            self.assertEqual(i, 1)
                            self.assertEqual(row["status"], "reference_only")
                            self.assertTrue(row["reference"]["repeated_position"])
                            self.assertIsNone(row["plan"])
                            continue
                        action = acts[mapping["action_start"] + local]
                        plan = row["plan"]
                        self.assertEqual(row["action_index"], action["index"])
                        for key in ("grid_id", "boundary_id", "stage_id", "layer_index", "row_index", "span_index",
                                    "source_s19_action_index", "motion", "start_mm", "end_mm"):
                            self.assertEqual(plan[key], action[key], (key, row))
                        if action["motion"] != _CUT:
                            non_cut.add(action["motion"])
                            self.assertEqual(row["status"], "not_comparable")
                            self.assertEqual(row["checks"], {"reason": "plan_motion_is_not_a_cut"})
                            continue
                        within = True
                        for key, source_point, trial in (("start", synthetic[ri-1], action["start_mm"]),
                                                         ("end", synthetic[ri], action["end_mm"])):
                            exact = [Fraction(a)+Fraction(b)-Fraction(c) for a, b, c in
                                     zip(source_point, setup["reference_to_work_mm"], trial, strict=True)]
                            pass_ = max(map(abs, exact)) <= Fraction(setup["position_tolerance_mm"])
                            within &= pass_
                            self.assertEqual(row["checks"][key]["within_tolerance"], pass_)
                            self.assertEqual(row["checks"][key]["delta_mm"], list(map(float, exact)))
                        self.assertEqual(row["status"], "match" if within else "difference")
                        var_z_matches += within and action["start_mm"][2] != action["end_mm"][2]
                    self.assertTrue({"approach", "retract", "connect"}.issubset(non_cut))
                    self.assertTrue(var_z_matches if i == 0 else mapping["counts"]["difference"])
                self.assertEqual(self.state(), initial)
                old_spec = {"units": "mm", "position_tolerance_mm": .1, "angle_tolerance_deg": 0.,
                            "pairs": [{k: v for k, v in item.items() if k not in {"phase", "position_tolerance_mm"}}
                                      for item in args["spec"]["pairs"]]}
                self.denied(self.c.guard() | {"path": _REFERENCE, "spec": old_spec},
                            "UNSUPPORTED_OPERATION_TYPE", "compare_eng_reference")
                self.denied(self.c.guard() | {"operation_ids": [args["operation_id"]]},
                            "UNSUPPORTED_OPERATION_TYPE", "inspect_eng_write_preflight")
                if older is not None:
                    wrong = self.tool(v17._READ, self.c.guard() | dict(operation_id=older, phase="rough", limit=1))
                    self.denied(args | dict(operation_id=older, source_plan_hash=wrong["plan_hash"],
                                           preview_plan_hash=wrong["preview_plan_hash"]), "UNSUPPORTED_OPERATION_TYPE")

    def test_exact_inclusive_xyz_limit_and_existing_reference_arc_is_not_a_chord(self):
        args, original, blocks, refs, _, _, _, _ = self.fixture()
        spec = deepcopy(args["spec"])
        finish = spec["pairs"][1]
        begin = finish["action_start"]
        selected = next(a for a in original[1][begin:begin+finish["action_count"]]
                        if a["motion"] == _CUT and a["start_mm"][2] != a["end_mm"][2])
        ri = selected["index"] - begin + finish["record_start"]
        maximum = max(abs(Fraction(raw)+Fraction(shift)-Fraction(work))
                      for record, action in ((ri-1, "start_mm"), (ri, "end_mm"))
                      for raw, shift, work in zip(refs[1][record], finish["reference_to_work_mm"],
                                                 selected[action], strict=True))
        threshold = float(maximum)
        self.assertEqual(Fraction(threshold), maximum)
        self.assertGreater(threshold, .03125)
        finish.update(record_start=ri, record_count=1, action_start=selected["index"], action_count=1,
                      position_tolerance_mm=threshold)
        for tol, outcome in ((threshold, "match"), (nextafter(threshold, 0.), "difference")):
            finish["position_tolerance_mm"] = tol
            request = args | {"spec": spec}
            report = self.tool(_COMPARE, request)
            at = report["pairs"][1]["first_row_index"]
            row, = self.tool(_READ, request | {"comparison_hash": report["comparison_hash"],
                                               "offset": at, "limit": 1})["rows"]
            self.assertEqual(row["status"], outcome)
            self.assertNotEqual(row["plan"]["start_mm"][2], row["plan"]["end_mm"][2])
        # Existing mode-1 CW half-turn. This cannot match a straight v20
        # plan, irrespective of translation/tolerance; never compare a chord.
        rough_ref = (0, 1, 0x46, (-2., 4., -1.), ((0x10, 2., 4., 0., 4.),), b"")
        raw, _, offsets = archive([rough_ref, blocks[1]])
        (self.workspace / _REFERENCE).write_bytes(raw)
        rough_cut = next(a for a in original[0] if a["motion"] == _CUT)
        spec["pairs"][0].update(record_start=0, record_count=1, action_start=rough_cut["index"], action_count=2)
        request = args | {"spec": spec}
        report = self.tool(_COMPARE, request)
        row, tail = self.tool(_READ, request | {"comparison_hash": report["comparison_hash"], "limit": 2})["rows"]
        self.assertEqual((row["reference"]["offset"], row["reference"]["sweep_deg"]), (offsets[0][0], -180.))
        self.assertEqual(row["status"], "difference")
        self.assertFalse(row["checks"]["arc_kind"]["within_tolerance"])
        self.assertEqual((tail["status"], tail["action_index"]), ("plan_only", rough_cut["index"]+1))

    def test_both_sources_and_literal_mapping_must_be_current_before_any_file_access(self):
        args, _, _, _, _, _, _, grid = self.fixture()
        initial = self.tool(_COMPARE, args)
        query = args | {"comparison_hash": initial["comparison_hash"], "limit": 1}
        with patch.object(s24, "read_reference", side_effect=AssertionError("no file before both source checks")):
            self.denied(args | {"preview_plan_hash": args["source_plan_hash"]}, "PREVIEW_MISMATCH")
            self.denied(args | {"source_plan_hash": "e"*64}, "PREVIEW_MISMATCH")
            for key, bad, code in (("phase", "rough", "INVALID_ENG_COMPARE_SPEC"),
                                   ("block_index", 0, "INVALID_ENG_COMPARE_SPEC"),
                                   ("work_frame_id", "not-the-work-frame", "ENG_COMPARE_FRAME_MISMATCH"),
                                   ("operation_id", "some-other-operation", "INVALID_ENG_COMPARE_RANGE"),
                                   ("action_start", 20000, "INVALID_ENG_COMPARE_RANGE"),
                                   ("position_tolerance_mm", None, "INVALID_ENG_COMPARE_SPEC"),
                                   ("angle_tolerance_deg", 0., "INVALID_ENG_COMPARE_SPEC")):
                changed = deepcopy(args["spec"])
                changed["pairs"][1][key] = bad
                self.denied(query | {"spec": changed}, code, _READ)
            saved = self.c._read_saved_rough_ball_relief(args["operation_id"], **self.c.guard())
            rough, finish = saved.preview.operands
            final = finish.ball.steps[-1]
            spoil = replace(final, end_mm=(final.end_mm[0]+.375, *final.end_mm[1:]))
            bad_path = replace(finish.ball.path, steps=(*finish.ball.steps[:-1], spoil))
            bad_finish = replace(finish, ball=replace(finish.ball, path=bad_path))
            with patch.object(self.c, "_read_saved_rough_ball_relief",
                              return_value=replace(saved, preview=replace(saved.preview, operands=(rough, bad_finish)))):
                self.denied(query, "INVALID_ENG_COMPARE_SOURCE", _READ)
            with patch.object(self.c, "_read_saved_rough_ball_relief",
                              return_value=replace(saved, preview=replace(saved.preview, operands=(
                                  rough, replace(finish, phase_hash="0"*64))))):
                self.denied(query, "PREVIEW_MISMATCH", _READ)
            self.tool("cam_set_enabled", self.c.guard() | {"operation_id": args["operation_id"], "enabled": False})
            self.denied(query, "STALE_DOCUMENT", _READ)
            self.denied(query | self.c.guard(), "DISABLED_OPERATION", _READ)
            self.tool("cam_set_enabled", self.c.guard() | {"operation_id": args["operation_id"], "enabled": True})
            self.c.document.edit(replace(self.c.document.drawing, height_grids=(
                replace(grid, origin_xy_mm=(grid.origin_xy_mm[0]+.125, grid.origin_xy_mm[1])),)))
            self.denied(query | self.c.guard(), "STALE_OPERATION", _READ)
        with self.assertRaises(ToolError):
            self.tool(_COMPARE, args | {"output_path": "not-accepted.eng"})

    def test_reference_both_full_blocks_page_binding_and_no_mixed_file_identities(self):
        args, _, blocks, _, _, _, _, _ = self.fixture(far=True)
        summary = self.tool(_COMPARE, args)
        query = args | {"comparison_hash": summary["comparison_hash"], "limit": 1}
        changed_spec = deepcopy(args["spec"])
        changed_spec["pairs"][1]["reference_to_work_mm"][2] += .125
        self.denied(query | {"spec": changed_spec}, "PREVIEW_MISMATCH", _READ)
        changed_spec = deepcopy(args["spec"])
        changed_spec["pairs"][1]["record_count"] += 1
        self.denied(query | {"spec": changed_spec}, "INVALID_ENG_COMPARE_RANGE", _READ)

        file = self.workspace / _REFERENCE
        original = file.read_bytes()
        replacement = file.with_suffix(".replacement")
        replacement.write_bytes(original)
        replacement.replace(file)  # All ordinary read handles are closed.
        self.denied(query, "PREVIEW_MISMATCH", _READ)

        last_block = list(blocks[1])
        # An otherwise understood mode-1 record with a nonfinite coordinate in
        # an unselected trailing record: the earlier page still cannot escape.
        last_block[4] = (*last_block[4], (0x07, float("nan"), 0., 0.))
        malformed, _, _ = archive([blocks[0], last_block])
        file.write_bytes(malformed)
        failure = self.denied(query, "INVALID_ENG", _READ)
        self.assertIn("非有限坐标", failure["message"])

        file.write_bytes(original)
        before = self.tool(_COMPARE, args)
        real_compare = s24._compare_ranges

        def drift(*a, **kw):
            result = real_compare(*a, **kw)
            moved = file.with_suffix(".replacement")
            moved.write_bytes(original)
            moved.replace(file)
            return result

        with patch.object(s24, "_compare_ranges", side_effect=drift):
            self.denied(query | {"comparison_hash": before["comparison_hash"]}, "ENG_REFERENCE_CHANGED", _READ)
        self.denied(query | {"path": "/outside/reference.ENG"}, "PATH_OUTSIDE_WORKSPACE", _READ)

        def revise(*a, **kw):
            result = real_compare(*a, **kw)
            self.c.cam_set_enabled(args["operation_id"], False, **self.c.guard())
            return result

        with patch.object(s24, "_compare_ranges", side_effect=revise):
            error = self.tool(_READ, query, error=True)
        self.assertEqual(error["code"], "STALE_DOCUMENT", error)
        self.assertTrue({"rows", "pairs", "phases", "comparison_hash"}.isdisjoint(error))
