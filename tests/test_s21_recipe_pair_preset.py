"""Preserve explicit recipe inputs across a real project reopen, not plans or authority."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, engraving_recipe, storage
from engraving.document import Document
from engraving.engraving_recipe_pair_panel import _request
import test_engraving_recipe_pair as legacy
import test_engraving_recipe_pair_desktop as desktop
import test_s18_r12_l_recipe_pair as r12
from test_s18_recipe_pair_handoff import declaration

_CAPTURE = "capture_engraving_recipe_pair_preset"
_REBIND = "rebind_engraving_recipe_pair_preset"
_PREPARE = "prepare_engraving_recipe_pair"
_PAIR = "preview_engraving_recipe_pair"


def signed(value):
    body = {key: item for key, item in value.items() if key != "preset_hash"}
    return json.dumps(body | {"preset_hash": cam.canonical_digest(body)}, ensure_ascii=False)


class S21RecipePairPresetTests(unittest.TestCase):
    setUp = r12.S18R12LRecipePairTests.setUp
    tool = r12.S18R12LRecipePairTests.tool
    imported = r12.S18R12LRecipePairTests.imported
    state = r12.S18R12LRecipePairTests.state
    fixture = legacy.EngravingRecipePairTests.fixture

    def capture(self, handoff):
        return self.tool(_CAPTURE, dict(handoff=handoff, **self.c.guard()))

    def requested(self, preset):
        return {"preset_json": preset["preset_json"], **self.c.guard()}

    def test_real_r12_project_reopen_rebinds_exact_ids_and_recipe_not_batch_or_actions(self):
        c = self.c
        geo = r12.synthetic_input(self.path, base=(-629_135.875, 417_236.125), mirror=True)
        original, _, tracing = self.imported(geo, reverse=True)
        declarations = declaration(deepcopy(original))
        declarations["operations"][1]["recipe"].update(feed_mm_min=194.5, spindle_rpm=7_123)
        prepared = self.tool(_PREPARE, declarations)["handoff"]
        first_path = self.tool(_PAIR, prepared | {"limit": 10})
        before = self.state()
        with (patch.object(c, "_engraving_recipe_pair_snapshot") as calculate,
              patch.object(storage, "save_project") as write, patch.object(storage, "read_project") as read):
            captured = self.capture(prepared)
            again = c.capture_engraving_recipe_pair_preset(prepared, **c.guard())
            self.assertEqual(captured, again)
            for spy in (calculate, write, read):
                spy.assert_not_called()
        self.assertEqual(self.state(), before)
        manifest = captured["preset"]
        self.assertEqual(json.loads(captured["preset_json"]), manifest)
        self.assertEqual(set(manifest), {"format", "schema_version", "assignments", "operations",
                                         "source_geometry", "preset_hash"})
        self.assertEqual(manifest["assignments"], original["assignments"])
        self.assertEqual(set(manifest["source_geometry"]), {row["entity_id"] for row in original["assignments"]})
        self.assertEqual(manifest["operations"], declaration(original)["operations"])
        for flag in ("toolpath_generated", "machine_ready", "writes_files", "supports_save", "supports_export"):
            self.assertIs(captured[flag], False)

        # Ordinary explicit project save/open is outside the new commands. No automatic writes.
        old_guard = c.guard()
        c.save_project_as(self.workspace / "project.cad.json", **old_guard)
        c.open_project(self.workspace / "project.cad.json", **old_guard)
        self.assertNotEqual(c.guard()["document_id"], old_guard["document_id"])
        before = self.state()
        with (patch.object(c, "_engraving_recipe_pair_snapshot") as calculate,
              patch.object(storage, "save_project") as write, patch.object(storage, "read_project") as read):
            rebound = self.tool(_REBIND, self.requested(captured))
            self.assertEqual(rebound, c.rebind_engraving_recipe_pair_preset(**self.requested(captured)))
            for spy in (calculate, write, read):
                spy.assert_not_called()
        self.assertEqual(self.state(), before)
        self.assertEqual(rebound["status"], "ready_for_preview")
        self.assertEqual(rebound["preset_hash"], manifest["preset_hash"])
        rebound_handoff = rebound["handoff"]
        self.assertEqual(_request(rebound["handoff_json"]), rebound_handoff)
        self.assertEqual(rebound_handoff["document_id"], c.guard()["document_id"])
        self.assertNotEqual(rebound_handoff["draft_hash"], original["draft_hash"])
        self.assertNotEqual(rebound_handoff["operations"][0]["region_hash"], original["operations"][0]["region_hash"])
        self.assertEqual(self.tool(_PAIR, prepared, error=True)["code"], "STALE_DOCUMENT")
        self.assertEqual(self.tool(_PAIR, rebound_handoff | {"batch_hash": first_path["batch_hash"]}, error=True)
                         ["code"], "PREVIEW_MISMATCH")
        rebuilt = self.tool(_PAIR, rebound_handoff | {"limit": 10})
        self.assertTrue(rebuilt["operations"][0]["concavity_scan_verified"])
        self.assertEqual(rebuilt["operations"][1]["machine_parameters"], {"feed_mm_min": None, "spindle_rpm": None})
        self.assertEqual(set(rebuilt["operations"][1]["entity_ids"]), set(tracing))
        self.assertEqual(self.state(), before)

    def test_geometry_mismatch_rejects_before_prepare_and_never_searches_similar_replacement(self):
        c = self.c
        original, _, _ = self.fixture(two=True, reverse=True)
        captured = self.capture(original)
        pocket = original["operations"][0]
        moved_id = pocket["island_ids"][0]
        old_request = self.requested(captured)
        c.move_entities([moved_id], [.125, 0], **c.guard())
        before = self.state()
        with patch.object(c, "prepare_engraving_recipe_pair") as prepare:
            self.assertEqual(self.tool(_REBIND, old_request, error=True)["code"], "STALE_DOCUMENT")
            prior = self.tool(_REBIND, self.requested(captured), error=True)
            self.assertEqual(prior["code"], "ENGRAVING_PAIR_PRESET_SOURCE_MISMATCH")
            self.assertIn(moved_id, prior["message"])
            prepare.assert_not_called()
        self.assertEqual(self.state(), before)

        c.undo(**c.guard())
        self.assertEqual(self.tool(_REBIND, self.requested(captured))["status"], "ready_for_preview")
        current = c.document.drawing
        geometry = next(entity for entity in current.entities if entity.id == moved_id)
        c.document.edit(replace(current, entities=tuple(
            replace(geometry, id="new-same-geometry") if entity.id == moved_id else entity for entity in current.entities)))
        before = self.state()
        with patch.object(c, "prepare_engraving_recipe_pair") as prepare:
            self.assertEqual(self.tool(_REBIND, self.requested(captured), error=True)["code"],
                             "ENGRAVING_PAIR_PRESET_SOURCE_MISMATCH")
            prepare.assert_not_called()
        self.assertEqual(self.state(), before)

    def test_same_geometry_still_revalidates_current_lock_and_same_revision_swaps(self):
        c = self.c
        geo = r12.synthetic_input(self.path, base=(63.2, 171.9))
        original, _, _ = self.imported(geo)
        saved = self.capture(original)
        c.update_layer("Keepout", locked=True, **c.guard())
        before = self.state()
        result = self.tool(_REBIND, self.requested(saved))
        self.assertEqual(result["status"], "blocked")
        self.assertIsNone(result["handoff"])
        self.assertIsNone(result["handoff_json"])
        self.assertTrue(result["operations"][1]["issues"])
        self.assertEqual(self.state(), before)
        c.update_layer("Keepout", locked=False, **c.guard())
        self.assertEqual(self.tool(_REBIND, self.requested(saved))["status"], "ready_for_preview")

        source = c.document
        replacement = Document(source.drawing)
        replacement.id, replacement.revision = source.id, source.revision
        real = c.prepare_engraving_recipe_pair

        def swapped(*args):
            result = real(*args)
            c.document = replacement
            return result

        with patch.object(c, "prepare_engraving_recipe_pair", side_effect=swapped):
            self.assertEqual(self.tool(_REBIND, self.requested(saved), error=True)["code"], "STALE_DOCUMENT")

    def test_strict_manifest_and_capture_reject_forged_or_extra_fields(self):
        c = self.c
        original, _, _ = self.fixture()
        saved = self.capture(original)
        req = self.requested(saved)
        copy = deepcopy(saved["preset"])
        copy["operations"][0]["recipe"]["depth_mm"] += .01  # stale checksum
        modified = deepcopy(saved["preset"])
        modified["operations"][0]["recipe"]["feed_mm_min"] = 100  # freshly computed checksum is not a grant
        drop = deepcopy(saved["preset"])
        drop["source_geometry"].pop(next(iter(drop["source_geometry"])))
        metadata = saved["preset"] | {"schema_version": True}
        wrong_sources = json.dumps(saved["preset"] | {"source_geometry": {"id": "not-a-hash"}})
        before = self.state()
        for text, code in (
            (json.dumps(original), "INVALID_ENGRAVING_PAIR_PRESET"),
            (json.dumps(copy), "INVALID_ENGRAVING_PAIR_PRESET"),
            (signed(modified), "INVALID_ENGRAVING_PAIR_PRESET"),
            (signed(metadata), "INVALID_ENGRAVING_PAIR_PRESET"),
            (signed(drop), "ENGRAVING_PAIR_PRESET_SOURCE_MISMATCH"),
            (signed(saved["preset"] | {"output_path": "unauthorized.txt"}), "INVALID_ENGRAVING_PAIR_PRESET"),
            (wrong_sources, "INVALID_ENGRAVING_PAIR_PRESET"),
            (req["preset_json"].replace('"schema_version":1', '"schema_version":1,"schema_version":1'),
             "INVALID_ENGRAVING_PAIR_PRESET"),
            (req["preset_json"].replace('"schema_version":1', '"schema_version":1e-9999'), "INVALID_ENGRAVING_PAIR_PRESET"),
            (req["preset_json"].replace('"schema_version":1', '"schema_version":Infinity'), "INVALID_ENGRAVING_PAIR_PRESET"),
            ('{"format":"\\udfff"}', "INVALID_ENGRAVING_PAIR_PRESET"),
        ):
            with self.subTest(text=text[:60]):
                self.assertEqual(self.tool(_REBIND, req | {"preset_json": text}, error=True)["code"], code)
        with self.assertRaises(ToolError):
            self.tool(_REBIND, req | {"output_path": "unauthorized.txt"})
        with self.assertRaises(ToolError):
            self.tool(_CAPTURE, {"handoff": original | {"batch_hash": "f"*64}, **c.guard()})
        with patch.object(engraving_recipe, "MAX_PAIR_HANDOFF_BYTES", 8):
            self.assertEqual(self.tool(_REBIND, req, error=True)["code"], "INVALID_ENGRAVING_PAIR_PRESET")
        tamper = deepcopy(original)
        tamper["operations"][0]["recipe_hash"] = "1"*64
        self.assertEqual(self.tool(_CAPTURE, {"handoff": tamper, **c.guard()}, error=True)["code"],
                         "STALE_ENGRAVING_PAIR_PRESET")
        self.assertEqual(self.state(), before)


class S21RecipePairPresetDesktopTests(unittest.TestCase):
    setUp = desktop.EngravingRecipePairDesktopTests.setUp
    close_window = desktop.EngravingRecipePairDesktopTests.close_window
    open = desktop.EngravingRecipePairDesktopTests.open
    state = desktop.EngravingRecipePairDesktopTests.state
    read_mcp = desktop.EngravingRecipePairDesktopTests.read_mcp
    read_rows = desktop.EngravingRecipePairDesktopTests.read_rows
    fixture = desktop.EngravingRecipePairDesktopTests.fixture

    def test_real_menu_accepts_rebound_json_but_still_requires_separate_calculate(self):
        c = self.c
        original = self.fixture(base=(-531_700, 551_400), reverse=True, two=True)
        given = self.read_mcp({"handoff": original, **c.guard()}, tool=_CAPTURE)
        c.save_project_as(self.workspace / "source.cad.json", **c.guard())
        c.open_project(self.workspace / "source.cad.json", **c.guard())
        rebound = self.read_mcp({"preset_json": given["preset_json"], **c.guard()}, tool=_REBIND)
        self.open()
        before = self.state()
        with patch.object(c, "_engraving_recipe_pair_snapshot",
                          wraps=c._engraving_recipe_pair_snapshot) as calculate:
            self.w_Input.setPlainText(given["preset_json"])
            self.w_Inspect.click()
            self.assertFalse(self.w_Calculate.isEnabled())  # preset is not a current handoff
            self.w_Input.setPlainText(rebound["handoff_json"])
            self.w_Inspect.click()
            self.assertTrue(self.w_Calculate.isEnabled())
            calculate.assert_not_called()
            self.w_Calculate.click()
            calculate.assert_called_once_with(**rebound["handoff"])
        self.assertEqual(self.read_rows(), self.read_mcp(rebound["handoff"], limit=desktop.PAGE_SIZE)["page"]["steps"])
        self.assertEqual(self.state(), before)
