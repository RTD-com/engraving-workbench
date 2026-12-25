"""Original R12 role handoff into the existing S29 transaction: generated geometry only."""

import asyncio
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import cam, storage
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s10_r12_source_index import write_drawing
from test_s13_machining_setup import declare
from test_s11_r12_role_review import proposals
import test_s29_edit_transaction as edits
from test_s29_edit_transaction import move, roles

TOOL = "preview_r12_contour_role_edit"


class R12ContourRoleEditTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "source.dxf"
        (self.root / "keep.txt").write_text("synthetic sentinel\n")
        self.fresh_commands()

    def fresh_commands(self):
        self.c = Commands()
        self.changed = []
        self.c.on_change = lambda: self.changed.append(self.c.guard())
        self.source = {}

    def load(self, *, offset=0, generate=True, tracked=True):
        if generate:
            write_drawing(self.path, offset)
        c = self.c
        c.import_dxf(self.path, source_unit="mm", track_r12_source_ordinals=tracked, **c.guard())
        if tracked:
            meta = c.inspect_r12_source_index(**c.guard())
            self.source = {k: meta[k] for k in ("source_id", "source_sha256")}
            self.assertEqual(self.source["source_sha256"], sha256(self.path.read_bytes()).hexdigest())
        return [e.id for e in c.document.drawing.entities]

    def drawing_state(self):
        c, d = self.c, self.c.document
        return (d, d.drawing, c.guard(), tuple(map(id, d._history)), d._index, d.selection, d.selection_epoch,
                tuple(self.changed), {p.name: p.read_bytes() for p in self.root.iterdir()})

    def state(self):
        return (self.drawing_state(), self.c._edit_transaction_generation,
                self.c._edit_transaction_ticket, self.c._edit_transaction_confirming)

    def request(self, entries, **overrides):
        return self.c.guard() | self.source | {"proposals": entries} | overrides

    def preview(self, entries, **overrides):
        c, old = self.c, self.drawing_state()
        with (patch.object(c, "set_contour_roles", side_effect=AssertionError("must not edit live roles")),
              patch.object(c, "select_entities", side_effect=AssertionError("must not replace live selection")),
              patch.object(c, "confirm_edit_transaction", side_effect=AssertionError("must not confirm")),
              patch.object(c, "cam_preview", side_effect=AssertionError("must not compute toolpaths")),
              patch.object(storage, "save_project", side_effect=AssertionError("must not write files"))):
            result = c.preview_r12_contour_role_edit(**self.request(entries, **overrides))
        self.assertEqual(self.drawing_state(), old)
        self.assertFalse(result["applied"])
        self.assertEqual(result["scope"], "r12_contour_role_edit_preview")
        return result

    def refuse(self, code, entries, **overrides):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            self.c.preview_r12_contour_role_edit(**self.request(entries, **overrides))
        self.assertEqual(error.exception.code, code)
        self.assertEqual(self.state(), before)
        return str(error.exception)

    def commit(self, preview, **overrides):
        return self.c.confirm_edit_transaction(**(edits.EditTransactionTests.confirm_args(preview) | overrides))

    def set_roles(self, *pairs):
        return self.c.set_contour_roles([{"entity_id": p, "role": r} for p, r in pairs], **self.c.guard())

    def join(self, ids):
        c = self.c
        spec = {"operation": "join", "entity_ids": ids[:2]}
        token = c.preview_contour_repair(spec, **c.guard())["confirmation_token"]
        c.confirm_contour_repair(spec, token, **c.guard())

    def test_near_far_overlap_stages_exact_original_not_current_row_and_one_ordinary_undo(self):
        for offset in (0, -971005.375):
            with self.subTest(offset=offset):
                self.fresh_commands()
                c = self.c
                ids = self.load(offset=offset)
                self.join(ids)
                self.assertEqual(c.document.drawing.entities[2].id, ids[3])
                look = c.inspect_r12_source_index(**c.guard(), **self.source, ordinals=[3, 4])["rows"]
                self.assertEqual(look[0]["geometry_sha256"], look[1]["geometry_sha256"])
                self.set_roles((ids[3], "ignore"))
                c.select_entities([ids[3], ids[5]])
                original = self.drawing_state()
                result = self.preview(proposals((7, "region"), (4, "ignore"), (3, "outline"), (6, None)))
                self.assertEqual(result["status"], "previewed")
                self.assertEqual(result["planned_ordinals"], [7, 3])
                self.assertEqual(result["skipped_noop_ordinals"], [4, 6])
                plan = result["preview"]
                self.assertTrue(plan["confirmation_required"])
                self.assertEqual(plan["scope"], "edit_transaction_preview")
                self.assertEqual((plan["targeted_entity_ids"], plan["affected_entity_ids"]), ([ids[6], ids[2]],) * 2)
                only = plan["steps"][0]
                self.assertEqual(len(plan["steps"]), 1)
                self.assertEqual(only["operation"], "set_contour_roles")
                self.assertEqual(only["parameters"]["assignments"],
                                 [{"entity_id": ids[6], "role": "region"}, {"entity_id": ids[2], "role": "outline"}])
                for row, after in zip(only["effects"], ("region", "outline"), strict=True):
                    self.assertIsNone(row["before"]["role"])
                    self.assertEqual(row["after"]["role"], after)
                    self.assertEqual(row["before"]["geometry"], row["after"]["geometry"])
                for supplied, code in (({"confirmed": False}, "CONFIRMATION_REQUIRED"),
                                       ({"plan_hash": "0" * 64}, "PREVIEW_MISMATCH")):
                    with self.assertRaises(WorkbenchError) as error:
                        self.commit(plan, **supplied)
                    self.assertEqual(error.exception.code, code)
                    self.assertEqual(self.drawing_state(), original)
                result = self.commit(plan)
                self.assertEqual(result["affected_entity_ids"], [ids[6], ids[2]])
                self.assertEqual(c.document.revision, original[2]["expected_revision"] + 1)
                self.assertEqual(c.document.drawing.contour_roles,
                                 ((ids[2], "outline"), (ids[3], "ignore"), (ids[6], "region")))
                self.assertEqual(c.document.drawing.entities, original[1].entities)
                self.assertEqual(c.document.selection, original[5])
                self.assertEqual(c.document._index, original[4] + 1)
                self.assertEqual(self.drawing_state()[-1], original[-1])
                with self.assertRaises(WorkbenchError) as replay:
                    self.commit(plan, **c.guard())
                self.assertEqual(replay.exception.code, "EDIT_PREVIEW_UNAVAILABLE")
                c.undo(**c.guard())
                self.assertEqual(c.document.drawing, original[1])
                self.assertEqual(c.document._index, original[4])

    def test_all_noops_keep_older_ordinary_preview_and_never_issue_a_new_ticket(self):
        c = self.c
        ids = self.load()
        self.set_roles((ids[2], "ignore"), (ids[3], "region"))
        older = c.preview_edit_transaction([move([ids[5]], 2, .125)], **c.guard())
        before = self.state()
        answer = self.preview(proposals((3, "ignore"), (7, None), (4, "region")))
        self.assertEqual(answer["status"], "no_role_changes")
        self.assertEqual(answer["planned_ordinals"], [])
        self.assertEqual(answer["skipped_noop_ordinals"], [3, 7, 4])
        self.assertIsNone(answer["preview"])
        self.assertEqual(self.state(), before)
        self.assertTrue(c._edit_transaction_preview_is_current(
            older["preview_id"], older["plan_hash"], older["document_id"], older["revision"], older["selection_epoch"]))

    def test_conflicting_ignore_and_clear_never_stage_partial_batch(self):
        c = self.c
        ids = self.load()
        self.set_roles((ids[2], "ignore"), (ids[5], "outline"))
        c.preview_edit_transaction([move([ids[3]], 2, 0)], **c.guard())
        for conflict in ("on_line", None):
            failure = self.refuse("R12_ROLE_REVIEW_BLOCKED", proposals((4, "on_line"), (3, conflict)))
            self.assertIn("#3 ROLE_CONFLICT", failure)
        failure = self.refuse("R12_ROLE_REVIEW_BLOCKED", proposals((7, "outline"), (6, "ignore")))
        self.assertIn("#6 ROLE_CONFLICT", failure)

    def test_missing_modified_hidden_and_locked_including_noop_each_block_whole_batch(self):
        c = self.c
        ids = self.load(offset=855071.25)
        self.join(ids)
        for ordinal, name, flags in ((5, "Frozen", {"frozen": True}), (6, "Locked", {"locked": True})):
            c.create_layer(name, **c.guard())
            c.set_entity_style([ids[ordinal - 1]], layer=name, **c.guard())
            c.update_layer(name, **flags, **c.guard())
        c.preview_edit_transaction([roles((ids[3], "region"))], **c.guard())
        for ordinal, role, reason in ((1, "on_line", "ORIGINAL_GEOMETRY_MODIFIED"),
                                      (2, "region", "ORIGINAL_OBJECT_MISSING"),
                                      (5, None, "LAYER_HIDDEN"), (6, "ignore", "LAYER_LOCKED")):
            msg = self.refuse("R12_ROLE_REVIEW_BLOCKED", proposals((4, "region"), (ordinal, role)))
            self.assertIn(f"#{ordinal} {reason}", msg)
        self.assertEqual(c.document.drawing.contour_roles, ())

    def test_stale_revision_reimport_hash_and_unknown_do_not_make_tickets(self):
        c = self.c
        self.load()
        request, old, original_source = proposals((3, "on_line")), c.guard(), self.source.copy()
        self.refuse("R12_SOURCE_MISMATCH", request, source_sha256="0" * 64)
        self.refuse("INVALID_ARGUMENT", proposals((3, "on_line"), (3, "ignore")))
        self.refuse("INVALID_ARGUMENT", proposals((8, "on_line")))
        self.load(generate=False)
        self.assertEqual(self.source["source_sha256"], original_source["source_sha256"])
        self.assertNotEqual(self.source["source_id"], original_source["source_id"])
        self.refuse("STALE_DOCUMENT", request, **(old | original_source))
        self.refuse("R12_SOURCE_MISMATCH", request, **original_source)
        self.load(generate=False, tracked=False)
        self.refuse("R12_SOURCE_INDEX_UNAVAILABLE", request, **original_source)
        self.assertIsNone(c._edit_transaction_ticket)

    def test_selection_aba_or_newer_preview_during_s11_read_does_not_rebind_or_clobber(self):
        c = self.c
        ids = self.load()
        actual = c.review_r12_contour_roles
        request = proposals((3, "outline"))

        def aba(*args, **kwargs):
            answer = actual(*args, **kwargs)
            c.select_entities([ids[2]])
            c.select_entities([])
            return answer

        with (patch.object(c, "review_r12_contour_roles", side_effect=aba),
              patch.object(c, "_preview_edit_transaction_at", side_effect=AssertionError("stale must not stage")),
              self.assertRaises(WorkbenchError) as selected):
            c.preview_r12_contour_role_edit(**self.request(request))
        self.assertEqual(selected.exception.code, "STALE_SELECTION")
        self.assertIsNone(c._edit_transaction_ticket)

        incoming = []

        def superseded(*args, **kwargs):
            answer = actual(*args, **kwargs)
            incoming.append(c.preview_edit_transaction([move([ids[5]], 1, 0)], **c.guard()))
            return answer

        with (patch.object(c, "review_r12_contour_roles", side_effect=superseded),
              self.assertRaises(WorkbenchError) as obsolete):
            c.preview_r12_contour_role_edit(**self.request(request))
        self.assertEqual(obsolete.exception.code, "EDIT_PREVIEW_UNAVAILABLE")
        self.assertEqual(c._edit_transaction_ticket.id, incoming[0]["preview_id"])
        self.assertFalse(c.document.drawing.contour_roles)

    def test_reviewed_preview_cannot_apply_after_role_changed_and_undone(self):
        c = self.c
        ids = self.load()
        plan = self.preview(proposals((3, "outline")))["preview"]
        self.set_roles((ids[2], "ignore"))
        with self.assertRaises(WorkbenchError) as changed:
            self.commit(plan)
        self.assertEqual(changed.exception.code, "STALE_DOCUMENT")
        self.assertEqual(c.document.drawing.contour_roles, ((ids[2], "ignore"),))
        c.undo(**c.guard())
        with self.assertRaises(WorkbenchError) as invalid:
            self.commit(plan, **c.guard())
        self.assertEqual(invalid.exception.code, "EDIT_PREVIEW_UNAVAILABLE")
        self.assertFalse(c.document.drawing.contour_roles)

        fresh = self.preview(proposals((3, "outline")))["preview"]
        c.select_entities([ids[3]])
        c.select_entities([])
        self.assertEqual(c.document.revision, fresh["revision"])
        with self.assertRaises(WorkbenchError) as changed_selection:
            self.commit(fresh)
        self.assertEqual(changed_selection.exception.code, "STALE_SELECTION")
        self.assertFalse(c.document.drawing.contour_roles)

    @unittest.skip("deferred until Wave-2 rectangle_contour_plan / f5c5da5 lands")
    def test_ordinary_preview_and_confirmation_report_newly_stale_saved_plan(self):
        c = self.c
        dxf = ezdxf.new("R12")
        corners = [(3, 5), (39, 5), (39, 23), (3, 23)]
        for a, b in zip(corners, corners[1:] + corners[:1], strict=True):
            dxf.modelspace().add_line(a, b)
        dxf.saveas(self.path)
        ids = self.load(generate=False)
        spec = dict(mode="closed_profile", compensation="outside", direction="counterclockwise",
                    tool_diameter_mm=3.75, depth_mm=2.375, max_stepdown_mm=.875, safety_z_mm=4.125,
                    stock_bounds_mm=[-70., -48., 70., 72.], work_origin_mm=[0., 0.])
        args = {"spec": spec, "setup": declare(cam.parameters(spec), "example"),
                "edges": [{"entity_id": key, "reverse": False} for key in ids], "intent": "profile"}
        trial = c.preview_rectangle_contour_toolpath(**args, **c.guard())
        named = c.confirm_project_rectangle_contour_plan(**args, **c.guard(), name="synthetic four-line plan",
                                                        model_hash=trial["model_hash"], confirmed=True)["plan"]
        archive = self.root / "synthetic.cad.json"
        c.save_project_as(archive, **c.guard())
        c.open_project(archive, **c.guard())
        before = self.drawing_state()
        expected_issue = {"entity_id": ids[1], "edge_index": 1, "code": "RECTANGLE_PLAN_SOURCE_ROLE_CHANGED"}
        preview = self.preview(proposals((2, "ignore")))["preview"]
        impact, = preview["newly_stale_project_plans"]
        self.assertEqual(impact["plan_id"], named["id"])
        self.assertEqual(impact["source_issues"], [expected_issue])
        self.assertEqual(preview["newly_stale_operations"], [])
        self.assertEqual(c.inspect_project_rectangle_contour_plan(**c.guard())["status"], "ready_to_recalculate")
        result = self.commit(preview)
        self.assertEqual(result["newly_stale_project_plans"], [impact])
        checked = c.inspect_project_rectangle_contour_plan(**c.guard())
        self.assertEqual((checked["status"], checked["source_issues"], checked["plan"]),
                         ("stale", [expected_issue], named))
        self.assertEqual(self.drawing_state()[-1], before[-1])
        c.undo(**c.guard())
        self.assertEqual(c.inspect_project_rectangle_contour_plan(**c.guard())["status"], "ready_to_recalculate")
        self.assertEqual(c.document.drawing, before[1])

    def test_registered_json_dispatch_has_no_apply_field_and_uses_ordinary_confirmation_only(self):
        c = self.c
        ids = self.load()
        source = self.request(proposals((7, "ignore"), (4, "on_line"), (6, None)))
        before = self.drawing_state()

        def pipe(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())

        async def exercise():
            mcp = make_server(self.root)
            tool = next(t for t in await mcp.list_tools() if t.name == TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            self.assertEqual(set(tool.input_schema["required"]), set(source))
            with patch("engraving.mcp_bridge.request_tool", side_effect=pipe) as dispatched:
                for bad in (source | {"confirmed": True}, source | {"apply": True}, source | {"path": "unwanted"},
                            source | {"steps": [roles((ids[2], "outline"))]},
                            source | {"proposals": [{"ordinal": 7}]},
                            source | {"proposals": [{"ordinal": True, "role": "ignore"}]},
                            source | {"proposals": [{"ordinal": 7, "role": "pocket"}]},
                            source | {"proposals": proposals(*((i, "ignore") for i in range(1, 14)))}):
                    with self.subTest(bad=bad), self.assertRaises(ToolError):
                        await mcp.call_tool(TOOL, bad)
                dispatched.assert_not_called()
                wrong = (await mcp.call_tool(TOOL, source | {"source_sha256": "f" * 64})).structured_content
                self.assertEqual(wrong["error"]["code"], "R12_SOURCE_MISMATCH")
                self.assertNotIn("result", wrong)
                readonly = (await mcp.call_tool("review_r12_contour_roles", source)).structured_content["result"]
                self.assertIsNone(c._edit_transaction_ticket)
                response = (await mcp.call_tool(TOOL, source)).structured_content["result"]
                self.assertEqual(response["review"], readonly)
                ordinary = response["preview"]
                self.assertEqual(ordinary["targeted_entity_ids"], [ids[6], ids[3]])
                self.assertEqual(self.drawing_state(), before)
                with self.assertRaises(ToolError):
                    await mcp.call_tool("confirm_edit_transaction", edits.EditTransactionTests.confirm_args(ordinary, "true"))
                denied = (await mcp.call_tool("confirm_edit_transaction",
                                             edits.EditTransactionTests.confirm_args(ordinary, False))).structured_content
                self.assertEqual(denied["error"]["code"], "CONFIRMATION_REQUIRED")
                self.assertEqual(self.drawing_state(), before)
                applied = (await mcp.call_tool("confirm_edit_transaction",
                                               edits.EditTransactionTests.confirm_args(ordinary))).structured_content["result"]
                self.assertEqual(applied["affected_entity_ids"], [ids[6], ids[3]])

        asyncio.run(exercise())
        self.assertEqual(c.document.drawing.contour_roles, ((ids[3], "on_line"), (ids[6], "ignore")))
        self.assertEqual(self.drawing_state()[-1], before[-1])


if __name__ == "__main__":
    unittest.main()
