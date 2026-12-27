"""A112: local acceptance for explicit, read-only edit intention verification."""

import asyncio
from contextlib import ExitStack
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.cam import canonical_digest
from engraving.catalog_bridge import registered_catalog_tools
from engraving.commands import Commands, PUBLIC_TOOLS
from engraving.document import Document, WorkbenchError
from engraving.handoff_context import context_arguments, workspace_key
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server


TOOL = "validate_edit_intent"


def move(ids, x, y):
    return {"operation": "move_entities", "entity_ids": list(ids), "delta_mm": [x, y]}


def roles(*pairs):
    return {"operation": "set_contour_roles",
            "assignments": [{"entity_id": key, "role": role} for key, role in pairs]}


class IntentTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.c = Commands()
        (self.workspace / "keep.txt").write_bytes(b"synthetic, keep unchanged\n")

    def circle(self, x, y=4, layer="0"):
        return self.c.create_circle((x, y), 2, layer=layer, **self.c.guard())["entity_id"]

    def line(self, start, end, layer="0"):
        return self.c.create_line(start, end, layer=layer, **self.c.guard())["entity_id"]

    def state(self):
        c, d = self.c, self.c.document
        s = c._chinese_edit_tasks
        return (d, d.drawing, c.get_document(), d.selection, d.selection_epoch, tuple(d._history),
                d._index, d._saved, c._edit_transaction_ticket, c._edit_transaction_confirming,
                c._edit_transaction_generation, s.resolution, s.preview, s.receipt, s.confirming,
                s._resolution_generation, s._confirmation_generation,
                {p.name: p.read_bytes() for p in self.workspace.iterdir() if p.is_file()})

    def context(self):
        return context_arguments(self.c.call_local("get_document", {"review_selection": True}, self.workspace))

    def arguments(self, steps, **overrides):
        return {"units": "mm", "steps": steps, **self.context()} | overrides

    def validate(self, steps, **overrides):
        return self.c.call_local(TOOL, self.arguments(steps, **overrides), self.workspace)

    def raw(self, args, workspace=None):
        return LocalCommandServer._execute(SimpleNamespace(commands=self.c,
                                            workspace=self.workspace if workspace is None else workspace),
                                           json.dumps({"tool": TOOL, "arguments": args}).encode())

    def refuse(self, code, args):
        before = self.state()
        with self.assertRaises(WorkbenchError) as err:
            self.c.call_local(TOOL, args, self.workspace)
        self.assertEqual(err.exception.code, code, str(err.exception))
        self.assertEqual(self.state(), before)
        raw = self.raw(args)
        self.assertFalse(raw["ok"])
        self.assertEqual(raw["error"]["code"], code, raw)
        self.assertNotIn("result", raw)
        self.assertEqual(self.state(), before)
        return str(err.exception)

    def test_single_selected_right_two_mm_matches_existing_fixed_chinese_wizard(self):
        c = self.c
        c.create_layer("同形轮廓", **c.guard())
        unrelated = self.circle(-5, layer="同形轮廓")
        chosen = self.circle(-5)
        c.select_entities([chosen])
        before = self.state()
        plan = [move([chosen], 2, 0)]
        report = self.validate(plan)
        self.assertEqual(report["scope"], "edit_intent_validation")
        self.assertEqual(report["status"], "validated")
        self.assertEqual(report["units"], "mm")
        self.assertEqual(report["steps"], plan)
        self.assertEqual(report["targeted_entity_ids"], [chosen])
        self.assertEqual(report["targets"], [{"id": chosen, "selection_index": 0, "layer": "0", "type": "CIRCLE"}])
        self.assertEqual(report["selection_count"], 1)
        self.assertFalse(report["applied"])
        self.assertFalse(report["writes_files"])
        self.assertTrue(report["preview_required"])
        self.assertTrue(report["confirmation_required"])
        self.assertNotIn("preview_id", report)
        self.assertNotIn("plan_hash", report)
        self.assertNotIn("edit_preview", report)
        self.assertEqual(report["intent_hash"], canonical_digest({k: v for k, v in report.items() if k != "intent_hash"}))
        self.assertEqual(self.state(), before)
        self.assertEqual(c.get_entity(c.document.id, chosen)["center"], [-5, 4])
        self.assertEqual(c.get_entity(c.document.id, unrelated)["center"], [-5, 4])
        # Independent S30 existing wizard path still gives exactly the proposed +X, zero-Y step.
        task = f"把对象「{chosen}」平移 X2毫米，Y0毫米"
        resolved = c.resolve_chinese_edit_task(task, **c.guard())
        trial = c.preview_chinese_edit_task(task, resolved["resolution_hash"], c.document.id,
                                           c.document.revision, c.document.selection_epoch, [])
        effect = trial["edit_preview"]["steps"][0]
        self.assertEqual(effect["parameters"], {"entity_ids": [chosen], "delta_mm": [2, 0]})
        self.assertEqual(effect["effects"][0]["after"]["geometry"]["center"], [-3, 4])
        self.assertEqual(c.get_entity(c.document.id, chosen)["center"], [-5, 4])
        self.assertEqual(c.document.selection, (chosen,))

    def test_multi_select_explicit_subset_and_ordered_steps_never_infer_other_targets(self):
        c = self.c
        a, b, spare = self.circle(4), self.line((1, 2), (4, 8)), self.circle(21)
        c.select_entities([spare, b, a])
        plan = [move([a, b], 2.5, -1.25), roles((b, "region"), (a, None)),
                move([a], -2.5, 1.25)]
        before = self.state()
        report = self.validate(plan)
        self.assertEqual(report["steps"], plan)
        self.assertEqual(report["targeted_entity_ids"], [a, b])
        self.assertEqual([item["selection_index"] for item in report["targets"]], [2, 1])
        self.assertEqual(report["selection_count"], 3)
        self.assertEqual(self.state(), before)
        self.assertNotEqual(report["intent_hash"], self.validate(plan[::-1])["intent_hash"])
        self.assertEqual(self.state(), before)

    def test_missing_units_and_strict_direct_or_raw_fields_never_infer_parameters(self):
        a = self.circle(0)
        self.c.select_entities([a])
        good = self.arguments([move([a], 2, 0)])
        for required in good:
            with self.subTest(missing=required):
                self.refuse("INVALID_ARGUMENT", {k: v for k, v in good.items() if k != required})
        for units in (None, "", "MM", "cm", "inch", True):
            with self.subTest(units=units):
                self.refuse("INVALID_INTENT_UNITS", good | {"units": units})
        for extra in ("workspace", "path", "confirmed", "task"):
            self.refuse("INVALID_ARGUMENT", good | {extra: "not accepted"})
        for bad in ([], [move([], 2, 0)], [move([a, a], 2, 0)], [move([a], True, 0)],
                    [move([a], "2", 0)], [move([a], float("nan"), 0)], [move([a], float("inf"), 0)],
                    [move([a], 10**12 + 1, 0)], [move([a], 1, 0) | {"units": "mm"}],
                    [{"operation": "move_entities", "entity_ids": [a], "delta_mm": [2]}],
                    [{"operation": "move_entities", "delta_mm": [2, 0]}],
                    [{"operation": "move_entities", "entity_ids": [a]}],
                    [{"operation": "copy_entities", "entity_ids": [a], "delta_mm": [2, 0]}],
                    [{"operation": "set_contour_roles", "assignments": [{"entity_id": a}]}],
                    [roles((a, "unknown"))], [roles((a, "region"), (a, None))]):
            with self.subTest(bad=bad):
                self.refuse("INVALID_EDIT_PLAN", good | {"steps": bad})

    def test_wrong_explicit_ids_hidden_locked_and_no_selection(self):
        c = self.c
        a, b = self.circle(0), self.circle(0)
        c.create_layer("参照", **c.guard())
        locked = self.circle(15, layer="参照")
        c.update_layer("参照", locked=True, **c.guard())
        c.create_layer("隐层", **c.guard())
        hidden = self.circle(25, layer="隐层")
        c.update_layer("隐层", off=True, **c.guard())
        c.select_entities([])
        self.refuse("NO_SELECTION", self.arguments([move([a], 2, 0)]))
        c.select_entities([a, locked])
        self.refuse("TARGET_NOT_SELECTED", self.arguments([move([b], 2, 0)]))
        self.refuse("UNKNOWN_ENTITY", self.arguments([move(["not-present"], 2, 0)]))
        self.refuse("LAYER_NOT_EDITABLE", self.arguments([move([hidden], 2, 0)]))
        message = self.refuse("LAYER_NOT_EDITABLE",
                              self.arguments([move([a], 2, 0), roles((locked, "outline"))]))
        self.assertIn("步骤 2", message)
        # A malformed selected-object source cannot claim it will preserve the selection.
        c.document.selection = (a, hidden)
        self.refuse("INVALID_EDIT_SOURCE", self.arguments([move([a], 2, 0)]))

    def test_late_stage_geometric_precision_refusal_and_net_noop(self):
        c = self.c
        a = self.line((2, 4), (8, 7))
        far = self.line((900_000_000_000., 4), (900_000_000_005., 9))
        c.select_entities([a, far])
        args = self.arguments([move([a], 2, 0), move([far], .1, 0)])
        message = self.refuse("UNREPRESENTABLE_EDIT", args)
        self.assertIn("步骤 2", message)
        before = self.state()
        okay = self.validate([move([a], 2, 0), move([far], .125, 0), move([a], -2, 0)])
        self.assertEqual(okay["steps"][1]["delta_mm"], [.125, 0])
        zero = self.validate([move([a], -0.0, 0), roles((a, None))])
        self.assertEqual(zero["steps"][0]["delta_mm"], [0, 0])
        self.assertEqual(self.state(), before)

    def test_workspace_document_revision_epoch_and_bound_path_are_required(self):
        c = self.c
        a = self.circle(1)
        c.select_entities([a])
        good = self.arguments([move([a], 2, 0)])
        other = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.refuse("WORKSPACE_MISMATCH", good | {"expected_workspace_key": workspace_key(other)})
        self.refuse("INVALID_ARGUMENT", good | {"expected_workspace_key": "wrong-format"})
        self.refuse("STALE_DOCUMENT", good | {"expected_document_id": "wrong-project"})
        self.refuse("STALE_DOCUMENT", good | {"expected_revision": good["expected_revision"] + 1})
        self.refuse("STALE_SELECTION", good | {"expected_selection_epoch": good["expected_selection_epoch"] + 1})
        for field in ("expected_revision", "expected_selection_epoch"):
            for value in (False, -1, None):
                self.refuse("INVALID_ARGUMENT", good | {field: value})
        self.refuse("INVALID_ARGUMENT", good | {key: None for key in self.context()})
        c.save_project_as(other / "outside.cad.json", **c.guard())
        # Preserve the original complete context; current project is outside the bound root.
        self.refuse("WORKSPACE_MISMATCH", good)
        outside = self.raw(good, other)
        self.assertEqual(outside["error"]["code"], "WORKSPACE_MISMATCH")

    def test_selection_aba_and_edit_undo_reject_old_proposals(self):
        c = self.c
        a, b = self.circle(0), self.circle(8)
        c.select_entities([a])
        before = self.arguments([move([a], 2, 0)])
        c.select_entities([b])
        c.select_entities([a])
        self.refuse("STALE_SELECTION", before)
        before = self.arguments([move([a], 2, 0)])
        c.move_entities([a], [1, 0], **c.guard())
        c.undo(**c.guard())
        self.refuse("STALE_DOCUMENT", before)
        self.assertEqual(self.validate([move([a], 2, 0)])["targeted_entity_ids"], [a])

    def test_late_selection_change_and_same_context_document_replacement_return_no_report(self):
        c = self.c
        a, b = self.circle(0), self.circle(9)
        c.select_entities([a])
        args = self.arguments([move([a], 2, 0)])
        real = c._build_edit_transaction

        def choose_away_back(*parameters):
            report = real(*parameters)
            c.select_entities([b])
            c.select_entities([a])
            return report

        with patch.object(c, "_build_edit_transaction", side_effect=choose_away_back):
            self.assertEqual(self.raw(args)["error"]["code"], "STALE_SELECTION")
        self.assertEqual(c.get_entity(c.document.id, a)["center"], [0, 4])
        self.assertEqual(c.document.selection, (a,))
        old = c.document
        args = self.arguments([move([a], 2, 0)])

        def replace_same_fields(*parameters):
            report = real(*parameters)
            replacement = Document(old.drawing)
            replacement.id = old.id
            replacement.revision = old.revision
            replacement.selection = old.selection
            replacement.selection_epoch = old.selection_epoch
            replacement._saved = old._saved
            c.document = replacement
            return report

        with patch.object(c, "_build_edit_transaction", side_effect=replace_same_fields):
            self.assertEqual(self.raw(args)["error"]["code"], "STALE_DOCUMENT")
        self.assertIsNot(c.document, old)
        self.assertIs(c.document.drawing, old.drawing)

    def test_does_not_replace_existing_s29_or_chinese_ticket_or_touch_redo(self):
        c = self.c
        a = self.circle(0)
        self.circle(8)
        c.undo(**c.guard())
        c.select_entities([a])
        task = f"把对象「{a}」平移 X1毫米，Y0毫米"
        resolved = c.resolve_chinese_edit_task(task, **c.guard())
        chinese = c.preview_chinese_edit_task(task, resolved["resolution_hash"], c.document.id,
                                             c.document.revision, c.document.selection_epoch, [])
        before = self.state()
        self.assertTrue(c.document.can_redo)
        with ExitStack() as stack:
            for name in ("preview_edit_transaction", "confirm_edit_transaction", "_dismiss_edit_transaction_preview",
                         "resolve_chinese_edit_task", "preview_chinese_edit_task", "confirm_chinese_edit_task",
                         "cam_preview", "_changed"):
                stack.enter_context(patch.object(c, name, side_effect=AssertionError(name)))
            stack.enter_context(patch.object(c.document, "edit", side_effect=AssertionError("live edit")))
            valid = self.validate([move([a], 2, 0)])
            self.assertTrue(valid["preview_required"])
            self.validate([move([a], 0, 0)])
            self.refuse("INVALID_EDIT_PLAN", self.arguments([move([a], 1, 0), move([], 2, 0)]))
        self.assertEqual(self.state(), before)
        self.assertTrue(c._chinese_edit_task_preview_is_current(chinese["task_preview_id"], chinese["task_hash"]))
        # An independent ordinary S29 ticket has its own lifetime.
        ordinary = c.preview_edit_transaction([move([a], 3, 0)], **c.guard())
        before = self.state()
        self.validate([move([a], 2, 0)])
        self.assertEqual(self.state(), before)
        self.assertTrue(c._edit_transaction_preview_is_current(
            ordinary["preview_id"], ordinary["plan_hash"], c.document.id, c.document.revision, c.document.selection_epoch))

    def test_registered_strict_mcp_and_return_context_validation(self):
        c = self.c
        a = self.circle(0)
        c.select_entities([a])
        before = self.state()
        good = self.arguments([move([a], 2, 0)])
        other = Path(self.enterContext(TemporaryDirectory())).resolve()

        def request(ws, name, args):
            self.assertEqual(name, TOOL)
            return self.raw(args, ws)

        async def exercise():
            api = make_server(self.workspace)
            tools = {tool.name: tool.input_schema for tool in await api.list_tools()}
            self.assertEqual(set(tools), PUBLIC_TOOLS)
            schema = tools[TOOL]
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(set(schema["required"]), set(good))
            self.assertEqual(set(schema["properties"]), set(good))
            catalogue = registered_catalog_tools(self.workspace)[TOOL]
            self.assertTrue(catalogue.admitted)
            self.assertTrue(catalogue.strict)
            self.assertEqual(catalogue.effect, "read")
            with patch("engraving.mcp_bridge.request_tool", side_effect=request) as transport:
                for key in good:
                    with self.assertRaises(ToolError):
                        await api.call_tool(TOOL, {k: v for k, v in good.items() if k != key})
                for args in (good | {"units": "cm"}, good | {"workspace": "not accepted"},
                             good | {"confirmed": True}, good | {"expected_selection_epoch": False},
                             good | {"steps": [move([a], False, 0)]},
                             good | {"steps": [move([a], 2, 0) | {"path": "other"}]},
                             good | {"steps": [{"operation": "move_entities", "delta_mm": [2, 0]}]}):
                    with self.assertRaises(ToolError):
                        await api.call_tool(TOOL, args)
                transport.assert_not_called()
                mismatch = (await api.call_tool(TOOL, good | {
                    "expected_workspace_key": workspace_key(other)})).structured_content
                self.assertEqual(mismatch["error"]["code"], "WORKSPACE_MISMATCH")
                transport.assert_not_called()
                result = (await api.call_tool(TOOL, good)).structured_content
                self.assertEqual(result["result"], self.validate([move([a], 2, 0)]))
                transport.assert_called_once()
            valid = self.validate([move([a], 2, 0)])
            for modification, error in (
                ({"workspace_key": workspace_key(other)}, "WORKSPACE_MISMATCH"),
                ({"document_id": "wrong"}, "STALE_DOCUMENT"),
                ({"selection_epoch": good["expected_selection_epoch"] + 1}, "STALE_SELECTION"),
                ({"steps": [move([a], 9, 0)]}, "INVALID_INTENT_RESPONSE"),
                ({"preview_id": "unexpected"}, "INVALID_INTENT_RESPONSE"),
                ({"writes_files": True}, "INVALID_INTENT_RESPONSE"),
                ({"applied": True}, "INVALID_INTENT_RESPONSE"),
            ):
                with patch("engraving.mcp_bridge.request_tool",
                           return_value={"ok": True, "result": valid | modification}):
                    refused = (await api.call_tool(TOOL, good)).structured_content
                    self.assertEqual(refused["error"]["code"], error)
                    self.assertNotIn("result", refused)

        asyncio.run(exercise())
        self.assertEqual(self.state(), before)
