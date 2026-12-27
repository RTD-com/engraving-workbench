"""S29: bounded deterministic review of staged drawing-only edits."""

from dataclasses import dataclass, fields, replace
from fractions import Fraction
import json
from math import isfinite
from pathlib import Path

from .cam import canonical_digest
from .document import CONTOUR_ROLES, CamOperation, Document, Drawing, SavedMixedRecipePairPlan, WorkbenchError
from .geometry import (Arc, BezierPath, Circle, Line, Polyline, arc_span, bounds_of, bulge_span,
                       geometry_dict, geometry_type, number)
from .selection_candidates import valid_id

MAX_STEPS = 12
MAX_STEP_TARGETS = 32
MAX_TARGETS = 128
MAX_REPORT_POINTS = 4096
MAX_REPORT_BYTES = 1024 * 1024
MAX_DOCUMENT_ENTITIES = 20_000
MAX_STAGE_POINT_WORK = 240_000
MAX_OPERATION_REFS = 50_000
MAX_XY_MM = 10**12
TICKET_SECONDS = 300
_ABSOLUTE_MOVE_TOLERANCE = Fraction(1, 10**9)  # mm, independent of coordinate magnitude
_RELATIVE_MOVE_TOLERANCE = Fraction(1, 10**6)


@dataclass(frozen=True, slots=True)
class Move:
    entity_ids: tuple[str, ...]
    delta_mm: tuple[float, float]
    operation = "move_entities"

    def parameters(self):
        return {"entity_ids": list(self.entity_ids), "delta_mm": list(self.delta_mm)}


@dataclass(frozen=True, slots=True)
class AssignRoles:
    assignments: tuple[tuple[str, str | None], ...]
    operation = "set_contour_roles"

    @property
    def entity_ids(self):
        return tuple(key for key, _ in self.assignments)

    def parameters(self):
        return {"assignments": [{"entity_id": key, "role": role} for key, role in self.assignments]}


type Step = Move | AssignRoles


@dataclass(frozen=True, slots=True)
class Review:
    drawing: Drawing
    report: dict
    plan_hash: str


@dataclass(frozen=True, slots=True)
class Handoff:
    """Private managed-review binding, never reconstructed from client claims."""
    workspace_key: str
    intent_hash: str
    project_path: Path | None
    source_path: Path | None
    dirty: bool
    selection: tuple[str, ...]

    def current(self, doc: Document) -> bool:
        return (doc.project_path == self.project_path and doc.source_path == self.source_path
                and doc.dirty == self.dirty and doc.selection == self.selection)


@dataclass(frozen=True, slots=True)
class Ticket:
    id: str
    document: Document
    drawing: Drawing
    revision: int
    selection_epoch: int
    steps: tuple[Step, ...]
    plan_hash: str
    expires_at: float
    handoff: Handoff | None = None
    report_json: bytes | None = None


def _invalid(index, description):
    return WorkbenchError("INVALID_EDIT_PLAN", f"步骤 {index + 1}：{description}")


def _limit(message):
    return WorkbenchError("EDIT_PLAN_LIMIT", message)


def _ids(values, index):
    if (type(values) is not list or not 1 <= len(values) <= MAX_STEP_TARGETS
            or any(not valid_id(value) for value in values) or len(values) != len(set(values))):
        raise _invalid(index, f"请给 1 至 {MAX_STEP_TARGETS} 个不重复的完整对象 ID。")
    return tuple(values)


def _millimeters(raw, index):
    if type(raw) is not list or len(raw) != 2 or any(type(x) not in (int, float) for x in raw):
        raise _invalid(index, "平移必须给两个有限毫米数。")
    try:
        delta = tuple(number(value) for value in raw)
    except (ValueError, OverflowError) as exc:
        raise _invalid(index, "平移必须给两个有限毫米数。") from exc
    if any(abs(value) > MAX_XY_MM for value in delta):
        raise _invalid(index, "平移超过本入口的图纸毫米范围。")
    return tuple(0.0 if value == 0 else value for value in delta)


