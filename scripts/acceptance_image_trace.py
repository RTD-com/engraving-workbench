"""Measure image trace against independent geometry and verify R12/JDP readback."""

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import file_digest
import json
from math import ceil
from pathlib import Path
import re

import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF

from acceptance_drawing_lines import write_report
from engraving.commands import Commands
from engraving.document import Drawing, WorkbenchError
from engraving.geometry import (
    Geometry, Polyline, Vertex, bounds_of, geometry_dict, geometry_from_dict, geometry_type,
)
from engraving.image_trace import TraceSettings, trace_centerlines
from engraving.jdp import read_jdp
from engraving.raster import build_calibration, load_raster
from engraving.segments import is_closed, segments_of
from engraving.storage import read_dxf, read_project
from engraving.trace_session import fit_reviewed_paths, measure_check


INTERCHANGE_MM = 0.01


@dataclass(frozen=True)
class Shape:
    id: str
    geometry: Geometry
    label: str = ""


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def sample(edges, interval):
    for edge in edges:
        steps = max(8, min(512, ceil(edge.length / interval)))
        yield from (edge.at(index / steps) for index in range(steps))
    yield edges[-1].end


def nearest(points, target):
    """Project samples onto exact planar segments, as in the drawing-lines check."""
    linear = tuple(edge for edge in target if edge.arc is None)
    curved = tuple(edge for edge in target if edge.arc is not None)
    distances = np.full(len(points), np.inf)
    if linear:
        start = np.asarray([edge.start for edge in linear])
        delta = np.asarray([edge.end for edge in linear]) - start
        denominator = (delta * delta).sum(axis=1)
        # Bound the temporary arrays even for long raw skeleton paths.
        batch = max(1, min(512, 131072 // len(linear)))
        for offset in range(0, len(points), batch):
            local = points[offset:offset + batch, None, :] - start
            position = np.clip((local * delta).sum(axis=2) / denominator, 0, 1)
            residual = local - position[..., None] * delta
            distances[offset:offset + batch] = (residual * residual).sum(axis=2).min(axis=1)
    for edge in curved:
        projections = np.asarray([edge.at(edge.closest_parameter(tuple(point))) for point in points])
        distances = np.minimum(distances, ((points - projections) ** 2).sum(axis=1))
    return np.sqrt(distances)


def deviation(expected, actual, interval):
    a, b = segments_of(expected), segments_of(actual)
    worst = (0., a[0].start, "reference_to_result")
    for source, target, direction in ((a, b, "reference_to_result"), (b, a, "result_to_reference")):
        points = np.asarray(tuple(sample(source, interval)))
        distances = nearest(points, target)
        index = int(distances.argmax())
        worst = max(worst, (float(distances[index]), tuple(points[index]), direction))
    return worst


def closed_orientation(geometry):
    if not isinstance(geometry, Polyline) or not geometry.closed:
        return None
    points = tuple(sample(segments_of(geometry), 0.25))
    area_twice = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:]))
    return "ccw" if area_twice > 0 else "cw" if area_twice < 0 else "degenerate"


def compare(expected, actual, gate, interval, *, check_labels=False, check_orientation=False):
    expected_bounds = [bounds_of(item.geometry).as_dict() for item in expected]
    actual_bounds = [bounds_of(item.geometry).as_dict() for item in actual]
    pairs = []
    for i, first in enumerate(expected):
        for j, second in enumerate(actual):
            if max(abs(expected_bounds[i][key] - actual_bounds[j][key])
                   for key in expected_bounds[i]) <= gate:
                pairs.append((deviation(first.geometry, second.geometry, interval), i, j))
    available_expected = set(range(len(expected)))
    available_actual = set(range(len(actual)))
    rows = []
    max_by_label = {}
    for (error, location, direction), i, j in sorted(pairs):
        if i not in available_expected or j not in available_actual:
            continue
        available_expected.remove(i)
        available_actual.remove(j)
        first, second = expected[i], actual[j]
        max_by_label[first.label] = max(error, max_by_label.get(first.label, 0))
        reference_orientation = closed_orientation(first.geometry)
        actual_orientation = closed_orientation(second.geometry)
        rows.append({"expected": first.id, "actual": second.id, "max_sampled_error_mm": error,
                     "worst_location_mm": location, "direction": direction,
                     "reference_kind": geometry_type(first.geometry), "result_kind": geometry_type(second.geometry),
                     "reference_closed": is_closed(first.geometry), "result_closed": is_closed(second.geometry),
                     "reference_label": first.label, "result_label": second.label,
                     "reference_orientation": reference_orientation, "result_orientation": actual_orientation})
    success = bool(expected) and not available_expected and not available_actual and all(
        row["reference_closed"] == row["result_closed"]
        and (not check_labels or row["reference_label"].casefold() == row["result_label"].casefold())
        and (not check_orientation or row["reference_orientation"] == row["result_orientation"])
        for row in rows
    )
    return {"matched_entities": len(rows), "max_sampled_error_mm": max(
                (row["max_sampled_error_mm"] for row in rows), default=None),
            "max_by_label_mm": max_by_label,
            "unmatched_expected": [expected[index].id for index in sorted(available_expected)],
            "unmatched_actual": [actual[index].id for index in sorted(available_actual)],
            "shape_and_topology_match": success, "rows": rows}


