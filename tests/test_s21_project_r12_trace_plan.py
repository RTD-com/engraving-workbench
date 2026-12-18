"""An S21 R12 declaration never substitutes duplicates or replays stored motion."""

import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, r12_trace_plan, storage
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
import test_s17_r12_trace_toolpath as trace
from test_s13_machining_setup import declare
import test_s29_edit_transaction as edits
import test_s30_chinese_edit_task as chinese

CONFIRM = "confirm_project_r12_trace_plan"
INSPECT = "inspect_project_r12_trace_plan"
READ = "read_project_r12_trace_plan"
REMOVE = "remove_project_r12_trace_plan"
NAME = "木牌刻线甲"


class ProjectR12TraceTests(unittest.TestCase):
    def example(self, origin=trace.FAR):
        helper = trace.R12TraceToolpathTests()
        self.addCleanup(helper.doCleanups)
        helper.setUp()
        helper.load(origin)
        helper.assign([(n, "on_line") if n == 2 else (n, role) for n, role in trace.ROLES])
        return helper

    @staticmethod
    def rights(plan, c):
        return {"plan_id": plan["id"], "record_hash": plan["record_hash"], "name": plan["name"], **c.guard()}

    @staticmethod
    def accepted(h, **options):
        request = h.request(name=NAME, confirmed=True, model_hash=h.read()["model_hash"])
        return h.c.confirm_project_r12_trace_plan(**(request | options))

    def refused(self, h, code, invoke):
        before = h.state()
        with self.assertRaises(WorkbenchError) as caught:
            invoke()
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertEqual(h.state(), before)

    def test_reopen_from_archive_without_dxf_recomputes_original_order_signed_arcs(self):
        for origin in ([11.25, -9.5], trace.FAR):
            with self.subTest(origin=origin):
                h = self.example(origin)
                c = h.c
                c.select_entities([h.ids[2], h.ids[7]])
                expected = h.read(limit=100)
                self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["status"], "empty")
                before = c.document.revision, c.document.drawing, self._files(h)
                record = self.accepted(h)["plan"]
                self.assertEqual(c.document.selection, (h.ids[2], h.ids[7]))
                self.assertEqual(c.document.revision, before[0] + 1)
                self.assertEqual(c.document.drawing.cam_operations, before[1].cam_operations)
                self.assertEqual(c.document.drawing.contour_roles, before[1].contour_roles)
                self.assertEqual(self._files(h), before[2])
                rights = self.rights(record, c)
                old = c.read_project_r12_trace_plan(**rights, limit=1)
                path = h.root / "reopen.cad.json"
                c.save_project_as(path, **c.guard())
                data = json.loads(path.read_bytes())
                self.assertEqual((data["schema_version"], data["design_schema_version"]), (23, 7))
                stored = data["r12_trace_plan"]
                self.assertEqual(set(stored), {"id", "name", "recipe", "r12_source", "record_hash"})
                self.assertEqual(stored, record)
                self.assertNotIn("model_hash", json.dumps(stored))
                self.assertEqual(data["cam_operations"], [])
                h.path.unlink()
                c.open_project(path, **c.guard())
                before = h.state()
                self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["plan"], record)
                rights = self.rights(record, c)
                self.refused(h, "PREVIEW_MISMATCH", lambda: c.read_project_r12_trace_plan(
                    **rights, offset=1, review_hash=old["review_hash"]))
                page = c.read_project_r12_trace_plan(**rights, limit=1)
                digest, actual = page["review_hash"], page["steps"][:]
                for flag in ("supports_export", "machine_ready", "writes_files", "active_cam_operation"):
                    self.assertIs(page[flag], False)
                self.assertNotEqual(digest, old["review_hash"])
                self.assertEqual(page["r12_source"], expected["r12_source"])
                self.assertEqual(page["entity_ids"], [h.ids[ordinal] for ordinal in trace.INTENDED])
                self.refused(h, "PREVIEW_MISMATCH", lambda: c.read_project_r12_trace_plan(
                    **rights, offset=1, review_hash=page["s17_model_hash"]))
                while page["next_offset"] is not None:
                    page = c.read_project_r12_trace_plan(**rights, limit=2,
                                                         offset=page["next_offset"], review_hash=digest)
                    self.assertEqual(page["review_hash"], digest)
                    actual.extend(page["steps"])
                self.assertEqual(actual, expected["steps"])
                self.assertEqual({step["sweep_deg"] for step in actual if step["type"] == "arc"}, {90., -180.})
                self.assertEqual({step["end_mm"][2] for step in actual if step["motion"] == "cut"}, {-.75, -1.25})
                self.assertEqual(h.state(), before)

    @staticmethod
    def _files(h):
        return {f.name: f.read_bytes() for f in h.root.iterdir()}

    def test_confirmation_and_remove_are_explicit_no_overwrite_or_wrong_hash(self):
        h = self.example()
        c = h.c
        request = h.request(name=NAME, confirmed=True, model_hash=h.read()["model_hash"])
        for code, patch_args in (
            ("R12_TRACE_PLAN_CONFIRMATION_REQUIRED", {"confirmed": False}),
            ("R12_TRACE_PLAN_CONFIRMATION_REQUIRED", {"confirmed": 1}),
            ("PREVIEW_MISMATCH", {"model_hash": h.generic()["model_hash"]}),
            ("PREVIEW_MISMATCH", {"ordinals": list(reversed(trace.INTENDED))}),
        ):
            with self.subTest(code=code, patch_args=patch_args):
                self.refused(h, code, lambda: c.confirm_project_r12_trace_plan(**(request | patch_args)))
        record = c.confirm_project_r12_trace_plan(**request)["plan"]
        before = h.state()
        noop = self.accepted(h)
        self.assertEqual((noop["changed"], noop["plan"]), (False, record))
        self.assertEqual(h.state(), before)
        self.refused(h, "PROJECT_R12_TRACE_PLAN_EXISTS", lambda: self.accepted(h, name="不同名称"))
        reversed_order = list(reversed(trace.INTENDED))
        self.refused(h, "PROJECT_R12_TRACE_PLAN_EXISTS", lambda: self.accepted(
            h, ordinals=reversed_order, model_hash=h.read(ordinals=reversed_order)["model_hash"]))
        args = self.rights(record, c) | {"confirmed": True}
        self.refused(h, "R12_TRACE_PLAN_CONFIRMATION_REQUIRED", lambda: c.remove_project_r12_trace_plan(
            **(args | {"confirmed": False})))
        self.refused(h, "PROJECT_R12_TRACE_PLAN_MISMATCH", lambda: c.remove_project_r12_trace_plan(
            **(args | {"record_hash": "0"*64})))
        c.remove_project_r12_trace_plan(**args)
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["status"], "empty")
        self.assertEqual(c.document.drawing.entities, before[1].entities)
        c.undo(**c.guard())
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["plan"], record)

    def test_only_bound_originals_invalidate_and_s29_warns_before_edit(self):
        h = self.example()
        c = h.c
        record = self.accepted(h)["plan"]
        first = c.read_project_r12_trace_plan(**self.rights(record, c), limit=1)
        c.move_entities([h.ids[2]], [0., .5], **c.guard())  # excluded, originally overlapping
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["status"], "ready_to_recalculate")
        self.refused(h, "PREVIEW_MISMATCH", lambda: c.read_project_r12_trace_plan(
            **self.rights(record, c), offset=1, review_hash=first["review_hash"]))
        c.undo(**c.guard())
        self.assertEqual(h.originals[1]["geometry_sha256"], h.originals[2]["geometry_sha256"])
        target = h.ids[1]
        with patch.object(c, "_r12_trace_toolpath_snapshot", side_effect=AssertionError("unexpected calculation")):
            edit = c.preview_edit_transaction([{"operation": "move_entities", "entity_ids": [target],
                                                "delta_mm": [.125, 0.]}], **c.guard())
            impact, = edit["newly_stale_project_plans"]
            self.assertEqual((impact["kind"], impact["plan_id"]), ("r12_trace", record["id"]))
            result = c.confirm_edit_transaction(**edits.EditTransactionTests.confirm_args(edit))
            self.assertEqual(result["newly_stale_project_plans"], [impact])
            now = c.inspect_project_r12_trace_plan(**c.guard())
            self.assertEqual((now["status"], now["source_issues"]), ("stale", impact["source_issues"]))
            self.assertEqual(now["source_issues"], [{"entity_id": target, "ordinal": 1,
                                                    "code": "ORIGINAL_GEOMETRY_MODIFIED"}])
            self.refused(h, "STALE_PROJECT_R12_TRACE_PLAN_SOURCE",
                         lambda: c.read_project_r12_trace_plan(**self.rights(record, c)))
        c.undo(**c.guard())
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["status"], "ready_to_recalculate")
        task = chinese.moving(target)
        resolved = c.resolve_chinese_edit_task(task, **c.guard())
        with patch.object(c, "_r12_trace_toolpath_snapshot", side_effect=AssertionError("unexpected calculation")):
            pending = c.preview_chinese_edit_task(task, resolved["resolution_hash"], **c.guard(),
                                                  expected_selection_epoch=resolved["selection_epoch"], choices=[])
            self.assertEqual(pending["edit_preview"]["newly_stale_project_plans"], [impact])
            ack = c.confirm_chinese_edit_task(**chinese.confirmed(pending))
            self.assertEqual(ack["newly_stale_project_plans"], [impact])
            self.assertEqual(c.read_chinese_edit_result(**chinese.receipt(ack)), ack)
        c.undo(**c.guard())
        for apply, expected_code in (
            (lambda: c.set_contour_roles([{"entity_id": target, "role": "outline"}], **c.guard()), "ROLE_NOT_ON_LINE"),
            (lambda: c.update_layer("0", locked=True, **c.guard()), "LAYER_LOCKED"),
            (lambda: c.update_layer("0", off=True, **c.guard()), "LAYER_HIDDEN"),
        ):
            with self.subTest(expected_code=expected_code):
                apply()
                summary = c.inspect_project_r12_trace_plan(**c.guard())
                self.assertEqual(summary["status"], "stale")
                self.assertIn(expected_code, [issue["code"] for issue in summary["source_issues"]])
                self.refused(h, "STALE_PROJECT_R12_TRACE_PLAN_SOURCE",
                             lambda: c.read_project_r12_trace_plan(**self.rights(record, c)))
                c.undo(**c.guard())
        c.join_contours([h.ids[12], target], allow_close=False, **c.guard())
        ids = {item.id for item in c.document.drawing.entities}
        self.assertIn(h.ids[2], ids)
        self.assertNotIn(target, ids)
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["source_issues"],
                         [{"entity_id": target, "ordinal": 1, "code": "ORIGINAL_OBJECT_MISSING"}])
        stale = h.root / "stale.cad.json"
        c.save_project_as(stale, **c.guard())
        c.open_project(stale, **c.guard())
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["status"], "stale")
        c.remove_project_r12_trace_plan(**self.rights(record, c), confirmed=True)
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["status"], "empty")

    def test_storage_wrapper_coexists_with_v21_and_rejects_wrong_members_even_resealed(self):
        h = self.example([11.25, -9.5])
        c = h.c
        corners = [(12, 13), (24, 13), (24, 21), (12, 21)]
        edges = []
        for a, b in zip(corners, corners[1:] + corners[:1], strict=True):
            c.create_line(a, b, **c.guard())
            edges.append({"entity_id": c.document.drawing.entities[-1].id, "reverse": False})
        rect_spec = h.spec | {"mode": "closed_profile", "compensation": "outside",
                              "work_origin_mm": [0., 0.], "stock_bounds_mm": [-80., -60., 80., 60.]}
        args = {"edges": edges, "spec": rect_spec, "intent": "profile",
                "setup": declare(cam.parameters(rect_spec), "test-rect")}
        trial = c.preview_rectangle_contour_toolpath(**args, **c.guard())
        rect = c.confirm_project_rectangle_contour_plan(
            name="原四边形", **args, model_hash=trial["model_hash"], confirmed=True, **c.guard())["plan"]
        prior = h.root / "old.cad.json"
        c.save_project_as(prior, **c.guard())
        old_bytes = prior.read_bytes()
        old = json.loads(old_bytes)
        self.assertEqual((old["schema_version"], old["design_schema_version"]), (22, 21))
        record = self.accepted(h)["plan"]
        path = h.root / "with-trace.cad.json"
        c.save_project_as(path, **c.guard())
        raw = json.loads(path.read_bytes())
        self.assertEqual((raw["schema_version"], raw["design_schema_version"]), (23, 21))
        self.assertEqual(raw["rectangle_contour_plan"], rect)
        self.assertEqual(raw["r12_source_index"], old["r12_source_index"])
        c.open_project(path, **c.guard())
        self.assertEqual(c.preview_rectangle_contour_toolpath(**args, **c.guard())["steps"], trial["steps"])
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["plan"], record)
        forged = deepcopy(raw)
        saved = forged["r12_trace_plan"]
        saved["r12_source"]["members"][1]["entity_id"] = h.ids[2]
        saved["record_hash"] = r12_trace_plan._digest({k: v for k, v in saved.items() if k != "record_hash"})
        no_archive = {k: v for k, v in raw.items() if k != "r12_trace_plan"}
        copied_steps = deepcopy(raw)
        copied_steps["r12_trace_plan"]["steps"] = h.read()["steps"]
        for change in (forged, no_archive, raw | {"schema_version": 22}, copied_steps,
                       raw | {"design_schema_version": 22}):
            damaged = h.root / "damaged.cad.json"
            damaged.write_text(json.dumps(change, ensure_ascii=False), encoding="utf-8")
            self.refused(h, "INVALID_FILE", lambda: c.open_project(damaged, **c.guard()))
        c.remove_project_r12_trace_plan(**self.rights(record, c), confirmed=True)
        removed = h.root / "removed.cad.json"
        c.save_project_as(removed, **c.guard())
        self.assertEqual(removed.read_bytes(), old_bytes)
        self.assertEqual(storage.read_project(prior).r12_trace_plan, None)

    def test_late_preview_or_page_cannot_be_confirmed_or_reused(self):
        h = self.example()
        c = h.c
        request = h.request(name=NAME, confirmed=True, model_hash=h.read()["model_hash"])
        real_model = c._r12_trace_toolpath_snapshot

        def late_model(*args, **kwargs):
            model = real_model(*args, **kwargs)
            c.move_entities([h.ids[6]], [.125, 0.], **c.guard())
            return model

        with patch.object(c, "_r12_trace_toolpath_snapshot", side_effect=late_model):
            with self.assertRaises(WorkbenchError) as caught:
                c.confirm_project_r12_trace_plan(**request)
            self.assertEqual(caught.exception.code, "STALE_DOCUMENT")
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["status"], "empty")
        record = self.accepted(h)["plan"]
        first = c.read_project_r12_trace_plan(**self.rights(record, c), limit=1)
        real_page = c._page_design_toolpath

        def late_page(*args, **kwargs):
            page = real_page(*args, **kwargs)
            c.move_entities([h.ids[6]], [.125, 0.], **c.guard())
            return page

        with patch.object(c, "_page_design_toolpath", side_effect=late_page):
            with self.assertRaises(WorkbenchError) as caught:
                c.read_project_r12_trace_plan(**self.rights(record, c), offset=1, review_hash=first["review_hash"])
            self.assertEqual(caught.exception.code, "STALE_DOCUMENT")
        self.assertEqual(c.inspect_project_r12_trace_plan(**c.guard())["plan"], record)
        self.refused(h, "PREVIEW_MISMATCH", lambda: c.read_project_r12_trace_plan(
            **self.rights(record, c), offset=1, review_hash=first["review_hash"]))

    def test_registered_mcp_confirm_inspect_read_and_remove(self):
        h = self.example()
        c = h.c

        def dispatch(workspace, name, args):
            data = json.dumps({"tool": name, "arguments": args}, allow_nan=False).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=workspace), data)

        async def exercise():
            server = make_server(h.root)
            registered = {tool.name: tool for tool in await server.list_tools()}
            for tool in (CONFIRM, INSPECT, READ, REMOVE):
                self.assertFalse(registered[tool].input_schema["additionalProperties"])
            request = h.request(name=NAME, confirmed=True, model_hash=h.read()["model_hash"])
            with self.assertRaises(ToolError):
                await server.call_tool(CONFIRM, request | {"confirmed": 1})
            with self.assertRaises(ToolError):
                await server.call_tool(CONFIRM, request | {"ordinals": [True]})
            plan = (await server.call_tool(CONFIRM, request)).structured_content["result"]["plan"]
            got = (await server.call_tool(INSPECT, c.guard())).structured_content
            self.assertEqual(got["result"], c.inspect_project_r12_trace_plan(**c.guard()))
            args = self.rights(plan, c) | {"limit": 2}
            page = (await server.call_tool(READ, args)).structured_content
            self.assertEqual(page["result"], c.read_project_r12_trace_plan(**args))
            more = args | {"offset": page["result"]["next_offset"], "review_hash": page["result"]["review_hash"]}
            self.assertEqual((await server.call_tool(READ, more)).structured_content["result"],
                             c.read_project_r12_trace_plan(**more))
            bad = (await server.call_tool(READ, more | {"review_hash": "0"*64})).structured_content
            self.assertEqual((bad["ok"], bad["error"]["code"]), (False, "PREVIEW_MISMATCH"))
            self.assertNotIn("result", bad)
            removed = (await server.call_tool(REMOVE, self.rights(plan, c) |
                                              {"confirmed": True})).structured_content["result"]
            self.assertEqual(removed["status"], "empty")

        with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
            asyncio.run(exercise())
