"""Document identity, selection and edit history."""

from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING
import re
from uuid import uuid4

from . import design_paint, dimension_records, spatial_design
from .geometry import Geometry, geometry_dict, geometry_type, number
from .height_grid import HeightGrid, validate_grids

if TYPE_CHECKING:
    from .r12_source_index import R12SourceIndex


class WorkbenchError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Layer:
    name: str
    color: int = 7
    off: bool = False
    frozen: bool = False
    locked: bool = False

    @property
    def visible(self) -> bool:
        return not (self.off or self.frozen)

    def as_dict(self) -> dict:
        return {"name": self.name, "color": self.color, "off": self.off,
                "frozen": self.frozen, "locked": self.locked}


@dataclass(frozen=True, slots=True)
class Entity:
    id: str
    geometry: Geometry
    layer: str = "0"
    color: int = 256

    def as_dict(self) -> dict:
        return {"id": self.id, "type": geometry_type(self.geometry),
                "layer": self.layer, "color": self.color, **geometry_dict(self.geometry)}


@dataclass(frozen=True, slots=True)
class CamOperation:
    id: str
    request_id: str
    plan_hash: str
    source_hash: str
    entity_ids: tuple[str, ...]
    settings_json: str
    machining_setup_json: str | None = None
    enabled: bool = True
    dependency_hash: str | None = None
    process_group: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True, slots=True)
class ReliefOperation:
    """Saved S20 configuration, never cached coordinates or verifier evidence."""

    id: str
    request_id: str
    plan_hash: str
    source_hash: str
    grid_id: str
    settings_json: str
    dependency_hash: str
    request_hash: str
    enabled: bool = True
    process_group: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True, slots=True)
class LReliefOperation(ReliefOperation):
    """Explicit L boundary recipe, not a rectangular operation or saved motion."""

    corner_cutout_work_mm: tuple[float, float, float, float] = field(kw_only=True)



@dataclass(frozen=True, slots=True)
class KeepoutReliefOperation(ReliefOperation):
    """Explicit internal keep-out; declarations only, not a saved path or a rectangle/L alias."""

    keepout_work_mm: tuple[float, float, float, float] = field(kw_only=True)


@dataclass(frozen=True, slots=True)
class TwoToolReliefOperation(ReliefOperation):
    """One confirmed pair of independent offline declarations, never a runnable path."""


@dataclass(frozen=True, slots=True)
class RoughBallReliefOperation(ReliefOperation):
    """Independent flat rough and ball finish declarations, not a path or v17."""


type SavedCamOperation = CamOperation | ReliefOperation


@dataclass(frozen=True, slots=True)
class SavedRecipePairDraft:
    """One named, inactive archive of input declarations; not a CAM operation."""

    id: str
    name: str
    preset_json: str
    record_hash: str


@dataclass(frozen=True, slots=True)
class SavedRecipePairPlan:
    """One explicitly reviewed offline process; recipes, never cached motion."""

    id: str
    name: str
    preset_json: str
    stored_roles: tuple[tuple[str, str | None], ...]
    record_hash: str


@dataclass(frozen=True, slots=True)
class SavedMixedRecipePairPlan:
    """Isolated S21 record in the same slot; no portable preset or cached motion."""

    id: str
    name: str
    declaration_json: str
    record_hash: str


@dataclass(frozen=True, slots=True)
class SavedSplitConvexRecipePairPlan:
    """Confirmed split-LINE clearing and trace, separate from both old paired plan variants."""

    id: str
    name: str
    declaration_json: str
    record_hash: str


@dataclass(frozen=True, slots=True)
class SavedCapsuleContourPlan:
    """One verified offline four-source recipe, never cached motion or active CAM."""

    id: str
    name: str
    recipe_json: str
    sources: tuple[tuple[str, str, str | None], ...]
    record_hash: str


@dataclass(frozen=True, slots=True)
class SavedConvexLineContourPlan:
    """One separately confirmed original-LINE declaration, never cached motion or active CAM."""

    id: str
    name: str
    recipe_json: str
    sources: tuple[tuple[str, str, str | None], ...]
    record_hash: str


@dataclass(frozen=True, slots=True)
class SavedRectangleContourPlan:
    """One separately confirmed native axis-aligned LINE recipe, never cached motion."""

    id: str
    name: str
    recipe_json: str
    sources: tuple[tuple[str, str, str | None], ...]
    record_hash: str