def within(report, limit, role_limits=None):
    role_limits = role_limits or {}
    return report["shape_and_topology_match"] and all(
        error <= role_limits.get(role, limit) for role, error in report["max_by_label_mm"].items()
    ) and report["max_sampled_error_mm"] <= limit


def drawing_shapes(drawing):
    return tuple(Shape(str(index), entity.geometry, entity.layer)
                 for index, entity in enumerate(drawing.entities, 1))


def counts(shapes):
    return {"entities": len(shapes), "closed": sum(is_closed(item.geometry) for item in shapes),
            "layers": dict(Counter(item.label for item in shapes)),
            "kinds": dict(Counter(geometry_type(item.geometry) for item in shapes))}


def exchange(expected, actual):
    return compare(drawing_shapes(expected), drawing_shapes(actual), 0.04, 0.04,
                   check_labels=True, check_orientation=True)


def overlay(source, raw, fitted, calibration, path):
    image = QImage(source.rgba, source.width, source.height, QImage.Format.Format_RGBA8888).copy()
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    for shapes, color, width in ((raw, "#2777de", 0.85), (fitted, "#e24532", 0.65)):
        painter.setPen(QPen(QColor(color), width))
        for shape in shapes:
            points = [calibration.to_pixel(world) for world in sample(
                segments_of(shape.geometry), calibration.mm_per_px * 2)]
            painter.drawPolyline(QPolygonF([QPointF(x + 0.5, y + 0.5) for x, y in points]))
    painter.end()
    if not image.save(str(path)):
        raise OSError(f"无法保存叠图 {path}")


def dimensions(specs, fit_report, fitted):
    matches = {row["expected"]: row["actual"] for row in fit_report["rows"]}
    shapes = {item.id: item.geometry for item in fitted}
    result = []
    for spec in specs:
        shape = shapes.get(matches.get(spec["path"]))
        if spec["axis"] not in ("width", "height"):
            raise ValueError(f"未知量测轴 {spec['axis']}")
        length = None if shape is None else getattr(bounds_of(shape), spec["axis"])
        result.append({**spec, "measured_mm": length,
                       "error_mm": None if length is None else abs(length - spec["length_mm"])})
    return result


