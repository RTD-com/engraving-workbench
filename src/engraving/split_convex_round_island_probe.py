"""Explicit, nominal work-XY samples for one validated temporary original-LINE/CIRCLE path."""

from fractions import Fraction as F
from hashlib import sha256
import json

from . import cam, planar_playback, pocket_split_convex_round_island as clearing, toolpath_model
from .document import WorkbenchError
from .geometry import Circle
from .recipe_pair_probe import MAX_REPORT_BYTES, witness_actions

SCOPE = "offline_split_convex_line_round_island_point_probe"
MAX_POINTS = 16
_FLAGS = ("coverage_verified", "physical_verified", "machine_ready", "writes_files", "supports_save", "supports_export")


def _bind(operation, report, expected, island):
    """Reject a different source, motion model or witness table before publishing any frame."""
    stock = expected["stock"]
    if (type(operation) is not toolpath_model.PathOperation or type(island.geometry) is not Circle
            or report.get("scope") != clearing.SCOPE or report.get("verification") != clearing.VERIFICATION
            or any(report.get(key) != value for key, value in expected.items())
            or operation.operation_id != expected["operation_id"]
            or operation.frame.as_dict() != expected["frame"] or operation.tool.as_dict() != expected["tool"]
            or report.get("island_ids") != [island.id]
            or report.get("source") != operation.source.as_dict()
            or report.get("boundary_path_anchor_id") != expected["entity_ids"][0]
            or report.get("residual_material_possible") is not True
            or any(report.get(key) is not False for key in ("coverage_verified", "machine_ready", "writes_files",
                                                          "toolpath_exportable", "supports_save", "supports_export"))):
        raise WorkbenchError("PREVIEW_MISMATCH", "样点不属于指定原 LINE、原圆、设置和摘要的单道试算。")
    circle = island.geometry
    # Keep the mathematical centre in the declared work frame before rounding.
    # In particular, a round-trip drawing float cannot move a one-ULP probe
    # from one side of the real original circle boundary to the other.
    centre = tuple(F(v) - F(origin) for v, origin in zip(circle.center, operation.frame.origin, strict=True))
    if (report.get("island") != {"entity_id": island.id, "type": "CIRCLE", "radius_mm": circle.radius,
                                "drawing_center_mm": list(circle.center), "work_center_mm": list(map(float, centre))}
            or clearing.witness_digest(expected["source_edges"], report) != expected["scan_witness_hash"]):
        raise WorkbenchError("PREVIEW_MISMATCH", "原圆或逐扫描段的原件证据已变化。")
    clearing.verify_packaged(operation, report, expected["entity_ids"], report["parameters"]["safety_z_mm"])
    if sha256(toolpath_model.Toolpath((operation,)).to_json().encode("utf-8")).hexdigest() != expected["model_hash"]:
        raise WorkbenchError("PREVIEW_MISMATCH", "样点的实际 S14 动作与此前完整模型摘要不符。")
    source = planar_playback.Source(expected["document_id"], expected["revision"], expected["model_hash"], operation,
                                    stock["stock_id"], tuple(stock["bounds_work_mm"]), stock["thickness_mm"],
                                    expected["parameters"]["safety_z_mm"])
    return source, centre, F(circle.radius) ** 2


def _masked_points(source, points, centre, radius_sq):
    left, low, right, high = map(F, source.bounds)
    kept, omitted = [], []
    for i, xy in enumerate(points):
        x, y = map(F, xy)
        if not (left <= x <= right and low <= y <= high):
            raise WorkbenchError("PLANAR_PROBE_OUTSIDE_STOCK", f"第 {i+1} 个样点不在声明的毛坯边界内。")
        omitted.append((x-centre[0])**2 + (y-centre[1])**2 <= radius_sq)
        if not omitted[-1]:
            kept.append(xy)

    # The existing kernel accepts an empty internal list and still validates
    # every move and layer. Protected slots do not enter the depth solver.
    result = planar_playback.probe_recipe(source, tuple(kept))
    for frame in result["frames"]:
        evaluated = iter(frame["samples"])
        frame["samples"] = [
            {"index": i, "xy_mm": list(xy), "status": "excluded_keepout", "z_mm": None,
             "first_contact_action_index": None, "last_lowering_action_index": None}
            if excluded else next(evaluated) | {"index": i}
            for i, (xy, excluded) in enumerate(zip(points, omitted, strict=True))
        ]
        frame["evaluated_count"] = len(kept)
        frame["excluded_count"] = len(points) - len(kept)
    return result


def inspect(snapshot, points, expected, island):
    operation, report = snapshot
    try:
        source, centre, radius_sq = _bind(operation, report, expected, island)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as error:
        raise WorkbenchError("PREVIEW_MISMATCH", "原 LINE 圆岛试算缺少完整动作或精度证据。") from error

    frames = _masked_points(source, points, centre, radius_sq)
    actions = witness_actions(operation, frames["frames"], expected["entity_ids"], motions=("approach", "cut"))
    # Multiple layers use the same XY scan spans; send one piece of original
    # edge/circle evidence per referenced path, not a duplicate per sample.
    witnesses = [report["scan_spans"][i] for i in sorted({action["path_ref"][1] for action in actions})]
    result = {
        "scope": SCOPE, "schema_version": 1, "units": "mm", "source_model_hash": source.model_hash,
        "document_id": source.document_id, "revision": source.revision, "operation_id": source.operation_id,
        **{key: report[key] for key in ("source", "source_edges", "entity_ids", "island", "island_ids", "verification",
                                        "scan_witness_hash", "outer_geometry_hash", "island_geometry_hash",
                                        "xy_encoding_error_limit_mm", "inward_margin_mm", "residual_material_possible")},
        "point_count": len(points), "stock": source.stock(), "tool": operation.tool.as_dict(),
        "frame": operation.frame.as_dict(), "safety_z_mm": source.safety_z_mm, "sample_actions": actions,
        "scan_witnesses": witnesses, "evaluated_motions": ["approach", "cut"],
        "keepout_boundary": "closed_original_circle_exact_drawing_to_work",
        "model": "conservative_nominal_flat_end_point_samples", **dict.fromkeys(_FLAGS, False), **frames,
    }
    result["probe_hash"] = cam.canonical_digest(result)
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")) > MAX_REPORT_BYTES:
        raise WorkbenchError("RELIEF_PLAYBACK_LIMIT", "圆岛样点报告体积超限；请减少明确样点，不返回部分。")
    return result