@dataclass(frozen=True, slots=True)
class SavedR12TracePlan:
    """One named original-order trial, with reference identities and settings only."""

    id: str
    name: str
    recipe_json: str
    source_json: str
    record_hash: str


type AffineXY = tuple[float, float, float, float, float, float]
IDENTITY_XY: AffineXY = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
MAX_PROJECT_METADATA_ROWS = 4096
CONTOUR_ROLES = ("on_line", "region", "outline", "ignore")
PROJECT_UNITS = "mm"


@dataclass(frozen=True, slots=True)
class DrawingGroup:
    id: str
    name: str
    entity_ids: tuple[str, ...] = ()
    parent_id: str | None = None

    # Group links are organizational; a collection is also a design-boundary set.
    # Never infer a valid fill or toolpath from this tag; classify the current geometry.
    kind: str = "group"

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "parent_id": self.parent_id,
                "entity_ids": list(self.entity_ids)}


@dataclass(frozen=True, slots=True)
class DrawingSource:
    """Import provenance. The Drawing geometry is already in project millimetres."""

    id: str
    kind: str
    source_unit: str
    unit_basis: str
    to_project_mm: AffineXY
    entity_ids: tuple[str, ...]

    def as_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "source_unit": self.source_unit,
                "unit_basis": self.unit_basis, "to_project_mm": list(self.to_project_mm),
                "entity_ids": list(self.entity_ids)}


@dataclass(frozen=True, slots=True)
class Drawing:
    layers: tuple[Layer, ...] = (Layer("0"),)
    entities: tuple[Entity, ...] = ()
    cam_operations: tuple[SavedCamOperation, ...] = ()
    groups: tuple[DrawingGroup, ...] = ()
    sources: tuple[DrawingSource, ...] = ()
    height_grids: tuple[HeightGrid, ...] = ()
    contour_roles: tuple[tuple[str, str], ...] = ()
    recipe_pair_draft: SavedRecipePairDraft | None = None
    recipe_pair_plan: SavedRecipePairPlan | SavedMixedRecipePairPlan | None = None
    capsule_contour_plan: SavedCapsuleContourPlan | None = None
    convex_line_contour_plan: SavedConvexLineContourPlan | None = None
    split_convex_recipe_pair_plan: SavedSplitConvexRecipePairPlan | None = None
    rectangle_contour_plan: SavedRectangleContourPlan | None = None
    r12_source_index: "R12SourceIndex | None" = None
    r12_trace_plan: SavedR12TracePlan | None = None
    design_paints: tuple[design_paint.DesignPaint, ...] = ()
    dimensions: tuple[dimension_records.Dimension, ...] = ()

    spatial_objects: tuple[spatial_design.SpatialObject, ...] = ()
    spatial_curve_links: tuple = ()
    surface_recipes: tuple = ()
    scan_history: tuple = ()
    sculpt_layers: tuple = ()
    process_catalog: tuple = ()
    fixture_setup_json: str | None = None
    path_edits_json: str | None = None

    def with_import_source(self, kind: str, source_unit: str, unit_basis: str,
                           to_project_mm: AffineXY = IDENTITY_XY) -> "Drawing":
        if not self.entities:
            return self
        source = DrawingSource(uuid4().hex, kind, source_unit, unit_basis, to_project_mm,
                               tuple(entity.id for entity in self.entities))
        result = replace(self, sources=self.sources + (source,))
        validate_project_metadata(result)
        return result


def _metadata_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value) is not None


def _members(values: object, live: set[str], seen: set[str], role: str) -> None:
    if (type(values) is not tuple or len(values) > len(live)
            or any(not isinstance(value, str) or value not in live for value in values)):
        raise ValueError(f"{role}引用了不存在或非法的实体 ID。")
    for value in values:
        if value in seen:
            raise ValueError(f"{role}的实体成员重复。")
        seen.add(value)


def _check_affine(values: object) -> None:
    if type(values) is not tuple or len(values) != 6:
        raise ValueError("来源坐标变换需要六个有限数。")
    a, b, _, c, d, _ = (Fraction(number(value)) for value in values)
    # Rank of the stored binary values, without product overflow or rounding.
    if a * d == b * c:
        raise ValueError("来源坐标变换不可逆。")


