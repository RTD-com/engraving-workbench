"""Compatibility entry point restricted to ENG coding mode 1."""

from typing import TYPE_CHECKING

from .document import WorkbenchError
from .eng_motion import EngMotionRecord as EngMode1Record, decode_motion_block

if TYPE_CHECKING:
    from .eng_reference import EngBlock


def decode_mode1_block(block: "EngBlock", payload: bytes) -> tuple[EngMode1Record, ...]:
    if block.coding_mode != 1:
        raise WorkbenchError("UNSUPPORTED_ENG_ENCODING", f"ENG 偏移 0x{block.offset + 64:X}：不支持该编码模式的运动记录。")
    return decode_motion_block(block, payload)
