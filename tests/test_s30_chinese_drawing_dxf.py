"""Registered S30 creation → DXF transfer, reusing the independent R12 reader."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import ezdxf
from mcp.server.mcpserver.exceptions import ToolError

from engraving import chinese_edit_dxf, storage
from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.geometry import Circle
import test_s05_drawing_batch as batch
import test_s17_split_convex_line_toolpath as support
import test_s30_chinese_drawing_task as chinese
import test_s30_chinese_edit_dxf as edited

_DRAW = "preview_chinese_drawing_task"
_DRAW_CONFIRM = "confirm_chinese_drawing_task"
_PREVIEW = "preview_chinese_drawing_dxf"
_WRITE = "confirm_chinese_drawing_dxf"
_READ = "read_chinese_drawing_dxf"


class ChineseDrawingDxfTests(unittest.TestCase):
    Support = support.SplitConvexLineToolpathTests
    setUp = Support.setUp
    tool = Support.tool
    state = Support.state

    def draw(self, origin=(0, 0)):
        self.c.create_layer("外框", color=3, **self.c.guard())
        self.c.create_layer("孔位", color=1, **self.c.guard())
        x, y = origin
        vertices = ((x, y), (x+40.125, y), (x+40.125, y+26.75), (x, y+26.75))
        task = "；".join(chinese.line(a, b, "外框") for a, b in zip(vertices, vertices[1:]+vertices[:1], strict=True))
        centers = ((x+8.125, y+12.5), (x+31.75, y+13.5))
        task += "；" + chinese.circle(centers[0], 1.375, "孔位") + "；" + chinese.circle(centers[1], 2.75, "孔位")
        p = self.tool(_DRAW, {"task": task, **self.c.guard()})
        result = self.tool(_DRAW_CONFIRM, batch.confirm_input(p))
        self.assertEqual(list(self.workspace.iterdir()), [])
        return result, vertices, centers

    @staticmethod
    def args(result, name, ids=None):
        return batch.read_input(result) | {"filename": name,
            "entity_ids": ids if ids is not None else [row["id"] for row in result["entities"]], "format": "dxf-r12"}

    def reject(self, tool, args, code, *, consumed=False):
        before = self.state()
        with self.assertRaises(WorkbenchError) as error:
            getattr(self.c, tool)(workspace=self.workspace, **args)
        self.assertEqual(error.exception.code, code)
        outcome = self.tool(tool, args, error=True)
        self.assertEqual(outcome["code"], "DXF_PREVIEW_UNAVAILABLE" if consumed else code, outcome)
        self.assertFalse({"readback", "file_sha256", "export_preview_id"} & outcome.keys())
        self.assertEqual(self.state(), before)

    def test_real_r12_near_and_far_exact_created_ids_separate_permission_and_layers(self):
        for index, origin in enumerate(((0., 0.), (-950000.125, 850000.5))):
            with self.subTest(origin=origin):
                self.c = Commands()
                result, vertices, centers = self.draw(origin)
                name = f"独立木板 {index}.dxf"
                args = self.args(result, name)
                original = self.state()
                with patch.object(chinese_edit_dxf, "_publish", side_effect=AssertionError("preview wrote")):
                    preview = self.tool(_PREVIEW, args)
                self.assertEqual(self.state(), original)
                self.assertEqual(preview["scope"], "chinese_drawing_dxf_preview")
                self.assertEqual(preview["entity_ids"], args["entity_ids"])
                self.assertEqual(preview["format_check"]["unit_basis"], "explicit")
                self.assertIsNone(preview["format_check"]["embedded_units"])
                self.reject(_WRITE, edited.export_args(preview, False), "CONFIRMATION_REQUIRED")
                wrong = edited.export_args(preview) | {"export_hash": preview["result_hash"]}
                self.reject(_WRITE, wrong, "DXF_PREVIEW_MISMATCH")
                receipt = self.tool(_WRITE, edited.export_args(preview))
                path = self.workspace / name
                self.assertEqual(receipt["scope"], "chinese_drawing_dxf_result")
                self.assertEqual(receipt["readback_status"], "verified")
                self.assertEqual(receipt["file_sha256"], sha256(path.read_bytes()).hexdigest())
                self.assertEqual(preview["planned_file_sha256"], receipt["file_sha256"])
                self.assertEqual(receipt["readback"]["modelspace_entity_count"], 6)
                self.assertEqual(receipt["readback"]["dxf_version"], "AC1009")
                self.assertFalse(receipt["readback"]["source_ids_in_file"])
                self.assertEqual([row["entity_id"] for row in receipt["readback"]["entities"]], args["entity_ids"])
                self.assertEqual(self.tool(_READ, edited.read_args(receipt)),
                                 self.c.read_chinese_drawing_dxf(**edited.read_args(receipt), workspace=self.workspace))
                self.reject(_WRITE, edited.export_args(preview), "DXF_PREVIEW_UNAVAILABLE")
                actual = ezdxf.readfile(path)
                self.assertEqual(actual.dxfversion, "AC1009")
                model = list(actual.modelspace())
                self.assertEqual([e.dxftype() for e in model], ["LINE"]*4 + ["CIRCLE"]*2)
                self.assertEqual([e.dxf.layer for e in model], ["外框"]*4 + ["孔位"]*2)
                self.assertEqual([e.dxf.color for e in model], [256]*6)
                self.assertEqual([r.dxf.color for r in actual.layers if r.dxf.name in ("外框", "孔位")], [3, 1])
                for e, a, b in zip(model[:4], vertices, vertices[1:] + vertices[:1], strict=True):
                    self.assertEqual(tuple(e.dxf.start)[:2], a)
                    self.assertEqual(tuple(e.dxf.end)[:2], b)
                self.assertEqual([tuple(e.dxf.center)[:2] for e in model[4:]], list(centers))
                self.assertEqual([e.dxf.radius for e in model[4:]], [1.375, 2.75])
                self.assertEqual(self.c.document.drawing, original[1])
                self.assertFalse(list(self.workspace.glob(".engraving-s30-*")))
                path.unlink()

    def test_missing_reordered_foreign_ids_bad_receipt_and_late_geometry_fail_before_write(self):
        result, _, _ = self.draw()
        args = self.args(result, "不应生成.dxf")
        ids = args["entity_ids"]
        for wrong in (ids[:-1], list(reversed(ids)), ids[:-1] + ["x"*32], ids[:-1] + [ids[-2]]):
            self.reject(_PREVIEW, args | {"entity_ids": wrong}, "INVALID_DXF_SCOPE")
        self.reject(_PREVIEW, args | {"result_hash": "0"*64}, "DRAWING_BATCH_RESULT_UNAVAILABLE")
        self.reject(_PREVIEW, args | {"filename": "../不能写.dxf"}, "INVALID_DXF_FILENAME")
        with self.assertRaises(ToolError):
            self.tool(_PREVIEW, args | {"overwrite": True})
        genuine = storage._r12_bytes

        def corrupted(drawing):
            last = drawing.entities[-1]
            wrong = replace(last, geometry=Circle(last.geometry.center, last.geometry.radius + .125))
            return genuine(replace(drawing, entities=(*drawing.entities[:-1], wrong)))

        with patch.object(storage, "_r12_bytes", side_effect=corrupted):
            self.reject(_PREVIEW, args, "DXF_HANDOFF_VERIFY_FAILED")
        self.assertEqual(list(self.workspace.iterdir()), [])

    def test_occupied_destination_failure_during_stage_and_same_bytes_replacement(self):
        result, _, _ = self.draw()
        name = "碰撞.dxf"
        old = self.workspace / name
        p = self.tool(_PREVIEW, self.args(result, name))
        old.write_bytes(b"synthetic existing file")
        self.reject(_WRITE, edited.export_args(p), "OUTPUT_EXISTS", consumed=True)
        self.assertEqual(old.read_bytes(), b"synthetic existing file")
        name = "暂存失败.dxf"
        p = self.tool(_PREVIEW, self.args(result, name))
        with patch.object(chinese_edit_dxf.os, "fsync", side_effect=OSError("synthetic fsync failure")):
            self.reject(_WRITE, edited.export_args(p), "DXF_EXPORT_IO", consumed=True)
        self.assertFalse((self.workspace / name).exists())
        fail_name = "最终读回换件.dxf"
        p = self.tool(_PREVIEW, self.args(result, fail_name))
        fail_path = self.workspace / fail_name
        report = chinese_edit_dxf._file_report
        changed = []

        def after_write(data, filename, expected):
            read = report(data, filename, expected)
            if fail_path.is_file() and not changed:
                same = self.workspace / "字节相同的另一物件.tmp"
                same.write_bytes(data)
                same.replace(fail_path)
                changed.append(True)
            return read

        with patch.object(chinese_edit_dxf, "_file_report", side_effect=after_write):
            failed_readback = self.tool(_WRITE, edited.export_args(p))
        self.assertEqual(changed, [True])
        self.assertEqual(failed_readback["status"], "written")
        self.assertEqual(failed_readback["readback_status"], "unavailable")
        self.assertIsNone(failed_readback["export_id"])
        self.assertEqual(failed_readback["readback_error"]["code"], "DXF_OUTPUT_CHANGED")
        self.assertEqual(sha256(fail_path.read_bytes()).hexdigest(), p["planned_file_sha256"])
        name = "发布并读回.dxf"
        p = self.tool(_PREVIEW, self.args(result, name))
        receipt = self.tool(_WRITE, edited.export_args(p))
        path = self.workspace / name
        same = self.workspace / "副本.tmp"
        same.write_bytes(path.read_bytes())
        same.replace(path)
        self.reject(_READ, edited.read_args(receipt), "DXF_OUTPUT_CHANGED")
        self.assertFalse(list(self.workspace.glob(".engraving-s30-*")))

    def test_edit_undo_redo_and_workspace_identity_never_reuse_authority(self):
        result, _, _ = self.draw()
        p = self.tool(_PREVIEW, self.args(result, "不许可重放.dxf"))
        self.c.move_entities([result["entities"][-1]["id"]], (1., .125), **self.c.guard())
        self.c.undo(**self.c.guard())
        self.c.redo(**self.c.guard())
        self.c.undo(**self.c.guard())
        self.reject(_WRITE, edited.export_args(p) | self.c.guard() | {"expected_selection_epoch": self.c.document.selection_epoch},
                    "DXF_PREVIEW_UNAVAILABLE")
        self.reject(_PREVIEW, self.args(result, "过期.dxf") | self.c.guard() | {"expected_selection_epoch": self.c.document.selection_epoch},
                    "DRAWING_BATCH_RESULT_UNAVAILABLE")
        self.assertEqual(list(self.workspace.iterdir()), [])
        self.c = Commands()
        result, _, _ = self.draw()
        p = self.tool(_PREVIEW, self.args(result, "换工作区.dxf"))
        alt = self.enterContext(TemporaryDirectory())
        with self.assertRaises(WorkbenchError) as error:
            self.c.confirm_chinese_drawing_dxf(workspace=Path(alt), **edited.export_args(p))
        self.assertEqual(error.exception.code, "DXF_PREVIEW_MISMATCH")
        self.assertFalse((Path(alt) / p["filename"]).exists())
        self.assertFalse((self.workspace / p["filename"]).exists())

    def test_old_edited_result_contract_and_ticket_namespace_remain_independent(self):
        result, _, _ = self.draw()
        args = self.args(result, "绘制定稿.dxf")
        drawn = self.tool(_PREVIEW, args)
        self.reject("preview_chinese_edit_dxf", args, "TASK_RESULT_UNAVAILABLE")
        self.reject("confirm_chinese_edit_dxf", edited.export_args(drawn), "DXF_PREVIEW_UNAVAILABLE")
        only_one = args["entity_ids"][0]
        no_change_task = f"把对象「{only_one}」平移 X0毫米，Y0毫米"
        resolved = self.tool("resolve_chinese_edit_task", {"task": no_change_task, **self.c.guard()})
        preview = self.tool("preview_chinese_edit_task", {"task": no_change_task,
            "resolution_hash": resolved["resolution_hash"], "expected_selection_epoch": resolved["selection_epoch"],
            "choices": [], **self.c.guard()})
        edit_receipt = self.tool("confirm_chinese_edit_task", {
            "task_preview_id": preview["task_preview_id"], "task_hash": preview["task_hash"],
            "expected_selection_epoch": preview["selection_epoch"], "confirmed": True, **self.c.guard(),
        })
        old_preview = self.tool("preview_chinese_edit_dxf", {
            **batch.read_input(edit_receipt), "filename": "原编辑子集.dxf", "entity_ids": [only_one], "format": "dxf-r12",
        })
        self.reject(_WRITE, edited.export_args(old_preview), "DXF_PREVIEW_UNAVAILABLE")
        old = self.tool("confirm_chinese_edit_dxf", edited.export_args(old_preview))
        new = self.tool(_WRITE, edited.export_args(drawn))
        self.assertEqual(old["scope"], "chinese_edit_dxf_result")
        self.assertEqual(old["readback"]["modelspace_entity_count"], 1)
        self.assertEqual(old["readback"]["entities"][0], new["readback"]["entities"][0])
        self.reject(_READ, edited.read_args(old), "DXF_RESULT_UNAVAILABLE")
        self.reject("read_chinese_edit_dxf", edited.read_args(new), "DXF_RESULT_UNAVAILABLE")
