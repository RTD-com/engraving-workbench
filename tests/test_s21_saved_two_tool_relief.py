"""Confirmed v17 two-tool declarations, not cached actions or runnable jobs."""

from copy import deepcopy
from dataclasses import replace
import json
from struct import pack
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QLabel, QListWidget

from engraving import cam, relief_job, relief_process, relief_two_tools, storage
from engraving.document import TwoToolReliefOperation, WorkbenchError
from engraving.relief_two_tool_panel import SAVED_DIALOG_TITLE
import test_s18_r12_mixed_island_pair as mixed
import test_s19_relief_rectangular_keepout as geometry
import test_s20_two_tool_relief as core
import test_s20_relief_desktop as qt
import test_s21_project_mixed_recipe_pair_plan as pair_view
import test_s21_saved_rectangular_keepout_relief as old
from test_s13_machining_setup import declare
from test_s21_cam_state import attached

_PREVIEW = core._TOOL
_CONFIRM = "cam_commit_relief_process_two_tools"
_READ = "cam_read_relief_process_two_tools"
_REFRESH = "cam_refresh_relief_process_two_tools_preview"
_UPDATE = "cam_refresh_relief_process_two_tools_commit"
_FIELDS = old._ARCHIVE_FIELDS - {"keepout_work_mm"}


