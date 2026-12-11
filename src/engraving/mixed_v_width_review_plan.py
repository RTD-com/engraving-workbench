"""Save only specifications bound to exact source geometry for offline rechecking."""

from decimal import Decimal
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path, PureWindowsPath
from stat import S_ISREG

from .document import WorkbenchError
from .jdp_rounded_evidence import _snapshot
from .line_depth_profile import MAX_DEPTH_ANCHORS
from .mixed_depth_recipe import _id_ok, _json, _sha_ok, geometry_sha256
from .mixed_v_groove_width_batch import MAX_WIDTH_BATCH_CASES
from .storage import _atomic_write


SUFFIX = ".v-width-review-plan.json"
MAX_BYTES = 32 * 1024
FORMAT = "engraving-workbench-v-width-review-plan"
SCOPE = "offline_independent_mixed_trace_v_width_review_plan_only"
VERSION = 1
FIELDS = {"format", "scope", "schema_version", "units", "work_origin_mm", "cone", "cases"}
CASE_FIELDS = {"entity_id", "geometry_sha256", "anchors", "span"}
CONE_FIELDS = {"tip_flat_diameter_mm", "included_angle_deg", "max_effective_diameter_mm"}
SPAN_FIELDS = {"start_fraction", "end_fraction", "target_width_mm", "tolerance_mm"}
ANCHOR_FIELDS = {"fraction", "depth_mm"}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise WorkbenchError("INVALID_V_WIDTH_REVIEW_PLAN", message)


def _filename(workspace: Path, name: str) -> Path:
    if (type(name) is not str or not 1 <= len(name) <= 120 or not name.isprintable()
            or name.strip() != name or any(c in name for c in '/\\:<>"|?*')
            or PureWindowsPath(name).is_reserved()):
        raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "只接受工作区根目录内的普通方案文件名。")
    if not name.endswith(SUFFIX) or not name[:-len(SUFFIX)].strip(". "):
        raise WorkbenchError("INVALID_FILE", f"方案文件名必须以 {SUFFIX} 结尾。")
    path = workspace / name
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not S_ISREG(info.st_mode) or path.is_symlink() or path.is_junction() or info.st_nlink != 1:
        raise WorkbenchError("INVALID_FILE", "方案必须为独立普通文件，不能是链接或目录。")
    return path


def _number(value: object) -> float:
    _require(type(value) in (int, Decimal), "方案中的参数必须为数字。")
    rounded = float(value)
    _require(isfinite(rounded) and Decimal(str(rounded)) == value, "方案数值无法无歧义读回。")
    return rounded if rounded else 0.0


def _numeric_fields(row: object, keys: set) -> dict:
    _require(type(row) is dict and row.keys() == keys, "方案中的数值组缺少字段或含未知字段。")
    return {key: _number(value) for key, value in row.items()}


def _parse(raw: bytes) -> dict:
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            _require(key not in obj, "方案 JSON 不接受重复字段。")
            obj[key] = value
        return obj

    def bounded(token, convert):
        _require(len(token) <= 64, "方案数值过长。")
        return convert(token)

    def reject_constant(_):
        raise WorkbenchError("INVALID_V_WIDTH_REVIEW_PLAN", "方案不接受 NaN 或无穷值。")

    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_constant,
                          parse_int=lambda token: bounded(token, int),
                          parse_float=lambda token: bounded(token, Decimal))
    except (ValueError, ArithmeticError, RecursionError) as error:
        raise WorkbenchError("INVALID_V_WIDTH_REVIEW_PLAN", "方案必须为有效 UTF-8 JSON。") from error

    _require(type(data) is dict and data.keys() == FIELDS, "方案缺少字段或含未知字段。")
    if type(data["schema_version"]) is not int or data["schema_version"] != VERSION:
        raise WorkbenchError("UNSUPPORTED_V_WIDTH_REVIEW_PLAN_VERSION", "只支持槽宽验收方案版本 1。")
    _require((data["format"], data["scope"], data["units"]) == (FORMAT, SCOPE, "mm"),
             "方案格式、单位或离线范围错误。")
    origin, cases = data["work_origin_mm"], data["cases"]
    _require(type(origin) is list and len(origin) == 2, "共用工件原点须为两个毫米坐标。")
    _require(type(cases) is list and 1 <= len(cases) <= MAX_WIDTH_BATCH_CASES, "方案须包含 1 至 8 条线稿。")
    data["work_origin_mm"] = [_number(n) for n in origin]
    data["cone"] = _numeric_fields(data["cone"], CONE_FIELDS)
    seen = set()
    for index, case in enumerate(cases, 1):
        try:
            _require(type(case) is dict and case.keys() == CASE_FIELDS, "线稿缺少字段或含未知字段。")
            entity_id, digest, knots = case["entity_id"], case["geometry_sha256"], case["anchors"]
            _require(_id_ok(entity_id) and entity_id not in seen, "稳定对象 ID 无效或重复。")
            _require(_sha_ok(digest) and digest == digest.lower(), "几何摘要须为 64 位小写十六进制。")
            _require(type(knots) is list and 2 <= len(knots) <= MAX_DEPTH_ANCHORS, "深度锚点数量不合法。")
            case["anchors"] = [_numeric_fields(row, ANCHOR_FIELDS) for row in knots]
            case["span"] = _numeric_fields(case["span"], SPAN_FIELDS)
            seen.add(entity_id)
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"第 {index} 条线稿：{error}") from error
    # Numeric bounds and geometric semantics are enforced by 102 at replay.
    return data


