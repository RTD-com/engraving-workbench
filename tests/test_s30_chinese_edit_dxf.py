"""S30 distinct CAD-file approval, no-replace publication and true R12 readback."""

import asyncio
from dataclasses import replace
from hashlib import sha256
from io import StringIO
import json
from math import atan, cos, degrees, radians, sin
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ezdxf
from ezdxf.filemanagement import dxf_stream_info
from mcp.server.mcpserver.exceptions import ToolError

from engraving import chinese_edit_dxf as dxf, storage
from engraving.commands import Commands
from engraving.document import Entity, WorkbenchError
from engraving.geometry import make_polyline
from engraving.local_ipc import LocalCommandServer
from engraving.mcp_bridge import make_server
from test_s30_chinese_edit_task import confirmed, moving, role


def export_args(preview, flag=True):
    return {key: preview[key] for key in ("result_id", "result_hash", "filename", "export_preview_id", "export_hash", "document_id")} | {
        "expected_revision": preview["revision"], "expected_selection_epoch": preview["selection_epoch"], "confirmed": flag}


def read_args(receipt):
    return {key: receipt[key] for key in ("result_id", "result_hash", "filename", "export_id", "file_sha256", "document_id")} | {
        "expected_revision": receipt["revision"], "expected_selection_epoch": receipt["selection_epoch"]}


def authored_open_polyline(path, x, y, orientation):
    """A real R12 input with a native straight segment and distinct ± bulged arcs."""
    target = ezdxf.new("R12")
    target.encoding = "gbk"
    target.header["$DWGCODEPAGE"] = "ANSI_936"
    target.layers.new("原笔画 层", dxfattribs={"color": 3})
    space = target.modelspace()
    space.add_line((x, y-8.5), (x+orientation*17, y-6), dxfattribs={"layer": "原笔画 层", "color": 4})
    vertices = [(x+orientation*a, y+b, orientation*c) for a, b, c in
                ((-4.125, 1.25, 0), (.875, 2.5, .375), (6.75, 4, -1.25), (12.375, -.5, 0), (19, 5.125, 0))]
    space.add_polyline2d(vertices, format="xyb", close=False, dxfattribs={"layer": "原笔画 层", "color": 6})
    target.saveas(path)
    return vertices