class SavedTwoToolReviewTests(unittest.TestCase):
    base = old.SavedRectangularKeepoutTests
    setUp = base.setUp
    install = base.install
    state = base.state
    tool = base.tool
    row = base.row
    save = base.save
    refused = base.refused

    def declare(self, grid, settings, request_id):
        common = dict(grid_id=grid.id, spec=settings, **self.c.guard())
        page = self.tool(_PREVIEW, common | {"phase": "rough", "limit": 1})
        return common | {"request_id": request_id, "plan_hash": page["plan_hash"]}, page

    def create(self, grid, settings, request_id):
        args, first = self.declare(grid, settings, request_id)
        saved = self.tool(_CONFIRM, args)
        self.assertFalse(saved["replayed"])
        return saved["operation_id"], args, first

    def read_args(self, oid, phase="rough", **extra):
        return dict(operation_id=oid, phase=phase, **self.c.guard(), **extra)

    def old_relief(self, grid, setup, mode, request):
        arguments = dict(grid_id=grid.id, spec=geometry.process(setup), **self.c.guard())
        if mode == "l":
            arguments["corner_cutout_work_mm"] = [9.875, 7.75, *setup["bounds_work_mm"][2:]]
            suffix = "_l_boundary"
        else:
            suffix = ""
        preview = self.tool("preview_relief_process" + suffix, arguments | {"limit": 2})
        return self.tool("cam_commit_relief_process" + suffix, arguments |
                         {"request_id": request, "plan_hash": preview["plan_hash"]})["operation_id"]

    def test_confirmation_undo_reorder_real_v17_reopen_and_complete_distinct_rough_finish_pages(self):
        grid, setup, _, _ = geometry.fixture(inside_high=False)
        anchor = (621_134.625, -539_847.125)
        mirrored, other, _, _ = geometry.fixture(anchor, mirrored=True, inside_high=False)
        mirrored = replace(mirrored, id="independent-mirror-native")
        self.install(grid, mirrored)
        line = self.c.create_line([4., 6.], [17., 9.], **self.c.guard())["entity_id"]
        previous = attached(self.c, line, "ordinary-planar")
        ordinary = self.old_relief(grid, setup, "rect", "ordinary-relief")
        self.c.select_entities([line])
        old_file = self.save("原工程.cad.json")
        old_bytes = old_file.read_bytes()
        self.assertEqual(json.loads(old_bytes)["schema_version"], 10)
        cases = ((grid, core.two_tools(setup)), (mirrored, core.two_tools(other)))
        created = []
        for i, (native, spec) in enumerate(cases):
            prev = self.state()
            saved, args, report = self.create(native, spec, f"explicit-review-{i}")
            self.assertEqual(self.state()[-1], prev[-1])
            self.assertEqual(self.c.document.selection, (line,))
            review = self.row(saved)
            self.assertEqual(review["kind"], relief_job.TWO_TOOL_KIND)
            self.assertTrue(review["review_only"])
            self.assertFalse(review["machine_ready"])
            self.assertIsNone(review["preview"])
            created.append((saved, args, report))
        first, second = [row[0] for row in created]
        with patch.object(self.c, "_relief_two_tool_snapshot", side_effect=AssertionError("already confirmed replay")):
            for oid, request, _ in created:
                self.assertEqual(self.tool(_CONFIRM, request)["operation_id"], oid)
                self.assertTrue(self.tool(_CONFIRM, request)["replayed"])
        self.c.undo(**self.c.guard())
        self.assertNotIn(second, [row["operation_id"] for row in self.c.cam_list(self.c.document.id)["operations"]])
        self.c.redo(**self.c.guard())
        order = [second, previous, ordinary, first]
        self.tool("cam_reorder", dict(operation_ids=order, **self.c.guard()))
        self.c.undo(**self.c.guard())
        self.c.redo(**self.c.guard())
        archive = self.save("双刀复核工程.cad.json")
        persisted = json.loads(archive.read_bytes())
        self.assertEqual(persisted["schema_version"], 17)
        self.assertEqual([item["id"] for item in persisted["cam_operations"]], order)
        for oid, args, _ in created:
            record = next(row for row in persisted["cam_operations"] if row["id"] == oid)
            self.assertEqual(set(record), _FIELDS)
            self.assertEqual(record["parameters"], args["spec"])
            self.assertEqual(record["plan_hash"], args["plan_hash"])
            self.assertEqual(record["grid_id"], args["grid_id"])
        self.assertEqual(old_file.read_bytes(), old_bytes)

        self.tool("open_project", dict(path=archive.name, **self.c.guard()))
        self.assertEqual(self.c.document.project_path.name, archive.name)
        self.assertEqual([row["operation_id"] for row in self.c.cam_list(self.c.document.id)["operations"]], order)
        self.assertTrue(all(type(row) is TwoToolReliefOperation for row in self.c.document.drawing.cam_operations
                            if row.id in (first, second)))
        before = self.state()
        for oid, request, original in created:
            read = self.read_args(oid, limit=5)
            rough = self.tool(_READ, read)
            self.assertEqual(rough["scope"], relief_job.TWO_TOOL_SAVED_SCOPE)
            self.assertNotEqual(rough["plan_hash"], rough["preview_plan_hash"])
            self.assertNotEqual(rough["preview_plan_hash"], original["plan_hash"])
            self.assertEqual(rough["phase_order"], ["rough", "finish"])
            group = (self.c.guard() | {"grid_id": request["grid_id"], "spec": request["spec"],
                     "phase": "rough", "limit": 5})
            fresh = self.tool(_PREVIEW, group)
            self.assertEqual(fresh["plan_hash"], rough["preview_plan_hash"])
            self.assertEqual(rough["phases"], fresh["phases"])
            self.assertEqual(rough["steps"], fresh["steps"])
            self.assertEqual([lane["setup"]["tool"] for lane in rough["phases"]],
                             [lane["setup"]["tool"] for lane in request["spec"]["phases"]])
            self.assertIsNone(rough["inter_phase_connection"])
            self.assertFalse(rough["stock_transition_verified"] or rough["machine_ready"] or rough["writes_files"])
            finish_args = read | {"phase": "finish", "offset": 7, "plan_hash": rough["plan_hash"]}
            finish = self.tool(_READ, finish_args)
            self.assertEqual(finish, self.c.cam_read_relief_process_two_tools(**finish_args))
            self.assertEqual(finish["steps"], self.tool(_PREVIEW, group | {"phase": "finish", "offset": 7,
                                                                         "plan_hash": fresh["plan_hash"]})["steps"])
            self.assertTrue(all(row["stage_kind"] == "finish" for row in finish["steps"]))
            self.refused(_READ, read | {"plan_hash": original["plan_hash"]}, "PREVIEW_MISMATCH")
            self.refused(_READ, read | {"offset": 2}, "PREVIEW_MISMATCH")
        self.assertEqual(self.state(), before)
        for oid in (first, second):
            self.tool("cam_delete", dict(operation_id=oid, **self.c.guard()))
        self.assertEqual(json.loads(self.save("恢复原格式.cad.json").read_bytes())["schema_version"], 10)
        self.assertEqual(old_file.read_bytes(), old_bytes)

    def test_v11_through_v16_normal_save_reopen_and_v17_mixed_archive_roundtrip(self):
        c = self.c
        authored, _, _ = mixed.fixture(self, far=False)
        rectangular = pair_view.S21MixedRecipePairPlanTests.rect_declaration(authored)
        grid, setup, keepout, _ = geometry.fixture(inside_high=False)
        self.install(grid)
        old_archives = {}

        def baseline(version):
            path = self.save(f"既有-{version}.cad.json")
            snapshot = json.loads(path.read_bytes())
            self.assertEqual(snapshot["schema_version"], version)
            old_archives[version] = path, snapshot, path.read_bytes()

        handoff = self.tool(mixed._PREPARE, rectangular | c.guard())["handoff"]
        preset = self.tool("capture_engraving_recipe_pair_preset", dict(handoff=handoff, **c.guard()))["preset"]
        draft = self.tool("store_project_recipe_pair_draft", dict(handoff=handoff, name="已有草稿",
            preset_hash=preset["preset_hash"], **c.guard()))["draft"]
        baseline(11)
        l_id = self.old_relief(grid, setup, "l", "old-L")
        baseline(12)

        def confirm(name, design):
            handoff = self.tool(mixed._PREPARE, design | c.guard())["handoff"]
            trial = self.tool(mixed._PAIR, handoff | {"limit": 1})
            return self.tool(name, dict(name="已核现有", handoff=handoff, batch_hash=trial["batch_hash"],
                                        confirmed=True, **c.guard()))["plan"]

        ordinary = confirm("confirm_project_recipe_pair_plan", rectangular)
        baseline(13)
        edges = [
            c.create_line((20., 0.), (34., 0.), **c.guard()), c.create_arc((34., 0.), (36., 2.), (34., 4.), **c.guard()),
            c.create_line((34., 4.), (20., 4.), **c.guard()), c.create_arc((20., 4.), (18., 2.), (20., 0.), **c.guard()),
        ]
        contour = dict(mode="closed_profile", compensation="outside", tool_diameter_mm=1.5, depth_mm=1.25,
                       max_stepdown_mm=.75, safety_z_mm=3., stock_bounds_mm=[-6., -7., 45., 24.], work_origin_mm=[0., 0.])
        args = dict(edges=[dict(entity_id=part["entity_id"], reverse=False) for part in edges], spec=contour,
                    setup=declare(cam.parameters(contour)), intent="profile", **c.guard())
        trial = self.tool("preview_capsule_contour_toolpath", args | {"limit": 1})
        capsule = self.tool("confirm_project_capsule_contour_plan", args | {"name": "既有四来源",
            "model_hash": trial["model_hash"], "confirmed": True})["plan"]
        baseline(14)
        self.tool("remove_project_recipe_pair_plan", dict(plan_id=ordinary["id"], name=ordinary["name"],
                                                          record_hash=ordinary["record_hash"], **c.guard()))
        mixed_plan = confirm("confirm_project_mixed_recipe_pair_plan", authored)
        baseline(15)
        original_keepout = dict(grid_id=grid.id, spec=geometry.process(setup), keepout_work_mm=keepout, **c.guard())
        result = self.tool(old._PREVIEW, original_keepout | {"limit": 1})
        keep_id = self.tool(old._CONFIRM, original_keepout | {"plan_hash": result["plan_hash"],
                                                              "request_id": "old-closed-keepout"})["operation_id"]
        baseline(16)

        for version, (path, prior, content) in old_archives.items():
            with self.subTest(version=version):
                self.tool("open_project", dict(path=path.name, **c.guard()))
                new, _, _ = self.create(grid, core.two_tools(setup), f"two-tool-in-{version}")
                saved = self.save(f"新增双刀-{version}.cad.json")
                raw = json.loads(saved.read_bytes())
                self.assertEqual(raw["schema_version"], 17)
                self.assertEqual(raw["recipe_pair_draft"], draft)
                for key in prior.keys() - {"schema_version", "cam_operations"}:
                    self.assertEqual(raw[key], prior[key])
                self.assertEqual(raw["cam_operations"][:-1], prior["cam_operations"])
                self.assertEqual(set(raw["cam_operations"][-1]), _FIELDS)
                self.tool("open_project", dict(path=saved.name, **c.guard()))
                self.assertEqual(self.tool(_READ, self.read_args(new, "finish", limit=1))["scope"], relief_job.TWO_TOOL_SAVED_SCOPE)
                self.assertEqual(self.tool("inspect_project_recipe_pair_draft", c.guard())["draft"], draft)
                if version >= 12:
                    self.assertEqual(self.tool("cam_read_relief_process_l_boundary", dict(operation_id=l_id,
                        **c.guard(), limit=1))["scope"], relief_job.L_SAVED_SCOPE)
                if version >= 14:
                    self.assertEqual(self.tool("inspect_project_capsule_contour_plan", c.guard())["plan"], capsule)
                if version >= 15:
                    self.assertEqual(self.tool("inspect_project_mixed_recipe_pair_plan", c.guard())["plan"], mixed_plan)
                if version == 16:
                    self.assertEqual(self.tool(old._READ, dict(operation_id=keep_id, **c.guard(), limit=1))["scope"],
                                     relief_job.KEEP_OUT_SAVED_SCOPE)
                self.tool("cam_delete", dict(operation_id=new, **c.guard()))
                down = self.save(f"还原-{version}.cad.json")
                self.assertEqual(json.loads(down.read_bytes()), prior)
                self.assertEqual(path.read_bytes(), content)

    def test_stale_no_partial_retry_guard_refresh_undo_and_old_readers_fail_before_output(self):
        grid, setup, _, values = geometry.fixture(inside_high=False)
        self.install(grid)
        settings = core.two_tools(setup)
        oid, args, original = self.create(grid, settings, "source-refresh")
        open_file = self.save("待重新核对.cad.json")
        content = open_file.read_bytes()

        read = self.read_args(oid)
        for method in ("cam_read_relief_process", "cam_read_relief_process_l_boundary", old._READ):
            self.refused(method, dict(operation_id=oid, **self.c.guard()), "UNSUPPORTED_OPERATION_TYPE")
        self.refused("inspect_relief_playback", dict(operation_id=oid, spec={"sample_spacing_mm":[2., 2.]},
                     **self.c.guard()), "UNSUPPORTED_OPERATION_TYPE")
        for method in ("inspect_toolpath_model", "inspect_eng_write_preflight"):
            self.refused(method, dict(operation_ids=[oid], **self.c.guard()), "UNSUPPORTED_OPERATION_TYPE")
        specification = dict(units="mm", position_tolerance_mm=0., angle_tolerance_deg=0., pairs=[
            dict(block_index=0, record_start=0, record_count=1, operation_id=oid, action_start=0, action_count=1,
                 work_frame_id=setup["frame"]["frame_id"], alignment="aligned_xyz_translation", reference_to_work_mm=[0., 0., 0.])])
        with patch("engraving.eng_reference_compare.read_reference", side_effect=AssertionError("no reference read")):
            self.refused("compare_eng_reference", dict(path="unused-reference.bin", spec=specification, **self.c.guard()),
                         "UNSUPPORTED_OPERATION_TYPE")
        self.refused("cam_commit_relief_process", args | self.c.guard(), "INVALID_RELIEF_PROCESS_SETUP")
        self.refused(_CONFIRM, args | self.c.guard() | {"request_id": "phase-not-group",
                     "plan_hash": original["phases"][0]["phase_hash"]}, "PREVIEW_MISMATCH")
        self.tool("cam_set_enabled", dict(operation_id=oid, enabled=False, **self.c.guard()))
        with patch.object(self.c, "_relief_two_tool_snapshot", side_effect=AssertionError("disabled recompute")):
            self.refused(_READ, self.read_args(oid), "DISABLED_OPERATION")
            self.refused(_REFRESH, self.read_args(oid), "DISABLED_OPERATION")
        self.c.undo(**self.c.guard())
        before_rename = self.tool(_READ, self.read_args(oid))["plan_hash"]
        self.install(replace(grid, name="非加工变更"))
        self.assertFalse(self.row(oid)["stale"])
        self.refused(_READ, self.read_args(oid, plan_hash=before_rename), "PREVIEW_MISMATCH")

        self.install()
        self.refused(_READ, self.read_args(oid), "MISSING_OPERATION_GRID")
        self.refused(_REFRESH, self.read_args(oid), "MISSING_OPERATION_GRID")
        self.assertEqual(self.row(oid)["stale_reasons"], ["MISSING_OPERATION_GRID"])
        values[4 * grid.nx + 2] -= .125
        self.install(replace(grid, elevations=pack(f"<{len(values)}f", *values)))
        self.refused(_READ, self.read_args(oid), "STALE_OPERATION")

        source = self.c._relief_two_tool_snapshot(grid.id, settings, **self.c.guard())
        rough, finish = source.phases
        last = finish.snapshot.steps[-1]
        bad = replace(last, line=replace(last.line, end_mm=(*last.line.end_mm[:2], 0.)))
        rows = (*finish.snapshot.steps[:-1], bad)
        bad_path = replace(finish.snapshot, steps=rows, plan_hash=relief_process.plan_identity(
            finish.snapshot.source, finish.snapshot.stages, rows))
        resealed = relief_two_tools.assemble(source.stock_id, source.material_id, rough,
            replace(finish, snapshot=bad_path, phase_hash=relief_two_tools.phase_identity(bad_path)))
        with patch.object(self.c, "_relief_two_tool_snapshot", return_value=resealed):
            self.refused(_REFRESH, self.read_args(oid), "PREVIEW_MISMATCH")
            self.refused(_CONFIRM, dict(grid_id=grid.id, spec=settings, plan_hash=resealed.plan_hash,
                                        request_id="resealed-bad-finish", **self.c.guard()), "PREVIEW_MISMATCH")
        candidate = self.tool(_REFRESH, self.read_args(oid, limit=1))
        self.assertTrue(candidate["would_change"])
        self.assertEqual(candidate["preview"]["phase_order"], ["rough", "finish"])
        self.assertEqual(candidate["preview"]["scope"], relief_job.TWO_TOOL_REFRESH_SCOPE)
        digest = candidate["refresh_hash"]
        page = self.tool(_REFRESH, self.read_args(oid, "finish", offset=2, limit=2, refresh_hash=digest))
        self.assertEqual(page["preview"]["phase"], "finish")
        self.assertEqual(page["preview"]["plan_hash"], digest)
        self.assertEqual(page["preview"]["phases"], candidate["preview"]["phases"])
        self.assertEqual(self.row(oid)["stale"], True)
        self.refused(_UPDATE, dict(operation_id=oid, refresh_hash=source.plan_hash, **self.c.guard()), "PREVIEW_MISMATCH")
        guarded = dict(operation_id=oid, refresh_hash=digest, **self.c.guard())
        self.assertTrue(self.tool(_UPDATE, guarded)["changed"])
        self.assertFalse(self.row(oid)["stale"])
        self.assertEqual(self.row(oid)["parameters"], settings)
        self.assertEqual(open_file.read_bytes(), content)
        self.c.undo(**self.c.guard())
        self.assertTrue(self.row(oid)["stale"])
        self.c.redo(**self.c.guard())
        self.refused(_UPDATE, guarded, "STALE_DOCUMENT")
        settled = self.tool(_REFRESH, self.read_args(oid, "finish", limit=1))
        self.assertFalse(settled["would_change"])
        before = self.state()
        self.assertFalse(self.tool(_UPDATE, dict(operation_id=oid, refresh_hash=settled["refresh_hash"],
                                                **self.c.guard()))["changed"])
        self.assertEqual(self.state(), before)
        self.assertEqual(self.c.document.drawing.cam_operations[0].request_id, args["request_id"])

    def test_native_structural_failures_and_changed_valid_declaration_cannot_reactivate(self):
        grid, setup, _, _ = geometry.fixture(inside_high=False)
        self.install(grid)
        oid, _, _ = self.create(grid, core.two_tools(setup), "archive-guard")
        path = self.save("检查归档.cad.json")
        native = json.loads(path.read_bytes())
        for label, change in (
            ("missing-typed", lambda x: x["cam_operations"].clear()),
            ("v16", lambda x: x.update(schema_version=16)),
            ("stored-motion", lambda x: x["cam_operations"][0].update(steps=[])),
            ("missing-finish", lambda x: x["cam_operations"][0]["parameters"]["phases"].pop()),
            ("wrong-order", lambda x: x["cam_operations"][0]["parameters"]["phases"].reverse()),
            ("device-field", lambda x: x["cam_operations"][0]["parameters"].update(device="unspecified")),
        ):
            bad = deepcopy(native)
            change(bad)
            target = self.workspace / f"{label}.cad.json"
            target.write_text(json.dumps(bad), encoding="utf-8")
            with self.subTest(label=label), self.assertRaises(WorkbenchError) as error:
                storage.read_project(target)
            self.assertEqual(error.exception.code, "INVALID_FILE")
        altered = deepcopy(native)
        altered["cam_operations"][0]["parameters"]["phases"][1]["setup"]["safety_z_mm"] += .125
        target = self.workspace / "声明有效但绑定不符.cad.json"
        target.write_text(json.dumps(altered), encoding="utf-8")
        self.tool("open_project", dict(path=target.name, **self.c.guard()))
        self.assertEqual(self.row(oid)["stale_reasons"], ["OPERATION_DEPENDENCIES_CHANGED"])
        self.refused(_READ, self.read_args(oid), "STALE_OPERATION")
        self.refused(_REFRESH, self.read_args(oid), "OPERATION_DEPENDENCIES_CHANGED")


class ExistingTwoToolListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt.S20ReliefDesktopTests.setUpClass()
        cls.application = qt.S20ReliefDesktopTests.application

    setUp = qt.S20ReliefDesktopTests.setUp
    close_window = qt.S20ReliefDesktopTests.close_window
    install = qt.S20ReliefDesktopTests.install
    action = qt.S20ReliefDesktopTests.action
    document_state = qt.S20ReliefDesktopTests.document_state

    def test_existing_operation_menu_labels_review_only_and_does_not_open_old_path_view(self):
        grid, setup, _, _ = geometry.fixture(inside_high=False)
        self.install(grid)
        request = dict(grid_id=grid.id, spec=core.two_tools(setup), **self.c.guard())
        page = self.c.preview_relief_process_two_tools(**request, phase="rough", limit=1)
        oid = self.c.cam_commit_relief_process_two_tools(**request, plan_hash=page["plan_hash"],
                                                       request_id="read-only-label")["operation_id"]
        before = self.document_state()
        self.action("启用或停用工序…").trigger()
        dialog = self.window._operation_form
        item = dialog.findChild(QListWidget, "camEnabledOperations").item(0)
        self.assertIn("浮雕双刀离线复核", item.text())
        self.assertEqual(item.toolTip(), oid)
        dialog.reject()

        def choose(_owner, _title, _label, choices, **_):
            self.assertIn("浮雕双刀离线复核", choices[0])
            return choices[0], True

        with (patch("engraving.desktop.QInputDialog.getItem", side_effect=choose),
              patch.object(self.window, "_make_cam_panel", side_effect=AssertionError("not a planar operation"))):
            self.action("查看保存的工序…").trigger()
        saved = self.window._operation_form
        self.assertEqual(saved.windowTitle(), SAVED_DIALOG_TITLE)
        self.assertEqual(saved.findChild(QLabel, "reliefTwoToolOperationId").text(), oid)
        saved.reject()
        self.assertEqual(self.document_state(), before)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
