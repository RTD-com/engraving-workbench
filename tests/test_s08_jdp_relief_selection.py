"""Real registered S07/S08 source-bound selection, append, and preservation tests."""

from base64 import b64decode
from dataclasses import replace
from hashlib import sha256
import json
from struct import pack, pack_into, unpack
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, jdp_relief_selection, storage
from engraving.height_grid import DESIGN_Z, SOURCE_Z
from test_s07_jdp_sections import framed
from test_s08_height_grid import grid_payload
import test_s19_relief_ball_finishing as ball
import test_s20_relief_rough_ball as mixed
import test_s21_saved_rough_ball_relief as native
import test_s22_l_relief_playback as registered

_LIST = "inspect_jdp_relief_sources"
_PREVIEW = "preview_jdp_height_grid_import"
_CONFIRM = "confirm_jdp_height_grid_import"
_PATH = "原生输入/两个等尺寸浮雕.jdp"


class JDPReliefSourceSelectionTests(unittest.TestCase):
    base = registered.S22LReliefPlaybackTests
    setUp, call, install = base.setUp, base.call, base.install

    def tool(self, endpoint, *, error=False, **arguments):
        return self.call(endpoint, self.c.guard() | arguments, error=error)

    def state(self):
        doc = self.c.document
        return (doc.id, doc.revision, doc.drawing, doc.selection, doc.selection_epoch, doc._index, tuple(doc._history),
                sorted((p.relative_to(self.root).as_posix(), p.read_bytes()) for p in self.root.rglob("*")
                       if p.is_file() and not p.is_symlink()))

    def decline(self, method, code, **args):
        before = self.state()
        report = self.tool(method, error=True, **args)
        self.assertEqual(report["code"], code, report)
        self.assertTrue({"reliefs", "height_grid", "samples", "preview_id"}.isdisjoint(report))
        self.assertEqual(self.state(), before)
        return report

    def source(self, *, far=False, relative=_PATH):
        grid, setup = ball.fixture(ball._FAR, mirrored=True, crest=True) if far else ball.fixture(crest=True)
        total = grid.count
        unrelated = pack('<f', .5) * total
        first_colors = bytes((50, 11, 77))*total
        second_colors = bytes((13 + i*7) % 256 for i in range(3*total))
        origin = grid.origin_xy_mm
        first = grid_payload(grid.nx, grid.ny, origin=(origin[0]+.125, origin[1]),
                             pitch=grid.pitch_xy_mm, elevations=unrelated, colors=first_colors)
        selected = grid_payload(grid.nx, grid.ny, origin=origin, pitch=grid.pitch_xy_mm,
                                elevations=grid.elevations, colors=second_colors)
        raw, offsets = framed([("Low", [("low", 256, first)]),
                               ("Crest", [("reference", 19, "unknown"), ("high", 256, selected)])])
        file = self.root / relative
        file.parent.mkdir(exist_ok=True)
        file.write_bytes(raw)
        return file, bytes(raw), offsets, grid, setup, second_colors

    @staticmethod
    def auth(preview):
        return {key: preview[key] for key in ("preview_id", "plan_hash")}

    def prepare(self, index=1, *, path=_PATH, name="实际选择的浮雕"):
        initial = self.state()
        inventory = self.tool(_LIST, path=path)
        values = {"path": path, "source_hash": inventory["source_hash"], "index": index, "name":name}
        preview = self.tool(_PREVIEW, **values)
        self.assertEqual(self.state(), initial)
        return inventory, preview, values

    def reopen(self, filename):
        self.tool("save_project_as", path=filename)
        prior = self.root / filename
        data = json.loads(prior.read_bytes())
        self.tool("open_project", path=filename)
        return data

    def test_equal_dimensions_original_second_choice_mirror_project_and_real_s20_v20(self):
        for far in (False, True):
            with self.subTest(far=far):
                if far:
                    self.setUp()
                file, raw, offsets, native_grid, setup, colors = self.source(far=far)
                unrelated, _ = ball.fixture()
                self.install(replace(unrelated, id="existing-grid", name="保留旧网格"))
                self.c.create_line((1., 1.), (2., 3.), **self.c.guard())
                self.c.select_entities([self.c.document.drawing.entities[0].id])
                before = self.state()
                inventory, preview, args = self.prepare()
                self.assertEqual(inventory, self.c.inspect_jdp_relief_sources(_PATH, **self.c.guard(), workspace=self.root))
                self.assertFalse(inventory["changes_project"])
                self.assertEqual(inventory["source_file_sha256"], sha256(raw).hexdigest())
                self.assertEqual([row["index"] for row in inventory["reliefs"]], [0, 1])
                self.assertEqual([row["layer"] for row in inventory["reliefs"]], ["Low", "Crest"])
                self.assertEqual([row["record_start"] for row in inventory["reliefs"]], [offsets["low"], offsets["high"]])
                self.assertEqual(len({(r["nx"], r["ny"]) for r in inventory["reliefs"]}), 1)
                self.assertEqual(len({r["record_sha256"] for r in inventory["reliefs"]}), 2)
                self.assertEqual(preview["source"], inventory["reliefs"][1])
                chosen = preview["height_grid"]
                self.assertEqual((chosen["z_basis"], chosen["z_datum_mm"]), (SOURCE_Z, None))
                self.assertNotEqual(chosen["id"], "existing-grid")
                self.assertEqual(chosen["origin_xy_mm"], list(native_grid.origin_xy_mm))
                self.assertEqual(chosen["pitch_xy_mm"], list(native_grid.pitch_xy_mm))
                self.assertEqual(preview["plan_hash"],
                                 cam.canonical_digest({k: v for k, v in preview.items() if k != "plan_hash"}))
                self.assertFalse(preview["imports_recorded_paths"] or preview["work_zero_changed"])
                numeric = unpack("<" + "f"*native_grid.count, native_grid.elevations)
                for sample in preview["samples"]:
                    i = sample["row"] * chosen["nx"] + sample["column"]
                    self.assertEqual(sample["index"], i)
                    self.assertEqual(sample["z_mm"], numeric[i])
                    self.assertEqual(sample["color_bytes"], list(colors[3*i:3*i+3]))
                with (patch.object(jdp_relief_selection, "_records", side_effect=AssertionError("no second JDP decode")),
                      patch.object(storage, "save_project", side_effect=AssertionError("memory-only append"))):
                    result = self.tool(_CONFIRM, **self.auth(preview), confirmed=True)
                self.assertEqual(result["height_grid"], chosen)
                self.assertEqual(result["revision"], before[1]+1)
                self.assertEqual((self.c.document.selection, self.c.document.selection_epoch), before[3:5])
                one, imported = self.c.document.drawing.height_grids
                self.assertIs(one, before[2].height_grids[0])
                self.assertEqual((imported.elevations, imported.color_triplets), (native_grid.elevations, colors))
                self.assertEqual(self.c.document.drawing.entities, before[2].entities)
                self.assertFalse(self.c.document.drawing.cam_operations)
                self.assertEqual(file.read_bytes(), raw)
                self.decline(_CONFIRM, "JDP_RELIEF_PREVIEW_REQUIRED", **self.auth(preview), confirmed=True)
                self.tool("undo")
                self.assertEqual(self.c.document.drawing, before[2])
                self.tool("redo")
                self.assertIs(self.c.document.drawing.height_grids[-1], imported)

                untouched = self.reopen("确认仍未知基准.cad.json")
                self.assertEqual(untouched["height_grids"][1]["z_basis"], SOURCE_Z)
                self.assertEqual(b64decode(untouched["height_grids"][1]["elevations_base64"]), native_grid.elevations)
                grid_id = imported.id
                settings = mixed.spec_pair(setup)
                self.decline(native._PREVIEW, "RELIEF_DESIGN_DATUM_REQUIRED", grid_id=grid_id, spec=settings,
                             phase="finish", limit=1)
                basis = self.tool("preview_height_grid_design_datum", grid_id=grid_id, z_datum_mm=-41.125,
                                  basis="drawing_reviewed")
                self.tool("confirm_height_grid_design_datum", **self.auth(basis), grid_id=grid_id, confirmed=True)
                trial = self.tool(native._PREVIEW, grid_id=grid_id, spec=settings, phase="finish", limit=100)
                self.assertTrue(any(r["motion"] == "cut" and r["start_mm"][2] != r["end_mm"][2]
                                    for r in trial["steps"]))
                operation = self.tool(native._COMMIT, grid_id=grid_id, spec=settings,
                                      plan_hash=trial["plan_hash"], request_id="separate-mixed-relief")["operation_id"]
                file.unlink()  # Saved re-derivation is from the imported native source.
                persisted = self.reopen("完整原生混合浮雕.cad.json")
                self.assertEqual(persisted["schema_version"], 20)
                self.assertEqual(persisted["height_grids"][1]["z_basis"], DESIGN_Z)
                self.assertEqual(persisted["height_grids"][1]["z_datum_mm"], -41.125)
                self.assertEqual(b64decode(persisted["height_grids"][1]["color_triplets_base64"]), colors)
                review = self.tool(native._READ, operation_id=operation, phase="finish", limit=100)
                self.assertEqual(review["steps"], trial["steps"])
                self.assertNotEqual(review["plan_hash"], preview["plan_hash"])

    def test_same_byte_replacement_stale_catalog_and_changed_confirmation_fail_consume(self):
        file, raw, offsets, _, _, _ = self.source()
        inventory, preview, args = self.prepare()
        replacement = file.with_suffix(".new")
        replacement.write_bytes(raw)
        replacement.replace(file)  # Original lookup has closed all ordinary read handles.
        self.decline(_PREVIEW, "JDP_RELIEF_SOURCE_CHANGED", **args)
        # Failed re-preview retired the prior selection; a separately bound file can be reviewed.
        self.decline(_CONFIRM, "JDP_RELIEF_PREVIEW_REQUIRED", **self.auth(preview), confirmed=True)
        fresh, pending, _ = self.prepare()
        self.assertNotEqual(inventory["source_hash"], fresh["source_hash"])
        self.assertEqual(inventory["source_file_sha256"], fresh["source_file_sha256"])
        replacement.write_bytes(raw)
        replacement.replace(file)
        self.decline(_CONFIRM, "JDP_RELIEF_SOURCE_CHANGED", **self.auth(pending), confirmed=True)
        self.decline(_CONFIRM, "JDP_RELIEF_PREVIEW_REQUIRED", **self.auth(pending), confirmed=True)
        _, pending, _ = self.prepare()
        changed = bytearray(raw)
        pack_into("<f", changed, offsets["high"]+36+20+28, 10.125)
        file.write_bytes(changed)
        self.decline(_CONFIRM, "JDP_RELIEF_SOURCE_CHANGED", **self.auth(pending), confirmed=True)
        self.assertFalse(self.c.document.drawing.height_grids)

    def test_file_swapped_after_selected_samples_cannot_create_a_ticket(self):
        file, raw, _, _, _, _ = self.source()
        inventory = self.tool(_LIST, path=_PATH)
        selection = jdp_relief_selection._selected

        def swap(*a, **kw):
            value = selection(*a, **kw)
            replacement = file.with_suffix(".replacement")
            replacement.write_bytes(raw)
            replacement.replace(file)
            return value

        with patch.object(jdp_relief_selection, "_selected", side_effect=swap):
            self.decline(_PREVIEW, "JDP_RELIEF_SOURCE_CHANGED", path=_PATH,
                         source_hash=inventory["source_hash"], index=1, name="迟返不建立旧票")
        self.assertIsNone(self.c._jdp_relief_selection.pending)
        self.assertFalse(self.c.document.drawing.height_grids)

    def test_explicit_cancel_old_ticket_reentrant_cancel_and_project_selection_change(self):
        self.source()
        _, prior, _ = self.prepare(index=0)
        _, preview, _ = self.prepare(index=1)
        self.decline(_CONFIRM, "PREVIEW_MISMATCH", **self.auth(prior), confirmed=False)
        initial = self.state()
        with patch.object(jdp_relief_selection, "_file", side_effect=AssertionError("cancel never reads file")):
            self.assertEqual(self.tool(_CONFIRM, **self.auth(preview), confirmed=False)["status"], "cancelled")
        self.assertEqual(initial, self.state())
        self.decline(_CONFIRM, "JDP_RELIEF_PREVIEW_REQUIRED", **self.auth(preview), confirmed=True)
        _, preview, _ = self.prepare()
        read = jdp_relief_selection._file

        def cancel(*a, **kw):
            found = read(*a, **kw)
            self.c.confirm_jdp_height_grid_import(**self.auth(preview), confirmed=False, **self.c.guard(),
                                                  workspace=self.root)
            return found

        with patch.object(jdp_relief_selection, "_file", side_effect=cancel):
            self.decline(_CONFIRM, "PREVIEW_MISMATCH", **self.auth(preview), confirmed=True)
        entity = self.c.create_line((1., 1.), (2., 3.), **self.c.guard())["entity_id"]
        _, preview, _ = self.prepare()
        self.c.select_entities([entity])
        self.c.select_entities([])
        self.decline(_CONFIRM, "JDP_RELIEF_PREVIEW_REQUIRED", **self.auth(preview), confirmed=True)
        _, preview, _ = self.prepare()
        self.reopen("改变工程身份.cad.json")
        self.decline(_CONFIRM, "JDP_RELIEF_PREVIEW_REQUIRED", **self.auth(preview), confirmed=True)
        with self.assertRaises(ToolError):
            self.tool(_PREVIEW, path=_PATH, source_hash="3"*64, index=0, name="无权声明", z_datum_mm=0.)

    def test_late_invalid_nonselected_quantities_and_unchanged_legacy_single_reader(self):
        file, raw, offsets, grid, _, _ = self.source()
        corrupt = bytearray(raw)
        final_z = offsets["high"] + 36 + 20 + 28 + (grid.count-1)*4
        pack_into("<f", corrupt, final_z, float("nan"))
        file.write_bytes(corrupt)
        self.decline(_LIST, "INVALID_FILE", path=_PATH)
        # The old narrow endpoint still reviews one selected record as before.
        old = self.call("inspect_jdp_relief_grid", {"path": _PATH, "index": 0, "limit": 1})
        self.assertEqual(old["samples"][0]["z_mm"], .5)
        pack_into("<f", corrupt, final_z, .5)
        pack_into("<f", corrupt, offsets["high"]+36+20, 1.e-40)  # Cannot represent adjacent X at this origin.
        file.write_bytes(corrupt)
        self.decline(_LIST, "INVALID_FILE", path=_PATH)
        file.write_bytes(raw[:-1])
        self.decline(_LIST, "INVALID_FILE", path=_PATH)
        file.write_bytes(raw)
        with patch.object(jdp_relief_selection, "MAX_SOURCE_SAMPLES", grid.count):
            self.decline(_LIST, "JDP_RELIEF_SELECTION_LIMIT", path=_PATH)
        self.decline(_LIST, "PATH_OUTSIDE_WORKSPACE", path="/outside/independent.jdp")
        self.decline(_LIST, "PATH_OUTSIDE_WORKSPACE", path=_PATH+":alias")

        single, _ = framed([("Old grid", [("single", 256, grid_payload(grid.nx, grid.ny,
                           origin=grid.origin_xy_mm, pitch=grid.pitch_xy_mm, elevations=grid.elevations,
                           colors=bytes((17, 31, 50))*grid.count))])])
        path = self.root / "原单网格.jdp"
        path.write_bytes(single)
        catalog = self.tool(_LIST, path=path.name)
        self.assertEqual(catalog["relief_count"], 1)
        self.assertFalse(self.c.document.drawing.height_grids)
        self.decline(_PREVIEW, "OBJECT_NOT_FOUND", path=path.name, source_hash=catalog["source_hash"],
                     index=1, name="缺失")
        old = self.tool("import_jdp_height_grid", path=path.name, index=0, name="旧单网格入口", z_datum_mm=0.)
        self.assertEqual(old["height_grid"]["z_basis"], DESIGN_Z)
        self.assertEqual(self.c.document.drawing.height_grids[0].elevations, grid.elevations)
