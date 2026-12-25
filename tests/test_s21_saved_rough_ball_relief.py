"""Version 20 confirmed independent flat/ball declarations, with real registered replay."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

from engraving import relief_job, relief_rough_ball, storage
from engraving.document import RoughBallReliefOperation, WorkbenchError
import test_s19_relief_ball_finishing as ball
import test_s20_relief_rough_ball as trial
import test_s20_two_tool_relief as old_flat
import test_s21_project_split_convex_recipe_pair_plan as v19
import test_s21_saved_two_tool_relief as legacy

_PREVIEW = trial._ENTRY
_COMMIT = "cam_commit_relief_process_rough_ball_finish"
_READ = "cam_read_relief_process_rough_ball_finish"
_REFRESH = "cam_refresh_relief_process_rough_ball_finish_preview"
_UPDATE = "cam_refresh_relief_process_rough_ball_finish_commit"


class SavedRoughBallTests(unittest.TestCase):
    base = legacy.SavedTwoToolReviewTests
    setUp, tool, row, state, save, install = base.setUp, base.tool, base.row, base.state, base.save, base.install
    reopened = v19.ProjectSplitConvexRecipePairPlanTests
    fixture, prepare, declaration = reopened.fixture, reopened.prepare, reopened.declaration

    def reject(self, name, args, code):
        original = self.state()
        error = self.tool(name, args, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertTrue({"steps", "preview", "phases", "operation_id", "refresh_hash", "plan_hash"}.isdisjoint(error), error)
        self.assertEqual(self.state(), original)

    def args(self, grid, setup):
        return self.c.guard() | dict(grid_id=grid.id, spec=trial.spec_pair(setup))

    def create(self, grid, setup, label):
        args = self.args(grid, setup)
        first = self.tool(_PREVIEW, args | dict(phase="rough", limit=2))
        request = args | dict(request_id=label, plan_hash=first["plan_hash"])
        with patch.object(storage, "save_project", side_effect=AssertionError("ordinary project save is separate")):
            created = self.tool(_COMMIT, request)
        self.assertFalse(created["replayed"])
        return created["operation_id"], request

    def read(self, op, phase="rough", **fields):
        return self.c.guard() | dict(operation_id=op, phase=phase, **fields)

    def test_new_native_version_reopen_with_existing_v19_and_v17_and_true_phases(self):
        configs, other = self.declaration()
        request, _ = self.reopened.trial(self, configs)
        old_pair = self.tool(v19._CONFIRM, request)["plan"]
        grid, setup = ball.fixture()
        far, far_setup = ball.fixture(ball._FAR, mirrored=True, crest=True)
        far = replace(far, id="native-ball-mirror")
        self.install(grid, far)

        old_args = self.c.guard() | dict(grid_id=grid.id, spec=old_flat.two_tools(
            setup | {"tool": setup["tool"] | {"kind": "flat_end"}}))
        old_trial = self.tool(old_flat._TOOL, old_args | dict(phase="finish", limit=1))
        old_id = self.tool(legacy._CONFIRM, old_args | dict(
            request_id="existing-v17", plan_hash=old_trial["plan_hash"]))["operation_id"]
        prior = self.save("既有图纸和双平底.cad.json")
        old_bytes = prior.read_bytes()
        unchanged = json.loads(old_bytes)
        self.assertEqual(unchanged["schema_version"], 19)

        one, args = self.create(grid, setup, "explicit-mixed-near")
        files = self.state()[-1]
        two, far_args = self.create(far, far_setup, "explicit-mixed-far")
        self.assertEqual(self.state()[-1], files)
        with patch.object(self.c, "_relief_rough_ball_snapshot", side_effect=AssertionError("same request is only replayed")):
            self.assertEqual(self.tool(_COMMIT, args), dict(operation_id=one, revision=self.c.document.revision, replayed=True))
            self.reject(_COMMIT, args | {"plan_hash": "9"*64}, "REQUEST_CONFLICT")
        self.c.undo(**self.c.guard())
        self.reject(_READ, self.read(two), "UNKNOWN_OPERATION")
        self.c.redo(**self.c.guard())
        order = [two, old_id, one]
        self.tool("cam_reorder", self.c.guard() | dict(operation_ids=order))
        self.assertIn(other, self.c.document.selection)
        archive = self.save("平粗球精工程.cad.json")
        payload = json.loads(archive.read_bytes())
        self.assertEqual(payload["schema_version"], 20)
        for field in unchanged.keys() - {"schema_version", "cam_operations"}:
            self.assertEqual(payload[field], unchanged[field])
        self.assertEqual(payload["cam_operations"][1], unchanged["cam_operations"][0])
        self.assertEqual([row["id"] for row in payload["cam_operations"]], order)
        for stored, declared in zip(payload["cam_operations"][::2], (far_args, args), strict=True):
            self.assertEqual(set(stored), legacy._FIELDS)
            self.assertEqual(stored["kind"], relief_job.ROUGH_BALL_KIND)
            self.assertEqual(stored["parameters"], declared["spec"])
            self.assertEqual(stored["plan_hash"], declared["plan_hash"])
            self.assertEqual(stored["grid_id"], declared["grid_id"])

        self.tool("open_project", self.c.guard() | dict(path=archive.name))
        self.assertEqual(self.tool(v19._INSPECT, self.c.guard())["plan"], old_pair)
        self.assertEqual(self.tool(legacy._READ, self.read(old_id, "finish", limit=1))["scope"],
                         relief_job.TWO_TOOL_SAVED_SCOPE)
        self.reject(_READ, self.read(old_id), "UNSUPPORTED_OPERATION_TYPE")
        self.reject(legacy._READ, self.read(one), "UNSUPPORTED_OPERATION_TYPE")
        for oid, native, original in ((one, grid, args), (two, far, far_args)):
            with self.subTest(oid=oid):
                record = next(row for row in self.c.document.drawing.cam_operations if row.id == oid)
                self.assertIs(type(record), RoughBallReliefOperation)
                self.assertEqual(self.row(oid)["kind"], relief_job.ROUGH_BALL_KIND)
                self.assertFalse(self.row(oid)["machine_ready"])
                self.assertIsNone(self.row(oid)["preview"])
                self.assertEqual(self.row(oid)["grid_id"], native.id)
                r = self.tool(_READ, self.read(oid, limit=4))
                f_args = self.read(oid, "finish", limit=100, plan_hash=r["plan_hash"])
                f = self.tool(_READ, f_args)
                self.assertEqual(f, self.c.cam_read_relief_process_rough_ball_finish(**f_args))
                self.assertEqual((r["scope"], f["scope"]), (relief_job.ROUGH_BALL_SAVED_SCOPE,)*2)
                self.assertTrue(r["review_only"] and f["review_only"])
                self.assertEqual((r["phase"], f["phase"]), ("rough", "finish"))
                self.assertEqual(r["phase_order"], ["rough", "finish"])
                self.assertEqual(f["phases"][1]["stepdown_basis"], "unmodified_stock_top_no_cross_tool_credit")
                self.assertTrue(any(row["motion"] == "cut" and row["start_mm"][2] != row["end_mm"][2]
                                    and row["ball_tip_floor_mm"] is not None for row in f["steps"]))
                current = self.c.guard() | dict(grid_id=native.id, spec=original["spec"])
                for report in (r, f):
                    direct = self.tool(_PREVIEW, current | dict(phase=report["phase"], limit=4 if report is r else 100))
                    self.assertEqual((report["preview_plan_hash"], report["phases"], report["steps"]),
                                     (direct["plan_hash"], direct["phases"], direct["steps"]))
                    self.assertFalse(any(report[k] for k in (
                        "supports_save", "supports_export", "can_write_eng", "stock_transition_verified", "tool_change_planned")))
                    self.assertNotEqual(report["plan_hash"], direct["plan_hash"])
                page = self.tool(_READ, self.read(oid, offset=4, limit=4, plan_hash=r["plan_hash"]))
                self.assertEqual([row["index"] for row in page["steps"]], list(range(4, 8)))
                self.reject(_READ, self.read(oid, offset=4), "PREVIEW_MISMATCH")
                self.reject(_READ, self.read(oid, plan_hash=r["preview_plan_hash"]), "PREVIEW_MISMATCH")
        for oid in (one, two):
            self.tool("cam_delete", self.c.guard() | dict(operation_id=oid))
        self.assertEqual(json.loads(self.save("降回原版.cad.json").read_bytes()), unchanged)
        self.assertEqual(prior.read_bytes(), old_bytes)

    def test_refresh_state_stale_alias_and_late_finish_no_partial(self):
        grid, setup = ball.fixture(crest=True)
        self.install(grid)
        request = self.args(grid, setup)
        actual = self.tool(_PREVIEW, request | dict(phase="finish", limit=2))
        self.reject(_COMMIT, request | dict(request_id="wrong-scope", plan_hash=actual["phases"][0]["phase_hash"]),
                    "PREVIEW_MISMATCH")
        op, original = self.create(grid, setup, "ready")
        archive = self.save("原组.cad.json")
        data = archive.read_bytes()
        self.tool("cam_set_enabled", self.c.guard() | dict(operation_id=op, enabled=False))
        with patch.object(self.c, "_relief_rough_ball_snapshot", side_effect=AssertionError("disabled no calculate")):
            for name in (_READ, _REFRESH):
                self.reject(name, self.read(op), "DISABLED_OPERATION")
        self.c.undo(**self.c.guard())
        original_page = self.tool(_READ, self.read(op, limit=1))
        self.install(replace(grid, name="仅修改显示名"))
        self.assertFalse(self.row(op)["stale"])
        self.reject(_READ, self.read(op, plan_hash=original_page["plan_hash"]), "PREVIEW_MISMATCH")
        self.install()
        for name in (_READ, _REFRESH):
            self.reject(name, self.read(op), "MISSING_OPERATION_GRID")
        self.install(replace(grid, z_datum_mm=grid.z_datum_mm + .25))
        self.assertEqual(self.row(op)["stale_reasons"], ["OPERATION_GRID_CHANGED"])
        self.reject(_READ, self.read(op), "STALE_OPERATION")
        candidate = self.tool(_REFRESH, self.read(op, "rough", limit=2))
        self.assertTrue(candidate["would_change"])
        token = candidate["refresh_hash"]
        self.assertEqual(candidate["preview"]["scope"], relief_job.ROUGH_BALL_REFRESH_SCOPE)
        finish = self.tool(_REFRESH, self.read(op, "finish", offset=2, refresh_hash=token, limit=2))
        self.assertEqual(finish["preview"]["phase"], "finish")
        self.assertEqual(finish["refresh_hash"], token)
        self.reject(_REFRESH, self.read(op, "rough", refresh_hash=candidate["preview"]["preview_plan_hash"]),
                    "PREVIEW_MISMATCH")
        update = self.c.guard() | dict(operation_id=op, refresh_hash=token)
        source = self.c._relief_rough_ball_snapshot(grid.id, original["spec"], **self.c.guard())
        rough, ball_stage = source.operands
        tail = ball_stage.ball.path.steps[-1]
        invalid = replace(tail, end_mm=(tail.end_mm[0]+1., *tail.end_mm[1:]))
        broken = replace(ball_stage.ball, path=replace(ball_stage.ball.path, steps=ball_stage.ball.steps[:-1]+(invalid,)))
        forged = replace(source, operands=(rough, replace(ball_stage, ball=broken)))
        with patch.object(self.c, "_relief_rough_ball_snapshot", return_value=forged):
            self.reject(_COMMIT, self.c.guard() | dict(grid_id=grid.id, spec=original["spec"],
                        request_id="late-invalid", plan_hash=source.plan_hash), "PREVIEW_MISMATCH")
            self.reject(_REFRESH, self.read(op, "rough", limit=1), "PREVIEW_MISMATCH")
            self.reject(_UPDATE, update, "PREVIEW_MISMATCH")
        self.assertTrue(self.tool(_UPDATE, update)["changed"])
        self.assertEqual(archive.read_bytes(), data)
        self.assertFalse(self.row(op)["stale"])
        self.c.undo(**self.c.guard())
        self.assertTrue(self.row(op)["stale"])
        self.c.redo(**self.c.guard())
        self.reject(_UPDATE, update, "STALE_DOCUMENT")
        self.reject(_READ, self.read(op, plan_hash=token), "PREVIEW_MISMATCH")
        real_ball = self.c._relief_finishing_ball_snapshot

        def forged_finishing_tail(*args, **kwargs):
            correct = real_ball(*args, **kwargs)
            last = correct.steps[-1]
            changed = replace(last, end_mm=(last.end_mm[0]+1., *last.end_mm[1:]))
            return replace(correct, path=replace(correct.path, steps=correct.steps[:-1]+(changed,)))

        with patch.object(self.c, "_relief_finishing_ball_snapshot", side_effect=forged_finishing_tail):
            self.reject(_READ, self.read(op, "rough", limit=1), "PREVIEW_MISMATCH")

        original = relief_rough_ball.RoughBallReview.page

        def wrong_page(snapshot, phase, offset, limit):
            page = original(snapshot, phase, offset, limit)
            page["steps"][0]["source_s19_action_index"] = 999
            return page
        with patch.object(relief_rough_ball.RoughBallReview, "page", wrong_page):
            self.reject(_READ, self.read(op, limit=1), "PREVIEW_MISMATCH")
            self.reject(_REFRESH, self.read(op, limit=1), "PREVIEW_MISMATCH")

    def test_archive_validation_and_legacy_source_gates(self):
        grid, setup = ball.fixture()
        self.install(grid)
        oid, request = self.create(grid, setup, "only-new-scope")
        current = self.read(oid, limit=1)
        for reader in ("cam_read_relief_process", "cam_read_relief_process_l_boundary",
                       "cam_read_relief_process_rectangular_keepout"):
            self.reject(reader, self.c.guard() | dict(operation_id=oid), "UNSUPPORTED_OPERATION_TYPE")
        for reader, spec in (("inspect_relief_playback", {"sample_spacing_mm": [1., 1.]}),
                             ("inspect_relief_playback_two_tools", {"points_work_mm": [[2., 2.]]})):
            self.reject(reader, self.c.guard() | dict(operation_id=oid, spec=spec), "UNSUPPORTED_OPERATION_TYPE")
        for reader in ("inspect_toolpath_model", "inspect_eng_write_preflight"):
            self.reject(reader, self.c.guard() | dict(operation_ids=[oid]), "UNSUPPORTED_OPERATION_TYPE")
        self.reject(legacy._CONFIRM, request | self.c.guard(), "INVALID_RELIEF_FINISHING_SETUP")
        params = dict(units="mm", position_tolerance_mm=0., angle_tolerance_deg=0., pairs=[
            dict(block_index=0, record_start=0, record_count=1, operation_id=oid, action_start=0, action_count=1,
                 work_frame_id=setup["frame"]["frame_id"], alignment="aligned_xyz_translation",
                 reference_to_work_mm=[0., 0., 0.])])
        with patch("engraving.eng_reference_compare.read_reference", side_effect=AssertionError("never read reference")):
            self.reject("compare_eng_reference", self.c.guard() | dict(path="not-used.eng", spec=params),
                        "UNSUPPORTED_OPERATION_TYPE")
        native = json.loads(self.save("验证档案.cad.json").read_bytes())
        for label, edit in (
            ("wrong-version", lambda b: b.update(schema_version=19)),
            ("missing-type", lambda b: b["cam_operations"].clear()),
            ("fake-motions", lambda b: b["cam_operations"][0].update(steps=[])),
            ("reversed-stages", lambda b: b["cam_operations"][0]["parameters"]["phases"].reverse()),
            ("one-stage", lambda b: b["cam_operations"][0]["parameters"]["phases"].pop()),
            ("wrong-tool", lambda b: b["cam_operations"][0]["parameters"]["phases"][1]["setup"]["tool"]
             .update(kind="flat_end")),
        ):
            bad = deepcopy(native)
            edit(bad)
            destination = self.workspace / f"{label}.cad.json"
            destination.write_text(json.dumps(bad), encoding="utf-8")
            with self.subTest(label=label), self.assertRaises(WorkbenchError) as error:
                storage.read_project(destination)
            self.assertEqual(error.exception.code, "INVALID_FILE")
        altered = deepcopy(native)
        altered["cam_operations"][0]["parameters"]["phases"][1]["setup"]["safety_z_mm"] += .25
        destination = self.workspace / "声明变更.cad.json"
        destination.write_text(json.dumps(altered), encoding="utf-8")
        self.tool("open_project", self.c.guard() | dict(path=destination.name))
        self.reject(_READ, current, "STALE_DOCUMENT")
        self.assertEqual(self.row(oid)["stale_reasons"], ["OPERATION_DEPENDENCIES_CHANGED"])
        self.reject(_READ, self.read(oid), "STALE_OPERATION")
        self.reject(_REFRESH, self.read(oid), "OPERATION_DEPENDENCIES_CHANGED")
