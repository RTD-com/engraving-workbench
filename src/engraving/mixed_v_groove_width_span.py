"""Read-only interval verification using the ideal width profile's breakpoints."""

from .document import WorkbenchError
from .line_depth_profile import _number
from .mixed_v_groove_width_check import check_widths, width_targets


def width_span(span: dict, cone: dict) -> dict:
    if type(span) is not dict or span.keys() != {
        "start_fraction", "end_fraction", "target_width_mm", "tolerance_mm",
    }:
        raise WorkbenchError("INVALID_V_GROOVE_WIDTH_SPAN", "区间只接受起止比例、目标槽宽和容差。")
    start = _number(span["start_fraction"], 0, 1, "起点比例")
    end = _number(span["end_fraction"], 0, 1, "终点比例")
    if start >= end:
        raise WorkbenchError("INVALID_V_GROOVE_WIDTH_SPAN", "终点比例须大于起点比例。")
    target, = width_targets([{"fraction": start, "target_width_mm": span["target_width_mm"],
                              "tolerance_mm": span["tolerance_mm"]}], cone)
    return {"start_fraction": start, "end_fraction": end,
            "target_width_mm": target["target_width_mm"], "tolerance_mm": target["tolerance_mm"]}


def check_span(forward: dict, request: dict) -> dict:
    left, right = forward["samples"]
    start, end = request["start_fraction"], request["end_fraction"]
    # Width is affine in depth, which is affine in length between consecutive
    # depth anchors. Source joins without a depth anchor need no extra sample.
    # |width-target| has its maximum at an endpoint of each clipped piece.
    interior = [row for row in forward["anchors"] if start < row["fraction"] < end]
    points = [left, *interior, right]
    target = {"target_width_mm": request["target_width_mm"], "tolerance_mm": request["tolerance_mm"]}
    checked = check_widths({**forward, "samples": points}, [{"fraction": row["fraction"], **target} for row in points])
    evidence = [
        {"evidence_kind": kind, **row}
        for kind, row in zip(["span_start", *(["depth_anchor"] * len(interior)), "span_end"],
                             checked["checks"], strict=True)
    ]
    minimum = min(evidence, key=lambda row: row["theoretical_width_mm"])
    maximum = max(evidence, key=lambda row: row["theoretical_width_mm"])
    worst = max(evidence, key=lambda row: row["absolute_width_error_mm"])
    context = {key: forward[key] for key in (
        "document_id", "revision", "entity_id", "units", "source_vertices_mm", "source_arc_bulge",
        "work_origin_mm", "total_length_mm", "cone", "width_model", "zero_depth_width", "machine_acceptance",
    )}
    return {
        **context,
        "scope": "offline_mixed_trace_ideal_v_groove_width_span_only",
        "coverage": "piecewise_affine_by_length_on_selected_span",
        "extremum_tie_break": "first_in_source_direction",
        "span": request,
        "span_length_mm": right["distance_mm"] - left["distance_mm"],
        "has_positive_depth_in_span": any(row["positive_depth"] for row in evidence),
        "decision": checked["decision"],
        "evidence_counts": checked["decision_counts"],
        "numeric_boundary_ulps": checked["numeric_boundary_ulps"],
        "evidence": evidence, "minimum_width": minimum, "maximum_width": maximum, "largest_error": worst,
    }
