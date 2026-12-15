"""S14: order two independently verified sources for review, never for execution."""

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from . import cam, toolpath_model
from .document import WorkbenchError

SCOPE = "neutral_ordered_offline_job_review"
VERSION = 1
PLANAR = "saved_planar"
PAIR = "reviewed_pair"
SOURCE_KINDS = (PLANAR, PAIR)
MAX_PAGE = 100


def valid_id(value):
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value) is not None


def valid_digest(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value) is not None


def order_of(source_order):
    if (type(source_order) is not list or len(source_order) != 2
            or any(type(value) is not str for value in source_order) or set(source_order) != set(SOURCE_KINDS)):
        raise WorkbenchError("INVALID_ARGUMENT", "请明确排序已存二维和已核两道方案，各一次。")
    return tuple(source_order)


def guard_page(operation_id, review_hash, offset, limit):
    if (not valid_id(operation_id) or not valid_digest(review_hash) or type(offset) is not int
            or not 0 <= offset <= toolpath_model.MAX_STEPS or type(limit) is not int or not 1 <= limit <= MAX_PAGE):
        raise WorkbenchError("INVALID_ARGUMENT", "须提供整组摘要、原工序 ID 和每页 1 至 100 个动作的范围。")


def _json(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _invalid(message):
    return WorkbenchError("INVALID_ORDERED_JOB_SOURCE", message)


@dataclass(frozen=True, slots=True)
class Lane:
    path: toolpath_model.PathOperation
    mode: str
    original_scope: str
    original_hash: str
    model_sha256: str
    stock: dict
    parameters: dict
    warning_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Group:
    kind: str
    record_id: str
    scope: str
    digest: str
    provenance: dict
    lanes: tuple[Lane, ...]


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Typed original steps and an immutable summary, not a merged Toolpath."""

    operations: tuple[toolpath_model.PathOperation, ...]
    summary_json: str
    review_hash: str

    def summary(self):
        return json.loads(self.summary_json)

    def page(self, operation_id, review_hash, offset, limit):
        guard_page(operation_id, review_hash, offset, limit)
        if review_hash != self.review_hash:
            raise WorkbenchError("PREVIEW_MISMATCH", "工程修订、两来源顺序或动作已变化，请先重读整组摘要。")
        index = next((i for i, path in enumerate(self.operations) if path.operation_id == operation_id), None)
        if index is None:
            raise WorkbenchError("UNKNOWN_OPERATION", "此原工序不在当前整组复核内。")
        path = self.operations[index]
        if offset > len(path.steps):
            raise WorkbenchError("INVALID_ARGUMENT", "偏移超过本道实际动作数量。")
        end = offset + limit
        return self.summary() | {
            "page": {"operation_index": index, "operation_id": operation_id, "offset": offset,
                     "next_offset": end if end < len(path.steps) else None,
                     "steps": [{"index": i, **step.as_dict()} for i, step in enumerate(path.steps[offset:end], offset)]},
        }


def _validate_actions(path, safety_z):
    """Recheck the full nominal source, including its final retract, without creating moves."""
    cut = False
    for index, step in enumerate(path.steps):
        if not isinstance(step, toolpath_model.Motion) or step.path_ref is None or step.entity_id is None:
            raise _invalid(f"原工序 {path.operation_id} 动作 {index} 缺少计算来源或不是已有二维动作。")
        az, bz = step.start[2], step.end[2]
        if step.motion == "connect":
            ok = step.arc is None and az == bz == safety_z
        elif step.motion in ("approach", "drill"):
            ok = step.arc is None and az == safety_z and bz < 0
            cut |= step.motion == "drill"
        elif step.motion == "retract":
            ok = step.arc is None and az < 0 and bz == safety_z
        else:
            ok = step.motion == "cut" and az == bz < 0
            cut |= ok
        if not ok:
            raise _invalid(f"原工序 {path.operation_id} 动作 {index} 不符合原道层深或虚拟安全面。")
    if (not cut or path.steps[0].motion not in ("approach", "drill")
            or path.steps[-1].motion != "retract"):
        raise _invalid(f"原工序 {path.operation_id} 无完整的独立进退与切削。")


def _lane(model, source_kind, lane_index):
    path = model.path
    try:
        expected_source = "computed_offline_preview" if source_kind == PLANAR else toolpath_model.OFFLINE_RECIPE_SOURCE
        if (not isinstance(path, toolpath_model.PathOperation) or path.source.kind != expected_source
                or path.source.record_id != path.operation_id or not path.source.entity_ids
                or model.mode != model.parameters["mode"] or not valid_digest(model.original_hash)
                or not valid_digest(model.model_sha256)):
            raise _invalid(f"来源 {source_kind} 道 {lane_index} 的原工序身份不符。")
        wire = toolpath_model.Toolpath((path,)).as_dict()
        toolpath_model.parse_toolpath(wire)
        encoded = _json(wire).encode("utf-8")
        actual_sha = sha256(encoded).hexdigest()
        if actual_sha != model.model_sha256:
            raise _invalid(f"原工序 {path.operation_id} 的完整模型摘要不符。")
        _validate_actions(path, model.parameters["safety_z_mm"])
        steps = wire["operations"][0]["steps"]
        return ({
            "operation_id": path.operation_id, "mode": model.mode, "source_scope": model.original_scope,
            "source_model_hash": model.original_hash, "source_model_sha256": actual_sha,
            "action_sha256": cam.canonical_digest(steps), "source": path.source.as_dict(),
            "tool": path.tool.as_dict(), "frame": path.frame.as_dict(), "stock": model.stock,
            "parameters": model.parameters, "safety_z_mm": model.parameters["safety_z_mm"],
            "warning_codes": list(model.warning_codes),
            "step_count": len(steps), "arc_count": sum(step.arc is not None for step in path.steps),
            "action_counts": dict(Counter(step.motion for step in path.steps)),
        }, len(encoded))
    except WorkbenchError:
        raise
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as error:
        raise _invalid(f"来源 {source_kind} 道 {lane_index} 含不可验证的二维动作或声明。") from error


def _remember_definitions(known, row):
    for field in ("stock", "tool", "frame"):
        value = row[field]
        key = value[f"{field}_id"]
        # A work-frame stock box cannot establish the same stock when its
        # numerical coordinates are understood in different actual frames.
        definition = (value, {k: v for k, v in row["frame"].items() if k != "frame_id"}) if field == "stock" else value
        old = known[field].setdefault(key, (definition, row["operation_id"]))
        if old[0] != definition:
            raise WorkbenchError("ORDERED_JOB_IDENTITY_CONFLICT",
                                 f"{field} ID {key!r} 在原工序 {old[1]!r} 与 {row['operation_id']!r} 的定义冲突。")


def _transition(before, after):
    same = {key: before[key] == after[key] for key in ("stock", "tool", "frame")}
    checks = ["INTER_OPERATION_MOTION_UNRESOLVED"]
    for key, reason in (("stock", "STOCK_SETUP_UNRESOLVED"), ("tool", "TOOL_CHANGE_UNRESOLVED"),
                        ("frame", "WORK_FRAME_RELATION_UNRESOLVED")):
        if not same[key]:
            checks.append(reason)
    return {
        "from_operation_index": before["operation_index"], "from_operation_id": before["operation_id"],
        "to_operation_index": after["operation_index"], "to_operation_id": after["operation_id"],
        "cross_source": before["source_index"] != after["source_index"], "status": "unresolved",
        "same_declared_context": same, "unresolved_requirements": checks,
    }


def build(document_id, revision, groups):
    if (len(groups) != 2 or {group.kind for group in groups} != set(SOURCE_KINDS)
            or any(len(group.lanes) != (1 if group.kind == PLANAR else 2) for group in groups)):
        raise _invalid("复核必须有一个已存二维来源和一份完整已核两道方案。")
    record_ids = {group.record_id for group in groups}
    if len(record_ids) != 2:
        raise _invalid("两个来源的原记录 ID 重复，不能建立明确映射。")
    paths = tuple(model.path for group in groups for model in group.lanes)
    if any(not isinstance(path, toolpath_model.PathOperation) for path in paths):
        raise _invalid("非原生 S14 工序不能进入整组复核。")
    operation_ids = {path.operation_id for path in paths}
    if len(operation_ids) != 3 or any(
        model.path.operation_id in record_ids and (group.kind != PLANAR or model.path.operation_id != group.record_id)
        for group in groups for model in group.lanes
    ):
        raise _invalid("实际原工序或来源身份重复，不能建立明确映射。")
    count = sum(len(path.steps) for path in paths)
    if count > toolpath_model.MAX_STEPS:
        raise WorkbenchError("TOOLPATH_LIMIT", "整组三道原动作超出 S14 总上限，不返回部分结果。")

    lanes, sources, seen_entities, size = [], [], set(), 0
    known = {"stock": {}, "tool": {}, "frame": {}}
    for group_index, group in enumerate(groups):
        if not valid_id(group.record_id) or not valid_digest(group.digest):
            raise _invalid(f"来源 {group.kind} 缺少有效的原身份或摘要。")
        sources.append({
            "source_index": group_index, "kind": group.kind, "record_id": group.record_id, "scope": group.scope,
            "source_hash": group.digest, "provenance": group.provenance,
            "operation_ids": [model.path.operation_id for model in group.lanes],
        })
        for lane_index, model in enumerate(group.lanes):
            row, bytes_used = _lane(model, group.kind, lane_index)
            size += bytes_used
            if size > toolpath_model.MAX_JSON_BYTES:
                raise WorkbenchError("TOOLPATH_LIMIT", "整组三道模型合计超过离线字节上限，不返回部分结果。")
            entity_ids = set(model.path.source.entity_ids)
            shared = entity_ids & seen_entities
            if shared:
                raise _invalid(f"原对象 {min(shared)!r} 同时属于多道工序，未建立唯一映射。")
            seen_entities.update(entity_ids)
            _remember_definitions(known, row)
            lanes.append(row | {"operation_index": len(lanes), "source_index": group_index,
                                "source_operation_index": lane_index, "source_kind": group.kind,
                                "source_record_id": group.record_id})
    summary = {
        "scope": SCOPE, "schema_version": VERSION, "units": "mm", "document_id": document_id, "revision": revision,
        "source_order": [group.kind for group in groups], "sources": sources, "operations": lanes,
        "operation_count": len(lanes), "step_count": count,
        "transitions": [_transition(a, b) for a, b in zip(lanes, lanes[1:])],
        "inter_operation_motions_generated": False, "machine_ready": False, "writes_files": False,
        "supports_export": False, "executable_model": False,
    }
    review_hash = cam.canonical_digest(summary)
    summary_json = _json(summary | {"review_hash": review_hash})
    if size + len(summary_json.encode("utf-8")) > toolpath_model.MAX_JSON_BYTES:
        raise WorkbenchError("TOOLPATH_LIMIT", "整组原模型和复核摘要合计超过离线字节上限。")
    return Snapshot(paths, summary_json, review_hash)
