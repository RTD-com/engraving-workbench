"""Inverse design of ideal V-section widths on one supported trace."""

from math import isfinite, ulp

from .document import WorkbenchError
from .line_depth_profile import MAX_DEPTH_ANCHORS, MAX_GEOMETRY_MM, _number
from .mixed_v_groove_width import cone_parameters, width_per_depth

ROUNDTRIP_ULPS = 8


def _unresolved(detail: str) -> WorkbenchError:
    return WorkbenchError("V_GROOVE_WIDTH_NOT_RESOLVED", detail)


def depth_candidates(width_anchors: list[dict], cone: dict) -> tuple[list[dict], list[float]]:
    tip, angle, cap = cone_parameters(cone)
    slope = width_per_depth(angle)
    if type(width_anchors) is not list or not 2 <= len(width_anchors) <= MAX_DEPTH_ANCHORS:
        raise WorkbenchError("INVALID_V_GROOVE_WIDTH_ANCHORS", f"请提供 2 至 {MAX_DEPTH_ANCHORS} 个宽度锚点。")
    candidates, targets = [], []
    for index, row in enumerate(width_anchors):
        if type(row) is not dict or row.keys() != {"fraction", "target_width_mm"}:
            raise WorkbenchError("INVALID_V_GROOVE_WIDTH_ANCHORS", f"宽度锚点 {index} 只接受 fraction 和 target_width_mm。")
        fraction = _number(row["fraction"], 0, 1, f"宽度锚点 {index} 比例")
        width = _number(row["target_width_mm"], 0, MAX_GEOMETRY_MM, f"宽度锚点 {index} 目标宽度")
        if not tip <= width <= cap:
            raise WorkbenchError("V_GROOVE_TARGET_WIDTH_OUT_OF_RANGE", f"宽度锚点 {index} 不在平端与有效直径上限之间。")
        depth = (width - tip) / slope
        if not isfinite(depth) or depth > MAX_GEOMETRY_MM:
            raise WorkbenchError("V_GROOVE_INVERSE_DEPTH_OUT_OF_RANGE", f"宽度锚点 {index} 对应深度超过几何范围。")
        if width > tip and depth == 0:
            raise _unresolved(f"宽度锚点 {index} 的正深度小到无法表达。")
        candidates.append({"fraction": fraction, "depth_mm": depth})
        targets.append(width)
    return candidates, targets


def verify_width_roundtrip(forward: dict, candidates: list[dict], targets: list[float]) -> dict:
    tip = forward["cone"]["tip_flat_diameter_mm"]
    checked = []
    width_by_target: dict[float, float] = {}
    for index, (row, target) in enumerate(zip(forward["anchors"], targets, strict=True)):
        computed = row["theoretical_width_mm"]
        if not isfinite(computed):
            raise _unresolved(f"宽度锚点 {index} 的正算结果不是有限数字。")
        error = abs(computed - target)
        limit = ROUNDTRIP_ULPS * ulp(target)
        if error > limit or (target > tip and (computed <= tip or not row["positive_depth"])):
            raise _unresolved(f"宽度锚点 {index} 的正算结果无法区分或超出浮点往返误差边界。")
        width_by_target[target] = computed
        checked.append({**row, "target_width_mm": target, "absolute_width_error_mm": error,
                        "roundtrip_numeric_limit_mm": limit})
    # An ULP difference may be acceptable for one value, but distinct requested
    # widths must not collapse into the same modeled width or swap order.
    ordered = [width_by_target[w] for w in sorted(width_by_target)]
    if any(a >= b for a, b in zip(ordered, ordered[1:])):
        raise _unresolved("不同目标宽度在正算后无法区分。")
    return {
        **forward,
        "scope": "offline_mixed_trace_ideal_v_groove_target_width_only",
        "candidate_depth_anchors": candidates,
        "anchors": checked,
        "roundtrip_numeric_ulps": ROUNDTRIP_ULPS,
        "max_absolute_width_error_mm": max(r["absolute_width_error_mm"] for r in checked),
    }
