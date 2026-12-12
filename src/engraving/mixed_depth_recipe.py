"""Versioned parameters for offline review of one identified mixed trace."""

from decimal import Decimal
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path, PureWindowsPath
from re import fullmatch

from .document import WorkbenchError
from .geometry import Polyline
from .jdp_rounded_evidence import _snapshot
from .line_depth_profile import MAX_DEPTH_ANCHORS, MAX_GEOMETRY_MM
from .part_measurements import MAX_ENTITY_ID_LENGTH
from .storage import _atomic_write


SUFFIX = ".mixed-depth-recipe.json"
MAX_BYTES = 8 * 1024
FORMAT = "engraving-workbench-mixed-depth-recipe"
SCOPE = "offline_mixed_trace_depth_recipe_only"
VERSION = 1
_FIELDS = {"format", "scope", "schema_version", "units", "entity_id", "geometry_sha256",
           "work_origin_mm", "anchors"}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise WorkbenchError("INVALID_DEPTH_RECIPE", message)


def _json(data: dict) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def geometry_sha256(geometry) -> str:
    # Include all vertices and their original order and bulges. Do not use
    # bounds, a chord length or a rotation/reversal-invariant fingerprint.
    if not isinstance(geometry, Polyline) or geometry.closed or len(geometry.vertices) != 4:
        raise WorkbenchError("DEPTH_RECIPE_SOURCE_MISMATCH", "当前对象不是配方绑定的开放四顶点图形。")

    def exact(n: float) -> str:
        return float(n if n else 0).hex()

    payload = {"format": "ordered-xy-bulge-binary64-v1", "closed": False,
               "vertices": [[exact(v.x), exact(v.y), exact(v.bulge)] for v in geometry.vertices]}
    return sha256(_json(payload).encode("utf-8")).hexdigest()


def _filename(workspace: Path, name: str) -> Path:
    if (type(name) is not str or not 1 <= len(name) <= 120 or not name.isprintable()
            or any(c in name for c in '/\\:<>"|?*') or name.strip() != name
            or PureWindowsPath(name).is_reserved()):
        raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "配方须使用工作区内的普通文件名，不含目录。")
    if not name.endswith(SUFFIX) or not name[:-len(SUFFIX)].strip(". "):
        raise WorkbenchError("INVALID_FILE", f"配方文件名必须以 {SUFFIX} 结尾。")
    path = workspace / name
    if path.is_symlink() or path.is_junction():
        raise WorkbenchError("INVALID_FILE", "不通过链接读取或保存深度配方。")
    return path


def _id_ok(value: object) -> bool:
    return (type(value) is str and 1 <= len(value) <= MAX_ENTITY_ID_LENGTH and value.isprintable()
            and value == value.strip())


def _sha_ok(value: object) -> bool:
    return type(value) is str and fullmatch(r"[a-fA-F0-9]{64}", value) is not None


def _parse(raw: bytes) -> dict:
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            _require(key not in obj, "配方 JSON 不接受重复字段。")
            obj[key] = value
        return obj

    def integer(token: str) -> int:
        _require(len(token) <= 64, "配方整数过长。")
        return int(token)

    def decimal(token: str) -> Decimal:
        _require(len(token) <= 64, "配方数字过长。")
        return Decimal(token)

    def reject_constant(_):
        raise WorkbenchError("INVALID_DEPTH_RECIPE", "配方不接受 NaN 或无穷值。")

    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_constant,
                          parse_int=integer, parse_float=decimal)
    except (ValueError, ArithmeticError, RecursionError) as error:
        raise WorkbenchError("INVALID_DEPTH_RECIPE", "配方必须为有效 UTF-8 JSON。") from error

    _require(type(data) is dict and data.keys() == _FIELDS, "配方缺少字段或含未知字段。")
    if type(data["schema_version"]) is not int or data["schema_version"] != VERSION:
        raise WorkbenchError("UNSUPPORTED_DEPTH_RECIPE_VERSION", "只支持离线深度配方版本 1。")
    _require((data["format"], data["scope"], data["units"]) == (FORMAT, SCOPE, "mm"),
             "配方格式、单位或离线范围错误。")
    _require(_id_ok(data["entity_id"]), "配方的稳定对象 ID 不合法。")
    value = data["geometry_sha256"]
    _require(_sha_ok(value) and value == value.lower(), "配方几何摘要必须是 64 位小写十六进制。")

    def number(value, lower, upper) -> float:
        _require(type(value) in (int, Decimal) and lower <= value <= upper, "配方数值越界或类型错误。")
        rounded = float(value)
        _require(isfinite(rounded) and Decimal(str(rounded)) == value, "配方数值无法无歧义读回。")
        return rounded if rounded else 0.0

    origin, anchors = data["work_origin_mm"], data["anchors"]
    _require(type(origin) is list and len(origin) == 2, "配方工件原点必须是两个毫米坐标。")
    _require(type(anchors) is list and 2 <= len(anchors) <= MAX_DEPTH_ANCHORS, "配方深度锚点数量不合法。")
    data["work_origin_mm"] = [number(v, -MAX_GEOMETRY_MM, MAX_GEOMETRY_MM) for v in origin]
    rows = []
    for row in anchors:
        _require(type(row) is dict and row.keys() == {"fraction", "depth_mm"}, "深度锚点字段错误。")
        rows.append({"fraction": number(row["fraction"], 0, 1),
                     "depth_mm": number(row["depth_mm"], 0, MAX_GEOMETRY_MM)})
    fractions = [r["fraction"] for r in rows]
    _require(fractions[0] == 0 and fractions[-1] == 1
             and all(a < b for a, b in zip(fractions, fractions[1:])), "配方比例须从 0 至 1 严格递增。")
    data["anchors"] = rows
    return data