def bind_geometry(cases: list[dict], geometry_of) -> list[str]:
    bindings = []
    for index, case in enumerate(cases, 1):
        entity_id = case["entity_id"]
        _require(_id_ok(entity_id), f"第 {index} 条线稿：稳定对象 ID 不合法。")
        try:
            digest = geometry_sha256(geometry_of(entity_id))
        except WorkbenchError as error:
            if error.code not in {"UNKNOWN_ENTITY", "DEPTH_RECIPE_SOURCE_MISMATCH"}:
                raise
            raise WorkbenchError("V_WIDTH_REVIEW_PLAN_SOURCE_MISMATCH",
                                 f"第 {index} 条线稿：绑定对象不存在或已更换类型。") from error
        if "geometry_sha256" in case and digest != case["geometry_sha256"]:
            raise WorkbenchError("V_WIDTH_REVIEW_PLAN_SOURCE_MISMATCH",
                                 f"第 {index} 条线稿：绑定的坐标、方向或凸度已改变。")
        bindings.append(digest)
    return bindings


def write_plan(workspace: Path, name: str, report: dict, cases: list[dict], bindings: list[str]) -> dict:
    path = _filename(workspace, name)
    plan = {"format": FORMAT, "scope": SCOPE, "schema_version": VERSION, "units": "mm",
            "work_origin_mm": report["work_origin_mm"], "cone": report["cone"], "cases": [
                {"entity_id": result["entity_id"], "geometry_sha256": digest,
                 "anchors": [{key: float(row[key]) if row[key] else 0.0 for key in ("fraction", "depth_mm")}
                             for row in case["anchors"]],
                 "span": result["report"]["span"]}
                for case, digest, result in zip(cases, bindings, report["cases"], strict=True)]}
    payload = _json(plan) + "\n"
    raw = payload.encode("utf-8")
    _require(len(raw) <= MAX_BYTES, "方案超过 32 KiB，未写入。")

    def verify(temporary: Path) -> None:
        if temporary.read_bytes() != raw:
            raise WorkbenchError("IO_ERROR", "方案落盘内容与预期不符。")
        _parse(raw)

    size = _atomic_write(path, lambda stream: stream.write(payload), verify=verify)
    return {"scope": SCOPE, "schema_version": VERSION, "units": "mm", "filename": path.name,
            "document_id": report["document_id"], "revision": report["revision"],
            "plan_sha256": sha256(raw).hexdigest(), "bytes_written": size, "case_count": len(bindings),
            "machine_acceptance": "not_assessed"}


def read_plan(workspace: Path, name: str, expected_sha256: str | None):
    path = _filename(workspace, name)
    if expected_sha256 is not None and not _sha_ok(expected_sha256):
        raise WorkbenchError("INVALID_ARGUMENT", "预期方案摘要须为 64 位十六进制。")
    try:
        snapshot = _snapshot(workspace, path, MAX_BYTES)
        if snapshot.resolved != path:
            raise WorkbenchError("INVALID_FILE", "不通过链接读取方案。")
    except WorkbenchError as error:
        if error.code == "REFERENCE_FILE_CHANGED":
            raise WorkbenchError("V_WIDTH_REVIEW_PLAN_FILE_CHANGED", "读取期间方案已改变。") from error
        raise
    digest = sha256(snapshot.data).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256.lower():
        raise WorkbenchError("V_WIDTH_REVIEW_PLAN_SHA_MISMATCH", "方案文件与预期摘要不符。")
    return _parse(snapshot.data), digest, snapshot


def finish_read(workspace: Path, snapshot) -> None:
    try:
        _filename(workspace, snapshot.original.name)
        snapshot.check_current(workspace)
    except (OSError, WorkbenchError) as error:
        raise WorkbenchError("V_WIDTH_REVIEW_PLAN_FILE_CHANGED", "核对期间方案文件已改变。") from error