def parameters(steps) -> tuple[Step, ...]:
    if type(steps) is not list or not 1 <= len(steps) <= MAX_STEPS:
        raise WorkbenchError("INVALID_EDIT_PLAN", f"请给 1 至 {MAX_STEPS} 个按顺序的明确编辑步骤。")
    normalized = []
    for index, raw in enumerate(steps):
        if type(raw) is not dict or type(operation := raw.get("operation")) is not str:
            raise _invalid(index, "缺少明确的编辑类型。")
        if operation == Move.operation and raw.keys() == {"operation", "entity_ids", "delta_mm"}:
            normalized.append(Move(_ids(raw["entity_ids"], index), _millimeters(raw["delta_mm"], index)))
        elif operation == AssignRoles.operation and raw.keys() == {"operation", "assignments"}:
            entries = raw["assignments"]
            if (type(entries) is not list or not 1 <= len(entries) <= MAX_STEP_TARGETS
                    or any(type(row) is not dict or row.keys() != {"entity_id", "role"} for row in entries)):
                raise _invalid(index, "轮廓角色需要明确的对象 ID 与角色（可用 null 清除）。")
            ids = _ids([row["entity_id"] for row in entries], index)
            roles = [row["role"] for row in entries]
            if any(role is not None and (type(role) is not str or role not in CONTOUR_ROLES) for role in roles):
                raise _invalid(index, "轮廓角色不受支持。")
            normalized.append(AssignRoles(tuple(zip(ids, roles, strict=True))))
        else:
            raise _invalid(index, "只支持明确 ID 的毫米平移和轮廓角色，不允许附带其它字段。")
    if sum(len(step.entity_ids) for step in normalized) > MAX_TARGETS:
        raise _limit("全部步骤的对象引用数超限（含跨步骤重复）。")
    return tuple(normalized)


def _weight(geometry):
    if isinstance(geometry, BezierPath):
        return len(geometry.points)
    if isinstance(geometry, Polyline):
        return len(geometry.vertices)
    return 2 if isinstance(geometry, Line) else 1


def _bounded(value):
    return type(value) in (int, float) and isfinite(value) and abs(value) <= MAX_XY_MM


def _geometry(geometry):
    """Physical location controls and exact native parameters that may not change."""
    match geometry:
        case Line(start, end):
            return (start, end), ()
        case Circle(center, radius):
            return (center,), (radius,)
        case Arc(center, radius, start, end):
            return (center,), (radius, start, end)
        case Polyline(vertices, closed):
            return tuple(v.xy for v in vertices), (closed, *(v.bulge for v in vertices))
        case BezierPath(points):
            return points, ()
        case _:
            raise ValueError("无法核对这种几何的平移。")


def _witness_arc(span):
    # No circular data is flattened. Reject a result whose represented controls
    # cannot resolve the circular diameter or whose distinct ends have collapsed.
    for axis in span.center:
        if not axis - span.radius < axis < axis + span.radius:
            raise ValueError("圆或弧在该坐标精度下退化。")
    if not 0 < abs(span.sweep) <= 360 or (abs(span.sweep) < 360
            and span.at(span.start) == span.at(span.start + span.sweep)):
        raise ValueError("弧的端点或扫角无法区分。")


def _preserve_axis_order(before, after):
    # Sorting by (source, destination) compares the most restrictive pair
    # between each consecutive group of equal source coordinates, in O(n log n).
    pairs = tuple(zip(before, after, strict=True))
    for axis in (0, 1):
        ordered = sorted((a[axis], b[axis]) for a, b in pairs)
        if any(old < old_next and not new < new_next
               for (old, new), (old_next, new_next) in zip(ordered, ordered[1:])):
            raise ValueError("平移会吞掉、反转或折叠原几何的非零单轴跨度。")


def _arc_axes(before, after):
    # Actual represented endpoints and in-sweep cardinal extremes, not a chord.
    extremes = [angle for angle in (0., 90., 180., 270.) if before.includes(angle)]
    def positions(span):
        return tuple(span.at(angle) for angle in (span.start, span.start + span.sweep, *extremes))
    _preserve_axis_order(positions(before), positions(after))