def validate_project_metadata(drawing: Drawing) -> None:
    """Validate design metadata without treating old CAM refs as live memberships."""
    if drawing.path_edits_json is not None:
        import json
        from .path_edit import native
        raw=drawing.path_edits_json
        if type(raw) is not str or len(raw)>262144 or native(json.loads(raw))!=raw:
            raise ValueError("路径编辑意图不是有效的工程记录。")
    if drawing.process_catalog != ():
        from .process_catalog import validate as validate_process_catalog
        validate_process_catalog(drawing.process_catalog)
    if drawing.fixture_setup_json is not None:
        import json as fixture_json
        from .fixture_setup import encode
        raw = drawing.fixture_setup_json
        if type(raw) is not str or encode(fixture_json.loads(raw), drawing.process_catalog) != raw:
            raise ValueError("工程装夹声明格式无效。")
    if drawing.r12_source_index is not None:
        from . import r12_source_index
        r12_source_index.validate(drawing)
    validate_grids(drawing.height_grids, (item.id for item in drawing.entities))
    if drawing.spatial_objects != ():
        spatial_design.validate_records(drawing.spatial_objects, (
            item.id for collection in (drawing.entities, drawing.height_grids) for item in collection
        ))
    if drawing.sculpt_layers != ():
        from .sculpt_layers import validate as validate_sculpt_layers
        validate_sculpt_layers(drawing)
    if drawing.scan_history != ():
        from .scan_mesh import validate_history
        validate_history(drawing)
    if drawing.surface_recipes != ():
        from .basic_surface import validate_surfaces
        validate_surfaces(drawing)
    if drawing.spatial_curve_links != ():
        from .spatial_curve import validate_links
        validate_links(drawing)
    if drawing.recipe_pair_draft is not None and not isinstance(drawing.recipe_pair_draft, SavedRecipePairDraft):
        raise ValueError("工程离线配方草稿记录无效。")
    if (drawing.recipe_pair_plan is not None
            and not isinstance(drawing.recipe_pair_plan, (SavedRecipePairPlan, SavedMixedRecipePairPlan))):
        raise ValueError("工程已核离线方案记录无效。")
    if drawing.capsule_contour_plan is not None and not isinstance(drawing.capsule_contour_plan, SavedCapsuleContourPlan):
        raise ValueError("工程四件长圆离线方案记录无效。")
    if drawing.convex_line_contour_plan is not None and type(drawing.convex_line_contour_plan) is not SavedConvexLineContourPlan:
        raise ValueError("工程斜边凸闭环离线方案记录无效。")
    if (drawing.split_convex_recipe_pair_plan is not None
            and type(drawing.split_convex_recipe_pair_plan) is not SavedSplitConvexRecipePairPlan):
        raise ValueError("工程沿线与斜凸原 LINE 已核方案记录无效。")
    if drawing.rectangle_contour_plan is not None and type(drawing.rectangle_contour_plan) is not SavedRectangleContourPlan:
        raise ValueError("工程四线矩形离线声明无效。")
    if (drawing.r12_trace_plan is not None
            and (type(drawing.r12_trace_plan) is not SavedR12TracePlan or drawing.r12_source_index is None)):
        raise ValueError("原序沿线离线声明须随原 R12 来源索引保存。")
    if (type(drawing.groups) is not tuple or type(drawing.sources) is not tuple
            or max(len(drawing.groups), len(drawing.sources)) > MAX_PROJECT_METADATA_ROWS):
        raise ValueError("分组或来源列表无效或超出数量限制。")
    roles = drawing.contour_roles
    if type(roles) is not tuple or len(roles) > MAX_PROJECT_METADATA_ROWS:
        raise ValueError("轮廓角色列表无效或超限。")
    dimension_records.validate_dimensions(drawing.dimensions)
    # Missing targets are supported, ambiguous identities are not. Do not
    # prune or silently rebind an orphan: it must survive undo and reopening.
    if drawing.dimensions and len({e.id for e in drawing.entities}) != len(drawing.entities):
        raise ValueError("实体 ID 重复，不能确定标注关联对象。")
    design_paint.validate_styles(drawing.design_paints)
    if drawing.design_paints:
        design_paint.validate_bindings(drawing.design_paints, drawing.entities)
    if not (drawing.groups or drawing.sources or roles):
        return
    live = {entity.id for entity in drawing.entities}
    if len(live) != len(drawing.entities):
        raise ValueError("实体 ID 重复，不能绑定分组、来源或角色。")
    from .editable_text import EditableText
    native_text_ids = {e.id for e in drawing.entities if isinstance(e.geometry, EditableText)} if roles else set()
    assigned = set()
    for assignment in roles:
        if type(assignment) is not tuple or len(assignment) != 2:
            raise ValueError("轮廓角色需要一个实体 ID 和一个角色。")
        entity_id, role = assignment
        if type(entity_id) is not str or entity_id not in live or entity_id in assigned or role not in CONTOUR_ROLES:
            raise ValueError("轮廓角色的引用或取值无效，或实体被重复分配。")
        if entity_id in native_text_ids and role != "ignore":
            raise ValueError("可编辑文字不允许用作切削轮廓。")
        assigned.add(entity_id)
    parents, grouped = {}, set()
    for group in drawing.groups:
        if not isinstance(group, DrawingGroup) or not _metadata_id(group.id) or group.id in parents:
            raise ValueError("分组 ID 无效或重复。")
        if (not isinstance(group.name, str) or not 1 <= len(group.name) <= 160
                or not group.name.strip() or not group.name.isprintable()):
            raise ValueError("分组名称无效。")
        if type(group.kind) is not str or group.kind not in ("group", "collection"):
            raise ValueError("未知的设计组类型。")
        if group.parent_id is not None and not _metadata_id(group.parent_id):
            raise ValueError("父组 ID 无效。")
        _members(group.entity_ids, live, grouped, "分组")
        parents[group.id] = group.parent_id
    checked = set()
    for group_id in parents:
        chain = set()
        while group_id is not None and group_id not in checked:
            if group_id in chain:
                raise ValueError("分组包含循环父子关系。")
            if group_id not in parents:
                raise ValueError("分组引用了不存在的父组。")
            chain.add(group_id)
            group_id = parents[group_id]
        checked.update(chain)
    source_ids, sourced = set(), set()
    for source in drawing.sources:
        if not isinstance(source, DrawingSource) or not _metadata_id(source.id) or source.id in source_ids:
            raise ValueError("来源 ID 无效或重复。")
        if not isinstance(source.kind, str) or re.fullmatch(r"[a-z][a-z0-9_-]{0,23}", source.kind) is None:
            raise ValueError("来源格式标识无效。")
        if (not isinstance(source.source_unit, str)
                or re.fullmatch(r"(mm|cm|m|in|ft|dxf-[1-9][0-9]?)", source.source_unit) is None
                or not isinstance(source.unit_basis, str)
                or source.unit_basis not in ("header", "explicit", "known_format")):
            raise ValueError("来源单位或单位依据无效。")
        _check_affine(source.to_project_mm)
        _members(source.entity_ids, live, sourced, "来源")
        source_ids.add(source.id)


