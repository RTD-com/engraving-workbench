"""Offline slanted concave pocket from an explicitly directed native LINE loop."""

from dataclasses import replace
from fractions import Fraction
from itertools import zip_longest

from . import cam, convex_line_contour_toolpath, machining_setup, pocket_slanted, toolpath_model, toolpath_preview
from .document import WorkbenchError
from .geometry import Line, Polyline, Vertex, bounds_of

MODE = pocket_slanted.MODE
SCOPE = "offline_split_slanted_line_region_toolpath"
VERIFICATION = "exact_split_slanted_finite_edge_clearance"
_SETTINGS = {"mode", "work_origin_mm", "tool_diameter_mm", "stepover_mm", "depth_mm",
             "max_stepdown_mm", "safety_z_mm", "stock_bounds_mm"}


def normalize(spec, setup):
    if (type(spec) is not dict or spec.get("mode") != MODE or not _SETTINGS <= spec.keys()
            or set(spec) - _SETTINGS - {"compensation"}):
        raise WorkbenchError("INVALID_ARGUMENT", "须明确提供无岛斜凹区的工件坐标、刀具、步距、层深及虚拟安全 Z。")
    parameters = cam.parameters(spec)
    try:
        declaration = machining_setup.normalize(setup, parameters, allow_offline_trial=True)
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_MACHINING_SETUP", str(error)) from error
    if declaration["tool"]["kind"] != "flat_end":
        raise WorkbenchError("UNSUPPORTED_TOOLPATH_TOOL", "分散原线斜凹区仅支持明确声明的平底刀。")
    if parameters["depth_mm"] >= declaration["stock"]["thickness_mm"]:
        raise WorkbenchError("INVALID_CONTOUR_DEPTH", "无岛清料深度须小于声明料厚，不允许切穿。")
    return parameters, declaration


def order(edges):
    if type(edges) is not list or not 4 <= len(edges) <= 16:
        raise WorkbenchError("INVALID_ARGUMENT", "须明确指定 4 至 16 条互异的原生 LINE 和方向。")
    return convex_line_contour_toolpath.order(edges)


def _directed_ring(entities, ordered):
    directed = []
    for entity, (key, reverse) in zip(entities, ordered, strict=True):
        geom = entity.geometry
        if entity.id != key or not isinstance(geom, Line):
            raise WorkbenchError("INVALID_SPLIT_SLANTED_POCKET_SOURCE", f"对象 {key} 不是该位置要求的原生 LINE。")
        directed.append((geom.end, geom.start) if reverse else (geom.start, geom.end))
    if any(a == b or b != directed[(i+1) % len(directed)][0] for i, (a, b) in enumerate(directed)):
        raise WorkbenchError("INVALID_SPLIT_SLANTED_LINE_CHAIN", "原线定向后必须严格首尾闭合，不吸附、不补缝。")
    return tuple(directed)


def preview(entities, ordered, parameters):
    directed = _directed_ring(entities, ordered)
    # An ephemeral scanner input only. No insert, join, source replacement or
    # document edits. Each temporary edge is exactly one enumerated original LINE.
    border = replace(entities[0], geometry=Polyline(tuple(Vertex(*a) for a, _ in directed), True))
    origin, stock = parameters["work_origin_mm"], parameters["stock_bounds_mm"]
    _, rows = pocket_slanted.raster_lines(
        [border], parameters["tool_diameter_mm"]/2, parameters["stepover_mm"], tuple(origin), stock,
    )
    coords = []
    witnesses = []
    for i, line in rows:
        # Shared scanner has checked whole finite segments in exact reconstructed
        # and actually round-tripped drawing coordinates. The rectangular stock
        # independently bounds every emitted work-space centreline.
        if any(not (stock[0] <= x <= stock[2] and stock[1] <= y <= stock[3])
               for x, y in (line.start, line.end)):
            raise WorkbenchError("OUT_OF_BOUNDS", "坐标转换后的实际刀心超出声明毛坯框。")
        witnesses.append({"scan_row": i, "start_work_xy_mm": list(line.start), "end_work_xy_mm": list(line.end)})
        coords.append(({"entity_id": entities[0].id, "scan_row": i, "role": "pocket_scan", "closed": False,
                        "nesting_depth": None}, line, "inside", bounds_of(line)))
    depths = tuple(toolpath_preview.split_contour_depths(
        parameters, precision_code="SPLIT_SLANTED_POCKET_PRECISION", label="斜凹区域",
    ))
    area2 = sum(Fraction(a[0])*Fraction(b[1]) - Fraction(a[1])*Fraction(b[0]) for a, b in directed)
    result = cam._finish_preview(coords, parameters, VERIFICATION, depths=depths)
    return result, {
        "verification": VERIFICATION, "scanline_axis": "work_x",
        "cutter_clearance_proof": "finite_original_edges_in_work_and_roundtrip_frames",
        "outer_geometry_hash": cam.geometry_fingerprint(entities),
        "outer_winding": "counterclockwise" if area2 > 0 else "clockwise",
        "scan_rows": witnesses, "row_count": len(witnesses), "depths_mm": list(depths),
        "coverage_verified": False, "residual_material_possible": True,
        "machine_ready": False, "toolpath_exportable": False, "writes_files": False,
    }


def verify_packaged(operation, evidence, ids, safe_z):
    def expected():
        last = None
        for layer, depth in enumerate(evidence["depths_mm"]):
            for row in evidence["scan_rows"]:
                start, end = row["start_work_xy_mm"], row["end_work_xy_mm"]
                ref = (layer, row["scan_row"])
                if last is not None and last != start:
                    yield "connect", (*last, safe_z), (*start, safe_z), ref
                yield "approach", (*start, safe_z), (*start, depth), ref
                yield "cut", (*start, depth), (*end, depth), ref
                yield "retract", (*end, depth), (*end, safe_z), ref
                last = end

    if operation.source.entity_ids != tuple(ids) or not evidence["scan_rows"] or not evidence["depths_mm"]:
        raise WorkbenchError("INVALID_TOOLPATH", "斜凹试算未绑定所有原线及扫描证据。")
    for motion, witness in zip_longest(operation.steps, expected()):
        if (type(motion) is not toolpath_model.Motion or motion.arc is not None or motion.entity_id != ids[0]
                or motion.path_closed is not False or (motion.motion, motion.start, motion.end, motion.path_ref) != witness):
            raise WorkbenchError("INVALID_TOOLPATH", "斜凹试算的实际切段或虚拟安全动作与扫描证据不一致。")
