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
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.eng_reference import ENG_PAGE, _read_envelope, inspect_eng_reference, parse_eng_envelope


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


def paged_envelope(block_count=ENG_PAGE + 1, last_command_count=11):
    data, offsets, table, _ = independent_envelope()
    last_block = data[offsets[-1]:]
    result = bytearray(data + last_block * (block_count - len(offsets)))
    struct.pack_into("<H", result, len(result) - len(last_block) + 54, last_command_count)
    # Adjacent binary32 values that :g used to render identically.
    struct.pack_into("<f", result, table + 4 + 68, 4.250000953674316)
    struct.pack_into("<f", result, table + 4 + 84 + 68, 4.250001430511475)
    return bytes(result)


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
            (28, "<I", len(self.data) + 1, "INVALID_ENG", 28),
            (self.table + 2, "<H", 0x9999, "UNSUPPORTED_ENG_ENCODING", self.table + 2),
            (self.table, "<H", 2, "INVALID_ENG", self.table),
            (self.table + 4, "<H", 0xFF81, "UNSUPPORTED_ENG_ENCODING", self.table + 4),
            (self.table + 4 + 68, "<f", float("nan"), "INVALID_ENG", self.table + 4 + 68),
            (self.frame + 4, "<I", block + 1, "UNSUPPORTED_ENG_ENCODING", self.frame + 4),
            (block, "<H", 0x1234, "UNSUPPORTED_ENG_ENCODING", block),
            (block + 2, "<H", 3, "INVALID_ENG", block + 2),
            (block + 20, "<f", float("inf"), "INVALID_ENG", block + 20),
            (block + 54, "<H", 0, "INVALID_ENG", block + 54),
            (block + 56, "<H", 0, "INVALID_ENG", block + 56),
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

    def test_snapshot_identifier_covers_structure_and_eof_but_not_opaque_payload(self):
        original = parse_eng_envelope(self.data)
        self.assertEqual(original.report()["snapshot_id"], original.snapshot_id)
        self.assertEqual(parse_eng_envelope(self.data).snapshot_id, original.snapshot_id)
        self.assertNotEqual(parse_eng_envelope(self.data[:self.offsets[-1]]).snapshot_id, original.snapshot_id)
        variants = ((0x08, 0xA5),                          # opaque part of directory header
                    (self.table + 4 + 38, 0xA5),          # tool record
                    (self.frame + 0x20, 0xA5),            # work frame
                    (self.offsets[-1] + 0x29, 0xA5))      # last directory block header
        for at, value in variants:
            with self.subTest(header_field=at):
                data = bytearray(self.data)
                data[at] = value
                self.assertNotEqual(parse_eng_envelope(bytes(data)).snapshot_id, original.snapshot_id)
        payload = bytearray(self.data)
        payload[original.blocks[-1].data_offset] ^= 0xFF
        self.assertEqual(parse_eng_envelope(bytes(payload)).snapshot_id, original.snapshot_id)

    def test_cli_pagination_rejects_same_size_replacement_without_silent_retry(self):
        first_blob = paged_envelope()
        second_blob = paged_envelope(last_command_count=23)
        self.assertEqual(len(first_blob), len(second_blob))
        self.source.write_bytes(first_blob)
        args = [sys.executable, "-B", "-m", "engraving.eng_reference", str(self.source)]

        def cli(*options):
            result = subprocess.run(args + list(options), capture_output=True, text=True, check=False)
            if result.returncode:
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                return json.loads(result.stderr)["error"]["code"]
            self.assertEqual(result.stderr, "")
            return json.loads(result.stdout)

        first = cli()
        following = ("--offset", str(first["next_offset"]))
        binding = ("--snapshot-id", first["snapshot_id"])
        self.assertEqual(first["next_offset"], ENG_PAGE)
        self.assertEqual(cli(*following), "ENG_SNAPSHOT_REQUIRED")
        self.assertEqual(cli(*following, "--snapshot-id", "not a snapshot"), "INVALID_ARGUMENT")
        second = cli(*following, *binding)
        self.assertEqual(second["snapshot_id"], first["snapshot_id"])
        self.assertEqual(second["blocks"][0]["encoded_command_count"], 11)
        self.assertIsNone(second["next_offset"])
        self.assertEqual(cli("--offset", "0", *binding), first)

        saved = self.source.stat()
        alternate = self.root / "replacement.ENG"
        alternate.write_bytes(second_blob)
        os.utime(alternate, ns=(saved.st_atime_ns, saved.st_mtime_ns))
        alternate.replace(self.source)
        self.assertEqual(cli(*following, *binding), "ENG_CHANGED")
        self.assertEqual(cli("--offset", "0", *binding), "ENG_CHANGED")

        fresh = cli()
        self.assertEqual(fresh["block_count"], first["block_count"])
        self.assertEqual(fresh["tools"], first["tools"])
        self.assertEqual(fresh["blocks"], first["blocks"])
        self.assertNotEqual(fresh["snapshot_id"], first["snapshot_id"])
        self.assertEqual(cli(*following, "--snapshot-id", fresh["snapshot_id"])
                         ["blocks"][0]["encoded_command_count"], 23)
        self.assertEqual(self.source.read_bytes(), second_blob)

    def test_detects_file_stat_change_before_returning_first_page(self):
        stable_fstat = os.fstat
        calls = 0

        def changing_fstat(fd):
            nonlocal calls
            stat = stable_fstat(fd)
            calls += 1
            return SimpleNamespace(st_dev=stat.st_dev, st_ino=stat.st_ino, st_mode=stat.st_mode,
                                   st_size=stat.st_size, st_ctime_ns=stat.st_ctime_ns,
                                   st_mtime_ns=stat.st_mtime_ns + calls)

        with patch("engraving.eng_reference.os.fstat", side_effect=changing_fstat):
            with self.assertRaises(WorkbenchError) as failure:
                inspect_eng_reference(self.source)
        self.assertEqual(failure.exception.code, "ENG_CHANGED")
        self.assertEqual(calls, 2)
        self.assertEqual(self.source.read_bytes(), self.data)

    def test_continuation_refuses_invalid_or_missing_source_without_first_page_fallback(self):
        initial = inspect_eng_reference(self.source, limit=1)
        snapshot = initial["snapshot_id"]
        for replacement, first_code in ((b"not-an-eng-file", "INVALID_ENG"), (None, "ENG_READ_FAILED")):
            with self.subTest(first_page_error=first_code):
                if replacement is None:
                    self.source.unlink()
                else:
                    self.source.write_bytes(replacement)
                with self.assertRaises(WorkbenchError) as failure:
                    inspect_eng_reference(self.source, offset=1, snapshot_id=snapshot)
                self.assertEqual(failure.exception.code, "ENG_CHANGED")
                with self.assertRaises(WorkbenchError) as failure:
                    inspect_eng_reference(self.source)
                self.assertEqual(failure.exception.code, first_code)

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

    def test_real_menu_single_page_is_read_only(self):
        from PySide6.QtWidgets import QApplication, QDialog, QPlainTextEdit
        from engraving.desktop import WorkbenchWindow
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

            self.assertIn("第 1/1 页", evidence.toPlainText())
            self.assertEqual(snapshot, c.get_document())
            self.assertEqual(list(self.root.iterdir()), [self.source])
        finally:
            w.hide()
            w.deleteLater()
            app.processEvents()

    def test_desktop_pages_keep_the_opened_snapshot_and_pending_preview(self):
        from PySide6.QtWidgets import QApplication, QDialog, QPlainTextEdit, QPushButton
        from engraving.desktop import WorkbenchWindow
        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        w.show()
        app.processEvents()
        w.commands.create_circle((0, 0), 2, **w.commands.guard())
        next(a for a in w.actions() if a.text() == "数值编辑对象…").trigger()
        form = w._operation_form
        form.findChild(QPushButton, "commandPreview").click()
        preview = tuple(w.canvas._preview)
        self.assertTrue(preview)
        project = deepcopy(w.commands.get_document())
        self.source.write_bytes(paged_envelope(2 * ENG_PAGE + 1))
        action = next(a for a in w.actions() if a.text() == "检查 ENG 参考结构…")

        def show_report():
            with patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(self.source), "")):
                action.trigger()
            return w.findChild(QDialog, "engReferenceDialog")

        dlg = show_report()
        report = dlg.findChild(QPlainTextEdit, "engReferenceReport")
        prev = dlg.findChild(QPushButton, "engReferencePreviousPage")
        next_page = dlg.findChild(QPushButton, "engReferenceNextPage")
        self.assertTrue(report.isReadOnly())
        self.assertIn("第 1/3 页", report.toPlainText())
        self.assertIn("刀径 4.25000095 mm", report.toPlainText())
        self.assertIn("刀径 4.25000143 mm", report.toPlainText())
        self.assertIn("打开时的结构快照", report.toPlainText())
        self.assertFalse(prev.isEnabled())
        self.assertTrue(next_page.isEnabled())
        self.source.write_bytes(paged_envelope(2 * ENG_PAGE + 1, last_command_count=23))

        next_page.click()
        self.assertTrue(prev.isEnabled())
        self.assertTrue(next_page.isEnabled())
        self.assertIn("第 2/3 页", report.toPlainText())
        self.assertIn(f"\n[{ENG_PAGE}] 0x", report.toPlainText())
        next_page.click()
        self.assertTrue(prev.isEnabled())
        self.assertFalse(next_page.isEnabled())
        self.assertIn("第 3/3 页", report.toPlainText())
        self.assertIn(f"\n[{2 * ENG_PAGE}] 0x", report.toPlainText())
        self.assertIn("11 条申报命令", report.toPlainText())
        self.assertNotIn("23 条申报命令", report.toPlainText())
        prev.click()
        prev.click()
        self.assertFalse(prev.isEnabled())
        self.assertTrue(next_page.isEnabled())
        self.assertIn("第 1/3 页", report.toPlainText())
        self.assertEqual(w.commands.get_document(), project)
        self.assertIs(w._operation_form, form)
        self.assertEqual(tuple(w.canvas._preview), preview)
        # Delivery of deferred deletion is deterministic even without an app event loop.
        from PySide6.QtCore import QCoreApplication, QEvent

        def close_report():
            dlg.reject()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        close_report()
        dlg = show_report()
        next_page = dlg.findChild(QPushButton, "engReferenceNextPage")
        next_page.click()
        next_page.click()
        self.assertIn("23 条申报命令", dlg.findChild(QPlainTextEdit, "engReferenceReport").toPlainText())
        close_report()
        self.source.write_bytes(b"bad replacement")
        dlg = show_report()
        self.assertIn("检查未完成", dlg.findChild(QPlainTextEdit, "engReferenceReport").toPlainText())
        self.assertIsNone(dlg.findChild(QPushButton, "engReferenceNextPage"))
        self.assertEqual(w.commands.get_document(), project)
        self.assertIs(w._operation_form, form)
        self.assertEqual(tuple(w.canvas._preview), preview)

    def test_mcp_pagination_passes_same_binding_through_real_dispatcher(self):
        from engraving.local_ipc import LocalCommandServer
        from engraving.mcp_bridge import make_server

        c = Commands()
        c.create_line((0, 0), (3, 9), **c.guard())
        before = deepcopy(c.get_document())
        self.source.write_bytes(paged_envelope())

        def request(ws, name, params):
            # Use the production dispatcher, without requiring a platform-specific socket.
            local = SimpleNamespace(commands=c, workspace=ws)
            return LocalCommandServer._execute(local, json.dumps({"tool": name, "arguments": params}).encode())

        async def run():
            with patch("engraving.mcp_bridge.request_tool", side_effect=request):
                server = make_server(self.root)

                async def call(**kwargs):
                    message = await server.call_tool("inspect_eng_reference", {"path": self.source.name, **kwargs})
                    return message.structured_content

                first = (await call())["result"]
                offset = first["next_offset"]
                snapshot = first["snapshot_id"]
                self.assertEqual((await call(offset=offset))["error"]["code"], "ENG_SNAPSHOT_REQUIRED")
                self.assertEqual((await call(offset=offset, snapshot_id=""))["error"]["code"], "INVALID_ARGUMENT")
                last = (await call(offset=offset, snapshot_id=snapshot))["result"]
                self.assertEqual(last["snapshot_id"], snapshot)
                self.assertEqual(last["blocks"][0]["encoded_command_count"], 11)
                self.source.write_bytes(paged_envelope(last_command_count=23))
                self.assertEqual((await call(offset=offset, snapshot_id=snapshot))["error"]["code"], "ENG_CHANGED")
                first_new = (await call())["result"]
                self.assertNotEqual(first_new["snapshot_id"], snapshot)
                last_new = (await call(offset=offset, snapshot_id=first_new["snapshot_id"]))["result"]
                self.assertEqual(last_new["blocks"][0]["encoded_command_count"], 23)
                self.assertFalse(last_new["motion_decoded"])
                self.assertEqual((await call(require_motion=True))["error"]["code"], "UNSUPPORTED_ENG_ENCODING")

        asyncio.run(run())
        self.assertEqual(c.get_document(), before)
        self.assertEqual(list(self.root.iterdir()), [self.source])


if __name__ == "__main__":
    unittest.main()
