"""From-scratch synthetic mixed JDP frames. Never reads private fixtures."""

import asyncio
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from mcp.server.mcpserver.exceptions import ToolError
from PySide6.QtWidgets import QApplication, QFileDialog, QPlainTextEdit

from engraving.commands import Commands
from engraving.desktop import WorkbenchWindow
from engraving.document import WorkbenchError
from engraving.geometry import BezierPath, Circle
from engraving.jdp import read_jdp
from engraving.jdp_sections import (
    inspect_jdp_reference_path, inspect_jdp_relief_grid, inspect_jdp_sections, read_jdp_design_only,
)
from engraving.mcp_bridge import make_server
from test_s06_open_bezier import payload as cubic_payload


def edge(seed):
    return (1, pack("<IIHHffHffH", 0, 1, 1, 2, seed, 4, 0, seed + 5, 7, 0))


GRID = ((-3, 1.25, 2.5), (7, 12.75, -0.5))
COLOR = bytes((35 + i * 7) % 256 for i in range(18))
COORDINATES = ((2, -6, 5), (3, -9, -1), (3, -9, -1), (8, 12, 3))


def relief_payload():
    return (bytes(20) + pack("<ffIIffI", 0.75, 1.5, 3, 2, -11, 9, 6)
            + pack("<6f", *GRID[0], *GRID[1]) + pack("<I", 0x987) + COLOR)


def point_record(points):
    return pack("<HH", 2, len(points)) + b"".join(pack("<3f", *point) for point in points)


def path_payload(start, *, unknown=False):
    body = bytearray(171)
    subgroup, chain = 55, 115  # Relative to the end of the common object header.
    body[20:29] = b"Reference"
    pack_into("<I", body, subgroup - 4, 1)
    pack_into("<I", body, chain - 4, 1)
    pack_into("<4f", body, chain + 36, 2, 7, -5, 10)
    pack_into("<I", body, chain + 52, 4)
    body.extend(point_record(COORDINATES) + pack("<H8f", 11, *range(8))
                + pack("<Hif", 12, -7, 7.25)
                + (pack("<H", 912) if unknown else point_record(((8, 12, 3), (2, 5, -9)))))
    end = start + 36 + len(body)
    pack_into("<II", body, subgroup, 18, end)
    pack_into("<II", body, chain, 5, end)
    return body


def framed(project_layers, *, auxiliary=True):
    file = bytearray(0x118)
    file[:8] = b"JDPAINT\0"
    pack_into("<I", file, 0x14, 0x5021)
    file.extend(pack("<III", 0, 0x120, len(project_layers)))
    starts = {}

    def write(label, kind, body):
        start = len(file)
        starts[label] = start
        file.extend(pack("<9I", kind, 0, 0, 4, 0, 1, 1, 0, len(body) if kind == 17 else 0))
        if kind == 17:
            for child in body:
                write(*child)
        elif kind == 19:
            file.extend(path_payload(start, unknown=body == "unknown"))
        else:
            file.extend(body)
        pack_into("<I", file, start + 4, len(file))

    for i, (name, records) in enumerate(project_layers):
        file.extend(pack("<H6IHI32sI", 0, 0, 4, 0, 1, 1, 0, i, 0, name.encode(), len(records)))
        for entry in records:
            write(*entry)
    layer_end = len(file)
    if auxiliary:
        job = layer_end + 2
        file.extend(b"xx" + pack("<II", 104, job + 12) + b"abcd" + b"xx")
        pack_into("<I", file, 0x30, job)
    tail = len(file)
    file.extend(pack("<6I", 2, 0, 1, 19, 1, 256))
    pack_into("<II", file, 0x24, 0x118, layer_end)
    pack_into("<II", file, 0xE4, tail, 0x120)
    return file, starts