class ChineseDxfHandoffTests(unittest.TestCase):
    def setUp(self):
        self.parent = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.workspace = self.parent / "中文 工作区"
        self.workspace.mkdir()
        (self.workspace / "保留.txt").write_bytes(b"user fixture: not output")
        self.c = Commands()

    def state(self):
        doc = self.c.document
        return (self.c.get_document(), doc.drawing, tuple(doc._history), doc._index, doc.selection, doc.selection_epoch)

    def files(self):
        return {p.name: p.read_bytes() for p in self.workspace.iterdir() if p.is_file() and not p.is_symlink()}

    def refuse(self, code, func, *args, **kwargs):
        before, files = self.state(), self.files()
        with self.assertRaises(WorkbenchError) as err:
            func(*args, **kwargs)
        self.assertEqual(err.exception.code, code, str(err.exception))
        self.assertEqual(self.state(), before)
        self.assertEqual(self.files(), files)
        return str(err.exception)

    def region(self, x, y, label):
        c = self.c
        c.create_layer(label+" 纹", 2, **c.guard())
        c.create_layer(label+" 弧", 3, **c.guard())
        a = c.create_line((x+2.25, y-4.75), (x+14.125, y+9.375), layer=label+" 纹", **c.guard())["entity_id"]
        c.set_entity_style([a], color=4, **c.guard())
        center, radius = (x+21.5, y+11.125), 7.5
        p = lambda angle: (center[0]+radius*cos(radians(angle)), center[1]+radius*sin(radians(angle)))
        b = c.create_arc(p(335), p(350), p(40), layer=label+" 弧", **c.guard())["entity_id"]
        circle = c.create_circle((x-7, y+11), 2.75, **c.guard())["entity_id"]
        other = c.create_line((x+18, y-14), (x+22, y-9), **c.guard())["entity_id"]
        c.select_entities([other])
        # Task encounter order intentionally differs from the original modelspace order.
        result = self.task(moving(b, ".125", "-.375")+"；"+moving(a, "-.375", ".125")+"；"+role(circle, "区域"))
        return result, a, b, circle, other

    def task(self, text):
        c = self.c
        resolution = c.resolve_chinese_edit_task(text, **c.guard())
        plan = c.preview_chinese_edit_task(text, resolution["resolution_hash"], **c.guard(),
                                           expected_selection_epoch=resolution["selection_epoch"], choices=[])
        return c.confirm_chinese_edit_task(**confirmed(plan))

    def preview(self, result, filename, ids, kind="dxf-r12", **arguments):
        return self.c.preview_chinese_edit_dxf(result["result_id"], result["result_hash"], filename, ids, kind,
                                               result["document_id"], result["revision"], result["selection_epoch"],
                                               workspace=arguments.pop("workspace", self.workspace), **arguments)

    def confirm(self, preview, **overrides):
        return self.c.confirm_chinese_edit_dxf(**(export_args(preview) | {"workspace": self.workspace} | overrides))

    def read(self, receipt, **overrides):
        return self.c.read_chinese_edit_dxf(**(read_args(receipt) | {"workspace": self.workspace} | overrides))

    def test_two_designs_have_real_independent_r12_preserved_order_arc_direction_and_units(self):
        for x, y, label, name in ((0, 0, "近区", "第一张 样例.dxf"),
                                  (621_000.25, -430_000.125, "远区", "第二张 英中.DXF")):
            with self.subTest(label=label):
                result, a, b, circle, other = self.region(x, y, label)
                before, files = self.state(), self.files()
                with patch("engraving.chinese_edit_dxf._publish", side_effect=AssertionError("preflight wrote")):
                    review = self.preview(result, name, [circle, b, a])
                self.assertTrue(review["confirmation_required"])
                self.assertFalse(review["writes_files"])
                self.assertEqual(self.state(), before)
                self.assertEqual(self.files(), files)
                self.assertEqual(review["entity_ids"], [a, b, circle])
                self.assertEqual(review["format_check"]["unit_basis"], "explicit")
                self.assertIsNone(review["format_check"]["embedded_units"])
                self.assertFalse(review["format_check"]["source_ids_in_file"])
                self.refuse("CONFIRMATION_REQUIRED", self.confirm, review, confirmed=False)
                self.refuse("DXF_PREVIEW_MISMATCH", self.confirm, review, filename="不同.dxf")
                self.refuse("DXF_PREVIEW_MISMATCH", self.confirm, review, result_hash="a"*64)
                outcome = self.confirm(review)
                self.assertEqual((outcome["status"], outcome["readback_status"], outcome["writes_files"]), ("written", "verified", True))
                raw = (self.workspace / name).read_bytes()
                self.assertEqual(sha256(raw).hexdigest(), outcome["file_sha256"])
                self.assertEqual((outcome["file_sha256"], outcome["bytes_written"]),
                                 (review["planned_file_sha256"], review["bytes_planned"]))
                # Independent literal parser (no storage/readback helpers or projected output).
                header = dxf_stream_info(StringIO(raw.decode("latin1"), newline=None))
                self.assertEqual((header.version, header.insert_units), ("AC1009", 0))
                self.assertNotIn(b"$INSUNITS", raw)
                doc = ezdxf.readfile(self.workspace / name)
                line, arc, disk = doc.modelspace()
                self.assertEqual([e.dxftype() for e in (line, arc, disk)], ["LINE", "ARC", "CIRCLE"])
                self.assertEqual([e.dxf.layer for e in (line, arc, disk)], [label+" 纹", label+" 弧", "0"])
                self.assertEqual(line.dxf.color, 4)
                self.assertEqual(doc.layers.get(label+" 弧").color, 3)
                self.assertEqual(tuple(line.dxf.start), (x+1.875, y-4.625, 0.0))
                self.assertEqual(tuple(line.dxf.end), (x+13.75, y+9.5, 0.0))
                self.assertAlmostEqual(arc.dxf.center.x, x+21.625, places=6)
                self.assertAlmostEqual(arc.dxf.center.y, y+10.75, places=6)
                self.assertGreater(arc.dxf.start_angle % 360, arc.dxf.end_angle % 360)
                self.assertAlmostEqual((arc.dxf.end_angle-arc.dxf.start_angle) % 360, 65., places=6)
                self.assertEqual(tuple(disk.dxf.center), (x-7, y+11, 0.0))
                self.assertEqual(disk.dxf.radius, 2.75)
                self.assertEqual(outcome["readback"]["entities"][1]["arc"]["xy_direction"], "ccw")
                self.assertEqual(outcome["readback"], review["format_check"])
                self.assertEqual(self.read(outcome), outcome | {"writes_files": False})
                self.assertEqual(self.state(), before)
                self.assertEqual(self.files(), files | {name: raw})
                self.assertFalse(any(p.name.startswith('.engraving-s30-') for p in self.workspace.iterdir()))
                self.refuse("DXF_PREVIEW_UNAVAILABLE", self.confirm, review)
                self.refuse("OUTPUT_EXISTS", self.preview, result, name, [a])

    def test_literal_output_and_explicit_scope_no_existing_link_path_or_unapproved_object(self):
        result, a, b, circle, other = self.region(-8, 2, "页面")
        for bad in ("../x.dxf", "folder/x.dxf", "folder\\x.dxf", "/outside/x.dxf", "C:x.dxf", "x.dxf:alternate",
                    "x.dxf.", "x .dxf", " .dxf", ".x.dxf", " x.dxf", "x.dxf ", "CON.abc.DXF", "LPT².dxf",
                    "COM0.dxf", "NUL.dxf", "x?.dxf", "x.ENG", "x.nc", "x\ndxf", "案"*90+".dxf"):
            self.refuse("INVALID_DXF_FILENAME", self.preview, result, bad, [a])
        for ids in ([], [a, a], [other], [a, other], [True]):
            self.refuse("INVALID_DXF_SCOPE", self.preview, result, "有效.dxf", ids)
        self.refuse("UNSUPPORTED_DXF_FORMAT", self.preview, result, "有效.dxf", [a], "eng")
        self.refuse("TASK_RESULT_MISMATCH", self.preview, result | {"result_hash": "f"*64}, "有效.dxf", [a])
        self.refuse("TASK_RESULT_UNAVAILABLE", self.preview, result | {"result_id": "0"*32}, "有效.dxf", [a])
        folder = self.workspace / "是目录.dxf"
        folder.mkdir()
        self.refuse("OUTPUT_EXISTS", self.preview, result, folder.name, [a])
        outside = self.parent / "outside.dxf"
        outside.write_bytes(b"owned outside")
        if os.name != "nt":
            (self.workspace / "断开的.dxf").symlink_to(self.parent / "missing.dxf")
            (self.workspace / "工作区外.dxf").symlink_to(outside)
            alias = self.parent / "alias"
            alias.symlink_to(self.workspace, target_is_directory=True)
            self.refuse("OUTPUT_EXISTS", self.preview, result, "断开的.dxf", [a])
            self.refuse("OUTPUT_EXISTS", self.preview, result, "工作区外.dxf", [a])
            self.refuse("INVALID_DXF_WORKSPACE", self.preview, result, "有效.dxf", [a], workspace=alias)
        self.assertEqual(outside.read_bytes(), b"owned outside")
        self.assertFalse((self.workspace / "有效.dxf").exists())
        self.assertFalse((self.parent / "missing.dxf").exists())

    def test_exact_atomic_collision_and_foreign_temp_replacement_are_never_removed(self):
        result, a, *_ = self.region(0, 0, "竞态")
        name = "竞争.dxf"
        review = self.preview(result, name, [a])
        original = storage._install_new_file
        def native_collision(source, destination, **kwargs):
            (self.workspace / name).write_bytes(b"another process created this")
            return original(source, destination, **kwargs)
        before = self.state()
        with patch("engraving.storage._install_new_file", side_effect=native_collision):
            with self.assertRaises(WorkbenchError) as err:
                self.confirm(review)
        self.assertEqual(err.exception.code, "OUTPUT_EXISTS")
        self.assertEqual((self.workspace / name).read_bytes(), b"another process created this")
        self.assertFalse(any(p.name.startswith('.engraving-s30-') for p in self.workspace.iterdir()))
        self.assertEqual(self.state(), before)
        self.refuse("DXF_PREVIEW_UNAVAILABLE", self.confirm, review)
        second = self.preview(result, "新名字.dxf", [a])
        core = self.c.read_chinese_edit_result
        swapped = []
        def during_guard(*args, **kwargs):
            response = core(*args, **kwargs)
            tmp = list(self.workspace.glob(".engraving-s30-*"))
            if tmp and not swapped:
                other = self.workspace / "foreign.tmp"
                other.write_bytes(b"not the writer's file")
                other.replace(tmp[0])
                swapped.append(tmp[0])
            return response
        with patch.object(self.c, "read_chinese_edit_result", side_effect=during_guard):
            with self.assertRaises(WorkbenchError) as err:
                self.confirm(second)
        self.assertEqual(err.exception.code, "DXF_EXPORT_IO")
        self.assertEqual(swapped[0].read_bytes(), b"not the writer's file")
        self.assertFalse((self.workspace / "新名字.dxf").exists())
        self.assertEqual(self.state(), before)

    def test_same_bytes_replacement_opaque_mutation_late_reparse_and_unverified_write(self):
        result, a, b, *_ = self.region(710_000.25, -382_000., "验证")
        c = self.c
        one = self.confirm(self.preview(result, "对象.dxf", [a, b]))
        found = self.workspace / one["filename"]
        raw = found.read_bytes()
        replacement = self.workspace / "同字节.txt"
        replacement.write_bytes(raw)
        replacement.replace(found)
        self.refuse("DXF_OUTPUT_CHANGED", self.read, one)
        two = self.confirm(self.preview(result, "修改.dxf", [b]))
        other = self.workspace / two["filename"]
        other.write_bytes(other.read_bytes()+b"opaque")
        self.refuse("DXF_OUTPUT_CHANGED", self.read, two)
        p = self.preview(result, "实际已写.dxf", [b])
        old = dxf._file_report
        def altered(raw, name, drawing):
            if (self.workspace / name).is_file():
                output = self.workspace / name
                substitute = self.workspace / "晚替换.bin"
                substitute.write_bytes(b"not a dxf")
                substitute.replace(output)
            return old(raw, name, drawing)
        before = self.state()
        with patch("engraving.chinese_edit_dxf._file_report", side_effect=altered):
            unverified = self.confirm(p)
        self.assertTrue(unverified["writes_files"])
        self.assertEqual((unverified["status"], unverified["readback_status"]), ("written", "unavailable"))
        self.assertEqual(unverified["readback_error"]["code"], "DXF_OUTPUT_CHANGED")
        self.assertIsNone(unverified["export_id"])
        self.assertEqual((self.workspace / p["filename"]).read_bytes(), b"not a dxf")
        self.assertEqual(self.state(), before)
        self.assertIsNotNone(c.read_chinese_edit_result(result["result_id"], result["result_hash"], **c.guard(),
                                                       expected_selection_epoch=result["selection_epoch"]))
        self.assertFalse(any(p.name.startswith('.engraving-s30-') for p in self.workspace.iterdir()))

    def test_revision_selection_aba_new_result_and_wrong_workspace_never_reuse_output_authority(self):
        c = self.c
        result, a, b, circle, other = self.region(0, 0, "上下文")
        path = self.parent / "另一个工作区"
        path.mkdir()
        old = self.preview(result, "固定.dxf", [a])
        self.refuse("DXF_PREVIEW_MISMATCH", self.confirm, old, workspace=path)
        c.select_entities([b])
        c.select_entities([other])
        self.refuse("STALE_SELECTION", self.confirm, old)
        self.refuse("DXF_PREVIEW_UNAVAILABLE", self.confirm, old, expected_selection_epoch=c.document.selection_epoch)
        fresh = self.task(moving(a, "0", "0"))
        latest = self.preview(fresh, "固定.dxf", [a])
        self.task(role(b, None))  # No-change task with same revision/selection but distinct genuine result ID.
        self.refuse("TASK_RESULT_UNAVAILABLE", self.confirm, latest)
        next_result = self.task(moving(a, "0", "0"))
        p = self.preview(next_result, "已交接.dxf", [a])
        archive = self.confirm(p)
        self.assertEqual(self.read(archive)["readback_status"], "verified")
        self.refuse("DXF_RESULT_MISMATCH", self.read, archive, filename="different.dxf")
        self.refuse("DXF_RESULT_MISMATCH", self.read, archive, file_sha256="a"*64)
        c.move_entities([other], [.25, 0], **c.guard())
        self.refuse("STALE_DOCUMENT", self.read, archive)
        self.refuse("DXF_RESULT_UNAVAILABLE", self.read, archive, expected_revision=c.document.revision)
        self.assertFalse(list(path.iterdir()))

    def test_known_geometric_scope_rejects_closed_polylines_and_wrong_R12_bytes_wholly(self):
        c = self.c
        line = c.create_line((1, 2), (3, 7), **c.guard())["entity_id"]
        pl = c.create_polyline([(6., 2.), (9., 3.), (11., 0.)], closed=True, **c.guard())["entity_id"]
        result = self.task(role(pl, "沿线")+"；"+role(line, "沿线"))
        self.refuse("UNSUPPORTED_DXF_GEOMETRY", self.preview, result, "拒绝整组.dxf", [line, pl])
        name = "试算校验.dxf"
        raw = storage._r12_bytes
        with patch("engraving.storage._r12_bytes", side_effect=lambda drawing: raw(drawing).replace(b"AC1009", b"AC1015", 1)):
            self.refuse("DXF_HANDOFF_VERIFY_FAILED", self.preview, result, name, [line])
        with patch("engraving.storage._r12_bytes", side_effect=lambda drawing: raw(drawing).replace(b"$ACADVER", b"$UNRELATED", 1)):
            self.refuse("DXF_HANDOFF_VERIFY_FAILED", self.preview, result, name, [line])
        with patch("engraving.storage._r12_bytes", side_effect=lambda drawing: raw(drawing).replace(b"AC1009", b"AC1009\r\n  9\r\n$INSUNITS\r\n 70\r\n    4", 1)):
            self.refuse("DXF_HANDOFF_VERIFY_FAILED", self.preview, result, name, [line])
        self.assertFalse((self.workspace / name).exists())

    def test_actual_registered_mcp_requires_independent_confirm_and_never_accepts_paths_or_overwrite(self):
        c = self.c
        result, a, b, _, _ = self.region(-14, -42, "工具")
        def request(ws, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws),
                                               json.dumps({"tool": name, "arguments": args}).encode())
        args = dict(result_id=result["result_id"], result_hash=result["result_hash"], filename="MCP 样例.dxf", **c.guard(),
                    expected_selection_epoch=result["selection_epoch"], format="dxf-r12", entity_ids=[b, a])
        before, files = self.state(), self.files()
        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.workspace)
                names = ["preview_chinese_edit_dxf", "confirm_chinese_edit_dxf", "read_chinese_edit_dxf"]
                tools = {tool.name: tool.input_schema for tool in await api.list_tools()}
                for name in names:
                    metadata = tools[name]
                    self.assertFalse(metadata["additionalProperties"])
                    self.assertFalse({"path", "workspace", "overwrite", "machine"} & metadata["properties"].keys())
                async def invoke(i, supplied):
                    return (await api.call_tool(names[i], supplied)).structured_content
                with self.assertRaises(ToolError):
                    await invoke(0, args | {"path": "another.dxf"})
                report = (await invoke(0, args))["result"]
                self.assertEqual(self.files(), files)
                self.assertEqual((await invoke(1, export_args(report, False)))["error"]["code"], "CONFIRMATION_REQUIRED")
                with self.assertRaises(ToolError):
                    await invoke(1, export_args(report) | {"overwrite": True})
                with self.assertRaises(ToolError):
                    await invoke(1, export_args(report, "true"))
                out = (await invoke(1, export_args(report)))["result"]
                raw = (self.workspace / args["filename"]).read_bytes()
                self.assertEqual(out["file_sha256"], sha256(raw).hexdigest())
                self.assertEqual((await invoke(2, read_args(out)))["result"], out | {"writes_files": False})
                self.assertEqual(len(self.files()), len(files)+1)
                self.assertEqual(self.state(), before)
        asyncio.run(run())

    def test_real_import_and_registered_mcp_preserve_native_mirrored_mixed_polyline(self):

        def request(workspace, name, args):
            return LocalCommandServer._execute(SimpleNamespace(commands=self.c, workspace=workspace),
                json.dumps({"tool": name, "arguments": args}).encode())

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                api = make_server(self.workspace)

                async def call(tool, args):
                    response = (await api.call_tool(tool, args)).structured_content
                    self.assertIn("result", response, response)
                    return response["result"]

                for x, y, orientation, stem in ((-8.25, 2.5, 1, "近位"), (630_453.125, -437_431.5, -1, "镜像远位")):
                    with self.subTest(orientation=orientation):
                        c = self.c = Commands()
                        source = self.workspace / f"{stem} 原设计.dxf"
                        vertices = authored_open_polyline(source, x, y, orientation)
                        await call("import_dxf", dict(path=source.name, source_unit="mm", **c.guard()))
                        line, stroke = (entity.id for entity in c.document.drawing.entities)
                        c.select_entities([line])
                        text = moving(stroke, ".375", "-.625")+"；"+role(line, "外框")
                        resolution = await call("resolve_chinese_edit_task", dict(task=text, **c.guard()))
                        plan = await call("preview_chinese_edit_task",
                            dict(task=text, resolution_hash=resolution["resolution_hash"], choices=[],
                                 expected_selection_epoch=resolution["selection_epoch"], **c.guard()))
                        result = await call("confirm_chinese_edit_task", confirmed(plan))
                        before, files = self.state(), self.files()
                        filename = f"{stem} 定稿.dxf"
                        draft = await call("preview_chinese_edit_dxf",
                            dict(result_id=result["result_id"], result_hash=result["result_hash"], filename=filename,
                                 expected_selection_epoch=result["selection_epoch"], format="dxf-r12",
                                 entity_ids=[stroke, line], **c.guard()))
                        self.assertEqual(self.files(), files)
                        self.assertEqual(draft["entity_ids"], [line, stroke])
                        outcome = await call("confirm_chinese_edit_dxf", export_args(draft))
                        native = ezdxf.readfile(self.workspace / filename)
                        self.assertEqual((native.dxfversion, native.header.get("$INSUNITS", 0)), ("AC1009", 0))
                        straight, poly = native.modelspace()
                        self.assertEqual((straight.dxftype(), poly.dxftype()), ("LINE", "POLYLINE"))
                        self.assertTrue(poly.is_2d_polyline)
                        self.assertFalse(poly.is_closed)
                        self.assertEqual(poly.dxf.flags, 0)
                        self.assertEqual((poly.dxf.layer, poly.dxf.color, native.layers.get(poly.dxf.layer).color),
                                         ("原笔画 层", 6, 3))
                        expected = [(vx+.375, vy-.625, bulge) for vx, vy, bulge in vertices]
                        self.assertEqual([(v.dxf.location.x, v.dxf.location.y, v.dxf.bulge) for v in poly.vertices], expected)
                        self.assertEqual([v.dxf.location.z for v in poly.vertices], [0.]*len(vertices))
                        row = outcome["readback"]["entities"][1]
                        self.assertEqual(row["entity_id"], stroke)
                        self.assertFalse(outcome["readback"]["source_ids_in_file"])
                        self.assertEqual(row["geometry"],
                            {"type": "POLYLINE", "closed": False, "vertices": [list(v) for v in expected]})
                        proof = row["polyline_segments"]
                        self.assertEqual([r["kind"] for r in proof], ["line", "arc", "arc", "line"])
                        for index, (segment, start, end) in enumerate(zip(proof, expected, expected[1:])):
                            self.assertEqual((segment["segment_index"], segment["start_mm"], segment["end_mm"], segment["bulge"]),
                                             (index, list(start[:2]), list(end[:2]), start[2]))
                            if start[2]:
                                self.assertEqual(segment["sweep_deg"], degrees(4 * atan(start[2])))
                                self.assertEqual(segment["xy_direction"], "ccw" if start[2] > 0 else "cw")
                        self.assertEqual(outcome["readback"], draft["format_check"])
                        seen = await call("read_chinese_edit_dxf", read_args(outcome))
                        self.assertEqual(seen, outcome | {"writes_files": False})
                        raw = (self.workspace / filename).read_bytes()
                        self.assertEqual(outcome["file_sha256"], sha256(raw).hexdigest())
                        self.assertEqual(self.state(), before)
                        self.assertEqual(self.files(), files | {filename: raw})

        asyncio.run(run())

    def test_polyline_tail_degeneracy_limits_or_changed_last_arc_reject_whole_before_write(self):
        c = self.c
        line = c.create_line((4, 2), (9, 8), **c.guard())["entity_id"]
        far = (635_419.25, -453_990.625)
        cases = (
            ([(1, 1), (3, 2, .25)], "末顶点"),
            ([(1, 1), (1, 1, -.5), (5, 2)], "相邻顶点重合"),
            ([(1, 1, .25), (5, 2, -.5), (1, 1)], "首尾"),
            ([(i, i % 2, 0) for i in range(65)], "64"),
            ([(far[0], far[1], 2**-35), (far[0]+1, far[1])], "当前坐标精度"),
            ([(0, 0, 1e-15), (1, 0)], "无法表示"),
        )
        for vertices, expected in cases:
            with self.subTest(reason=expected):
                if expected == "无法表示":
                    with self.assertRaises(WorkbenchError) as rejected:
                        c.create_polyline(vertices, False, **c.guard())
                    self.assertEqual(rejected.exception.code, "INVALID_ARGUMENT")
                    target = f"legacy_bulge_{len(c.document.drawing.entities)}"
                    c.document.edit(replace(
                        c.document.drawing,
                        entities=(*c.document.drawing.entities, Entity(target, make_polyline(vertices, False))),
                    ))
                else:
                    target = c.create_polyline(vertices, False, **c.guard())["entity_id"]
                result = self.task(role(target, "沿线")+"；"+role(line, "沿线"))
                with patch.object(storage, "_r12_bytes", side_effect=AssertionError("rejected scope must not serialize")):
                    message = self.refuse("UNSUPPORTED_DXF_GEOMETRY", self.preview, result, "拒绝混合整组.dxf", [line, target])
                self.assertIn(expected, message)
                self.assertIn(target, message)

        valid = c.create_polyline([(11, 2, .375), (18, 3, -.625), (28, 6)], False, **c.guard())["entity_id"]
        result = self.task(role(line, "外框")+"；"+role(valid, "沿线"))
        serialize = storage._r12_bytes

        def loses_last_arc(drawing):
            native = ezdxf.read(StringIO(serialize(drawing).decode("gbk"), newline=None))
            list(native.modelspace())[-1].vertices[-2].dxf.bulge = 0
            stream = StringIO(newline="\r\n")
            native.write(stream)
            return stream.getvalue().encode("gbk")

        with patch.object(storage, "_r12_bytes", side_effect=loses_last_arc):
            self.refuse("DXF_HANDOFF_VERIFY_FAILED", self.preview, result, "末 arc 失真.dxf", [line, valid])
        self.assertFalse(any(p.suffix == ".dxf" for p in self.workspace.iterdir()))

    def test_polyline_collision_and_same_bytes_replacement_at_final_readback_are_not_verified(self):
        c = self.c
        poly = c.create_polyline([(2, 3, -.75), (9, -2, .25), (16, 6)], False, **c.guard())["entity_id"]
        result = self.task(moving(poly, ".25", "-.375"))
        name = "已占用.dxf"
        preview = self.preview(result, name, [poly])
        target = self.workspace / name
        target.write_bytes(b"existing data")
        self.refuse("OUTPUT_EXISTS", self.confirm, preview)
        self.assertEqual(target.read_bytes(), b"existing data")
        self.assertFalse(list(self.workspace.glob(".engraving-s30-*")))

        name = "独立核读.dxf"
        preview = self.preview(result, name, [poly])
        original_file_report = dxf._file_report
        target = self.workspace / name
        changed = []

        def replace_during_final_read(raw, filename, drawing):
            report = original_file_report(raw, filename, drawing)
            if target.is_file() and not changed:
                same = self.workspace / "同字节新文件.bin"
                same.write_bytes(raw)
                same.replace(target)
                changed.append(True)
            return report

        before = self.state()
        with patch.object(dxf, "_file_report", side_effect=replace_during_final_read):
            outcome = self.confirm(preview)
        self.assertEqual(changed, [True])
        self.assertEqual((outcome["status"], outcome["readback_status"]), ("written", "unavailable"))
        self.assertEqual(outcome["readback_error"]["code"], "DXF_OUTPUT_CHANGED")
        self.assertIsNone(outcome["export_id"])
        self.assertEqual(sha256(target.read_bytes()).hexdigest(), preview["planned_file_sha256"])
        self.assertFalse(list(self.workspace.glob(".engraving-s30-*")))
        self.assertEqual(self.state(), before)

    def test_windows_handle_and_path_use_birthtime_across_interfaces_and_own_ctime_within(self):
        from types import SimpleNamespace
        attrs = dict(st_dev=3, st_ino=18, st_mode=stat.S_IFREG | 0o644, st_size=640, st_mtime_ns=123,
                     st_birthtime_ns=22, st_nlink=1, st_file_attributes=0)
        path = SimpleNamespace(**attrs, st_ctime_ns=22)
        handle = SimpleNamespace(**attrs, st_ctime_ns=44)
        with patch("engraving.chinese_edit_dxf._WINDOWS", True):
            self.assertEqual(dxf._state(path, across_interfaces=True), dxf._state(handle, across_interfaces=True))
            self.assertNotEqual(dxf._state(path), dxf._state(handle))
            changed = SimpleNamespace(**(attrs | {"st_ino": 19}), st_ctime_ns=44)
            self.assertNotEqual(dxf._state(path, across_interfaces=True), dxf._state(changed, across_interfaces=True))
            changed_link = SimpleNamespace(**(attrs | {"st_nlink": 2}), st_ctime_ns=44)
            self.assertFalse(dxf._plain(changed_link))
