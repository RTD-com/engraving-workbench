"""Synthetic mixed JDP-ENG blocks; no original data or production encoder."""

import asyncio
import json
from pathlib import Path
from struct import pack, pack_into, unpack
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from engraving.document import WorkbenchError
from engraving.eng_reference import inspect_eng_block_motion, inspect_eng_reference, parse_eng_envelope
from test_s15_eng_reference import independent_envelope


# Hand-computed masks for invented fields. Exercise both polarities of bits 7/15.
_CASES = ((1, 0xE73C), (2, 0x3100), (2, 0xC9A4), (3, 0), (3, 3), (4, 0),
          (5, 0x2A43), (5, 0x8DC5), (6, 0x2DB7), (6, 0xD854))
_MASKS = {0x2A43: (0xE4, 0x84), 0x8DC5: (0x62, 0x23), 0x2DB7: (0x2F, 0x79), 0xD854: (0xCC, 0x92)}
# Decimal values whose four binary32 bytes differ; include an explicit repeated point.
_POINT = (7, -16.1327, 31.2381, -0.15483)
_ROWS = (_POINT, _POINT, (4, 3.4319))


def _stored(mode, field, rows):
    out = bytearray()
    for opcode, *args in rows:
        out.append(opcode ^ (field % 256) if mode == 2 else opcode)
        for value in args:
            word = bytearray(pack("<f", value))
            if mode == 2:
                # Generate the float mask as a replicated integer word, not via the decoder.
                word = pack("<I", unpack("<I", word)[0] ^ (0x01010101 * opcode))
            elif mode == 3:
                i = 1 if field == 0 else 3
                word[0], word[i] = word[i], word[0]
            elif mode in (5, 6):
                lo, hi = _MASKS[field]
                word[0] ^= lo
                word[2] ^= lo
                word[1] ^= hi
                word[3] ^= hi
            out.extend(word)
    return bytes(v ^ 0x3C for v in out) if mode == 1 else bytes(out)


def _archive(*blocks):
    stock, offsets, _, _ = independent_envelope(table=203)
    data = bytearray(stock[:offsets[0]])
    for i, (mode, field, rows) in enumerate(blocks):
        raw = bytearray(70 + i % 3)
        payload = _stored(mode, field, rows)
        pack_into("<2H", raw, 0, 1, i % 3)
        pack_into("<3f", raw, 20, i + 5, -23, -16)
        pack_into("<2H", raw, 54, len(rows), len(payload))
        pack_into("<3H", raw, 64, mode, field, i % 3)
        data.extend(raw + payload)
    return bytes(data)


