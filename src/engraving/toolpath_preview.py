"""Lossless adapter from the existing software preview, not a path generator."""

from .segments import Segment, segments_of
from .document import WorkbenchError
from .geometry import Arc, ArcSpan, arc_span, geometry_from_dict
from .toolpath_model import MAX_OPERATIONS, MAX_STEPS, SCOPE, VERSION, parse_toolpath


def preview_segments(geometry) -> tuple[Segment, ...]:
    """Preserve the preview starting angle even for a non-cardinal full-turn ARC."""
    if isinstance(geometry, Arc):
        span = arc_span(geometry)
        if span.sweep == 360:
            first, middle = span.at(span.start), span.at(span.start + 180)
            return (Segment(first, middle, ArcSpan(span.center, span.radius, span.start, 180)),
                    Segment(middle, first, ArcSpan(span.center, span.radius, span.start + 180, 180)))
    return segments_of(geometry)


def _steps(preview, remaining):
    if (preview.get("schema_version"), preview.get("scope"), preview.get("units")) != (1, "offline_preview_only", "mm"):
        raise WorkbenchError("UNSUPPORTED_TOOLPATH_SOURCE", "只接受当前软件的毫米离线几何预览。")
    if not preview["levels"]:
        raise WorkbenchError("INVALID_TOOLPATH", "没有可读取的预览深度。")
    drilling = preview["parameters"]["mode"] == "drill_points"
    count = 0
    for level_index, level in enumerate(preview["levels"]):
        z = level["z_mm"]
        if not level["paths"]:
            raise WorkbenchError("INVALID_TOOLPATH", "预览深度没有有效路径。")
        for path_index, path in enumerate(level["paths"]):
            # A drilling circle is an XY footprint, not a closed cutter motion.
            source = dict(entity_id=path["entity_id"], path_ref=[level_index, path_index],
                          path_closed=False if drilling else path["closed"])
            for item in path["motions"]:
                motion = item["kind"]
                if motion == "cut":
                    if item["z_mm"] != z or "centerline" not in path:
                        raise WorkbenchError("INVALID_TOOLPATH", "切削动作缺少几何或层深不一致。")
                    outline = path["centerline"]
                    segments = preview_segments(geometry_from_dict(outline["type"], outline))
                    if not segments:
                        raise WorkbenchError("INVALID_TOOLPATH", "离线预览的切削段为空。")
                    for segment in segments:
                        count += 1
                        if count > remaining:
                            raise WorkbenchError("TOOLPATH_LIMIT", f"所选工序合计最多 {MAX_STEPS} 个统一动作。")
                        arc = segment.arc
                        row = dict(type="arc" if arc else "line", motion="cut",
                                   start_mm=[*segment.start, z], end_mm=[*segment.end, z], **source)
                        if arc is not None:
                            row.update(center_mm=[*arc.center, z], radius_mm=arc.radius,
                                       start_angle_deg=arc.start % 360, sweep_deg=arc.sweep)
                        yield row
                else:
                    if motion not in ("travel", "approach", "retract", "drill"):
                        raise WorkbenchError("UNSUPPORTED_TOOLPATH_SOURCE", "离线预览里有未知动作。")
                    count += 1
                    if count > remaining:
                        raise WorkbenchError("TOOLPATH_LIMIT", f"所选工序合计最多 {MAX_STEPS} 个统一动作。")
                    yield dict(type="line", motion="connect" if motion == "travel" else motion,
                               start_mm=item["from_mm"], end_mm=item["to_mm"], **source)


def from_previews(records):
    """Adapt (operation id, entity IDs, declared S13 setup, existing preview) in supplied order."""
    rows = []
    remaining = MAX_STEPS
    for operation_id, entities, setup, preview in records:
        if len(rows) >= MAX_OPERATIONS:
            raise WorkbenchError("TOOLPATH_LIMIT", "工序数量过多，请减少选区。")
        steps = list(_steps(preview, remaining))
        remaining -= len(steps)
        rows.append({"operation_id": operation_id, "tool": setup["tool"], "frame": setup["frame"],
                     "source": {"kind": "computed_offline_preview", "record_id": operation_id,
                                "entity_ids": list(entities), "parameter_sources": setup["sources"]},
                     "steps": steps})
    return parse_toolpath({"schema_version": VERSION, "scope": SCOPE, "units": "mm", "operations": rows})
