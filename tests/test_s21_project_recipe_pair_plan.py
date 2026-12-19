"""A reviewed two-lane offline plan stores declarations, never tool motion."""
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from itertools import pairwise
import json
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import engraving_recipe_pair_preset as archive, storage
from engraving.document import WorkbenchError
from test_engraving_intent import mark
import test_s18_r12_l_recipe_pair as registered
from test_s19_relief_l_boundary import box_for, heights
from test_s20_relief_l_process import spec as relief_process_spec


_PREPARE = "prepare_engraving_recipe_pair"
_PAIR = "preview_engraving_recipe_pair"
_INSPECT = "inspect_project_recipe_pair_plan"
_CONFIRM = "confirm_project_recipe_pair_plan"
_READ = "read_project_recipe_pair_plan"
_REMOVE = "remove_project_recipe_pair_plan"
_RECT = "rectangular_island_pocket"


def native_r12(path, base, *, reflected=False):
    sx = -1 if reflected else 1

    def point(x, y):
        return (base[0] + sx*x, base[1] + y)

    source = ezdxf.new("R12")
    msp = source.modelspace()
    for layer in ("Trace", "Outside", "Keep", "Reference"):
        source.layers.new(layer)
    rim = (point(0, 0), point(56, 0), point(56, 42), point(0, 42))
    keep = tuple(point(x, y) for x, y in ((12.25, 9.125), (26.5, 9.125), (26.5, 28.75), (12.25, 28.75)))
    msp.add_polyline2d(keep, close=True, dxfattribs={"layer": "Keep"})
    msp.add_arc(point(-20.25, 13.625), 2.5, 330, 25, dxfattribs={"layer": "Trace"})
    msp.add_polyline2d([(*point(-30, 23), -1), (*point(-22, 23), 0)], format="xyb", dxfattribs={"layer": "Trace"})
    msp.add_line(point(-20, 31), point(-15, 31.75), dxfattribs={"layer": "Trace"})
    msp.add_circle(point(34, 30), 1, dxfattribs={"layer": "Reference"})
    msp.add_polyline2d(rim, close=True, dxfattribs={"layer": "Outside"})
    source.saveas(path)
    return {"rim": rim, "keep": keep, "region_origin": point(2.375, -3.125), "trace_origin": point(-23.5, 15.125)}


