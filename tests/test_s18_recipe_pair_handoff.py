"""Read-only pairing handoff is copyable, exact and never runs CAM."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, engraving_recipe
from engraving.document import Document, WorkbenchError
from engraving.engraving_recipe_pair_panel import MAX_INPUT_BYTES, _request
import test_engraving_recipe_pair as legacy
import test_engraving_recipe_pair_desktop as desktop
import test_s18_r12_l_recipe_pair as r12

_TOOL = "prepare_engraving_recipe_pair"
_FIELDS = {"assignments", "draft_hash", "operations", "document_id", "expected_revision"}


def declaration(legacy_request):
    return {k: v for k, v in legacy_request.items() if k not in {"draft_hash", "operations"}} | {
        "operations": [{k: v for k, v in row.items() if k not in {"region_hash", "recipe_hash"}}
                       for row in legacy_request["operations"]],
    }


class S18PairHandoffTests(unittest.TestCase):
    setUp = r12.S18R12LRecipePairTests.setUp
    imported = r12.S18R12LRecipePairTests.imported
    tool = r12.S18R12LRecipePairTests.tool
    state = r12.S18R12LRecipePairTests.state
    fixture = legacy.EngravingRecipePairTests.fixture

    def test_live_mcp_r12_result_is_exact_legacy_handoff_without_calculating(self):
        geo = r12.synthetic_input(self.path, base=(-597_420.125, 673_221.5), mirror=True)
        expected, region, _ = self.imported(geo, reverse=True)
        self.assertEqual(region["s18_candidate_mode"], r12._L_MODE)
        raw = declaration(expected)
        before = self.state()
        c = self.c
        with (patch.object(c, "preview_engraving_intent", wraps=c.preview_engraving_intent) as intent,
              patch.object(c, "inspect_engraving_region", wraps=c.inspect_engraving_region) as topology,
              patch.object(c, "inspect_engraving_region_recipe", wraps=c.inspect_engraving_region_recipe) as milling,
              patch.object(c, "inspect_engraving_recipe", wraps=c.inspect_engraving_recipe) as tracing,
              patch.object(c, "_engraving_recipe_pair_snapshot") as pair,
              patch.object(c, "_engraving_region_toolpath_snapshot") as region_path,
              patch.object(c, "_engraving_recipe_toolpath_snapshot") as line_path,
              patch.object(cam, "preview") as cam_path):
            result = self.tool(_TOOL, raw)
            for spy in (intent, topology, milling, tracing):
                spy.assert_called_once()
            for spy in (pair, region_path, line_path, cam_path):
                spy.assert_not_called()
        self.assertEqual(result, c.prepare_engraving_recipe_pair(**raw))
        self.assertEqual(result["status"], "ready_for_preview")
        self.assertTrue(all(row["status"] == "ready_for_preview" and not row["missing_fields"] and not row["issues"]
                            for row in result["operations"]))
        for flag in ("writes_files", "machine_ready", "toolpath_generated", "supports_save", "supports_export"):
            self.assertIs(result[flag], False)
        self.assertEqual(result["handoff"].keys(), _FIELDS)
        self.assertEqual(json.loads(result["handoff_json"]), result["handoff"])
        self.assertEqual(_request(result["handoff_json"]), expected)
        self.assertEqual(len(result["handoff_json"].encode("utf-8")) <= MAX_INPUT_BYTES, True)
        self.assertNotIn("batch_hash", result["handoff"])
        self.assertNotIn("region_hash", raw["operations"][0])
        self.assertNotIn("recipe_hash", raw["operations"][1])
        accepted = self.tool("preview_engraving_recipe_pair", result["handoff"] | {"limit": 8})
        self.assertTrue(accepted["operations"][0]["concavity_scan_verified"])
        self.assertFalse(accepted["operations"][0]["coverage_verified"])
        self.assertEqual(accepted, c.preview_engraving_recipe_pair(**expected, limit=8))
        self.assertEqual(self.state(), before)

    def test_missing_or_blocked_per_declared_operation_never_exposes_partial_handoff(self):
        before_request, _, _ = self.fixture()
        raw = declaration(before_request)
        before = self.state()
        c = self.c
        missing = deepcopy(raw)
        line, pocket = missing["operations"]
        for field in ("mode", "entity_ids", "depth_mm"):
            del line["recipe"][field]
        del pocket["recipe"]["frame"]["origin_drawing_xy_mm"]
        del pocket["recipe"]["stepover_mm"]
        with patch.object(c, "_engraving_recipe_pair_snapshot") as preview:
            result = self.tool(_TOOL, missing)
            preview.assert_not_called()
        self.assertEqual(result["status"], "incomplete")
        self.assertIsNone(result["handoff"])
        self.assertIsNone(result["handoff_json"])
        self.assertEqual([row["status"] for row in result["operations"]], ["incomplete", "incomplete"])
        self.assertEqual(set(result["operations"][0]["missing_fields"]), {"entity_ids", "mode", "depth_mm"})
        self.assertEqual(set(result["operations"][1]["missing_fields"]), {"stepover_mm", "frame.origin_drawing_xy_mm"})
        for row in result["operations"]:
            self.assertFalse(row["issues"])
            self.assertNotIn("recipe_hash", row)
            self.assertNotIn("region_hash", row)
        # Cannot use an L recipe with a verified rectangle, even if it is otherwise complete.
        mismatch = deepcopy(raw)
        second = mismatch["operations"][1]
        second["kind"] = r12._L_MODE
        second["recipe"]["mode"] = r12._L_MODE
        denied = c.prepare_engraving_recipe_pair(**mismatch)
        self.assertEqual(denied["status"], "blocked")
        self.assertEqual(denied["operations"][0]["status"], "ready_for_preview")
        self.assertEqual(denied["operations"][1]["issues"][0]["code"], "ENGRAVING_REGION_MODE_MISMATCH")
        self.assertIsNone(denied["handoff"])
        self.assertIsNone(denied["handoff_json"])
        wrong_roles = deepcopy(raw)
        first = wrong_roles["operations"][0]
        first["recipe"]["entity_ids"] = [wrong_roles["operations"][1]["island_id"]]
        refused = self.tool(_TOOL, wrong_roles)
        self.assertEqual(refused["operations"][0]["issues"][0]["code"], "ENGRAVING_RECIPE_TARGET")
        self.assertIsNone(refused["handoff"])
        self.assertEqual(self.state(), before)

    def test_old_dual_contract_bounds_strict_schema_and_live_document_identity(self):
        expected, _, _ = self.fixture(two=True, reverse=True)
        raw = declaration(expected)
        c = self.c
        before = self.state()
        original = self.tool(_TOOL, raw)
        self.assertEqual(original["handoff"], expected)
        flipped = raw | {"operations": raw["operations"][::-1]}
        reverse = self.tool(_TOOL, flipped)
        self.assertEqual(reverse["handoff"]["operations"], list(reversed(expected["operations"])))
        for unknown in ({"batch_hash": "1"*64}, {"output_path": "unrequested.txt"}, {"draft_hash": expected["draft_hash"]}):
            with self.assertRaises(ToolError):
                self.tool(_TOOL, raw | unknown)
        for wrong in (expected["operations"], [raw["operations"][0] | {"island_id": "wrong"}, raw["operations"][1]]):
            with self.assertRaises(ToolError):
                self.tool(_TOOL, raw | {"operations": wrong})
            with self.assertRaises(WorkbenchError) as error:
                c.prepare_engraving_recipe_pair(**raw | {"operations": wrong})
            self.assertEqual(error.exception.code, "INVALID_ARGUMENT")

        smaller = len(original["handoff_json"].encode("utf-8"))-1
        self.assertLess(len(json.dumps(raw).encode("utf-8")), smaller)
        with patch.object(engraving_recipe, "MAX_PAIR_HANDOFF_BYTES", smaller):
            result = self.tool(_TOOL, raw, error=True)
            self.assertEqual(result["code"], "ENGRAVING_PAIR_HANDOFF_LIMIT")
        with patch.object(engraving_recipe, "MAX_PAIR_HANDOFF_BYTES", 8):
            result = self.tool(_TOOL, raw, error=True)
            self.assertEqual(result["code"], "ENGRAVING_PAIR_HANDOFF_LIMIT")

        real = c.inspect_engraving_recipe
        source = c.document
        replacement = Document(source.drawing)
        replacement.id, replacement.revision = source.id, source.revision

        def swapped(**kwargs):
            obtained = real(**kwargs)
            c.document = replacement
            return obtained

        try:
            with patch.object(c, "inspect_engraving_recipe", side_effect=swapped):
                self.assertEqual(self.tool(_TOOL, raw, error=True)["code"], "STALE_DOCUMENT")
        finally:
            c.document = source
        self.assertEqual(self.state(), before)
        c.move_entities([expected["operations"][0]["island_ids"][0]], (0, .125), **c.guard())
        self.assertEqual(self.tool(_TOOL, raw, error=True)["code"], "STALE_DOCUMENT")
        with self.assertRaises(WorkbenchError):
            c.preview_engraving_recipe_pair(**original["handoff"])


class S18PairHandoffDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    open = desktop.EngravingRecipePairDesktopTests.open
    state = desktop.EngravingRecipePairDesktopTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp
    read_rows = desktop.EngravingRecipePairDesktopTests.read_rows
    fixture = desktop.EngravingRecipePairDesktopTests.fixture

    def test_user_can_paste_exact_json_into_actual_pair_menu_and_compute_separately(self):
        old = self.fixture(two=True)
        raw = declaration(old)
        result = self.read_mcp(raw, tool=_TOOL)
        self.assertEqual(result["handoff"], old)
        before = self.state()
        self.open()
        with patch.object(self.c, "_engraving_recipe_pair_snapshot",
                          wraps=self.c._engraving_recipe_pair_snapshot) as execute:
            self.w_Input.setPlainText(result["handoff_json"])
            self.w_Inspect.click()
            self.assertIn("尚未计算刀路", self.w_Status.text())
            execute.assert_not_called()
            self.w_Calculate.click()
            execute.assert_called_once_with(**old)
        page = self.read_mcp(old, limit=desktop.PAGE_SIZE)
        self.assertEqual(self.read_rows(), page["page"]["steps"])
        self.assertEqual(self.state(), before)
