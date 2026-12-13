"""Synthetic ENG envelopes; opaque bytes are not a decoder or real machining data."""

import asyncio
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.eng_reference import _read_envelope, inspect_eng_reference, parse_eng_envelope


def independent_envelope(table=110):
    """Construct unrelated, synthetic values and vary directory positions."""
    frame = table + 4 + 3 * 84
    first = frame + 64
    data = bytearray(first)
    data[:8] = b"JDP-ENG\0"
    struct.pack_into("<H2xII", data, 20, 0x0501, table, frame)
    struct.pack_into("<HH", data, table, 3, 0x0102)
    for i, name in enumerate(("球刀样例", "Synthetic flat", "Example spot")):
        at = table + 4 + i * 84
        encoded = name.encode("gbk")
        data[at:at + len(encoded)] = encoded
        if i == 1:  # Permitted non-name opaque bytes; not a packed tool definition.
            data[at + 38] = 0xDD
        struct.pack_into("<iffff", data, at + 64, -12 + i, 7.25 + i, 0.5, 0.75, 12.0)
    struct.pack_into("<HHI", data, frame, 9, 12, first)
    offsets = []
    for i, (tool, mode, pad, payload) in enumerate((
        (2, 8, b"", b"\xfe\xb0\x05\x00" * 5),
        (0, 2, b"\x31\xa8", b"\x01\xc2\x20" * 4),
        (2, 8, b"\x80", b"\xff\x02" * 4),
    )):
        offsets.append(len(data))
        block = bytearray(70)
        struct.pack_into("<HHif", block, 0, 1, tool, -41 - i, -0.125)
        struct.pack_into("<3f", block, 20, -35.5 if i else 17.0, 20.25, -5.75)
        struct.pack_into("<2H", block, 54, 6 + i, len(payload))
        struct.pack_into("<3H", block, 64, mode, 0x3740, len(pad))
        data.extend(block + pad + payload)
    return bytes(data), offsets, table, frame


