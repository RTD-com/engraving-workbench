"""Read and validate a bounded offline audit artifact without opening its project."""

from hashlib import sha256
import json
from math import cos, dist, fsum, hypot, isclose, isfinite, radians, sin, ulp
from pathlib import Path
import re

from .cam_audit import MAX_REPORT_ROWS
from .document import WorkbenchError
from .storage import MAX_AUDIT_REPORT_BYTES, validate_cam_audit_filename

_DIGEST = re.compile(r"[0-9a-fA-F]{64}")
_DOCUMENT_ID = re.compile(r"[0-9a-f]{32}")


_ARC_ROUNDING_FLOOR_MM = 1e-9
_ARC_ROUNDING_CEILING_MM = 1e-5


def _require(condition, where: str, reason: str) -> None:
    if not condition:
        raise WorkbenchError("INVALID_AUDIT_REPORT", f"{where}：{reason}")


def _fields(row, names: str, where: str) -> None:
    _require(type(row) is dict and row.keys() == set(names.split()), where, "字段不符合版本 1。")


def _num(value, where: str) -> float:
    try:
        if type(value) in (int, float) and isfinite(value):
            return float(value)
    except OverflowError:
        pass
    raise WorkbenchError("INVALID_AUDIT_REPORT", f"{where}：需要有限数字。")


def _vector(value, n: int, where: str) -> tuple[float, ...]:
    _require(type(value) is list and len(value) == n, where, f"需要 {n} 个坐标或边界值。")
    return tuple(_num(x, where) for x in value)


def _index(value, expected: int, where: str) -> None:
    _require(type(value) is int and value == expected, where, f"索引或计数必须等于 {expected}。")


def _parse_pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("报告含重复 JSON 键。")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("报告含非有限 JSON 数字。")


def _stock_sweep(data, where):
    _fields(data, "basis status cutter_radius_mm tolerance_mm stock_bounds_mm swept_bounds_mm edge_margins_mm", where)
    _require(data["basis"] == "ideal_circular_xy_cut_only"
             and data["status"] in ("inside", "at_boundary", "overhang"), where, "扫掠声明无效。")
    _require(_num(data["cutter_radius_mm"], where) > 0 and _num(data["tolerance_mm"], where) > 0,
             where, "扫掠半径或容差无效。")
    l, b, r, t = _vector(data["stock_bounds_mm"], 4, where)
    x, y, a, high = _vector(data["swept_bounds_mm"], 4, where)
    _require(l < r and b < t and x <= a and y <= high, where, "边界范围无效。")
    margins = data["edge_margins_mm"]
    _fields(margins, "left bottom right top", where)
    for margin in margins.values():
        if margin is not None:
            _num(margin, where)


def _check_arc_geometry(a, b, center, radius: float, sweep: float, where: str) -> None:
    # Budget for subtracting quantized world coordinates, hypot, and the
    # products/sums of a rotation. Cap it instead of accepting coarse input.
    rounding = max(_ARC_ROUNDING_FLOOR_MM, 16 * max(ulp(value) for value in
                                                   (*a[:2], *b[:2], *center[:2], radius)))
    start = (a[0] - center[0], a[1] - center[1])
    end = (b[0] - center[0], b[1] - center[1])
    angle = radians(sweep)
    full = abs(sweep) == 360
    # Previously valid closed profiles at a far origin need not be rejected
    # merely because a worst-case world ULP overestimates the actual error.
    # Assess the actual relative vectors, but never enlarge the tolerance.
    rounding = min(rounding, _ARC_ROUNDING_CEILING_MM, radius / 4)
    _require(full or start != end, where, "非整周圆弧端点重合。")
    _require(abs(hypot(*start) - radius) <= rounding and abs(hypot(*end) - radius) <= rounding,
             where, "首末端到圆心的距离与声明半径不符。")
    c, s = cos(angle), sin(angle)
    rotated = start if full else (start[0] * c - start[1] * s, start[0] * s + start[1] * c)
    _require(dist(rotated, end) <= rounding, where, "按带符号扫角旋转不能到达所写末端。")


