"""Registered MCP coverage of fixed Chinese construction with no mixed edit or file action."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from engraving import chinese_drawing_task
from engraving.document import WorkbenchError
import test_s17_split_convex_line_toolpath as support
import test_s05_drawing_batch as batch

_PREVIEW = "preview_chinese_drawing_task"
_CONFIRM = "confirm_chinese_drawing_task"
_READ = "read_chinese_drawing_result"


def line(start, end, layer="0"):
    return (f"在图层「{layer}」画直线，起点 X{start[0]}毫米，Y{start[1]}毫米，"
            f"终点 X{end[0]}毫米，Y{end[1]}毫米")


def circle(center, radius, layer="0"):
    return f"在图层「{layer}」画圆，圆心 X{center[0]}毫米，Y{center[1]}毫米，半径 {radius}毫米"


class ChineseDrawingTaskTests(unittest.TestCase):
    Support = support.SplitConvexLineToolpathTests
    setUp = Support.setUp
    state = Support.state
    tool = Support.tool

    def preview(self, task):
        return self.tool(_PREVIEW, {"task": task, **self.c.guard()})

    def reject(self, tool, args, code):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            getattr(self.c, tool)(**args)
        self.assertEqual(error.exception.code, code)
        result = self.tool(tool, args, error=True)
        self.assertEqual(result["code"], code)
        self.assertFalse({"preview_id", "entities", "result_hash"} & result.keys())
        self.assertEqual(before, self.state())
        return result

    def test_blank_panel_geometry_exact_task_and_single_undo_via_registered_mcp(self):
        self.c.create_layer("孔位", **self.c.guard())
        vertices = ((0, 0), (72.125, 0), (72.125, 36.5), (0, 36.5))
        task = "；".join([line(start, end) for start, end in zip(vertices, vertices[1:]+vertices[:1], strict=True)]
                        + [circle((6.25, 8.75), 1.25, "孔位"), circle((65.75, 18), 2.5, "孔位")]) + "。"
        before = self.state()
        with patch.object(self.c, "create_line", side_effect=AssertionError("immediate creator not allowed")), \
                patch.object(self.c, "create_circle", side_effect=AssertionError("immediate creator not allowed")):
            p = self.preview(task)
            self.assertEqual(self.state(), before)
            self.assertEqual(p["scope"], chinese_drawing_task.SCOPE)
            self.assertEqual(p["source_task"], task)
            self.assertEqual(p["entity_count"], 6)
            self.assertEqual([entity["type"] for entity in p["entities"]], ["LINE"]*4 + ["CIRCLE"]*2)
            self.assertEqual(p["entities"][0]["start"], [0., 0.])
            self.assertEqual(p["entities"][0]["end"], [72.125, 0.])
            self.assertEqual(p["entities"][4]["radius"], 1.25)
            self.assertEqual(p["entities"][5]["center"], [65.75, 18.])
            self.assertEqual(p["entities"][4]["layer"], "孔位")
            exact_preview = deepcopy(p)
            p["source_task"] = "替身"
            p["entities"][0]["start"][0] = -99
            receipt = self.tool(_CONFIRM, batch.confirm_input(p))
        self.assertEqual(receipt["source_task"], task)
        self.assertTrue(receipt["applied"])
        self.assertEqual(receipt["readback_status"], "current")
        self.assertEqual(receipt["entities"], exact_preview["entities"])
        self.assertEqual(receipt["revision"], exact_preview["revision"] + 1)
        self.assertEqual(receipt["selection_epoch"], exact_preview["selection_epoch"])
        self.assertEqual(self.c.document.selection, ())
        identifiers = [row["id"] for row in receipt["entities"]]
        self.assertEqual(self.tool(_READ, batch.read_input(receipt)),
                         self.c.read_chinese_drawing_result(**batch.read_input(receipt)))
        self.assertEqual([item.id for item in self.c.document.drawing.entities], identifiers)
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.entities, ())
        self.c.redo(**self.c.guard())
        self.assertEqual([item.id for item in self.c.document.drawing.entities], identifiers)
        self.reject(_READ, batch.read_input(receipt) | self.c.guard(), "DRAWING_BATCH_RESULT_UNAVAILABLE")
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_nonzero_signed_far_coordinates_and_precision_fail_closed(self):
        self.c.create_layer("外边", **self.c.guard())
        arc_free = line(("-950000.125", "+850004.500"), ("-950010.875", "+850006.250"), "外边")
        hole = circle((-950001.25, 850012.625), 1.375)
        direct = self.c.preview_chinese_drawing_task(arc_free + "；" + hole, **self.c.guard())
        self.assertEqual(direct["entities"][0]["start"], [-950000.125, 850004.5])
        self.assertEqual(direct["entities"][0]["end"], [-950010.875, 850006.25])
        self.assertEqual(direct["entities"][1]["center"], [-950001.25, 850012.625])
        self.assertEqual(direct["entities"][1]["radius"], 1.375)
        for late, code in (
                (line((1, "999999999999.99999"), (3, 4)), "INVALID_CHINESE_DRAWING_TASK"),
                (line(("-999999.000000000001", 0), ("-999999.000000000002", 2)), "INVALID_CHINESE_DRAWING_TASK"),
                (circle(("999999999991.125", 2), ".000003"), "INVALID_DRAWING_BATCH")):
            self.reject(_PREVIEW, {"task": arc_free + "；" + late, **self.c.guard()}, code)
        p = self.preview(arc_free + "；" + hole)
        report = self.c.confirm_chinese_drawing_task(**batch.confirm_input(p))
        self.assertEqual(report["entities"], p["entities"])

    def test_unsupported_or_late_mixed_units_grammar_cannot_leave_a_prefix(self):
        good = line((1, 3), (9, 6))
        edit = "把对象「stable」平移 X1毫米，Y0毫米"
        for late in (edit, "画圆，圆心 X6毫米，Y8毫米，半径1毫米",
                     "在图层「0」画圆，圆心 X6厘米，Y8毫米，半径1毫米",
                     "在图层「0」画圆，圆心 X6毫米，Y8毫米，半径1e3毫米",
                     circle((4, 5), -1), circle((4, 5), 1) + "并保存",
                     circle((4, 5), 1).replace("，", ","),
                     circle((4, 5), 1) + "\n" + edit):
            result = self.reject(_PREVIEW, {"task": good + "；" + late, **self.c.guard()}, "INVALID_CHINESE_DRAWING_TASK")
            if "\n" not in late:
                self.assertIn("第 2 项", result["message"])
            self.assertEqual(self.c.document.drawing.entities, ())
        self.reject(_PREVIEW, {"task": "；".join([good] * 13), **self.c.guard()}, "INVALID_CHINESE_DRAWING_TASK")
        current = self.preview(good)
        self.reject(_PREVIEW, {"task": good + "；" + edit, **self.c.guard()}, "INVALID_CHINESE_DRAWING_TASK")
        self.reject(_CONFIRM, batch.confirm_input(current), "DRAWING_BATCH_PREVIEW_UNAVAILABLE")

    def test_layer_eligibility_blank_scope_and_no_implicit_layer_creation(self):
        self.c.create_layer("Locked", **self.c.guard())
        self.c.update_layer("Locked", locked=True, **self.c.guard())
        self.reject(_PREVIEW, {"task": line((1, 4), (9, 6)) + "；" + circle((7, 8), 1.5, "Locked"),
                               **self.c.guard()}, "LAYER_NOT_EDITABLE")
        self.reject(_PREVIEW, {"task": circle((7, 8), 1.5, "Missing"), **self.c.guard()}, "UNKNOWN_LAYER")
        self.c.create_circle((3, 4), 2, **self.c.guard())
        self.reject(_PREVIEW, {"task": circle((7, 8), 1.5), **self.c.guard()}, "CHINESE_DRAWING_NEEDS_BLANK_DOCUMENT")

    def test_generic_chinese_edit_and_chinese_drawing_cannot_cross_confirm_or_read(self):
        task = line((1, 3), (9, 6))
        generic = self.tool("preview_drawing_batch", {"items": [batch.line((1, 3), (9, 6))], **self.c.guard()})
        specific = self.preview(task)
        self.assertNotEqual(generic["scope"], specific["scope"])
        self.reject(_CONFIRM, batch.confirm_input(generic), "DRAWING_BATCH_PREVIEW_UNAVAILABLE")
        self.reject("confirm_drawing_batch", batch.confirm_input(specific), "DRAWING_BATCH_PREVIEW_UNAVAILABLE")
        self.reject("confirm_chinese_edit_task", {
            "document_id": specific["document_id"], "expected_revision": specific["revision"],
            "expected_selection_epoch": specific["selection_epoch"], "task_preview_id": specific["preview_id"],
            "task_hash": specific["plan_hash"], "confirmed": True,
        }, "TASK_PREVIEW_UNAVAILABLE")
        declined = self.tool(_CONFIRM, batch.confirm_input(specific, False))
        self.assertFalse(declined["applied"])
        self.reject(_CONFIRM, batch.confirm_input(specific), "DRAWING_BATCH_PREVIEW_UNAVAILABLE")
        receipt = self.tool("confirm_drawing_batch", batch.confirm_input(generic))
        self.reject(_READ, batch.read_input(receipt), "DRAWING_BATCH_RESULT_UNAVAILABLE")
        anchored_id = receipt["entities"][0]["id"]
        resolved = self.tool("resolve_chinese_edit_task", {
            "task": f"把对象「{anchored_id}」平移 X0.5毫米，Y-0.25毫米", **self.c.guard(),
        })
        self.assertEqual(resolved["clauses"][0]["status"], "unique")
        self.c.undo(**self.c.guard())
        specific = self.preview(task)
        receipt = self.tool(_CONFIRM, batch.confirm_input(specific))
        self.reject("read_drawing_batch_result", batch.read_input(receipt), "DRAWING_BATCH_RESULT_UNAVAILABLE")

    def test_replaced_and_reverted_version_never_accept_old_chinese_ticket(self):
        task = circle((3.25, 6.25), 1.25)
        p = self.preview(task)
        changed_spelling = self.preview(task + "。")
        self.assertNotEqual(p["plan_hash"], changed_spelling["plan_hash"])
        self.reject(_CONFIRM, batch.confirm_input(p), "DRAWING_BATCH_PREVIEW_UNAVAILABLE")
        self.c.create_line((5, 6), (7, 8), **self.c.guard())
        self.c.undo(**self.c.guard())
        self.assertEqual(self.c.document.drawing.entities, ())
        args = batch.confirm_input(changed_spelling) | self.c.guard()
        self.reject(_CONFIRM, args, "STALE_SELECTION")
        self.reject(_CONFIRM, args | {"expected_selection_epoch": self.c.document.selection_epoch},
                    "DRAWING_BATCH_PREVIEW_UNAVAILABLE")
