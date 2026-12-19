"""Public stable-ID candidate review: geometry identity, ABA and real MCP."""

import asyncio
from dataclasses import replace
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

from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import Document, WorkbenchError
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s13_machining_setup import SPEC, attach_existing

VISIBLE = {"scope": "drawing"}
EVERY = {"scope": "drawing", "layer_state": "all"}


def prepare(c):
    for layer in ("Contours", "Same shape", "Locked", "Hidden", "Frozen"):
        c.create_layer(layer, **c.guard())
    # The first two have literally identical geometry, but are different
    # native objects on different layers. Never conflate them spatially.
    geometry = ((-3.5, 2.125), (8.75, 14.))
    ids = [c.create_line(*geometry, layer=layer, **c.guard())["entity_id"]
           for layer in ("Contours", "Same shape", "Locked", "Hidden", "Frozen")]
    a, b, key, off, ice = ids
    cir = c.create_circle((20., -11.75), 2.625, layer="Contours", **c.guard())["entity_id"]
    gp = c.create_drawing_group("同名", [b, off], **c.guard())["group"]["id"]
    nested = c.create_drawing_group("同名", [a, key], parent_id=gp, **c.guard())["group"]["id"]
    c.set_contour_roles([{"entity_id": a, "role": "on_line"}, {"entity_id": b, "role": "outline"},
                         {"entity_id": key, "role": "on_line"}, {"entity_id": off, "role": "on_line"},
                         {"entity_id": cir, "role": "region"}], **c.guard())
    c.update_layer("Locked", locked=True, **c.guard())
    c.update_layer("Hidden", off=True, **c.guard())
    c.update_layer("Frozen", frozen=True, **c.guard())
    c.select_entities([cir])
    return ids, cir, gp, nested


class SelectionCandidateTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name).resolve()
        self.c = Commands()
        # Read only in assertions: the selection commands have no workspace
        # data interface, and this preexisting file must remain byte-for-byte.
        (self.workspace / "unchanged.txt").write_bytes(b"public sentinel\n")

    def snapshot(self, c=None):
        c = c or self.c
        doc = c.document
        return (c.get_document(), doc.drawing, doc.selection, doc.selection_epoch, doc.can_undo, doc.can_redo,
                {p.name: p.read_bytes() for p in self.workspace.iterdir() if p.is_file()})

    def assert_reject(self, code, operation, *args, **kw):
        original = self.snapshot()
        with self.assertRaises(WorkbenchError) as err:
            operation(*args, **kw)
        self.assertEqual(err.exception.code, code)
        self.assertEqual(self.snapshot(), original)

    def query(self, query=VISIBLE, **kwargs):
        return self.c.query_selection_candidates(query, **self.c.guard(), **kwargs)

    def page(self, q, result, **values):
        return self.c.read_selection_candidates(q, result["candidate_hash"],
                                                expected_selection_epoch=result["selection_epoch"],
                                                **values.pop("guard", self.c.guard()), **values)

    def confirm(self, q, result, ids):
        return self.c.confirm_selection_candidates(q, ids, result["candidate_hash"],
                                                   expected_selection_epoch=result["selection_epoch"], **self.c.guard())

    def test_same_geometry_is_distinct_drawing_order_summary_flags_and_bound_pages(self):
        c = self.c
        (first, next_id, closed, hidden, frozen), cir, parent, child = prepare(c)
        state = self.snapshot()
        with patch.object(c, "select_entities", side_effect=AssertionError("read silently selected")):
            page0 = self.query(EVERY, limit=2)
            self.assertEqual(page0["query"], EVERY)
            self.assertEqual(page0["scope"], "selection_candidate_review")
            self.assertEqual(page0["status"], "ambiguous")
            self.assertEqual((page0["total"], page0["selectable_count"], page0["highlightable_count"]), (6, 3, 4))
            self.assertFalse(page0["auto_selected"])
            rows, n = page0["candidates"], page0["next_offset"]
            while n is not None:
                page = self.page(EVERY, page0, offset=n, limit=2)
                self.assertEqual(page["candidate_hash"], page0["candidate_hash"])
                rows.extend(page["candidates"])
                n = page["next_offset"]
            self.assertEqual([row["entity_id"] for row in rows], [first, next_id, closed, hidden, frozen, cir])
            self.assertEqual([row["drawing_index"] for row in rows], list(range(6)))
            self.assertEqual(rows[0]["bounds_mm"], rows[1]["bounds_mm"])
            self.assertEqual(rows[0]["bounds_mm"], {"min_x": -3.5, "min_y": 2.125, "max_x": 8.75, "max_y": 14.})
            self.assertEqual([row["layer"] for row in rows], ["Contours", "Same shape", "Locked", "Hidden", "Frozen", "Contours"])
            self.assertEqual([row["direct_group_id"] for row in rows], [child, parent, child, parent, None, None])
            self.assertEqual([row["selected"] for row in rows], [False]*5 + [True])
            lock = rows[2]
            self.assertEqual((lock["locked"], lock["visible"], lock["selectable"], lock["highlightable"],
                              lock["blocked_reason"]), (True, True, False, True, "LAYER_LOCKED"))
            for invisible in rows[3:5]:
                self.assertEqual((invisible["visible"], invisible["highlightable"], invisible["selectable"],
                                  invisible["bounds_mm"], invisible["blocked_reason"]),
                                 (False, False, False, None, "LAYER_HIDDEN"))
            self.assertEqual(self.page(EVERY, page0, offset=6)["candidates"], [])
            self.assert_reject("INVALID_ARGUMENT", self.page, EVERY, page0, offset=7)
            self.assertEqual([row["entity_id"] for row in self.query()["candidates"]], [first, next_id, closed, cir])
            subset = self.query({"scope": "drawing", "layer_state": "selectable"})
            self.assertEqual([row["entity_id"] for row in subset["candidates"]], [first, next_id, cir])

            chosen = self.query({"scope": "selected"})
            self.assertEqual((chosen["status"], chosen["candidates"][0]["entity_id"]), ("unique", cir))
            self.assertFalse(chosen["auto_selected"])
            absent = self.query({"scope": "selected", "entity_id": first})
            self.assertEqual((absent["status"], absent["total"], absent["next_offset"]), ("not_found", 0, None))
            unknown = self.query({"scope": "drawing", "entity_id": "not-present"})
            self.assertEqual((unknown["status"], unknown["candidates"]), ("not_found", []))
        self.assertEqual(self.snapshot(), state)

    def test_filter_intersection_uses_exact_ids_groups_descendants_roles_and_native_bounds(self):
        c = self.c
        (a, b, key, hidden, ice), cir, gp, nested = prepare(c)
        before = self.snapshot()
        mixed = {"scope": "drawing", "group_id": gp, "role": "on_line", "entity_type": "LINE"}
        main = self.query(mixed)
        self.assertEqual([row["entity_id"] for row in main["candidates"]], [a, key])
        all_rows = self.query(mixed | {"layer_state": "all"})
        self.assertEqual([row["entity_id"] for row in all_rows["candidates"]], [a, key, hidden])
        exact = mixed | {"layer": "contOuRS", "entity_id": a}
        answer = self.query(exact)
        self.assertEqual(answer["query"]["layer"], "Contours")
        self.assertEqual(answer["status"], "unique")
        same = self.page({"entity_id": a, "layer": "CONTOURS", "role": "on_line", "group_id": gp,
                          "entity_type": "LINE", "scope": "drawing", "layer_state": "visible"}, answer)
        self.assertEqual(same, answer)
        no_alias = self.query(exact | {"entity_id": a.upper()})
        self.assertEqual(no_alias["status"], "not_found")
        self.assertEqual(self.query({"scope": "drawing", "group_id": nested, "entity_id": b})["total"], 0)
        self.assertEqual(self.query(EVERY | {"role": "unassigned"})["candidates"][0]["entity_id"], ice)
        self.assertIsNone(self.query(EVERY | {"role": "unassigned"})["candidates"][0]["role"])
        self.assertEqual(self.query(VISIBLE | {"role": "region"})["candidates"][0]["entity_id"], cir)
        self.assert_reject("UNKNOWN_LAYER", self.query, VISIBLE | {"layer": "not in drawing"})
        self.assert_reject("UNKNOWN_GROUP", self.query, VISIBLE | {"group_id": "missing"})
        for invalid in ({}, {"scope": "world"}, {"scope": 1}, VISIBLE | {"role": "guess"}, VISIBLE | {"layer_state": True},
                        VISIBLE | {"entity_type": "line"}, VISIBLE | {"layer": "\t"}, VISIBLE | {"entity_id": 42},
                        VISIBLE | {"entity_id": "a"*129}, VISIBLE | {"arbitrary_text": "choose thin marks"}):
            self.assert_reject("INVALID_SELECTION_QUERY", self.query, invalid)
        self.assertEqual(self.snapshot(), before)

    def test_only_explicit_choices_replace_selection_without_history_or_CAM_and_ABA(self):
        c = self.c
        (a, b, key, hidden, frozen), cir, gp, child = prepare(c)
        stored = attach_existing(c, [a], SPEC | {"work_origin_mm": [-10., -10.]}, request_id="untouched-saved-job")
        query = VISIBLE | {"layer": "Contours"}
        old = self.query(query)
        epoch = old["selection_epoch"]
        guard = c.guard()
        self.assert_reject("NOT_SELECTION_CANDIDATE", self.confirm, query, old, [b])
        self.assert_reject("UNKNOWN_ENTITY", self.confirm, query, old, ["invented"])
        self.assert_reject("LAYER_NOT_EDITABLE", self.confirm, query, old, [a, key])
        self.assert_reject("LAYER_NOT_EDITABLE", self.confirm, query, old, [a, hidden])
        self.assert_reject("LAYER_NOT_EDITABLE", self.confirm, query, old, [frozen])
        for bad in ([], [a, a], [True], [None], [a]*101):
            self.assert_reject("INVALID_ARGUMENT", self.confirm, query, old, bad)
        self.assert_reject("PREVIEW_MISMATCH", self.confirm, VISIBLE, old, [a])
        self.assert_reject("PREVIEW_MISMATCH", self.page, {"scope": "selected"}, old)
        before = self.snapshot()
        with patch.object(c, "select_entities", wraps=c.select_entities) as native:
            changed = self.confirm(query, old, [cir, a])
            native.assert_called_once_with([cir, a])
        self.assertEqual(changed, {"document_id": guard["document_id"], "revision": guard["expected_revision"],
                                  "selection_epoch": epoch+1, "entity_ids": [cir, a], "changed": True})
        self.assertEqual([row["id"] for row in c.get_selection(guard["document_id"])["entities"]], [cir, a])
        after = self.snapshot()
        self.assertEqual(before[:2], after[:2])  # No modified revision, document content, flags, or CAM state.
        self.assertEqual(before[4:], after[4:])
        self.assertEqual([operation.id for operation in c.document.drawing.cam_operations], [stored])
        self.assert_reject("STALE_SELECTION", self.page, query, old)
        self.assert_reject("STALE_SELECTION", self.confirm, query, old, [a])
        latest = self.query(query)
        with patch.object(c, "select_entities", side_effect=AssertionError("same selection called again")):
            self.assertFalse(self.confirm(query, latest, [cir, a])["changed"])
        c.select_entities([b])
        c.select_entities([cir, a])
        self.assertEqual(c.guard(), guard)
        self.assertEqual(c.document.selection, (cir, a))
        self.assert_reject("STALE_SELECTION", self.confirm, query, latest, [a])
        current = self.query(query)
        self.assertNotEqual(current["candidate_hash"], latest["candidate_hash"])
        self.assert_reject("PREVIEW_MISMATCH", self.page, query, latest | {"selection_epoch": current["selection_epoch"]})
        c.move_entities([a], (.125, 0), **guard)
        self.assert_reject("STALE_DOCUMENT", self.page, query, current, guard=guard)

    def test_budgets_and_bad_stable_ids_reject_whole_candidate_no_prefix(self):
        c = self.c
        (a, b, *others), cir, *_ = prepare(c)
        for field, value in (("MAX_SCANNED_ENTITIES", 5), ("MAX_CANDIDATES", 2), ("MAX_BOUND_POINTS", 2)):
            with patch("engraving.selection_candidates."+field, value):
                self.assert_reject("SELECTION_QUERY_LIMIT", self.query, VISIBLE, limit=1)
        before = self.query(VISIBLE)
        with patch("engraving.selection_candidates.MAX_CANDIDATES", 1):
            self.assert_reject("SELECTION_QUERY_LIMIT", self.page, VISIBLE, before, offset=0, limit=1)
        saved = c.document.drawing
        # Bypass the normal editor only to prove the candidate code cannot
        # trust ambiguous IDs even if a malformed Drawing is supplied.
        c.document = Document(replace(saved, entities=(*saved.entities, replace(saved.entities[0], layer="Same shape"))))
        self.assert_reject("INVALID_SELECTION_SOURCE", self.query, VISIBLE | {"entity_id": a, "layer": "Contours"})

    def test_registered_strict_MCP_reads_and_confirms_same_real_desktop_selection(self):
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.workspace)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        c = window.commands
        (a, b, key, off, ice), cir, *_ = prepare(c)
        before = self.snapshot(c)
        api_query = VISIBLE | {"entity_type": "LINE"}
        command = "query_selection_candidates"
        reader = "read_selection_candidates"
        chooser = "confirm_selection_candidates"

        def request(ws, name, args):
            # Test the real dispatcher in-process without a native IPC socket
            # or executing a GUI refresh on the MCP worker thread.
            refresh = c.on_change
            c.on_change = None
            try:
                return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                                   json.dumps({"tool": name, "arguments": args}).encode())
            finally:
                c.on_change = refresh

        async def real():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.workspace)
                tools = {tool.name: tool.input_schema for tool in await api.list_tools()}
                for name in (command, reader, chooser):
                    self.assertFalse(tools[name]["additionalProperties"])
                args = dict(query=api_query, **c.guard())
                head = (await api.call_tool(command, args | {"limit": 1})).structured_content["result"]
                self.assertEqual(head, c.query_selection_candidates(**args, limit=1))
                self.assertEqual(head["next_offset"], 1)
                self.assertEqual(c.document.selection, (cir,))
                sub = args | dict(candidate_hash=head["candidate_hash"], expected_selection_epoch=head["selection_epoch"])
                page = (await api.call_tool(reader, sub | {"offset": 1, "limit": 2})).structured_content["result"]
                self.assertEqual([row["entity_id"] for row in page["candidates"]], [b, key])
                self.assertEqual(page, c.read_selection_candidates(**sub, offset=1, limit=2))
                with self.assertRaises(ToolError):
                    await api.call_tool(command, args | {"allow_autoselect": True})
                with self.assertRaises(ToolError):
                    await api.call_tool(command, args | {"query": api_query | {"arbitrary": "guess"}})
                with self.assertRaises(ToolError):
                    await api.call_tool(chooser, sub)
                refused = (await api.call_tool(chooser, sub | {"entity_ids": [b, key]})).structured_content
                self.assertEqual(refused["error"]["code"], "LAYER_NOT_EDITABLE")
                self.assertEqual(c.document.selection, (cir,))
                confirmed = (await api.call_tool(chooser, sub | {"entity_ids": [b, a]})).structured_content["result"]
                self.assertEqual(confirmed["entity_ids"], [b, a])
                stale = (await api.call_tool(reader, sub)).structured_content
                self.assertEqual(stale["error"]["code"], "STALE_SELECTION")
        asyncio.run(real())
        window.refresh()
        app.processEvents()
        after = self.snapshot(c)
        self.assertEqual(after[:2], before[:2])
        self.assertEqual(after[4:], before[4:])
        self.assertEqual(c.document.selection, (b, a))
        self.assertEqual(window.commands.get_selection(c.document.id)["count"], 2)
