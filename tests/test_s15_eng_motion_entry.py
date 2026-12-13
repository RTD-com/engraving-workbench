"""Public, independently generated ENG records through the actual read-only entries."""

import asyncio
from functools import partial
import json
from pathlib import Path
from struct import pack, pack_into
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engraving.commands import Commands
from engraving.document import WorkbenchError
from engraving.eng_reference import inspect_eng_block_motion, inspect_eng_reference
from test_s15_eng_reference import independent_envelope


def _synthetic_archive(*, first=4.0, mixed=False, tail_records=None):
    # The existing synthetic tool directory is unrelated to any exported sample.
    stock, offsets, _, _ = independent_envelope()
    head = stock[:offsets[0]]
    out = bytearray(head)
    rows = (
        (4, 1.25), (1, -2), (1, -2), (5, first, 2.5),
        (16, first + 6, 2, first + 3, 2),
        (17, first + 12, 2, first + 9, 2),
    )
    tail = ((4, -4),) if tail_records is None else tail_records
    for mode, tool, mask, anchor, records, pad in (
            (1, 1, 0x31, (-4, 2, 3), rows, b"\xF2"),
            (5 if mixed else 1, 2, 0xEA, (44, -3, 8), tail, b"\x8a\x92")):
        payload = b"".join(pack("<B" + "f" * len(args), code, *args) for code, *args in records)
        if mode == 1:
            payload = bytes(x ^ mask for x in payload)
        raw = bytearray(70)
        pack_into("<HH", raw, 0, 1, tool)
        pack_into("<3f", raw, 20, anchor[0], anchor[1], -anchor[2])
        pack_into("<2H", raw, 54, len(records), len(payload))
        pack_into("<3H", raw, 64, mode, 0x9C00 | mask, len(pad))
        out.extend(raw + pad + payload)
    return bytes(out)