def run_case(case, manifest, out):
    source_path = (manifest.parent / case["image"]).resolve()
    source = load_raster(source_path)
    image_size = (source.width, source.height)
    if "image_size_px" in case and image_size != tuple(case["image_size_px"]):
        raise ValueError(f"登记像素尺寸与原图不符 {image_size}")
    calibration = build_calibration(**case["calibration"], image_size=image_size)
    checks = [measure_check(calibration, check, image_size) for check in case.get("checks", ())]
    settings = dict(case.get("settings", {}))
    tolerance = settings.pop("tolerance_px", 0.85)
    if not np.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("tolerance_px 必须是正数")
    parameters = TraceSettings(**settings)
    traced = trace_centerlines(source, parameters)
    repeated = trace_centerlines(source, parameters)
    truth = tuple(Shape(spec["id"], geometry_from_dict(spec["kind"], spec["geometry"]), spec["role"])
                  for spec in case.get("paths", ()))
    if len({item.id for item in truth}) != len(truth) or {item.label for item in truth} - {"body", "annotation", "ignored"}:
        raise ValueError("参考路径 ID 必须唯一且角色有效")
    raw = tuple(Shape(path.id, Polyline(tuple(Vertex(*calibration.to_world(p)) for p in path.points_px),
                                       path.closed)) for path in traced.paths)
    raw = tuple(item for item in raw if segments_of(item.geometry))
    limit = case.get("max_error_mm")
    role_limits = case.get("role_error_limits_mm", {})
    pixel = calibration.mm_per_px
    if limit is not None and (not np.isfinite(limit) or limit <= 0):
        raise ValueError("max_error_mm 必须是正数")
    if any(role not in ("body", "annotation", "ignored") or not np.isfinite(value) or value <= 0
           for role, value in role_limits.items()):
        raise ValueError("role_error_limits_mm 的角色需有效，且上限必须是正数")
    extraction = compare(truth, raw, max(4 * pixel, 3 * (limit or pixel)), pixel)
    expected_roles = {item.id: item.label for item in truth}
    roles = dict.fromkeys((p.id for p in traced.paths), "ignored")
    roles.update((row["actual"], expected_roles[row["expected"]]) for row in extraction["rows"])
    reviewed = case.get("role_overrides", {})
    if not isinstance(reviewed, dict) or any(path not in roles or role not in ("body", "annotation", "ignored")
                                             for path, role in reviewed.items()):
        raise ValueError("人工归层需引用本次实际提取的路径和有效角色。")
    roles.update(reviewed)
    items, maximum_fit, p95_fit = fit_reviewed_paths(traced.paths, roles, calibration, tolerance, None)
    fitted = tuple(Shape(str(index), geometry, role) for index, (role, geometry) in enumerate(items, 1))
    repeat_items = fit_reviewed_paths(repeated.paths, roles, calibration, tolerance, None) if traced == repeated else None
    fit_report = compare(tuple(item for item in truth if item.label != "ignored"), fitted,
                         max(4 * pixel, 3 * (limit or pixel)), pixel, check_labels=True)
    measured_dimensions = dimensions(case.get("dimensions", ()), fit_report, fitted)
    overlay(source, raw, fitted, calibration, out / "叠图.png")
    write_report(out, "中心路径.json", {"paths": [asdict(path) for path in traced.paths],
                                     "roles": roles, "issues": [asdict(issue) for issue in traced.issues],
                                     "manual_connections": [],
                                     "fitted_geometry": [{"id": item.id, "role": item.label,
                                         "kind": geometry_type(item.geometry), "geometry": geometry_dict(item.geometry)}
                                         for item in fitted]})
    if items and any(role == "body" for role, _ in items):
        exports = save_exports(items, out)
    else:
        exports = {}
    diagnostic = case.get("mode") == "diagnostic"
    repeat_consistent = traced == repeated and (items, maximum_fit, p95_fit) == repeat_items
    passed = None if diagnostic else bool(
        limit and checks and truth and exports and repeat_consistent
        and within(extraction, limit, role_limits) and within(fit_report, limit, role_limits)
        and all(check["error_mm"] <= limit for check in checks)
        and all(row["error_mm"] is not None
                and row["error_mm"] <= min(limit, role_limits.get(expected_roles[row["path"]], limit))
                for row in measured_dimensions)
        and all(item["passed"] for item in exports.values())
    )
    reference = {**case, "image": str(source_path), "image_sha256": digest(source_path),
                 "image_size_px": image_size, "exports": exports}
    write_report(out, "reference.json", reference)
    report = {"id": case["id"], "group": case.get("group"), "passed": passed, "max_error_mm": limit,
              "role_error_limits_mm": role_limits,
              "image": str(source_path), "image_sha256": reference["image_sha256"], "image_size_px": image_size,
              "line_width_px": case.get("line_width_px"), "reference": "reference.json",
              "parameters": {**asdict(parameters), "resolved_threshold": traced.threshold, "tolerance_px": tolerance},
              "calibration": {**case["calibration"], "mm_per_px": pixel, "checks": checks},
              "overlay": "叠图.png", "paths_and_review": "中心路径.json",
              "extraction": extraction, "fitting": {"against_truth": fit_report, "max_internal_error_mm": maximum_fit,
                  "max_per_path_p95_mm": p95_fit, "counts": counts(fitted), "independent_dimensions": measured_dimensions},
              "repeat_consistent": repeat_consistent,
              "project": "分层工程.cad.json" if exports else None, "exports": exports}
    write_report(out, "量测.json", report)
    return report