class S21ProjectRecipePairPlanTests(unittest.TestCase):
    setUp = registered.S18R12LRecipePairTests.setUp
    tool = registered.S18R12LRecipePairTests.tool
    state = registered.S18R12LRecipePairTests.state

    def fixture(self, base=(16.75, -43.125), *, reverse=False):
        g = native_r12(self.path, base, reflected=reverse)
        settings = dict(path=self.path.name, preserve_layer_state=True)
        self.assertEqual(self.tool("preflight_dxf", settings)["units"]["error"]["code"], "UNIT_REQUIRED")
        settings["source_unit"] = "mm"
        self.assertEqual(self.tool("import_dxf", settings | self.c.guard())["entity_count"], 6)
        inventory = self.tool("list_entities", self.c.guard())["entities"]

        def source(layer):
            return [row["id"] for row in inventory if row["layer"] == layer]

        trace = source("Trace")
        rim, = source("Outside")
        keep, = source("Keep")
        other, = source("Reference")
        self.c.set_contour_roles([mark(trace[0], "on_line"), mark(rim, "region")], **self.c.guard())
        self.c.select_entities([other])

        def fields(kind, origin, bounds, diameter):
            names = {"mode", "stock", "tool", "frame", "depth_mm", "max_stepdown_mm", "safety_z_mm",
                     "compensation" if kind == "on_line" else "stepover_mm"}
            return dict(mode=kind, units="mm", depth_mm=1.25 if kind == "on_line" else 1.875,
                        max_stepdown_mm=.75, safety_z_mm=3.375 if kind == "on_line" else 4.25,
                        tool=dict(tool_id=kind+"-cutter", kind="flat_end", diameter_mm=diameter),
                        stock=dict(stock_id=kind+"-stock", bounds_work_mm=bounds, thickness_mm=6.25),
                        frame=dict(frame_id=kind+"-frame", origin_drawing_xy_mm=list(origin),
                                   xy_axes="drawing_xy_aligned", z_zero="stock_top"),
                        sources=dict.fromkeys(names, "offline_trial_value"))

        x0, y0 = g["region_origin"]
        xs, ys = zip(*g["rim"])
        bounds = [min(xs)-x0-1, min(ys)-y0-1, max(xs)-x0+1, max(ys)-y0+1]
        recipes = [
            dict(kind="on_line", recipe=fields("on_line", g["trace_origin"], [-25, -19, 22, 27], 1.25)
                 | dict(entity_ids=trace, compensation="none")),
            dict(kind=_RECT, pocket_id=rim, island_id=keep,
                 recipe=fields(_RECT, g["region_origin"], bounds, 3.25) | dict(stepover_mm=2.5)),
        ]
        return {"assignments": [mark(keep, "island"), *(mark(key, "on_line") for key in trace), mark(rim, "pocket")],
                "operations": recipes[::-1] if reverse else recipes}, (trace, rim, keep, other), g

    def trial(self, declaration, name="两道 木纹复核"):
        handoff = self.tool(_PREPARE, declaration | self.c.guard())["handoff"]
        self.assertIsNotNone(handoff)
        preview = self.tool(_PAIR, handoff | {"limit": 2})
        return dict(name=name, handoff=handoff, batch_hash=preview["batch_hash"], confirmed=True,
                    **self.c.guard()), preview

    def current(self):
        result = self.tool(_INSPECT, self.c.guard())
        self.assertEqual(result, self.c.inspect_project_recipe_pair_plan(**self.c.guard()))
        return result

    def identity(self, plan):
        return dict(plan_id=plan["id"], name=plan["name"], record_hash=plan["record_hash"], **self.c.guard())

    def refuse(self, command, request, code):
        before = self.state()
        error = self.tool(command, request, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertEqual(self.state(), before)
        return error

    def compare_steps(self, plan, declaration, geometry, old_report):
        c = self.c
        request = self.identity(plan)
        initial = self.tool(_READ, request | {"limit": 3})
        self.assertEqual(initial, c.read_project_recipe_pair_plan(**request, limit=3))
        self.assertEqual(initial["scope"], "offline_project_recipe_pair_plan_review")
        self.assertEqual(initial["status"], "recalculated")
        self.assertEqual(initial["same_declared_context"], dict(stock=False, tool=False, frame=False))
        self.assertEqual(len(initial["review_hash"]), 64)
        for key in ("machine_ready", "writes_files", "active_cam_operation", "supports_export",
                    "inter_operation_motions_generated"):
            self.assertFalse(initial[key], key)
        current = self.tool(_PREPARE, declaration | c.guard())["handoff"]
        second_oracle = self.tool(_PAIR, current | {"limit": 100})
        self.assertEqual(initial["current_batch_hash"], second_oracle["batch_hash"])
        self.assertNotEqual(initial["current_batch_hash"], old_report["batch_hash"])
        self.assertEqual(initial["operations"], second_oracle["operations"])
        all_steps = {}
        for index, row in enumerate(initial["operations"]):
            offset = 0
            steps = []
            while offset is not None:
                page = self.tool(_READ, request | dict(operation_index=index, offset=offset, limit=100,
                                                       review_hash=initial["review_hash"]))["page"]
                oracle = self.tool(_PAIR, current | dict(operation_index=index, offset=offset, limit=100,
                                                         batch_hash=second_oracle["batch_hash"]))["page"]
                self.assertEqual(page, oracle)
                steps.extend(page["steps"])
                offset = page["next_offset"]
            self.assertEqual(len(steps), row["step_count"])
            self.assertTrue(all(a["end_mm"] == b["start_mm"] for a, b in pairwise(steps)))
            all_steps[row["kind"]] = steps
        arcs = [row for row in all_steps["on_line"] if row["type"] == "arc"]
        self.assertEqual({row["sweep_deg"] for row in arcs}, {-180, 55})
        kx, ky = zip(*geometry["keep"])
        rx, ry = zip(*geometry["rim"])
        x0, y0 = map(Fraction, geometry["region_origin"])
        radius = Fraction(13, 8)
        witness = set()
        for cut in all_steps[_RECT]:
            if cut["motion"] != "cut":
                continue
            (xa, ya, _), (xb, yb, _) = cut["start_mm"], cut["end_mm"]
            left, right = sorted((Fraction(xa)+x0, Fraction(xb)+x0))
            y = Fraction(ya)+y0
            self.assertEqual(Fraction(yb)+y0, y)
            self.assertGreaterEqual(left, min(rx)+radius)
            self.assertLessEqual(right, max(rx)-radius)
            self.assertGreaterEqual(y, min(ry)+radius)
            self.assertLessEqual(y, max(ry)-radius)
            dx = max(Fraction(min(kx))-right, left-Fraction(max(kx)), 0)
            dy = max(Fraction(min(ky))-y, y-Fraction(max(ky)), 0)
            self.assertGreater(dx*dx+dy*dy, radius*radius)
            if min(ky) < y < max(ky):
                witness.add("left" if right < min(kx) else "right")
        self.assertEqual(witness, {"left", "right"})
        return initial

    def test_confirm_actual_r12_then_explicitly_recompute_each_lane_after_reopen(self):
        for offset, reverse in (((16.75, -43.125), False), ((-512_923.625, 618_441.375), True)):
            with self.subTest(offset=offset):
                c = self.c
                declaration, (_, _, _, other), geometry = self.fixture(offset, reverse=reverse)
                old_path = self.workspace / "incoming.cad.json"
                c.save_project_as(old_path, **c.guard())
                original = old_path.read_bytes()
                self.assertEqual(json.loads(original)["schema_version"], 7)
                ready, preview = self.trial(declaration)
                before = self.state()
                with patch.object(storage, "save_project") as write:
                    self.assertEqual(self.current()["status"], "empty")
                    self.refuse(_CONFIRM, ready | {"confirmed": False}, "PROJECT_RECIPE_PLAN_CONFIRMATION_REQUIRED")
                    self.refuse(_CONFIRM, ready | {"batch_hash": "0"*64}, "PREVIEW_MISMATCH")
                    accepted = self.tool(_CONFIRM, ready)
                    write.assert_not_called()
                plan = accepted["plan"]
                self.assertTrue(accepted["changed"])
                self.assertEqual(accepted["status"], "ready_to_recalculate")
                self.assertEqual(self.current()["plan"], plan)
                self.assertEqual(c.document.selection, before[2])
                self.assertEqual(c.document.revision, ready["expected_revision"]+1)
                self.assertTrue(c.document.dirty)
                self.assertFalse(accepted["toolpath_generated"] or accepted["supports_export"] or accepted["writes_files"])
                self.assertEqual(accepted["plan"]["preset"]["assignments"], declaration["assignments"])
                self.assertEqual(set(plan["stored_roles"].values()), {None, "on_line", "region"})
                self.assertEqual(c.document.drawing.cam_operations, ())
                self.assertIsNone(c.document.drawing.recipe_pair_draft)
                self.refuse(_CONFIRM, ready, "STALE_DOCUMENT")
                for command in ("inspect_toolpath_model", "inspect_eng_write_preflight"):
                    self.refuse(command, dict(operation_ids=[plan["id"]], **c.guard()), "UNKNOWN_OPERATION")
                self.assertEqual(old_path.read_bytes(), original)
                digest_before = self.tool(_READ, self.identity(plan))["review_hash"]
                c.select_entities([])
                c.select_entities([other])
                self.assertEqual(self.tool(_READ, self.identity(plan))["review_hash"], digest_before)
                old_read = self.identity(plan)
                filename = "已核对 两道.cad.json"
                self.tool("save_project_as", {"path": filename, **c.guard()})
                disk = json.loads((self.workspace / filename).read_bytes())
                self.assertEqual((disk["schema_version"], disk["recipe_pair_plan"]), (13, plan))
                self.assertEqual(disk["cam_operations"], [])
                persisted = json.dumps(disk["recipe_pair_plan"])
                for key in ("steps", "draft_hash", "region_hash", "recipe_hash", "batch_hash", "model_hash",
                            "feed_mm_min", "spindle_rpm", "document_id", "revision", "operation_id", "machine_ready"):
                    self.assertNotIn(f'"{key}"', persisted)
                self.tool("open_project", {"path": filename, **c.guard()})
                self.refuse(_READ, old_read, "STALE_DOCUMENT")
                self.refuse(_READ, self.identity(plan) | {"review_hash": digest_before}, "PREVIEW_MISMATCH")
                self.refuse(_READ, self.identity(plan) | {"name": "另一份"}, "STALE_PROJECT_RECIPE_PLAN")
                self.refuse(_READ, self.identity(plan) | {"operation_index": 1}, "PREVIEW_MISMATCH")
                self.refuse(_READ, self.identity(plan) | {"offset": 1}, "PREVIEW_MISMATCH")
                before = self.state()
                with (patch.object(storage, "save_project") as no_write, patch.object(storage, "read_dxf") as no_dxf):
                    restored = self.compare_steps(plan, declaration, geometry, preview)
                    self.assertEqual(self.state(), before)
                    self.assertNotEqual(restored["review_hash"], digest_before)
                    no_write.assert_not_called()
                    no_dxf.assert_not_called()
                self.assertFalse(c.document.dirty)
                for name in ("incoming.cad.json", filename):
                    (self.workspace / name).unlink()

    def test_linked_geometry_role_and_availability_guard_full_recalculation_then_explicit_replace(self):
        c = self.c
        declaration, (trace, _, keep, other), _ = self.fixture()
        ready, _ = self.trial(declaration)
        plan = self.tool(_CONFIRM, ready)["plan"]
        first = self.tool(_READ, self.identity(plan))
        c.move_entities([other], [1, -.25], **c.guard())
        c.update_layer("Trace", new_name="新线层", color=5, **c.guard())
        self.assertEqual(self.current()["status"], "ready_to_recalculate")
        self.refuse(_READ, self.identity(plan) | {"review_hash": first["review_hash"]}, "PREVIEW_MISMATCH")
        for code, mutation in (
            ("PROJECT_RECIPE_SOURCE_ROLE_CHANGED", lambda: c.set_contour_roles([mark(trace[1], "on_line")], **c.guard())),
            ("PROJECT_RECIPE_SOURCE_HIDDEN", lambda: c.update_layer("Keep", frozen=True, **c.guard())),
            ("PROJECT_RECIPE_SOURCE_LOCKED", lambda: c.update_layer("Keep", locked=True, **c.guard())),
            ("PROJECT_RECIPE_SOURCE_MISSING", lambda: c.document.edit(
                replace(c.document.drawing, entities=tuple(item for item in c.document.drawing.entities if item.id != keep)))),
        ):
            mutation()
            with patch.object(c, "_engraving_recipe_pair_snapshot") as calculate:
                result = self.current()
                self.assertEqual((result["status"], result["source_issue_count"]), ("stale", 1))
                self.assertEqual(result["source_issues"][0]["code"], code)
                self.refuse(_READ, self.identity(plan), "STALE_PROJECT_RECIPE_PLAN_SOURCE")
                calculate.assert_not_called()
            self.tool("undo", c.guard())
            self.assertEqual(self.current()["status"], "ready_to_recalculate")
        c.move_entities([keep], [1.125, -.25], **c.guard())
        self.assertEqual(self.current()["source_issues"], [{"entity_id": keep, "code": "PROJECT_RECIPE_SOURCE_CHANGED"}])
        self.refuse(_READ, self.identity(plan), "STALE_PROJECT_RECIPE_PLAN_SOURCE")
        self.tool("save_project_as", {"path": "stale.cad.json", **c.guard()})
        self.tool("open_project", {"path": "stale.cad.json", **c.guard()})
        self.assertEqual(self.current()["status"], "stale")
        self.assertEqual(self.current()["plan"], plan)
        self.refuse(_READ, self.identity(plan), "STALE_PROJECT_RECIPE_PLAN_SOURCE")
        request, _ = self.trial(declaration, name="已复核 替换")
        self.refuse(_CONFIRM, request, "PROJECT_RECIPE_PLAN_EXISTS")
        cas = dict(expected_plan_id=plan["id"], expected_record_hash=plan["record_hash"])
        self.refuse(_CONFIRM, request | cas | {"expected_record_hash": "e"*64}, "STALE_PROJECT_RECIPE_PLAN")
        renewed = self.tool(_CONFIRM, request | cas)["plan"]
        self.assertEqual(renewed["id"], plan["id"])
        self.assertNotEqual(renewed["record_hash"], plan["record_hash"])
        self.refuse(_READ, self.identity(plan), "STALE_PROJECT_RECIPE_PLAN")
        self.assertEqual(self.tool(_READ, self.identity(renewed))["status"], "recalculated")
        no_op, _ = self.trial(declaration, name=renewed["name"])
        before = self.state()
        repeated = self.tool(_CONFIRM, no_op | dict(expected_plan_id=renewed["id"],
                                                   expected_record_hash=renewed["record_hash"]))
        self.assertFalse(repeated["changed"])
        self.assertEqual(self.state(), before)
        self.tool(_REMOVE, self.identity(renewed))
        self.assertEqual(self.current()["status"], "empty")
        self.tool("undo", c.guard())
        self.assertEqual(self.current()["plan"], renewed)
        self.tool("redo", c.guard())
        self.assertEqual(self.current()["status"], "empty")

    def test_nonnull_observations_extra_context_late_failure_and_guarded_tool_contract(self):
        c = self.c
        declaration, (_, _, _, other), _ = self.fixture()
        for field, value in (("feed_mm_min", 172.5), ("spindle_rpm", 6900)):
            observed = deepcopy(declaration)
            observed["operations"][1]["recipe"][field] = value
            request, _ = self.trial(observed)
            with patch.object(c, "_engraving_recipe_pair_snapshot") as calculate:
                self.refuse(_CONFIRM, request, "PROJECT_RECIPE_PLAN_MACHINE_PARAMETERS")
                calculate.assert_not_called()
        extra = deepcopy(declaration)
        extra["assignments"].append(mark(other, "hold"))
        self.refuse(_CONFIRM, self.trial(extra)[0], "INVALID_ENGRAVING_PAIR_PRESET")
        normalized = deepcopy(declaration)
        normalized["operations"][1]["recipe"].update(feed_mm_min=None, spindle_rpm=None)
        request, _ = self.trial(normalized)
        for extras in ({"confirmed": "true"}, {"path": "wrong.eng"}, {"enabled": True}):
            with self.assertRaises(ToolError):
                self.tool(_CONFIRM, request | extras)
        actual = c._engraving_region_toolpath_snapshot

        def broken(*args, **kwargs):
            path, report = actual(*args, **kwargs)
            tail = replace(path.steps[-1], end=path.steps[-1].start)
            return replace(path, steps=(*path.steps[:-1], tail)), report

        with patch.object(c, "_engraving_region_toolpath_snapshot", side_effect=broken):
            self.refuse(_CONFIRM, request, "INVALID_TOOLPATH")
        plan = self.tool(_CONFIRM, request)["plan"]
        self.assertNotIn("spindle_rpm", plan["preset"]["operations"][1]["recipe"])
        self.assertNotIn("feed_mm_min", plan["preset"]["operations"][1]["recipe"])
        with patch.object(c, "_engraving_region_toolpath_snapshot", side_effect=broken):
            response = self.refuse(_READ, self.identity(plan) | {"limit": 1}, "INVALID_TOOLPATH")
            self.assertIn("第 2 道", response["message"])
        ready, _ = self.trial(declaration)
        with patch.object(c, "_engraving_region_toolpath_snapshot",
                          side_effect=WorkbenchError("INVALID_TOOLPATH", "synthetic later lane error")):
            self.refuse(_CONFIRM, ready | dict(expected_plan_id=plan["id"], expected_record_hash=plan["record_hash"]),
                        "INVALID_TOOLPATH")
        self.assertEqual(self.current()["plan"], plan)
        # Other legitimate temporary shapes keep their original trial scope,
        # but none can be silently renamed to the bounded confirmed case.
        wide, _, _ = registered.baseline.EngravingRecipePairTests.fixture(self, (135., 500.), two=True)
        verified = self.tool(_PAIR, wide | {"limit": 1})
        with patch.object(c, "_engraving_recipe_pair_snapshot") as calculate:
            self.refuse(_CONFIRM, dict(name=plan["name"], handoff=wide, batch_hash=verified["batch_hash"],
                        confirmed=True, expected_plan_id=plan["id"], expected_record_hash=plan["record_hash"],
                        **c.guard()), "UNSUPPORTED_PROJECT_RECIPE_PLAN")
            calculate.assert_not_called()

    def test_strict_v13_can_coexist_with_legacy_draft_and_l_relief_no_hidden_downgrade(self):
        c = self.c
        declaration, _, _ = self.fixture()
        before, _ = self.trial(declaration)
        preset = self.tool("capture_engraving_recipe_pair_preset", dict(handoff=before["handoff"], **c.guard()))["preset"]
        draft = self.tool("store_project_recipe_pair_draft", dict(name="独立进行中的草稿", handoff=before["handoff"],
                          preset_hash=preset["preset_hash"], **c.guard()))["draft"]
        c.save_project_as(self.workspace / "old.cad.json", **c.guard())
        old_file = self.workspace / "old.cad.json"
        self.assertEqual(json.loads(old_file.read_bytes())["schema_version"], 11)
        self.assertEqual(storage.read_project(old_file).recipe_pair_draft.id, draft["id"])
        self.assertIsNone(storage.read_project(old_file).recipe_pair_plan)
        grid = heights()
        c.document.edit(replace(c.document.drawing, height_grids=(grid,)))
        process = relief_process_spec()
        cutout = box_for(False, False)
        args = dict(grid_id=grid.id, spec=process, corner_cutout_work_mm=cutout, **c.guard())
        preview = c.preview_relief_process_l_boundary(**args)
        relief_id = c.cam_commit_relief_process_l_boundary(**args, plan_hash=preview["plan_hash"],
                                                           request_id="coexist-plan-l")["operation_id"]
        request, _ = self.trial(declaration)
        plan = self.tool(_CONFIRM, request)["plan"]
        path = self.workspace / "coexisting.cad.json"
        c.save_project_as(path, **c.guard())
        disk = json.loads(path.read_bytes())
        self.assertEqual((disk["schema_version"], disk["recipe_pair_draft"], disk["recipe_pair_plan"]), (13, draft, plan))
        self.assertEqual(disk["cam_operations"][0]["id"], relief_id)
        self.tool("open_project", {"path": path.name, **c.guard()})
        self.assertEqual(self.current()["plan"], plan)
        self.assertEqual(self.tool(_READ, self.identity(plan))["status"], "recalculated")
        for key, value in (("unknown", True), ("steps", []), ("record_hash", "0"*64), ("name", "另一名称")):
            corrupted = deepcopy(disk)
            corrupted["recipe_pair_plan"][key] = value
            self.check_bad_native(corrupted)
        bad_role = deepcopy(disk)
        row = bad_role["recipe_pair_plan"]
        row["stored_roles"].pop(next(iter(row["stored_roles"])))
        row["record_hash"] = archive._plan_digest({k: v for k, v in row.items() if k != "record_hash"})
        self.check_bad_native(bad_role)
        self.check_bad_native(disk | {"schema_version": 12})
        self.check_bad_native({key: value for key, value in disk.items() if key != "recipe_pair_plan"})
        self.tool(_REMOVE, self.identity(plan))
        c.save_project_as(self.workspace / "without-plan.cad.json", **c.guard())
        legacy = json.loads((self.workspace / "without-plan.cad.json").read_bytes())
        self.assertEqual(legacy["schema_version"], 12)
        self.assertEqual(legacy["recipe_pair_draft"], draft)
        self.assertNotIn("recipe_pair_plan", legacy)

    def check_bad_native(self, content):
        bad = self.workspace / "tampered.cad.json"
        bad.write_text(json.dumps(content), encoding="utf-8")
        with self.assertRaises(WorkbenchError) as caught:
            storage.read_project(bad)
        self.assertEqual(caught.exception.code, "INVALID_FILE")