def _read_path(path, path_index, mode, z, previous, safe_z, where):
    _fields(path, "path_index entity_id role closed side cut_length_mm stock_sweep total_rows rows", where)
    _index(path["path_index"], path_index, where)
    _require(type(path["entity_id"]) is str and path["entity_id"], where, "图元 ID 无效。")
    _require(type(path["closed"]) is bool and path["side"] in ("none", "inside", "outside"), where, "路径标记无效。")
    _require((path["closed"] and path["role"] in ("hole", "outer")) if mode == "closed_profile"
             else (path["role"] == "centerline" and path["side"] == "none"), where, "路径角色或补偿方向与模式不一致。")
    _stock_sweep(path["stock_sweep"], where + ".stock_sweep")

    rows = path["rows"]
    _require(type(rows) is list and len(rows) >= 3, where, "动作缺失。")
    has_travel = isinstance(rows[0], dict) and rows[0].get("motion") == "travel"
    _require(not has_travel or (previous is not None and len(rows) >= 4), where, "空移动作位置无效。")
    _index(path["total_rows"], len(rows), where)
    cut_lengths = []
    first_cut, last_cut = None, None
    for i, row in enumerate(rows):
        location = f"{where}.rows[{i}]"
        expected_motion = ("travel" if has_travel and i == 0 else
                           "approach" if i == int(has_travel) else
                           "retract" if i == len(rows) - 1 else "cut")
        is_arc = isinstance(row, dict) and row.get("geometry") == "arc"
        fields = "row_index motion geometry start_mm end_mm"
        _fields(row, fields + (" center_mm radius_mm sweep_deg" if is_arc else ""), location)
        _index(row["row_index"], i, location)
        _require(row["motion"] == expected_motion and
                 (expected_motion == "cut" if is_arc else row["geometry"] == "line"), location, "动作或几何类型无效。")
        a, b = (_vector(row[key], 3, location) for key in ("start_mm", "end_mm"))
        _require(previous is None or a == previous, location, "与上一动作的末点不连续。")
        previous = b
        if expected_motion == "travel":
            _require(a[:2] != b[:2] and a[2] == b[2] == safe_z, location, "空移与前面的安全平面不一致或没有位移。")
        elif expected_motion == "approach":
            if safe_z is None:
                safe_z = a[2]
            _require(a[:2] == b[:2] and a[2] == safe_z > 0 and b[2] == z, location, "下刀不匹配预览深度。")
        elif expected_motion == "retract":
            _require(a[:2] == b[:2] and a[2] == z and b[2] == safe_z, location, "退刀不匹配预览深度。")
        else:
            _require(a[2] == b[2] == z, location, "切削动作深度无效。")
            if first_cut is None:
                first_cut = a
            last_cut = b
            if is_arc:
                center = _vector(row["center_mm"], 3, location)
                radius = _num(row["radius_mm"], location)
                sweep = _num(row["sweep_deg"], location)
                _require(center[2] == z and radius > 0 and 0 < abs(sweep) <= 360, location, "圆弧字段无效。")
                if mode == "closed_profile":
                    _check_arc_geometry(a, b, center, radius, sweep, location)
                cut_lengths.append(radius * radians(abs(sweep)))
            else:
                cut_lengths.append(dist(a, b))
    _require(not path["closed"] or first_cut == last_cut, where, "闭合路径的切削首尾坐标不同。")
    try:
        length = fsum(cut_lengths)
    except OverflowError:
        length = float("inf")
    recorded = _num(path["cut_length_mm"], where)
    _require(isfinite(length) and length > 0 and recorded > 0
             and isclose(length, recorded, rel_tol=1e-9, abs_tol=1e-8), where, "切削长度与线段和圆弧不一致。")
    return previous, safe_z


