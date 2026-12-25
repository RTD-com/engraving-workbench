"""Explicit synthetic reference slices and real neutral R12 + planar source comparisons."""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from math import nextafter
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import eng_motion, eng_reference_compare as comparison, ordered_job_review as ordered
from engraving.commands import Commands

import test_s14_ordered_offline_job as inputs
from test_s24_eng_reference_compare import archive, pair

_COMPARE = "compare_eng_reference_to_ordered_job"
_READ = "read_ordered_job_eng_comparison_rows"
_S14 = "inspect_ordered_offline_job"
_PATH = "合成 参考/三道.ENG"


class S24OrderedEngCompareTests(unittest.TestCase):
    setUp = inputs.S14OrderedOfflineJobTests.setUp
    tool = inputs.S14OrderedOfflineJobTests.tool
    fixture = inputs.S14OrderedOfflineJobTests.fixture
    planar = inputs.S14OrderedOfflineJobTests.planar
    commit_pair = inputs.S14OrderedOfflineJobTests.commit_pair
    request = inputs.S14OrderedOfflineJobTests.request
    refuse = inputs.S14OrderedOfflineJobTests.refuse
    all_steps = inputs.S14OrderedOfflineJobTests.all_job_steps

    def state(self):
        doc = self.c.document
        files = sorted((p.relative_to(self.workspace).as_posix(), p.read_bytes())
                       for p in self.workspace.rglob("*") if p.is_file() and not p.is_symlink())
        return doc.drawing, doc.revision, doc.selection, doc.selection_epoch, tuple(doc._history), files

    def prepare(self, base=(16.75, -43.125), *, reflected=False):
        declaration, (_, _, keep, _), _ = self.fixture(base, reverse=reflected)
        oid, _ = self.planar(base)
        plan = self.commit_pair(declaration)
        scope = self.request(oid, plan, pair_first=reflected)
        current = self.tool(_S14, scope)
        blocks, maps, steps_by_op = [], [], {}
        sx = -1 if reflected else 1
        for index, row in enumerate(current["operations"]):
            op_id = row["operation_id"]
            steps = self.all_steps(scope, current, row)
            steps_by_op[op_id] = steps
            # Identify the requested ordinal slice, not reference values:
            # all reference coordinates below come from the independent authored
            # source drawing and box dimensions, not generated action data.
            if op_id == oid:
                start = next(i for i, motion in enumerate(steps) if motion["type"] == "arc")
                a, b, c = (7., 6., -.75), (13., 6., -.75), (10., 6.)
                line_end = (15.5, 9.25, -.75)
                shift = (12., -4., 2.)
                tool, distances, angles, selected_ref, selected_act = 0, 0., 0., 2, 2
                signs = 0x10
            elif row["mode"] == "on_line":
                start = next(i for i, motion in enumerate(steps) if motion.get("sweep_deg") == -180)
                a, b, c = (-6.5*sx, 7.875, -.75), (1.5*sx, 7.875, -.75), (-2.5*sx, 7.875)
                line_end = None
                shift = (-3.5, 2., -1.75)
                tool, distances, angles, selected_ref, selected_act = 1, .015625, 1.25, 1, 1
                signs = 0x11 if reflected else 0x10  # Same geometric endpoints, opposite signed arc.
            else:
                start = next(i for i, motion in enumerate(steps) if motion["motion"] == "cut")
                # First nominal raster centerline, using only the declared
                # rectangle sides and tool radius. Independent reference omits
                # the ~1 micrometre conservative inset; allow that in this lane.
                left, right = min(0., 56.*sx)-2.375*sx+1.625, max(0., 56.*sx)-2.375*sx-1.625
                a, b, c = (left, 4.75, -.75), (right, 4.75, -.75), None
                line_end = b  # A repeated reference position, not a synthetic plan action.
                shift = (.5, -5.25, 1.)
                tool, distances, angles, selected_ref, selected_act = 1, .0001, .125, 2, 1
                signs = None

            def original(work):
                return tuple(x-y for x, y in zip(work, shift))

            anchor, destination = original(a), original(b)
            if signs is not None:
                records = [(signs, *destination[:2], c[0]-shift[0], c[1]-shift[1])]
            else:
                records = [(7, *destination[:2], -destination[2])]
            if line_end is not None:
                tail = original(line_end)
                records += [(7, *tail[:2], -tail[2])]
            blocks.append((tool, 1, 0x19+7*index, anchor, tuple(records), b"p" if index == 0 else b""))
            maps.append(pair(index, op_id, row["frame"]["frame_id"], start, shift,
                             records=selected_ref, actions=selected_act)
                        | {"position_tolerance_mm": distances, "angle_tolerance_deg": angles})
        blocks.append((0, 7, 0, (2., 3., 1.), ((0xB1, 9.),), b"?"))  # Unselected opaque payload.
        raw, block_offsets, locations = archive(blocks)
        ref = self.workspace / _PATH
        ref.parent.mkdir(exist_ok=True)
        ref.write_bytes(raw)
        return (scope | {"review_hash": current["review_hash"], "path": _PATH, "spec": {"units": "mm", "pairs": maps}},
                current, keep, blocks, raw, block_offsets, locations, steps_by_op)

    def assert_exact_scope(self, result, request, neutral):
        self.assertEqual(result["scope"], comparison.ORDERED_SCOPE)
        self.assertEqual(result["source_review_scope"], ordered.SCOPE)
        self.assertEqual(result["source_review_hash"], request["review_hash"])
        self.assertEqual(result["sources"], neutral["sources"])
        self.assertEqual(result["source_order"], request["source_order"])
        self.assertEqual(result["units"], "mm")
        for flag in ("whole_file_integrity_verified", "motion_classification_verified", "physical_verified",
                     "inter_operation_motions_generated", "can_write_eng", "writes_files", "machine_ready",
                     "supports_export"):
            self.assertIs(result[flag], False, flag)
        self.assertEqual(result["interblock_motion"], "not_inferred")
        self.assertNotIn("source_preflight_hash", result)

    def test_exact_near_and_reflected_far_original_records_and_independent_tolerances(self):
        for base, far in (((16.75, -43.125), False), ((-512_923.625, 618_441.375), True)):
            with self.subTest(base=base):
                self.c = Commands()
                args, neutral, _, _, raw, starts, offsets, original = self.prepare(base, reflected=far)
                before = self.state()
                c = self.c
                with (patch.object(c, "_eng_write_preflight") as legacy,
                      patch.object(c, "_ordered_offline_job", wraps=c._ordered_offline_job) as sources,
                      patch.object(eng_motion, "decode_motion_block", wraps=eng_motion.decode_motion_block) as decode):
                    report = self.tool(_COMPARE, args)
                    sources.assert_called_once()
                    legacy.assert_not_called()
                    self.assertEqual(decode.call_count, 3)
                self.assertEqual(c.compare_eng_reference_to_ordered_job(**args, workspace=self.workspace), report)
                self.assert_exact_scope(report, args, neutral)
                self.assertEqual(report["reference_sha256"], sha256(raw).hexdigest())
                self.assertEqual((report["reference_block_count"], report["pair_count"], report["row_count"]), (4, 3, 5))
                counts = dict(match=3 if far else 4, reference_only=1)
                if far:
                    counts["difference"] = 1
                self.assertEqual(report["counts"], counts)
                rows, offset = [], 0
                while offset is not None:
                    request = args | {"comparison_hash": report["comparison_hash"], "offset": offset, "limit": 2}
                    page = self.tool(_READ, request)
                    self.assertEqual(page, c.read_ordered_job_eng_comparison_rows(**request, workspace=self.workspace))
                    rows.extend(page["rows"])
                    offset = page["next_offset"]
                for index, (reported, declared, lane) in enumerate(zip(report["pairs"], args["spec"]["pairs"],
                                                                     neutral["operations"], strict=True)):
                    for k, v in declared.items():
                        self.assertEqual(reported[k], v, k)
                    self.assertEqual(reported["source_action_sha256"], lane["action_sha256"])
                    self.assertEqual(reported["frame"], lane["frame"])
                    self.assertEqual(reported["source_record_id"], lane["source_record_id"])
                    self.assertEqual(reported["block_offset"], starts[index])
                    self.assertFalse(reported["tool"]["identity_or_tool_change_verified"])
                    self.assertEqual(reported["boundary_start"]["status"], "position_only")
                    self.assertEqual(reported["boundary_end"]["status"],
                                     "position_only" if declared["record_count"] == declared["action_count"] else "not_comparable")
                    mapped = [row for row in rows if row["pair_index"] == index]
                    self.assertEqual(mapped[0]["reference"]["offset"], offsets[index][0])
                    for row in mapped:
                        self.assertEqual(row["motion_classification"], "not_verified")
                        if row["plan"] is not None:
                            self.assertEqual(row["plan"], original[lane["operation_id"]][row["action_index"]])
                    if lane["mode"] == "rectangular_island_pocket":
                        self.assertEqual(mapped[-1]["status"], "reference_only")
                        self.assertTrue(mapped[-1]["reference"]["repeated_position"])
                    else:
                        self.assertEqual(mapped[0]["plan"]["sweep_deg"], -180)
                        self.assertEqual(mapped[0]["reference"]["sweep_deg"],
                                         180 if far and lane["source_kind"] == ordered.PAIR else -180)
                self.assertEqual(self.state(), before)

    def test_late_mapping_and_full_selected_decode_fail_closed_even_for_first_row(self):
        args, neutral, keep, blocks, _, _, offsets, _ = self.prepare()
        c = self.c
        report = self.tool(_COMPARE, args)
        request = args | {"comparison_hash": report["comparison_hash"], "limit": 1}
        for key, value, code in (("action_count", 4096, "INVALID_ENG_COMPARE_RANGE"),
                                 ("work_frame_id", "wrong", "ENG_COMPARE_FRAME_MISMATCH"),
                                 ("operation_id", neutral["operations"][0]["operation_id"], "INVALID_ENG_COMPARE_RANGE")):
            bad = deepcopy(args["spec"])
            bad["pairs"][-1][key] = value
            with patch.object(comparison, "read_reference") as no_open:
                self.refuse(_READ, request | {"spec": bad}, code)
                no_open.assert_not_called()
        bad = deepcopy(args["spec"])
        bad["pairs"][-1]["action_count"] = 8192
        self.refuse(_COMPARE, args | {"spec": bad}, "ENG_COMPARE_LIMIT")
        bad = deepcopy(args["spec"])
        bad["pairs"][-1]["block_index"] = 32
        with patch.object(eng_motion, "decode_motion_block") as no_decode:
            self.refuse(_READ, request | {"spec": bad}, "INVALID_ENG_COMPARE_RANGE")
            no_decode.assert_not_called()
        bad = deepcopy(args["spec"])
        del bad["pairs"][-1]["angle_tolerance_deg"]
        self.refuse(_COMPARE, args | {"spec": bad}, "INVALID_ENG_COMPARE_SPEC")
        bad = deepcopy(args["spec"])
        bad["pairs"][1]["block_index"] = 0
        bad["pairs"][1]["record_start"] = 2
        self.refuse(_COMPARE, args | {"spec": bad}, "INVALID_ENG_COMPARE_SPEC")
        with patch.object(comparison, "read_reference") as no_open:
            self.refuse(_COMPARE, args | {"review_hash": "0"*64}, "PREVIEW_MISMATCH")
            self.refuse(_COMPARE, args | {"source_order": list(reversed(args["source_order"]))}, "PREVIEW_MISMATCH")
            no_open.assert_not_called()
        with self.assertRaises(ToolError):
            self.tool(_COMPARE, args | {"claimed_safe": True})
        with self.assertRaises(ToolError):
            self.tool(_READ, request | {"destination": "no-output.eng"})
        for bad_path in ("/outside/ref.eng", "合成 参考/三道.ENG:stream", "合成 参考/三道.ENG."):
            self.refuse(_COMPARE, args | {"path": bad_path}, "PATH_OUTSIDE_WORKSPACE")

        last = blocks[2]
        blocks[2] = (*last[:4], (*last[4], (0xB1, 9.)), last[-1])
        raw, _, new_offsets = archive(blocks)
        (self.workspace / _PATH).write_bytes(raw)
        rejection = self.refuse(_READ, request, "UNSUPPORTED_ENG_ENCODING")
        self.assertGreater(new_offsets[2][-1], offsets[2][0])
        self.assertIn(f"0x{new_offsets[2][-1]:X}", rejection["message"])
        c.move_entities([keep], [.375, -.125], **c.guard())
        with patch.object(comparison, "read_reference") as no_open:
            self.refuse(_READ, request, "STALE_DOCUMENT")
            self.refuse(_READ, request | c.guard(), "STALE_PROJECT_RECIPE_PLAN_SOURCE")
            no_open.assert_not_called()

    def test_tolerance_and_reference_identity_bind_every_page_with_no_partial_result(self):
        args, _, _, _, raw, _, _, _ = self.prepare()
        original = self.tool(_COMPARE, args)
        opt = deepcopy(args["spec"])
        # The same true arc's XY start/end/center are offset exactly +0.125.
        # Only this lane's inclusive tolerance may absorb it.
        opt["pairs"][0]["reference_to_work_mm"][0] += .125
        opt["pairs"][0]["position_tolerance_mm"] = .125
        equal_args = args | {"spec": opt}
        equal = self.tool(_COMPARE, equal_args)
        self.assertEqual(equal["counts"], original["counts"])
        self.assertNotEqual(equal["comparison_hash"], original["comparison_hash"])
        strict_spec = deepcopy(opt)
        strict_spec["pairs"][0]["position_tolerance_mm"] = nextafter(.125, 0.)
        strict = self.tool(_COMPARE, args | {"spec": strict_spec})
        self.assertEqual(strict["counts"], {"match": 2, "difference": 2, "reference_only": 1})
        self.refuse(_READ, equal_args | {"comparison_hash": original["comparison_hash"]}, "PREVIEW_MISMATCH")

        path = self.workspace / _PATH
        replacement = path.with_name("字节相同替换.ENG")
        replacement.write_bytes(raw)
        replacement.replace(path)
        fresh = self.tool(_COMPARE, args)
        self.assertEqual(fresh["reference_sha256"], original["reference_sha256"])
        self.assertNotEqual(fresh["comparison_hash"], original["comparison_hash"])
        self.refuse(_READ, args | {"comparison_hash": original["comparison_hash"]}, "PREVIEW_MISMATCH")

        replacement.write_bytes(raw)
        actual = eng_motion.decode_motion_block
        seen = []

        def change_last(block, payload):
            rows = actual(block, payload)
            seen.append(block.index)
            if block.index == 2:
                replacement.replace(path)
            return rows

        with patch.object(eng_motion, "decode_motion_block", side_effect=change_last):
            error = self.tool(_READ, args | {"comparison_hash": fresh["comparison_hash"], "limit": 1}, error=True)
            self.assertEqual(error["code"], "ENG_REFERENCE_CHANGED", error)
            self.assertEqual(seen, [0, 1, 2])
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(self.tool(_COMPARE, args)["counts"], original["counts"])

        true_source = self.c._ordered_offline_job

        def change_plan(*values, **kwargs):
            original = true_source(*values, **kwargs)
            op = original.operations[-1]
            bad = replace(op.steps[-1], end=op.steps[-1].start)
            return replace(original, operations=(*original.operations[:-1], replace(op, steps=(*op.steps[:-1], bad))))

        with (patch.object(self.c, "_ordered_offline_job", side_effect=change_plan),
              patch.object(comparison, "read_reference") as no_open):
            self.refuse(_COMPARE, args, "INVALID_ENG_COMPARE_SOURCE")
            no_open.assert_not_called()
