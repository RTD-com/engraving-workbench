"""Independent synthetic packets, not witnessed program output."""

from dataclasses import FrozenInstanceError, replace
from math import inf, nan
import struct
import unittest

from engraving.document import WorkbenchError
from engraving.eng_mode1 import decode_mode1_block
from engraving.eng_reference import EngBlock

HEADER_AT = 137
PADDING = 1
DATA_AT = HEADER_AT + 70 + PADDING


def record(opcode, *operands):
    return struct.pack("<B" + "f" * len(operands), opcode, *operands)


def packet(*records, key=0x72, anchor=(7.125, -3.5, -2), mode=1):
    # Deliberately set an unrelated upper byte to distinguish the single-byte mask
    # from a two-byte alternating XOR. Construct bytes independently of decoder.
    raw = b"".join(records)
    block = EngBlock(
        index=3, offset=HEADER_AT, data_offset=DATA_AT, end_offset=DATA_AT + len(raw), tool_index=4,
        encoded_command_count=len(records), encoded_byte_count=len(raw), coding_mode=mode,
        header_padding_bytes=PADDING, integer_plus4_raw=0, float_plus8_raw=0,
        xy_header_raw=anchor[:2], float_plus28_raw=anchor[2], coding_field_plus66_raw=0x2B00 | key,
    )
    return block, bytes(v ^ key for v in raw)


