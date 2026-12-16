"""Registered MCP from a native synthetic JDP to an explicitly declared design datum and S19/S22."""

from base64 import b64decode
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.height_grid import DESIGN_Z, SOURCE_Z
from test_s08_height_grid import COLORS, ELEVATIONS, bundled
from test_s20_relief_process import specification
import test_s22_l_relief_playback as registered

_PREVIEW = "preview_height_grid_design_datum"
_CONFIRM = "confirm_height_grid_design_datum"


class JDPHeightGridDatumTests(unittest.TestCase):
    base = registered.S22LReliefPlaybackTests
    setUp, state, call = base.setUp, base.state, base.call

    def tool(self, method, *, error=False, **kwargs):
        return self.call(method, self.c.guard() | kwargs, error=error)

    def read_grid(self, grid_id):
        return self.call("get_height_grid", {"document_id": self.c.document.id, "grid_id": grid_id})

    def source(self, name="自编非方形源.jdp"):
        path = self.root / name
        path.write_bytes(bundled()[0])
        return path

    def import_grid(self, path, **options):
        return self.tool("import_jdp_height_grid", path=path.name, index=1, **options)["height_grid"]["id"]

    def remember(self, name):
        self.tool("save_project_as", path=name)
        path = self.root / name
        self.tool("open_project", path=name)
        return path

    @staticmethod
    def setup_for_native():
        spec = specification()["setup"]
        spec |= {"bounds_work_mm": [0., 0., 3., .5], "stock_thickness_mm": 40., "safety_z_mm": 1.,
                 "stepover_mm": .125, "max_span_mm": .5,
                 "tool": {"tool_id": "small-flat", "kind": "flat_end", "diameter_mm": .125}}
        spec["frame"] |= {"origin_drawing_xy_mm": [-12., 19.], "design_height_at_stock_top_mm": 22.5}
        return spec

    def preview(self, grid, datum, basis="drawing_reviewed"):
        return self.tool(_PREVIEW, grid_id=grid, z_datum_mm=datum, basis=basis)

    @staticmethod
    def token(report):
        return {key: report[key] for key in ("grid_id", "preview_id", "plan_hash")}

    def confirm(self, report, *, confirmed=True):
        return self.tool(_CONFIRM, confirmed=confirmed, **self.token(report))

    def refuse(self, method, code, **args):
        before = self.state()
        result = self.tool(method, error=True, **args)
        self.assertEqual(result["code"], code, result)
        self.assertEqual(before, self.state())

    def test_actual_jdp_edit_undo_save_reopen_declare_and_compute_typed_s19_s20_s22(self):
        source = self.source()
        grid = self.import_grid(source, name="编辑后尚未声明基准的原生网格")
        original = self.c.document.drawing.height_grids[0]
        self.assertEqual((original.z_basis, original.z_datum_mm, original.elevations, original.color_triplets),
                         (SOURCE_Z, None, ELEVATIONS, COLORS))
        other_grid = self.import_grid(source, name="另一个独立的已声明网格", z_datum_mm=8.5)
        entity = self.tool("create_line", start_mm=[0, 1.], end_mm=[.5, 2.])["entity_id"]
        request = {"grid_id": grid, "region": [1, 0, 2, 1], "operation": "add", "amount_mm": .25}
        plan = self.tool("edit_height_grid", **request)
        self.tool("edit_height_grid", **request, preview=False, plan_hash=plan["plan_hash"])
        edited = self.c.document.drawing.height_grids[0]
        self.assertNotEqual(edited.elevations, original.elevations)
        self.assertEqual(edited.color_triplets, original.color_triplets)
        self.tool("undo")
        self.assertEqual(self.c.document.drawing.height_grids[0], original)
        self.tool("redo")
        path = self.remember("合成试验工程.cad.json")
        initial = path.read_bytes()
        self.assertEqual(json.loads(initial)["schema_version"], 6)
        self.assertEqual(self.c.document.drawing.height_grids[0], edited)
        self.assertEqual(self.c.document.drawing.height_grids[0].id, grid)
        self.assertEqual(source.read_bytes(), bundled()[0])
        source.unlink()
        self.c.select_entities([entity])
        setup = self.setup_for_native()
        self.refuse("preview_relief_finishing", "RELIEF_DESIGN_DATUM_REQUIRED", grid_id=grid, spec=setup, limit=1)

        before, grid_before = self.state(), self.read_grid(grid)
        proposal = self.preview(grid, -7.125)
        self.assertEqual(self.state(), before)
        self.assertEqual(proposal["design_datum_before"], {"z_basis": SOURCE_Z, "z_datum_mm": None})
        self.assertEqual(proposal["design_datum_after"], {"z_basis": DESIGN_Z, "z_datum_mm": -7.125})
        self.assertEqual(proposal["basis"], "drawing_reviewed")
        self.assertFalse(proposal["basis_recorded_in_project"])
        self.assertFalse(proposal["work_zero_changed"])
        unchanged = proposal["unchanged_sampling"]
        self.assertEqual(unchanged["before"], unchanged["after"])
        self.assertEqual(unchanged["before"]["origin_xy_mm"], [-12., 19.])
        self.assertEqual(unchanged["before"]["pitch_xy_mm"], [1.5, .5])
        self.assertEqual(unchanged["elevations_sha256"], sha256(edited.elevations).hexdigest())
        self.assertEqual(unchanged["color_triplets_sha256"], sha256(COLORS).hexdigest())
        self.assertIn("工件 Z=0", proposal["meaning"])
        committed = self.confirm(proposal)
        self.assertEqual((committed["status"], committed["changed"], committed["revision"]),
                         ("declared", True, before[0]["revision"]+1))
        new = self.c.document.drawing.height_grids[0]
        self.assertEqual(new, replace(edited, z_basis=DESIGN_Z, z_datum_mm=-7.125))
        self.assertEqual(new.elevations, edited.elevations)
        self.assertEqual(new.color_triplets, edited.color_triplets)
        self.assertEqual(self.read_grid(grid)["samples"], grid_before["samples"])
        self.assertEqual(self.c.document.selection, (entity,))
        self.assertEqual(self.c.document.drawing.entities, before[1].entities)
        self.assertEqual(self.c.document.drawing.cam_operations, ())
        self.assertEqual(path.read_bytes(), initial)
        self.tool("undo")
        self.refuse("preview_relief_finishing", "RELIEF_DESIGN_DATUM_REQUIRED", grid_id=grid, spec=setup)
        self.tool("redo")
        settled_path = self.remember("显式声明后工程.cad.json")
        settled_bytes = settled_path.read_bytes()
        settled = json.loads(settled_bytes)
        row = settled["height_grids"][0]
        self.assertEqual(settled["schema_version"], 6)
        self.assertEqual((row["id"], row["z_datum_mm"], row["z_basis"]), (grid, -7.125, DESIGN_Z))
        self.assertEqual(b64decode(row["elevations_base64"]), edited.elevations)
        self.assertEqual(b64decode(row["color_triplets_base64"]), COLORS)
        self.assertNotIn("basis", row)
        self.assertFalse(source.exists())
        first = self.tool("preview_relief_finishing", grid_id=grid, spec=setup, limit=100)
        cuts = [step for step in first["steps"] if step["motion"] == "cut"]
        self.assertTrue(any(move["start_mm"][2] != move["end_mm"][2] for move in cuts))
        self.assertEqual(first["parameters"]["frame"]["design_height_at_stock_top_mm"], 22.5)
        self.assertNotEqual(row["z_datum_mm"], 22.5)
        changed_work = deepcopy(setup)
        changed_work["frame"]["design_height_at_stock_top_mm"] = 23.5
        comparable = self.tool("preview_relief_finishing", grid_id=grid, spec=changed_work, limit=100)
        shifted = [step for step in comparable["steps"] if step["motion"] == "cut"]
        self.assertEqual(len(cuts), len(shifted))
        for a, b in zip(cuts, shifted, strict=True):
            for axis in ("start_mm", "end_mm"):
                self.assertEqual(a[axis][:2], b[axis][:2])
                self.assertAlmostEqual(a[axis][2]-b[axis][2], 1., places=12)
        job = {"setup": setup, "connection": "virtual_safe_plane",
               "stages": [{"stage_id": "native-final", "kind": "finish", "enabled": True, "max_stepdown_mm": 40.}]}
        read = self.tool("preview_relief_process", grid_id=grid, spec=job, limit=1)
        oid = self.tool("cam_commit_relief_process", grid_id=grid, spec=job, plan_hash=read["plan_hash"],
                        request_id="native-grey-independent")["operation_id"]
        frozen = self.tool("cam_read_relief_process", operation_id=oid, limit=1)
        probe = {"operation_id": oid, "source_plan_hash": frozen["plan_hash"], "spec": {"points_work_mm": [[1.5, .25]]}}
        points = self.tool("inspect_relief_playback_explicit_points", **probe)
        final = self.tool("read_relief_playback_explicit_points_frame", **probe,
                          frame_index=points["frame_count"]-1, playback_hash=points["playback_hash"])
        self.assertLess(final["samples"][0]["z_mm"], 0.)
        self.assertTrue(all(row["motion"] in ("approach", "cut") for row in final["cited_actions"]))
        other_preview = self.tool("preview_relief_process", grid_id=other_grid, spec=job, limit=1)
        other_op = self.tool("cam_commit_relief_process", grid_id=other_grid, spec=job, plan_hash=other_preview["plan_hash"],
                             request_id="other-grid-control")["operation_id"]
        old_jobs = self.c.document.drawing.cam_operations
        correction = self.preview(grid, 0., basis="operator_confirmed")
        self.assertEqual(correction["dependent_relief_operation_ids"], [oid])
        self.assertEqual(self.confirm(correction)["height_grid"]["z_datum_mm"], 0.)
        self.assertEqual(self.c.document.drawing.cam_operations, old_jobs)
        stale, unaffected = self.call("cam_list", {"document_id": self.c.document.id})["operations"]
        self.assertFalse(unaffected["stale"])
        self.assertEqual(self.tool("cam_read_relief_process", operation_id=other_op, limit=1)["operation_id"], other_op)
        self.assertIn("OPERATION_GRID_CHANGED", stale["stale_reasons"])
        self.refuse("cam_read_relief_process", "STALE_OPERATION", operation_id=oid)
        self.refuse("inspect_relief_playback_explicit_points", "STALE_OPERATION", **probe)
        now = self.tool("preview_relief_finishing", grid_id=grid, spec=setup, limit=100)
        self.assertEqual(now["steps"], first["steps"])
        self.assertNotEqual(now["plan_hash"], first["plan_hash"])
        self.tool("undo")
        self.assertFalse(self.call("cam_list", {"document_id": self.c.document.id})["operations"][0]["stale"])
        self.assertEqual(self.c.document.drawing.height_grids[0], new)
        self.assertEqual(settled_path.read_bytes(), settled_bytes)

    def test_exact_grid_ticket_cancel_replay_noop_stale_and_expiry(self):
        p = self.source()
        a, b = self.import_grid(p, name="源甲"), self.import_grid(p, name="源乙")
        untouched = self.state()
        old = self.preview(a, 3.125)
        latest = self.preview(a, 3.125, basis="operator_confirmed")
        self.assertNotEqual((old["preview_id"], old["plan_hash"]), (latest["preview_id"], latest["plan_hash"]))
        self.refuse(_CONFIRM, "PREVIEW_MISMATCH", confirmed=True, **self.token(old))
        self.refuse(_CONFIRM, "PREVIEW_MISMATCH", confirmed=True, **(self.token(latest) | {"grid_id": b}))
        self.refuse(_CONFIRM, "PREVIEW_MISMATCH", confirmed=False, **(self.token(latest) | {"plan_hash": old["plan_hash"]}))
        self.assertEqual(self.confirm(latest, confirmed=False)["status"], "cancelled")
        self.assertEqual(self.state(), untouched)
        self.refuse(_CONFIRM, "HEIGHT_GRID_DATUM_PREVIEW_REQUIRED", confirmed=True, **self.token(latest))
        latest = self.preview(a, -3.)
        self.assertTrue(self.confirm(latest)["changed"])
        self.assertEqual(self.read_grid(b)["z_basis"], SOURCE_Z)
        self.refuse(_CONFIRM, "HEIGHT_GRID_DATUM_PREVIEW_REQUIRED", confirmed=True, **self.token(latest))
        no_op = self.preview(a, -3.)
        self.assertFalse(no_op["would_change"])
        current = self.state()
        self.assertEqual(self.confirm(no_op)["status"], "unchanged")
        self.assertEqual(self.state(), current)
        self.refuse(_CONFIRM, "HEIGHT_GRID_DATUM_PREVIEW_REQUIRED", confirmed=True, **self.token(no_op))
        stale = self.preview(b, 1.)
        self.tool("create_line", start_mm=[0., 0.], end_mm=[1., 2.])
        self.tool("undo")  # The drawing looks the same again, not the same preview revision.
        self.refuse(_CONFIRM, "STALE_DOCUMENT", confirmed=True, expected_revision=stale["revision"], **self.token(stale))
        self.refuse(_CONFIRM, "HEIGHT_GRID_DATUM_PREVIEW_REQUIRED", confirmed=True, **self.token(stale))
        with patch("engraving.commands.monotonic", return_value=10.):
            expired = self.preview(b, 1.)
        with patch("engraving.commands.monotonic", return_value=310.):
            self.refuse(_CONFIRM, "HEIGHT_GRID_DATUM_PREVIEW_REQUIRED", confirmed=True, **self.token(expired))
        self.assertEqual(self.read_grid(b)["z_basis"], SOURCE_Z)
        path = self.remember("可核同一网格另存.cad.json")
        stale_open = self.preview(b, 0.)
        self.tool("open_project", path=path.name)
        self.refuse(_CONFIRM, "STALE_DOCUMENT", confirmed=True, document_id=stale_open["document_id"],
                    **self.token(stale_open))
        self.refuse(_CONFIRM, "HEIGHT_GRID_DATUM_PREVIEW_REQUIRED", confirmed=True, **self.token(stale_open))

    def test_registered_schema_refuses_unknown_authority_and_no_implicit_number(self):
        grid = self.import_grid(self.source())
        args = self.c.guard() | {"grid_id": grid, "z_datum_mm": 0., "basis": "operator_confirmed"}
        before = self.state()
        for change in ({"z_datum_mm": True}, {"z_datum_mm": "0"}, {"z_datum_mm": None},
                       {"basis": "machine_cleared"}, {"path": "external"}, {"basis": None}):
            with self.subTest(change=change):
                with self.assertRaises(ToolError):
                    self.call(_PREVIEW, args | change)
        for missing in ("basis", "z_datum_mm"):
            with self.assertRaises(ToolError):
                self.call(_PREVIEW, {key: value for key, value in args.items() if key != missing})
        self.refuse(_PREVIEW, "INVALID_ARGUMENT", grid_id=grid, z_datum_mm=2**53+1, basis="drawing_reviewed")
        self.refuse(_PREVIEW, "OBJECT_NOT_FOUND", grid_id="not-the-current-grid", z_datum_mm=0.,
                    basis="drawing_reviewed")
        plan = self.preview(grid, 0.)
        original = self.c.guard() | self.token(plan)
        for change in ({}, {"confirmed": 1}, {"confirmed": "true"}, {"confirmed": True, "z_datum_mm": 2.}):
            with self.subTest(change=change):
                with self.assertRaises(ToolError):
                    self.call(_CONFIRM, original | change)
        self.assertEqual(before, self.state())
        result = self.confirm(plan)
        self.assertEqual(result["height_grid"]["z_datum_mm"], 0.)
        self.assertFalse(result["writes_files"])
