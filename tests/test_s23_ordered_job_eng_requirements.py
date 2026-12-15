"""Strict registered S23 diagnostics on real neutral review operands, not ENG data."""
from collections import Counter
from dataclasses import replace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import eng_write_preflight as preflight, ordered_job_review as ordered, storage
from engraving.commands import Commands
from engraving.document import WorkbenchError
import test_s14_ordered_offline_job as inputs

_DIAG = "inspect_ordered_offline_job_eng_requirements"
_S14 = "inspect_ordered_offline_job"
_READ = "read_ordered_offline_job_steps"
_OLD = "inspect_eng_write_preflight"
_ARCS = "ENG_SIGNED_XY_ARCS_UNVERIFIED"
_VIRTUAL = "ENG_VIRTUAL_CONNECTIONS_UNVERIFIED"


class S23OrderedJobEngRequirementsTests(unittest.TestCase):
    setUp = inputs.S14OrderedOfflineJobTests.setUp
    state = inputs.S14OrderedOfflineJobTests.state
    tool = inputs.S14OrderedOfflineJobTests.tool
    fixture = inputs.S14OrderedOfflineJobTests.fixture
    planar = inputs.S14OrderedOfflineJobTests.planar
    commit_pair = inputs.S14OrderedOfflineJobTests.commit_pair
    request = inputs.S14OrderedOfflineJobTests.request
    refuse = inputs.S14OrderedOfflineJobTests.refuse
    all_steps = inputs.S14OrderedOfflineJobTests.all_job_steps

    def assert_blocked(self, result):
        self.assertEqual(result["scope"], "offline_ordered_job_eng_requirements")
        self.assertEqual(result["status"], "blocked")
        for key in ("can_write_eng", "supports_export", "writes_files", "physical_verified", "machine_ready",
                    "executable_model", "inter_operation_motions_generated"):
            self.assertIs(result[key], False, key)
        self.assertNotIn("page", result)
        self.assertNotIn("preflight_hash", result)
        self.assertEqual(result["diagnostic_hash"],
                         inputs.independent_digest({k: v for k, v in result.items() if k != "diagnostic_hash"}))

    def check_location(self, loc, step, row):
        self.assertEqual(loc["operation_id"], row["operation_id"])
        self.assertEqual(loc["operation_index"], row["operation_index"])
        self.assertEqual(loc["action_index"], step["index"])
        self.assertEqual(loc["entity_id"], step["entity_id"])
        self.assertEqual(loc["path_ref"], step["path_ref"])
        self.assertEqual(loc["layer_index"], step["path_ref"][0])
        self.assertEqual(loc["start_mm"], step["start_mm"])
        self.assertEqual(loc["end_mm"], step["end_mm"])
        self.assertEqual(loc["units"], "mm")
        self.assertEqual(loc["frame_id"], row["frame"]["frame_id"])

    def inspect_complete(self, args, neutral):
        c = self.c
        call = args | {"review_hash": neutral["review_hash"]}
        with (patch.object(c, "_ordered_offline_job", wraps=c._ordered_offline_job) as source,
              patch.object(storage, "read_dxf") as no_dxf, patch.object(storage, "save_project") as no_save,
              patch.object(storage, "export_dxf") as no_export):
            result = self.tool(_DIAG, call)
            source.assert_called_once()
            self.assertEqual(result, c.inspect_ordered_offline_job_eng_requirements(**call))
            no_dxf.assert_not_called()
            no_save.assert_not_called()
            no_export.assert_not_called()
        self.assert_blocked(result)
        self.assertEqual((result["units"], result["operation_count"], result["action_count"]),
                         ("mm", 3, neutral["step_count"]))
        for key in ("document_id", "revision", "review_hash", "source_order", "sources"):
            self.assertEqual(result[key], neutral[key])
        self.assertEqual(result["review_scope"], neutral["scope"])
        originals = [self.all_steps(args, neutral, row) for row in neutral["operations"]]
        samples = {}
        for row, old, steps in zip(result["operations"], neutral["operations"], originals, strict=True):
            for key in ("operation_id", "source_kind", "source_index", "source_operation_index", "source_scope",
                        "source_record_id", "source_model_sha256", "tool", "frame", "stock", "source", "step_count",
                        "action_counts", "arc_count", "warning_codes"):
                self.assertEqual(row[key], old[key], key)
            self.assertEqual(row["neutral_action_sha256"], old["action_sha256"])
            self.assertEqual(row["source_hash"], old["source_model_hash"])
            self.assertEqual(row["declared_geometry_parameters"], old["parameters"])
            self.assertIs(row["design_preview_available"], True)
            self.assertIs(row["eligible_eng_source"], False)
            self.assertIn("NOT_ELIGIBLE", row["source_blocker"]["code"])
            self.assertIn("ENG_COORDINATE_ENCODING_UNVERIFIED", row["common_unverified_codes"])
            self.assertIn("ENG_FEED_AND_SPEED_UNVERIFIED", row["common_unverified_codes"])
            self.assertNotIn("steps", row)
            evidence = row["observed_motion"]
            cut = [step for step in steps if step["motion"] in ("cut", "drill")]
            arcs = [step for step in steps if step["type"] == "arc"]
            virtual = [step for step in steps if step["motion"] == "connect"]
            z_levels = [min(step["start_mm"][2], step["end_mm"][2]) for step in cut]
            self.check_location(evidence["first_cut_or_drill"], cut[0], row)
            self.check_location(evidence["last_cut_or_drill"], cut[-1], row)
            self.assertEqual((evidence["first_cut_or_drill_z_mm"], evidence["last_cut_or_drill_z_mm"],
                              evidence["minimum_cut_or_drill_z_mm"]), (z_levels[0], z_levels[-1], min(z_levels)))
            self.assertEqual(evidence["virtual_connection_count"], len(virtual))
            directions = Counter("clockwise" if v["sweep_deg"] < 0 else "counterclockwise" for v in arcs)
            self.assertEqual(evidence["arc_direction_counts"],
                             {side: directions[side] for side in ("clockwise", "counterclockwise")})
            requirements = {line["code"]: line for line in row["action_requirements"]}
            for code, source in ((_ARCS, arcs), (_VIRTUAL, virtual)):
                if not source:
                    self.assertNotIn(code, requirements)
                    continue
                requirement = requirements[code]
                self.assertEqual(requirement["affected_count"], len(source))
                for loc, step in zip(requirement["locations"], source[:8], strict=True):
                    self.check_location(loc, step, row)
                    if code == _ARCS:
                        self.assertEqual(loc["arc"], {k: step[k] for k in ("center_mm", "radius_mm", "start_angle_deg", "sweep_deg")})
                        self.assertEqual(loc["direction"], "clockwise" if step["sweep_deg"] < 0 else "counterclockwise")
                    else:
                        self.assertEqual(loc["motion"], "connect")
                        self.assertEqual(loc["virtual_safety_plane_z_mm"], step["start_mm"][2])
                samples.setdefault(code, []).extend(requirement["locations"])
            self.assertNotIn("ENG_VARIABLE_Z_CUT_UNVERIFIED", requirements)
        old_cross = [_["cross_source"] for _ in neutral["transitions"]]
        self.assertEqual([row["cross_source"] for row in result["transitions"]], old_cross)
        for index, row in enumerate(result["transitions"]):
            self.assertEqual((row["from_operation_index"], row["to_operation_index"]), (index, index+1))
            self.assertEqual(row["status"], "unresolved")
            self.assertFalse(row["inter_operation_motion_present"] or row["same_mechanical_setup_verified"])
            self.check_location(row["outgoing_last_original_action"], originals[index][-1], neutral["operations"][index])
            self.check_location(row["incoming_first_original_action"], originals[index+1][0], neutral["operations"][index+1])
            self.assertEqual(row["outgoing_last_original_action"]["motion"], "retract")
            self.assertEqual(row["incoming_first_original_action"]["motion"], "approach")
            self.assertEqual(row["same_declared_context"], neutral["transitions"][index]["same_declared_context"])
            codes = {req["code"] for req in row["requirements"]}
            self.assertTrue({"ENG_JOB_TRANSITIONS_UNVERIFIED", "ENG_MECHANICAL_SETUP_UNVERIFIED",
                             "ENG_COORDINATE_ENCODING_UNVERIFIED", "ENG_MOTION_SEMANTICS_UNVERIFIED",
                             "ENG_FEED_AND_SPEED_UNVERIFIED"}.issubset(codes))
        global_codes = {row["code"]: row for row in result["requirements"]}
        self.assertEqual(global_codes["ENG_JOB_TRANSITIONS_UNVERIFIED"]["affected_count"], 2)
        self.assertEqual(global_codes["ENG_JOB_TRANSITIONS_UNVERIFIED"]["locations"],
                         [row["outgoing_last_original_action"] for row in result["transitions"]])
        for code, actual in samples.items():
            self.assertEqual(global_codes[code]["locations"], actual[:8])
            self.assertLessEqual(len(global_codes[code]["locations"]), 8)
        for code in ("ENG_ENVELOPE_UNVERIFIED", "ENG_BLOCK_LAYOUT_UNVERIFIED", "ENG_TARGET_COMPATIBILITY_UNVERIFIED"):
            self.assertIsNone(global_codes[code]["affected_count"])
            self.assertEqual(global_codes[code]["locations"], [])
        return result

    def test_actual_r12_three_lanes_both_orders_match_original_actions_and_never_promote(self):
        for base, reverse in (((16.75, -43.125), False), ((-512_923.625, 618_441.375), True)):
            with self.subTest(base=base, reverse=reverse):
                self.c = Commands()
                declaration, _, _ = self.fixture(base, reverse=reverse)
                oid, _ = self.planar(base)
                plan = self.commit_pair(declaration)
                args = self.request(oid, plan, pair_first=reverse)
                neutral = self.tool(_S14, args)
                before = self.state()
                actual = self.inspect_complete(args, neutral)
                self.assertEqual(before, self.state())
                for edge in actual["transitions"]:
                    codes = {req["code"] for req in edge["requirements"]}
                    self.assertTrue({"ENG_MULTI_TOOL_MAPPING_UNVERIFIED", "ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED",
                                     "ENG_STOCK_TRANSITION_UNVERIFIED"}.issubset(codes))
                separate = self.tool(_OLD, dict(operation_ids=[oid], **self.c.guard()))
                self.assertEqual(separate["scope"], preflight.SCOPE)
                self.assertFalse(separate["can_write_eng"])
                self.assertEqual(separate["operation_count"], 1)
                self.refuse(_OLD, dict(operation_ids=[oid, plan["id"]], **self.c.guard()), "UNKNOWN_OPERATION")
                old_report = self.c._ordered_offline_job(**args)
                op = preflight._ordered_planar(0, old_report.operations[0], neutral["operations"][0])
                with self.assertRaises(WorkbenchError) as caught:
                    preflight.build(self.c.document.id, self.c.document.revision, (op,))
                self.assertEqual(caught.exception.code, "INVALID_ENG_PREFLIGHT_SOURCE")
                with self.assertRaises(ToolError):
                    self.tool(_DIAG, args | {"review_hash": neutral["review_hash"], "output_path": "no-output.eng"})

    def test_equal_declarations_do_not_prove_mechanical_transitions_and_selection_is_explicit(self):
        c = self.c
        declaration, (trace, _, _, _), _ = self.fixture()
        recipe = declaration["operations"][0]["recipe"]
        stock, tool, frame = (recipe[k] for k in ("stock", "tool", "frame"))
        oid, _ = self.planar((0, 0), origin=frame["origin_drawing_xy_mm"], bounds=stock["bounds_work_mm"],
                             diameter=tool["diameter_mm"], overrides=dict(stock=stock, tool=tool, frame=frame))
        second, _ = self.planar((16., -43.125), tag="alternate-source")
        plan = self.commit_pair(declaration)
        args = self.request(oid, plan, pair_first=False)
        neutral = self.tool(_S14, args)
        request = args | {"review_hash": neutral["review_hash"]}
        result = self.tool(_DIAG, request)
        self.assert_blocked(result)
        t = result["transitions"][0]
        self.assertEqual(t["same_declared_context"], {"stock": True, "tool": True, "frame": True})
        self.assertTrue(t["cross_source"])
        self.assertFalse(t["same_mechanical_setup_verified"] or t["inter_operation_motion_present"])
        codes = {r["code"] for r in t["requirements"]}
        self.assertIn("ENG_MECHANICAL_SETUP_UNVERIFIED", codes)
        self.assertNotIn("ENG_MULTI_TOOL_MAPPING_UNVERIFIED", codes)
        self.assertNotIn("ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED", codes)
        self.assertNotIn("ENG_STOCK_TRANSITION_UNVERIFIED", codes)
        c.select_entities(trace)
        self.assertEqual(self.tool(_DIAG, request), result, "operating on explicit source IDs does not read live CAD selection")
        self.refuse(_DIAG, request | {"planar_operation_id": second}, "PREVIEW_MISMATCH")
        self.refuse(_DIAG, request | {"source_order": list(reversed(args["source_order"]))}, "PREVIEW_MISMATCH")
        with self.assertRaises(ToolError):
            self.tool(_DIAG, request | {"target_verified": True})
        with self.assertRaises(ToolError):
            self.tool(_DIAG, request | {"mechanical_evidence": {"fixture_checked": True}})

    def test_late_disabled_stale_action_or_frozen_digest_rejects_without_any_diagnostic(self):
        c = self.c
        declared, (_, _, keep, _), _ = self.fixture()
        oid, _ = self.planar((16.75, -43.125))
        plan = self.commit_pair(declared)
        args = self.request(oid, plan, pair_first=False)
        good = self.tool(_S14, args)
        query = args | {"review_hash": good["review_hash"]}
        with patch.object(preflight, "_evaluate", wraps=preflight._evaluate) as analyze:
            self.refuse(_DIAG, query | {"review_hash": "0"*64}, "PREVIEW_MISMATCH")
            analyze.assert_not_called()
        c.move_entities([keep], [.625, -.125], **c.guard())
        self.refuse(_DIAG, query, "STALE_DOCUMENT")
        self.refuse(_DIAG, query | c.guard(), "STALE_PROJECT_RECIPE_PLAN_SOURCE")
        c.undo(**c.guard())
        self.refuse(_DIAG, query | c.guard(), "PREVIEW_MISMATCH")
        late_args = self.request(oid, plan, pair_first=True)
        late_good = self.tool(_S14, late_args)
        c.cam_set_enabled(oid, False, **c.guard())
        with patch.object(preflight, "_evaluate", wraps=preflight._evaluate) as analyze:
            self.refuse(_DIAG, late_args | c.guard() | {"review_hash": late_good["review_hash"]}, "DISABLED_OPERATION")
            analyze.assert_not_called()
        c.undo(**c.guard())
        args = self.request(oid, plan, pair_first=False)
        good = self.tool(_S14, args)
        query = args | {"review_hash": good["review_hash"]}
        region = c._engraving_region_toolpath_snapshot

        def bad_tail(*params, **kwargs):
            path, meta = region(*params, **kwargs)
            steps = (*path.steps[:-1], replace(path.steps[-1], end=path.steps[-1].start))
            return replace(path, steps=steps), meta

        with (patch.object(c, "_engraving_region_toolpath_snapshot", side_effect=bad_tail),
              patch.object(preflight, "_evaluate", wraps=preflight._evaluate) as analyze):
            self.refuse(_DIAG, query, "INVALID_TOOLPATH")
            analyze.assert_not_called()
        original = c._ordered_offline_job

        def wrong_frozen_tail(*params, **kwargs):
            snapshot = original(*params, **kwargs)
            path = snapshot.operations[-1]
            steps = (*path.steps[:-1], replace(path.steps[-1], end=path.steps[-1].start))
            return replace(snapshot, operations=(*snapshot.operations[:-1], replace(path, steps=steps)))

        with patch.object(c, "_ordered_offline_job", side_effect=wrong_frozen_tail):
            failure = self.refuse(_DIAG, query, "INVALID_ENG_PREFLIGHT_SOURCE")
            self.assertIn("整组复核索引 2", failure["message"])
        with patch.object(preflight, "MAX_REPORT_BYTES", 80):
            self.refuse(_DIAG, query, "ENG_PREFLIGHT_LIMIT")
        self.assert_blocked(self.tool(_DIAG, query))
