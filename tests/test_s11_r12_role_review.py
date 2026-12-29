"""Read-only review of manual S11 proposals over independently recorded synthetic R12 origins."""

import asyncio
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import r12_source_index
from engraving.commands import Commands, MAX_R12_ROLE_PROPOSALS
from engraving.document import CONTOUR_ROLES, WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s10_r12_source_index import write_drawing


TOOL = "review_r12_contour_roles"


def proposals(*pairs):
    return [{"ordinal": ordinal, "role": role} for ordinal, role in pairs]


class R12RoleReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "synthetic.dxf"
        (self.root / "untouched.txt").write_bytes(b"project sentinel\n")
        self.c = Commands()
        self.calls = []
        self.c.on_change = lambda: self.calls.append(self.c.guard())

    def load(self, *, tracked=True, offset=0, rewrite=True):
        if rewrite:
            write_drawing(self.path, offset)
        self.c.import_dxf(self.path, **self.c.guard(), source_unit="mm", preserve_layer_state=True,
                          track_r12_source_ordinals=tracked)
        header = self.c.inspect_r12_source_index(**self.c.guard())
        self.source = {k: header[k] for k in ("source_id", "source_sha256")} if tracked else {}
        if tracked:
            self.assertEqual(self.source["source_sha256"], sha256(self.path.read_bytes()).hexdigest())
        return [entity.id for entity in self.c.document.drawing.entities]

    def state(self):
        c, d = self.c, self.c.document
        return (d, c.guard(), id(d.drawing), tuple(map(id, d._history)), d._index, d.selection, d.selection_epoch,
                d.drawing.contour_roles, d.drawing.cam_operations, getattr(c, "_edit_transaction_generation", None),
                id(getattr(c, "_edit_transaction_ticket", None)), tuple(str(p) for p in sorted(self.root.iterdir())),
                {p.name: p.read_bytes() for p in self.root.iterdir()}, list(self.calls))

    def review(self, entries, **override):
        before = self.state()
        with (patch.object(self.c, "set_contour_roles", side_effect=AssertionError("read must not set roles")),
              patch.object(self.c, "preview_edit_transaction", create=True, side_effect=AssertionError("read must not stage edits")),
              patch.object(self.c, "cam_preview", side_effect=AssertionError("read must not invoke CAM"))):
            result = self.c.review_r12_contour_roles(**(self.c.guard() | self.source | {"proposals": entries} | override))
        self.assertEqual(self.state(), before)
        self.assertIs(result["read_only"], True)
        self.assertIs(result["can_apply"], False)
        self.assertIs(result["authenticated"], False)
        self.assertEqual(result["scope"], "r12_contour_role_review")
        self.assertNotIn("confirmation_token", result)
        self.assertNotIn("preview_id", result)
        self.assertNotIn("plan_hash", result)
        self.assertEqual((result["document_id"], result["revision"]), (before[1]["document_id"],
                                                                     before[1]["expected_revision"]))
        return result

    def reject(self, code, entries, **override):
        before = self.state()
        with self.assertRaises(WorkbenchError) as err:
            self.c.review_r12_contour_roles(**(self.c.guard() | self.source | {"proposals": entries} | override))
        self.assertEqual(err.exception.code, code)
        self.assertEqual(self.state(), before)
        return str(err.exception)

    def mark(self, *pairs):
        self.c.set_contour_roles([{"entity_id": key, "role": role} for key, role in pairs], **self.c.guard())

    def test_mixed_review_of_exact_overlap_and_consumed_original_near_and_far(self):
        for offset in (0, 850037.625):
            with self.subTest(offset=offset):
                self.c = c = Commands()
                c.on_change = lambda: self.calls.append(c.guard())
                ids = self.load(offset=offset)
                self.mark((ids[0], "region"), (ids[1], "region"), (ids[2], "ignore"))
                plan = {"operation": "join", "entity_ids": ids[:2]}
                preview = c.preview_contour_repair(plan, **c.guard())
                c.confirm_contour_repair(plan, preview["confirmation_token"], **c.guard())
                live = c.list_entities(**c.guard())["entities"]
                self.assertEqual(live[2]["id"], ids[3])  # Current row 3 is original 4.
                before = c.inspect_r12_source_index(**c.guard(), **self.source, ordinals=[4, 3, 2, 1])
                self.assertEqual(before["rows"][0]["geometry_sha256"], before["rows"][1]["geometry_sha256"])
                result = self.review(proposals((4, "outline"), (3, "on_line"), (2, "ignore"), (1, "region")))
                self.assertEqual((result["status"], result["all_reviewable"]), ("blocked", False))
                self.assertEqual(result["ordinal_basis"], "original_modelspace_1based")
                self.assertEqual({k: result[k] for k in self.source}, self.source)
                rows = result["rows"]
                self.assertEqual([row["ordinal"] for row in rows], [4, 3, 2, 1])
                self.assertEqual([row["original_type"] for row in rows], ["LINE"] * 4)
                self.assertEqual([row["original_id"] for row in rows], ids[3::-1])
                self.assertEqual([row["current_id"] for row in rows], [ids[3], ids[2], None, ids[0]])
                self.assertEqual([row["geometry_status"] for row in rows],
                                 ["unchanged", "unchanged", "missing", "modified"])
                self.assertEqual([row["current_role"] for row in rows], [None, "ignore", None, "region"])
                self.assertEqual([row["proposed_role"] for row in rows], ["outline", "on_line", "ignore", "region"])
                self.assertEqual([row["role_comparison"] for row in rows],
                                 ["no_current_role", "conflict", "unknown", "same"])
                self.assertEqual([row["blockers"] for row in rows], [[], ["ROLE_CONFLICT"],
                                 ["ORIGINAL_OBJECT_MISSING"], ["ORIGINAL_GEOMETRY_MODIFIED"]])
                self.assertEqual([row["reviewable"] for row in rows], [True, False, False, False])
                self.assertIsNone(rows[2]["layer"])
                self.assertIsNone(rows[2]["layer_visible"])
                self.assertIsNone(rows[2]["layer_locked"])

    def test_literal_roles_and_clear_are_review_only_leave_existing_preview_ticket_untouched(self):
        c = self.c
        ids = self.load()
        c.select_entities([ids[2], ids[1]])
        self.mark((ids[2], "ignore"), (ids[0], "outline"))
        if hasattr(c, "preview_edit_transaction"):  # S29
            c.preview_edit_transaction([{"operation": "move_entities", "entity_ids": [ids[1]], "delta_mm": [2.5, 0]}],
                                       **c.guard())
        ticket = getattr(c, "_edit_transaction_ticket", None)
        good = self.review(proposals((3, "ignore"), (2, None), (4, "region"), (7, "ignore")))
        self.assertEqual((good["status"], good["all_reviewable"]), ("reviewable", True))
        self.assertEqual([r["role_comparison"] for r in good["rows"]],
                         ["same", "same", "no_current_role", "no_current_role"])
        conflict = self.review(proposals((3, None), (1, "ignore")))
        self.assertFalse(conflict["all_reviewable"])
        self.assertEqual([r["current_role"] for r in conflict["rows"]], ["ignore", "outline"])
        self.assertEqual([r["proposed_role"] for r in conflict["rows"]], [None, "ignore"])
        self.assertTrue(all(r["geometry_status"] == "unchanged" and r["blockers"] == ["ROLE_CONFLICT"]
                            for r in conflict["rows"]))
        self.assertIs(getattr(c, "_edit_transaction_ticket", None), ticket)
        self.assertEqual(c.document.selection, (ids[2], ids[1]))

    def test_reuses_layer_editability_and_never_infers_roles_from_layer_name(self):
        c = self.c
        ids = self.load(offset=-797671.75)
        self.mark((ids[3], "ignore"))
        for n, name, flags in ((4, "Both", {"off": True, "locked": True}),
                               (5, "Invisible", {"off": True}), (6, "Frozen", {"frozen": True}),
                               (7, "Locked", {"locked": True}), (2, "ignore", {})):
            c.create_layer(name, **c.guard())
            c.set_entity_style([ids[n - 1]], layer=name, **c.guard())
            c.update_layer(name, **flags, **c.guard())
        c.select_entities([ids[2]])
        result = self.review(proposals((4, "region"), (5, "on_line"), (6, "outline"),
                                       (7, None), (2, "region")))
        self.assertFalse(result["all_reviewable"])
        rows = result["rows"]
        self.assertEqual([r["geometry_status"] for r in rows], ["unchanged"] * 5)
        self.assertEqual([r["blockers"] for r in rows],
                         [["LAYER_HIDDEN", "LAYER_LOCKED", "ROLE_CONFLICT"], ["LAYER_HIDDEN"],
                          ["LAYER_HIDDEN"], ["LAYER_LOCKED"], []])
        self.assertEqual([r["layer_visible"] for r in rows], [False, False, False, True, True])
        self.assertEqual([r["layer_locked"] for r in rows], [True, False, False, True, False])
        self.assertEqual((rows[-1]["layer"], rows[-1]["current_role"], rows[-1]["role_comparison"]),
                         ("ignore", None, "no_current_role"))
        for row in rows[:4]:
            before = self.state()
            with self.assertRaises(WorkbenchError) as refusal:
                self.mark((row["current_id"], row["proposed_role"]))
            self.assertEqual(refusal.exception.code, "LAYER_NOT_EDITABLE")
            self.assertEqual(self.state(), before)

    def test_deleted_origin_is_missing_undo_restores_role_and_reopen_never_rematches_overlap(self):
        c = self.c
        ids = self.load()
        self.mark((ids[2], "ignore"))
        request = proposals((3, "ignore"), (4, "outline"))
        initial = self.review(request)["rows"]
        doc = c.document
        doc.edit(replace(doc.drawing, entities=tuple(e for e in doc.drawing.entities if e.id != ids[2])))
        guard_after_delete = c.guard()
        self.assertTrue(self.review(request)["rows"][1]["reviewable"])
        self.assertEqual(self.review(request)["rows"][0],
                         initial[0] | {"current_id": None, "geometry_status": "missing", "current_role": None,
                                       "role_comparison": "unknown", "layer": None, "layer_visible": None,
                                       "layer_locked": None, "reviewable": False, "blockers": ["ORIGINAL_OBJECT_MISSING"]})
        c.undo(**c.guard())
        self.reject("STALE_DOCUMENT", request, **guard_after_delete)
        self.assertEqual(self.review(request)["rows"], initial)
        c.redo(**c.guard())
        gone = self.review(request)["rows"]
        archive = self.root / "retained-source.cad.json"
        c.save_project_as(archive, **c.guard())
        self.path.unlink()  # Snapshot already recorded; review cannot use fresh file or geometry matching.
        c.open_project(archive, **c.guard())
        self.assertEqual(self.review(request)["rows"], gone)

    def test_mismatched_hash_instances_and_old_geometry_only_projects_do_not_guess(self):
        c = self.c
        self.load(offset=840004.375)
        guard, first = c.guard(), self.source.copy()
        request = proposals((3, "ignore"))
        self.reject("R12_SOURCE_MISMATCH", request, source_sha256="00" * 32)

        self.load(rewrite=False)
        self.assertEqual(first["source_sha256"], self.source["source_sha256"])
        self.assertNotEqual(first["source_id"], self.source["source_id"])
        self.reject("STALE_DOCUMENT", request, **(guard | first))
        self.reject("R12_SOURCE_MISMATCH", request, source_id=first["source_id"])

        self.path.write_bytes(b"999\nsame geometry with different source bytes\n" + self.path.read_bytes())
        self.load(rewrite=False)
        self.assertNotEqual(first["source_sha256"], self.source["source_sha256"])
        self.reject("R12_SOURCE_MISMATCH", request, source_sha256=first["source_sha256"])

        self.load(tracked=False, rewrite=False)
        legacy = self.root / "geometry-only.cad.json"
        c.save_project_as(legacy, **c.guard())
        c.open_project(legacy, **c.guard())
        unknown = self.review(request, **first)
        self.assertEqual((unknown["status"], unknown["reason"], unknown["all_reviewable"], unknown["rows"]),
                         ("unknown", "no_recorded_source_index", False, []))
        self.assertIsNone(unknown["source_id"])
        self.assertIsNone(unknown["source_sha256"])

    def test_bounds_duplicate_validation_and_exact_role_literals(self):
        dxf = ezdxf.new("R12")
        for i in range(24):
            dxf.modelspace().add_line((i * 3, 0), (i * 3 + 2, 0))
        dxf.saveas(self.path)
        ids = self.load(rewrite=False)
        complete = self.review(proposals(*((i, "on_line") for i in range(12, 0, -1))))
        self.assertEqual([r["current_id"] for r in complete["rows"]], ids[11::-1])
        self.assertTrue(complete["all_reviewable"])
        for invalid in ([], None, ({"ordinal": 1, "role": "on_line"},),
                        [{"ordinal": 1}], [{"role": None}], [{"ordinal": 1, "role": None, "entity_id": ids[0]}],
                        proposals(*((i, "ignore") for i in range(1, MAX_R12_ROLE_PROPOSALS + 2))),
                        *[proposals((value, "on_line")) for value in (-1, 0, True, 1.0, "1", 25, 16_385)],
                        *[proposals((1, value)) for value in ("unassigned", "frame", "pocket", "ignore ",
                                                              "IGNORE", "忽略", {}, 0, True)]):
            with self.subTest(invalid=invalid):
                self.reject("INVALID_ARGUMENT", invalid)
        self.assertIn("重复", self.reject("INVALID_ARGUMENT", proposals((11, "outline"), (11, "outline"))))
        self.assertIn("#11", self.reject("INVALID_ARGUMENT", proposals((11, "ignore"), (11, None))))
        for identity in ({"source_id": None}, {"source_sha256": "f" * 63}, {"source_id": self.source["source_id"][:8]}):
            self.reject("INVALID_ARGUMENT", proposals((2, "ignore")), **identity)

    def test_document_revision_advancing_mid_read_returns_no_old_rows(self):
        c = self.c
        ids = self.load()
        real_read = r12_source_index.inspect
        original_state = c.guard()

        def advance(*args):
            result = real_read(*args)
            self.mark((ids[5], "ignore"))  # Simulate the one external edit, not a review effect.
            return result

        with patch.object(r12_source_index, "inspect", side_effect=advance), self.assertRaises(WorkbenchError) as err:
            c.review_r12_contour_roles(**original_state, **self.source, proposals=proposals((6, "region")))
        self.assertEqual(err.exception.code, "STALE_DOCUMENT")
        self.assertEqual(c.document.revision, original_state["expected_revision"] + 1)
        self.assertEqual(c.document.drawing.contour_roles, ((ids[5], "ignore"),))
        self.assertEqual(self.review(proposals((6, "region")))["rows"][0]["blockers"], ["ROLE_CONFLICT"])

    def test_registered_mcp_matches_commands_preserves_null_and_refuses_unauthorized_fields(self):
        c = self.c
        ids = self.load(offset=710054.25)
        self.mark((ids[2], "ignore"))
        request = proposals((4, "outline"), (3, None), (7, "region"))
        expected = self.review(request)
        before = self.state()
        params = c.guard() | self.source | {"proposals": request}

        async def verify():
            server = make_server(self.root)
            tool = next(tool for tool in await server.list_tools() if tool.name == TOOL)
            self.assertFalse(tool.input_schema["additionalProperties"])
            self.assertEqual(set(tool.input_schema["required"]), set(params))

            item_schema = tool.input_schema["$defs"]["R12RoleProposalInput"]
            self.assertFalse(item_schema["additionalProperties"])
            self.assertEqual(set(item_schema["required"]), {"ordinal", "role"})
            alternatives = item_schema["properties"]["role"]["anyOf"]
            self.assertEqual(next(x["enum"] for x in alternatives if "enum" in x), list(CONTOUR_ROLES))

            def invoke(ws, name, args):
                self.assertEqual((ws, name), (self.root, TOOL))
                return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                                   json.dumps({"tool": name, "arguments": args}).encode())

            with patch("engraving.mcp_bridge.request_tool", side_effect=invoke):
                result = await server.call_tool(TOOL, params)
                self.assertEqual(result.structured_content["result"], expected)
                for bad_args, code in ((params | {"source_sha256": "0" * 64}, "R12_SOURCE_MISMATCH"),
                                       (params | {"proposals": proposals((3, "ignore"), (3, None))}, "INVALID_ARGUMENT"),
                                       (params | {"expected_revision": c.document.revision + 1}, "STALE_DOCUMENT")):
                    bad_result = (await server.call_tool(TOOL, bad_args)).structured_content
                    self.assertEqual(bad_result["error"]["code"], code)
                    self.assertNotIn("result", bad_result)
            with patch("engraving.mcp_bridge.request_tool", side_effect=AssertionError("invalid request dispatched")) as pipe:
                bad = (params | {"apply": True}, params | {"path": self.path.name}, params | {"source_sha256": "f"},
                       params | {"expected_revision": "0"}, params | {"source_id": "invented"},
                       {k: v for k, v in params.items() if k != "source_sha256"},
                       params | {"proposals": []}, params | {"proposals": [{"ordinal": 3}]},
                       params | {"proposals": [{"ordinal": 3, "role": "frame"}]},
                       params | {"proposals": [{"ordinal": 3, "role": None, "entity_id": ids[2]}]},
                       params | {"proposals": proposals((True, "ignore"))},
                       params | {"proposals": proposals(*((i, "region") for i in range(1, 14)))})
                for row in bad:
                    with self.subTest(row=row), self.assertRaises(ToolError):
                        await server.call_tool(TOOL, row)
                pipe.assert_not_called()

        asyncio.run(verify())
        self.assertEqual(self.state(), before)


if __name__ == "__main__":
    unittest.main()
