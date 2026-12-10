"""Pointwise offline dimension checks of the ideal section width model."""

from math import ulp

from .document import WorkbenchError
from .line_depth_profile import MAX_GEOMETRY_MM, _number
from .mixed_v_groove_width import cone_parameters

MAX_WIDTH_CHECKS = 32
MIN_WIDTH_TOLERANCE_MM = 1e-9
MAX_WIDTH_TOLERANCE_MM = MAX_GEOMETRY_MM
BOUNDARY_ULPS = 8


def width_targets(checks: list[dict], cone: dict) -> list[dict]:
    tip, _, cap = cone_parameters(cone)
    if type(checks) is not list or not 1 <= len(checks) <= MAX_WIDTH_CHECKS:
        raise WorkbenchError("INVALID_V_GROOVE_WIDTH_CHECKS", f"请提供 1 至 {MAX_WIDTH_CHECKS} 个尺寸检查点。")
    targets = []
    for i, row in enumerate(checks):
        if type(row) is not dict or row.keys() != {"fraction", "target_width_mm", "tolerance_mm"}:
            raise WorkbenchError("INVALID_V_GROOVE_WIDTH_CHECKS",
                                 f"检查点 {i} 只接受 fraction、target_width_mm 与 tolerance_mm。")
        fraction = _number(row["fraction"], 0, 1, f"检查点 {i} 比例")
        target = _number(row["target_width_mm"], 0, MAX_GEOMETRY_MM, f"检查点 {i} 目标宽度")
        tolerance = _number(row["tolerance_mm"], MIN_WIDTH_TOLERANCE_MM, MAX_WIDTH_TOLERANCE_MM,
                            f"检查点 {i} 容差")
        if not tip <= target <= cap:
            raise WorkbenchError("V_GROOVE_TARGET_WIDTH_OUT_OF_RANGE", f"检查点 {i} 目标宽度不在有效锥体范围。")
        targets.append({"fraction": fraction, "target_width_mm": target, "tolerance_mm": tolerance})
    # The 095 sampler enforces increasing order and geometry-dependent spacing.
    return targets


def check_widths(forward: dict, targets: list[dict]) -> dict:
    counts = {"within": 0, "outside": 0, "numeric_boundary": 0}
    checked = []
    for row, spec in zip(forward["samples"], targets, strict=True):
        width, target, tolerance = row["theoretical_width_mm"], spec["target_width_mm"], spec["tolerance_mm"]
        error = width - target
        absolute = abs(error)
        margin = tolerance - absolute
        # Subtraction can lose width-scale information. Treat nearby outcomes
        # as undecided instead of increasing the design tolerance.
        boundary = BOUNDARY_ULPS * max(ulp(width), ulp(target), ulp(tolerance))
        decision = "numeric_boundary" if abs(margin) <= boundary else "within" if margin > 0 else "outside"
        counts[decision] += 1
        checked.append({
            **row, "target_width_mm": target, "tolerance_mm": tolerance,
            "signed_width_error_mm": error, "absolute_width_error_mm": absolute,
            "numeric_boundary_mm": boundary, "decision": decision,
            "section_state": "ideal_section" if row["positive_depth"] else "no_penetration",
        })
    result = {key: value for key, value in forward.items() if key != "samples"}
    return {
        **result,
        "scope": "offline_mixed_trace_ideal_v_groove_width_check_only",
        "decision": "outside" if counts["outside"] else "numeric_boundary" if counts["numeric_boundary"] else "within",
        "decision_counts": counts, "numeric_boundary_ulps": BOUNDARY_ULPS,
        "checks": checked,
    }