def _keep_live_metadata(previous: Drawing, edited: Drawing) -> Drawing:
    # Prune inherited metadata when commands remove geometry. A caller
    # replacing metadata must supply valid new refs rather than losing them
    # silently. Historical CAM, recipe draft and reviewed plan refs are intentionally not pruned.
    inherited_groups = bool(previous.groups) and previous.groups is edited.groups
    inherited_sources = bool(previous.sources) and previous.sources is edited.sources
    inherited_roles = bool(previous.contour_roles) and previous.contour_roles is edited.contour_roles
    inherited_paints = bool(previous.design_paints) and previous.design_paints is edited.design_paints
    if inherited_paints and edited.entities is not previous.entities:
        # Removing only a hole changes what a fill means. Drop the whole group
        # on missing members or layer separation; normal undo restores the group.
        layers = {e.id: e.layer.casefold() for e in edited.entities}
        surviving = tuple(p for p in edited.design_paints if all(k in layers for k in p.ids)
                          and (p.fill_rgb is None or len({layers[k] for k in p.ids}) == 1))
        if len(surviving) != len(edited.design_paints):
            edited = replace(edited, design_paints=surviving)
    if previous.entities is not edited.entities and (inherited_groups or inherited_sources or inherited_roles):
        removed = {e.id for e in previous.entities}.difference(e.id for e in edited.entities)
        if removed:
            def prune(rows):
                return tuple(replace(row, entity_ids=tuple(e for e in row.entity_ids if e not in removed))
                             if removed.intersection(row.entity_ids) else row for row in rows)

            edited = replace(edited, groups=prune(edited.groups) if inherited_groups else edited.groups,
                             sources=prune(edited.sources) if inherited_sources else edited.sources,
                             contour_roles=tuple(row for row in edited.contour_roles if row[0] not in removed)
                             if inherited_roles else edited.contour_roles)
    if (edited.groups is not previous.groups or edited.sources is not previous.sources
            or edited.height_grids is not previous.height_grids or edited.contour_roles is not previous.contour_roles
            or edited.recipe_pair_draft is not previous.recipe_pair_draft
            or edited.recipe_pair_plan is not previous.recipe_pair_plan
            or edited.capsule_contour_plan is not previous.capsule_contour_plan
            or edited.convex_line_contour_plan is not previous.convex_line_contour_plan
            or edited.split_convex_recipe_pair_plan is not previous.split_convex_recipe_pair_plan
            or edited.rectangle_contour_plan is not previous.rectangle_contour_plan
            or edited.r12_source_index is not previous.r12_source_index
            or edited.r12_trace_plan is not previous.r12_trace_plan
            or edited.spatial_objects is not previous.spatial_objects
            or edited.spatial_curve_links is not previous.spatial_curve_links
            or edited.surface_recipes is not previous.surface_recipes
            or edited.sculpt_layers is not previous.sculpt_layers
            or edited.process_catalog is not previous.process_catalog
            or edited.path_edits_json != previous.path_edits_json
            or edited.fixture_setup_json != previous.fixture_setup_json
            or edited.scan_history is not previous.scan_history
            or (edited.spatial_objects and edited.entities is not previous.entities)
            or edited.dimensions is not previous.dimensions
            or (edited.dimensions and edited.entities is not previous.entities)
            or edited.design_paints is not previous.design_paints
            or (edited.design_paints and edited.entities is not previous.entities)
            or (edited.r12_source_index is not None and edited.entities is not previous.entities)
            or ((edited.height_grids or edited.contour_roles) and edited.entities is not previous.entities)):
        validate_project_metadata(edited)
    return edited


