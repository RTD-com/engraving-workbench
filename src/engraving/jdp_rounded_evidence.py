"""Read-only evidence preflight for the 100 x 60 mm R5 reference outline."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
from re import fullmatch
import os
from stat import S_ISREG

from .document import WorkbenchError
from .jdp_dxf_compare import MAX_DXF_COMPARE_LAYER, MIN_COMPARE_TOLERANCE_MM
from .jdp_dxf_rectangle import compare_jdp_dxf_rounded_rectangle
from .jdp import JDP_LAYER_NAME_LIMIT

FORMAT = "engraving-workbench-rounded-reference"
MAX_PATH_CHARS = 240
MAX_MANIFEST_BYTES = 8 * 1024
MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_TOLERANCE_MM = 0.1
_NOMINAL_ROUNDING_MM = 0.001
_WINDOWS = os.name == "nt"


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise WorkbenchError("INVALID_REFERENCE_MANIFEST", reason)


def _parse_manifest(data: bytes) -> dict:
    def pairs_unique(pairs):
        result = {}
        for key, value in pairs:
            _require(key not in result, "JSON 不接受重复字段。")
            result[key] = value
        return result

    def reject_constant(_):
        _require(False, "JSON 不接受 NaN 或无穷值。")

    def number(token):
        _require(len(token) <= 64, "JSON 数字过长。")
        return float(token) if any(c in token for c in ".eE") else int(token)

    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=pairs_unique, parse_int=number,
                           parse_float=number, parse_constant=reject_constant)
    except (ValueError, RecursionError) as error:
        raise WorkbenchError("INVALID_REFERENCE_MANIFEST", "清单必须是可读取的 UTF-8 JSON。") from error
    _require(type(value) is dict and value.keys() == {
        "format", "schema_version", "units", "tolerance_mm", "source", "jdp", "r12_dxf",
    }, "清单字段不完整或有未知字段。")
    _require(value["format"] == FORMAT and type(value["schema_version"]) is int and value["schema_version"] == 1,
             "清单格式或版本不支持。")
    _require(value["units"] == "mm", "两份来源都须明确使用 mm。")
    tolerance = value["tolerance_mm"]
    _require(type(tolerance) in (float, int) and MIN_COMPARE_TOLERANCE_MM <= tolerance <= MAX_TOLERANCE_MM,
             "对照公差须为 0.000000001 至 0.1 mm 的有限数字。")
    source = value["source"]
    _require(type(source) is dict, "来源须明确列为 synthetic 或 declared_jdpaint。")
    if source.get("type") == "synthetic":
        _require(source.keys() == {"type"}, "合成样件不接受版本或验收声明。")
    else:
        _require(source.keys() == {"type", "build"} and source["type"] == "declared_jdpaint",
                 "仅接受原版构建号声明，不接受验收或放行字段。")
        build = source["build"]
        _require(type(build) is str and fullmatch(r"5[.]21(?:[.][0-9]{1,6}){1,2}", build) is not None,
                 "原版声明须给出明确的 5.21 构建号。")
    for key, layer_limit in (("jdp", JDP_LAYER_NAME_LIMIT), ("r12_dxf", MAX_DXF_COMPARE_LAYER)):
        row = value[key]
        _require(type(row) is dict and row.keys() == {"path", "sha256", "layer"},
                 "每份来源须恰有路径、SHA-256 和图层。")
        digest, layer = row["sha256"], row["layer"]
        _require(type(digest) is str and fullmatch(r"[0-9a-f]{64}", digest) is not None,
                 "SHA-256 须为小写 64 位十六进制。")
        _require(type(layer) is str and 1 <= len(layer) <= layer_limit and layer.strip() != ""
                 and layer.isprintable(), "请提供一个非空、确切的原文件图层名。")
    return value


def _workspace_path(workspace: Path, value: str, suffix: str) -> Path:
    # A single portable spelling avoids drive-relative, device and ADS paths.
    if (type(value) is not str or not 1 <= len(value) <= MAX_PATH_CHARS
            or not value.isprintable() or any(c in value for c in '\\:<>"|?*')):
        raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "只接受工作区相对路径（使用 /）。")
    parts = value.split("/")
    if any(not part or part in {".", ".."} or part.strip() != part or part.endswith(".")
           or PureWindowsPath(part).is_reserved() for part in parts):
        raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "不得使用越界、保留名称或含空段的路径。")
    path = workspace.joinpath(*parts)
    if path.suffix.lower() != suffix:
        raise WorkbenchError("INVALID_FILE", f"此项必须使用 {suffix} 文件。")
    return path


def _resolved(workspace: Path, path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(workspace):
        raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "文件的实际位置不在工作区。")
    if resolved.suffix.lower() != path.suffix.lower():
        raise WorkbenchError("INVALID_FILE", "链接实际指向不同类型的文件。")
    return resolved


def _stamp(info: os.stat_result, *, across_interfaces: bool = False) -> tuple[int, ...]:
    # CPython 3.12 on Windows normalizes path stat ctime to creation time,
    # but descriptor fstat ctime can be the NTFS change time. Compare birthtime
    # only for path-to-handle matching; keep ctime within each interface.
    time = info.st_birthtime_ns if _WINDOWS and across_interfaces else info.st_ctime_ns
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, time


def _open_readonly(name, flags):
    return os.open(name, flags | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))


@dataclass(frozen=True, slots=True)
class _Snapshot:
    original: Path
    resolved: Path
    path_stamp: tuple[int, ...]
    handle_stamp: tuple[int, ...]
    data: bytes

    def check_current(self, workspace: Path) -> None:
        try:
            def same_path() -> bool:
                return (_resolved(workspace, self.original) == self.resolved
                        and _stamp(self.resolved.stat()) == self.path_stamp)

            same = same_path()
            if same:
                with open(self.resolved, "rb", opener=_open_readonly) as stream:
                    same = _stamp(os.fstat(stream.fileno())) == self.handle_stamp and same_path()
        except (OSError, RuntimeError, WorkbenchError):
            same = False
        if not same:
            raise WorkbenchError("REFERENCE_FILE_CHANGED", "预检期间文件或路径已变化，不返回结果。")


def _snapshot(workspace: Path, path: Path, limit: int, *, require_literal: bool = False) -> _Snapshot:
    def check(info: os.stat_result) -> None:
        if not S_ISREG(info.st_mode) or not 1 <= info.st_size <= limit:
            raise WorkbenchError("INVALID_FILE", f"证据须为非空普通文件，不超过 {limit // 1024} KiB。")

    try:
        resolved = _resolved(workspace, path)
        if require_literal and (path != resolved or path.is_symlink() or path.is_junction()):
            raise WorkbenchError("INVALID_FILE", "只接受工作区内非链接的普通文件。")
        visible = resolved.stat(follow_symlinks=not require_literal)
        check(visible)
        with open(resolved, "rb", opener=_open_readonly) as stream:
            before = os.fstat(stream.fileno())
            check(before)
            if (_stamp(visible, across_interfaces=True) != _stamp(before, across_interfaces=True)
                    or _resolved(workspace, path) != resolved):
                raise WorkbenchError("REFERENCE_FILE_CHANGED", "证据打开时文件或路径已变化。")
            data = stream.read(limit + 1)
            if _stamp(before) != _stamp(os.fstat(stream.fileno())) or len(data) != before.st_size:
                raise WorkbenchError("REFERENCE_FILE_CHANGED", "证据读取期间文件已变化。")
    except FileNotFoundError as error:
        raise WorkbenchError("FILE_NOT_FOUND", "找不到证据清单或来源文件。") from error
    except (OSError, RuntimeError) as error:
        raise WorkbenchError("INVALID_FILE", "无法只读打开证据文件。") from error
    saved = _Snapshot(path, resolved, _stamp(visible), _stamp(before), data)
    saved.check_current(workspace)
    return saved


def inspect_rounded_reference_evidence(workspace: Path, path: str) -> dict:
    """Bind the comparison to the bytes actually hashed, not just path names."""
    workspace = workspace.resolve()
    result, snapshots = _load_rounded_reference_evidence(workspace, path)
    for snapshot in snapshots:
        snapshot.check_current(workspace)
    return result


def _load_rounded_reference_evidence(workspace: Path, path: str) -> tuple[dict, tuple[_Snapshot, ...]]:
    """Keep the exact input observations available for a longer read-only check."""
    manifest = _snapshot(workspace, _workspace_path(workspace, path, ".json"), MAX_MANIFEST_BYTES)
    data = _parse_manifest(manifest.data)
    snapshots = {}
    sources = {}
    for key, suffix in (("jdp", ".jdp"), ("r12_dxf", ".dxf")):
        row = data[key]
        snapshot = _snapshot(workspace, _workspace_path(workspace, row["path"], suffix), MAX_SOURCE_BYTES)
        digest = sha256(snapshot.data).hexdigest()
        if digest != row["sha256"]:
            raise WorkbenchError("REFERENCE_SHA_MISMATCH", f"{key} 的文件摘要与清单不同。")
        snapshots[key] = snapshot
        sources[key] = {**row, "size_bytes": len(snapshot.data), "sha256_matches_manifest": True}

    a, b = snapshots["jdp"], snapshots["r12_dxf"]
    geometry = compare_jdp_dxf_rounded_rectangle(
        a.resolved, b.resolved, jdp_layer=data["jdp"]["layer"], dxf_layer=data["r12_dxf"]["layer"],
        dxf_source_unit="mm", tolerance_mm=data["tolerance_mm"], jdp_snapshot=a.data, dxf_snapshot=b.data,
    )
    for shape in ("jdp", "dxf"):
        bounds = geometry[f"{shape}_bounds_mm"]
        if (abs(bounds["width"] - 100) > _NOMINAL_ROUNDING_MM
                or abs(bounds["height"] - 60) > _NOMINAL_ROUNDING_MM
                or any(abs(row[shape]["radius_mm"] - 5) > _NOMINAL_ROUNDING_MM
                       for row in geometry["segments"] if row["kind"] == "arc")):
            raise WorkbenchError("REFERENCE_PROFILE_OUT_OF_SCOPE", "仅核对横向 100×60 mm、R5 的圆角参考样件。")

    result = dict(scope="offline_rounded_reference_evidence_only", schema_version=1,
                  manifest_sha256=sha256(manifest.data).hexdigest(), source_declaration=data["source"],
                  source_identity="not_verified", machine_acceptance="not_assessed",
                  sources=sources, geometry_comparison=geometry)
    return result, (manifest, a, b)
