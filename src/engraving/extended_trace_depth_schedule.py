"""Independently check intended Z levels against an already verified offline report."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise, zip_longest
from math import ceil, ulp

from .cam import MAX_DEPTH_LEVELS
from .document import WorkbenchError
from .line_depth_profile import MAX_GEOMETRY_MM
from .segments import EPSILON


_INVALID = "INVALID_EXTENDED_AUDIT_DEPTH_SCHEDULE"
_MISMATCH = "EXTENDED_TRACE_AUDIT_DEPTH_SCHEDULE_MISMATCH"
_SCOPE = "offline_four_segment_source_and_depth_schedule_audit_only"
_PRECISION_ULPS = 8


@dataclass(frozen=True, slots=True)
class ExpectedDepthSchedule:
    final_depth_mm: float
    max_stepdown_mm: float
    levels_mm: tuple[float, ...]


def expected_depth_schedule(final_depth_mm: float, max_stepdown_mm: float, *,
                            invalid_code: str = _INVALID) -> ExpectedDepthSchedule:
    for value, label in ((final_depth_mm, "预期终深"), (max_stepdown_mm, "预期单层上限")):
        if type(value) not in (float, int) or not EPSILON < value <= MAX_GEOMETRY_MM:
            raise WorkbenchError(invalid_code, f"{label}须为大于 {EPSILON:g}、不超过 {MAX_GEOMETRY_MM:g} 的有限毫米数。")
    # Interpret the call's decimal spelling as a rational; don't use the
    # archive's settings, preview generation, or repeated binary addition.
    total, step = (Fraction(str(n)) for n in (final_depth_mm, max_stepdown_mm))
    count = ceil(total / step)
    if count > MAX_DEPTH_LEVELS:
        raise WorkbenchError(invalid_code, f"预期序列超过 {MAX_DEPTH_LEVELS} 层。")
    levels = tuple(float(-min(total, i * step)) for i in range(1, count + 1))
    # Refuse layers too tightly spaced to give distinct, stable evidence.
    # This is a representation floor, never a physical or matching tolerance.
    if any(a - b <= _PRECISION_ULPS * max(ulp(a), ulp(b)) for a, b in pairwise((0.0, *levels))):
        raise WorkbenchError(invalid_code, "预期层深在报告数字精度下过近，无法可靠区分。")
    return ExpectedDepthSchedule(float(final_depth_mm), float(max_stepdown_mm), levels)


def verify_depth_schedule(verified: dict, expected: ExpectedDepthSchedule, *,
                          scope: str = _SCOPE, mismatch_code: str = _MISMATCH) -> dict:
    # 'depths_mm' represents the exact snapshotted report whose structure
    # and every layer's XY geometry have already been checked.
    for index, (want, got) in enumerate(zip_longest(expected.levels_mm, verified["depths_mm"]), 1):
        if want != got:
            depth_note = ("预期无此层" if want is None else f"预期 Z = {want!r} mm")
            report_note = ("报告缺此层" if got is None else f"报告 Z = {float(got)!r} mm")
            raise WorkbenchError(mismatch_code, f"第 {index} 层：{depth_note}；{report_note}。")
    return {
        **verified, "scope": scope, "depth_schedule_matches": True,
        "expected_final_depth_mm": expected.final_depth_mm, "expected_max_stepdown_mm": expected.max_stepdown_mm,
        "expected_depths_mm": list(expected.levels_mm), "depth_comparison": "exact_archived_binary64",
        "depth_setup_identity": "not_verified",
    }
