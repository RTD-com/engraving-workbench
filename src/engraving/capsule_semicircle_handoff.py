"""Match two existing v1 offline audits to the exact current two-stage plaque preview."""

from hashlib import sha256
from pathlib import Path
from re import fullmatch

from .cam_audit import audit_report
from .cam_audit_verify import _parse_report_json, validate_report
from .document import WorkbenchError
from .extended_trace_audit import _check_audit_current, _plain_file
from .jdp_rounded_evidence import _Snapshot, _snapshot, _workspace_path
from .storage import MAX_AUDIT_REPORT_BYTES, validate_cam_audit_filename


_BINDING = "CAPSULE_HANDOFF_PREVIEW_MISMATCH"
_STAGES = (("engraving_semicircle", "on_line", "半圆刻纹"),
           ("holes_and_outer_profile", "closed_profile", "孔与外形"))
_LAYER_STAGES = (("engraving_line_and_semicircle", "on_line", "直线与半圆刻纹"), _STAGES[1])


def _checked_reference(workspace: Path, ref: dict) -> tuple[Path, str]:
    if type(ref) is not dict or ref.keys() != {"path", "sha256"}:
        raise WorkbenchError("INVALID_ARGUMENT", "每阶段须明确提供工作区路径及可信 SHA-256。")
    digest = ref["sha256"]
    if type(digest) is not str or fullmatch(r"[0-9a-fA-F]{64}", digest) is None:
        raise WorkbenchError("INVALID_ARGUMENT", "可信 SHA-256 须为 64 位十六进制。")
    path = _workspace_path(workspace, ref["path"], ".json")
    validate_cam_audit_filename(path)
    return path, digest.lower()


def _read_audit(workspace: Path, path: Path, trusted: str, mode: str) -> tuple[_Snapshot, dict, dict]:
    _plain_file(workspace, path, trace_name="木牌阶段")
    snap = _snapshot(workspace, path, MAX_AUDIT_REPORT_BYTES)
    if snap.resolved != path:
        raise WorkbenchError("INVALID_FILE", "不通过链接读取阶段审核文件。")
    if sha256(snap.data).hexdigest() != trusted:
        raise WorkbenchError("AUDIT_REPORT_SHA_MISMATCH", "归档与可信 SHA-256 不符。")
    report = _parse_report_json(snap.data)
    if (type(report) is not dict or type(report.get("schema_version")) is not int or
            report["schema_version"] != 1 or report.get("mode") != mode):
        raise WorkbenchError("INVALID_AUDIT_REPORT", f"本阶段只接受模式 {mode} 的 v1 离线审核报告。")
    return snap, report, validate_report(report)


def _match_archived_report(archived: dict, expected: dict) -> None:
    """Compare checked report content, not just digests or self-declared identity."""

    def same(value, wanted, location):
        if value != wanted:
            raise WorkbenchError(_BINDING, f"{location}与当前预览不符。")

    same(archived["work_origin_mm"], expected["work_origin_mm"], "工件原点")
    levels = archived["levels"]
    same(len(levels), len(expected["levels"]), "深度层数")
    for i, (prior, fresh) in enumerate(zip(levels, expected["levels"], strict=True), 1):
        here = f"第 {i} 层"
        same(prior["z_mm"], fresh["z_mm"], f"{here}深度")
        same(len(prior["paths"]), len(fresh["paths"]), f"{here}路径数")
        for j, (p, q) in enumerate(zip(prior["paths"], fresh["paths"], strict=True), 1):
            where = f"{here}第 {j} 条路径"
            fields = ("path_index", "entity_id", "role", "side", "closed")
            same(tuple(p[k] for k in fields), tuple(q[k] for k in fields), f"{where}图元、角色或顺序")
            same(len(p["rows"]), len(q["rows"]), f"{where}动作数")
            for n, (row, target) in enumerate(zip(p["rows"], q["rows"], strict=True), 1):
                same(row, target, f"{where}第 {n} 个动作的坐标、几何或走向")
            same(p["cut_length_mm"], q["cut_length_mm"], f"{where}切段总长")
            same(p["stock_sweep"], q["stock_sweep"], f"{where}毛坯、刀径或投影")

    # CAM preview hashes bind the open document and revision too. Even
    # byte-identical saved geometry must be re-archived after a new opening.
    for key, label in (("document_id", "工程 ID"), ("revision", "修订号"), ("plan_hash", "预览哈希")):
        same(archived[key], expected[key], label)


def _verify_handoff(workspace: Path, previews: dict, *, engraving_report: dict, profile_report: dict,
                    stage_profile: tuple, scope: str) -> dict:
    workspace = workspace.resolve()
    stages = previews["stages"]
    if [s["kind"] for s in stages] != [s[0] for s in stage_profile]:
        raise WorkbenchError(_BINDING, "当前预览没有正确的刻纹、孔与外形阶段。")
    refs = []
    for (_, _, label), ref in zip(stage_profile, (engraving_report, profile_report), strict=True):
        try:
            refs.append(_checked_reference(workspace, ref))
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"{label}阶段：{error}") from error
    if refs[0][0] == refs[1][0]:
        raise WorkbenchError("CAPSULE_HANDOFF_DUPLICATE_REPORT", "刻纹与孔及外形须使用两份独立审核文件。")

    snapshots, evidence = [], []
    for (kind, mode, label), (path, digest), stage in zip(stage_profile, refs, stages, strict=True):
        try:
            snap, report, summary = _read_audit(workspace, path, digest, mode)
            if any(snap.handle_stamp[:2] == earlier.handle_stamp[:2] for earlier in snapshots):
                raise WorkbenchError("CAPSULE_HANDOFF_DUPLICATE_REPORT", "不可重复使用同一份物理文件。")
            _match_archived_report(report, audit_report(stage["preview"]))
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"{label}阶段：{error}") from error
        snapshots.append(snap)
        evidence.append({
            "kind": kind, "mode": mode, "sha256": digest, "sha256_matches": True,
            "content_matches_current_preview": True, "plan_hash": summary["plan_hash"],
            "depths_mm": [layer["z_mm"] for layer in report["levels"]],
            "entity_order": [p["entity_id"] for p in report["levels"][0]["paths"]],
            "row_count": summary["row_count"],
        })

    for (_, _, label), snap in zip(stage_profile, snapshots, strict=True):
        try:
            _check_audit_current(workspace, snap, error_code="CAPSULE_HANDOFF_REPORT_CHANGED")
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"{label}阶段：{error}") from error
    return {
        "scope": scope, "units": "mm",
        "machine_acceptance": "not_assessed", "revision_binding": "exact_current_document_and_revision",
        "stage_order": [kind for kind, _, _ in stage_profile], "stages": evidence,
    }


def verify_capsule_semicircle_handoff(workspace: Path, previews: dict, *,
                                    engraving_report: dict, profile_report: dict) -> dict:
    return _verify_handoff(workspace, previews, engraving_report=engraving_report, profile_report=profile_report,
                           stage_profile=_STAGES, scope="offline_capsule_semicircle_handoff_only")


def verify_capsule_plate_layer_handoff(workspace: Path, previews: dict, *,
                                      engraving_report: dict, profile_report: dict) -> dict:
    result = _verify_handoff(workspace, previews, engraving_report=engraving_report, profile_report=profile_report,
                             stage_profile=_LAYER_STAGES, scope="offline_capsule_plate_layer_handoff_only")
    return {**result, "role_layers": {key: row["layer"] for key, row in previews["roles"].items()}}
