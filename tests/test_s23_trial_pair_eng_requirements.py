"""Read-only requirement evidence for a currently verified temporary recipe pair."""

import asyncio
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, eng_write_preflight
from engraving.document import Document, WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_engraving_recipe_pair as pairs


_TOOL = "inspect_engraving_recipe_pair_eng_requirements"
_COMMON = {
    "ENG_ENVELOPE_UNVERIFIED", "ENG_TOOL_TABLE_UNVERIFIED", "ENG_BLOCK_LAYOUT_UNVERIFIED",
    "ENG_COORDINATE_ENCODING_UNVERIFIED", "ENG_MOTION_SEMANTICS_UNVERIFIED",
    "ENG_FEED_AND_SPEED_UNVERIFIED", "ENG_TARGET_COMPATIBILITY_UNVERIFIED",
}


class S23TrialPairEngRequirementsTests(unittest.TestCase):
    setUp = pairs.EngravingRecipePairTests.setUp
    fixture = pairs.EngravingRecipePairTests.fixture
    state = pairs.EngravingRecipePairTests.state

    def registered(self, args):
        def invoke(workspace, name, params):
            wire = json.dumps({"tool": name, "arguments": params}).encode()
            return LocalCommandServer._execute(SimpleNamespace(workspace=workspace, commands=self.c), wire)

        async def call():
            with patch("engraving.mcp_bridge.request_tool", side_effect=invoke) as dispatched:
                answer = await make_server(self.workspace).call_tool(_TOOL, args)
                dispatched.assert_called_once()
                return answer.structured_content

        return asyncio.run(call())

    def refuse(self, code, args):
        before = self.state()
        with self.assertRaises(WorkbenchError) as ex:
            self.c.inspect_engraving_recipe_pair_eng_requirements(**args)
        self.assertEqual(ex.exception.code, code)
        self.assertEqual(self.state(), before)
        return ex.exception

    def report_args(self, args):
        source = self.c.preview_engraving_recipe_pair(**args, limit=1)
        return args | {"batch_hash": source["batch_hash"]}, source

    def underlying_steps(self, args, index):
        rows = []
        offset = 0
        while offset is not None:
            result = self.c.preview_engraving_recipe_pair(**args, operation_index=index, offset=offset, limit=100)["page"]
            rows.extend(result["steps"])
            offset = result["next_offset"]
        return rows

    def test_current_single_or_double_rectangle_paths_preserve_individual_source_and_requirement_counts(self):
        for origin, reverse, two in (((0, 0), False, False), ((684125.625, -475554.375), True, True)):
            with self.subTest(origin=origin, reverse=reverse, two=two):
                declaration, *_ = self.fixture(origin, reverse, two=two)
                args, source = self.report_args(declaration)
                before = self.state()
                with (patch.object(self.c, "_engraving_recipe_pair_snapshot",
                                   wraps=self.c._engraving_recipe_pair_snapshot) as snapshot,
                      patch.object(self.c, "_eng_write_preflight", side_effect=AssertionError("not saved preflight")),
                      patch.object(self.c, "inspect_eng_reference", side_effect=AssertionError("not reference ENG")),
                      patch("builtins.open", side_effect=AssertionError("must not read or write a file"))):
                    diagnostic = self.c.inspect_engraving_recipe_pair_eng_requirements(**args)
                    snapshot.assert_called_once()
                self.assertEqual(self.registered(args), {"ok": True, "result": diagnostic})
                self.assertEqual(diagnostic["scope"], "offline_engraving_recipe_pair_eng_requirements")
                self.assertEqual(diagnostic["batch_hash"], source["batch_hash"])
                self.assertEqual(diagnostic["diagnostic_hash"], cam.canonical_digest(
                    {k: v for k, v in diagnostic.items() if k != "diagnostic_hash"}))
                self.assertEqual(diagnostic["status"], "blocked")
                self.assertFalse(any(diagnostic[k] for k in ("can_write_eng", "writes_files", "machine_ready",
                                                             "physical_verified", "inter_operation_motions_generated")))
                self.assertEqual(diagnostic["action_count"], source["step_count"])
                requirements = {r["code"]: r for r in diagnostic["requirements"]}
                self.assertTrue(_COMMON | {"ENG_SIGNED_XY_ARCS_UNVERIFIED", "ENG_VIRTUAL_CONNECTIONS_UNVERIFIED",
                                          "ENG_MULTI_TOOL_MAPPING_UNVERIFIED", "ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED",
                                          "ENG_JOB_TRANSITIONS_UNVERIFIED"} <= requirements.keys())
                self.assertFalse({"ENG_DRILL_SEMANTICS_UNVERIFIED", "ENG_EXPLICIT_EVENTS_UNVERIFIED",
                                  "ENG_VARIABLE_Z_CUT_UNVERIFIED", "ENG_STOCK_BOTTOM_REVIEW_REQUIRED"} & requirements.keys())
                self.assertTrue(all(r["affected_count"] is None and not r["locations"]
                                    for r in diagnostic["requirements"] if r["code"] in _COMMON))
                self.assertEqual(requirements["ENG_JOB_TRANSITIONS_UNVERIFIED"]["affected_count"], 2)
                self.assertEqual(requirements["ENG_MULTI_TOOL_MAPPING_UNVERIFIED"]["affected_count"], 2)
                self.assertEqual(requirements["ENG_MULTIPLE_WORK_FRAMES_UNVERIFIED"]["affected_count"], 2)
                totaled = Counter()
                for index, (row, original) in enumerate(zip(diagnostic["operations"], source["operations"], strict=True)):
                    self.assertEqual(row["operation_index"], index)
                    self.assertEqual((row["operation_id"], row["kind"]), (original["operation_id"], original["kind"]))
                    self.assertEqual((row["source_scope"], row["source_hash"]), (original["scope"], original["model_hash"]))
                    self.assertEqual((row["frame"], row["tool"], row["stock"]), (original["frame"], original["tool"], original["stock"]))
                    self.assertEqual(row["recipe_hash"], original["recipe_hash"])
                    self.assertEqual(row["region_hash"], original.get("region_hash"))
                    self.assertTrue(row["design_preview_available"])
                    self.assertFalse(row["eligible_eng_source"])
                    self.assertEqual(row["source_blocker"]["code"], "ENG_TEMPORARY_PREVIEW_NOT_ELIGIBLE")
                    self.assertEqual(set(row["common_unverified_codes"]), _COMMON)
                    self.assertEqual(row["source"]["kind"], "offline_recipe_preview")
                    self.assertEqual(row["observational_machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
                    self.assertNotIn("steps", row)
                    steps = self.underlying_steps(args, index)
                    self.assertEqual(row["action_counts"], Counter(step["motion"] for step in steps))
                    self.assertEqual(row["source_action_hash"], sha256("".join(
                        json.dumps(step, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n"
                        for step in steps).encode()).hexdigest())
                    expected = {"ENG_SIGNED_XY_ARCS_UNVERIFIED": [m for m in steps if m["type"] == "arc"],
                                "ENG_VIRTUAL_CONNECTIONS_UNVERIFIED": [m for m in steps if m["motion"] == "connect"]}
                    local = {r["code"]: r for r in row["action_requirements"]}
                    self.assertEqual(set(local), {code for code, matches in expected.items() if matches})
                    for code, requirement in local.items():
                        matches = expected[code]
                        totaled[code] += len(matches)
                        self.assertEqual(requirement["affected_count"], len(matches))
                        self.assertEqual(len(requirement["locations"]), min(8, len(matches)))
                        for spot, motion in zip(requirement["locations"], matches):
                            self.assertEqual((spot["operation_index"], spot["action_index"]), (index, motion["index"]))
                            self.assertEqual((spot["start_mm"], spot["end_mm"]), (motion["start_mm"], motion["end_mm"]))
                            self.assertEqual(spot["path_ref"], motion["path_ref"])
                for code, count in totaled.items():
                    self.assertEqual(requirements[code]["affected_count"], count)
                self.assertNotIn("steps", diagnostic)
                self.assertNotIn("preflight_hash", diagnostic)
                self.assertEqual(self.state(), before)
                with self.assertRaises(WorkbenchError) as ex:
                    self.c.inspect_eng_write_preflight([r["operation_id"] for r in diagnostic["operations"]], **self.c.guard())
                self.assertEqual(ex.exception.code, "UNKNOWN_OPERATION")

    def test_explicit_pair_digest_changes_and_no_override_or_output_parameters(self):
        declaration, *_ = self.fixture(two=True)
        args, source = self.report_args(declaration)
        with patch("engraving.eng_write_preflight.describe_trial_pair") as inspect:
            self.refuse("INVALID_ARGUMENT", args | {"batch_hash": None})
            self.refuse("PREVIEW_MISMATCH", args | {"batch_hash": "a"*64})
            self.refuse("PREVIEW_MISMATCH", args | {"operations": args["operations"][::-1]})
            inspect.assert_not_called()
        for unknown in ({"output_path": "not-written.eng"}, {"assume_controller_verified": True}, {"offset": 0}):
            with self.assertRaises(ToolError):
                self.registered(args | unknown)
        observations = deepcopy(declaration)
        pocket = observations["operations"][1]
        pocket["recipe"]["feed_mm_min"] = 445.75
        common = {k: v for k, v in observations.items() if k != "operations"}
        pocket["recipe_hash"] = self.c.inspect_engraving_region_recipe(**common, recipe=pocket["recipe"],
            pocket_id=pocket["pocket_id"], island_ids=pocket["island_ids"], region_hash=pocket["region_hash"])["recipe_hash"]
        self.refuse("PREVIEW_MISMATCH", observations | {"batch_hash": args["batch_hash"]})
        observed, _ = self.report_args(observations)
        updated = self.c.inspect_engraving_recipe_pair_eng_requirements(**observed)
        self.assertEqual(updated["operations"][1]["observational_machine_parameters"]["feed_mm_min"], 445.75)
        self.assertIn("ENG_FEED_AND_SPEED_UNVERIFIED", updated["operations"][1]["common_unverified_codes"])
        self.assertFalse(updated["can_write_eng"])
        self.c.move_entities([source["operations"][1]["island_ids"][0]], [0, .125], **self.c.guard())
        self.refuse("STALE_DOCUMENT", args)

    def test_late_typed_fault_limits_and_different_document_never_return_partial_report(self):
        declaration, *_ = self.fixture(two=True)
        args, source = self.report_args(declaration)
        paths, summary = self.c._engraving_recipe_pair_snapshot(**declaration)
        last = paths[1].steps[-1]
        corrupted = replace(paths[1], steps=(*paths[1].steps[:-1], replace(last, end=(*last.end[:2], -.125))))
        with patch.object(self.c, "_engraving_recipe_pair_snapshot", return_value=((paths[0], corrupted), summary)):
            error = self.refuse("INVALID_ENG_PREFLIGHT_SOURCE", args)
            reply = self.registered(args)
            self.assertNotIn("result", reply)
        self.assertEqual(error.location.operation_index, 1)
        self.assertEqual(error.location.action_index, len(paths[1].steps)-1)
        self.assertIn("配方复核索引 1", str(error))
        temporary = eng_write_preflight._trial_planar(0, paths[0], summary["operations"][0])
        with self.assertRaises(WorkbenchError) as ex:
            eng_write_preflight.build(source["document_id"], source["revision"], (temporary,))
        self.assertEqual(ex.exception.code, "INVALID_ENG_PREFLIGHT_SOURCE")
        for bound in ("MAX_ACTIONS", "MAX_SOURCE_BYTES", "MAX_REPORT_BYTES"):
            with self.subTest(bound=bound), patch.object(eng_write_preflight, bound, 1):
                self.refuse("ENG_PREFLIGHT_LIMIT", args)

        original = self.c.document
        replacement = Document(original.drawing)
        replacement.id, replacement.revision = original.id, original.revision
        review = eng_write_preflight.describe_trial_pair

        def late(*pos, **kw):
            result = review(*pos, **kw)
            self.c.document = replacement
            return result

        with patch.object(eng_write_preflight, "describe_trial_pair", side_effect=late), self.assertRaises(WorkbenchError) as ex:
            self.c.inspect_engraving_recipe_pair_eng_requirements(**args)
        self.assertEqual(ex.exception.code, "STALE_DOCUMENT")
        self.c.document = original