class S15EngReferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "synthetic.ENG"
        self.data, self.offsets, self.table, self.frame = independent_envelope()
        self.source.write_bytes(self.data)

    def test_relocatable_table_multiple_tools_and_ordered_blocks_only(self):
        for directory_at in (110, 377, 32):
            with self.subTest(directory_at=directory_at):
                blob, offsets, table, frame = independent_envelope(directory_at)
                env = parse_eng_envelope(blob)
                self.assertEqual(env.tool_header_offset, table)
                self.assertEqual(env.frame_offset, frame)
                self.assertEqual(env.frame_flags_raw, (9, 12))
                self.assertEqual([t.name for t in env.tools], ["球刀样例", "Synthetic flat", "Example spot"])
                self.assertEqual([t.diameter_mm for t in env.tools], [7.25, 8.25, 9.25])
                self.assertEqual([b.offset for b in env.blocks], offsets)
                self.assertEqual([b.tool_index for b in env.blocks], [2, 0, 2])
                self.assertEqual([b.coding_mode for b in env.blocks], [8, 2, 8])
                self.assertEqual([b.data_offset - b.offset for b in env.blocks], [70, 72, 71])
                self.assertEqual([b.end_offset for b in env.blocks], offsets[1:] + [len(blob)])
                page = env.report(offset=1, limit=1)
                self.assertEqual(page["blocks"][0]["xy_header_raw"], [-35.5, 20.25])
                self.assertEqual(page["blocks"][0]["float_plus28_raw"], -5.75)
                self.assertEqual(page["next_offset"], 2)
                self.assertEqual(env.report(offset=2, limit=1)["next_offset"], None)
                self.assertEqual(env.report(offset=99)["blocks"], [])
                self.assertEqual(page["scope"], "reference_read_only_envelope")
                self.assertFalse(page["motion_decoded"])
                self.assertIn("arc_plane_center_signed_sweep", page["missing_fields"])
                self.assertNotIn("points", page)
                self.assertNotIn("events", page)
                self.assertNotIn("payload", page["blocks"][0])

    def test_parser_seeks_past_opaque_payload_without_reading_it(self):
        spans = [(b.data_offset, b.end_offset) for b in parse_eng_envelope(self.data).blocks]
        test = self

        class Boundaries(BytesIO):
            def read(self, size=-1):
                at = self.tell()
                test.assertGreaterEqual(size, 0)
                test.assertTrue(all(at + size <= lo or hi <= at for lo, hi in spans))
                return super().read(size)

        with Boundaries(self.data) as stream:
            self.assertEqual(len(_read_envelope(stream, len(self.data)).blocks), 3)

    def test_every_truncation_except_exact_complete_prefix_fails(self):
        # An exact prefix ending on a complete block is indistinguishable without a proven total count.
        for end in range(len(self.data)):
            if end in self.offsets[1:]:
                self.assertEqual(parse_eng_envelope(self.data[:end]).blocks[-1].end_offset, end)
                continue
            with self.subTest(end=end), self.assertRaises(WorkbenchError):
                parse_eng_envelope(self.data[:end])
        with self.assertRaises(WorkbenchError):
            parse_eng_envelope(self.data + b"\x00")

    def test_bad_directory_indices_lengths_unknown_envelopes_and_floats(self):
        block = self.offsets[0]
        mutations = (
            (0, "<B", 0, "UNSUPPORTED_ENG_ENCODING", 0),
            (20, "<H", 0x0600, "UNSUPPORTED_ENG_ENCODING", 20),
            (24, "<I", 1, "INVALID_ENG", 24),
            (28, "<I", len(self.data) + 1, "INVALID_ENG", 24),
            (self.table + 2, "<H", 0x9999, "UNSUPPORTED_ENG_ENCODING", self.table + 2),
            (self.table, "<H", 2, "INVALID_ENG", self.table),
            (self.table + 4, "<H", 0xFF81, "UNSUPPORTED_ENG_ENCODING", self.table + 4),
            (self.table + 4 + 68, "<f", float("nan"), "INVALID_ENG", self.table + 4 + 68),
            (self.frame + 4, "<I", block + 1, "UNSUPPORTED_ENG_ENCODING", self.frame + 4),
            (block, "<H", 0x1234, "UNSUPPORTED_ENG_ENCODING", block),
            (block + 2, "<H", 3, "INVALID_ENG", block + 2),
            (block + 20, "<f", float("inf"), "INVALID_ENG", block + 20),
            (block + 54, "<H", 0, "INVALID_ENG", block + 54),
            (block + 56, "<H", 65535, "INVALID_ENG", block + 56),
            (block + 64, "<H", 65535, "UNSUPPORTED_ENG_ENCODING", block + 64),
            (block + 68, "<H", 3, "UNSUPPORTED_ENG_ENCODING", block + 68),
        )
        for at, kind, value, code, locator in mutations:
            with self.subTest(field=at):
                bad = bytearray(self.data)
                struct.pack_into(kind, bad, at, value)
                with self.assertRaises(WorkbenchError) as failure:
                    parse_eng_envelope(bytes(bad))
                self.assertEqual(failure.exception.code, code)
                self.assertIn(f"0x{locator:X}：", str(failure.exception))

    def test_limits_apply_to_whole_file_even_if_first_page_requested(self):
        for param, max_value in (("_MAX_BYTES", len(self.data) - 1), ("ENG_MAX_BLOCKS", 2),
                                 ("_MAX_ENCODED_COMMANDS", 12)):
            with (self.subTest(param=param), patch(f"engraving.eng_reference.{param}", max_value),
                  self.assertRaises(WorkbenchError) as failure):
                inspect_eng_reference(self.source, limit=1)
            self.assertEqual(failure.exception.code, "ENG_LIMIT")
        for options in (dict(offset=True), dict(limit=129), dict(limit=0), dict(require_motion=1)):
            with self.subTest(options=options), self.assertRaises(WorkbenchError) as failure:
                inspect_eng_reference(self.source, **options)
            self.assertEqual(failure.exception.code, "INVALID_ARGUMENT")

    def test_strict_read_and_cli_do_not_export_or_treat_payload_bytes_as_events(self):
        args = [sys.executable, "-B", "-m", "engraving.eng_reference", str(self.source), "--limit", "1"]
        cli = subprocess.run(args, capture_output=True, text=True, check=True, env=os.environ.copy())
        js = json.loads(cli.stdout)
        self.assertEqual(js["next_offset"], 1)
        self.assertEqual(js["first_undecoded_offset"], self.offsets[0] + 70)
        err = subprocess.run(args + ["--require-motion"], capture_output=True, text=True, check=False)
        self.assertEqual(err.returncode, 2)
        self.assertEqual(err.stdout, "")
        self.assertEqual(json.loads(err.stderr)["error"]["code"], "UNSUPPORTED_ENG_ENCODING")
        self.assertEqual(self.source.read_bytes(), self.data)
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_workbench_guards_scope_and_keeps_design_and_cam_untouched(self):
        c = Commands()
        line = c.create_line((2, 9), (7, -2), **c.guard())["entity_id"]
        snapshot = deepcopy((c.get_document(), c.document.drawing))
        saved = c.call_local("inspect_eng_reference", {"path": self.source.name}, self.root)
        self.assertEqual(saved["block_count"], 3)
        self.assertNotIn("drawing", saved)
        for path, code in (("../unknown.ENG", "PATH_OUTSIDE_WORKSPACE"),
                           ("missing.ENG", "ENG_READ_FAILED")):
            with self.assertRaises(WorkbenchError) as error:
                c.call_local("inspect_eng_reference", {"path": path}, self.root)
            self.assertEqual(error.exception.code, code)
        with self.assertRaises(WorkbenchError) as error:
            c.call_local("inspect_eng_reference", {"path": self.source.name, "require_motion": True}, self.root)
        self.assertEqual(error.exception.code, "UNSUPPORTED_ENG_ENCODING")
        self.assertEqual((c.get_document(), c.document.drawing), snapshot)
        self.assertEqual(c.document.drawing.entities[0].id, line)
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_real_menu_and_strict_mcp_use_the_same_read_only_entry(self):
        from PySide6.QtWidgets import QApplication, QDialog, QPlainTextEdit
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server
        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        try:
            c = w.commands
            c.create_line((0, 0), (3, 9), **c.guard())
            snapshot = deepcopy(c.get_document())
            with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(self.source), "")):
                next(a for a in w.actions() if a.text() == "检查 ENG 参考结构…").trigger()
            dlg = w.findChild(QDialog, "engReferenceDialog")
            self.assertIsNotNone(dlg)
            evidence = dlg.findChild(QPlainTextEdit, "engReferenceReport")
            self.assertTrue(evidence.isReadOnly())
            self.assertIn("未解码有序刀路、圆弧或事件", evidence.toPlainText())
            self.assertIn("球刀样例", evidence.toPlainText())
            self.assertIn("数据块 3", evidence.toPlainText())

            def request(ws, name, params):
                try:
                    return {"ok": True, "result": c.call_local(name, params, ws)}
                except WorkbenchError as error:
                    return {"ok": False, "error": {"code": error.code, "message": str(error)}}

            async def run():
                with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                    server = make_server(self.root)
                    result = await server.call_tool("inspect_eng_reference",
                                                    {"path": self.source.name, "offset": 2, "limit": 1})
                    self.assertEqual(result.structured_content["result"]["blocks"][0]["tool_index"], 2)

            asyncio.run(run())
            self.assertEqual(snapshot, c.get_document())
            self.assertEqual(list(self.root.iterdir()), [self.source])
        finally:
            w.hide()
            w.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