def sample(*, unknown_path=False, bad_design=False):
    last = (98, b"unknown") if bad_design else edge(8)
    return framed([
        ("NotAPathName", [("path", 19, "unknown" if unknown_path else None)]),
        ("StockArt", [("root", 17, [("first", *edge(10)), ("nested", 17, [
            ("second", *edge(-6)), ("third", *edge(23)),
        ]), ("fourth", *edge(-20))]),
            ("last", *last)]),
        ("MeshOnly", [("grid", 256, relief_payload())]),
    ])


class S07JdpSectionsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.root / "synthetic.jdp"

    def save_input(self, **kwargs):
        data, starts = sample(**kwargs)
        self.source.write_bytes(data)
        return data, starts

    def test_design_blockers_report_nested_paths_without_partial_import(self):
        bad = pack("<II", 1, 1) + cubic_payload()
        raw, starts = framed([("Design", [
            ("g", 17, [("curve", 1, bad), ("valid", *edge(4))]),
            ("other", 1, bad),
        ])])
        self.source.write_bytes(raw)
        report = inspect_jdp_sections(self.source)
        self.assertEqual(report["design_blocker_count"], 2)
        page = inspect_jdp_sections(self.source, offset=0, limit=1)
        self.assertEqual(page["next_offset"], 1)
        last = inspect_jdp_sections(self.source, offset=1, limit=1)
        self.assertIsNone(last["next_offset"])
        self.assertEqual(page["design_blockers"] + last["design_blockers"], report["design_blockers"])
        with self.assertRaises(WorkbenchError):
            inspect_jdp_sections(self.source, offset=-1)
        issues = report["design_blockers"]
        self.assertEqual([r["index_path"] for r in issues], [[0, 0], [1]])
        self.assertEqual([r["object_offset"] for r in issues], [starts["curve"], starts["other"]])
        self.assertTrue(all(r["segment_type"] == 3 for r in issues))
        with self.assertRaises(WorkbenchError):
            read_jdp_design_only(self.source)
        self.assertEqual(self.source.read_bytes(), raw)

    def test_design_only_recursive_group_order_source_and_native_roundtrip(self):
        raw, _ = self.save_input()
        index = inspect_jdp_sections(self.source)
        self.assertEqual((index["planar_count"], index["group_count"], index["reference_path_count"],
                          index["relief_count"]), (5, 2, 1, 1))
        self.assertTrue(index["auxiliary_job_present"])
        self.assertEqual([v["name"] for v in index["layers"]], ["NotAPathName", "StockArt", "MeshOnly"])
        with self.assertRaises(WorkbenchError):
            read_jdp(self.source)
        c = Commands()
        result = c.call_local("import_jdp_design_only", {"path": self.source.name, **c.guard()}, self.root)
        imported = result["jdp_import"]
        self.assertEqual((imported["scope"], imported["imported_planar_count"], imported["omitted_relief_count"],
                          imported["omitted_recorded_path_count"]), ("design_only", 5, 1, 1))
        doc = c.document.drawing
        ids = [e.id for e in doc.entities]
        self.assertEqual([e.geometry.vertices[0].x for e in doc.entities], [10, -6, 23, -20, 8])
        self.assertEqual([x.name for x in doc.layers], ["StockArt", "0"])
        parent, child = doc.groups
        self.assertIsNone(parent.parent_id)
        self.assertEqual(child.parent_id, parent.id)
        self.assertEqual(parent.entity_ids, (ids[0], ids[3]))
        self.assertEqual(child.entity_ids, tuple(ids[1:3]))
        self.assertEqual(doc.sources[0].entity_ids, tuple(ids))
        self.assertEqual(doc.cam_operations, ())
        out = self.root / "design.cad.json"
        c.save_project_as(out, **c.guard())
        c.open_project(out, **c.guard())
        self.assertEqual(c.document.drawing, doc)
        self.assertEqual(self.source.read_bytes(), raw)

    def test_group_retains_exact_open_cubic_and_independent_circle(self):
        raw, _ = framed([("Artwork", [("root", 17, [
            ("curve", 1, pack("<II", 0, 1) + cubic_payload()),
            ("hole", 3, pack("<5f", 30, -4, 4.75, 0, 6.283185307)),
        ])])], auxiliary=False)
        self.source.write_bytes(raw)
        doc, _ = read_jdp_design_only(self.source)
        design, hole = doc.entities
        self.assertIsInstance(design.geometry, BezierPath)
        self.assertEqual(hole.geometry, Circle((30, -4), 4.75))
        self.assertEqual(doc.groups[0].entity_ids, (design.id, hole.id))
        self.assertEqual(doc.cam_operations, ())

    def test_relief_paging_keeps_axis_origin_pitch_color_and_source_unchanged(self):
        original, _ = self.save_input()
        first = inspect_jdp_relief_grid(self.source, 0, offset=2, limit=3)
        self.assertEqual((first["nx"], first["ny"], first["sample_count"], first["origin_xy_mm"],
                          first["pitch_xy_mm"]), (3, 2, 6, [-11, 9], [0.75, 1.5]))
        self.assertEqual(first["scope"], "read_only_relief_grid")
        self.assertEqual(first["color_marker_raw"], 0x987)
        self.assertEqual([(s["row"], s["column"], s["z_mm"]) for s in first["samples"]],
                         [(0, 2, 2.5), (1, 0, 7), (1, 1, 12.75)])
        self.assertEqual([s["color_bytes"] for s in first["samples"]],
                         [list(COLOR[i:i+3]) for i in (6, 9, 12)])
        last = inspect_jdp_relief_grid(self.source, 0, offset=first["next_offset"])
        self.assertEqual(last["samples"][0]["z_mm"], -0.5)
        self.assertIsNone(last["next_offset"])
        self.assertEqual(self.source.read_bytes(), original)

    def test_recorded_paths_distinct_ordered_coordinates_and_raw_records(self):
        original, _ = self.save_input()
        inspect = lambda **kwargs: inspect_jdp_reference_path(self.source, 0, **kwargs)
        inv = inspect()
        self.assertEqual((inv["scope"], inv["name"], inv["record_count"], inv["point_count_in_file"]),
                         ("read_only_recorded_path", "Reference", 4, 6))
        self.assertEqual(inv["counts_by_type"], {"2": 2, "11": 1, "12": 1})
        self.assertIsNone(inv["record"])
        first = inspect(record_index=0, offset=1, limit=2)["record"]
        self.assertEqual(first["points_mm_in_file_order"], [list(p) for p in COORDINATES[1:3]])
        self.assertEqual(first["next_offset"], 3)
        self.assertEqual(inspect(record_index=1)["record"]["fields_raw"], list(range(8)))
        self.assertEqual(inspect(record_index=2)["record"]["fields_raw"], [-7, 7.25])
        self.assertEqual(inspect(record_index=3)["record"]["points_mm_in_file_order"][0], [8, 12, 3])
        self.assertEqual(self.source.read_bytes(), original)

    def test_unknown_path_payload_never_creates_or_prevents_a_separate_design(self):
        original, _ = self.save_input(unknown_path=True)
        self.assertEqual(inspect_jdp_sections(self.source)["reference_path_count"], 1)
        with self.assertRaisesRegex(WorkbenchError, "已有路径子记录 912") as stop:
            inspect_jdp_reference_path(self.source, 0, record_index=0, limit=1)
        self.assertEqual(stop.exception.code, "UNSUPPORTED_JDP_RECORD")
        independent, result = read_jdp_design_only(self.source)
        self.assertEqual(len(independent.entities), 5)
        self.assertEqual(result["omitted_recorded_path_count"], 1)
        self.assertEqual(independent.cam_operations, ())
        self.assertEqual(self.source.read_bytes(), original)

    def test_failed_design_keeps_existing_doc_selection_and_native_file(self):
        original, p = self.save_input(bad_design=True)
        c = Commands()
        key = c.create_line([0, 0], [2, 8], **c.guard())["entity_id"]
        c.select_entities([key])
        native = self.root / "previous.cad.json"
        c.save_project_as(native, **c.guard())
        before, saved = c.get_document(), native.read_bytes()
        with self.assertRaisesRegex(WorkbenchError, f"0x{p['last']:X}"):
            c.import_jdp_design_only(self.source, **c.guard())
        self.assertEqual(c.get_document(), before)
        self.assertEqual(c.document.selection, (key,))
        self.assertEqual(native.read_bytes(), saved)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(set(self.root.iterdir()), {self.source, native})

    def test_invalid_parent_dimensions_and_late_nan_are_localized(self):
        original, p = self.save_input()
        for offset, value, method, where in (
            (p["nested"] + 4, p["fourth"] + 1, inspect_jdp_sections, p["fourth"]),
            (p["grid"] + 64, 31, inspect_jdp_sections, p["grid"] + 64),
            (p["path"] + 95, p["path"] + 200, inspect_jdp_sections, p["path"] + 91),
            (p["grid"] + 104, 0x7FC00000, lambda f: inspect_jdp_relief_grid(f, 0, limit=1), p["grid"] + 104),
        ):
            data = bytearray(original)
            pack_into("<I", data, offset, value)
            self.source.write_bytes(data)
            with self.subTest(offset=offset), self.assertRaisesRegex(WorkbenchError, f"0x{where:X}") as failure:
                method(self.source)
            self.assertEqual(failure.exception.code, "INVALID_FILE")
            self.assertEqual(self.source.read_bytes(), data)

    def test_bounded_recursion_and_wrong_workspace_never_report_partial_success(self):
        child = ("leaf", *edge(0))
        for i in range(34):
            child = (f"nest{i}", 17, [child])
        raw, _ = framed([("Many", [child])])
        self.source.write_bytes(raw)
        with self.assertRaisesRegex(WorkbenchError, "嵌套超出"):
            read_jdp_design_only(self.source)
        c = Commands()
        with self.assertRaises(WorkbenchError) as error:
            c.call_local("inspect_jdp_reference_path", {"path": "../outside.jdp", "index": 0}, self.root)
        self.assertEqual(error.exception.code, "PATH_OUTSIDE_WORKSPACE")

    def test_mcp_pages_and_desktop_share_readonly_and_explicit_import(self):
        self.save_input()
        app = QApplication.instance() or QApplication([])
        window = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(window.deleteLater)
        c = window.commands
        before = c.get_document()

        async def via_mcp():
            server = make_server(self.root)
            def dispatch(workspace, name, params):
                return {"ok": True, "result": c.call_local(name, params, workspace)}
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                fields = {"path": self.source.name, "index": 0, "limit": 2}
                reply = await server.call_tool("inspect_jdp_relief_grid", fields)
                self.assertEqual(reply.structured_content["result"]["next_offset"], 2)
                for bad in ({"index": True}, {"limit": "2"}, {"offset": -1}, {"limit": 513},
                            {"output_path": "bad"}):
                    with self.subTest(bad=bad), self.assertRaises(ToolError):
                        await server.call_tool("inspect_jdp_relief_grid", fields | bad)

        asyncio.run(via_mcp())
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.source), "JDP")):
            titles = ("检查 JDP 图层与参考区段…", "JDP 5.21：仅导入二维设计…")
            inspect, import_action = [next(a for a in window.actions() if a.text() == title) for title in titles]
            inspect.trigger()
            report = window.findChild(QPlainTextEdit, "jdpSectionsReport")
            self.assertTrue(report.isReadOnly())
            self.assertIn("浮雕 1 · 已有路径 1", report.toPlainText())
            self.assertEqual(c.get_document(), before)
            report.window().reject()
            import_action.trigger()
        self.assertEqual(len(c.document.drawing.entities), 5)
        self.assertIn("未导入 1 个浮雕、1 条已有路径", window.status.text())
