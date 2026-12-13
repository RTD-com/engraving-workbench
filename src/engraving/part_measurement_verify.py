"""Independently check a saved 2D measurement record without its source drawing."""

from decimal import Context, Decimal, DecimalException, localcontext
from hashlib import sha256
import json
import os
from pathlib import Path
from re import fullmatch
from stat import S_ISREG

from .document import WorkbenchError
from .part_measurements import (
    CENTER_DISTANCE, KINDS, MAX_ENTITY_ID_LENGTH, MAX_LENGTH_MM, MAX_MEASUREMENT_CHECKS,
    MAX_TOLERANCE_MM, MIN_LENGTH_MM, RECTANGLE_KINDS,
)
from .storage import MAX_PART_MEASUREMENT_REPORT_BYTES, validate_part_measurement_report_filename

FORMAT = "engraving-workbench-part-measurements"
SCOPE = "offline_xy_measurement_comparison_only"
ROOT_FIELDS = {"format", "schema_version", "measurement_source", "geometry_sha256", "scope", "document_id",
               "revision", "units", "checks", "counts", "check_count", "all_passed"}
ROW_FIELDS = {"check_id", "kind", "entity_ids", "nominal_mm", "observed_mm", "deviation_mm",
              "deviation_exact_mm", "tolerance_mm", "status"}
STATUSES = ("pass", "out_of_tolerance", "unmeasured")
_MAX_JSON_DEPTH = 4
_MAX_NUMBER_CHARS = 64
_MIN_LENGTH = Decimal(str(MIN_LENGTH_MM))
_MAX_LENGTH = Decimal(str(MAX_LENGTH_MM))
_MAX_TOLERANCE = Decimal(str(MAX_TOLERANCE_MM))


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise WorkbenchError("INVALID_MEASUREMENT_REPORT", reason)


def _parse_json(raw: bytes) -> object:
    def shallow(text: str) -> None:
        depth, in_string, escaped = 0, False, False
        for char in text:
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
            elif char == '"':
                in_string = True
            elif char in "[{":
                depth += 1
                _require(depth <= _MAX_JSON_DEPTH, "量测记录 JSON 嵌套过深。")
            elif char in "]}":
                depth -= 1

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            _require(key not in result, "量测记录 JSON 含重复字段。")
            result[key] = value
        return result

    def decimal(token):
        _require(len(token) <= _MAX_NUMBER_CHARS, "量测记录含过长数字。")
        return Decimal(token)

    def integer(token):
        _require(len(token) <= _MAX_NUMBER_CHARS, "量测记录含过长整数。")
        return int(token)

    def reject_constant(_):
        _require(False, "量测记录不接受 NaN 或无穷值。")

    try:
        text = raw.decode("utf-8")
        shallow(text)
        return json.loads(text, object_pairs_hook=unique_object, parse_float=decimal,
                          parse_int=integer, parse_constant=reject_constant)
    except (ValueError, DecimalException, RecursionError) as error:
        raise WorkbenchError("INVALID_MEASUREMENT_REPORT", "量测记录不是有效的版本化 UTF-8 JSON。") from error


def _read_bytes(path: Path) -> bytes:
    def open_regular(name, flags):
        return os.open(name, flags | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))

    def check_file(info):
        if not S_ISREG(info.st_mode):
            raise WorkbenchError("INVALID_FILE", "量测记录必须是普通文件。")
        if info.st_size > MAX_PART_MEASUREMENT_REPORT_BYTES:
            raise WorkbenchError("MEASUREMENT_REPORT_LIMIT", "量测记录超过 256 KiB。")

    try:
        check_file(path.stat())
        with open(path, "rb", buffering=0, opener=open_regular) as stream:
            check_file(os.fstat(stream.fileno()))
            raw = stream.read(MAX_PART_MEASUREMENT_REPORT_BYTES + 1)
    except FileNotFoundError as error:
        raise WorkbenchError("FILE_NOT_FOUND", "找不到量测记录文件。") from error
    except OSError as error:
        raise WorkbenchError("IO_ERROR", "无法只读打开量测记录。") from error
    if len(raw) > MAX_PART_MEASUREMENT_REPORT_BYTES:
        raise WorkbenchError("MEASUREMENT_REPORT_LIMIT", "量测记录超过 256 KiB。")
    return raw


def _archive_number(value, lower: Decimal, upper: Decimal, reason: str) -> Decimal:
    _require(type(value) in {int, Decimal}, reason)
    result = Decimal(value)
    _require(result.is_finite() and lower <= result <= upper, reason)
    # The writer uses JSON numbers from the shortest round-trip binary64 representation.
    _require(Decimal(str(float(result))) == result, reason)
    return result