def _verify_move(before, after, delta):
    before_points, invariants = _geometry(before)
    after_points, target = _geometry(after)
    if type(before) is not type(after) or invariants != target or len(before_points) != len(after_points):
        raise ValueError("平移改变了原几何的类型、参数或点数。")
    expected = tuple(map(Fraction, delta))
    limits = tuple(min(_ABSOLUTE_MOVE_TOLERANCE, abs(gap) * _RELATIVE_MOVE_TOLERANCE) for gap in expected)
    for a, b in zip(before_points, after_points, strict=True):
        for left, right, requested, tolerance in zip(a, b, expected, limits, strict=True):
            actual = Fraction(right) - Fraction(left)
            if (requested and actual * requested <= 0) or abs(actual - requested) > tolerance:
                raise ValueError("实际移动被吞掉、改变方向或超过固定毫米/相对误差上限。")
    _preserve_axis_order(before_points, after_points)
    if isinstance(after, Line) and after.start == after.end:
        raise ValueError("直线的两个端点在当前坐标精度下重合。")
    if isinstance(after, Circle):
        for axis in after.center:
            if not axis - after.radius < axis < axis + after.radius:
                raise ValueError("圆在该坐标精度下退化。")
    elif isinstance(after, Arc):
        if not 0 < abs(after.end_angle - after.start_angle) <= 360:
            raise ValueError("原圆弧角差超出可核范围。")
        span = arc_span(after)
        _witness_arc(span)
        _arc_axes(arc_span(before), span)
    elif isinstance(after, Polyline):
        for (original_a, original_b), (a, b) in zip(before.segments(), after.segments(), strict=True):
            if a.xy == b.xy:
                raise ValueError("多段线的相邻顶点在当前坐标精度下重合。")
            if a.bulge:
                span = bulge_span(a, b)
                if span is None:
                    raise ValueError("多段线的弧无法可靠保留。")
                original = bulge_span(original_a, original_b)
                if original is None or original.sweep != span.sweep:
                    raise ValueError("多段线的有向原弧无法保持。")
                _witness_arc(span)
                _arc_axes(original, span)
    elif isinstance(after, BezierPath) and any(a[0] == a[-1] for a in after.spans()):
        raise ValueError("Bézier 段的两个锚点在当前坐标精度下重合。")


def _state(entity, role):
    geometry = entity.geometry
    positions, _ = _geometry(geometry)
    bounds = bounds_of(geometry).as_dict()
    if (any(not _bounded(v) for xy in positions for v in xy)
            or any(not _bounded(bounds[key]) for key in ("min_x", "min_y", "max_x", "max_y"))):
        raise ValueError("对象控制点或外框超过本入口的图纸毫米范围。")
    return {"geometry": {"type": geometry_type(geometry), **geometry_dict(geometry)},
            "bounds_mm": bounds, "role": role}


def _verify_scope(step, original, drawing, old_roles, roles):
    # Fail closed for every Drawing field except the two permitted by S29.
    # In particular, R12 source/trace records and future metadata cannot be
    # silently discarded by the final projection if a stage writes to them.
    changed_fields = [field.name for field in fields(Drawing)
                      if field.name not in {"entities", "contour_roles"}
                      and getattr(original, field.name) is not getattr(drawing, field.name)]
    if changed_fields:
        raise WorkbenchError("EDIT_SCOPE_CHANGED",
                             "阶段编辑改变了约定之外的工程字段：" + "、".join(changed_fields))
    wanted = set(step.entity_ids)
    if isinstance(step, AssignRoles):
        permitted = old_roles.copy()
        for key, role in step.assignments:
            if role is None:
                permitted.pop(key, None)
            else:
                permitted[key] = role
        if drawing.entities is not original.entities or permitted != roles:
            raise WorkbenchError("EDIT_SCOPE_CHANGED", "角色步骤改变了约定之外的几何或角色。")
    elif (old_roles != roles or len(original.entities) != len(drawing.entities)
          or any(old.id != new.id or old.layer != new.layer or old.color != new.color
                 or (old.id not in wanted and old != new)
                 for old, new in zip(original.entities, drawing.entities, strict=True))):
        raise WorkbenchError("EDIT_SCOPE_CHANGED", "平移改变了约定之外的结构、角色、对象属性或几何。")


