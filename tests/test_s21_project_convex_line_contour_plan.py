"""S21 archive round-trips using separately authored geometry and real registered MCP."""

from copy import deepcopy
from dataclasses import replace
import json
from math import hypot
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, convex_line_contour_plan as archive, eng_reference_compare, storage
from engraving.commands import Commands
from test_engraving_intent import mark
from test_s13_machining_setup import declare
import test_s17_split_convex_line_toolpath as convex
import test_s18_r12_mixed_island_pair as mixed
import test_s19_relief_rectangular_keepout as height
import test_s20_two_tool_relief as two_tools
import test_s21_project_mixed_recipe_pair_plan as mixed_storage
import test_s21_saved_two_tool_relief as v17

_INSPECT, _CONFIRM, _READ, _REMOVE = [f"{verb}_project_convex_line_contour_plan"
                                     for verb in ("inspect", "confirm", "read", "remove")]
_PREVIEW = convex._TOOL
_FIELD = "convex_line_contour_plan"
_TRIANGLE = ((1., 2.), (21., 3.), (8., 19.))
_PENTAGON = ((0., 0.), (19., 1.), (27., 15.), (17., 25.), (-4., 18.))


class S21ProjectConvexLineContourPlanTests(unittest.TestCase):
    helpers = convex.SplitConvexLineToolpathTests
    setUp = helpers.setUp
    state = helpers.state
    tool = helpers.tool
    fixture = helpers.fixture
    native = helpers.native
    request = helpers.request

    def inspect(self):
        report = self.tool(_INSPECT, self.c.guard())
        self.assertEqual(report, self.c.inspect_project_convex_line_contour_plan(**self.c.guard()))
        return report

    def identity(self, plan):
        return dict(plan_id=plan["id"], name=plan["name"], record_hash=plan["record_hash"], **self.c.guard())

    def preview(self, request, name="斜边凸轮廓 试算"):
        actual = self.tool(_PREVIEW, request | {"limit": 100})
        return request | {"name": name, "confirmed": True, "model_hash": actual["model_hash"]}, actual

    def fail(self, tool, arguments, code):
        prior = self.state()
        error = self.tool(tool, arguments, error=True)
        self.assertEqual(error["code"], code, error)
        self.assertFalse({"steps", "cut_sources", "review_hash", "plan"} & set(error))
        self.assertEqual(prior, self.state())

    def save(self, name):
        self.tool("save_project_as", self.c.guard() | {"path": name})
        return (self.workspace / name).read_bytes()

    def open(self, name):
        return self.tool("open_project", self.c.guard() | {"path": name})

    def pages(self, plan):
        args = self.identity(plan)
        first = self.tool(_READ, args | {"limit": 7})
        self.assertEqual(first, self.c.read_project_convex_line_contour_plan(**args, limit=7))
        page, steps, cuts = first, [], []
        while True:
            self.assertEqual(page["review_hash"], first["review_hash"])
            steps.extend(page["steps"])
            cuts.extend(page["cut_sources"])
            if page["next_offset"] is None:
                return first, steps, cuts
            page = self.tool(_READ, args | {"offset": page["next_offset"], "limit": 7, "review_hash": first["review_hash"]})

    def test_reopen_near_and_mirrored_far_r12_recomputes_true_outer_and_inner_with_exact_original_edges(self):
        for index, (points, anchor, origin, mirror, side, intent) in enumerate((
                (_TRIANGLE, (5., -11.), (6.25, -12.5), False, "outside", "profile"),
                (_PENTAGON, (498_776.25,-553_785.125), (498_777.25,-553_786.5), True, "outside", "profile"),
                (_PENTAGON, (527_234.125,-488_325.25), (527_233.,-488_325.), True, "inside", "through_cut"),
        )):
            with self.subTest(side=side, anchor=anchor):
                self.c = Commands()
                edges, vertices = self.fixture(points, anchor, mirror=mirror)
                ids = [edge["entity_id"] for edge in edges]
                self.c.select_entities([ids[-1], ids[0]])
                self.c.set_contour_roles([mark(ids[-1], "outline")], **self.c.guard())
                original_path = f"原图 {index}.cad.json"
                original = self.save(original_path)
                self.assertEqual(json.loads(original)["schema_version"], 7)
                args, trial = self.preview(self.request(edges, origin, side, intent,
                                                       direction="clockwise" if mirror else "counterclockwise"))
                with (patch.object(storage, "save_project", side_effect=AssertionError("确认写盘")),
                      patch.object(storage, "read_dxf", side_effect=AssertionError("确认回读原文件"))):
                    self.assertEqual(self.inspect()["status"], "empty")
                    result = self.tool(_CONFIRM, args)
                self.assertTrue(result["changed"])
                self.assertEqual(result["revision"], self.c.document.revision)
                self.assertFalse(result["toolpath_generated"])
                self.assertEqual(result["status"], "ready_to_recalculate")
                self.assertEqual(self.c.document.selection, (ids[-1], ids[0]))
                self.assertEqual(original, (self.workspace / original_path).read_bytes())
                plan = result["plan"]
                self.assertEqual(plan["recipe"]["edges"], edges)
                self.assertEqual(plan["recipe"]["intent"], intent)
                self.assertEqual(plan["recipe"]["spec"], trial["parameters"])
                self.assertEqual(plan["recipe"]["setup"], args["setup"])
                self.assertEqual(plan["stored_roles"], {key: "outline" if key == ids[-1] else None for key in ids})
                self.assertEqual(set(plan["source_geometry"]), set(ids))
                self.assertEqual(self.c.document.drawing.cam_operations, ())
                for tool in ("inspect_toolpath_model", "inspect_eng_write_preflight"):
                    self.fail(tool, self.c.guard() | {"operation_ids": [plan["id"]]}, "UNKNOWN_OPERATION")
                if index == 0:
                    mapping = {"pairs": [{"block_index": 0, "record_start": 0, "record_count": 1, "action_start": 0,
                               "action_count": 1, "operation_id": plan["id"], "work_frame_id": trial["frame"]["frame_id"],
                               "alignment": "aligned_xyz_translation", "reference_to_work_mm": [0., 0., 0.]}],
                               "units": "mm", "position_tolerance_mm": .001, "angle_tolerance_deg": .001}
                    with (patch.object(eng_reference_compare, "read_reference", return_value=object()),
                          patch.object(eng_reference_compare, "build", side_effect=AssertionError("归档声明用作设备对照"))):
                        self.fail("compare_eng_reference", self.c.guard() | {"path": "未读的对照.eng", "spec": mapping},
                                  "UNKNOWN_OPERATION")
                previous = self.identity(plan)
                first = self.tool(_READ, previous)
                path = f"具名斜线 {index}.cad.json"
                raw = json.loads(self.save(path))
                self.assertEqual((raw["schema_version"], raw[_FIELD], raw["cam_operations"]), (18, plan, []))
                self.assertEqual(set(raw[_FIELD]), {"id", "name", "recipe", "source_geometry", "stored_roles", "record_hash"})
                for field in ("steps", "cut_sources", "model_hash", "review_hash", "document_id", "revision",
                              "feed_mm_min", "spindle_rpm", "operation_id", "machine_ready"):
                    self.assertNotIn(f'"{field}"', json.dumps(raw[_FIELD]))
                self.open(path)
                self.fail(_READ, previous, "STALE_DOCUMENT")
                self.fail(_READ, self.identity(plan) | {"review_hash": first["review_hash"], "offset": 1}, "PREVIEW_MISMATCH")
                self.fail(_READ, self.identity(plan) | {"review_hash": trial["model_hash"]}, "PREVIEW_MISMATCH")
                self.fail(_READ, self.identity(plan) | {"offset": 1}, "PREVIEW_MISMATCH")
                before = self.state()
                with (patch.object(storage, "save_project", side_effect=AssertionError("复算写盘")),
                      patch.object(storage, "read_dxf", side_effect=AssertionError("复算回读 DXF"))):
                    report, steps, cuts = self.pages(plan)
                fresh = self.tool(_PREVIEW, plan["recipe"] | self.c.guard() | {"limit": 100})
                self.assertEqual((steps, cuts), (fresh["steps"], fresh["cut_sources"]))
                self.assertEqual((report["source_preview_scope"], report["current_model_hash"]),
                                 (fresh["scope"], fresh["model_hash"]))
                self.assertNotEqual(first["current_model_hash"], report["current_model_hash"])
                self.assertNotEqual(fresh["model_hash"], report["review_hash"])
                self.assertNotIn("model_hash", report)
                self.assertEqual(report["scope"], archive.REVIEW_SCOPE)
                self.assertFalse(any(report[key] for key in ("active_cam_operation", "machine_ready",
                                                            "writes_files", "toolpath_exportable", "supports_export")))
                n = len(vertices)
                arc_sweeps = []
                centers = [(x-origin[0], y-origin[1]) for x,y in vertices]
                for source in cuts:
                    action = steps[source["action_index"]]
                    edge_index = source["edge_indices"][0]
                    a, b = centers[edge_index], centers[(edge_index+1) % n]
                    self.assertEqual(source["entity_ids"], [ids[j] for j in source["edge_indices"]])
                    self.assertEqual(source["reversals"], [edges[j]["reverse"] for j in source["edge_indices"]])
                    if action["type"] == "arc":
                        self.assertEqual(action["center_mm"][:2], list(b))
                        self.assertEqual(action["radius_mm"], 1.875)
                        self.assertGreater(action["sweep_deg"] * (-1 if mirror else 1), 0)
                        arc_sweeps.append(abs(action["sweep_deg"]))
                    else:
                        dx, dy = b[0]-a[0], b[1]-a[1]
                        for x, y, _ in (action["start_mm"], action["end_mm"]):
                            distance = abs(dx*(y-a[1])-dy*(x-a[0]))/hypot(dx,dy)
                            self.assertAlmostEqual(distance, 1.875, delta=1e-9)
                if side == "outside":
                    self.assertGreater(len(set(arc_sweeps)), 1)
                    self.assertEqual(len(arc_sweeps), n*3)
                else:
                    self.assertEqual(arc_sweeps, [])
                    self.assertEqual(len(cuts), n*3)
                    self.assertEqual(min(row["end_mm"][2] for row in steps), -report["stock"]["thickness_mm"])
                self.assertEqual(before, self.state())

    def test_compare_and_set_undo_delete_stale_replay_and_late_failure_never_commit_partial(self):
        edges, _ = self.fixture(_PENTAGON)
        args, _ = self.preview(self.request(edges))
        self.fail(_CONFIRM, args | {"confirmed": False}, "CONVEX_LINE_PLAN_CONFIRMATION_REQUIRED")
        self.fail(_CONFIRM, args | {"model_hash": "0"*64}, "PREVIEW_MISMATCH")
        self.fail(_CONFIRM, args | {"name": "拒绝/路径"}, "INVALID_ARGUMENT")
        for wrong in (args | {"confirmed": "true"}, args | {"steps": []},
                      args | {"spec": args["spec"] | {"feed_mm_min": 10.}},
                      args | {"edges": args["edges"][:2]}):
            prior = self.state()
            with self.assertRaises(ToolError):
                self.tool(_CONFIRM, wrong)
            self.assertEqual(self.state(), prior)
        # Declared stock contains the rails but excludes the final analytic arc's left extremum.
        narrow = self.request(edges, stock_bounds_mm=[-5.75, -4., 32., 30.])
        self.fail(_CONFIRM, args | narrow, "OUT_OF_BOUNDS")
        phase = self.c._convex_line_contour_toolpath_snapshot

        def late(*args, **kwargs):
            result = phase(*args, **kwargs)
            self.c.create_circle([33., 27.], 1., **self.c.guard())
            return result

        with patch.object(self.c, "_convex_line_contour_toolpath_snapshot", side_effect=late):
            self.assertEqual(self.tool(_CONFIRM, args, error=True)["code"], "STALE_DOCUMENT")
        self.assertEqual(self.inspect()["status"], "empty")
        args, _ = self.preview(self.request(edges))
        plan = self.tool(_CONFIRM, args)["plan"]
        self.fail(_CONFIRM, args, "STALE_DOCUMENT")
        args, _ = self.preview(self.request(edges))
        self.fail(_CONFIRM, args, "PROJECT_CONVEX_LINE_PLAN_EXISTS")
        self.fail(_CONFIRM, args | {"expected_plan_id": plan["id"]}, "INVALID_ARGUMENT")
        self.fail(_CONFIRM, args | {"expected_plan_id": plan["id"], "expected_record_hash": "0"*64},
                  "STALE_PROJECT_CONVEX_LINE_PLAN")
        expected = {"expected_plan_id": plan["id"], "expected_record_hash": plan["record_hash"]}
        before = self.state()
        self.assertIs(self.tool(_CONFIRM, args | expected)["changed"], False)
        self.assertEqual(before, self.state())
        old = self.tool(_READ, self.identity(plan))
        rotate = edges[2:] + edges[:2]
        different, _ = self.preview(self.request(rotate), "调整首件")
        self.fail(_CONFIRM, (different | expected | {"model_hash": args["model_hash"]}), "PREVIEW_MISMATCH")
        new = self.tool(_CONFIRM, different | expected)["plan"]
        self.assertEqual((new["id"], new["recipe"]["edges"]), (plan["id"], rotate))
        self.fail(_READ, self.identity(plan), "STALE_PROJECT_CONVEX_LINE_PLAN")
        self.c.undo(**self.c.guard())
        self.assertEqual(self.inspect()["plan"], plan)
        self.fail(_READ, self.identity(plan) | {"review_hash": old["review_hash"]}, "PREVIEW_MISMATCH")
        self.c.redo(**self.c.guard())
        self.fail(_REMOVE, self.identity(new) | {"confirmed": False}, "CONVEX_LINE_PLAN_CONFIRMATION_REQUIRED")
        with patch.object(storage, "save_project", side_effect=AssertionError("移除写盘")):
            self.assertEqual(self.tool(_REMOVE, self.identity(new) | {"confirmed": True})["status"], "empty")
        self.c.undo(**self.c.guard())
        self.assertEqual(self.inspect()["plan"], new)
        read_args = self.identity(new)
        with patch.object(self.c, "_convex_line_contour_toolpath_snapshot", side_effect=late):
            error = self.tool(_READ, read_args | {"limit": 1}, error=True)
        self.assertEqual(set(error), {"code", "message"})
        self.assertEqual(error["code"], "STALE_DOCUMENT")
        self.assertEqual(self.inspect()["plan"], new)

    def test_exact_original_dependencies_report_stale_and_do_not_try_old_motion(self):
        c = self.c
        edges, _ = self.fixture(_TRIANGLE)
        linked = edges[-1]["entity_id"]
        spare = c.create_circle([32., 17.], .75, **c.guard())["entity_id"]
        args, _ = self.preview(self.request(edges))
        plan = self.tool(_CONFIRM, args)["plan"]
        c.select_entities([spare])
        c.move_entities([spare], [.25, -.125], **c.guard())
        c.set_contour_roles([mark(spare, "ignore")], **c.guard())
        c.set_entity_style([linked], color=5, **c.guard())
        c.update_layer("original rail 2", new_name="只改图层名", color=6, **c.guard())
        self.assertEqual(self.inspect()["status"], "ready_to_recalculate")
        self.assertTrue(self.tool(_READ, self.identity(plan))["steps"])
        for code, edit in (
            ("LOCKED", lambda: c.update_layer("只改图层名", locked=True, **c.guard())),
            ("HIDDEN", lambda: c.update_layer("只改图层名", off=True, **c.guard())),
            ("ROLE_CHANGED", lambda: c.set_contour_roles([mark(linked, "outline")], **c.guard())),
            ("CHANGED", lambda: c.move_entities([linked], [.125, .25], **c.guard())),
            ("MISSING", lambda: c.document.edit(replace(c.document.drawing,
                entities=tuple(item for item in c.document.drawing.entities if item.id != linked)))),
        ):
            edit()
            with patch.object(c, "_convex_line_contour_toolpath_snapshot", side_effect=AssertionError("旧原件被实算")):
                status = self.inspect()
                self.assertEqual(status["status"], "stale")
                self.assertEqual(status["source_issues"], [
                    {"code": f"CONVEX_LINE_PLAN_SOURCE_{code}", "entity_id": linked, "edge_index": 2}])
                self.fail(_READ, self.identity(plan) | {"limit": 1}, "STALE_PROJECT_CONVEX_LINE_PLAN_SOURCE")
            c.undo(**c.guard())
        c.update_layer("只改图层名", frozen=True, **c.guard())
        self.save("仍可保存失效声明.cad.json")
        self.open("仍可保存失效声明.cad.json")
        self.assertEqual(self.inspect()["source_issues"][0]["code"], "CONVEX_LINE_PLAN_SOURCE_HIDDEN")
        self.fail(_READ, self.identity(plan), "STALE_PROJECT_CONVEX_LINE_PLAN_SOURCE")
        self.tool(_REMOVE, self.identity(plan) | {"confirmed": True})
        self.assertEqual(json.loads(self.save("恢复旧格式.cad.json"))["schema_version"], 7)

    def test_higher_archive_keeps_old_slots_and_bytes_and_rejects_noncanonical_constructs(self):
        c = self.c
        declaration, _, _ = mixed.fixture(self)
        rectangular = mixed_storage.S21MixedRecipePairPlanTests.rect_declaration(declaration)
        handoff = self.tool(mixed._PREPARE, rectangular | c.guard())["handoff"]
        preset = self.tool("capture_engraving_recipe_pair_preset", {"handoff": handoff, **c.guard()})["preset"]
        self.tool("store_project_recipe_pair_draft", {"name": "已存输入", "handoff": handoff,
                                                     "preset_hash": preset["preset_hash"], **c.guard()})
        handoff = self.tool(mixed._PREPARE, declaration | c.guard())["handoff"]
        trial = self.tool(mixed._PAIR, handoff | {"limit": 1})
        legacy_plan = self.tool("confirm_project_mixed_recipe_pair_plan", dict(name="原混合双道", handoff=handoff,
            batch_hash=trial["batch_hash"], confirmed=True, **c.guard()))["plan"]
        parts = [("line", [(89., 10.), (104., 10.)]), ("arc", [(104., 10.), (108., 14.), (104., 18.)]),
                 ("line", [(104., 18.), (89., 18.)]), ("arc", [(89., 18.), (85., 14.), (89., 10.)])]
        capsule_edges = [dict(entity_id=getattr(c, f"create_{kind}")(*points, **c.guard())["entity_id"], reverse=False)
                         for kind, points in parts]
        settings = self.request(capsule_edges, (86., 4.))
        trial = self.tool("preview_capsule_contour_toolpath", settings | {"limit": 1})
        capsule = self.tool("confirm_project_capsule_contour_plan", settings | {"name": "原长圆",
            "confirmed": True, "model_hash": trial["model_hash"]})["plan"]
        grid, setup, _, _ = height.fixture(inside_high=False)
        c.document.edit(replace(c.document.drawing, height_grids=(grid,)))
        settings = dict(grid_id=grid.id, spec=two_tools.two_tools(setup), **c.guard())
        trial = self.tool(v17._PREVIEW, settings | {"phase": "rough", "limit": 1})
        dual_id = self.tool(v17._CONFIRM, settings | {"request_id": "原双刀", "plan_hash": trial["plan_hash"]})["operation_id"]
        edges = self.native(_TRIANGLE)
        old = self.save("已存 v17.cad.json")
        self.assertEqual(json.loads(old)["schema_version"], 17)
        self.open("已存 v17.cad.json")
        args, _ = self.preview(self.request(edges))
        plan = self.tool(_CONFIRM, args)["plan"]
        v18 = json.loads(self.save("全部并存.cad.json"))
        self.assertEqual(v18["schema_version"], 18)
        self.assertEqual({k:v for k,v in v18.items() if k != _FIELD} | {"schema_version":17}, json.loads(old))
        self.open("全部并存.cad.json")
        self.assertEqual(self.inspect()["plan"], plan)
        self.assertEqual(self.tool("inspect_project_capsule_contour_plan", c.guard())["plan"], capsule)
        self.assertEqual(self.tool("inspect_project_mixed_recipe_pair_plan", c.guard())["plan"], legacy_plan)
        self.assertEqual(self.tool(v17._READ, {"operation_id": dual_id, "phase": "finish", "limit": 1, **c.guard()})
                         ["phase"], "finish")

        def inject(row, key, value):
            row[key] = value
            row["record_hash"] = cam.canonical_digest({"scope": archive.SCOPE, "schema_version": 1,
                                                      **{k:v for k,v in row.items() if k != "record_hash"}})

        for i, change in enumerate((
            lambda raw: raw.pop(_FIELD),
            lambda raw: raw.update(schema_version=17),
            lambda raw: raw[_FIELD].update(name="改名未换摘要"),
            lambda raw: inject(raw[_FIELD], "actions", []),
            lambda raw: inject(raw[_FIELD], "stored_roles", {}),
            lambda raw: inject(raw[_FIELD], "recipe", raw[_FIELD]["recipe"] | {
                "spec": raw[_FIELD]["recipe"]["spec"] | {"spindle_rpm": 2300.}}),
            lambda raw: inject(raw[_FIELD], "recipe", raw[_FIELD]["recipe"] | {
                "spec": raw[_FIELD]["recipe"]["spec"] | {"direction": "preserve"}}),
            lambda raw: inject(raw[_FIELD], "recipe", raw[_FIELD]["recipe"] | {"edges": capsule["recipe"]["edges"]}),
        )):
            with self.subTest(corruption=i):
                raw = deepcopy(v18)
                change(raw)
                name = f"被拒坏记录 {i}.cad.json"
                (self.workspace / name).write_text(json.dumps(raw), encoding="utf-8")
                if i == 7:
                    # S21 checks actual linked geometry on read. S21 format is not a source witness.
                    # Foreign IDs also fail here because their per-edge declarations do not match.
                    self.assertNotEqual(set(raw[_FIELD]["source_geometry"]),
                                        {edge["entity_id"] for edge in raw[_FIELD]["recipe"]["edges"]})
                self.fail("open_project", {"path": name, **c.guard()}, "INVALID_FILE")
        self.tool(_REMOVE, self.identity(plan) | {"confirmed": True})
        self.assertEqual(self.save("复原 v17.cad.json"), old)
        self.assertEqual((self.workspace / "已存 v17.cad.json").read_bytes(), old)