def write_recipe(workspace: Path, output_path: str, report: dict, geometry) -> dict:
    path = _filename(workspace, output_path)
    recipe = {"format": FORMAT, "scope": SCOPE, "schema_version": VERSION, "units": "mm",
              "entity_id": report["entity_id"], "geometry_sha256": geometry_sha256(geometry),
              "work_origin_mm": report["work_origin_mm"],
              "anchors": [{"fraction": a["fraction"], "depth_mm": a["depth_mm"]} for a in report["anchors"]]}
    _require(_id_ok(recipe["entity_id"]), "来源图形的稳定 ID 不合法，未写入。")
    payload = _json(recipe) + "\n"
    raw = payload.encode("utf-8")
    _require(len(raw) <= MAX_BYTES, "配方超过 8 KiB，未写入。")

    def verify(temporary: Path) -> None:
        if temporary.read_bytes() != raw:
            raise WorkbenchError("IO_ERROR", "深度配方落盘与预期不符。")

    size = _atomic_write(path, lambda stream: stream.write(payload), verify=verify)
    return {"scope": SCOPE, "schema_version": VERSION, "filename": path.name, "units": "mm",
            "document_id": report["document_id"], "revision": report["revision"], "entity_id": recipe["entity_id"],
            "geometry_sha256": recipe["geometry_sha256"], "recipe_sha256": sha256(raw).hexdigest(),
            "bytes_written": size, "anchor_count": len(recipe["anchors"]), "machine_acceptance": "not_assessed"}


def read_recipe(workspace: Path, name: str, expected_sha256: str | None):
    path = _filename(workspace, name)
    if expected_sha256 is not None and not _sha_ok(expected_sha256):
        raise WorkbenchError("INVALID_ARGUMENT", "预期配方摘要必须是 64 位十六进制。")
    try:
        snapshot = _snapshot(workspace, path, MAX_BYTES)
        if snapshot.resolved != path:
            raise WorkbenchError("INVALID_FILE", "不通过链接读取深度配方。")
    except WorkbenchError as error:
        if error.code == "FILE_NOT_FOUND":
            raise WorkbenchError("FILE_NOT_FOUND", "找不到深度配方。") from error
        if error.code == "REFERENCE_FILE_CHANGED":
            raise WorkbenchError("DEPTH_RECIPE_FILE_CHANGED", "读取期间深度配方已改变。") from error
        raise
    digest = sha256(snapshot.data).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256.lower():
        raise WorkbenchError("DEPTH_RECIPE_SHA_MISMATCH", "配方文件与预期摘要不符。")
    return _parse(snapshot.data), digest, snapshot


def finish_read(workspace: Path, snapshot) -> None:
    try:
        snapshot.check_current(workspace)
    except WorkbenchError as error:
        raise WorkbenchError("DEPTH_RECIPE_FILE_CHANGED", "核对期间深度配方已改变。") from error