def _step_evidence(shadow, staged, step, index):
    original = shadow.document.drawing
    original_roles = dict(original.contour_roles)
    before = {key: _state(staged[key], original_roles.get(key)) for key in step.entity_ids}
    if isinstance(step, Move):
        shadow.move_entities(**step.parameters(), **shadow.guard())
    else:
        shadow.set_contour_roles(**step.parameters(), **shadow.guard())
    drawing = shadow.document.drawing
    roles = dict(drawing.contour_roles)
    _verify_scope(step, original, drawing, original_roles, roles)
    if drawing.entities is not original.entities:
        live = {entity.id: entity for entity in drawing.entities if entity.id in before}
    else:
        live = {key: staged[key] for key in before}
    effects = []
    for key in step.entity_ids:
        if isinstance(step, Move) and any(step.delta_mm):
            try:
                _verify_move(staged[key].geometry, live[key].geometry, step.delta_mm)
            except (ValueError, TypeError, OverflowError) as exc:
                raise WorkbenchError("UNREPRESENTABLE_EDIT", f"对象 {key}：{exc}") from exc
        after = _state(live[key], roles.get(key))
        effects.append({"entity_id": key, "changed": before[key] != after, "before": before[key], "after": after})
    staged.update(live)
    return {"index": index, "operation": step.operation, "parameters": step.parameters(), "effects": effects}


def stale_project_plans(commands) -> dict[str, dict]:
    """Use the same S21 source checks as reopening, never replay or activate a recipe."""
    drawing = commands.document.drawing
    # The two paired variants share a slot, but not an inspector. A draft is
    # only a rebind candidate, not a confirmed plan. Each named kind has one slot.
    mixed = isinstance(drawing.recipe_pair_plan, SavedMixedRecipePairPlan)
    inspections = (
        (drawing.recipe_pair_plan, "mixed_recipe_pair" if mixed else "recipe_pair",
         commands.inspect_project_mixed_recipe_pair_plan if mixed else commands.inspect_project_recipe_pair_plan),
        (drawing.capsule_contour_plan, "capsule_contour", commands.inspect_project_capsule_contour_plan),
        (drawing.convex_line_contour_plan, "convex_line_contour", commands.inspect_project_convex_line_contour_plan),
        (drawing.split_convex_recipe_pair_plan, "split_convex_recipe_pair",
         commands.inspect_project_split_convex_recipe_pair_plan),
        (drawing.rectangle_contour_plan, "rectangle_contour", commands.inspect_project_rectangle_contour_plan),
        (drawing.r12_trace_plan, "r12_trace", commands.inspect_project_r12_trace_plan),
    )
    stale = {}
    for plan, kind, inspect in inspections:
        if plan is None:
            continue
        status = inspect(**commands.guard())
        if status["status"] == "stale":
            issues = status["source_issues"]
            stale[kind] = {"kind": kind, "name": plan.name, "plan_id": plan.id, "record_hash": plan.record_hash,
                           "status": "stale", "source_issue_count": status.get("source_issue_count", len(issues)),
                           "source_issues": issues}
        elif status["status"] != "ready_to_recalculate":
            raise WorkbenchError("INVALID_EDIT_SOURCE", "无法核实已保存方案的原件状态。")
    return stale


def _operation_reviews(original_doc, review_doc, original, final, changed_ids, check_cam):
    if not changed_ids:
        return [], []
    before_roles, after_roles = dict(original_doc.drawing.contour_roles), dict(review_doc.drawing.contour_roles)
    newly_stale, related = [], []
    for op in original_doc.drawing.cam_operations:
        # Only planar geometry/role dependencies are mutable by these steps.
        if not isinstance(op, CamOperation) or changed_ids.isdisjoint(op.entity_ids):
            continue
        before, _ = check_cam(original_doc, op, index=original, roles=before_roles)
        after, _ = check_cam(review_doc, op, index=final, roles=after_roles)
        newly = not before["stale"] and before["dependency_status"] == "current" and after["stale"]
        if newly:
            newly_stale.append({name: after[name] for name in ("operation_id", "kind", "enabled", "stale_reasons")})
        related.append({
            "operation_id": after["operation_id"], "kind": after["kind"], "enabled": after["enabled"],
            "affected_entity_ids": list(dict.fromkeys(key for key in op.entity_ids if key in changed_ids)),
            "before": {name: before[name] for name in ("stale", "dependency_status", "stale_reasons")},
            "after": {name: after[name] for name in ("stale", "dependency_status", "stale_reasons")},
            "newly_stale": newly,
        })
    return newly_stale, related