def _summary(report) -> dict:
    _fields(report, "schema_version scope units document_id revision plan_hash mode work_origin_mm row_count levels", "报告")
    _index(report["schema_version"], 1, "版本")
    _require(report["scope"] == "offline_preview_only" and report["units"] == "mm", "报告", "只接受毫米离线审核报告。")
    _require(type(report["document_id"]) is str and _DOCUMENT_ID.fullmatch(report["document_id"]), "报告", "文档 ID 无效。")
    _require(type(report["plan_hash"]) is str and _DIGEST.fullmatch(report["plan_hash"]), "报告", "预览哈希无效。")
    _require(type(report["revision"]) is int and report["revision"] >= 0, "报告", "修订号无效。")
    _require(type(report["row_count"]) is int and report["row_count"] > 0, "报告", "动作计数无效。")
    if report["row_count"] > MAX_REPORT_ROWS:
        raise WorkbenchError("AUDIT_REPORT_LIMIT", "审核报告动作超过上限。")
    _vector(report["work_origin_mm"], 2, "工件原点")
    mode = report["mode"]
    _require(mode in ("on_line", "closed_profile"), "报告", "刀路模式无效。")
    levels = report["levels"]
    _require(type(levels) is list and levels, "报告", "缺少深度层。")
    rows, path_count = 0, 0
    signature = None
    previous, safe_z, prior_z = None, None, 0
    for level_index, level in enumerate(levels):
        label = f"levels[{level_index}]"
        _fields(level, "level_index z_mm paths", label)
        _index(level["level_index"], level_index, label)
        z = _num(level["z_mm"], label)
        _require(z < prior_z, label, "深度层必须从零以下按顺序递深。")
        prior_z = z
        paths = level["paths"]
        _require(type(paths) is list and paths, label, "该层缺少路径。")
        entries = []
        ids = set()
        for path_index, path in enumerate(paths):
            where = f"{label}.paths[{path_index}]"
            _require(type(path) is dict and type(path.get("rows")) is list, where, "缺少动作列表。")
            rows += len(path["rows"])
            if rows > MAX_REPORT_ROWS:
                raise WorkbenchError("AUDIT_REPORT_LIMIT", "审核报告动作超过上限。")
            previous, safe_z = _read_path(path, path_index, mode, z, previous, safe_z, where)
            identifier = path["entity_id"]
            _require(identifier not in ids, where, "同一深度层重复图元路径。")
            ids.add(identifier)
            # Compare cut ordinals only. Later levels may start with a travel.
            arcs = ()
            if mode == "closed_profile":
                cuts = (row for row in path["rows"] if row["motion"] == "cut")
                arcs = tuple((i, row["start_mm"][:2], row["end_mm"][:2], row["center_mm"][:2],
                              row["radius_mm"], row["sweep_deg"])
                             for i, row in enumerate(cuts) if row["geometry"] == "arc")
            entries.append((identifier, path["role"], path["closed"], path["side"], arcs))
            path_count += 1
        if signature is None:
            signature = entries
        _require(entries == signature, label, "路径顺序、角色或圆弧与第一层不一致。")
    _index(report["row_count"], rows, "报告动作计数")
    return {"schema_version": 1, "scope": report["scope"], "units": report["units"],
            "mode": mode, "plan_hash": report["plan_hash"], "row_count": rows,
            "level_count": len(levels), "path_count": path_count}


def verify_report(path: Path, expected_sha256: str | None = None) -> dict:
    """Read only; a missing digest never implies integrity or machining validity."""
    validate_cam_audit_filename(path)
    if expected_sha256 is not None and (not isinstance(expected_sha256, str)
                                        or not _DIGEST.fullmatch(expected_sha256)):
        raise WorkbenchError("INVALID_ARGUMENT", "SHA-256 应为完整的 64 位十六进制字符串。")
    if not path.is_file():
        raise WorkbenchError("FILE_NOT_FOUND", f"找不到审核报告 {path.name}。")
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_AUDIT_REPORT_BYTES + 1)
    except OSError as exc:
        raise WorkbenchError("IO_ERROR", f"无法读取审核报告 {path.name}。") from exc
    if len(raw) > MAX_AUDIT_REPORT_BYTES:
        raise WorkbenchError("AUDIT_REPORT_LIMIT", "审核报告文件超过 8 MiB。")
    try:
        report = json.loads(raw.decode("utf-8"), object_pairs_hook=_parse_pairs, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise WorkbenchError("INVALID_AUDIT_REPORT", "不是有效的版本 1 UTF-8 JSON 审核报告。") from exc
    summary = _summary(report)
    digest = sha256(raw).hexdigest()
    return {**summary, "bytes_read": len(raw), "sha256": digest,
            "sha256_matches": None if expected_sha256 is None else expected_sha256.lower() == digest}
