"""Read only: match an archived summary to both the trusted setup and current CAD."""

from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from re import fullmatch

from .document import WorkbenchError
from .jdp_rounded_evidence import _Snapshot, _snapshot
from .paired_plaque_check import MAX_BYTES, SUFFIX, VERSION, build_check
from .paired_plaque_setup import workspace_filename

SCOPE = "offline_paired_plaque_acceptance_verification_only"


def read_check(workspace: Path, name: str, expected_sha256: str) -> tuple[dict, str, _Snapshot]:
    path = workspace_filename(workspace, name, suffix=SUFFIX)
    if type(expected_sha256) is not str or not fullmatch(r"[a-fA-F0-9]{64}", expected_sha256):
        raise WorkbenchError("INVALID_ARGUMENT", "清单需提供原可信的 64 位 SHA-256。")
    try:
        snapshot = _snapshot(workspace, path, MAX_BYTES, require_literal=True)
    except WorkbenchError as error:
        if error.code == "REFERENCE_FILE_CHANGED":
            raise WorkbenchError("PAIRED_CHECK_FILE_CHANGED", "读取期间双木牌清单已改变。") from error
        raise
    digest = sha256(snapshot.data).hexdigest()
    if digest != expected_sha256.lower():
        raise WorkbenchError("PAIRED_CHECK_SHA_MISMATCH", "清单字节与原可信摘要不符。")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise WorkbenchError("INVALID_PAIRED_CHECK", "清单 JSON 不接受重复字段。")
            result[key] = value
        return result

    def numeric(token):
        if len(token) > 64:
            raise WorkbenchError("INVALID_PAIRED_CHECK", "清单数字过长。")
        return Decimal(token) if any(c in token for c in ".eE") else int(token)

    def invalid_constant(_):
        raise WorkbenchError("INVALID_PAIRED_CHECK", "清单不接受 NaN 或无穷值。")

    try:
        report = json.loads(snapshot.data.decode("utf-8"), object_pairs_hook=unique, parse_int=numeric,
                            parse_float=numeric, parse_constant=invalid_constant)
    except (ValueError, ArithmeticError, RecursionError) as error:
        raise WorkbenchError("INVALID_PAIRED_CHECK", "清单必须是有效 UTF-8 JSON。") from error
    if type(report) is not dict or "schema_version" not in report:
        raise WorkbenchError("INVALID_PAIRED_CHECK", "清单缺少 schema_version。")
    if type(report["schema_version"]) is not int or report["schema_version"] != VERSION:
        raise WorkbenchError("UNSUPPORTED_PAIRED_CHECK_VERSION", "只支持双木牌验收清单版本 1。")
    return report, digest, snapshot


def finish_check(workspace: Path, snapshot: _Snapshot) -> None:
    try:
        snapshot.check_current(workspace)
    except WorkbenchError as error:
        raise WorkbenchError("PAIRED_CHECK_FILE_CHANGED", "复核期间双木牌清单文件或路径已改变。") from error


def _list_location(location: str, field: str, i: int, row) -> str:
    if field == "jobs":
        return f"工件 {i}" + (f"「{row['label']}」" if row is not None else "")
    if field == "stages":
        return f"{location} / 阶段 {i}" + (f"（{row['kind']}）" if row is not None else "")
    if field == "levels":
        return f"{location} / 第 {i} 层" + (f"（应为 Z={row['z_mm']:g} mm）" if row is not None else "")
    return f"{location} / 第 {i} 项"


def _compare(actual, expected, location: str, field: str = "") -> None:
    def bad(reason, code="PAIRED_CHECK_MISMATCH"):
        raise WorkbenchError(code, f"{location}：{reason}。")

    if type(expected) is dict:
        if type(actual) is not dict:
            bad("须为对象", "INVALID_PAIRED_CHECK")
        for key, value in expected.items():
            if key not in actual:
                bad(f"缺少 {key}", "INVALID_PAIRED_CHECK")
            _compare(actual[key], value, f"{location} / {key}", key)
        if len(actual) != len(expected):
            bad("含未知字段", "INVALID_PAIRED_CHECK")
    elif type(expected) is list:
        if type(actual) is not list:
            bad("须为数组", "INVALID_PAIRED_CHECK")
        for i, (got, want) in enumerate(zip(actual, expected), 1):
            _compare(got, want, _list_location(location, field, i, want))
        if len(actual) != len(expected):
            i = min(len(actual), len(expected))
            item = expected[i] if i < len(expected) else None
            item_location = _list_location(location, field, i + 1, item)
            raise WorkbenchError("PAIRED_CHECK_MISMATCH", f"{item_location}：{'缺少记录' if item is not None else '多余记录'}。")
    elif type(expected) is float:
        if type(actual) not in (int, Decimal):
            bad("须为有限数值", "INVALID_PAIRED_CHECK")
        # JSON decimals must match the stored value exactly. Float coercion
        # would turn forged near-boundary decimals into the same number.
        if Decimal(actual) != Decimal(str(expected)):
            bad(f"与当前复算值不符（应为 {expected}）")
    else:
        if type(actual) is not type(expected):
            bad("字段类型错误", "INVALID_PAIRED_CHECK")
        if actual != expected:
            if type(expected) is int:
                bad(f"与当前复算值不符（应为 {expected}）")
            bad("与当前配方及复算结果不符")


def verify_check(report: dict, digest: str, verified: dict) -> dict:
    expected = build_check(verified)
    _compare(report, expected, "清单")
    preview = verified["preview"]
    return {"scope": SCOPE, "schema_version": VERSION, "units": "mm",
            "document_id": preview["document_id"], "revision": preview["revision"],
            "check_sha256": digest, "recipe_sha256": expected["recipe_sha256"],
            "matches": True, "machine_acceptance": "not_assessed",
            "cross_piece_transitions": "not_generated",
            "jobs": [{"label": job["label"], "stages": [
                {"kind": stage["kind"], "checked_level_count": len(stage["levels"])} for stage in job["stages"]
            ]} for job in expected["jobs"]]}
