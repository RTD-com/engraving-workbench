"""One explicit inactive recipe pair in native project history, not in CAM history."""
from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, storage
from engraving.document import Document, WorkbenchError
import test_s18_r12_l_perimeter_two_pair as native
import test_s18_r12_l_recipe_pair as registered
from test_s20_relief_process import grid_at, specification
from test_s21_cam_state import attached
import test_s21_saved_relief as stored_relief

_INSPECT = "inspect_project_recipe_pair_draft"
_STORE = "store_project_recipe_pair_draft"
_REMOVE = "remove_project_recipe_pair_draft"
_REBIND = "rebind_project_recipe_pair_draft"
_CAPTURE = "capture_engraving_recipe_pair_preset"
_PREPARE = "prepare_engraving_recipe_pair"
_PAIR = "preview_engraving_recipe_pair"


class S21ProjectRecipePairDraftTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    state = registered.S18R12LRecipePairTests.state
    imported = native.S18R12LPerimeterTwoPairTests.imported

    def checked(self, declaration, name="浮雕旁的两道试算"):
        handoff = self.tool(_PREPARE, declaration | self.c.guard())["handoff"]
        preset = self.tool(_CAPTURE, dict(handoff=handoff, **self.c.guard()))["preset"]
        return {"name": name, "handoff": handoff, "preset_hash": preset["preset_hash"], **self.c.guard()}, preset

    def current(self):
        reply = self.tool(_INSPECT, self.c.guard())
        self.assertEqual(reply, self.c.inspect_project_recipe_pair_draft(**self.c.guard()))
        return reply

    def for_draft(self, entry):
        return dict(draft_id=entry["id"], record_hash=entry["record_hash"], **self.c.guard())

    @staticmethod
    def cas(entry):
        return dict(expected_draft_id=entry["id"], expected_record_hash=entry["record_hash"])

    def refuse(self, name, args, code):
        previous = self.state()
        error = self.tool(name, args, error=True)
        self.assertEqual(error["code"], code)
        self.assertEqual(self.state(), previous)
        return error

    def test_explicit_store_save_as_reopen_rebind_and_remove_roundtrip_no_implicit_work(self):
        c = self.c
        decl, ids, _ = self.imported((527_161.625, -403_591.25), mirror=True)
        decl["operations"][1]["recipe"].update(feed_mm_min=173.5, spindle_rpm=6_237.)
        original = self.workspace / "unchanged.cad.json"
        c.save_project_as(original, **c.guard())
        old_bytes = original.read_bytes()
        self.assertEqual(json.loads(old_bytes)["schema_version"], 4)
        c.select_entities([ids["Keep"]])
        before = self.state()
        self.assertEqual(self.current()["status"], "empty")
        with (patch.object(storage, "save_project") as write, patch.object(storage, "read_project") as read,
              patch.object(c, "_engraving_recipe_pair_snapshot") as calculate):
            request, preset = self.checked(decl)
            current = self.tool(_STORE, request)
            entry = current["draft"]
            self.assertEqual(current["status"], "ready_to_rebind")
            self.assertEqual(entry["preset"], preset)
            self.assertEqual(entry["name"], request["name"])
            self.assertEqual(c.document.revision, request["expected_revision"]+1)
            self.assertEqual(c.document.selection, before[2])
            self.assertTrue(c.document.dirty)
            self.assertTrue(current["changed"])
            for flag in ("writes_files", "machine_ready", "toolpath_generated", "active_cam_operation", "supports_export"):
                self.assertIs(current[flag], False)
            self.assertEqual(self.current()["draft"], entry)
            self.assertEqual(self.tool("cam_list", dict(document_id=c.document.id))["operations"], [])
            self.refuse("inspect_eng_write_preflight", dict(operation_ids=[entry["id"]], **c.guard()), "UNKNOWN_OPERATION")
            rebound = self.tool(_REBIND, self.for_draft(entry))
            self.assertTrue(rebound["requires_manual_review"])
            self.assertEqual(rebound["status"], "ready_for_preview")
            self.assertEqual(rebound["handoff"]["expected_revision"], c.document.revision)
            self.assertNotEqual(rebound["handoff"]["draft_hash"], request["handoff"]["draft_hash"])
            self.assertEqual(write.call_count + read.call_count + calculate.call_count, 0)
        self.assertEqual(original.read_bytes(), old_bytes)
        self.assertNotIn("feed_mm_min", json.dumps(entry))
        self.assertNotIn("spindle_rpm", json.dumps(entry))
        self.assertNotIn("region_hash", json.dumps(entry))
        self.assertEqual(current["draft"]["record_hash"], cam.canonical_digest({k: v for k, v in entry.items() if k != "record_hash"}))
        self.assertEqual(len(tuple(self.workspace.glob("*.cad.json"))), 1)

        old_guard = self.for_draft(entry)
        path = self.workspace / "reviewed.cad.json"
        self.tool("save_project_as", {"path": path.name, **c.guard()})
        disk = json.loads(path.read_text("utf-8"))
        self.assertEqual(disk["schema_version"], 11)
        self.assertEqual(disk["recipe_pair_draft"], entry)
        self.assertEqual(disk["cam_operations"], [])
        self.tool("open_project", {"path": path.name, **c.guard()})
        self.assertNotEqual(c.document.id, old_guard["document_id"])
        self.assertEqual(self.current()["draft"], entry)
        self.refuse(_REBIND, old_guard, "STALE_DOCUMENT")
        current = self.tool(_REBIND, self.for_draft(entry))
        self.assertNotIn("batch_hash", current)
        self.assertEqual(current["handoff"]["document_id"], c.document.id)
        self.assertEqual(self.tool(_PAIR, current["handoff"] | {"limit": 1})["operations"][0]["two_sided_island_scan_verified_ids"],
                         [ids["Retain"], ids["Keep"]])
        self.assertFalse(c.document.dirty)

        before_remove = path.read_bytes()
        self.assertEqual(self.tool(_REMOVE, self.for_draft(entry))["status"], "empty")
        self.assertEqual(path.read_bytes(), before_remove, "remove never flushes the project")
        self.tool("undo", c.guard())
        self.assertEqual(self.current()["draft"], entry)
        self.tool("redo", c.guard())
        self.assertEqual(self.current()["status"], "empty")
        self.tool("save_project_as", {"path": "without-draft.cad.json", **c.guard()})
        legacy = json.loads((self.workspace / "without-draft.cad.json").read_text("utf-8"))
        self.assertEqual(legacy["schema_version"], 4)
        self.assertNotIn("recipe_pair_draft", legacy)
        self.assertEqual(path.read_bytes(), before_remove)

    def test_verified_capture_and_explicit_cas_no_silent_overwrite_or_replay(self):
        declaration, _, _ = self.imported()
        c = self.c
        request, _ = self.checked(declaration, "第一次")
        self.refuse(_STORE, request | {"preset_hash": "a"*64}, "STALE_ENGRAVING_PAIR_PRESET")
        self.refuse(_STORE, request | {"name": "C:/elsewhere"}, "INVALID_ARGUMENT")
        with self.assertRaises(ToolError):
            self.tool(_STORE, request | {"output_path": "unasked.txt"})
        old = self.tool(_STORE, request)["draft"]
        replacement = deepcopy(declaration)
        replacement["operations"][1]["recipe"]["stepover_mm"] = 2.125
        args, _ = self.checked(replacement, "第二次")
        self.refuse(_STORE, args, "PROJECT_RECIPE_DRAFT_EXISTS")
        self.refuse(_STORE, args | {"expected_draft_id": old["id"]}, "INVALID_ARGUMENT")
        self.refuse(_STORE, args | self.cas(old) | {"expected_record_hash": "e"*64}, "STALE_PROJECT_RECIPE_DRAFT")
        after = self.tool(_STORE, args | self.cas(old))
        current = after["draft"]
        self.assertEqual(current["id"], old["id"])
        self.assertNotEqual(current["record_hash"], old["record_hash"])
        self.assertNotEqual(current["preset"]["preset_hash"], old["preset"]["preset_hash"])
        self.refuse(_REMOVE, self.for_draft(old), "STALE_PROJECT_RECIPE_DRAFT")
        self.refuse(_STORE, args | self.cas(old), "STALE_DOCUMENT")
        args, _ = self.checked(replacement, "第二次")
        before = self.state()
        self.assertFalse(self.tool(_STORE, args | self.cas(current))["changed"])
        self.assertEqual(self.state(), before)
        self.tool("undo", c.guard())
        self.assertEqual(self.current()["draft"], old)
        self.tool("redo", c.guard())
        self.assertEqual(self.current()["draft"], current)

        # A replacement with an identical id/revision but a different actual
        # document instance during capture must not be edited.
        args, _ = self.checked(replacement, "第三次")
        live = c.document
        duplicate = Document(live.drawing)
        duplicate.id, duplicate.revision = live.id, live.revision
        capture = c.capture_engraving_recipe_pair_preset

        def swap(*values):
            report = capture(*values)
            c.document = duplicate
            return report

        try:
            with patch.object(c, "capture_engraving_recipe_pair_preset", side_effect=swap):
                self.assertEqual(self.tool(_STORE, args | self.cas(current), error=True)["code"], "STALE_DOCUMENT")
            self.assertIs(duplicate.drawing, live.drawing)
            self.assertFalse(duplicate.can_undo)
        finally:
            c.document = live

    def test_stale_sources_remain_readable_after_native_save_and_never_rebind_implicitly(self):
        decl, ids, _ = self.imported()
        c = self.c
        request, _ = self.checked(decl)
        entry = self.tool(_STORE, request)["draft"]

        def check(reason):
            before = self.state()
            report = self.current()
            self.assertEqual(report["status"], "stale")
            self.assertEqual(report["draft"], entry)
            self.assertEqual(report["source_issues"], [{"code": reason, "entity_id": ids["Retain"]}])
            self.assertEqual(report["source_issue_count"], 1)
            with patch.object(c, "prepare_engraving_recipe_pair") as prepare:
                self.refuse(_REBIND, self.for_draft(entry), "STALE_PROJECT_RECIPE_DRAFT_SOURCE")
                prepare.assert_not_called()
            self.assertEqual(self.state(), before)

        c.move_entities([ids["Retain"]], (.125, 0.), **c.guard())
        check("PROJECT_RECIPE_SOURCE_CHANGED")
        c.undo(**c.guard())
        c.update_layer("Retain", off=True, **c.guard())
        check("PROJECT_RECIPE_SOURCE_HIDDEN")
        c.undo(**c.guard())
        c.update_layer("Retain", locked=True, **c.guard())
        check("PROJECT_RECIPE_SOURCE_LOCKED")
        c.undo(**c.guard())
        c.set_contour_roles([{"entity_id": ids["Retain"], "role": "ignore"}], **c.guard())
        check("PROJECT_RECIPE_SOURCE_ROLE_CHANGED")
        c.undo(**c.guard())
        c.update_layer("Retain", new_name="有效改层名", color=31, **c.guard())
        self.assertEqual(self.current()["status"], "ready_to_rebind")
        c.create_circle([118.375, -26.25], 2.125, **c.guard())
        self.assertEqual(self.current()["status"], "ready_to_rebind")

        # Replace the exact source by a coincident but different ID. Normal
        # Document removal prunes live metadata, not the archived draft refs.
        drawing = c.document.drawing
        c.document.edit(replace(drawing, entities=tuple(
            replace(entity, id="similar-keepout-not-the-original") if entity.id == ids["Retain"] else entity
            for entity in drawing.entities
        )))
        check("PROJECT_RECIPE_SOURCE_MISSING")
        c.save_project_as(self.workspace / "missing-source.cad.json", **c.guard())
        c.open_project(self.workspace / "missing-source.cad.json", **c.guard())
        check("PROJECT_RECIPE_SOURCE_MISSING")
        self.assertEqual(self.tool(_REMOVE, self.for_draft(entry))["status"], "empty")

    def test_invalid_native_archives_are_rejected_even_when_manually_rehashed(self):
        decl, ids, _ = self.imported()
        c = self.c
        args, _ = self.checked(decl)
        self.tool(_STORE, args)
        original = self.workspace / "strict.cad.json"
        c.save_project_as(original, **c.guard())
        doc = c.document
        good = json.loads(original.read_text("utf-8"))

        def redigest(row):
            preset = row["preset"]
            preset["preset_hash"] = cam.canonical_digest({k: v for k, v in preset.items() if k != "preset_hash"})
            row["record_hash"] = cam.canonical_digest({k: v for k, v in row.items() if k != "record_hash"})

        def bad_archive(values, *, rehashed=True):
            if rehashed:
                redigest(values["recipe_pair_draft"])
            path = self.workspace / "bad.cad.json"
            path.write_text(json.dumps(values, ensure_ascii=False), "utf-8")
            with self.assertRaises(WorkbenchError) as error:
                c.open_project(path, **c.guard())
            self.assertEqual(error.exception.code, "INVALID_FILE")
            self.assertIs(c.document, doc)
            self.assertFalse(doc.dirty)

        for tamper in (
            lambda row: row["preset"]["operations"][0]["recipe"].update(feed_mm_min=120.),
            lambda row: row["preset"]["operations"][1].update(steps=[]),
            lambda row: row["preset"]["operations"][1]["recipe"]["stock"].update(thickness_mm=None),
            lambda row: row["preset"]["operations"][1]["recipe"]["tool"].update(controller="not-in-the-format"),
            lambda row: row["preset"]["source_geometry"].pop(ids["Retain"]),
            lambda row: row["preset"]["assignments"][0].update(role="ignore"),
            lambda row: row["preset"].update(document_id="not-archive-data"),
            lambda row: row.update(name="bad/name"),
        ):
            changed = deepcopy(good)
            tamper(changed["recipe_pair_draft"])
            bad_archive(changed)
        changed = deepcopy(good)
        changed["recipe_pair_draft"]["name"] = "改名但没匹配摘要"
        bad_archive(changed, rehashed=False)
        bad_archive(good | {"recipe_pair_draft": None}, rehashed=False)
        bad_archive(good | {"schema_version": 10}, rehashed=False)
        bad_archive(good | {"schema_version": 1}, rehashed=False)
        path = self.workspace / "lexical.cad.json"
        text = original.read_text("utf-8")
        path.write_text(text.replace('"recipe_pair_draft": {', '"recipe_pair_draft": {"name": "重名",', 1), "utf-8")
        with self.assertRaises(WorkbenchError):
            c.open_project(path, **c.guard())
        self.assertIs(c.document, doc)
        self.assertEqual(storage.read_project(original), doc.drawing)

        changed = deepcopy(good)
        changed["recipe_pair_draft"]["preset"]["operations"][0]["recipe"]["frame"]["origin_drawing_xy_mm"][0] = 0.0
        redigest(changed["recipe_pair_draft"])
        valid = json.dumps(changed, ensure_ascii=False)
        literal = valid.replace('"origin_drawing_xy_mm": [0.0, ', '"origin_drawing_xy_mm": [1e-999, ', 1)
        self.assertNotEqual(literal, valid)
        path.write_text(literal, "utf-8")
        with self.assertRaises(WorkbenchError) as underflow:
            c.open_project(path, **c.guard())
        self.assertIn("非零数不能舍成零", str(underflow.exception))
        self.assertIs(c.document, doc)

    def test_existing_v10_relief_and_planar_operations_coexist_without_becoming_the_draft(self):
        decl, _, _ = self.imported()
        c = self.c
        outline = c.create_line((-4, 9), (5, 12), **c.guard())["entity_id"]
        planar = attached(c, outline, "existing-planar")
        grid = grid_at()
        c.document.edit(replace(c.document.drawing, height_grids=(grid,)))
        relief, _ = stored_relief.S21SavedReliefTests.save_relief(self, grid, specification(), "existing-relief")
        c.cam_set_enabled(relief, False, **c.guard())
        c.save_project_as(self.workspace / "legacy-mixed.cad.json", **c.guard())
        legacy = json.loads((self.workspace / "legacy-mixed.cad.json").read_text("utf-8"))
        self.assertEqual(legacy["schema_version"], 10)
        c.open_project(self.workspace / "legacy-mixed.cad.json", **c.guard())
        self.assertEqual(self.current()["status"], "empty")
        request, _ = self.checked(decl)
        entry = self.tool(_STORE, request)["draft"]
        c.save_project_as(self.workspace / "draft-mixed.cad.json", **c.guard())
        new = json.loads((self.workspace / "draft-mixed.cad.json").read_text("utf-8"))
        self.assertEqual(new.pop("recipe_pair_draft"), entry)
        self.assertEqual(new.pop("schema_version"), 11)
        self.assertEqual(new, {key: value for key, value in legacy.items() if key != "schema_version"})
        c.open_project(self.workspace / "draft-mixed.cad.json", **c.guard())
        listed = c.cam_list(c.document.id)["operations"]
        self.assertEqual([(row["operation_id"], row["enabled"]) for row in listed], [(planar, True), (relief, False)])
        self.assertEqual(self.current()["draft"], entry)
        self.assertEqual(c.cam_get(c.document.id, planar)["dependency_status"], "current")
