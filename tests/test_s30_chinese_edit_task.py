"""S30 auditable Chinese clauses, real candidate/transaction chain and readback."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtWidgets import QApplication

from engraving.cam import canonical_digest
from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s13_machining_setup import SPEC, attach_existing


def moving(key, x="+.125", y="-.375"):
    return f"把对象「{key}」平移 X{x}毫米，Y{y}毫米"


def role(key, value):
    return f"把对象「{key}」的轮廓角色" + ("清除" if value is None else f"设为{value}")


def confirmed(preview, value=True):
    return dict(task_preview_id=preview["task_preview_id"], task_hash=preview["task_hash"],
                document_id=preview["document_id"], expected_revision=preview["revision"],
                expected_selection_epoch=preview["selection_epoch"], confirmed=value)


def receipt(received):
    return dict(result_id=received["result_id"], result_hash=received["result_hash"],
                document_id=received["document_id"], expected_revision=received["revision"],
                expected_selection_epoch=received["selection_epoch"])


class ChineseEditTaskTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "keep.txt").write_bytes(b"public synthetic sentinel\n")
        self.c = Commands()

    def state(self):
        doc = self.c.document
        return (self.c.get_document(), doc.drawing, tuple(doc._history), doc._index, doc.selection, doc.selection_epoch,
                {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def refuse(self, code, fn, *args, **kwargs):
        before = self.state()
        with self.assertRaises(WorkbenchError) as err:
            fn(*args, **kwargs)
        self.assertEqual(err.exception.code, code, str(err.exception))
        self.assertEqual(self.state(), before)
        return str(err.exception)

    def line(self, a, b, layer="0"):
        return self.c.create_line(a, b, layer=layer, **self.c.guard())["entity_id"]

    def close_circles(self):
        c = self.c
        for name in ("同形圆", "远区", "不是同层"):
            c.create_layer(name, **c.guard())
        a, b, near = [c.create_circle((4.125, 5.25), 3.0, layer=name, **c.guard())["entity_id"]
                      for name in ("同形圆", "同形圆", "不是同层")]
        x, y = 625_000.125, -414_000.25
        arc = c.create_arc((x-7, y+4), (x-2, y+9), (x+3, y+4), layer="远区", **c.guard())["entity_id"]
        c.set_contour_roles([{"entity_id": arc, "role": "on_line"}], **c.guard())
        planar = attach_existing(c, [b], SPEC | {"work_origin_mm": [-2., 0.]}, request_id="near-circle")
        unrelated = attach_existing(c, [near], SPEC | {"work_origin_mm": [-2., 0.]}, request_id="other-layer")
        far = attach_existing(c, [arc], SPEC | {"work_origin_mm": [x-10., y+1.]}, request_id="far-arc")
        c.select_entities([near])
        return a, b, near, arc, planar, unrelated, far

    def resolve(self, task):
        return self.c.resolve_chinese_edit_task(task, **self.c.guard())

    def prepare(self, row, choices=(), **overrides):
        args = dict(task=row["task"], resolution_hash=row["resolution_hash"], document_id=row["document_id"],
                    expected_revision=row["revision"], expected_selection_epoch=row["selection_epoch"], choices=list(choices))
        return self.c.preview_chinese_edit_task(**(args | overrides))

    def test_coincident_ids_actual_ambiguity_and_two_regions_commit_the_chosen_ID_only(self):
        c = self.c
        a, b, near, arc, planar, unrelated, far = self.close_circles()
        text = f"把图层「同形圆」的圆平移 X+.125毫米，Y-.375毫米；{role(arc, '外框')}。"
        before = self.state()
        original_task = self.resolve(text)
        self.assertEqual(original_task["status"], "needs_selection")
        first, second = original_task["clauses"]
        self.assertEqual((first["status"], first["candidate_count"], second["status"]), ("ambiguous", 2, "unique"))
        self.assertEqual([row["entity_id"] for row in first["candidates"]], [a, b])
        self.assertEqual(first["candidates"][0]["bounds_mm"], first["candidates"][1]["bounds_mm"])
        self.assertNotIn(near, [row["entity_id"] for row in first["candidates"]])
        shared = c.query_selection_candidates(first["query"], **c.guard())
        self.assertEqual(first["candidate_hash"], shared["candidate_hash"])
        self.assertEqual(first["candidates"], shared["candidates"])
        self.assertEqual([row["entity_id"] for row in second["candidates"]], [arc])
        self.assertEqual(self.state(), before)
        self.refuse("TASK_CHOICE_REQUIRED", self.prepare, original_task)
        self.refuse("NOT_TASK_CANDIDATE", self.prepare, original_task, [{"clause_index": 0, "entity_id": near}])
        self.refuse("INVALID_TASK_CHOICE", self.prepare, original_task, [{"clause_index": 1, "entity_id": arc}])
        self.refuse("INVALID_TASK_CHOICE", self.prepare, original_task, [{"clause_index": True, "entity_id": b}])
        self.refuse("TASK_RESOLUTION_MISMATCH", self.prepare, original_task, [{"clause_index": 0, "entity_id": b}],
                    task=text.replace("外框", "忽略"))
        with patch.object(c, "preview_edit_transaction", wraps=c.preview_edit_transaction) as trial:
            preview = self.prepare(original_task, [{"clause_index": 0, "entity_id": b}])
            trial.assert_called_once_with([{"operation": "move_entities", "entity_ids": [b], "delta_mm": [.125, -.375]},
                                           {"operation": "set_contour_roles", "assignments": [{"entity_id": arc, "role": "outline"}]}],
                                          c.document.id, before[0]["revision"])
        self.assertTrue(preview["confirmation_required"])
        self.assertNotIn("preview_id", preview["edit_preview"])
        self.assertEqual(preview["plan_hash"], preview["edit_preview"]["plan_hash"])
        self.assertEqual([row["selection_source"] for row in preview["resolved_targets"]],
                         ["explicit_choice", "unique_explicit_selector"])
        self.assertEqual(self.state(), before)
        self.refuse("CONFIRMATION_REQUIRED", c.confirm_chinese_edit_task, **confirmed(preview, False))
        self.refuse("INVALID_ARGUMENT", c.confirm_chinese_edit_task, **confirmed(preview, "true"))
        self.refuse("TASK_PREVIEW_MISMATCH", c.confirm_chinese_edit_task, **(confirmed(preview) | {"task_hash": "f"*64}))
        self.refuse("TASK_PREVIEW_UNAVAILABLE", c.confirm_chinese_edit_task, **(confirmed(preview) | {"task_preview_id": "1"*32}))
        with patch.object(c.document, "edit", wraps=c.document.edit) as edit, patch.object(c, "cam_preview", side_effect=AssertionError):
            outcome = c.confirm_chinese_edit_task(**confirmed(preview))
            edit.assert_called_once()
        self.assertEqual((outcome["status"], outcome["readback_status"], outcome["revision"], outcome["writes_files"]),
                         ("applied", "current", before[0]["revision"]+1, False))
        self.assertEqual(self.state()[4:], before[4:])
        self.assertEqual(outcome["affected_entity_ids"], [b, arc])
        rows = outcome["entities"]
        self.assertEqual((rows[0]["geometry"]["center"], rows[1]["role"]), ([4.25, 4.875], "outline"))
        self.assertEqual(rows[1]["geometry"]["type"], "ARC")
        self.assertEqual(c.get_entity(c.document.id, a)["center"], [4.125, 5.25])
        self.assertEqual(c.get_entity(c.document.id, near)["center"], [4.125, 5.25])
        self.assertEqual([op["operation_id"] for op in outcome["newly_stale_operations"]], [planar, far])
        self.assertTrue(all(row["stale"] for row in outcome["newly_stale_operations"]))
        self.assertFalse(next(row for row in c.cam_list(c.document.id)["operations"] if row["operation_id"] == unrelated)["stale"])
        self.assertEqual(outcome, c.read_chinese_edit_result(**receipt(outcome)))
        self.assertEqual(outcome["result_hash"], canonical_digest({key: value for key, value in outcome.items()
                                                                   if key not in {"result_hash", "result_id"}}))
        self.refuse("TASK_RESULT_MISMATCH", c.read_chinese_edit_result, **(receipt(outcome) | {"result_hash": "0"*64}))
        self.refuse("STALE_DOCUMENT", c.read_chinese_edit_result, **(receipt(outcome) | {"expected_revision": preview["revision"]}))
        c.undo(**c.guard())
        self.assertIs(c.document.drawing, before[1])
        self.refuse("STALE_DOCUMENT", c.read_chinese_edit_result, **receipt(outcome))
        c.redo(**c.guard())
        self.refuse("TASK_RESULT_UNAVAILABLE", c.read_chinese_edit_result, **(receipt(outcome) | c.guard()))
        self.refuse("TASK_PREVIEW_UNAVAILABLE", c.confirm_chinese_edit_task, **(confirmed(preview) | c.guard()))

    def test_missing_hidden_locked_case_sensitive_ID_and_candidate_limit_no_partial_review(self):
        c = self.c
        for name in ("正常", "锁定", "隐藏", "冻结", "太多", "空层"):
            c.create_layer(name, **c.guard())
        visible = self.line((1, 1), (9, 3), "正常")
        locked = self.line((1, 1), (9, 3), "锁定")
        hidden = self.line((1, 1), (9, 3), "隐藏")
        ice = self.line((1, 1), (9, 3), "冻结")
        dense = [self.line((i, 15), (i+.125, 19), "太多") for i in range(27)]
        c.update_layer("锁定", locked=True, **c.guard())
        c.update_layer("隐藏", off=True, **c.guard())
        c.update_layer("冻结", frozen=True, **c.guard())
        c.select_entities([visible])
        task = "；".join([moving(visible), moving(locked), moving(hidden), moving(ice), moving("不存在"),
            "把图层「未建」的直线的轮廓角色设为忽略", "把图层「空层」的直线的轮廓角色清除",
            "把图层「太多」的直线平移X0.125毫米，Y0毫米"])
        before = self.state()
        with patch.object(c, "preview_edit_transaction", side_effect=AssertionError("blocked task tried S29")):
            report = self.resolve(task)
            self.assertEqual(report["status"], "blocked")
            rows = report["clauses"]
            self.assertEqual([row["status"] for row in rows],
                             ["unique", "locked", "hidden", "hidden", "missing", "missing_layer", "missing", "too_many"])
            self.assertEqual([row["candidates"][0]["blocked_reason"] for row in rows[1:4]],
                             ["LAYER_LOCKED", "LAYER_HIDDEN", "LAYER_HIDDEN"])
            self.assertIsNone(rows[2]["candidates"][0]["bounds_mm"])
            self.assertEqual(rows[-1]["candidate_count"], len(dense))
            self.assertTrue(rows[-1]["candidates_truncated"])
            self.assertEqual([row["entity_id"] for row in rows[-1]["candidates"]], dense[:24])
            self.refuse("CHINESE_TASK_BLOCKED", self.prepare, report, [{"clause_index": 7, "entity_id": dense[0]}])
            if visible.upper() != visible:
                self.assertEqual(self.resolve(moving(visible.upper()))["status"], "blocked")
        self.assertEqual(self.state(), before)

    def test_parser_is_total_and_fail_closed_without_replacing_an_existing_preview(self):
        a = self.line((9, 13), (17, 19))
        text = moving(a)
        preview = self.prepare(self.resolve(text))
        invalid = (text + "；删除其他文件", text + "；", text[:-2], "帮我把它挪一点", "把当前选区的圆平移X1毫米，Y2毫米",
                   text.replace("毫米", "米"), text.replace("，", ","), text.replace("-.375", "1e-9"),
                   moving(a, "+0.0000000000001", "0"), moving(a, "1000000000000.000000000001", "0"),
                   moving(a, "999999999999.99999", "0"), text.replace("+.125", "NaN"), text.replace("X", "×"),
                   role(a, "任意"), text + "\n", text + "。。", text + "，然后导出", "；".join([text]*13))
        for bad in invalid:
            self.refuse("INVALID_CHINESE_TASK", self.resolve, bad)
        # A malformed new request never revokes a successfully reviewed prior task.
        self.assertEqual(self.c.confirm_chinese_edit_task(**confirmed(preview))["readback_status"], "current")
        fresh = self.resolve(moving(a, ".000000000001", "0"))
        self.assertEqual(fresh["clauses"][0]["parameters"]["delta_mm"][0], 1e-12)
        # Correctly parsed nonzero decimal still must pass S29's actual point resolution.
        self.refuse("UNREPRESENTABLE_EDIT", self.prepare, fresh)

    def test_selection_ABA_latest_resolution_preserves_external_ticket_and_result_expiry(self):
        c = self.c
        a, b, near, *_ = self.close_circles()
        text = moving(a)
        initial = self.resolve(text)
        p = self.prepare(initial)
        c.select_entities([b])
        c.select_entities([a])
        c.select_entities([near])  # Back to the original native selection.
        self.refuse("STALE_SELECTION", self.prepare, initial)
        self.refuse("STALE_SELECTION", c.confirm_chinese_edit_task, **confirmed(p))
        old = self.prepare(self.resolve(text))
        external = c.preview_edit_transaction([{"operation": "move_entities", "entity_ids": [b], "delta_mm": [.25, 0.]}], **c.guard())
        self.resolve(text)  # Must retire old S30 but not the independent S29 ticket.
        i = c._edit_transaction_ticket
        self.assertEqual(i.id, external["preview_id"])
        self.refuse("TASK_PREVIEW_UNAVAILABLE", c.confirm_chinese_edit_task, **confirmed(old))
        result = c.confirm_edit_transaction(i.id, external["plan_hash"], c.document.id, c.document.revision,
                                            c.document.selection_epoch, confirmed=True)
        self.assertTrue(result["changed"])
        with patch("engraving.chinese_edit_task.monotonic", return_value=110):
            expiring = self.resolve(text)
        with patch("engraving.chinese_edit_task.monotonic", return_value=410):
            self.refuse("TASK_RESOLUTION_UNAVAILABLE", self.prepare, expiring)
        one = self.prepare(self.resolve(text))
        two = self.resolve(moving(b))
        self.resolve(text)  # semantic ABA: same string/digest does not restore old confirmation
        self.refuse("TASK_PREVIEW_UNAVAILABLE", c.confirm_chinese_edit_task, **confirmed(one))
        self.refuse("TASK_RESOLUTION_MISMATCH", self.prepare, two)
        ready = self.prepare(self.resolve(moving(a, "0", "-0")))
        before = self.state()
        applied = c.confirm_chinese_edit_task(**confirmed(ready))
        self.assertEqual(applied["status"], "no_change")
        self.assertEqual(self.state(), before)
        self.assertEqual(c.read_chinese_edit_result(**receipt(applied)), applied)
        self.resolve(moving(b))  # A fresh resolution never revokes a current completed readback.
        self.assertEqual(c.read_chinese_edit_result(**receipt(applied)), applied)
        self.refuse("TASK_PREVIEW_UNAVAILABLE", c.confirm_chinese_edit_task, **confirmed(ready))
        c.select_entities([a])
        self.refuse("STALE_SELECTION", c.read_chinese_edit_result, **receipt(applied))
        self.refuse("TASK_RESULT_UNAVAILABLE", c.read_chinese_edit_result,
                    **(receipt(applied) | {"expected_selection_epoch": c.document.selection_epoch}))

    def test_reentrant_new_intent_blocks_old_and_late_refresh_cannot_fake_current_result(self):
        c = self.c
        a = self.line((4.125, 5), (12, 19.25))
        b = self.line((24., -12.), (42.125, -1.375))
        staged = self.prepare(self.resolve(moving(a)))
        native = c._build_edit_transaction
        new_resolution = []
        def new_during_validation(*args, **kwargs):
            review = native(*args, **kwargs)
            new_resolution.append(self.resolve(moving(b)))
            return review
        with patch.object(c, "_build_edit_transaction", side_effect=new_during_validation):
            self.refuse("EDIT_PREVIEW_UNAVAILABLE", c.confirm_chinese_edit_task, **confirmed(staged))
        next_plan = self.prepare(new_resolution[0])
        original_revision = c.document.revision
        original_a = c.get_entity(c.document.id, a)["start"]
        def followup():
            c.on_change = None
            c.move_entities([a], (.5, 0.), **c.guard())
        c.on_change = followup
        output = c.confirm_chinese_edit_task(**confirmed(next_plan))
        self.assertEqual((output["changed"], output["status"], output["revision"], output["readback_status"]),
                         (True, "applied", original_revision+1, "unavailable"))
        self.assertEqual(output["readback_error"]["code"], "STALE_DOCUMENT")
        self.assertIsNone(output["result_id"])
        self.assertNotIn("entities", output)
        self.assertNotIn("newly_stale_operations", output)
        self.assertEqual(c.get_entity(c.document.id, a)["start"], [original_a[0]+.5, original_a[1]])
        self.assertEqual(c.get_entity(c.document.id, b)["start"], [24.125, -12.375])
        self.assertEqual(c.document.revision, original_revision+2)

    def test_registered_MCP_same_native_drawing_options_and_actual_readback_no_destination(self):
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.workspace)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        self.c = c = window.commands
        c.create_layer("图层 B", **c.guard())
        a = self.line((-13.75, 6.125), (2.375, 15.25), "图层 B")
        b = self.line((8.5, -5.25), (27.25, -4.125))
        c.select_entities([b])
        text = f"把图层「图层 B」的直线平移X.1毫米，Y-.3毫米；{role(a, '区域')}"
        before = self.state()
        def request(ws, target, args):
            previous = c.on_change
            c.on_change = None
            try:
                return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                                   json.dumps({"tool": target, "arguments": args}).encode())
            finally:
                c.on_change = previous
        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.workspace)
                names = ("resolve_chinese_edit_task", "preview_chinese_edit_task", "confirm_chinese_edit_task", "read_chinese_edit_result")
                schemas = {tool.name: tool.input_schema for tool in await api.list_tools()}
                for name in names:
                    self.assertFalse(schemas[name]["additionalProperties"])
                    self.assertNotIn("path", schemas[name]["properties"])
                    self.assertNotIn("output_path", schemas[name]["properties"])
                async def invoke(i, args):
                    return (await api.call_tool(names[i], args)).structured_content
                args = {"task": text, **c.guard()}
                with self.assertRaises(ToolError):
                    await invoke(0, args | {"output_path": "untouched.dxf"})
                resolution = (await invoke(0, args))["result"]
                self.assertEqual(resolution["status"], "ready")
                prep_args = args | dict(resolution_hash=resolution["resolution_hash"],
                                        expected_selection_epoch=resolution["selection_epoch"], choices=[])
                with self.assertRaises(ToolError):
                    await invoke(1, prep_args | {"choices": [{"clause_index": 0, "entity_id": a, "force": True}]})
                preview = (await invoke(1, prep_args))["result"]
                self.assertEqual(self.state(), before)
                with self.assertRaises(ToolError):
                    await invoke(2, confirmed(preview) | {"export": True})
                with self.assertRaises(ToolError):
                    await invoke(2, confirmed(preview, "true"))
                self.assertEqual((await invoke(2, confirmed(preview, False)))["error"]["code"], "CONFIRMATION_REQUIRED")
                outcome = (await invoke(2, confirmed(preview)))["result"]
                self.assertEqual((outcome["entities"][0]["geometry"]["start"], outcome["entities"][0]["role"]),
                                 ([-13.75+.1, 6.125-.3], "region"))
                self.assertEqual((await invoke(3, receipt(outcome)))["result"], outcome)
                self.assertEqual((await invoke(2, confirmed(preview)))["error"]["code"], "STALE_DOCUMENT")
                self.assertEqual(c.document.selection, (b,))
                self.assertEqual(self.state()[4:], before[4:])
        asyncio.run(run())
        window.refresh()
        app.processEvents()
        self.assertEqual({item.entity_id for item in window.canvas.scene().selectedItems()}, {b})
