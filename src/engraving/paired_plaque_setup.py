"""Save two offline plaque setups, bound to the original CAD role geometry."""

from decimal import Decimal
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path, PureWindowsPath
from re import fullmatch
from typing import Callable

from .capsule_layer_batch import CAPSULE_BATCH_COUNT, CAPSULE_BATCH_JOB_KEYS, CAPSULE_BATCH_LABEL_LIMIT
from .capsule_layer_workflow import MAX_ROLE_LAYER_NAME, resolve_capsule_roles, validated_role_layer_names
from .document import Document, Drawing, WorkbenchError
from .geometry import geometry_dict, geometry_type
from .jdp_rounded_evidence import _snapshot
from .line_depth_profile import MAX_GEOMETRY_MM
from .part_measurements import MAX_ENTITY_ID_LENGTH
from .storage import _atomic_write


SUFFIX = ".paired-plaque-setup.json"
MAX_NAME = 120
MAX_BYTES = 32 * 1024
FORMAT = "engraving-workbench-paired-plaque-setup"
SCOPE = "offline_paired_plaque_setup_only"
VERSION = 1
_FIELDS = {"format", "scope", "schema_version", "units", "project", "jobs", "bindings"}
_COUNTS = {"outline": 1, "holes": 2, "line": 1, "arc": 1}
_STAGE = {"tool_diameter_mm", "depth_mm", "max_stepdown_mm"}
_POSITIVE = {"safety_z_mm", "minimum_wall_mm", "minimum_mark_clearance_mm", "minimum_between_marks_mm"}


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise WorkbenchError("INVALID_PAIRED_SETUP", message)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest_ok(value) -> bool:
    return type(value) is str and fullmatch(r"[a-fA-F0-9]{64}", value) is not None


def _text_ok(value, limit) -> bool:
    return (type(value) is str and 1 <= len(value) <= limit and value.isprintable()
            and value.strip() == value)


def _path_part(value: str) -> bool:
    return (_text_ok(value, 240) and not value.endswith(".") and not any(c in value for c in '/\\:<>"|?*')
            and not PureWindowsPath(value).is_reserved())


def workspace_filename(workspace: Path, name: str, *, suffix: str) -> Path:
    if not _text_ok(name, MAX_NAME) or not _path_part(name):
        raise WorkbenchError("PATH_OUTSIDE_WORKSPACE", "只接受工作区顶层普通文件名。")
    if not name.endswith(suffix) or not name[:-len(suffix)].strip(". "):
        raise WorkbenchError("INVALID_FILE", f"文件名必须以 {suffix} 结尾。")
    path = workspace / name
    if path.is_symlink() or path.is_junction():
        raise WorkbenchError("INVALID_FILE", "不通过链接读取或保存双木牌文件。")
    return path


def _filename(workspace: Path, name: str) -> Path:
    return workspace_filename(workspace, name, suffix=SUFFIX)


def _project_ok(value) -> bool:
    return (_text_ok(value, 240) and value.lower().endswith(".cad.json")
            and all(_path_part(part) for part in value.split("/")))


def project_locator(workspace: Path, doc: Document) -> str:
    path = doc.project_path
    if path is not None and path.is_relative_to(workspace):
        name = path.relative_to(workspace).as_posix()
        # Saving elsewhere or moving the file outside the app need not
        # advance the document revision. Recheck the literal saved location.
        try:
            if _project_ok(name) and path.resolve(strict=True) == path and path.is_file():
                return name
        except (OSError, RuntimeError):
            pass
    raise WorkbenchError("PAIRED_SETUP_PROJECT_REQUIRED", "请先在工作区保存并打开原生 CAD 工程。")


def _number(value, *, lower: float | None = None, upper: float | None = None) -> float:
    _require(type(value) in (int, float, Decimal), "配方数值类型错误。")
    try:
        result = float(value)
    except (ValueError, ArithmeticError) as error:
        raise WorkbenchError("INVALID_PAIRED_SETUP", "配方数值无法表示。") from error
    _require(isfinite(result) and Decimal(str(result)) == Decimal(str(value)), "配方数值无法无歧义读回。")
    _require((lower is None or result >= lower) and (upper is None or result <= upper), "配方数值越界。")
    return result if result else 0.0