class EngMode1Tests(unittest.TestCase):
    def rejects(self, block, payload, code, offset, explanation=None):
        with self.assertRaises(WorkbenchError) as failure:
            decode_mode1_block(block, payload)
        self.assertEqual(failure.exception.code, code)
        self.assertIn(f"0x{offset:X}：", str(failure.exception))
        if explanation:
            self.assertIn(explanation, str(failure.exception))

    def test_absolute_linear_axis_update_retains_backtrack_and_explicit_repeat(self):
        for key in (0x72, 0xD4):
            with self.subTest(key=key):
                block, payload = packet(record(0x04, 1.25), record(0x01, 2.5),
                                        record(0x05, 7.125, -0.75), record(0x01, 7.125), key=key)
                before = bytes(payload)
                rows = decode_mode1_block(block, payload)
                expected = ((7.125, -3.5, 2.0), (7.125, -3.5, -1.25), (2.5, -3.5, -1.25),
                            (7.125, -3.5, 0.75), (7.125, -3.5, 0.75))
                self.assertIs(type(rows), tuple)
                self.assertEqual([row.offset for row in rows], [DATA_AT, DATA_AT + 5, DATA_AT + 10, DATA_AT + 19])
                self.assertEqual([row.opcode for row in rows], [0x04, 0x01, 0x05, 0x01])
                self.assertEqual([row.kind for row in rows], ["line"] * 4)
                self.assertEqual(tuple(row.start_xyz_mm for row in rows), expected[:-1])
                self.assertEqual(tuple(row.xyz_mm for row in rows), expected[1:])
                self.assertTrue(all(row.center_xy_mm is None and row.sweep_deg is None for row in rows))
                self.assertEqual(payload, before)
                with self.assertRaises(FrozenInstanceError):
                    rows[0].opcode = 0x07

    def test_directed_arcs_keep_half_circles_and_z_before_and_after_line(self):
        block, payload = packet(record(0x10, 0.25, 2.75, 2.25, 2.75),
                                record(0x11, 4.25, 2.75, 2.25, 2.75), record(0x04, -1.5),
                                anchor=(4.25, 2.75, 3))
        arcs_then_line = decode_mode1_block(block, payload)
        cw, ccw, line = arcs_then_line
        self.assertEqual([row.offset for row in arcs_then_line], [DATA_AT, DATA_AT + 17, DATA_AT + 34])
        self.assertEqual((cw.kind, cw.sweep_deg, cw.opcode), ("arc", -180, 0x10))
        self.assertEqual((ccw.kind, ccw.sweep_deg, ccw.opcode), ("arc", 180, 0x11))
        self.assertEqual((cw.center_xy_mm, ccw.center_xy_mm), ((2.25, 2.75), (2.25, 2.75)))
        self.assertEqual(cw.start_xyz_mm, (4.25, 2.75, -3))
        self.assertEqual(cw.xyz_mm, (0.25, 2.75, -3))
        self.assertEqual(ccw.start_xyz_mm, cw.xyz_mm)
        self.assertEqual(ccw.xyz_mm, (4.25, 2.75, -3))
        self.assertEqual(line.start_xyz_mm, ccw.xyz_mm)
        self.assertEqual(line.xyz_mm, (4.25, 2.75, 1.5))

    def test_direction_selects_complement_not_always_minimal_sweep(self):
        a, b = (8, 4), (3, 9)
        for opcode, wanted in ((0x10, (-270, -90)), (0x11, (90, 270))):
            with self.subTest(opcode=opcode):
                block, payload = packet(record(opcode, *b, 3, 4), record(opcode, *a, 3, 4),
                                        anchor=(*a, 0), key=0x5D)
                rows = decode_mode1_block(block, payload)
                self.assertEqual(tuple(r.sweep_deg for r in rows), wanted)

    def test_roundoff_at_stored_binary32_precision_does_not_drop_valid_arc(self):
        # Exact unit circle before binary32 quantization: endpoints (0.6,0.8) and (-1,0).
        # Use an actual first record to quantize the otherwise exact synthetic input.
        anchor = struct.unpack("<3f", struct.pack("<3f", 0.6, 0.8, 2))
        block, payload = packet(record(0x11, -1, 0, 0, 0), anchor=anchor, key=0x9A)
        row, = decode_mode1_block(block, payload)
        self.assertAlmostEqual(row.sweep_deg, 126.86989765, places=5)
        self.assertEqual(row.xyz_mm, (-1, 0, -2))

    def test_short_count_trailing_and_nonfinite_payload_refuse_readback(self):
        block, payload = packet(record(0x01, 2), record(0x04, 3))
        self.rejects(block, payload[:-1], "INVALID_ENG", HEADER_AT + 56, "块长度")
        self.rejects(replace(block, end_offset=block.end_offset + 1), payload, "INVALID_ENG", HEADER_AT + 56)
        self.rejects(replace(block, data_offset=DATA_AT + 1), payload, "INVALID_ENG", HEADER_AT + 68)
        self.rejects(replace(block, encoded_command_count=0), payload, "INVALID_ENG", HEADER_AT + 54)
        self.rejects(replace(block, encoded_command_count=1), payload, "INVALID_ENG", DATA_AT + 5, "恰好消耗")
        self.rejects(replace(block, encoded_command_count=3), payload, "INVALID_ENG", DATA_AT + 10, "缺少记录")
        short, part = packet(record(0x01, 2), record(0x05, 3))
        self.rejects(short, part, "INVALID_ENG", DATA_AT + 5, "块边界")
        for value in (inf, nan):
            with self.subTest(value=value):
                bad, encoded = packet(record(0x01, 2), record(0x05, 3, value))
                self.rejects(bad, encoded, "INVALID_ENG", DATA_AT + 10, "非有限")
        self.rejects(replace(block, float_plus28_raw=nan), payload, "INVALID_ENG", HEADER_AT + 28)

    def test_xyz_record_requires_all_three_coordinates_in_mode1_entry(self):
        rows = decode_mode1_block(*packet(record(0x07, 6.125, -4.25, -0.625)))
        self.assertEqual(rows[0].xyz_mm, (6.125, -4.25, 0.625))
        block, payload = packet(record(0x01, 2), record(0x07, 4))
        self.rejects(block, payload, "INVALID_ENG", DATA_AT + 5, "块边界")

    def test_unknown_modes_and_opcodes_stop_at_exact_storage_offset(self):
        for mode in (3, 5, 6):
            block, payload = packet(record(0x01, 2), mode=mode)
            self.rejects(block, payload, "UNSUPPORTED_ENG_ENCODING", HEADER_AT + 64)
        for opcode in (0x02, 0x03, 0x06, 0xB0):
            block, payload = packet(record(0x01, 2), record(opcode, 4))
            self.rejects(block, payload, "UNSUPPORTED_ENG_ENCODING", DATA_AT + 5, f"0x{opcode:02X}")

    def test_ambiguous_full_turn_and_impossible_radius_are_rejected(self):
        for arc, reason in ((record(0x10, 8, 4, 3, 4), "不能推定为整圆"),
                            (record(0x11, 3, 4, 3, 4), "端点与圆心重合"),
                            (record(0x11, 3, 9.25, 3, 4), "距离不一致"),
                            (record(0x10, 8.000000953674316, 4, 3, 4), "同一径向")):
            with self.subTest(reason=reason):
                block, payload = packet(arc, anchor=(8, 4, 0))
                self.rejects(block, payload, "INVALID_ENG", DATA_AT, reason)


if __name__ == "__main__":
    unittest.main()
