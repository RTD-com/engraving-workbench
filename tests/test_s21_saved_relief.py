"""Synthetic confirmation, dependency, storage and registered MCP coverage for saved S20 jobs."""

import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from struct import pack, unpack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import ReliefOperation, WorkbenchError
from engraving.height_grid import DESIGN_Z, HeightGrid
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s20_relief_process import grid_at, specification
from test_s21_cam_state import attached


def other_grid():
    samples = (3 + .25 * (i % 7) + .125 * (i // 7) if i != 22 else 8.25 for i in range(42))
    return HeightGrid("other-synthetic-grid", "Secondary asymmetric design", 7, 6, (198, 104), (2, 1.25),
                      pack("<42f", *samples), z_basis=DESIGN_Z, z_datum_mm=71)


def other_spec():
    result = specification((200, 100))
    result["setup"]["bounds_work_mm"][2] = 8.5
    return result


def bumped(grid):
    values = unpack(f"<{grid.count}f", grid.elevations)
    return replace(grid, elevations=pack(f"<{grid.count}f", *values[:-1], values[-1] + .125))


class S21SavedReliefTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.c = Commands()
        self.a, self.b = grid_at(), other_grid()
        self.update_grids(self.a, self.b)

    def update_grids(self, *grids):
        self.c.document.edit(replace(self.c.document.drawing, height_grids=grids))

    def state(self):
        return (self.c.get_document(), self.c.document.drawing, self.c.document.selection,
                {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()})

    def refuses(self, code, fn, *args, **kwargs):
        before = self.state()
        with self.assertRaises(WorkbenchError) as problem:
            fn(*args, **kwargs)
        self.assertEqual(problem.exception.code, code)
        self.assertEqual(before, self.state())

    def save_relief(self, grid, spec, request="relief-a"):
        guard = self.c.guard()
        draft = self.c.preview_relief_process(grid.id, spec, **guard, limit=3)
        args = dict(grid_id=grid.id, spec=spec, **guard, plan_hash=draft["plan_hash"], request_id=request)
        return self.c.cam_commit_relief_process(**args)["operation_id"], args

    def row(self, oid):
        return self.c.cam_get(self.c.document.id, oid)

    def stored(self, oid):
        return next(row for row in self.c.document.drawing.cam_operations if row.id == oid)

    def test_mixed_types_single_order_reopen_no_persisted_paths_and_2d_path_gate(self):
        c = self.c
        outline = c.create_line((-4, 9), (5, 12), **c.guard())["entity_id"]
        planar = attached(c, outline, "cam-one")
        a, _ = self.save_relief(self.a, specification())
        b, _ = self.save_relief(self.b, other_spec(), "relief-b")
        self.assertIsInstance(self.stored(a), ReliefOperation)
        self.assertEqual(self.row(a)["kind"], "relief_process")
        self.assertEqual(self.row(planar)["kind"], "planar")
        self.assertIsNone(self.row(a)["preview"])
        c.cam_reorder([b, planar, a], **c.guard())
        ordered = c.cam_list(c.document.id)["operations"]
        self.assertEqual([row["operation_id"] for row in ordered], [b, planar, a])
        diagnostic = c.cam_check_setup(**c.guard())
        self.assertEqual([row["kind"] for row in diagnostic["operations"]], ["relief_process", "planar", "relief_process"])
        self.assertEqual(diagnostic["reference_operation_id"], planar)
        self.assertIn("UNSUPPORTED_OPERATION_TYPE", diagnostic["blocker_codes"])
        digest = c.inspect_toolpath_model([planar], **c.guard())["model_hash"]
        with patch("engraving.cam.preview", side_effect=AssertionError("partial planar toolpath")):
            self.refuses("UNSUPPORTED_OPERATION_TYPE", c.inspect_toolpath_model, [b, planar], **c.guard())
            self.refuses("UNSUPPORTED_OPERATION_TYPE", c.read_toolpath_model_steps, [planar, a], planar, digest, **c.guard())
            self.refuses("UNSUPPORTED_OPERATION_TYPE", c.get_machining_setup, a, **c.guard())
            self.refuses("UNSUPPORTED_OPERATION_TYPE", c.cam_refresh_preview, a, **c.guard())
        page = c.cam_read_relief_process(a, **c.guard(), limit=3)
        preview = c.preview_relief_process(self.a.id, specification(), **c.guard(), limit=3)
        self.assertEqual(page["scope"], "offline_saved_relief_process_preview")
        self.assertEqual(page["preview_plan_hash"], preview["plan_hash"])
        self.assertEqual(page["steps"], preview["steps"])
        self.assertEqual(page["operation_id"], a)
        self.refuses("PREVIEW_MISMATCH", c.cam_read_relief_process, b, **c.guard(), offset=3, plan_hash=page["plan_hash"])
        continued = c.cam_read_relief_process(a, **c.guard(), offset=page["next_offset"], limit=3,
                                             plan_hash=page["plan_hash"])
        self.assertEqual(continued["steps"][0]["index"], 3)
        c.cam_set_enabled(b, False, **c.guard())
        c.undo(**c.guard())
        self.assertTrue(self.row(b)["enabled"])
        c.redo(**c.guard())
        self.assertFalse(self.row(b)["enabled"])
        project = self.root / "mixed-synthetic.cad.json"
        c.save_project_as(project, **c.guard())
        raw = json.loads(project.read_text(encoding="utf-8"))
        self.assertEqual(raw["schema_version"], 10)
        self.assertEqual([row["id"] for row in raw["cam_operations"]], [b, planar, a])
        self.assertEqual(set(raw["cam_operations"][0]), {"id", "kind", "grid_id", "request_id",
                         "plan_hash", "source_hash", "dependency_hash", "request_hash", "enabled", "parameters"})
        self.assertNotIn("entity_ids", raw["cam_operations"][2])
        self.assertEqual(raw["cam_operations"][1]["entity_ids"], [outline])
        content = project.read_bytes()
        c.open_project(project, **c.guard())
        self.assertFalse(self.row(a)["stale"])
        self.assertFalse(self.row(b)["enabled"])
        self.assertIsNotNone(self.row(planar)["preview"])
        self.assertEqual(c.cam_read_relief_process(a, **c.guard(), limit=3)["steps"], page["steps"])
        self.refuses("PREVIEW_MISMATCH", c.cam_read_relief_process, a, **c.guard(), offset=3, plan_hash=page["plan_hash"])
        self.assertEqual(project.read_bytes(), content)
        c.cam_delete(a, **c.guard())
        self.refuses("UNKNOWN_OPERATION", c.cam_read_relief_process, a, **c.guard())
        c.undo(**c.guard())
        self.assertEqual(c.cam_read_relief_process(a, **c.guard(), limit=3)["steps"], page["steps"])

    def test_unrelated_presentation_and_selected_grid_dependencies_no_compute_on_stop_or_missing(self):
        c = self.c
        a, _ = self.save_relief(self.a, specification())
        b, _ = self.save_relief(self.b, other_spec(), "other")
        visible = replace(self.a, name="Only a display name", color_triplets=b"\x01\x02\x03" * self.a.count,
                          color_marker_raw=3)
        c.create_circle((8, 17), 2, **c.guard())
        c.select_entities([])
        self.update_grids(visible, bumped(self.b))
        self.assertFalse(self.row(a)["stale"])
        self.assertEqual(self.row(b)["stale_reasons"], ["OPERATION_GRID_CHANGED"])
        with patch.object(c, "_relief_process_snapshot", side_effect=AssertionError("computed inactive path")):
            self.refuses("STALE_OPERATION", c.cam_read_relief_process, b, **c.guard())
            c.cam_set_enabled(b, False, **c.guard())
            self.refuses("DISABLED_OPERATION", c.cam_read_relief_process, b, **c.guard())
            self.refuses("DISABLED_OPERATION", c.cam_refresh_relief_process_preview, b, **c.guard())
            c.cam_set_enabled(b, True, **c.guard())
            self.refuses("STALE_OPERATION", c.cam_read_relief_process, b, **c.guard())
            self.update_grids(replace(visible, z_datum_mm=visible.z_datum_mm + 1))
            self.assertEqual(self.row(a)["stale_reasons"], ["OPERATION_GRID_CHANGED"])
            self.assertEqual(self.row(b)["stale_reasons"], ["MISSING_OPERATION_GRID"])
            self.refuses("MISSING_OPERATION_GRID", c.cam_read_relief_process, b, **c.guard())
            self.refuses("MISSING_OPERATION_GRID", c.cam_refresh_relief_process_preview, b, **c.guard())
        project = self.root / "missing-grid.cad.json"
        c.save_project_as(project, **c.guard())
        c.open_project(project, **c.guard())
        self.assertEqual(self.row(b)["stale_reasons"], ["MISSING_OPERATION_GRID"])

    def test_confirmed_refresh_config_changes_stale_versions_and_original_replay(self):
        c = self.c
        original = specification()
        a, creation = self.save_relief(self.a, original)
        self.assertEqual(c.cam_commit_relief_process(**creation)["operation_id"], a)
        self.refuses("REQUEST_CONFLICT", c.cam_commit_relief_process, **(creation | {"spec": other_spec()}))
        self.refuses("STALE_DOCUMENT", c.cam_commit_relief_process, **(creation | {"request_id": "not-a-replay"}))
        self.refuses("REQUEST_CONFLICT", c.cam_commit, [], {"mode": "on_line", "tool_diameter_mm": 1, "depth_mm": 1,
                     "max_stepdown_mm": 1, "safety_z_mm": 2, "stock_bounds_mm": [0, 0, 10, 10]},
                     **c.guard(), plan_hash=creation["plan_hash"], request_id=creation["request_id"])
        before = self.stored(a)
        self.update_grids(bumped(self.a), self.b)
        spec = deepcopy(original)
        spec["setup"]["safety_z_mm"] += .5
        guard = c.guard()
        draft = c.cam_refresh_relief_process_preview(a, **guard, spec=spec)
        self.assertTrue(draft["would_change"])
        self.assertEqual(draft["proposed_parameters"], spec)
        self.assertIs(self.stored(a), before)
        self.refuses("PREVIEW_MISMATCH", c.cam_refresh_relief_process_commit, a, **guard,
                     refresh_hash=draft["refresh_hash"])
        c.create_circle((3, 18), 1, **guard)
        self.refuses("STALE_DOCUMENT", c.cam_refresh_relief_process_commit, a, **guard,
                     spec=spec, refresh_hash=draft["refresh_hash"])
        self.refuses("PREVIEW_MISMATCH", c.cam_refresh_relief_process_commit, a, **c.guard(),
                     spec=spec, refresh_hash=draft["refresh_hash"])
        latest = c.cam_refresh_relief_process_preview(a, **c.guard(), spec=spec)
        self.assertTrue(c.cam_refresh_relief_process_commit(a, **c.guard(), spec=spec,
                                                          refresh_hash=latest["refresh_hash"])["changed"])
        after = self.stored(a)
        self.assertEqual((after.id, after.request_id, after.request_hash, after.plan_hash),
                         (before.id, before.request_id, before.request_hash, before.plan_hash))
        self.assertFalse(self.row(a)["stale"])
        self.assertEqual(c.cam_read_relief_process(a, **c.guard())["setup"], spec["setup"])
        self.assertTrue(c.cam_commit_relief_process(**creation)["replayed"])
        self.assertEqual(self.stored(a), after)
        c.undo(**c.guard())
        self.assertTrue(self.row(a)["stale"])
        c.redo(**c.guard())
        self.assertFalse(self.row(a)["stale"])
        recent = c.cam_refresh_relief_process_preview(a, **c.guard())
        self.assertFalse(recent["would_change"])
        self.assertFalse(c.cam_refresh_relief_process_commit(a, **c.guard(), refresh_hash=recent["refresh_hash"])["changed"])

    def test_v10_strict_types_errors_and_tampered_recipe_no_normalization_into_current(self):
        c = self.c
        a, _ = self.save_relief(self.a, specification())
        project = self.root / "strict.cad.json"
        c.save_project_as(project, **c.guard())
        raw = json.loads(project.read_text(encoding="utf-8"))
        invalid = self.root / "invalid.cad.json"
        for key, value in (("kind", "bogus"), ("enabled", 1), ("grid_id", "../outside"), ("steps", []),
                           ("request_hash", None), ("dependency_hash", True), ("parameters", {}),
                           ("source_hash", 123)):
            with self.subTest(key=key):
                clone = deepcopy(raw)
                clone["cam_operations"][0][key] = value
                invalid.write_text(json.dumps(clone), encoding="utf-8")
                self.refuses("INVALID_FILE", c.open_project, invalid, **c.guard())
        invalid.write_text(json.dumps(raw).replace('"enabled": true', '"enabled": false, "enabled": true', 1),
                           encoding="utf-8")
        self.refuses("INVALID_FILE", c.open_project, invalid, **c.guard())
        raw["cam_operations"][0]["parameters"]["setup"]["safety_z_mm"] += .125
        invalid.write_text(json.dumps(raw), encoding="utf-8")
        c.open_project(invalid, **c.guard())
        self.assertEqual(self.row(a)["stale_reasons"], ["OPERATION_DEPENDENCIES_CHANGED"])
        self.refuses("STALE_OPERATION", c.cam_read_relief_process, a, **c.guard())

    def test_actual_registered_mcp_roundtrip_and_pagination(self):
        c = self.c
        spec = specification()
        def request(workspace, tool, args):
            cmd = json.dumps({"tool": tool, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=workspace), cmd)

        async def wire():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                app = make_server(self.root)

                async def send(tool, **args):
                    return (await app.call_tool(tool, c.guard() | args)).structured_content["result"]

                planned = await send("preview_relief_process", grid_id=self.a.id, spec=spec, limit=2)
                saved = await send("cam_commit_relief_process", grid_id=self.a.id, spec=spec,
                                   request_id="mcp-only", plan_hash=planned["plan_hash"])
                oid = saved["operation_id"]
                before = self.state()
                first = await send("cam_read_relief_process", operation_id=oid, limit=2)
                self.assertEqual(first["steps"], planned["steps"])
                next_page = await send("cam_read_relief_process", operation_id=oid, limit=2,
                                       offset=first["next_offset"], plan_hash=first["plan_hash"])
                self.assertEqual(next_page["steps"][0]["index"], 2)
                pending = await send("cam_refresh_relief_process_preview", operation_id=oid)
                self.assertFalse(pending["would_change"])
                self.assertFalse((await send("cam_refresh_relief_process_commit", operation_id=oid,
                                            refresh_hash=pending["refresh_hash"]))["changed"])
                self.assertEqual(before, self.state())
        asyncio.run(wire())