def net_effects(report):
    """Project first/last values from the bound step evidence; never recalculate geometry."""
    by_id = {}
    affected = set(report["affected_entity_ids"])
    for step in report["steps"]:
        for effect in step["effects"]:
            key = effect["entity_id"]
            row = by_id.setdefault(key, {"entity_id": key, "before": effect["before"],
                                        "after": effect["after"], "changed": key in affected,
                                        "intermediate_changed": False})
            row["after"] = effect["after"]
            row["intermediate_changed"] |= effect["changed"]
    return tuple(by_id[key] for key in report["targeted_entity_ids"])


def build(shadow, steps: tuple[Step, ...], context: dict, check_cam) -> Review:
    base = shadow.document.drawing
    if len(base.entities) > MAX_DOCUMENT_ENTITIES:
        raise _limit("图纸对象数超出这个有界编辑入口的范围。")
    if sum(_weight(entity.geometry) for entity in base.entities) * len(steps) > MAX_STAGE_POINT_WORK:
        raise _limit("整批编辑的几何检查预算超限，请缩小范围。")
    if sum(len(op.entity_ids) for op in base.cam_operations if isinstance(op, CamOperation)) > MAX_OPERATION_REFS:
        raise _limit("已存二维工序依赖引用过多，无法完整检查。")
    initial = {e.id: e for e in base.entities}
    if len(initial) != len(base.entities):
        raise WorkbenchError("INVALID_EDIT_SOURCE", "图纸含重复对象 ID，无法准确分配编辑。")
    already_stale = stale_project_plans(shadow)
    staged = initial.copy()
    target_ids = list(dict.fromkeys(key for step in steps for key in step.entity_ids))
    work, reviewed = 0, []
    for index, step in enumerate(steps):
        try:
            # Use the existing Commands identity/layer error before evidence generation.
            for key in step.entity_ids:
                if key not in staged:
                    raise WorkbenchError("UNKNOWN_ENTITY", f"对象 {key} 不在当前图纸。")
            shadow._require_editable(shadow.document, [staged[key] for key in step.entity_ids])
            work += sum(2 * _weight(staged[key].geometry) for key in step.entity_ids)
            if work > MAX_REPORT_POINTS:
                raise _limit("报告中的前后几何点数超限，请拆成多个明确计划。")
            reviewed.append(_step_evidence(shadow, staged, step, index))
        except WorkbenchError as exc:
            raise WorkbenchError(exc.code, f"步骤 {index + 1}：{exc}") from exc
        except (ValueError, TypeError, OverflowError) as exc:
            raise _invalid(index, str(exc)) from exc
    after = shadow.document.drawing
    old_roles, new_roles = dict(base.contour_roles), dict(after.contour_roles)
    affected = [key for key in target_ids if initial[key] != staged[key] or old_roles.get(key) != new_roles.get(key)]
    # A→B→A plans and pure no-ops retain the exact prior Drawing and its history.
    final_drawing = base if not affected else replace(
        base, entities=after.entities if base.entities != after.entities else base.entities,
        contour_roles=after.contour_roles if old_roles != new_roles else base.contour_roles,
    )
    # Compare the exact final drawing that would be published, including all
    # retained metadata. No path calculation or saved-operation change here.
    newly_stale, related = _operation_reviews(Document(base), Document(final_drawing),
                                              initial, staged, set(affected), check_cam)
    report = {"scope": "edit_transaction_preview", "schema_version": 1, **context, "units": "mm",
              "changed": bool(affected), "targeted_entity_ids": target_ids, "affected_entity_ids": affected,
              "steps": reviewed, "newly_stale_operations": newly_stale}
    if related:
        # This compact optional evidence participates in the plan hash; the
        # existing confirmation response and no-unrelated-operation report shape remain.
        report["related_operation_reviews"] = related
    if affected:
        # Inspect exactly the snapshot that will be committed, not an intermediate step.
        shadow.document = Document(final_drawing)
        new_plans = [row for kind, row in stale_project_plans(shadow).items() if kind not in already_stale]
        if new_plans:  # Keep historical unaffected report bodies and digests.
            report["newly_stale_project_plans"] = new_plans
    try:
        if len(json.dumps(report, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()) > MAX_REPORT_BYTES:
            raise _limit("完整编辑报告过大，请拆分计划。")
        digest = canonical_digest(report)
    except (ValueError, TypeError, OverflowError) as exc:
        raise WorkbenchError("INVALID_EDIT_SOURCE", f"编辑报告含不可表示的原图参数：{exc}") from exc
    return Review(final_drawing, report, digest)
