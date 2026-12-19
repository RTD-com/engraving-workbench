"""Synthetic blank drafting and registered MCP workflow; no source or output files."""

from copy import deepcopy
from math import inf, nan
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError

from engraving import drawing_batch
from engraving.commands import Commands
from engraving.document import Document, WorkbenchError
import test_s17_split_convex_line_toolpath as support

_PREVIEW = "preview_drawing_batch"
_CONFIRM = "confirm_drawing_batch"
_READ = "read_drawing_batch_result"


def line(start, end, layer="0"):
    return {"kind": "line", "layer": layer, "start_mm": list(start), "end_mm": list(end)}


def circle(center, radius, layer="0"):
    return {"kind": "circle", "layer": layer, "center_mm": list(center), "radius_mm": radius}


def confirm_input(report, confirmed=True):
    return {**_context(report), "preview_id": report["preview_id"], "plan_hash": report["plan_hash"],
            "confirmed": confirmed}


def read_input(result):
    return {**_context(result), "result_id": result["result_id"], "result_hash": result["result_hash"]}


def _context(report):
    return {"document_id": report["document_id"], "expected_revision": report["revision"],
            "expected_selection_epoch": report["selection_epoch"]}


class DrawingBatchTests(unittest.TestCase):
    Support = support.SplitConvexLineToolpathTests
    setUp = Support.setUp
    tool = Support.tool
    state = Support.state

    def preview(self, inputs):
        return self.tool(_PREVIEW, {"items": inputs, **self.c.guard()})

    def rejected(self, tool, inputs, code):
        initial = self.state()
        with self.assertRaises(WorkbenchError) as error:
            getattr(self.c, tool)(**inputs)
        self.assertEqual(error.exception.code, code)
        report = self.tool(tool, inputs, error=True)
        self.assertEqual(report["code"], code, report)
        self.assertFalse({"entities", "result_hash", "preview_id"} & report.keys())
        self.assertEqual(initial, self.state())

    def test_blank_panel_preview_commit_and_actual_native_readback_with_one_undo(self):
        points = ((-4, 1), (55, 1), (55, 31), (-4, 31))
        items = [line(a, b) for a, b in zip(points, points[1:] + points[:1], strict=True)]
        items += [circle((8.125, 12.5), 1.5), circle((45.25, 18.5), 2.75)]
        initial = self.state()
        preview = self.preview(items)
        self.assertEqual(initial, self.state())
        self.assertEqual(preview["entity_count"], 6)
        self.assertEqual([e["type"] for e in preview["entities"]], ["LINE"]*4 + ["CIRCLE"]*2)
        shown = deepcopy(preview)
        preview["entities"][-1]["radius_mm"] = 99
        result = self.tool(_CONFIRM, confirm_input(preview))
        self.assertTrue(result["applied"])
        self.assertEqual(result["readback_status"], "current")
        self.assertEqual(result["entities"], shown["entities"])
        ids = [row["id"] for row in result["entities"]]
        self.assertEqual(len(set(ids)), 6)
        self.assertEqual([e.id for e in self.c.document.drawing.entities], ids)
        self.assertEqual(result["revision"], preview["revision"] + 1)
        self.assertEqual(self.c.document.selection, ())
        self.assertEqual(self.c.get_document()["entity_counts"], {"LINE": 4, "CIRCLE": 2})
        self.assertEqual(len(self.c.document._history), 2)
        self.assertEqual(self.tool(_READ, read_input(result)), self.c.read_drawing_batch_result(**read_input(result)))
        self.rejected(_CONFIRM, confirm_input(shown) | self.c.guard(), "DRAWING_BATCH_PREVIEW_UNAVAILABLE")
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.entities, ())
        self.c.redo(**self.c.guard())
        self.assertEqual([e.id for e in self.c.document.drawing.entities], ids)
        self.rejected(_READ, read_input(result) | self.c.guard(), "DRAWING_BATCH_RESULT_UNAVAILABLE")
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_existing_selection_layers_exact_far_geometry_and_old_edit_tool_unchanged(self):
        self.c.create_layer("Finite outlines", **self.c.guard())
        self.c.create_layer("孔位", **self.c.guard())
        old = self.c.create_circle((7.25, 16.75), 4.25, **self.c.guard())["entity_id"]
        initial = self.state()
        items = [circle((-950000.125, 850001.25), 1.375, "孔位"),
                 line((-949999.875, 850004.75), (-949939.375, 850005.125), "finite outlines")]
        direct = self.c.preview_drawing_batch(items, **self.c.guard())
        self.assertEqual(initial, self.state())
        via_mcp = self.preview(items)
        def unallocated(report):
            return [{key: value for key, value in row.items() if key != "id"} for row in report["entities"]]
        self.assertEqual(unallocated(direct), unallocated(via_mcp))
        self.rejected(_CONFIRM, confirm_input(direct), "DRAWING_BATCH_PREVIEW_UNAVAILABLE")
        response = self.c.confirm_drawing_batch(**confirm_input(via_mcp))
        self.assertEqual(response["entities"], via_mcp["entities"])
        self.assertEqual([r["layer"] for r in response["entities"]], ["孔位", "Finite outlines"])
        self.assertEqual(self.c.document.selection, (old,))
        self.assertEqual(self.c.document.selection_epoch, via_mcp["selection_epoch"])
        self.assertEqual(self.c.document.drawing.entities[0].id, old)
        edit = self.tool("preview_edit_transaction", {"steps": [
            {"operation": "move_entities", "entity_ids": [old], "delta_mm": [.125, 0.]}], **self.c.guard()})
        self.assertEqual(edit["targeted_entity_ids"], [old])
        self.assertEqual(self.tool(_READ, read_input(response)), response)

    def test_late_bad_item_and_unknown_locked_hidden_or_frozen_layer_are_atomic(self):
        for name, flags in (("Locked", {"locked": True}), ("Off", {"off": True}), ("Frozen", {"frozen": True})):
            self.c.create_layer(name, **self.c.guard())
            self.c.update_layer(name, **flags, **self.c.guard())
        for name, code in (("Missing", "UNKNOWN_LAYER"), ("Locked", "LAYER_NOT_EDITABLE"),
                           ("Off", "LAYER_NOT_EDITABLE"), ("Frozen", "LAYER_NOT_EDITABLE")):
            with self.subTest(layer=name):
                self.rejected(_PREVIEW, {"items": [line((1, 3), (4, 8)), circle((5, 9), 1, name)],
                                         **self.c.guard()}, code)
        for late in (line((2, 5), (2, 5)), line((1, 1), (1, 1+1e-12)), circle((1e12-50, 1), 1e-5),
                     circle((1e12-.125, 1), 0.25), line((1, 5), (1e12+1, 5))):
            with self.subTest(late=late):
                with self.assertRaises(WorkbenchError) as e:
                    self.c.preview_drawing_batch([line((1, 3), (4, 8)), late], **self.c.guard())
                self.assertEqual(e.exception.code, "INVALID_DRAWING_BATCH")
                if abs(late.get("end_mm", [0])[0]) <= 1e12:
                    self.rejected(_PREVIEW, {"items": [line((1, 3), (4, 8)), late], **self.c.guard()},
                                  "INVALID_DRAWING_BATCH")
        self.assertEqual(self.c.document.drawing.entities, ())
        valid = self.preview([line((1, 3), (4, 8))])
        self.rejected(_PREVIEW, {"items": [line((2, 5), (2, 5))], **self.c.guard()}, "INVALID_DRAWING_BATCH")
        self.rejected(_CONFIRM, confirm_input(valid), "DRAWING_BATCH_PREVIEW_UNAVAILABLE")

    def test_exact_number_schema_and_count_limit(self):
        good = line((0, 0), (3, 6))
        self.assertEqual(self.preview([line((0, i), (3, 6+i)) for i in range(12)])["entity_count"], 12)
        for bad in ({k: v for k, v in good.items() if k != "layer"}, good | {"unknown": True},
                    good | {"start_mm": [True, 0]}, good | {"start_mm": ["1", 0]}, good | {"start_mm": [nan, 0]},
                    good | {"end_mm": [inf, 0]}, good | {"kind": "arc"}):
            before = self.state()
            with self.assertRaises(WorkbenchError):
                self.c.preview_drawing_batch([bad], **self.c.guard())
            with self.assertRaises(ToolError):
                self.tool(_PREVIEW, {"items": [bad], **self.c.guard()})
            self.assertEqual(before, self.state())
        for items in ([], [good]*13):
            with self.assertRaises(WorkbenchError):
                self.c.preview_drawing_batch(items, **self.c.guard())
            with self.assertRaises(ToolError):
                self.tool(_PREVIEW, {"items": items, **self.c.guard()})

    def test_decline_expiration_hash_mismatch_and_selection_document_aba(self):
        existing = self.c.create_line((3, 6), (7, 8), **self.c.guard())["entity_id"]
        items = [line((40, 3), (59, 14))]
        before = self.state()
        preview = self.preview(items)
        self.rejected(_CONFIRM, confirm_input(preview) | {"plan_hash": "0"*64}, "PREVIEW_MISMATCH")
        declined = self.tool(_CONFIRM, confirm_input(preview, False))
        self.assertFalse(declined["applied"])
        self.rejected(_CONFIRM, confirm_input(preview), "DRAWING_BATCH_PREVIEW_UNAVAILABLE")
        with patch.object(drawing_batch, "monotonic", return_value=120.0):
            preview = self.preview(items)
        with patch.object(drawing_batch, "monotonic", return_value=420.0):
            self.rejected(_CONFIRM, confirm_input(preview), "DRAWING_BATCH_PREVIEW_UNAVAILABLE")
        self.assertEqual(self.state(), before)
        preview = self.preview(items)
        self.c.select_entities([])
        self.c.select_entities([existing])
        self.rejected(_CONFIRM, confirm_input(preview), "STALE_SELECTION")
        self.rejected(_CONFIRM, confirm_input(preview) | {"expected_selection_epoch": self.c.document.selection_epoch},
                      "DRAWING_BATCH_PREVIEW_UNAVAILABLE")
        old = self.c.document
        preview = self.preview(items)
        self.c.document = Document(old.drawing)
        # Same public counters and ID cannot stand in for the original Document.
        self.c.document.id = old.id
        self.c.document.revision = old.revision
        self.c.document.selection = old.selection
        self.c.document.selection_epoch = old.selection_epoch
        self.rejected(_CONFIRM, confirm_input(preview), "PREVIEW_MISMATCH")

    def test_late_display_callback_reports_commit_without_fabricated_readback(self):
        preview = self.preview([circle((4.625, 7.75), 2.25)])
        next_calls = []
        def on_change():
            next_calls.append(True)
            self.c.on_change = None
            self.c.create_line((3, 6), (7, 8), **self.c.guard())
        self.c.on_change = on_change
        result = self.tool(_CONFIRM, confirm_input(preview))
        self.assertEqual(next_calls, [True])
        self.assertTrue(result["applied"])
        self.assertEqual(result["readback_status"], "unavailable")
        self.assertFalse({"result_id", "entities"} & result.keys())
        self.assertEqual(self.c.get_document()["entity_counts"], {"LINE": 1, "CIRCLE": 1})

    def test_reentrant_new_preview_never_commits_the_old_ticket(self):
        items = [circle((3, 4), 1.5)]
        first = self.preview(items)
        actual = self.c._target_layer
        captured = []
        def reenter(doc, layer_name):
            with patch.object(self.c, "_target_layer", side_effect=actual):
                captured.append(self.c.preview_drawing_batch([line((1, 1), (3, 3))], **self.c.guard()))
            return actual(doc, layer_name)
        with patch.object(self.c, "_target_layer", side_effect=reenter):
            with self.assertRaises(WorkbenchError) as error:
                self.c.confirm_drawing_batch(**confirm_input(first))
        self.assertEqual(error.exception.code, "DRAWING_BATCH_PREVIEW_UNAVAILABLE")
        self.assertEqual(self.c.document.drawing.entities, ())
        self.assertEqual(len(captured), 1)
        self.assertEqual(self.c.confirm_drawing_batch(**confirm_input(captured[0]))["entity_count"], 1)