def _positive(value) -> float:
    result = _number(value)
    _require(result > 0, "刀具、深度和余量等配方数值须为正。")
    return result


def normalize_jobs(jobs) -> list[dict]:
    _require(type(jobs) is list and len(jobs) == CAPSULE_BATCH_COUNT, "配方须明确包含且仅含两块木牌。")
    rows = []
    for job in jobs:
        _require(type(job) is dict and job.keys() == CAPSULE_BATCH_JOB_KEYS,
                 "木牌配方的设置字段缺失或含未知操作。")
        _require(_text_ok(job["label"], CAPSULE_BATCH_LABEL_LIMIT), "工件标签不合法。")
        validated_role_layer_names(job["role_layers"])
        row = {"label": job["label"], "role_layers": dict(job["role_layers"])}
        for name, count in (("work_origin_mm", 2), ("stock_bounds_mm", 4)):
            seq = job[name]
            _require(type(seq) in (tuple, list) and len(seq) == count, f"{name} 需要 {count} 个毫米坐标。")
            row[name] = [_number(v, lower=-MAX_GEOMETRY_MM, upper=MAX_GEOMETRY_MM) for v in seq]
        row.update({name: _positive(job[name]) for name in _POSITIVE})
        for name in ("engraving", "profile"):
            stage = job[name]
            _require(type(stage) is dict and stage.keys() == _STAGE, "配方阶段只接受刀径、终深和单层上限。")
            row[name] = {key: _positive(value) for key, value in stage.items()}
        rows.append(row)
    return rows


def _geometry_sha256(geometry) -> str:
    def exact(value):
        if type(value) in (int, float):
            return float(value or 0).hex()
        if isinstance(value, list):
            return [exact(v) for v in value]
        return value

    # Keep original angles and ordered vertices/bulges, including the seam.
    shape = {key: exact(value) for key, value in geometry_dict(geometry).items()}
    shape["type"] = geometry_type(geometry)
    return sha256(_json(shape).encode("utf-8")).hexdigest()


def source_bindings(drawing: Drawing, jobs: list[dict]) -> list[dict]:
    resolved = [resolve_capsule_roles(drawing, job["role_layers"])[1] for job in jobs]
    wanted = {member["entity_id"] for roles in resolved for evidence in roles.values()
              for member in evidence["entities"]}
    entities = {entity.id: entity for entity in drawing.entities if entity.id in wanted}
    return [
        {role: {"layer": row["layer"], "entities": [
            {"entity_id": entry["entity_id"],
             "geometry_sha256": _geometry_sha256(entities[entry["entity_id"]].geometry)}
            for entry in row["entities"]
        ]} for role, row in roles.items()}
        for roles in resolved
    ]


def _check_bindings(bindings) -> None:
    _require(type(bindings) is list and len(bindings) == CAPSULE_BATCH_COUNT, "配方须绑定两件的原始图形。")
    all_ids = set()
    for piece in bindings:
        _require(type(piece) is dict and piece.keys() == _COUNTS.keys(), "配方的图形角色不完整。")
        for role, count in _COUNTS.items():
            row = piece[role]
            _require(type(row) is dict and row.keys() == {"layer", "entities"}
                     and type(row["layer"]) is str and 1 <= len(row["layer"]) <= MAX_ROLE_LAYER_NAME
                     and row["layer"].isprintable() and bool(row["layer"].strip()), "配方图层绑定字段错误。")
            entities = row["entities"]
            _require(type(entities) is list and len(entities) == count, "配方绑定的图元数量错误。")
            for entity in entities:
                _require(type(entity) is dict and entity.keys() == {"entity_id", "geometry_sha256"},
                         "配方稳定图元字段错误。")
                key, sha = entity["entity_id"], entity["geometry_sha256"]
                _require(_text_ok(key, MAX_ENTITY_ID_LENGTH) and key not in all_ids
                         and _digest_ok(sha) and sha == sha.lower(), "配方稳定图元 ID 或几何摘要不合法。")
                all_ids.add(key)