class S15MotionEntryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "synthetic-motion.ENG"
        self.source.write_bytes(_synthetic_archive())

    def test_full_check_and_single_blocks_do_not_invent_connections_or_remove_repeats(self):
        strict = inspect_eng_reference(self.source, require_motion=True)
        self.assertTrue(strict["motion_decoded"])
        self.assertEqual(strict["decoded_record_count"], 7)
        first = inspect_eng_block_motion(self.source, 0)
        self.assertEqual(first["scope"], "reference_read_only_motion_block")
        self.assertEqual(first["block_start"]["xyz_mm"], [-4, 2, 3])
        self.assertIsNone(first["tool_index_change"])
        records = first["records"]
        self.assertEqual([r["opcode"] for r in records], [4, 1, 1, 5, 16, 17])
        self.assertEqual(records[1]["xyz_mm"], records[2]["xyz_mm"])
        self.assertEqual(records[2]["start_xyz_mm"], records[2]["xyz_mm"])
        self.assertEqual([r["center_xy_mm"] for r in records[-2:]], [[7, 2], [13, 2]])
        self.assertEqual([r["sweep_deg"] for r in records[-2:]], [-180, 180])
        self.assertEqual([r["xyz_mm"][2] for r in records[-2:]], [-2.5, -2.5])
        self.assertTrue(all(a["offset"] < b["offset"] for a, b in zip(records, records[1:])))
        second = inspect_eng_block_motion(self.source, 1)
        self.assertEqual(second["block_start"]["xyz_mm"], [44, -3, 8])
        self.assertEqual(second["records"][0]["start_xyz_mm"], [44, -3, 8])
        self.assertNotEqual(records[-1]["xyz_mm"], second["records"][0]["start_xyz_mm"])
        self.assertEqual(second["record_count"], 1)
        self.assertEqual(second["interblock_motion"], "not_inferred")
        self.assertEqual((second["tool_index_change"]["previous_tool_index"],
                          second["tool_index_change"]["tool_index"]), (1, 2))

    def test_mixed_format_does_not_return_partial_motion_as_strict_full_file(self):
        self.source.write_bytes(_synthetic_archive(mixed=True))
        self.assertFalse(inspect_eng_reference(self.source)["motion_decoded"])
        self.assertEqual(inspect_eng_block_motion(self.source, 0)["record_count"], 6)
        for request in (partial(inspect_eng_reference, require_motion=True),
                        partial(inspect_eng_block_motion, block_index=1)):
            with self.assertRaises(WorkbenchError) as error:
                request(self.source)
            self.assertEqual(error.exception.code, "UNSUPPORTED_ENG_ENCODING")
            self.assertIn("块 1", str(error.exception))

    def test_block_paging_detects_a_payload_only_edit_even_under_same_structural_view(self):
        with patch("engraving.eng_reference._file_state", return_value=(4, 5, 6, 7)):
            directory = inspect_eng_reference(self.source)
            first = inspect_eng_block_motion(self.source, 0, limit=2, snapshot_id=directory["snapshot_id"])
            with self.assertRaises(WorkbenchError) as missing:
                inspect_eng_block_motion(self.source, 0, offset=2, snapshot_id=directory["snapshot_id"])
            self.assertEqual(missing.exception.code, "ENG_SNAPSHOT_REQUIRED")
            args = dict(offset=first["next_offset"], limit=2, snapshot_id=first["snapshot_id"])
            page = inspect_eng_block_motion(self.source, 0, **args)
            self.assertEqual(page["records"][0]["start_xyz_mm"], [-2, 2, -1.25])
            with self.assertRaises(WorkbenchError) as wrong_block:
                inspect_eng_block_motion(self.source, 1, **args)
            self.assertEqual(wrong_block.exception.code, "ENG_CHANGED")
            self.source.write_bytes(_synthetic_archive(first=5.0))
            self.assertEqual(directory["snapshot_id"], inspect_eng_reference(self.source)["snapshot_id"])
            with self.assertRaises(WorkbenchError) as old:
                inspect_eng_block_motion(self.source, 0, **args)
            self.assertEqual(old.exception.code, "ENG_CHANGED")
            self.assertEqual(inspect_eng_block_motion(self.source, 0)["records"][3]["xyz_mm"][0], 5)

    def test_unknown_opcode_does_not_hide_at_end_of_paginated_supported_mode(self):
        payload = _synthetic_archive(tail_records=((4, -4), (176, 1)))
        self.source.write_bytes(payload)
        for request in (partial(inspect_eng_block_motion, block_index=1, limit=1),
                        partial(inspect_eng_reference, require_motion=True)):
            with self.assertRaises(WorkbenchError) as error:
                request(self.source)
            self.assertEqual(error.exception.code, "UNSUPPORTED_ENG_ENCODING")
            self.assertIn("0xB0", str(error.exception))

    def test_cli_pick_block_and_preserve_reference_file(self):
        original = self.source.read_bytes()
        cli = [sys.executable, "-B", "-m", "engraving.eng_reference", str(self.source)]
        report = subprocess.run(cli + ["--motion-block", "0", "--limit", "1"], check=True,
                                text=True, capture_output=True)
        one = json.loads(report.stdout)
        following = subprocess.run(cli + ["--motion-block", "0", "--limit", "1", "--offset",
                                           str(one["next_offset"]), "--snapshot-id", one["snapshot_id"]],
                                   check=True, text=True, capture_output=True)
        self.assertEqual(json.loads(following.stdout)["records"][0]["opcode"], 1)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [self.source])

    def test_actual_desktop_and_registered_mcp_leave_document_untouched(self):
        from PySide6.QtWidgets import QApplication, QDialog, QPlainTextEdit
        from engraving.desktop import WorkbenchWindow
        from engraving.mcp_bridge import make_server
        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        try:
            c = w.commands
            c.create_line((2, 1), (8, 7), **c.guard())
            start = c.get_document()
            with (patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(self.source), "")),
                  patch("engraving.desktop.QInputDialog.getInt", return_value=(0, True))):
                next(a for a in w.actions() if a.text() == "检查 ENG 块参考动作…").trigger()
            dlg = w.findChild(QDialog, "engBlockMotionDialog")
            self.assertIsNotNone(dlg)
            pane = dlg.findChild(QPlainTextEdit, "engBlockMotionReport")
            self.assertTrue(pane.isReadOnly())
            self.assertIn("XY 圆弧", pane.toPlainText())
            self.assertIn("不连接不同数据块", pane.toPlainText())

            async def run():
                def route(ws, tool, args):
                    return {"ok": True, "result": c.call_local(tool, args, ws)}
                with patch("engraving.mcp_bridge.request_tool", side_effect=route):
                    result = await make_server(self.root).call_tool(
                        "inspect_eng_block_motion", {"path": self.source.name, "block_index": 1})
                    self.assertEqual(result.structured_content["result"]["tool_index_change"]["tool_index"], 2)
            asyncio.run(run())
            with self.assertRaises(WorkbenchError) as error:
                c.call_local("inspect_eng_block_motion", {"path": "../outside.ENG", "block_index": 0}, self.root)
            self.assertEqual(error.exception.code, "PATH_OUTSIDE_WORKSPACE")
            self.assertEqual(start, c.get_document())
            self.assertEqual(list(self.root.iterdir()), [self.source])
        finally:
            w.hide()
            w.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