def _checks(data: object) -> list[dict]:
    _require(isinstance(data, dict) and data.keys() == ROOT_FIELDS, "量测记录的根字段不完整或不受支持。")
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise WorkbenchError("UNSUPPORTED_MEASUREMENT_REPORT_VERSION", "仅支持量测记录版本 1。")
    _require((data["format"], data["scope"], data["measurement_source"], data["units"])
             == (FORMAT, SCOPE, "manual_input_only", "mm"), "量测记录格式、来源、范围或单位不受支持。")
    for key, width in (("document_id", 32), ("geometry_sha256", 64)):
        value = data[key]
        _require(isinstance(value, str) and fullmatch(rf"[a-f0-9]{{{width}}}", value) is not None,
                 "工程标识或几何指纹格式错误。")
    _require(type(data["revision"]) is int and data["revision"] >= 0, "工程版本必须是非负整数。")

    rows = data["checks"]
    _require(isinstance(rows, list) and 1 <= len(rows) <= MAX_MEASUREMENT_CHECKS, "检查项数量不受支持。")
    _require(type(data["check_count"]) is int and data["check_count"] == len(rows), "检查项计数不符。")
    counts = data["counts"]
    _require(isinstance(counts, dict) and counts.keys() == set(STATUSES)
             and all(type(n) is int and 0 <= n <= len(rows) for n in counts.values()),
             "量测状态计数格式错误。")
    _require(type(data["all_passed"]) is bool, "全部通过字段必须是布尔值。")
    return rows


def _check_row(row: object, index: int, seen: set[str]) -> dict:
    reason = f"第 {index} 项"
    _require(isinstance(row, dict) and row.keys() == ROW_FIELDS, reason + "的字段不完整或不受支持。")
    key, kind, ids = row["check_id"], row["kind"], row["entity_ids"]
    _require(isinstance(key, str) and fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", key) is not None
             and key not in seen, reason + "的检查 ID 无效或重复。")
    seen.add(key)
    _require(isinstance(kind, str) and kind in KINDS, reason + "的检查类型不受支持。")
    size = 2 if kind == CENTER_DISTANCE else 1
    _require(isinstance(ids, list) and len(ids) == size and
             all(isinstance(i, str) and i.strip() and len(i) <= MAX_ENTITY_ID_LENGTH
                 and not any(0xD800 <= ord(c) <= 0xDFFF for c in i) for i in ids)
             and len(set(ids)) == size, reason + "的图形对象 ID 无效或数量不符。")

    nominal = _archive_number(row["nominal_mm"], _MIN_LENGTH, _MAX_LENGTH, reason + "的标称值无效。")
    tolerance = _archive_number(row["tolerance_mm"], _MIN_LENGTH, _MAX_TOLERANCE, reason + "的公差无效。")
    _require(tolerance < nominal, reason + "的公差必须小于标称值。")
    if row["observed_mm"] is None:
        observed, deviation, exact, status = None, None, None, "unmeasured"
    else:
        observed = _archive_number(row["observed_mm"], _MIN_LENGTH, _MAX_LENGTH, reason + "的实测值无效。")
        delta = observed - nominal
        deviation = float(delta)
        exact = format(delta.normalize(), "f")
        status = "pass" if abs(delta) <= tolerance else "out_of_tolerance"

    if deviation is None:
        _require(row["deviation_mm"] is None, reason + "未量测时不能有偏差。")
    else:
        stored = _archive_number(row["deviation_mm"], -_MAX_LENGTH, _MAX_LENGTH, reason + "的偏差值无效。")
        _require(stored == Decimal(str(deviation)), reason + "的偏差值与复算不符。")
    _require(row["deviation_exact_mm"] == exact and row["status"] == status, reason + "的精确差值或状态与复算不符。")
    return {"check_id": key, "kind": kind, "entity_ids": ids, "nominal_mm": float(nominal),
            "observed_mm": None if observed is None else float(observed), "tolerance_mm": float(tolerance),
            "deviation_mm": deviation, "deviation_exact_mm": exact, "status": status}


def verify_part_measurement_report(path: Path, expected_sha256: str | None = None) -> dict:
    if expected_sha256 is not None and (not isinstance(expected_sha256, str)
                                      or fullmatch(r"[a-fA-F0-9]{64}", expected_sha256) is None):
        raise WorkbenchError("INVALID_ARGUMENT", "可信 SHA-256 必须为 64 个十六进制字符。")
    validate_part_measurement_report_filename(path)
    raw = _read_bytes(path)
    digest = sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256.lower():
        raise WorkbenchError("MEASUREMENT_REPORT_SHA_MISMATCH", "量测记录与提供的可信 SHA-256 不一致。")

    data = _parse_json(raw)
    original = _checks(data)
    seen = set()
    with localcontext(Context(prec=64)):
        rows = [_check_row(row, index, seen) for index, row in enumerate(original, start=1)]
    counts = dict.fromkeys(STATUSES, 0)
    shapes, nominals = {}, {}
    for index, row in enumerate(rows, start=1):
        # Repeat readings may differ; their underlying design cannot change
        # within one revision. Reversing a pair of circles preserves distance.
        kind, ids = row["kind"], row["entity_ids"]
        shape = "rectangle" if kind in RECTANGLE_KINDS else "circle"
        for identifier in ids:
            _require(shapes.setdefault(identifier, shape) == shape, f"第 {index} 项的图形类型与前项冲突。")
        key, nominal = (kind, tuple(sorted(ids))), row["nominal_mm"]
        _require(nominals.setdefault(key, nominal) == nominal, f"第 {index} 项的标称尺寸与前项冲突。")
        counts[row["status"]] += 1
    all_passed = counts["pass"] == len(rows)
    _require(data["counts"] == counts and data["all_passed"] == all_passed, "量测记录汇总与复算不符。")
    return {**data, "checks": rows, "counts": counts, "all_passed": all_passed,
            "report_valid": True, "filename": path.name, "bytes_read": len(raw), "sha256": digest,
            "sha256_matches": None if expected_sha256 is None else True}