class S15EngXyzTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / "synthetic.ENG"

    def test_mixed_records_use_local_anchor_full_xyz_and_preserve_repeats(self):
        self.source.write_bytes(_archive(*[(m, f, _ROWS) for m, f in _CASES]))
        strict = inspect_eng_reference(self.source, require_motion=True, limit=1)
        self.assertEqual(strict["decoded_record_count"], 3 * len(_CASES))
        x, y, z, last = unpack("<4f", pack("<4f", -16.1327, 31.2381, 0.15483, -3.4319))
        for i, (mode, field) in enumerate(_CASES):
            with self.subTest(mode=mode, field=field):
                page = inspect_eng_block_motion(self.source, i, limit=1, snapshot_id=strict["snapshot_id"])
                self.assertEqual(page["coding_mode"], mode)
                self.assertEqual(page["record_count"], 3)
                self.assertEqual(page["interblock_motion"], "not_inferred")
                first, = page["records"]
                self.assertEqual(first["start_xyz_mm"], [i + 5, -23, 16])
                self.assertEqual(first["xyz_mm"], [x, y, z])
                tail = inspect_eng_block_motion(self.source, i, offset=page["next_offset"],
                                                snapshot_id=page["snapshot_id"])
                again, change = tail["records"]
                self.assertEqual(again["start_xyz_mm"], again["xyz_mm"])
                self.assertEqual(change["start_xyz_mm"], [x, y, z])
                self.assertEqual(change["xyz_mm"], [x, y, last])
                self.assertEqual([r["offset"] - first["offset"] for r in (again, change)], [13, 26])

    def test_xyz_updates_xy_arc_start_and_implicit_axes(self):
        for mode, field in _CASES:
            if mode in (2, 4) or (mode, field) == (3, 0):
                continue
            with self.subTest(mode=mode, field=field):
                rows = ((7, -13, -21, -0.75), (1, -16))
                if mode in (1, 5):
                    rows += ((5, -17, 2.25), (16, -23, -21, -20, -21), (17, -17, -21, -20, -21))
                self.source.write_bytes(_archive((mode, field, rows)))
                items = inspect_eng_block_motion(self.source, 0)["records"]
                self.assertEqual(items[1]["xyz_mm"], [-16, -21, 0.75])
                if mode in (1, 5):
                    self.assertEqual(items[3]["start_xyz_mm"], [-17, -21, -2.25])
                    self.assertEqual([r["sweep_deg"] for r in items[3:]], [-180, 180])
                    self.assertEqual(items[-1]["xyz_mm"], [-17, -21, -2.25])

    def _reject(self, data, code, at):
        self.source.write_bytes(data)
        self.assertEqual(inspect_eng_block_motion(self.source, 0)["record_count"], 3)
        for read in (lambda: inspect_eng_reference(self.source, require_motion=True, limit=1),
                     lambda: inspect_eng_block_motion(self.source, 1, limit=1)):
            with self.assertRaises(WorkbenchError) as err:
                read()
            self.assertEqual(err.exception.code, code)
            self.assertIn(f"0x{at:X}：", str(err.exception))

    def test_no_header_guess_or_fallback_to_other_modes(self):
        for mode, field, bad_fields in ((3, 0, (1, 2, 0x0100, 0x0103)),
                                        (4, 0, (1, 0x0100, 0xFFFF)),
                                        (5, 0x2A43, (0x2A42, 0, 0xFFF0)),
                                        (6, 0xD854, (0x5854, 0xD8D4, 0xFFFF))):
            data = bytearray(_archive((1, 0xE73C, _ROWS), (mode, field, _ROWS)))
            at = parse_eng_envelope(bytes(data)).blocks[1].offset + 66
            for bad in bad_fields:
                with self.subTest(mode=mode, field=bad):
                    pack_into("<H", data, at, bad)
                    self._reject(bytes(data), "UNSUPPORTED_ENG_ENCODING", at)

    def test_unproved_opcodes_and_malformed_coordinates_past_first_page_fail_entire_block(self):
        for mode, field in _CASES:
            def check(tail, code, delta=0):
                data = _archive((1, 0xE73C, _ROWS), (mode, field, (_POINT, tail)))
                at = parse_eng_envelope(data).blocks[1].data_offset + 13
                self._reject(data, code, at + delta)

            with self.subTest(mode=mode, field=field):
                unsupported = [2, 3, 6, 0xB0]
                if mode in (2, 3, 4, 6):
                    unsupported.extend((5, 16, 17))
                if mode in (2, 4) or (mode, field) == (3, 0):
                    unsupported.append(1)
                for op in unsupported:
                    check((op, 12.75), "UNSUPPORTED_ENG_ENCODING")
                check((7, 2), "INVALID_ENG")
                check((7, 2, 3), "INVALID_ENG")
                check((7, 2, float("nan"), 4), "INVALID_ENG", 5)
                check((7, 2, 3, float("-inf")), "INVALID_ENG", 9)

    def test_modes_above_supported_range_are_never_guessed_from_plausible_plain_payload(self):
        for mode in (7, 8, 9):
            with self.subTest(mode=mode):
                data = _archive((2, 0xC9A4, _ROWS), (mode, 0, _ROWS))
                at = parse_eng_envelope(data).blocks[1].offset + 64
                self._reject(data, "UNSUPPORTED_ENG_ENCODING", at)

    def test_mode2_and_mode4_require_exact_count_and_respect_whole_file_limit(self):
        for first, last in (((2, 0xC9A4), (4, 0)), ((4, 0), (2, 0x3100))):
            # The second block is supported but exceeds the whole-file limit.
            source = _archive((*first, _ROWS), (*last, _ROWS))
            block = parse_eng_envelope(source).blocks[1]
            with patch("engraving.eng_reference._MOTION_BLOCK_LIMIT", 5):
                self.source.write_bytes(source)
                with self.assertRaises(WorkbenchError) as overflow:
                    inspect_eng_reference(self.source, require_motion=True, limit=1)
                self.assertEqual(overflow.exception.code, "ENG_LIMIT")
                self.assertIn(f"0x{block.offset + 54:X}：", str(overflow.exception))
                self.assertEqual(inspect_eng_block_motion(self.source, 1)["record_count"], 3)

            for count, at in ((2, block.data_offset + 26), (4, block.end_offset)):
                altered = bytearray(source)
                pack_into("<H", altered, block.offset + 54, count)
                self._reject(bytes(altered), "INVALID_ENG", at)

    def test_paging_hashes_stored_bytes_and_does_not_mix_coding_modes(self):
        blocks = ((3, 3, _ROWS), (6, 0x2DB7, _ROWS))
        self.source.write_bytes(_archive(*blocks))
        with patch("engraving.eng_reference._file_state", return_value=(1, 2, 3, 4)):
            envelope = inspect_eng_reference(self.source)
            page = inspect_eng_block_motion(self.source, 1, limit=1)
            args = dict(offset=page["next_offset"], snapshot_id=page["snapshot_id"])
            with self.assertRaises(WorkbenchError) as mismatch:
                inspect_eng_block_motion(self.source, 0, **args)
            self.assertEqual(mismatch.exception.code, "ENG_CHANGED")
            # Preserve envelope and file identity; edit only one operand after page one.
            edited = _archive(blocks[0], (6, 0x2DB7, (_POINT, _POINT, (4, 0.25))))
            self.source.write_bytes(edited)
            self.assertEqual(inspect_eng_reference(self.source)["snapshot_id"], envelope["snapshot_id"])
            with self.assertRaises(WorkbenchError) as stale:
                inspect_eng_block_motion(self.source, 1, **args)
            self.assertEqual(stale.exception.code, "ENG_CHANGED")

    def test_cli_mcp_and_desktop_share_decode_without_import_or_overwrite(self):
        for mode, field in ((2, 0xC9A4), (4, 0), (6, 0xD854)):
            with self.subTest(mode=mode):
                self._check_public_entries(mode, field)

    def _check_public_entries(self, mode, field):
        from PySide6.QtWidgets import QApplication, QDialog, QPlainTextEdit
        from engraving.desktop import WorkbenchWindow
        from engraving.local_ipc import LocalCommandServer
        from engraving.mcp_bridge import make_server

        original = _archive((3, 0, _ROWS), (5, 0x2A43, _ROWS), (mode, field, ((7, -7.375, 22.625, 1.75),)))
        self.source.write_bytes(original)
        cli = [sys.executable, "-B", "-m", "engraving.eng_reference", str(self.source)]
        result = subprocess.run(cli + ["--motion-block", "2"], check=True, capture_output=True, text=True)
        expected = json.loads(result.stdout)
        self.assertEqual(expected["coding_mode"], mode)
        self.assertEqual(expected["records"][0]["xyz_mm"], [-7.375, 22.625, -1.75])
        app = QApplication.instance() or QApplication([])
        w = WorkbenchWindow(self.root)
        self.addCleanup(app.processEvents)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        c = w.commands
        c.create_circle((4, 9), 7, **c.guard())
        before = c.get_document()
        with (patch("engraving.desktop.QFileDialog.getOpenFileName", return_value=(str(self.source), "")),
              patch("engraving.desktop.QInputDialog.getInt", return_value=(2, True))):
            next(a for a in w.actions() if a.text() == "检查 ENG 块参考动作…").trigger()
        dlg = w.findChild(QDialog, "engBlockMotionDialog")
        pane = dlg.findChild(QPlainTextEdit, "engBlockMotionReport")
        self.assertIn("(-7.375, 22.625, -1.75)", pane.toPlainText())

        def dispatch(ws, tool, args):
            msg = json.dumps({"tool": tool, "arguments": args}).encode()
            return LocalCommandServer._execute(SimpleNamespace(commands=c, workspace=ws), msg)

        async def call():
            with patch("engraving.mcp_bridge.request_tool", side_effect=dispatch):
                return await make_server(self.root).call_tool(
                    "inspect_eng_block_motion", {"path": self.source.name, "block_index": 2})
        self.assertEqual(asyncio.run(call()).structured_content["result"], expected)
        self.assertEqual(c.get_document(), before)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [self.source])


if __name__ == "__main__":
    unittest.main()
