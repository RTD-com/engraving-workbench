"""S29 real Commands/MCP ordered edit preview, staged commit and one undo."""

import asyncio
from fractions import Fraction
import json
from math import nextafter, inf
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving.cam import canonical_digest
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s13_machining_setup import SPEC, attach_existing


def move(ids, x, y):
    return {"operation": "move_entities", "entity_ids": ids, "delta_mm": [x, y]}


def roles(*pairs):
    return {"operation": "set_contour_roles", "assignments": [{"entity_id": key, "role": role} for key, role in pairs]}


class EditTransactionTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.workspace / "sentinel.txt").write_bytes(b"public synthetic file, unchanged\n")
        self.c = Commands()

    def state(self):
        doc = self.c.document
        return (self.c.get_document(), doc.drawing, tuple(doc._history), doc._index, doc.selection, doc.selection_epoch,
                {p.name: p.read_bytes() for p in self.workspace.iterdir()})

    def assert_refusal(self, code, call, *args, **kwargs):
        before = self.state()
        with self.assertRaises(WorkbenchError) as err:
            call(*args, **kwargs)
        self.assertEqual(err.exception.code, code, str(err.exception))
        self.assertEqual(self.state(), before)
        return str(err.exception)

    def preview(self, steps):
        return self.c.preview_edit_transaction(steps, **self.c.guard())

    @staticmethod
    def confirm_args(p, confirmed=True):
        return {"preview_id": p["preview_id"], "plan_hash": p["plan_hash"], "document_id": p["document_id"],
                "expected_revision": p["revision"], "expected_selection_epoch": p["selection_epoch"], "confirmed": confirmed}

    def line(self, a, b, layer="0"):
        return self.c.create_line(a, b, layer=layer, **self.c.guard())["entity_id"]

    def cam_rows(self):
        return self.c.cam_list(self.c.document.id)["operations"]

    def test_review_precise_near_far_points_order_newly_stale_and_one_undo_redo(self):
        c = self.c
        for name in ("近区木纹", "远区弧", "保护"):
            c.create_layer(name, **c.guard())
        a = self.line((4.125, -7.75), (19.625, 2.25), "近区木纹")
        x, y = 695_000.5, -462_000.25
        arc = c.create_arc((x+2, y+5), (x+6, y+1), (x+10, y+5), layer="远区弧", **c.guard())["entity_id"]
        still = self.line((30, 8), (55, 12), "保护")
        older = self.line((-54, -41), (-40, -32), "保护")
        c.set_contour_roles([{"entity_id": a, "role": "on_line"}], **c.guard())
        regular = attach_existing(c, [a], SPEC | {"work_origin_mm": [0., -10.]}, request_id="regular")
        unrelated = attach_existing(c, [still], SPEC | {"work_origin_mm": [20., 0.]}, request_id="unchanged")
        stale_already = attach_existing(c, [older], SPEC | {"work_origin_mm": [-60., -50.]}, request_id="older")
        c.move_entities([older], [0.125, 0], **c.guard())
        far_op = attach_existing(c, [arc], SPEC | {"work_origin_mm": [x-4, y-4]}, request_id="far")
        c.cam_set_enabled(far_op, False, **c.guard())
        c.select_entities([older, still])
        state, calls = self.state(), []
        c.on_change = lambda: calls.append(c.document.revision)
        batch = [move([arc], 0.125, -0.375), move([a], 0.1, -0.3),
                 roles((a, "outline"), (older, "ignore")), move([a], 0.25, 0.)]
        with patch.object(c, "cam_preview", side_effect=AssertionError("editing may not calculate paths")):
            plan = self.preview(batch)
            self.assertEqual(self.state(), state)
            self.assertEqual(calls, [])
            self.assertEqual(plan["scope"], "edit_transaction_preview")
            self.assertTrue(plan["confirmation_required"])
            self.assertEqual(plan["expires_in_seconds"], 300)
            self.assertTrue(plan["changed"])
            self.assertEqual(plan["targeted_entity_ids"], [arc, a, older])
            self.assertEqual(plan["affected_entity_ids"], [arc, a, older])
            self.assertEqual([entry["index"] for entry in plan["steps"]], [0, 1, 2, 3])
            self.assertEqual([entry["operation"] for entry in plan["steps"]], [row["operation"] for row in batch])
            self.assertEqual(plan["steps"][0]["parameters"], {"entity_ids": [arc], "delta_mm": [0.125, -0.375]})
            self.assertEqual(plan["steps"][2]["parameters"], {"assignments": batch[2]["assignments"]})
            far = plan["steps"][0]["effects"][0]
            original, revised = far["before"]["geometry"], far["after"]["geometry"]
            self.assertEqual(revised, {**original, "center": [original["center"][0]+.125, original["center"][1]-.375]})
            self.assertEqual(far["after"]["bounds_mm"]["min_x"], x+2.125)
            self.assertEqual(far["after"]["bounds_mm"]["min_y"], y+0.625)
            near = plan["steps"][1]["effects"][0]
            self.assertEqual(near["before"]["geometry"]["start"], [4.125, -7.75])
            self.assertEqual(near["after"]["geometry"]["start"], [4.125+0.1, -7.75-0.3])
            self.assertEqual(near["after"], plan["steps"][2]["effects"][0]["before"])
            self.assertEqual(plan["steps"][2]["effects"][0]["after"]["role"], "outline")
            self.assertEqual(plan["steps"][2]["effects"][0]["after"], plan["steps"][3]["effects"][0]["before"])
            stale = plan["newly_stale_operations"]
            self.assertEqual(stale, [{"operation_id": regular, "kind": "planar", "enabled": True,
                                      "stale_reasons": ["OPERATION_GEOMETRY_CHANGED", "OPERATION_DEPENDENCIES_CHANGED"]},
                                     {"operation_id": far_op, "kind": "planar", "enabled": False,
                                      "stale_reasons": ["OPERATION_GEOMETRY_CHANGED"]}])
            digest = {k: v for k, v in plan.items() if k not in {"plan_hash", "preview_id", "confirmation_required", "expires_in_seconds"}}
            self.assertEqual(plan["plan_hash"], canonical_digest(digest))
            original_doc = c.document
            with patch.object(original_doc, "edit", wraps=original_doc.edit) as live_edit:
                answer = c.confirm_edit_transaction(**self.confirm_args(plan))
                live_edit.assert_called_once()
            self.assertEqual(calls, [plan["revision"]+1])
            self.assertEqual(answer, {"document_id": c.document.id, "revision": plan["revision"]+1,
                                      "selection_epoch": plan["selection_epoch"], "plan_hash": plan["plan_hash"], "changed": True,
                                      "affected_entity_ids": [arc, a, older], "newly_stale_operations": stale})
        self.assertEqual(c.document.selection, state[4])
        self.assertEqual(c.document.drawing.cam_operations, state[1].cam_operations)
        self.assertEqual(c.get_entity(c.document.id, a)["start"], [4.125+.1+.25, -7.75-.3])
        statuses = {row["operation_id"]: row["stale"] for row in self.cam_rows()}
        self.assertEqual(statuses, {regular: True, unrelated: False, stale_already: True, far_op: True})
        after = self.state()
        c.undo(**c.guard())
        self.assertIs(c.document.drawing, state[1])
        self.assertEqual(self.cam_rows()[0]["stale"], False)
        c.redo(**c.guard())
        self.assertIs(c.document.drawing, after[1])
        self.assertEqual(self.state()[-3:], state[-3:])
        self.assert_refusal("STALE_DOCUMENT", c.confirm_edit_transaction, **self.confirm_args(plan))
        self.assert_refusal("EDIT_PREVIEW_UNAVAILABLE", c.confirm_edit_transaction,
                            **(self.confirm_args(plan) | c.guard()))

    def test_late_step_layer_limit_failure_and_inexact_far_move_abort_entire_batch(self):
        c = self.c
        c.create_layer("锁定区", **c.guard())
        c.create_layer("关闭区", **c.guard())
        a = self.line((4.125, 2.75), (9.125, 7.25))
        locked = self.line((11, 1), (15, 4), "锁定区")
        hidden = self.line((31, -1), (35, 2), "关闭区")
        far = self.line((900_000_000_000., 8.), (900_000_000_005., 11.))
        edge = self.line((999_999_999_999.5, 10.), (999_999_999_999.75, 11.))
        c.update_layer("锁定区", locked=True, **c.guard())
        c.update_layer("关闭区", off=True, **c.guard())
        c.select_entities([a, locked])
        no_stage_writes = patch.object(c.document, "edit", side_effect=AssertionError("preview edits the live document"))
        with no_stage_writes:
            for last, code in ((roles((locked, "region")), "LAYER_NOT_EDITABLE"),
                               (move([hidden], 1, 0), "LAYER_NOT_EDITABLE"),
                               (move([far], .1, .125), "UNREPRESENTABLE_EDIT"),
                               (move([a], 1e-40, .125), "UNREPRESENTABLE_EDIT"),
                               (move([edge], 1., 0.), "INVALID_EDIT_PLAN"),
                               (move(["nonexistent"], .125, 0), "UNKNOWN_ENTITY")):
                detail = self.assert_refusal(code, self.preview, [move([a], .125, -0.375), last])
                self.assertIn("步骤 2", detail)
        after = self.preview([move([far], .25, .375)])
        before, after_geo = (after["steps"][0]["effects"][0][key]["geometry"] for key in ("before", "after"))
        self.assertEqual(Fraction(after_geo["start"][0])-Fraction(before["start"][0]), Fraction(1, 4))
        self.assertEqual(Fraction(after_geo["end"][1])-Fraction(before["end"][1]), Fraction(3, 8))
        self.assert_refusal("INVALID_EDIT_PLAN", self.preview, [move([a, a], 1, 0)])
        self.assert_refusal("INVALID_EDIT_PLAN", self.preview, [roles((a, "outline"), (a, "ignore"))])
        self.assert_refusal("INVALID_EDIT_PLAN", self.preview, [move([a], True, 1)])
        self.assert_refusal("INVALID_EDIT_PLAN", self.preview, [move([a], 1e500, 1)])
        self.assert_refusal("INVALID_EDIT_PLAN", self.preview, [move([a], .2, .3) | {"path": "outside.cad.json"}])
        for field in ("MAX_DOCUMENT_ENTITIES", "MAX_STAGE_POINT_WORK", "MAX_REPORT_POINTS", "MAX_REPORT_BYTES"):
            with patch("engraving.edit_transaction."+field, 1):
                self.assert_refusal("EDIT_PLAN_LIMIT", self.preview, [move([a], .125, 0)])

    def test_resolving_real_axis_spans_is_required_even_within_translation_tolerance(self):
        c = self.c
        base = float(2**19 - 2)
        tiny_width = nextafter(base, inf)
        legal_width = nextafter(tiny_width, inf)
        line = self.line((base, 2), (tiny_width, 3))
        poly = c.create_polyline([(base, -4, 0), (tiny_width, -2, 0), (base + 0.25, 0, 0)], False,
                                 **c.guard())["entity_id"]
        neighbor = self.line((base, 17.25), (legal_width, 19.5))
        self.assertEqual(base + 2, tiny_width + 2)  # At the new binade X loses one bit.
        self.assertGreater(legal_width + 2, base + 2)
        for item in (line, poly):
            reason = self.assert_refusal("UNREPRESENTABLE_EDIT", self.preview, [move([item], 2., 0.)])
            self.assertIn("单轴跨度", reason)
        verified = self.preview([move([neighbor], 2., .125)])
        self.assertGreater(verified["steps"][0]["effects"][0]["after"]["bounds_mm"]["width"], 0.)

    def test_exact_net_noop_preserves_redo_and_never_replays_same_ticket(self):
        c = self.c
        a = self.line((-24.5, -9.125), (17.5, 3.25))
        b = self.line((10, 20), (30, 40))
        c.undo(**c.guard())
        c.select_entities([a])
        c.on_change = lambda: self.fail("a net no-op refreshed the window")
        steps = [move([a], .125, -.375), roles((a, "ignore")), move([a], -.125, .375), roles((a, None)),
                 move([a], -0.0, 0)]
        before = self.state()
        plan = self.preview(steps)
        self.assertTrue(all(row["effects"][0]["changed"] for row in plan["steps"][:-1]))
        self.assertFalse(plan["steps"][-1]["effects"][0]["changed"])
        self.assertEqual(plan["targeted_entity_ids"], [a])
        self.assertFalse(plan["changed"])
        self.assertEqual(plan["affected_entity_ids"], [])
        self.assertEqual(plan["newly_stale_operations"], [])
        with patch.object(c.document, "edit", side_effect=AssertionError("no-op changed history")):
            result = c.confirm_edit_transaction(**self.confirm_args(plan))
            self.assertFalse(result["changed"])
        self.assertEqual(self.state(), before)
        self.assertTrue(c.document.can_redo)
        self.assert_refusal("EDIT_PREVIEW_UNAVAILABLE", c.confirm_edit_transaction, **self.confirm_args(plan))
        fresh = self.preview(steps)
        self.assertNotEqual(fresh["preview_id"], plan["preview_id"])
        self.assertEqual(fresh["plan_hash"], plan["plan_hash"])
        self.assert_refusal("EDIT_PREVIEW_UNAVAILABLE", c.confirm_edit_transaction, **self.confirm_args(plan))
        self.assertFalse(c.confirm_edit_transaction(**self.confirm_args(fresh))["changed"])
        c.on_change = None
        c.redo(**c.guard())
        self.assertEqual(c.get_entity(c.document.id, b)["id"], b)

    def test_permission_context_and_ticket_lifetime_latest_file_swap_aba_and_timeout(self):
        c = self.c
        a = self.line((0, 0), (16, 5))
        b = self.line((20, 8), (34, 18))
        c.select_entities([a])
        steps = [move([b], .125, .375)]
        plan = self.preview(steps)
        self.assert_refusal("CONFIRMATION_REQUIRED", c.confirm_edit_transaction, **self.confirm_args(plan, False))
        self.assert_refusal("INVALID_ARGUMENT", c.confirm_edit_transaction, **self.confirm_args(plan, "true"))
        self.assert_refusal("PREVIEW_MISMATCH", c.confirm_edit_transaction, **(self.confirm_args(plan) | {"plan_hash": "f"*64}))
        other = Commands()
        other.document = c.document  # Model reinstall/restart: same drawing is not a live ticket in another instance.
        self.assert_refusal("EDIT_PREVIEW_UNAVAILABLE", other.confirm_edit_transaction, **self.confirm_args(plan))
        c.select_entities([b])
        c.select_entities([a])
        self.assert_refusal("STALE_SELECTION", c.confirm_edit_transaction, **self.confirm_args(plan))
        self.assert_refusal("EDIT_PREVIEW_UNAVAILABLE", c.confirm_edit_transaction,
                            **(self.confirm_args(plan) | {"expected_selection_epoch": c.document.selection_epoch}))
        plan = self.preview(steps)
        self.assert_refusal("UNKNOWN_ENTITY", self.preview, [move(["absent"], 1, 0)])
        self.assert_refusal("EDIT_PREVIEW_UNAVAILABLE", c.confirm_edit_transaction, **self.confirm_args(plan))
        with patch("engraving.commands.monotonic", return_value=11):
            plan = self.preview(steps)
        with patch("engraving.commands.monotonic", return_value=311):
            self.assert_refusal("EDIT_PREVIEW_UNAVAILABLE", c.confirm_edit_transaction, **self.confirm_args(plan))
        saved = self.workspace / "对照工程.cad.json"
        c.save_project_as(saved, **c.guard())
        plan = self.preview(steps)
        c.open_project(saved, **c.guard())
        self.assert_refusal("STALE_DOCUMENT", c.confirm_edit_transaction, **self.confirm_args(plan))
        self.assert_refusal("EDIT_PREVIEW_UNAVAILABLE", c.confirm_edit_transaction,
                            **(self.confirm_args(plan) | c.guard() | {"expected_selection_epoch": c.document.selection_epoch}))

    def test_revalidates_in_isolation_and_consumes_failed_confirm_before_any_edit(self):
        c = self.c
        a = self.line((5., -7.), (17., 2.))
        b = self.line((-20., -30.), (-12., -19.))
        steps = [move([a], .375, .125), roles((b, "region"))]
        original = Commands.set_contour_roles
        original_move = Commands.move_entities
        plan = self.preview(steps)
        staged_calls = []
        def late_failure(commands, assignments, **guard):
            self.assertIsNot(commands, c)
            self.assertIsNone(commands.on_change)
            self.assertEqual(commands.get_entity(commands.document.id, a)["start"], [5.375, -6.875])
            staged_calls.append(commands.document.id)
            raise WorkbenchError("LAYER_NOT_EDITABLE", "后段模拟失败")
        with patch.object(Commands, "set_contour_roles", autospec=True, side_effect=late_failure), patch.object(
                c.document, "edit", side_effect=AssertionError("failed commit wrote the real drawing")):
            detail = self.assert_refusal("LAYER_NOT_EDITABLE", c.confirm_edit_transaction, **self.confirm_args(plan))
            self.assertIn("步骤 2", detail)
        self.assertEqual(len(staged_calls), 1)
        self.assertIs(Commands.set_contour_roles, original)
        self.assertIs(Commands.move_entities, original_move)
        self.assert_refusal("EDIT_PREVIEW_UNAVAILABLE", c.confirm_edit_transaction, **self.confirm_args(plan))
        plan = self.preview(steps)
        staged = c._build_edit_transaction
        new_ticket = []
        def reenter(*args, **kwargs):
            staged_result = staged(*args, **kwargs)
            if not new_ticket:
                new_ticket.append(None)
                new_ticket[0] = self.preview([move([b], -.125, .375)])
            return staged_result
        with patch.object(c, "_build_edit_transaction", side_effect=reenter):
            self.assert_refusal("EDIT_PREVIEW_UNAVAILABLE", c.confirm_edit_transaction, **self.confirm_args(plan))
        after = c.confirm_edit_transaction(**self.confirm_args(new_ticket[0]))
        self.assertEqual(after["affected_entity_ids"], [b])

    def test_staged_commands_cannot_claim_an_unrequested_edit(self):
        c = self.c
        a = self.line((2., 4.), (8., 9.))
        b = self.line((26., 31.), (29., 37.))
        normal = Commands.move_entities
        def unexpected(commands, entity_ids, delta_mm, **guard):
            self.assertIsNot(commands, c)
            return normal(commands, [*entity_ids, b], delta_mm, **guard)
        with patch.object(Commands, "move_entities", autospec=True, side_effect=unexpected):
            self.assert_refusal("EDIT_SCOPE_CHANGED", self.preview, [move([a], .125, .375)])
        self.assertEqual(self.preview([move([a], .125, .375)])["affected_entity_ids"], [a])

    def test_real_mcp_with_explicit_steps_and_strict_rejection_has_single_owner(self):
        c = self.c
        a = self.line((0.125, 4.5), (28.75, 6.125))
        b = self.line((12.25, -17.875), (32.5, -17.875))
        c.select_entities([b])
        before = self.state()
        def request(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())
        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.workspace)
                tools = {tool.name: tool.input_schema for tool in await api.list_tools()}
                preview = "preview_edit_transaction"
                confirm = "confirm_edit_transaction"
                self.assertFalse(tools[preview]["additionalProperties"])
                self.assertFalse(tools[confirm]["additionalProperties"])
                args = dict(steps=[move([a], 0.1, .3), roles((b, "region"), (a, None))], **c.guard())
                for bad in ([move([a], False, 0)], [roles((b, "region")) | {"export": True}],
                            [{"operation": "delete", "entity_ids": [a]}],
                            [{"operation": "set_contour_roles", "assignments": [{"entity_id": a}]}],
                            [{"operation": "set_contour_roles", "assignments": [{"entity_id": a, "role": None, "use": True}]}]):
                    with self.assertRaises(ToolError):
                        await api.call_tool(preview, args | {"steps": bad})
                valid = (await api.call_tool(preview, args)).structured_content["result"]
                self.assertEqual(valid["steps"][0]["effects"][0]["after"]["geometry"]["start"], [.125+.1, 4.5+.3])
                self.assertEqual(self.state(), before)
                # A second valid command owns a new ticket; summaries otherwise agree.
                common = c.preview_edit_transaction(**args)
                self.assertEqual({k: v for k, v in valid.items() if k != "preview_id"},
                                 {k: v for k, v in common.items() if k != "preview_id"})
                rejected = (await api.call_tool(confirm, self.confirm_args(valid))).structured_content
                self.assertEqual(rejected["error"]["code"], "EDIT_PREVIEW_UNAVAILABLE")
                with self.assertRaises(ToolError):
                    await api.call_tool(confirm, self.confirm_args(common, "true"))
                with self.assertRaises(ToolError):
                    await api.call_tool(confirm, self.confirm_args(common) | {"output_path": "fake.cad.json"})
                denied = (await api.call_tool(confirm, self.confirm_args(common, False))).structured_content
                self.assertEqual(denied["error"]["code"], "CONFIRMATION_REQUIRED")
                approval = (await api.call_tool(confirm, self.confirm_args(common))).structured_content
                self.assertEqual(approval["result"]["affected_entity_ids"], [a, b])
                self.assertTrue(approval["result"]["changed"])
                self.assertEqual(c.document.selection, (b,))
                self.assertEqual(c.document.selection_epoch, before[5])
                self.assertEqual(self.state()[-1], before[-1])
        asyncio.run(run())