def save_exports(items, out):
    commands = Commands()
    layers = commands.commit_image_trace(items, **commands.guard())["layer_names"]
    drawing = commands.document.drawing
    project = out / "分层工程.cad.json"
    commands.save_project_as(project, **commands.guard())
    if read_project(project) != drawing:
        raise ValueError("分层工程重读结果不一致")
    exports = {}
    for name, title, selected in (("body", "主体.dxf", [layers["body"]]),
                                  ("dual", "主体与标注.dxf", list(layers.values()))):
        path = out / title
        commands.export_dxf(path, layer_names=selected, **commands.guard())
        saved = read_dxf(path, "mm")
        expected = Drawing(drawing.layers, tuple(entity for entity in drawing.entities if entity.layer in selected))
        readback = exchange(expected, saved)
        exports[name] = {"file": title, "sha256": digest(path), "layer_names": selected,
                         "counts": counts(drawing_shapes(saved)), "workbench_r12_readback": readback,
                         "passed": within(readback, INTERCHANGE_MM)}
    return exports


def run_batch(manifest, out):
    cases = load_json(manifest)["cases"]
    ids = [case["id"] for case in cases]
    if not ids or len(set(ids)) != len(ids) or any(not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name) for name in ids):
        raise ValueError("试件 ID 需要唯一且仅使用小写字母、数字、下划线或连字符")
    rows = []
    for case in cases:
        folder = out / case["id"]
        folder.mkdir()
        try:
            result = run_case(case, manifest, folder)
        except (KeyError, TypeError, ValueError, OSError, WorkbenchError) as exc:
            result = {"id": case["id"], "group": case.get("group"), "passed": False, "error": str(exc)}
            write_report(folder, "量测.json", result)
        rows.append({key: result[key] for key in ("id", "group", "passed", "error") if key in result})
    success = all(row["passed"] is not False for row in rows)
    write_report(out, "汇总.json", {"manifest": str(manifest.resolve()), "passed": success, "cases": rows})
    print(json.dumps(rows, ensure_ascii=False))
    return success


def verify_readback(dxf, jdp, reference_path, out):
    reference = load_json(reference_path)
    dxf_hash = digest(dxf)
    match = next((name for name, data in reference["exports"].items() if data["sha256"] == dxf_hash), None)
    report = {"id": reference["id"], "reference": str(reference_path.resolve()), "export": match,
              "dxf": str(dxf.resolve()), "dxf_sha256": dxf_hash,
              "jdp": str(jdp.resolve()), "jdp_sha256": digest(jdp),
              "tolerance_mm": INTERCHANGE_MM}
    try:
        expected = read_dxf(dxf, "mm")
        actual = read_jdp(jdp, "mm")
    except WorkbenchError as exc:
        report.update(passed=False, error_code=exc.code, error=str(exc))
    else:
        comparison = exchange(expected, actual)
        report.update(dxf_counts=counts(drawing_shapes(expected)), jdp_counts=counts(drawing_shapes(actual)),
                      dxf_layers=[layer.as_dict() for layer in expected.layers],
                      jdp_layers=[layer.as_dict() for layer in actual.layers], geometry=comparison,
                      passed=match is not None and within(comparison, INTERCHANGE_MM))
    write_report(out, "原版回读.json", report)
    print(json.dumps({key: report[key] for key in ("id", "export", "passed")}, ensure_ascii=False))
    return report["passed"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--cases", type=Path, metavar="MANIFEST")
    modes.add_argument("--verify-readback", nargs=2, type=Path, metavar=("INPUT_DXF", "SAVED_JDP"))
    parser.add_argument("--reference", type=Path, metavar="CASE")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if bool(args.verify_readback) != bool(args.reference):
        parser.error("--reference 仅与 --verify-readback 一起使用，且为必填。")
    try:
        args.out.mkdir(parents=True, exist_ok=False)
        if args.verify_readback:
            success = verify_readback(*args.verify_readback, args.reference, args.out)
        else:
            success = run_batch(args.cases, args.out)
    except (KeyError, TypeError, ValueError, OSError, WorkbenchError) as exc:
        parser.exit(1, f"{exc}\n")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