def verify_bindings(drawing: Drawing, jobs: list[dict], bindings: list[dict]) -> None:
    try:
        actual = source_bindings(drawing, jobs)
    except WorkbenchError as error:
        raise WorkbenchError("PAIRED_SETUP_SOURCE_MISMATCH", f"当前图层与配方不同：{error}") from error
    for index, (found, saved) in enumerate(zip(actual, bindings, strict=True), 1):
        for role in _COUNTS:
            if found[role] != saved[role]:
                label = jobs[index-1]["label"]
                raise WorkbenchError("PAIRED_SETUP_SOURCE_MISMATCH",
                                     f"工件 {index}「{label}」的 {role} 图层、图元 ID 或原始几何已改变。")


def _parse(raw: bytes) -> dict:
    def unique(pairs):
        data = {}
        for key, value in pairs:
            _require(key not in data, "配方 JSON 不接受重复字段。")
            data[key] = value
        return data

    def numeric(token):
        _require(len(token) <= 64, "配方数字过长。")
        return Decimal(token) if any(c in token for c in ".eE") else int(token)

    def invalid_constant(_):
        raise WorkbenchError("INVALID_PAIRED_SETUP", "配方不接受 NaN 或无穷值。")

    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_int=numeric,
                          parse_float=numeric, parse_constant=invalid_constant)
    except (ValueError, ArithmeticError, RecursionError) as error:
        raise WorkbenchError("INVALID_PAIRED_SETUP", "配方必须为有效 UTF-8 JSON。") from error
    _require(type(data) is dict and data.keys() == _FIELDS, "配方字段缺失或含未知操作。")
    if type(data["schema_version"]) is not int or data["schema_version"] != VERSION:
        raise WorkbenchError("UNSUPPORTED_PAIRED_SETUP_VERSION", "只支持双木牌配方版本 1。")
    _require((data["format"], data["scope"], data["units"]) == (FORMAT, SCOPE, "mm"),
             "配方格式、范围或单位错误。")
    _require(_project_ok(data["project"]), "配方原生工程名称不合法。")
    data["jobs"] = normalize_jobs(data["jobs"])
    _check_bindings(data["bindings"])
    return data


def write_setup(workspace: Path, name: str, project: str, jobs: list[dict], bindings: list[dict],
                check_live: Callable[[], None]) -> dict:
    path = _filename(workspace, name)
    _check_bindings(bindings)
    setup = {"format": FORMAT, "scope": SCOPE, "schema_version": VERSION, "units": "mm",
             "project": project, "jobs": jobs, "bindings": bindings}
    payload = _json(setup) + "\n"
    raw = payload.encode("utf-8")
    _require(len(raw) <= MAX_BYTES, "配方超过 32 KiB，未写入。")

    def verify(temporary):
        if temporary.read_bytes() != raw:
            raise WorkbenchError("IO_ERROR", "双木牌配方落盘与预期不符。")
        check_live()

    size = _atomic_write(path, lambda stream: stream.write(payload), verify=verify)
    return {"filename": path.name, "recipe_sha256": sha256(raw).hexdigest(), "bytes_written": size}


def read_setup(workspace: Path, name: str, expected_sha256: str):
    path = _filename(workspace, name)
    if not _digest_ok(expected_sha256):
        raise WorkbenchError("INVALID_ARGUMENT", "双木牌配方需提供可信的 64 位 SHA-256。")
    try:
        snapshot = _snapshot(workspace, path, MAX_BYTES, require_literal=True)
    except WorkbenchError as error:
        if error.code == "REFERENCE_FILE_CHANGED":
            raise WorkbenchError("PAIRED_SETUP_FILE_CHANGED", "读取期间双木牌配方已改变。") from error
        raise
    digest = sha256(snapshot.data).hexdigest()
    if digest != expected_sha256.lower():
        raise WorkbenchError("PAIRED_SETUP_SHA_MISMATCH", "配方字节与可信摘要不符。")
    return _parse(snapshot.data), digest, snapshot


def finish_read(workspace: Path, snapshot) -> None:
    try:
        snapshot.check_current(workspace)
    except WorkbenchError as error:
        raise WorkbenchError("PAIRED_SETUP_FILE_CHANGED", "复算期间双木牌配方已改变。") from error