class Document:
    def __init__(self, drawing: Drawing = Drawing(), *, source_path: Path | None = None,
                 project_path: Path | None = None):
        self.id = uuid4().hex
        self.revision = 0
        self.source_path = source_path
        self.project_path = project_path
        self._selection: tuple[str, ...] = ()
        self.selection_epoch = 0
        self._saved = drawing
        self._history = [drawing]
        self._index = 0

    @property
    def selection(self) -> tuple[str, ...]:
        return self._selection

    @selection.setter
    def selection(self, value: tuple[str, ...]) -> None:
        if self._selection != value:
            self._selection = value
            self.selection_epoch += 1

    @property
    def drawing(self) -> Drawing:
        return self._history[self._index]

    @property
    def dirty(self) -> bool:
        return self.drawing is not self._saved

    @property
    def can_undo(self) -> bool:
        return self._index > 0

    @property
    def can_redo(self) -> bool:
        return self._index < len(self._history) - 1

    @property
    def history_status(self) -> dict:
        """Read-only counters from the actual history, never a second undo stack."""
        return {"undo_steps": self._index,
                "redo_steps": len(self._history) - 1 - self._index,
                "dirty": self.dirty}

    def edit(self, drawing: Drawing) -> None:
        try:
            drawing = _keep_live_metadata(self.drawing, drawing)
        except (TypeError, ValueError, OverflowError) as error:
            raise WorkbenchError("INVALID_PROJECT_METADATA", str(error)) from error
        self._history[self._index + 1:] = [drawing]
        self._index += 1
        self._change_revision()

    def undo(self) -> None:
        if not self.can_undo:
            raise WorkbenchError("NO_UNDO", "没有可撤销的编辑。")
        self._index -= 1
        self._change_revision()

    def redo(self) -> None:
        if not self.can_redo:
            raise WorkbenchError("NO_REDO", "没有可重做的编辑。")
        self._index += 1
        self._change_revision()

    def _change_revision(self) -> None:
        self.revision += 1
        visible = {layer.name.casefold() for layer in self.drawing.layers if layer.visible}
        live = {entity.id for entity in self.drawing.entities if entity.layer.casefold() in visible}
        self.selection = tuple(entity_id for entity_id in self.selection if entity_id in live)

    def saved(self, path: Path) -> None:
        self.project_path = path
        self._saved = self.drawing

