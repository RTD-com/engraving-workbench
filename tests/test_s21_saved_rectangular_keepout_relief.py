"""A real v16 keep-out recipe, read/recomputed from its original native grid, never cached motion."""

from copy import deepcopy
from dataclasses import replace
import json
from struct import pack, unpack
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtWidgets import QListWidget

from engraving import cam, relief_job, relief_process, storage
from engraving.commands import Commands
from engraving.document import KeepoutReliefOperation, LReliefOperation, ReliefOperation, WorkbenchError
from engraving.relief_process_panel import SAVED_KEEPOUT_TITLE
from test_s19_relief_rectangular_keepout import fixture, process
from test_s21_cam_state import attached
from test_s13_machining_setup import declare
import test_s18_r12_l_recipe_pair as registered
import test_s18_r12_mixed_island_pair as mixed
import test_s21_project_mixed_recipe_pair_plan as old_pair
import test_s20_relief_desktop as qt


_PREVIEW = "preview_relief_process_rectangular_keepout"
_CONFIRM = "cam_commit_relief_process_rectangular_keepout"
_READ = "cam_read_relief_process_rectangular_keepout"
_REVIEW = "cam_refresh_relief_process_rectangular_keepout_preview"
_UPDATE = "cam_refresh_relief_process_rectangular_keepout_commit"
_ARCHIVE_FIELDS = {"id", "request_id", "plan_hash", "source_hash", "parameters", "enabled",
                   "dependency_hash", "kind", "grid_id", "request_hash", "keepout_work_mm"}
_SCOPE = "offline_saved_relief_rectangular_keepout_process_preview"


class SavedRectangularKeepoutTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool

    def state(self):
        doc = self.c.document
        return (self.c.get_document(), doc.drawing, doc.selection, doc.selection_epoch, doc._index, tuple(doc._history),
                {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def install(self, *grids):
        self.c.document.edit(replace(self.c.document.drawing, height_grids=grids))

    def guard(self, op, **fields):
        return dict(operation_id=op, **self.c.guard(), **fields)

    def refused(self, name, arguments, expect):
        prior = self.state()
        error = self.tool(name, arguments, error=True)
        self.assertEqual(error["code"], expect, error)
        self.assertNotIn("steps", error)
        self.assertEqual(self.state(), prior)

    def row(self, oid):
        return self.tool("cam_get", dict(document_id=self.c.document.id, operation_id=oid))

    def create_args(self, grid, setup, keepout, key):
        query = dict(grid_id=grid.id, spec=process(setup), keepout_work_mm=keepout, **self.c.guard())
        preview = self.tool(_PREVIEW, query | {"limit": 2})
        return query | {"plan_hash": preview["plan_hash"], "request_id": key}

    def create(self, grid, setup, keepout, key):
        args = self.create_args(grid, setup, keepout, key)
        before_files = self.state()[-1]
        op = self.tool(_CONFIRM, args)
        self.assertFalse(op["replayed"])
        self.assertEqual(self.state()[-1],before_files)
        return op["operation_id"], args

    def save(self, name):
        self.tool("save_project_as", self.c.guard() | {"path": name})
        return self.workspace / name

    def test_true_near_far_saved_active_order_read_current_and_reopen_without_old_motion(self):
        c = self.c
        near, setup, rect, _ = fixture(inside_high=False)
        far, far_setup, far_rect, _ = fixture((623_141.125,-488_221.75), mirrored=True)
        far = replace(far,id="far-mirrored-grid")
        self.install(near,far)
        design_id = c.create_line([5.,6.],[7.,9.],**c.guard())["entity_id"]
        planar = attached(c, design_id, "legacy-planar")
        legacy = dict(grid_id=near.id,spec=process(setup),**c.guard(),limit=2)
        genuine = self.tool("preview_relief_process",legacy)
        old = self.tool("cam_commit_relief_process", {k:v for k,v in legacy.items() if k!="limit"} |
                        {"request_id":"legacy-rectangle","plan_hash":genuine["plan_hash"]})["operation_id"]
        old_l_corner = [9.875,7.75,*setup["bounds_work_mm"][2:]]
        legacy_l = dict(grid_id=near.id,spec=process(setup),corner_cutout_work_mm=old_l_corner,**c.guard())
        l_page = self.tool("preview_relief_process_l_boundary",legacy_l | {"limit":2})
        prior_l = self.tool("cam_commit_relief_process_l_boundary",legacy_l |
                            {"request_id":"legacy-L","plan_hash":l_page["plan_hash"]})["operation_id"]
        old_path = self.save("旧格式.cad.json")
        old_bytes = old_path.read_bytes()
        self.assertEqual(json.loads(old_bytes)["schema_version"],12)
        one, request = self.create(near,setup,rect,"new-near")
        two, _ = self.create(far,far_setup,far_rect,"new-far")
        self.assertTrue(self.tool(_CONFIRM,request)["replayed"])
        self.assertEqual(self.tool(_CONFIRM,request)["operation_id"],one)
        self.refused(_CONFIRM,request | c.guard() | {"keepout_work_mm":[rect[0]+.25,*rect[1:]]},"REQUEST_CONFLICT")
        self.refused(_CONFIRM,request | c.guard() | {"request_id":"foreign-preview","plan_hash":genuine["plan_hash"]},
                     "PREVIEW_MISMATCH")
        self.refused(_CONFIRM,request | c.guard() | {"request_id":"legacy-rectangle"},"REQUEST_CONFLICT")
        c.select_entities([design_id])
        target = [one,planar,prior_l,two,old]
        self.tool("cam_reorder",dict(operation_ids=target,**c.guard()))

        saved_pages = {}
        for oid, g, cfg, box in ((one,near,setup,rect),(two,far,far_setup,far_rect)):
            current = self.tool(_PREVIEW,dict(grid_id=g.id,spec=process(cfg),keepout_work_mm=box,**c.guard(),limit=5))
            page = self.tool(_READ,self.guard(oid,limit=5))
            self.assertEqual(page,c.cam_read_relief_process_rectangular_keepout(**self.guard(oid,limit=5)))
            self.assertEqual(page["scope"],_SCOPE)
            self.assertEqual(page["operation_id"],oid)
            self.assertEqual(page["preview_plan_hash"],current["plan_hash"])
            self.assertNotEqual(page["plan_hash"],current["plan_hash"])
            self.assertEqual(page["source_plan_hash"],current["source_plan_hash"])
            self.assertEqual(page["source_keepout_witness_action_indices"],current["source_keepout_witness_action_indices"])
            self.assertEqual(page["setup"]["keepout_work_mm"],box)
            self.assertEqual(page["steps"],current["steps"])
            self.assertFalse(any(page[k] for k in ("writes_files","machine_ready","coverage_verified","physical_verified")))
            self.assertEqual(self.row(oid)["kind"],relief_job.KEEP_OUT_KIND)
            self.assertIsNone(self.row(oid)["preview"])
            # A later, real finish action is re-evaluated, not stored or read from an older path.
            final_index = page["stages"][-1]["layers"][-1]["first_step_index"]
            final = self.tool(_READ,self.guard(oid,offset=final_index+4,limit=9,plan_hash=page["plan_hash"]))
            self.assertEqual({row["stage_kind"] for row in final["steps"]},{"finish"})
            self.assertEqual(final["steps"],self.tool(_PREVIEW,
                dict(grid_id=g.id,spec=process(cfg),keepout_work_mm=box,**c.guard(),
                     offset=final_index+4,limit=9,plan_hash=current["plan_hash"]))["steps"])
            saved_pages[oid] = page
        self.refused(_READ,self.guard(two,offset=3,plan_hash=saved_pages[one]["plan_hash"]),"PREVIEW_MISMATCH")
        self.refused(_READ,self.guard(two,offset=3,plan_hash=saved_pages[two]["preview_plan_hash"]),"PREVIEW_MISMATCH")
        self.refused(_READ,self.guard(two,offset=3),"PREVIEW_MISMATCH")

        # Endpoint families, including the legacy diagnostics and both playbacks, must not consume this new type.
        with patch.object(c,"_relief_process_keepout_snapshot",side_effect=AssertionError("old reader must not solve")):
            for legacy_name in ("cam_read_relief_process","cam_read_relief_process_l_boundary",
                                "cam_refresh_relief_process_preview","cam_refresh_relief_process_l_boundary_preview"):
                self.refused(legacy_name,self.guard(two),"UNSUPPORTED_OPERATION_TYPE")
            for legacy_name in ("inspect_relief_playback","inspect_relief_playback_l_boundary"):
                self.refused(legacy_name,self.guard(two,spec={"sample_spacing_mm":[1.,1.]}),"UNSUPPORTED_OPERATION_TYPE")
            for legacy_name in ("inspect_toolpath_model","inspect_eng_write_preflight"):
                self.refused(legacy_name,c.guard() | {"operation_ids":[planar,two]},"UNSUPPORTED_OPERATION_TYPE")
            self.assertIn("UNSUPPORTED_OPERATION_TYPE",self.tool("cam_check_setup",c.guard())["blocker_codes"])
        for oid in (old,prior_l,planar):
            self.refused(_READ,self.guard(oid),"UNSUPPORTED_OPERATION_TYPE")
            self.refused(_REVIEW,self.guard(oid),"UNSUPPORTED_OPERATION_TYPE")
        self.assertEqual(self.tool("cam_read_relief_process",self.guard(old,limit=1))["scope"],relief_job.SAVED_SCOPE)
        self.assertEqual(self.tool("cam_read_relief_process_l_boundary",self.guard(prior_l,limit=1))["scope"],
                         relief_job.L_SAVED_SCOPE)
        self.tool("cam_set_enabled",self.guard(two,enabled=False))
        self.tool("undo",c.guard())
        self.assertTrue(self.row(two)["enabled"])
        self.tool("redo",c.guard())
        self.refused(_READ,self.guard(two),"DISABLED_OPERATION")

        archive = self.save("保留框混合.cad.json")
        raw = archive.read_bytes()
        self.assertEqual(old_path.read_bytes(),old_bytes)
        native = json.loads(raw)
        self.assertEqual(native["schema_version"],16)
        self.assertEqual([row["id"] for row in native["cam_operations"]],target)
        for row in (native["cam_operations"][0],native["cam_operations"][3]):
            self.assertEqual(set(row),_ARCHIVE_FIELDS)
            self.assertEqual(row["kind"],relief_job.KEEP_OUT_KIND)
            self.assertFalse({"steps","witnesses","motion","stage_layers","device"} & row["parameters"].keys())
        self.assertIs(type(storage.read_project(archive).cam_operations[0]),KeepoutReliefOperation)
        old_page_guard = self.guard(one,offset=3,plan_hash=saved_pages[one]["plan_hash"])
        self.tool("open_project",c.guard() | {"path":archive.name})
        self.assertIs(type(c.document.drawing.cam_operations[2]),LReliefOperation)
        self.assertIs(type(c.document.drawing.cam_operations[-1]),ReliefOperation)

        self.refused(_READ,old_page_guard,"STALE_DOCUMENT")
        self.refused(_READ,old_page_guard | c.guard(),"PREVIEW_MISMATCH")
        reopened = self.tool(_READ,self.guard(one,limit=5))
        self.assertEqual(reopened["steps"],saved_pages[one]["steps"])
        self.assertNotEqual(reopened["plan_hash"],saved_pages[one]["plan_hash"])
        self.refused(_READ,self.guard(two),"DISABLED_OPERATION")
        self.assertEqual(archive.read_bytes(),raw)
        for oid in (one,two):
            self.tool("cam_delete",self.guard(oid))
        again = self.save("降回旧格式.cad.json")
        self.assertEqual(json.loads(again.read_bytes())["schema_version"],12)

    def test_exact_restore_confirmation_bad_grid_wrong_mask_and_late_forged_stage_do_not_replace(self):
        c = self.c
        grid, setup, keepout, _ = fixture()
        self.install(grid)
        oid, creation = self.create(grid,setup,keepout,"restore-within-real-source")
        native = c.document.drawing.cam_operations[0]
        self.assertEqual(self.tool(_REVIEW,self.guard(oid))["would_change"],False)
        renamed = replace(grid,name="仅更新显示名称")
        self.install(renamed)
        self.assertFalse(self.row(oid)["stale"])
        # Deterministically raise one reachable valid sample in the original native grid.
        values = list(unpack(f"<{grid.nx*grid.ny}f",grid.elevations))
        values[2+4*grid.nx] += .125
        edited = replace(renamed,elevations=pack(f"<{len(values)}f",*values))
        self.install(edited)
        self.assertEqual(self.row(oid)["stale_reasons"],["OPERATION_GRID_CHANGED"])
        self.refused(_READ,self.guard(oid),"STALE_OPERATION")
        self.tool("cam_set_enabled",self.guard(oid,enabled=False))
        with patch.object(c,"_relief_process_keepout_snapshot",side_effect=AssertionError("disabled should not solve")):
            self.refused(_REVIEW,self.guard(oid),"DISABLED_OPERATION")
        self.tool("cam_set_enabled",self.guard(oid,enabled=True))
        self.refused(_READ,self.guard(oid),"STALE_OPERATION")
        reviewed = self.tool(_REVIEW,self.guard(oid))
        self.assertTrue(reviewed["would_change"])
        self.assertEqual(reviewed["preview"]["setup"]["keepout_work_mm"],keepout)
        self.refused(_UPDATE,self.guard(oid,refresh_hash=reviewed["preview"]["plan_hash"]),"PREVIEW_MISMATCH")
        with self.assertRaises(ToolError):
            self.tool(_REVIEW,self.guard(oid,keepout_work_mm=[keepout[0]+.125,*keepout[1:]]))
        with self.assertRaises(ToolError):
            self.tool(_UPDATE,self.guard(oid,refresh_hash=reviewed["refresh_hash"],spec=process(setup)))
        bad, _, _, _ = fixture(late_bad=True)
        self.install(bad)
        self.refused(_REVIEW,self.guard(oid),"RELIEF_FINISHING_Z_RANGE")
        self.refused(_UPDATE,self.guard(oid,refresh_hash=reviewed["refresh_hash"]),"RELIEF_FINISHING_Z_RANGE")
        self.assertEqual(c.document.drawing.cam_operations[0],native)
        self.install(edited)
        self.refused(_UPDATE,self.guard(oid,refresh_hash=reviewed["refresh_hash"]),"PREVIEW_MISMATCH")
        correct = self.tool(_REVIEW,self.guard(oid))
        real = c._relief_process_keepout_snapshot(grid.id,process(setup),keepout,**c.guard())
        last = real.steps[-1]
        z = last.line.start_mm[2]
        malformed = replace(real,steps=(*real.steps[:-1],replace(last,line=replace(last.line,
                            start_mm=(*last.line.start_mm[:2],z+.125)))))
        malformed = replace(malformed,plan_hash=relief_process.plan_identity(malformed.source,malformed.stages,malformed.steps))
        with patch.object(c,"_relief_process_keepout_snapshot",return_value=malformed):
            self.refused(_UPDATE,self.guard(oid,refresh_hash=malformed.plan_hash),"PREVIEW_MISMATCH")
            self.refused(_REVIEW,self.guard(oid),"PREVIEW_MISMATCH")
            fresh_create = self.create_args(grid,setup,keepout,"no-forged-new")
            self.refused(_CONFIRM,fresh_create,"PREVIEW_MISMATCH")
        original_files = self.state()[-1]
        self.assertTrue(self.tool(_UPDATE,self.guard(oid,refresh_hash=correct["refresh_hash"]))["changed"])
        updated = c.document.drawing.cam_operations[0]
        self.assertEqual(replace(updated,source_hash=native.source_hash),native)
        self.assertEqual(self.state()[-1],original_files)
        self.assertTrue(self.tool(_CONFIRM,creation)["replayed"])
        self.assertTrue(self.tool(_READ,self.guard(oid,limit=1))["steps"])
        self.tool("undo",c.guard())
        self.refused(_READ,self.guard(oid),"STALE_OPERATION")
        self.tool("redo",c.guard())
        self.assertFalse(self.row(oid)["stale"])
        self.install()
        self.assertEqual(self.row(oid)["stale_reasons"],["MISSING_OPERATION_GRID"])
        self.refused(_READ,self.guard(oid),"MISSING_OPERATION_GRID")
        self.refused(_REVIEW,self.guard(oid),"MISSING_OPERATION_GRID")
        self.save("缺原网格仍可存声明.cad.json")

    def test_v16_strict_archive_with_older_and_typed_mixed_plan_both_keep_their_scope(self):
        for use_mixed in (False,True):
            with self.subTest(mixed=use_mixed):
                self.c = Commands()
                c = self.c
                design, _, _ = mixed.fixture(self,far=use_mixed)
                if not use_mixed:
                    design = old_pair.S21MixedRecipePairPlanTests.rect_declaration(design)
                handoff = self.tool(mixed._PREPARE,design | c.guard())["handoff"]
                preview = self.tool(mixed._PAIR,handoff | {"limit":3})
                confirm = "confirm_project_mixed_recipe_pair_plan" if use_mixed else "confirm_project_recipe_pair_plan"
                inspect = "inspect_project_mixed_recipe_pair_plan" if use_mixed else "inspect_project_recipe_pair_plan"
                declared = self.tool(confirm,dict(name="既有方案",handoff=handoff,batch_hash=preview["batch_hash"],
                                                  confirmed=True,**c.guard()))["plan"]
                other_slot = None
                if use_mixed:
                    # Four newly made native objects, not an import that replaces the pair.
                    original = [
                        c.create_line((20,0),(34,0),**c.guard()),
                        c.create_arc((34,0),(36,2),(34,4),**c.guard()),
                        c.create_line((34,4),(20,4),**c.guard()),
                        c.create_arc((20,4),(18,2),(20,0),**c.guard()),
                    ]
                    edges = [dict(entity_id=row["entity_id"],reverse=False) for row in original]
                    spec = dict(mode="closed_profile",compensation="outside",tool_diameter_mm=1.5,depth_mm=1.25,
                                max_stepdown_mm=.75,safety_z_mm=3.,stock_bounds_mm=[-6.,-7.,45.,24.],work_origin_mm=[0.,0.])
                    cap_args = dict(edges=edges,spec=spec,setup=declare(cam.parameters(spec)),intent="profile",**c.guard())
                    contour = self.tool("preview_capsule_contour_toolpath",cap_args|{"limit":1})
                    other_slot = self.tool("confirm_project_capsule_contour_plan",cap_args |
                                          dict(name="既有长圆",model_hash=contour["model_hash"],confirmed=True))["plan"]
                else:
                    rebound = self.tool(mixed._PREPARE,design | c.guard())["handoff"]
                    preset = self.tool("capture_engraving_recipe_pair_preset",dict(handoff=rebound,**c.guard()))["preset"]
                    other_slot = self.tool("store_project_recipe_pair_draft",dict(
                        handoff=rebound,name="既有输入草稿",preset_hash=preset["preset_hash"],**c.guard()))["draft"]
                key = "capsule_contour_plan" if use_mixed else "recipe_pair_draft"
                previously = self.save(f"legacy-pair-{use_mixed}.cad.json")
                old_bytes = previously.read_bytes()
                self.assertEqual(json.loads(old_bytes)["schema_version"],15 if use_mixed else 13)
                grid, setup, keepout, _ = fixture()
                self.install(grid)
                op, _ = self.create(grid,setup,keepout,"keepout-with-old-pair")
                archive = self.save(f"keepout-pair-{use_mixed}.cad.json")
                raw = json.loads(archive.read_bytes())
                self.assertEqual(raw["schema_version"],16)
                self.assertEqual(raw["recipe_pair_plan"],declared)
                self.assertEqual(raw[key],other_slot)
                self.tool("open_project",c.guard() | {"path":archive.name})
                self.assertEqual(self.tool(inspect,c.guard())["plan"],declared)
                if use_mixed:
                    self.assertEqual(self.tool("inspect_project_capsule_contour_plan",c.guard())["plan"],other_slot)
                else:
                    self.assertEqual(self.tool("inspect_project_recipe_pair_draft",c.guard())["draft"],other_slot)
                self.assertEqual(self.tool(_READ,self.guard(op,limit=1))["scope"],_SCOPE)
                self.assertEqual(previously.read_bytes(),old_bytes)

                if not use_mixed:
                    for label, mutation in (
                        ("without-typed-row",lambda x:x["cam_operations"].clear()),
                        ("older-schema",lambda x:x.update(schema_version=13)),
                        ("cached-action",lambda x:x["cam_operations"][0].update(steps=[])),
                        ("missing-mask",lambda x:x["cam_operations"][0].pop("keepout_work_mm")),
                        ("bad-mask",lambda x:x["cam_operations"][0].update(keepout_work_mm=[True,1.,8.,3.])),
                        ("touching-mask",lambda x:x["cam_operations"][0].update(keepout_work_mm=[-1.75,1.,8.,3.])),
                        ("unknown-plan-variant",lambda x:x["recipe_pair_plan"].update(variant="unrecognized")),
                    ):
                        broken = deepcopy(raw)
                        mutation(broken)
                        target = self.workspace / f"{label}.cad.json"
                        target.write_text(json.dumps(broken),encoding="utf-8")
                        with self.subTest(archive=label), self.assertRaises(WorkbenchError) as error:
                            storage.read_project(target)
                        self.assertEqual(error.exception.code,"INVALID_FILE")

                    for field in ("keepout_work_mm","parameters"):
                        changed = deepcopy(raw)
                        row = changed["cam_operations"][0]
                        if field == "keepout_work_mm":
                            row[field][0] += .25
                        else:
                            row[field]["stages"][0]["allowance_mm"] += .0625
                        target = self.workspace / f"changed-{field}.cad.json"
                        target.write_text(json.dumps(changed),encoding="utf-8")
                        self.tool("open_project",c.guard() | {"path":target.name})
                        self.assertEqual(self.row(op)["stale_reasons"],["OPERATION_DEPENDENCIES_CHANGED"])
                        self.refused(_READ,self.guard(op),"STALE_OPERATION")
                        self.refused(_REVIEW,self.guard(op),"OPERATION_DEPENDENCIES_CHANGED")


class SavedKeepoutExistingListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt.S20ReliefDesktopTests.setUpClass()
        cls.application = qt.S20ReliefDesktopTests.application

    setUp = qt.S20ReliefDesktopTests.setUp
    close_window = qt.S20ReliefDesktopTests.close_window
    install = qt.S20ReliefDesktopTests.install
    action = qt.S20ReliefDesktopTests.action

    def test_existing_list_labels_new_kind_and_refuses_to_open_wrong_preview(self):
        grid, setup, keepout, _ = fixture()
        self.install(grid)
        c = self.c
        spec = process(setup)
        trial = c.preview_relief_process_rectangular_keepout(grid.id,spec,keepout,**c.guard(),limit=1)
        oid = c.cam_commit_relief_process_rectangular_keepout(grid.id,spec,keepout,**c.guard(),
            plan_hash=trial["plan_hash"],request_id="existing-desktop-read-only")["operation_id"]
        before = c.document.drawing
        self.action("启用或停用工序…").trigger()
        dialog = self.window._operation_form
        listing = dialog.findChild(QListWidget,"camEnabledOperations")
        self.assertIn("矩形保留框浮雕粗精配方",listing.item(0).text())
        self.assertEqual(listing.item(0).toolTip(),oid)
        dialog.reject()

        def pick(_owner,_title,_label,choices,**_kwargs):
            self.assertIn("矩形保留框浮雕粗精配方",choices[0])
            return choices[0],True

        with (patch("engraving.desktop.QInputDialog.getItem",side_effect=pick),
              patch.object(c,"_read_saved_relief_snapshot",wraps=c._read_saved_relief_snapshot) as read,
              patch.object(self.window,"_make_cam_panel",side_effect=AssertionError("not a planar CAM row"))):
            self.action("查看保存的工序…").trigger()
            read.assert_called_once_with(oid, **c.guard(), expected_type=KeepoutReliefOperation)
        self.assertEqual(self.window._operation_form.windowTitle(), SAVED_KEEPOUT_TITLE)
        self.assertEqual(c.document.drawing,before)
        self.assertEqual(self.window.canvas._cam_paths,())
        self.assertEqual(list(self.root.iterdir()),[])


if __name__ == "__main__":
    unittest.main()
