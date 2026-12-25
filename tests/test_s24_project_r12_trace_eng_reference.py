"""Named trace -> S24 using synthetic drawings and separately authored reference slices."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import eng_reference_compare as compare
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_s17_r12_trace_toolpath as trace
import test_s21_project_r12_trace_plan as plans
from test_s24_eng_reference_compare import archive, pair


_COMPARE = "compare_eng_reference_to_project_r12_trace_plan"
_READ = "read_project_r12_trace_eng_comparison_rows"
_RELATIVE = "标注参考.ENG"


def reference_blocks():
    # Reference coordinates come from the independently authored drawing,
    # not generated actions. Four slices have distinct caller-declared
    # shifts; a repeated record and unsupported untouched block stay in.
    return [
        (0, 1, 0, (17., 14., 2.5), ((7, 17., 14., 1.25), (17, 14., 17., 14., 14.),
                                   (7, 14., 17., -2.5)), b""),
        (1, 1, 0, (10., 1., -.5), ((7, 14., 1., .5), (7, 14., 1., .5)), b"\x41"),
        (0, 1, 0, (6., 8., 3.), ((7, 22., 8., -3.), (7, 22., 8., .75),
                                 (16, 26., 8., 24., 8.)), b""),
        (1, 1, 0, (19., 12., -1.25), ((17, 16., 15., 16., 12.),), b""),
        (0, 7, 0, (0., 0., 0.), ((0xB1, 9.),), b""),
    ]


class S24R12TraceEngComparisonTests(unittest.TestCase):
    def prepare(self, origin=trace.FAR):
        helper = plans.ProjectR12TraceTests()
        self.addCleanup(helper.doCleanups)
        h = helper.example(origin)
        c = h.c
        record = helper.accepted(h)["plan"]
        old = c.read_project_r12_trace_plan(**helper.rights(record, c), limit=1)
        path = h.root / "wood.cad.json"
        c.save_project_as(path, **c.guard())
        h.path.unlink()
        c.open_project(path, **c.guard())
        rights = helper.rights(record, c)
        current = c.read_project_r12_trace_plan(**rights, limit=100)
        self.assertNotEqual(current["review_hash"], old["review_hash"])
        self.assertEqual(c.document.drawing.cam_operations, ())
        self.assertEqual(h.originals[1]["geometry_sha256"], h.originals[2]["geometry_sha256"])
        self.assertNotEqual(h.ids[1], h.ids[2])
        c.select_entities([h.ids[2], h.ids[7]])
        blocks = reference_blocks()
        raw, starts, offsets = archive(blocks)
        self.reference = h.root / _RELATIVE
        self.reference.write_bytes(raw)
        op, frame = current["operation_id"], current["frame"]["frame_id"]
        ranges = [
            pair(0, op, frame, 0, (2., -2., .5), records=3, actions=3),
            pair(1, op, frame, 5, (-6., 5., -.25), records=2, actions=1),
            pair(2, op, frame, 7, (2., -2., 0.), records=3, actions=4),
            pair(3, op, frame, 14, (0., 0., 0.), records=1, actions=1),
        ]
        args = rights | {"path": _RELATIVE, "review_hash": current["review_hash"],
                         "spec": {"units": "mm", "position_tolerance_mm": 0., "angle_tolerance_deg": 0.,
                                  "pairs": ranges}}
        self.h, self.c = h, c
        return args, record, old, current, blocks, raw, starts, offsets

    def call(self, name, args):
        return self.c.call_local(name, args, self.h.root)

    def refuse(self, name, args, code):
        before = self.h.state()
        with self.assertRaises(WorkbenchError) as got:
            self.call(name, args)
        self.assertEqual(got.exception.code, code, str(got.exception))
        self.assertEqual(self.h.state(), before)
        return got.exception

    def test_reopen_and_exact_ranges_preserve_true_cuts_and_original_ordinals(self):
        for origin in ([11.25, -9.5], trace.FAR):
            with self.subTest(origin=origin):
                args, record, _, current, _, raw, starts, offsets = self.prepare(origin)
                before = self.h.state()
                with patch.object(self.c, "_eng_write_preflight", side_effect=AssertionError("not a saved CAM lane")):
                    summary = self.call(_COMPARE, args)
                    req = args | {"comparison_hash": summary["comparison_hash"], "limit": 4}
                    first = self.call(_READ, req)
                    second = self.call(_READ, req | {"offset": first["next_offset"]})
                    last = self.call(_READ, req | {"offset": second["next_offset"]})
                self.assertIsNone(last["next_offset"])
                self.assertEqual(summary["scope"], compare.R12_TRACE_SCOPE)
                self.assertEqual(summary["source_review_hash"], current["review_hash"])
                self.assertEqual(summary["source_model_hash"], current["s17_model_hash"])
                self.assertEqual(summary["source_record_hash"], record["record_hash"])
                self.assertEqual(summary["r12_source"], record["r12_source"])
                self.assertEqual(summary["frame"]["origin_drawing_xy_mm"], origin)
                self.assertEqual(summary["reference_sha256"], sha256(raw).hexdigest())
                self.assertEqual((summary["reference_block_count"], summary["pair_count"], summary["row_count"]),
                                 (5, 4, 10))
                self.assertEqual(summary["counts"], {"match": 4, "not_comparable": 4,
                                                     "reference_only": 1, "plan_only": 1})
                self.assertEqual(summary["interblock_motion"], "not_inferred")
                for flag in ("whole_file_integrity_verified", "motion_classification_verified",
                             "physical_verified", "tool_change_verified", "target_event_semantics_verified",
                             "target_format_verified", "active_cam_operation", "machine_ready",
                             "supports_export", "can_write_eng", "writes_files"):
                    self.assertIs(summary[flag], False, flag)
                self.assertEqual([p["block_offset"] for p in summary["pairs"]], starts[:4])
                self.assertEqual(summary["pairs"][0]["boundary_start"]["status"], "not_comparable")
                self.assertEqual(summary["pairs"][0]["boundary_end"]["status"], "not_comparable")
                self.assertEqual(summary["pairs"][3]["boundary_start"]["status"], "position_only")
                self.assertTrue(all(not p["tool"]["identity_or_tool_change_verified"] for p in summary["pairs"]))

                rows = first["rows"] + second["rows"] + last["rows"]
                self.assertEqual([r["status"] for r in rows],
                                 ["not_comparable", "match", "not_comparable", "match", "reference_only",
                                  "not_comparable", "not_comparable", "match", "plan_only", "match"])
                self.assertEqual([r["reference"]["offset"] for r in rows if r["reference"]], sum(offsets[:4], []))
                self.assertTrue(rows[4]["reference"]["repeated_position"])
                self.assertEqual([r["plan"]["motion"] for r in rows if r["status"] == "not_comparable"],
                                 ["approach", "retract", "connect", "approach"])
                self.assertTrue(all(r["motion_classification"] == "not_verified" for r in rows))
                witnessed = [r for r in rows if "plan_r12_witness" in r]
                members = {m["ordinal"]: m for m in record["r12_source"]["members"]}
                for row, index, ordinal in zip(witnessed, [1, 5, 9, 10, 14], [3, 1, 8, 8, 3], strict=True):
                    self.assertEqual(row["action_index"], index)
                    self.assertEqual(row["plan"], current["steps"][index])
                    layer, path_index = row["plan"]["path_ref"]
                    self.assertEqual(row["plan_r12_witness"], members[ordinal] | {
                        "layer_index": layer, "path_index": path_index})
                self.assertEqual([r["plan"]["sweep_deg"] for r in witnessed if r["plan"]["type"] == "arc"],
                                 [90., -180., 90.])
                self.assertEqual([witnessed[i]["plan"]["end_mm"][2] for i in [0, 4]], [-.75, -1.25])
                self.assertEqual(self.call(_READ, req | {"offset": 10})["rows"], [])
                self.assertEqual(self.h.state(), before)

    def test_reversed_arc_and_explicit_tolerance_do_not_rebind_ranges(self):
        args, _, _, _, blocks, _, _, _ = self.prepare()
        summary = self.call(_COMPARE, args)
        shifted = deepcopy(args["spec"])
        shifted["position_tolerance_mm"] = .125
        shifted["pairs"][1]["reference_to_work_mm"][0] += .125
        now = self.call(_COMPARE, args | {"spec": shifted})
        self.assertEqual(now["counts"], summary["counts"])
        self.assertNotEqual(now["comparison_hash"], summary["comparison_hash"])
        self.refuse(_READ, args | {"spec": shifted, "comparison_hash": summary["comparison_hash"]},
                    "PREVIEW_MISMATCH")
        # Same endpoints, center and radii, but the opposite semicircle.
        block = blocks[2]
        arc = block[4][-1]
        blocks[2] = (*block[:4], (*block[4][:-1], (17, *arc[1:])), block[5])
        self.reference.write_bytes(archive(blocks)[0])
        result = self.call(_COMPARE, args)
        row, = self.call(_READ, args | {"comparison_hash": result["comparison_hash"], "offset": 7,
                                      "limit": 1})["rows"]
        self.assertEqual(row["status"], "difference")
        self.assertTrue(all(row["checks"][key]["within_tolerance"] for key in ("start", "end", "arc_center")))
        self.assertFalse(row["checks"]["arc_direction"]["within_tolerance"])
        self.assertEqual(row["plan_r12_witness"]["ordinal"], 8)

    def test_invalid_binding_never_opens_reference_or_uses_legacy_cam(self):
        args, _, old, current, _, _, _, _ = self.prepare()
        report = self.call(_COMPARE, args)
        page = args | {"comparison_hash": report["comparison_hash"], "limit": 1}
        for field, value, code in (
            ("operation_id", old["operation_id"], "INVALID_ENG_COMPARE_RANGE"),
            ("work_frame_id", "unverified-frame", "ENG_COMPARE_FRAME_MISMATCH"),
            ("action_start", 9, "INVALID_ENG_COMPARE_RANGE"),
            ("action_start", current["step_count"], "INVALID_ENG_COMPARE_RANGE"),
            ("action_count", compare.MAX_ROWS, "ENG_COMPARE_LIMIT"),
        ):
            spec = deepcopy(args["spec"])
            spec["pairs"][-1][field] = value
            with self.subTest(field=field, value=value), patch.object(compare, "read_reference") as unopened:
                self.refuse(_READ, page | {"spec": spec}, code)
                unopened.assert_not_called()
        for update, code in (
            ({"review_hash": None}, "INVALID_ARGUMENT"),
            ({"review_hash": old["review_hash"]}, "PREVIEW_MISMATCH"),
            ({"review_hash": current["s17_model_hash"]}, "PREVIEW_MISMATCH"),
            ({"record_hash": "0"*64}, "PROJECT_R12_TRACE_PLAN_MISMATCH"),
            ({"name": "另一个声明"}, "PROJECT_R12_TRACE_PLAN_MISMATCH"),
            ({"comparison_hash": None}, "INVALID_ARGUMENT"),
            ({"offset": True}, "INVALID_ARGUMENT"),
            ({"limit": 101}, "INVALID_ARGUMENT"),
        ):
            with self.subTest(update=update), patch.object(compare, "read_reference") as unopened:
                self.refuse(_READ, page | update, code)
                unopened.assert_not_called()
        self.refuse("compare_eng_reference", {k: args[k] for k in ("path", "spec", *self.c.guard())},
                    "UNKNOWN_OPERATION")
        self.refuse("inspect_eng_write_preflight", self.c.guard() | {"operation_ids": [current["operation_id"]]},
                    "UNKNOWN_OPERATION")
        self.refuse(_READ, page | {"offset": 11}, "INVALID_ARGUMENT")

    def test_selected_block_trailing_error_and_changed_untouched_bytes_invalidate_page(self):
        args, _, _, _, blocks, _, _, _ = self.prepare()
        report = self.call(_COMPARE, args)
        request = args | {"comparison_hash": report["comparison_hash"], "limit": 1}
        for path in ("../outside.ENG", "/absolute.ENG", _RELATIVE + ":stream", _RELATIVE + "."):
            self.refuse(_READ, request | {"path": path}, "PATH_OUTSIDE_WORKSPACE")
        last = blocks[3]
        blocks[3] = (*last[:4], (*last[4], (0xB1, 9.)), last[5])
        invalid, _, offsets = archive(blocks)
        self.reference.write_bytes(invalid)
        error = self.refuse(_READ, request, "UNSUPPORTED_ENG_ENCODING")
        self.assertIn(f"0x{offsets[3][-1]:X}", str(error))
        blocks[3] = last
        unused = blocks[-1]
        blocks[-1] = (*unused[:4], ((0xB1, 10.),), unused[5])
        self.reference.write_bytes(archive(blocks)[0])
        fresh = self.call(_COMPARE, args)
        self.assertEqual(fresh["counts"], report["counts"])
        self.assertNotEqual(fresh["reference_sha256"], report["reference_sha256"])
        self.refuse(_READ, request, "PREVIEW_MISMATCH")

    def test_same_bytes_replacement_even_after_page_assembly_rejects_page(self):
        args, _, _, _, _, raw, _, _ = self.prepare()
        original = self.call(_COMPARE, args)
        replacement = self.reference.with_name("同字节.ENG")
        replacement.write_bytes(raw)
        replacement.replace(self.reference)
        fresh = self.call(_COMPARE, args)
        self.assertEqual(fresh["reference_sha256"], original["reference_sha256"])
        self.assertNotEqual(fresh["comparison_hash"], original["comparison_hash"])
        self.refuse(_READ, args | {"comparison_hash": original["comparison_hash"]}, "PREVIEW_MISMATCH")
        replacement.write_bytes(raw)
        true_page = compare.Snapshot.page

        def replace_after_page(snapshot, *options):
            response = true_page(snapshot, *options)
            replacement.replace(self.reference)  # no open stream is held across assembly
            return response

        with patch.object(compare.Snapshot, "page", replace_after_page):
            with self.assertRaises(WorkbenchError) as got:
                self.call(_READ, args | {"comparison_hash": fresh["comparison_hash"], "limit": 1})
        self.assertEqual(got.exception.code, "ENG_REFERENCE_CHANGED")
        self.assertEqual(self.reference.read_bytes(), raw)

    def test_entire_source_is_checked_before_file_and_edit_aba_does_not_restore_report(self):
        args, _, _, _, _, _, _, _ = self.prepare()
        c = self.c
        initial = self.call(_COMPARE, args)
        genuine = c._r12_trace_toolpath_snapshot

        def corrupted(*pos, **opts):
            operation, report = genuine(*pos, **opts)
            steps = list(operation.steps)
            # Beyond even the last compared slice; the receipt is unchanged.
            self.assertEqual(steps[22].arc.sweep, -180.)
            steps[22] = replace(steps[22], arc=replace(steps[22].arc, sweep=180.))
            return replace(operation, steps=tuple(steps)), report

        page = args | {"comparison_hash": initial["comparison_hash"], "limit": 1}
        with (patch.object(c, "_r12_trace_toolpath_snapshot", side_effect=corrupted),
              patch.object(compare, "read_reference") as unopened):
            self.refuse(_READ, page, "PREVIEW_MISMATCH")
            unopened.assert_not_called()
        c.move_entities([self.h.ids[1]], [.25, 0.], **c.guard())  # #2 still occupies the original location
        with patch.object(compare, "read_reference") as unopened:
            self.refuse(_READ, page, "STALE_DOCUMENT")
            error = self.refuse(_READ, page | c.guard(), "STALE_PROJECT_R12_TRACE_PLAN_SOURCE")
            self.assertIn("#1", str(error))
            unopened.assert_not_called()
        c.undo(**c.guard())
        with patch.object(compare, "read_reference") as unopened:
            self.refuse(_READ, page | c.guard(), "PREVIEW_MISMATCH")
            unopened.assert_not_called()
        updated = c.read_project_r12_trace_plan(plan_id=args["plan_id"], name=args["name"],
                                                record_hash=args["record_hash"], **c.guard(), limit=1)
        spec = deepcopy(args["spec"])
        for p in spec["pairs"]:
            p["operation_id"] = updated["operation_id"]
        req = args | c.guard() | {"spec": spec, "review_hash": updated["review_hash"]}
        revived = self.call(_COMPARE, req)
        self.assertEqual(revived["counts"], initial["counts"])
        self.refuse(_READ, req | {"comparison_hash": initial["comparison_hash"]}, "PREVIEW_MISMATCH")

        previous_revision = c.document.revision
        true_summary = compare.Snapshot.summary

        def edit_after_summary(snapshot):
            data = true_summary(snapshot)
            c.set_contour_roles([{"entity_id": self.h.ids[8], "role": "outline"}], **c.guard())
            return data

        with patch.object(compare.Snapshot, "summary", edit_after_summary):
            with self.assertRaises(WorkbenchError) as got:
                self.call(_COMPARE, req)
        self.assertEqual(got.exception.code, "STALE_DOCUMENT")
        self.assertEqual(c.document.revision, previous_revision + 1)
        with patch.object(compare, "read_reference") as unopened:
            self.refuse(_COMPARE, req | c.guard(), "STALE_PROJECT_R12_TRACE_PLAN_SOURCE")
            unopened.assert_not_called()

    def test_registered_mcp_dispatch_is_same_read_only_as_commands(self):
        args, _, old, _, _, _, _, _ = self.prepare()
        before = self.h.state()

        def dispatch(workspace, name, arguments):
            payload = json.dumps({"tool": name, "arguments": arguments}, allow_nan=False).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace), payload)

        async def exercise():
            server = make_server(self.h.root)
            registered = {t.name: t.input_schema for t in await server.list_tools()}
            self.assertEqual(set(registered[_COMPARE]["required"]), set(args))
            self.assertEqual(set(registered[_READ]["required"]), set(args) | {"comparison_hash"})
            self.assertFalse(registered[_COMPARE]["additionalProperties"])
            self.assertFalse(registered[_READ]["additionalProperties"])
            result = (await server.call_tool(_COMPARE, args)).structured_content
            self.assertEqual(result["result"], self.call(_COMPARE, args))
            page = args | {"comparison_hash": result["result"]["comparison_hash"], "offset": 3, "limit": 1}
            view = (await server.call_tool(_READ, page)).structured_content
            self.assertEqual(view["result"], self.call(_READ, page))
            bad = (await server.call_tool(_READ, page | {"review_hash": old["review_hash"]})).structured_content
            self.assertEqual((bad["ok"], bad["error"]["code"]), (False, "PREVIEW_MISMATCH"))
            self.assertNotIn("result", bad)
            with self.assertRaises(ToolError):
                await server.call_tool(_READ, page | {"destination": "must-not-write.ENG"})

        with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
            asyncio.run(exercise())
        self.assertEqual(self.h.state(), before)
