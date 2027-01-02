"""Stdio tools for the active local workbench document."""

import argparse
from inspect import signature
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr, ValidationError
from PySide6.QtCore import QCoreApplication

from .cam import canonical_digest
from .cam_audit import MAX_AUDIT_PAGE
from .commands import ENTITY_PAGE_LIMIT, GROUP_MEMBER_LIMIT, MAX_R12_ROLE_PROPOSALS
from . import PRODUCT_NAME
from .document import CONTOUR_ROLES
from .capsule_contour_plan import NAME_LIMIT as CAPSULE_CONTOUR_NAME_LIMIT
from .convex_line_contour_plan import NAME_LIMIT as CONVEX_LINE_PLAN_NAME_LIMIT
from .capsule_contour_probe import MAX_POINTS as MAX_CAPSULE_CONTOUR_PROBE_POINTS
from .chinese_drawing_task import MAX_TASK_CHARS as MAX_CHINESE_DRAWING_CHARS
from .chinese_edit_task import MAX_CLAUSES, TASK_MAX_CHARS
from .chinese_edit_dxf import MAX_ENTITY_IDS as MAX_CHINESE_DXF_IDS, MAX_FILENAME_CHARS
from .drawing_batch import MAX_ITEMS as MAX_DRAWING_BATCH
from .eng_reference import ENG_MAX_BLOCKS, ENG_MAX_MOTION_OFFSET, ENG_PAGE
from .engraving_recipe import MAX_PAIR_HANDOFF_BYTES
from .engraving_recipe_pair_preset import PROJECT_DRAFT_NAME_LIMIT
from .engraving_intent import EndpointIntent, IntentRole, MAX_ASSIGNMENTS, MAX_PAGE as MAX_INTENT_PAGE
from .engraving_region import MAX_ISLANDS as MAX_REGION_ISLANDS
from .edit_transaction import MAX_STEPS as MAX_EDIT_STEPS, MAX_STEP_TARGETS, MAX_XY_MM as MAX_TRANSACTION_XY_MM
from .geometry import MAX_EDIT_VERTICES
from .selection_candidates import MAX_CANDIDATES, MAX_CHOICES, MAX_LAYER_CHARS, EntityType, LayerState, Role, SourceScope
from .jdp import JDP_BLOCKER_DEFAULT_PAGE, JDP_BLOCKER_MAX_OFFSET, JDP_BLOCKER_MAX_PAGE, JDP_LAYER_NAME_LIMIT
from .jdp_sections import JDP_PAGE_DEFAULT, JDP_PAGE_INDEX, JDP_PAGE_LIMIT
from .height_grid import HEIGHT_GRID_NAME_LIMIT
from .jdp_dxf_compare import MAX_COMPARE_TOLERANCE_MM, MAX_DXF_COMPARE_LAYER, MIN_COMPARE_TOLERANCE_MM
from .capsule_layer_batch import CAPSULE_BATCH_COUNT, CAPSULE_BATCH_LABEL_LIMIT
from .capsule_layer_workflow import MAX_ROLE_LAYER_NAME
from .paired_plaque_setup import MAX_NAME as MAX_PAIRED_SETUP_NAME
from .jdp_rounded_evidence import MAX_PATH_CHARS as REFERENCE_MAX_PATH_CHARS
from .line_depth_profile import MAX_DEPTH_ANCHORS, MAX_DEPTH_SAMPLES, MAX_GEOMETRY_MM
from .segments import EPSILON
from .local_ipc import error_reply, request_tool
from .handoff_context import DEFAULT_PAGE as HANDOFF_DEFAULT_PAGE, PAGE_LIMIT as HANDOFF_PAGE_LIMIT, workspace_key
from .bridge_diagnostics import probe_error, verified_probe
from .rectangle_contour_plan import MAX_PROBE_POINTS as MAX_RECTANGLE_PLAN_PROBE_POINTS
from .rectangle_contour_plan import NAME_LIMIT as RECTANGLE_PLAN_NAME_LIMIT
from .recipe_pair_probe import MAX_POINTS_PER_LANE as MAX_RECIPE_PAIR_PROBE_POINTS
from .r12_source_index import MAX_ROWS as MAX_R12_SOURCE_ROWS
from .r12_trace_plan import NAME_LIMIT as R12_TRACE_PLAN_NAME_LIMIT
from .r12_trace_probe import MAX_POINTS as MAX_R12_TRACE_PROBE_POINTS
from .relief_playback import MAX_EXPLICIT_POINTS as MAX_RELIEF_EXPLICIT_POINTS
from .relief_rough_ball_allowance import MAX_ACTIONS as MAX_RELIEF_ALLOWANCE_ACTIONS
from .mixed_v_groove_width import MAX_V_ANGLE_DEG, MIN_EFFECTIVE_DIAMETER_MM, MIN_V_ANGLE_DEG
from .mixed_v_groove_width_batch import MAX_WIDTH_BATCH_CASES
from .mixed_v_groove_width_check import MAX_WIDTH_CHECKS, MAX_WIDTH_TOLERANCE_MM, MIN_WIDTH_TOLERANCE_MM
from .part_measurements import (
    MAX_ENTITY_ID_LENGTH, MAX_LENGTH_MM, MAX_MEASUREMENT_CHECKS, MAX_TOLERANCE_MM, MIN_LENGTH_MM, MeasurementKind,
)
from .planar_cell_union import MAX_CELLS as MAX_UNION_CELLS
from .planar_playback import MAX_PROBE_CELLS, MAX_PROBE_POINTS
from .split_convex_round_island_probe import MAX_POINTS as MAX_CONVEX_ROUND_PROBE_POINTS
from .precision import AlignMode, SnapKind
from .relief import MAX_BATCH_LEVELS

type Position = list[StrictFloat]
type TracePixelPoint = Annotated[Position, Field(min_length=2, max_length=2)]
type PositiveFiniteFloat = Annotated[StrictFloat, Field(gt=0, allow_inf_nan=False)]
type NonNegativeInt = Annotated[StrictInt, Field(ge=0)]
type JdpIndex = Annotated[StrictInt, Field(ge=0, le=JDP_PAGE_INDEX)]
type JdpLimit = Annotated[StrictInt, Field(ge=1, le=JDP_PAGE_LIMIT)]
type CamMode = Literal["on_line", "closed_profile", "pocket_raster", "round_pocket",
                       "annular_pocket", "eccentric_pocket", "convex_pocket", "notched_pocket",
                       "corner_pocket", "drill_points", "cutout_island_pocket", "nested_cutout_pocket", "slanted_pocket", "slanted_island_pocket"]


type DepthFraction = Annotated[StrictFloat, Field(ge=0, le=1, allow_inf_nan=False)]
type DepthCoordinate = Annotated[StrictFloat, Field(ge=-MAX_GEOMETRY_MM, le=MAX_GEOMETRY_MM,
                                                   allow_inf_nan=False)]


type DraftingId = Annotated[StrictStr, Field(min_length=1, max_length=128)]
type ProjectRecipeDraftId = Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{32}$")]
type ProjectRecipeDigest = Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")]
type GroupName = Annotated[StrictStr, Field(min_length=1, max_length=160)]
type GroupPageLimit = Annotated[StrictInt, Field(ge=1, le=ENTITY_PAGE_LIMIT)]
type FiniteFloat = Annotated[StrictFloat, Field(allow_inf_nan=False)]
type DraftingXY = Annotated[list[FiniteFloat], Field(min_length=2, max_length=2)]
type ExactWorkXY = Annotated[list[StrictInt | FiniteFloat], Field(min_length=2, max_length=2)]
type WorkCellBounds = Annotated[list[StrictInt | FiniteFloat], Field(min_length=4, max_length=4)]
type PolylineVertexInput = Annotated[list[FiniteFloat], Field(min_length=2, max_length=3)]


class R12RoleProposalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ordinal: Annotated[StrictInt, Field(ge=1, le=MAX_R12_SOURCE_ROWS)]
    role: Literal[*CONTOUR_ROLES] | None


class SheetAnnotation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ordinal: Annotated[StrictInt, Field(ge=1, le=MAX_R12_SOURCE_ROWS)]
    role: Literal["on_line", "region", "outline", "ignore", "hold", "keepout", "island",
                  "pocket", "frame", "line"] | None


class ReliefExplicitPointsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    points_work_mm: Annotated[list[ExactWorkXY], Field(min_length=1, max_length=MAX_RELIEF_EXPLICIT_POINTS)]


class CapsuleContourEdgeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_id: DraftingId
    reverse: StrictBool


class EngravingIntentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_id: DraftingId
    role: IntentRole
    endpoint_intent: EndpointIntent = "keep"
    max_gap_mm: PositiveFiniteFloat | None = None


class EngravingPairOnLineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["on_line"]
    recipe: dict[str, Any]
    recipe_hash: StrictStr


class EngravingPairRectangleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["rectangular_island_pocket"]
    pocket_id: DraftingId
    island_id: DraftingId
    region_hash: StrictStr
    recipe: dict[str, Any]
    recipe_hash: StrictStr


class EngravingPairOrthogonalLInput(EngravingPairRectangleInput):
    kind: Literal["orthogonal_l_island_pocket"]


class EngravingPairOrthogonalUInput(EngravingPairRectangleInput):
    kind: Literal["orthogonal_u_island_pocket"]


class EngravingPairOrthogonalLPerimeterInput(EngravingPairRectangleInput):
    kind: Literal["orthogonal_l_perimeter_rectangular_island_pocket"]


class EngravingPairTwoRectanglesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["two_rectangular_islands_pocket"]
    pocket_id: DraftingId
    island_ids: Annotated[list[DraftingId], Field(min_length=2, max_length=2)]
    region_hash: StrictStr
    recipe: dict[str, Any]
    recipe_hash: StrictStr


class EngravingPairOrthogonalLPerimeterTwoRectanglesInput(EngravingPairTwoRectanglesInput):
    kind: Literal["orthogonal_l_perimeter_two_rectangular_islands_pocket"]


type EngravingPairOperationInput = Annotated[
    EngravingPairOnLineInput | EngravingPairRectangleInput | EngravingPairTwoRectanglesInput | EngravingPairOrthogonalLInput
    | EngravingPairOrthogonalUInput | EngravingPairOrthogonalLPerimeterInput
    | EngravingPairOrthogonalLPerimeterTwoRectanglesInput,
    Field(discriminator="kind"),
]


class EngravingTrialPairMixedIslandsInput(EngravingPairTwoRectanglesInput):
    kind: Literal["mixed_rectangular_l_islands_pocket"]


class EngravingTrialPairSplitConvexInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["split_convex_line_pocket"]
    edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=3, max_length=16)]
    region_hash: ProjectRecipeDigest
    recipe: dict[str, Any]
    recipe_hash: ProjectRecipeDigest


class EngravingTrialPairRoundIslandInput(EngravingTrialPairSplitConvexInput):
    kind: Literal["split_convex_line_round_island_pocket"]
    island_id: DraftingId


type EngravingTrialPairOperationInput = Annotated[
    EngravingPairOnLineInput | EngravingPairRectangleInput | EngravingPairTwoRectanglesInput | EngravingPairOrthogonalLInput
    | EngravingPairOrthogonalUInput | EngravingPairOrthogonalLPerimeterInput
    | EngravingPairOrthogonalLPerimeterTwoRectanglesInput | EngravingTrialPairMixedIslandsInput | EngravingTrialPairSplitConvexInput
    | EngravingTrialPairRoundIslandInput,
    Field(discriminator="kind"),
]


type EngravingSplitConvexProbeOperationInput = Annotated[
    EngravingPairOnLineInput | EngravingTrialPairSplitConvexInput, Field(discriminator="kind"),
]


class EngravingPairHandoffInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)]
    operations: Annotated[list[EngravingPairOperationInput], Field(min_length=2, max_length=2)]
    draft_hash: StrictStr
    document_id: StrictStr
    expected_revision: NonNegativeInt


type EngravingMixedPlanOperationInput = Annotated[
    EngravingPairOnLineInput | EngravingTrialPairMixedIslandsInput, Field(discriminator="kind"),
]


class EngravingMixedPlanHandoffInput(EngravingPairHandoffInput):
    operations: Annotated[list[EngravingMixedPlanOperationInput], Field(min_length=2, max_length=2)]


class EngravingSplitConvexPlanHandoffInput(EngravingPairHandoffInput):
    operations: Annotated[list[EngravingSplitConvexProbeOperationInput], Field(min_length=2, max_length=2)]


class MixedPlanProbeFrameInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frame_id: DraftingId
    origin_drawing_xy_mm: ExactWorkXY
    xy_axes: Literal["drawing_xy_aligned"]
    z_zero: Literal["stock_top"]


class MixedPlanProbeLaneInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_index: Annotated[StrictInt, Field(ge=0, le=1)]
    operation_id: DraftingId
    model_hash: ProjectRecipeDigest
    entity_ids: Annotated[list[DraftingId], Field(min_length=1, max_length=MAX_ASSIGNMENTS)]
    frame: MixedPlanProbeFrameInput
    points_work_xy_mm: Annotated[list[ExactWorkXY], Field(min_length=1, max_length=MAX_RECIPE_PAIR_PROBE_POINTS)]


class EngravingPairOnLineDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["on_line"]
    recipe: dict[str, Any]


class EngravingPairSingleIslandDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["rectangular_island_pocket", "orthogonal_l_island_pocket", "orthogonal_u_island_pocket",
                  "orthogonal_l_perimeter_rectangular_island_pocket"]
    pocket_id: DraftingId
    island_id: DraftingId
    recipe: dict[str, Any]


class EngravingPairTwoRectanglesDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["two_rectangular_islands_pocket", "orthogonal_l_perimeter_two_rectangular_islands_pocket",
                  "mixed_rectangular_l_islands_pocket"]
    pocket_id: DraftingId
    island_ids: Annotated[list[DraftingId], Field(min_length=2, max_length=2)]
    recipe: dict[str, Any]


class EngravingPairSplitConvexDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["split_convex_line_pocket"]
    edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=3, max_length=16)]
    recipe: dict[str, Any]


class EngravingPairRoundIslandDraft(EngravingPairSplitConvexDraft):
    kind: Literal["split_convex_line_round_island_pocket"]
    island_id: DraftingId


type EngravingPairDraftInput = Annotated[
    EngravingPairOnLineDraft | EngravingPairSingleIslandDraft | EngravingPairTwoRectanglesDraft | EngravingPairSplitConvexDraft
    | EngravingPairRoundIslandDraft,
    Field(discriminator="kind"),
]


class SelectionCandidateQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: SourceScope
    layer_state: LayerState = "visible"
    layer: Annotated[StrictStr, Field(min_length=1, max_length=MAX_LAYER_CHARS)] | None = None
    entity_type: EntityType | None = None
    role: Role | None = None
    group_id: DraftingId | None = None
    entity_id: DraftingId | None = None
    entity_ids: Annotated[list[DraftingId], Field(max_length=MAX_CANDIDATES)] | None = None
    color: Annotated[StrictInt, Field(ge=0, le=256)] | None = None


type TransactionXY = Annotated[list[Annotated[StrictFloat, Field(ge=-MAX_TRANSACTION_XY_MM, le=MAX_TRANSACTION_XY_MM,
                                                                  allow_inf_nan=False)]], Field(min_length=2, max_length=2)]


class TransactionMoveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["move_entities"]
    entity_ids: Annotated[list[DraftingId], Field(min_length=1, max_length=MAX_STEP_TARGETS)]
    delta_mm: TransactionXY


class TransactionRoleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entity_id: DraftingId
    role: Literal["on_line", "region", "outline", "ignore"] | None


class TransactionAssignInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["set_contour_roles"]
    assignments: Annotated[list[TransactionRoleInput], Field(min_length=1, max_length=MAX_STEP_TARGETS)]


type TransactionStepInput = Annotated[TransactionMoveInput | TransactionAssignInput, Field(discriminator="operation")]


class TransactionHandoffInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_workspace_key: Annotated[StrictStr, Field(pattern=r"^engraving-[a-f0-9]{24}$")]
    expected_selection_epoch: NonNegativeInt
    units: Literal["mm"]
    intent_hash: ProjectRecipeDigest


type DrawingBatchLayer = Annotated[StrictStr, Field(min_length=1, max_length=MAX_LAYER_CHARS)]
type DrawingBatchRadius = Annotated[StrictFloat, Field(gt=0, le=MAX_TRANSACTION_XY_MM, allow_inf_nan=False)]


class DrawingBatchLineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["line"]
    layer: DrawingBatchLayer
    start_mm: TransactionXY
    end_mm: TransactionXY


class DrawingBatchCircleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["circle"]
    layer: DrawingBatchLayer
    center_mm: TransactionXY
    radius_mm: DrawingBatchRadius


class DrawingBatchBasicInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["basic", "curve"]
    layer: DrawingBatchLayer
    # The same mode-specific field whitelist, finite/degenerate checks and explicit
    # construction budgets used for canvas clicks are enforced by the solver.
    spec: dict[str, Any]


type DrawingBatchInput = Annotated[
    DrawingBatchLineInput | DrawingBatchCircleInput | DrawingBatchBasicInput, Field(discriminator="kind")
]


type ChineseDrawingText = Annotated[StrictStr, Field(min_length=1, max_length=MAX_CHINESE_DRAWING_CHARS)]
type ChineseEditText = Annotated[StrictStr, Field(min_length=1, max_length=TASK_MAX_CHARS)]
type ChineseEditId = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{32}$")]
type ChineseEditHash = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
type ChineseDxfFilename = Annotated[StrictStr, Field(min_length=5, max_length=MAX_FILENAME_CHARS)]


class ChineseTargetChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    clause_index: Annotated[StrictInt, Field(ge=0, lt=MAX_CLAUSES)]
    entity_id: DraftingId


class LineEditInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["LINE"]
    start: DraftingXY
    end: DraftingXY


class CircleEditInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["CIRCLE"]
    center: DraftingXY
    radius: PositiveFiniteFloat


class ArcEditInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["ARC"]
    center: DraftingXY
    radius: PositiveFiniteFloat
    start_angle: FiniteFloat
    end_angle: FiniteFloat


class PolylineEditInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["POLYLINE"]
    vertices: Annotated[list[PolylineVertexInput], Field(min_length=2, max_length=MAX_EDIT_VERTICES)]
    closed: StrictBool


type SameTypeGeometryInput = Annotated[LineEditInput | CircleEditInput | ArcEditInput | PolylineEditInput,
                                       Field(discriminator="type")]


class LineDepthAnchorInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    fraction: DepthFraction
    depth_mm: Annotated[StrictFloat, Field(ge=0, le=MAX_GEOMETRY_MM, allow_inf_nan=False)]


class TargetVGrooveWidthAnchorInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    fraction: DepthFraction
    target_width_mm: Annotated[StrictFloat, Field(ge=0, le=MAX_GEOMETRY_MM, allow_inf_nan=False)]


class VGrooveWidthCheckInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    fraction: DepthFraction
    target_width_mm: Annotated[StrictFloat, Field(ge=0, le=MAX_GEOMETRY_MM, allow_inf_nan=False)]
    tolerance_mm: Annotated[StrictFloat, Field(ge=MIN_WIDTH_TOLERANCE_MM, le=MAX_WIDTH_TOLERANCE_MM,
                                             allow_inf_nan=False)]


class VGrooveWidthSpanInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    start_fraction: DepthFraction
    end_fraction: DepthFraction
    target_width_mm: Annotated[StrictFloat, Field(ge=0, le=MAX_GEOMETRY_MM, allow_inf_nan=False)]
    tolerance_mm: Annotated[StrictFloat, Field(ge=MIN_WIDTH_TOLERANCE_MM, le=MAX_WIDTH_TOLERANCE_MM,
                                             allow_inf_nan=False)]


class VGrooveWidthCaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]
    anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)]
    span: VGrooveWidthSpanInput


class IdealVGrooveConeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    tip_flat_diameter_mm: Annotated[StrictFloat, Field(ge=0, le=MAX_GEOMETRY_MM, allow_inf_nan=False)]
    included_angle_deg: Annotated[StrictFloat, Field(ge=MIN_V_ANGLE_DEG, le=MAX_V_ANGLE_DEG, allow_inf_nan=False)]
    max_effective_diameter_mm: Annotated[StrictFloat, Field(ge=MIN_EFFECTIVE_DIAMETER_MM, le=MAX_GEOMETRY_MM,
                                                          allow_inf_nan=False)]


class TraceCalibrationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    p0_px: TracePixelPoint
    p1_px: TracePixelPoint
    length_mm: Annotated[StrictFloat, Field(gt=0)]
    origin_mm: TracePixelPoint = Field(default_factory=lambda: [0.0, 0.0])
    target_angle_deg: StrictFloat | None = None


class TraceCheckInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    p0_px: TracePixelPoint
    p1_px: TracePixelPoint
    length_mm: Annotated[StrictFloat, Field(gt=0)]
    label: Annotated[StrictStr, Field(max_length=96)] = "独立尺寸"


class TraceSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    roi: Annotated[list[NonNegativeInt], Field(min_length=4, max_length=4)] | None = None
    threshold: Annotated[StrictInt, Field(ge=0, le=255)] | None = None
    invert: StrictBool = False
    mode: Literal["centerline", "outer", "inner", "both"] = "centerline"
    flip_x: StrictBool = False
    flip_y: StrictBool = False
    image_view: Literal["original", "grayscale", "binary"] = "original"
    calibration: TraceCalibrationInput | None = None
    checks: list[TraceCheckInput] = Field(default_factory=list, max_length=64)
    tolerance_px: Annotated[StrictFloat, Field(gt=0)] = 0.85


class CamPreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    mode: CamMode
    window_ids: Annotated[list[StrictStr], Field(min_length=1, max_length=8)] | None = None
    compensation: Literal["auto", "inside", "outside", "none"] | None = None
    direction: Literal["preserve", "clockwise", "counterclockwise"] = "preserve"
    start_near_mm: TracePixelPoint = Field(
        default_factory=lambda: [0.0, 0.0],
        description="可省略：闭环起点的工件坐标参考 [X, Y]（毫米），在已有刀路节点中取最近。")
    stepover_mm: Annotated[StrictFloat, Field(gt=0)] | None = None
    tool_diameter_mm: Annotated[StrictFloat, Field(gt=0)]
    depth_mm: Annotated[StrictFloat, Field(gt=0)]
    max_stepdown_mm: Annotated[StrictFloat, Field(gt=0)]
    safety_z_mm: Annotated[StrictFloat, Field(gt=0)]
    stock_bounds_mm: Annotated[Position, Field(min_length=4, max_length=4)]
    work_origin_mm: TracePixelPoint = Field(default_factory=lambda: [0.0, 0.0])


R12TraceOrdinals = Annotated[
    list[Annotated[StrictInt, Field(ge=1, le=MAX_R12_SOURCE_ROWS)]],
    Field(min_length=1, max_length=MAX_R12_ROLE_PROPOSALS),
]
R12TracePlanName = Annotated[StrictStr, Field(min_length=1, max_length=R12_TRACE_PLAN_NAME_LIMIT)]


class R12TraceSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    mode: Literal["on_line"]
    compensation: Literal["none"]
    tool_diameter_mm: PositiveFiniteFloat
    depth_mm: PositiveFiniteFloat
    max_stepdown_mm: PositiveFiniteFloat
    safety_z_mm: PositiveFiniteFloat
    stock_bounds_mm: WorkCellBounds
    work_origin_mm: DraftingXY


class SplitCapsuleContourSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["closed_profile"]
    compensation: Literal["inside", "outside"]
    direction: Literal["preserve", "clockwise", "counterclockwise"] = "preserve"
    tool_diameter_mm: PositiveFiniteFloat
    depth_mm: PositiveFiniteFloat
    max_stepdown_mm: PositiveFiniteFloat
    safety_z_mm: PositiveFiniteFloat
    stock_bounds_mm: WorkCellBounds
    work_origin_mm: DraftingXY


class ChineseDrawingRectangleSpec(SplitCapsuleContourSpec):
    direction: Literal["clockwise", "counterclockwise"]


class ConvexLineRegionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["convex_pocket"]
    compensation: Literal["none"] = "none"
    tool_diameter_mm: PositiveFiniteFloat
    stepover_mm: PositiveFiniteFloat
    depth_mm: PositiveFiniteFloat
    max_stepdown_mm: PositiveFiniteFloat
    safety_z_mm: PositiveFiniteFloat
    stock_bounds_mm: WorkCellBounds
    work_origin_mm: DraftingXY


class SlantedLineRegionSpec(ConvexLineRegionSpec):
    mode: Literal["slanted_pocket"]


class MultispanLineRegionSpec(ConvexLineRegionSpec):
    mode: Literal["multispan_line_pocket"]


class ConvexLineRoundIslandSpec(ConvexLineRegionSpec):
    mode: Literal["split_convex_line_round_island_pocket"]


class CapsuleCamStageInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    tool_diameter_mm: PositiveFiniteFloat
    depth_mm: PositiveFiniteFloat
    max_stepdown_mm: PositiveFiniteFloat


class CapsuleRoleLayersInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outline: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ROLE_LAYER_NAME)]
    holes: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ROLE_LAYER_NAME)]
    line: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ROLE_LAYER_NAME)]
    arc: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ROLE_LAYER_NAME)]


class CapsuleLayerBatchJobInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    label: Annotated[StrictStr, Field(min_length=1, max_length=CAPSULE_BATCH_LABEL_LIMIT)]
    role_layers: CapsuleRoleLayersInput
    work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)]
    stock_bounds_mm: Annotated[list[DepthCoordinate], Field(min_length=4, max_length=4)]
    safety_z_mm: PositiveFiniteFloat
    minimum_wall_mm: PositiveFiniteFloat
    minimum_mark_clearance_mm: PositiveFiniteFloat
    minimum_between_marks_mm: PositiveFiniteFloat
    engraving: CapsuleCamStageInput
    profile: CapsuleCamStageInput


class PairedPlaqueReviewSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Annotated[StrictStr, Field(min_length=1, max_length=CAPSULE_BATCH_LABEL_LIMIT)]
    engraving_level_index: NonNegativeInt
    profile_level_index: NonNegativeInt


class CapsuleAuditFileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)]
    sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")]


class PartMeasurementInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    check_id: Annotated[StrictStr, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")]
    kind: MeasurementKind
    entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                          Field(min_length=1, max_length=2)]
    tolerance_mm: Annotated[StrictFloat, Field(ge=MIN_LENGTH_MM, le=MAX_TOLERANCE_MM)]
    observed_mm: Annotated[StrictFloat, Field(ge=MIN_LENGTH_MM, le=MAX_LENGTH_MM)] | None = None


class WorkbenchMCPServer(MCPServer):
    def __init__(self):
        super().__init__(PRODUCT_NAME)
        self._strict_fields: dict[str, frozenset[str]] = {}

    def strict_tool(self, function):
        self._strict_fields[function.__name__] = frozenset(signature(function).parameters)
        self.add_tool(function, structured_output=True)
        return function

    async def list_tools(self):
        tools = await super().list_tools()
        for tool in tools:
            if tool.name in self._strict_fields:
                tool.input_schema = {**tool.input_schema, "additionalProperties": False}
        return tools

    async def call_tool(self, name, arguments, context=None):
        allowed = self._strict_fields.get(name)
        if allowed is not None and (not isinstance(arguments, dict) or arguments.keys() - allowed):
            raise ToolError("未识别的工具参数，请核对工具定义。")
        try:
            return await super().call_tool(name, arguments, context)
        except (ToolError, ValidationError):
            # SDK exceptions may embed the original submitted value or field name.
            # Preserve strict rejection without echoing the request in our error.
            raise ToolError("工具参数无效或本地请求失败，请核对工具定义和当前工作台。") from None


def make_server(workspace: Path) -> MCPServer:
    server = WorkbenchMCPServer()
    _register_tools(server, workspace)
    return server


def _register_tools(server, workspace: Path) -> None:
    """Register the existing endpoint declarations on the given registry."""
    def call(tool_name: str, /, **arguments) -> dict:
        return request_tool(workspace, tool_name, arguments)

    @server.strict_tool
    def get_bridge_status(
        expected_workspace_key: Annotated[StrictStr, Field(pattern=r"^engraving-[a-f0-9]{24}$")] | None = None,
    ) -> dict[str, Any]:
        """A115 最小只读连接检查。可比对本机工作区键，不读取工程、图纸、模型或令牌；非持久在线或写入授权。"""
        try:
            key = workspace_key(workspace)
        except (OSError, RuntimeError, TypeError, AttributeError):
            return probe_error("INVALID_WORKSPACE")
        if expected_workspace_key is not None and expected_workspace_key != key:
            return probe_error("WORKSPACE_MISMATCH")
        return verified_probe(call("get_bridge_status", expected_workspace_key=key), key)

    @server.strict_tool
    def get_document(review_selection: StrictBool = False,
                     expected_workspace_key: StrictStr | None = None,
                     expected_document_id: StrictStr | None = None,
                     expected_revision: NonNegativeInt | None = None,
                     expected_selection_epoch: NonNegativeInt | None = None,
                     offset: NonNegativeInt = 0,
                     limit: Annotated[StrictInt, Field(ge=1, le=HANDOFF_PAGE_LIMIT)] = HANDOFF_DEFAULT_PAGE) -> dict[str, Any]:
        """读取当前桌面文档。review_selection=true 明确读取同一工作区的有序选区快照；续页须带工作区、工程 ID、版本和选区代数。仅查询，不确认对象或授权写入。"""
        context = dict(expected_workspace_key=expected_workspace_key, expected_document_id=expected_document_id,
                       expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch,
                       offset=offset, limit=limit)
        if not review_selection:
            if (any(value is not None for value in (expected_workspace_key, expected_document_id,
                                                     expected_revision, expected_selection_epoch))
                    or offset != 0 or limit != HANDOFF_DEFAULT_PAGE):
                return error_reply("INVALID_ARGUMENT", "交接上下文与分页需显式启用 review_selection。")
            return call("get_document")
        response = call("get_document", review_selection=True, **context)
        result = response.get("result")
        if response.get("ok") and (not isinstance(result, dict) or result.get("workspace_key") != workspace_key(workspace)):
            return error_reply("WORKSPACE_MISMATCH", "返回的交接工作区与当前 MCP 配置不符，请核对本机窗口。")
        return response

    @server.strict_tool
    def preflight_dxf(path: str, source_unit: Literal["mm", "cm", "m", "in", "ft"] | None = None,
                      preserve_layer_state: StrictBool = False,
                      spline_tolerance_mm: PositiveFiniteFloat | None = None,
                      ellipse_tolerance_mm: PositiveFiniteFloat | None = None,
                      ellipse_arc_tolerance_mm: PositiveFiniteFloat | None = None,
                      flatten_translated_blocks: StrictBool = False,
                      allow_quarter_turn_blocks: StrictBool = False,
                      allow_uniform_scale_blocks: StrictBool = False) -> dict[str, Any]:
        """预检 DXF，不换工程、不写文件。可显式给毫米容差，检查三次样条、平面完整椭圆或开放椭圆弧的折线近似；可显式检查图块展开，默认仅平移；另行允许 90/180/270 度或正等比缩放。"""
        return call("preflight_dxf", path=path, source_unit=source_unit,
                    preserve_layer_state=preserve_layer_state, spline_tolerance_mm=spline_tolerance_mm,
                    ellipse_tolerance_mm=ellipse_tolerance_mm, ellipse_arc_tolerance_mm=ellipse_arc_tolerance_mm,
                    flatten_translated_blocks=flatten_translated_blocks,
                    allow_quarter_turn_blocks=allow_quarter_turn_blocks,
                    allow_uniform_scale_blocks=allow_uniform_scale_blocks)

    @server.tool(structured_output=True)
    def import_dxf(path: str, document_id: str, expected_revision: int, source_unit: str | None = None,
                   preserve_layer_state: StrictBool = False,
                   spline_tolerance_mm: PositiveFiniteFloat | None = None,
                   ellipse_tolerance_mm: PositiveFiniteFloat | None = None,
                   ellipse_arc_tolerance_mm: PositiveFiniteFloat | None = None,
                   flatten_translated_blocks: StrictBool = False,
                   allow_quarter_turn_blocks: StrictBool = False,
                   allow_uniform_scale_blocks: StrictBool = False,
                   track_r12_source_ordinals: StrictBool = False) -> dict[str, Any]:
        """可明确记录原生毫米 R12 模型空间原序。导入二维 DXF。无单位时指定来源单位；样条、完整椭圆和开放椭圆弧的近似各自需要显式毫米容差；图块需显式允许展开，直角旋转和正等比缩放需分别允许。"""
        return call("import_dxf", path=path, document_id=document_id,
                    expected_revision=expected_revision, source_unit=source_unit,
                    preserve_layer_state=preserve_layer_state, spline_tolerance_mm=spline_tolerance_mm,
                    ellipse_tolerance_mm=ellipse_tolerance_mm, ellipse_arc_tolerance_mm=ellipse_arc_tolerance_mm,
                    flatten_translated_blocks=flatten_translated_blocks,
                    allow_quarter_turn_blocks=allow_quarter_turn_blocks,
                    allow_uniform_scale_blocks=allow_uniform_scale_blocks,
                    **({"track_r12_source_ordinals": True} if track_r12_source_ordinals else {}))

    @server.strict_tool
    def inspect_r12_source_index(document_id: StrictStr, expected_revision: NonNegativeInt,
                                 source_id: StrictStr | None = None, source_sha256: ProjectRecipeDigest | None = None,
                                 ordinals: Annotated[list[StrictInt], Field(min_length=1, max_length=32)] | None = None) -> dict[str, Any]:
        """只读原 R12 来源。先不带查询字段读摘要；再同时传实例 ID、原 SHA 和 1 基原序号。"""
        return call("inspect_r12_source_index", document_id=document_id, expected_revision=expected_revision,
                    source_id=source_id, source_sha256=source_sha256, ordinals=ordinals)

    @server.tool(structured_output=True)
    def open_project(path: str, document_id: str, expected_revision: int) -> dict[str, Any]:
        """打开项目内的 .cad.json 工作台工程。"""
        return call("open_project", path=path, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def preflight_jdp(path: str, source_unit: Literal["mm"] | None = None) -> dict[str, Any]:
        """只读检查项目内 0x5021 JDP 的可读图形和导入阻塞，不改变当前工程。"""
        return call("preflight_jdp", path=path, source_unit=source_unit)

    @server.strict_tool
    def inspect_jdp_layer_blockers(
        path: StrictStr, layer: Annotated[StrictStr, Field(min_length=1, max_length=JDP_LAYER_NAME_LIMIT)],
        offset: Annotated[StrictInt, Field(ge=0, le=JDP_BLOCKER_MAX_OFFSET)] = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=JDP_BLOCKER_MAX_PAGE)] = JDP_BLOCKER_DEFAULT_PAGE,
    ) -> dict[str, Any]:
        """只读分页定位指定原名 JDP 图层的阻塞顶层记录，不读未知内容、不导入。"""
        return call("inspect_jdp_layer_blockers", path=path, layer=layer, offset=offset, limit=limit)

    @server.strict_tool
    def inspect_jdp_curve_record(
        path: StrictStr, layer: Annotated[StrictStr, Field(min_length=1, max_length=JDP_LAYER_NAME_LIMIT)],
        object_index: Annotated[StrictInt, Field(ge=0, le=JDP_BLOCKER_MAX_OFFSET)],
    ) -> dict[str, Any]:
        """只读指定 JDP 复合对象的类型 3 原始点序、标记和已确认跨度，不导入。"""
        return call("inspect_jdp_curve_record", path=path, layer=layer, object_index=object_index)

    @server.strict_tool
    def inspect_project_jdp_sources(document_id: StrictStr, expected_revision: NonNegativeInt,
                                    source_id: StrictStr | None = None, offset: NonNegativeInt = 0,
                                    limit: GroupPageLimit = 50) -> dict[str, Any]:
        """只读当前工程的 JDP 导入实例；指定实例 ID 分页看当前成员，不定位原文件或推断导入历史。"""
        return call("inspect_project_jdp_sources", document_id=document_id, expected_revision=expected_revision,
                    source_id=source_id, offset=offset, limit=limit)

    @server.strict_tool
    def inspect_jdp_sections(path: StrictStr, offset: JdpIndex = 0, limit: JdpLimit = JDP_PAGE_DEFAULT,
                             review_layers: StrictBool = False, layer: StrictStr | None = None,
                             index_path: Annotated[list[JdpIndex], Field(max_length=33)] | None = None,
                             source_sha256: StrictStr | None = None) -> dict[str, Any]:
        """默认分页列二维阻塞。review_layers 首次列层；带来源摘要、确切层名及组内序号核对原记录。"""
        if not review_layers and layer is None and index_path is None and source_sha256 is None:
            return call("inspect_jdp_sections", path=path, offset=offset, limit=limit)
        return call("inspect_jdp_sections", path=path, offset=offset, limit=limit, review_layers=review_layers,
                    layer=layer, index_path=index_path, source_sha256=source_sha256)

    @server.strict_tool
    def inspect_eng_reference(
        path: StrictStr,
        offset: Annotated[StrictInt, Field(ge=0, le=ENG_MAX_BLOCKS)] = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=ENG_PAGE)] = ENG_PAGE,
        require_motion: StrictBool = False,
        snapshot_id: StrictStr | None = None,
    ) -> dict[str, Any]:
        """只读检查 ENG 刀表和块目录。require_motion 要求全部块可检查；不生成、导入或执行。"""
        return call("inspect_eng_reference", path=path, offset=offset, limit=limit,
                    require_motion=require_motion, snapshot_id=snapshot_id)

    @server.strict_tool
    def inspect_eng_block_motion(
        path: StrictStr,
        block_index: Annotated[StrictInt, Field(ge=0, lt=ENG_MAX_BLOCKS)],
        offset: Annotated[StrictInt, Field(ge=0, le=ENG_MAX_MOTION_OFFSET)] = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=ENG_PAGE)] = ENG_PAGE,
        snapshot_id: StrictStr | None = None,
    ) -> dict[str, Any]:
        """只读工作区内一个受支持的 ENG 块。动作后续页须带该块首读标识；不跨块补动作。"""
        return call("inspect_eng_block_motion", path=path, block_index=block_index, offset=offset,
                    limit=limit, snapshot_id=snapshot_id)

    @server.strict_tool
    def preview_jdp_design_bundle(path: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt,
                                  source_sha256: StrictStr | None=None,
                                  review_curve_sections: StrictBool=False) -> dict[str,Any]:
        """空白工程预览设计和浮雕。可选扩展分段复核，允许用直线补接不超过 0.01 mm 的端点间隙。仅桌面确认，不载入刀路。"""
        return call("preview_jdp_design_bundle",path=path,document_id=document_id,
                    review_curve_sections=review_curve_sections,
                    expected_revision=expected_revision,source_sha256=source_sha256)

    @server.strict_tool
    def import_jdp_design_only(path: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt,
                               layer: StrictStr | None = None, source_sha256: StrictStr | None = None) -> dict[str, Any]:
        """仅导入二维设计；默认整图，明确传目录层名与摘要则只取该层。参考数据永不导入。"""
        options = {} if layer is None and source_sha256 is None else {"layer": layer, "source_sha256": source_sha256}
        return call("import_jdp_design_only", path=path, document_id=document_id, expected_revision=expected_revision,
                    **options)

    @server.strict_tool
    def inspect_jdp_relief_grid(path: StrictStr, index: JdpIndex, offset: JdpIndex = 0,
                                limit: JdpLimit = JDP_PAGE_DEFAULT) -> dict[str, Any]:
        """只读已含浮雕网格的尺寸、原点、间距和分页采样，不写工程。"""
        return call("inspect_jdp_relief_grid", path=path, index=index, offset=offset, limit=limit)

    @server.strict_tool
    def inspect_jdp_reference_path(path: StrictStr, index: JdpIndex, record_index: JdpIndex | None = None,
                                   offset: JdpIndex = 0, limit: JdpLimit = JDP_PAGE_DEFAULT) -> dict[str, Any]:
        """单独只读已有路径和记录，不创建工程图元、加工工序或设备输出。"""
        return call("inspect_jdp_reference_path", path=path, index=index, record_index=record_index,
                    offset=offset, limit=limit)

    @server.strict_tool
    def import_jdp_height_grid(path: StrictStr, index: JdpIndex, document_id: StrictStr,
                               expected_revision: NonNegativeInt,
                               name: Annotated[StrictStr, Field(min_length=1, max_length=HEIGHT_GRID_NAME_LIMIT)] | None = None,
                               z_datum_mm: FiniteFloat | None = None) -> dict[str, Any]:
        """把一个 JDP 浮雕网格追加到当前设计；可记录设计 Z 基准，不平移原高度。"""
        return call("import_jdp_height_grid", path=path, index=index, document_id=document_id,
                    expected_revision=expected_revision, name=name, z_datum_mm=z_datum_mm)

    @server.strict_tool
    def inspect_jdp_relief_sources(path: StrictStr, document_id: StrictStr,
                                   expected_revision: NonNegativeInt) -> dict[str, Any]:
        """只读核对工作区内稳定 JDP 浮雕来源目录与原序；不选网格或导入。"""
        return call("inspect_jdp_relief_sources", path=path, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def preview_jdp_height_grid_import(
        path: StrictStr, source_hash: ProjectRecipeDigest, index: JdpIndex,
        name: Annotated[StrictStr, Field(min_length=1, max_length=HEIGHT_GRID_NAME_LIMIT)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """从当前已核 JDP 来源明确选原序号和名称，查看冻结原样点；此步不追加。"""
        return call("preview_jdp_height_grid_import", path=path, source_hash=source_hash, index=index, name=name,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def confirm_jdp_height_grid_import(preview_id: ProjectRecipeDraftId, plan_hash: ProjectRecipeDigest,
                                       confirmed: StrictBool, document_id: StrictStr,
                                       expected_revision: NonNegativeInt) -> dict[str, Any]:
        """明确确认时只追加原选网格到当前内存工程；false 撤销预览，均不写文件或声明基准。"""
        return call("confirm_jdp_height_grid_import", preview_id=preview_id, plan_hash=plan_hash, confirmed=confirmed,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def list_height_grids(document_id: StrictStr) -> dict[str, Any]:
        """列出当前工作台工程内的高度网格与基准；不运行加工。"""
        return call("list_height_grids", document_id=document_id)

    @server.strict_tool
    def get_height_grid(document_id: StrictStr, grid_id: Annotated[StrictStr, Field(min_length=1, max_length=128)],
                        offset: JdpIndex = 0, limit: JdpLimit = JDP_PAGE_DEFAULT) -> dict[str, Any]:
        """读取已存设计网格的分页高度采样和未解释的原始色样。"""
        return call("get_height_grid", document_id=document_id, grid_id=grid_id, offset=offset, limit=limit)

    @server.strict_tool
    def preview_sculpt_layers(mode: Literal["initialize","configure","mark_color","set_sample","solidify","liquefy","erase_flow"],
                             grid_id: DraftingId, document_id: StrictStr, expected_revision: NonNegativeInt,
                             box: Annotated[list[FiniteFloat],Field(min_length=4,max_length=4)] | None=None,
                             range_entity_id: DraftingId | None=None, color_mode: Literal["off","inside","outside"] | None=None,
                             color: Annotated[list[StrictInt],Field(min_length=3,max_length=3)] | None=None,
                             height_mode: Literal["both","raise","lower"] | None=None,
                             swatch: Annotated[list[StrictInt],Field(min_length=3,max_length=3)] | None=None,
                             cell: Annotated[list[NonNegativeInt],Field(min_length=2,max_length=2)] | None=None,
                             height_mm: FiniteFloat | None=None, target: Literal["flow","composite"] | None=None) -> dict[str,Any]:
        """预览分层副本、显式范围 / 色样保护或单点校样；仅可在桌面确认。"""
        return call("preview_sculpt_layers",mode=mode,grid_id=grid_id,document_id=document_id,expected_revision=expected_revision,
                    box=box,range_entity_id=range_entity_id,color_mode=color_mode,color=color,height_mode=height_mode,
                    swatch=swatch,cell=cell,height_mm=height_mm,target=target)

    @server.strict_tool
    def preview_sculpt_brush(mode: Literal["raise","lower","smooth"], grid_id: DraftingId,
                             path_xy_mm: Annotated[list[Annotated[list[FiniteFloat],Field(min_length=2,max_length=2)]],
                                                   Field(min_length=1,max_length=256)],
                             radius_mm: FiniteFloat, strength: FiniteFloat, document_id: StrictStr,
                             expected_revision: NonNegativeInt, height_mm: FiniteFloat | None=None) -> dict[str,Any]:
        """提议一笔设计 XY 毫米的雕塑增高、减低或平滑。预览不会写入；只能由桌面复核确认。"""
        return call("preview_sculpt_brush",mode=mode,grid_id=grid_id,path_xy_mm=path_xy_mm,
                    radius_mm=radius_mm,strength=strength,height_mm=height_mm,
                    document_id=document_id,expected_revision=expected_revision)

    @server.strict_tool
    def inspect_sculpt_handoff(document_id: StrictStr) -> dict[str, Any]:
        """读取当前共享雕塑选区、版本和可用副本。不选择第一个模型。"""
        return call("inspect_sculpt_handoff", document_id=document_id)

    @server.strict_tool
    def select_sculpt_handoff(document_id: StrictStr, expected_revision: NonNegativeInt,
                              selection_epoch: NonNegativeInt, scope_generation: NonNegativeInt,
                              grid_id: DraftingId, layer: Literal["solid","flow","composite"],
                              box_xy_mm: Annotated[list[FiniteFloat],Field(min_length=4,max_length=4)],
                              start_xy_mm: Annotated[list[FiniteFloat],Field(min_length=2,max_length=2)],
                              end_xy_mm: Annotated[list[FiniteFloat],Field(min_length=2,max_length=2)],
                              samples: Annotated[int,Field(strict=True,ge=2,le=64)]) -> dict[str,Any]:
        """显式选定工作框与有向截面。仅交接临时选择，不改工程，不授权写入。"""
        return call("select_sculpt_handoff",document_id=document_id,expected_revision=expected_revision,
                    selection_epoch=selection_epoch,scope_generation=scope_generation,grid_id=grid_id,layer=layer,
                    box_xy_mm=box_xy_mm,start_xy_mm=start_xy_mm,end_xy_mm=end_xy_mm,samples=samples)

    @server.strict_tool
    def preview_sculpt_handoff(document_id: StrictStr, expected_revision: NonNegativeInt,scope_id: StrictStr,
                               cell: Annotated[list[NonNegativeInt],Field(min_length=2,max_length=2)] | None=None,
                               target_height_mm: FiniteFloat | None=None, operation: Literal["set_sample","polish"]="set_sample",
                               strength: FiniteFloat | None=None) -> dict[str,Any]:
        """预览共享范围内的单点赋高或复合层局部磨光，对比截面。仅桌面可以确认。"""
        return call("preview_sculpt_handoff",document_id=document_id,expected_revision=expected_revision,
                    scope_id=scope_id,cell=cell,target_height_mm=target_height_mm,operation=operation,strength=strength)

    @server.strict_tool
    def preview_sculpt_effect(mode: Literal["seed_color","level_color","polish"], grid_id: DraftingId,
                              document_id: StrictStr, expected_revision: NonNegativeInt,
                              cell: Annotated[list[NonNegativeInt], Field(min_length=2,max_length=2)] | None=None,
                              swatch: Annotated[list[NonNegativeInt], Field(min_length=3,max_length=3)] | None=None,
                              side: Literal["at_least","at_most"] | None=None,
                              strength: FiniteFloat | None=None) -> dict[str,Any]:
        """着色只改色样，磨光只改流动高度。只生成桌面复核的候选。"""
        return call("preview_sculpt_effect",mode=mode,grid_id=grid_id,document_id=document_id,
                    expected_revision=expected_revision,cell=cell,swatch=swatch,side=side,strength=strength)

    @server.strict_tool
    def inspect_sculpt_section(document_id: StrictStr, grid_id: DraftingId,
                               start_xy_mm: Annotated[list[FiniteFloat],Field(min_length=2,max_length=2)],
                               end_xy_mm: Annotated[list[FiniteFloat],Field(min_length=2,max_length=2)],
                               layer: Literal["solid","flow","composite"],
                               samples: Annotated[int,Field(strict=True,ge=2,le=256)]) -> dict[str,Any]:
        """查询有向设计 XY 线的指定层截面；不保存实体，不是刀路。"""
        return call("inspect_sculpt_section",document_id=document_id,grid_id=grid_id,
                    start_xy_mm=start_xy_mm,end_xy_mm=end_xy_mm,layer=layer,samples=samples)

    @server.strict_tool
    def inspect_sculpt_properties(document_id: StrictStr,grid_id: DraftingId) -> dict[str,Any]:
        """只读雕塑模型的尺寸、样点数、设计高度基准和色样状态。"""
        return call("inspect_sculpt_properties",document_id=document_id,grid_id=grid_id)

    @server.strict_tool
    def preview_sculpt_deform(mode: Literal["guide_raise","guide_lower","extrude","rotate_flow","pull_flow"],
                              grid_id: DraftingId,document_id: StrictStr,expected_revision: NonNegativeInt,
                              source_id: DraftingId | None=None, center_xy_mm: Annotated[list[FiniteFloat],Field(min_length=2,max_length=2)] | None=None,
                              target_xy_mm: Annotated[list[FiniteFloat],Field(min_length=2,max_length=2)] | None=None,
                              radius_mm: FiniteFloat | None=None,angle_deg: FiniteFloat | None=None,
                              vector_xyz_mm: Annotated[list[FiniteFloat],Field(min_length=3,max_length=3)] | None=None,
                              height_mm: FiniteFloat | None=None,merge: Literal["replace","higher","lower"] | None=None) -> dict[str,Any]:
        """雕塑副本：沿二维导线堆去料、沿 XYZ 向量拉伸空间直线、局部旋转流动高度或从中心推拉到目标；只能预览。"""
        return call("preview_sculpt_deform",mode=mode,grid_id=grid_id,source_id=source_id,
                    center_xy_mm=center_xy_mm,target_xy_mm=target_xy_mm,radius_mm=radius_mm,
                    angle_deg=angle_deg,vector_xyz_mm=vector_xyz_mm,height_mm=height_mm,merge=merge,
                    document_id=document_id,expected_revision=expected_revision)

    @server.strict_tool
    def inspect_sculpt_layers(document_id: StrictStr,grid_id: DraftingId | None=None,
                             layer: Literal["solid","flow","composite"]="composite",offset: NonNegativeInt=0,
                             limit: Annotated[StrictInt,Field(ge=1,le=256)]=64) -> dict[str,Any]:
        """分页读取固化、流动或复合的设计高度，以及精确的允许区域与已知色样。"""
        return call("inspect_sculpt_layers",document_id=document_id,grid_id=grid_id,layer=layer,offset=offset,limit=limit)

    @server.strict_tool
    def preview_scan_mesh(mode: Literal["import_obj","weld_exact","subdivide","cap_triangle","rect_grid"],
                          document_id: StrictStr,expected_revision: NonNegativeInt,
                          source_id: DraftingId | None=None,
                          obj_text: Annotated[StrictStr,Field(max_length=262144)] | None=None,
                          unit: Literal["mm","cm","m","in"] | None=None,
                          cells: Annotated[list[Annotated[StrictInt,Field(ge=1,le=64)]],Field(min_length=2,max_length=2)] | None=None,
                          indices: Annotated[list[NonNegativeInt],Field(min_length=3,max_length=3)] | None=None,
                          section_z_mm: FiniteFloat | None=None) -> dict[str,Any]:
        """预览三角 OBJ 原文或指定设计网格的修复；绝不读取路径或远程确认。"""
        return call("preview_scan_mesh",mode=mode,source_id=source_id,obj_text=obj_text,unit=unit,indices=indices,cells=cells,
                    section_z_mm=section_z_mm,document_id=document_id,expected_revision=expected_revision)

    @server.strict_tool
    def inspect_scan_mesh(object_id: DraftingId,document_id: StrictStr,
                          section_z_mm: FiniteFloat | None=None) -> dict[str,Any]:
        """只读查看有向边界、非流形拓扑、设计截面与代数体积。非工件体积证明。"""
        return call("inspect_scan_mesh",object_id=object_id,document_id=document_id,section_z_mm=section_z_mm)

    @server.strict_tool
    def preview_basic_surface(mode: Literal["boundary","extrude","extrude_to_plane","ruled","revolve",
                                             "skin","network","single_rail","dual_rail","pipe","offset","corner_offset",
                                             "combine_faces","extend_edge","fair_patch","clip_plane","round_corner","stitch_edges"],
                              source_ids: Annotated[list[DraftingId],Field(min_length=1,max_length=32)],
                              document_id: StrictStr,expected_revision: NonNegativeInt,
                              vector: Annotated[list[FiniteFloat],Field(min_length=3,max_length=3)] | None=None,
                              origin_mm: Annotated[list[FiniteFloat],Field(min_length=3,max_length=3)] | None=None,
                              distance_mm: FiniteFloat | None=None,start_deg: FiniteFloat | None=None,
                              end_deg: FiniteFloat | None=None,
                              segments: Annotated[StrictInt,Field(ge=1,le=256)] | None=None,
                              reverse_ids: Annotated[list[DraftingId],Field(max_length=16)] | None=None,
                              offsets_mm: Annotated[list[FiniteFloat],Field(min_length=4,max_length=4)] | None=None,
                              edges: Annotated[list[Annotated[StrictInt,Field(ge=0,le=3)]],Field(min_length=1,max_length=2)] | None=None) -> dict[str,Any]:
        """有序来源和毫米参数生成构面或修补草稿；选边依各四角片有向边号，仅桌面可确认。"""
        return call("preview_basic_surface",mode=mode,source_ids=source_ids,vector=vector,origin_mm=origin_mm,
                    reverse_ids=reverse_ids,offsets_mm=offsets_mm,edges=edges,
                    distance_mm=distance_mm,start_deg=start_deg,end_deg=end_deg,segments=segments,
                    document_id=document_id,expected_revision=expected_revision)

    @server.strict_tool
    def inspect_basic_surface(result_id: DraftingId,document_id: StrictStr,u: FiniteFloat | None=None,
                              v: FiniteFloat | None=None) -> dict[str,Any]:
        """读取已确认面的创建参数、有序来源快照及直接依赖。不是加工输出。"""
        return call("inspect_basic_surface",result_id=result_id,document_id=document_id,u=u,v=v)

    @server.strict_tool
    def preview_spatial_curve(mode: Literal["project_ray","plane_section"],surface_id: DraftingId,
                              vector: Annotated[list[FiniteFloat],Field(min_length=3,max_length=3)],
                              document_id: StrictStr,expected_revision: NonNegativeInt,line_id: DraftingId | None=None,
                              section_origin_mm: Annotated[list[FiniteFloat],Field(min_length=3,max_length=3)] | None=None,
                              face_index: NonNegativeInt | None=None) -> dict[str,Any]:
        """预览有向线段投影或有向平面截线；仅桌面可确认，无机床输出。"""
        return call("preview_spatial_curve",mode=mode,surface_id=surface_id,vector=vector,line_id=line_id,
                    section_origin_mm=section_origin_mm,face_index=face_index,document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def inspect_spatial_curve(result_id: DraftingId,document_id: StrictStr) -> dict[str,Any]:
        """读取已确认设计线的精确来源快照及直接依赖状态；不重算、不改工程。"""
        return call("inspect_spatial_curve",result_id=result_id,document_id=document_id)

    @server.strict_tool
    def preview_art_surface(mode: Literal["loft_x","loft_y","texture_fit","texture_tile","sum","overlay_minus_base",
                                         "higher","lower","replace"],
                            grid_ids: Annotated[list[DraftingId],Field(min_length=2,max_length=16)],
                            name: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt,
                            indices: Annotated[list[NonNegativeInt],Field(max_length=16)] | None = None,
                            reverse: Annotated[list[StrictBool],Field(max_length=16)] | None = None,
                            station_pitch_mm: FiniteFloat | None = None, zero_mm: FiniteFloat | None = None,
                            gain: FiniteFloat | None = None) -> dict[str,Any]:
        """从有序设计来源预览放样、纹理映射或高度合成；确认权只在桌面。"""
        return call("preview_art_surface",mode=mode,grid_ids=grid_ids,name=name,document_id=document_id,
                    expected_revision=expected_revision,indices=indices or [],reverse=reverse or [],
                    station_pitch_mm=station_pitch_mm,zero_mm=zero_mm,gain=gain)

    @server.strict_tool
    def preview_section_relief(entity_ids: Annotated[list[DraftingId], Field(min_length=1,max_length=32)],
                               mode: Literal["region","feature_box","feature_free","directed_ridge"],
                               profile: Literal["flat","triangle","ellipse","smooth"],
                               direction: Literal["none","forward","reverse"], max_pitch_xy_mm: DraftingXY,
                               base_mm: FiniteFloat, width_mm: FiniteFloat, start_lift_mm: FiniteFloat,
                               end_lift_mm: FiniteFloat, name: StrictStr, document_id: StrictStr,
                               expected_revision: NonNegativeInt, z_datum_mm: FiniteFloat | None = None) -> dict[str,Any]:
        """在当前同序选区预览区域或单线设计高度；只可在桌面复核、确认。"""
        return call("preview_section_relief", entity_ids=entity_ids,mode=mode,profile=profile,direction=direction,
                    max_pitch_xy_mm=max_pitch_xy_mm,base_mm=base_mm,width_mm=width_mm,start_lift_mm=start_lift_mm,
                    end_lift_mm=end_lift_mm,name=name,document_id=document_id,expected_revision=expected_revision,
                    z_datum_mm=z_datum_mm)

    @server.strict_tool
    def preview_image_height(path: StrictStr, anchor: Literal["bottom_left","bottom_right","top_left","top_right"],
                             anchor_xy_mm: DraftingXY, pitch_xy_mm: DraftingXY, black_z_mm: FiniteFloat,
                             white_z_mm: FiniteFloat, name: StrictStr, document_id: StrictStr,
                             expected_revision: NonNegativeInt, z_datum_mm: FiniteFloat | None = None) -> dict[str, Any]:
        """预览工作区图像的原始像素、黑白高度映射和四角行列；仅桌面可确认。"""
        return call("preview_image_height", path=path, anchor=anchor, anchor_xy_mm=anchor_xy_mm,
                    pitch_xy_mm=pitch_xy_mm, black_z_mm=black_z_mm, white_z_mm=white_z_mm, name=name,
                    document_id=document_id, expected_revision=expected_revision, z_datum_mm=z_datum_mm)

    @server.strict_tool
    def import_gray_height_grid(path: StrictStr, width_mm: FiniteFloat, height_mm: FiniteFloat,
                                z_min_mm: FiniteFloat, z_max_mm: FiniteFloat, origin_xy_mm: DraftingXY,
                                document_id: StrictStr, expected_revision: NonNegativeInt,
                                name: StrictStr | None = None, z_datum_mm: FiniteFloat | None = None) -> dict[str, Any]:
        """用工作区灰度 PNG 及明确尺寸和尺度生成原生设计网格，不做加工。"""
        return call("import_gray_height_grid", path=path, width_mm=width_mm, height_mm=height_mm,
                    z_min_mm=z_min_mm, z_max_mm=z_max_mm, origin_xy_mm=origin_xy_mm, name=name,
                    z_datum_mm=z_datum_mm, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def edit_height_grid(grid_id: DraftingId, region: Annotated[list[NonNegativeInt], Field(min_length=4, max_length=4)],
                         operation: Literal["add", "smooth"], document_id: StrictStr, expected_revision: NonNegativeInt,
                         amount_mm: FiniteFloat | None = None, strength: FiniteFloat | None = None,
                         mask_path: StrictStr | None = None, mask_entity_id: DraftingId | None = None,
                         preview: StrictBool = True,
                         plan_hash: StrictStr | None = None) -> dict[str, Any]:
        """预览或确认选区内的高度增减/平滑；可选同尺寸灰度掩膜或圆、闭合直边多段线的对象 ID。"""
        return call("edit_height_grid", grid_id=grid_id, region=region, operation=operation,
                    document_id=document_id, expected_revision=expected_revision, amount_mm=amount_mm,
                    strength=strength, mask_path=mask_path, mask_entity_id=mask_entity_id,
                    preview=preview, plan_hash=plan_hash)

    @server.strict_tool
    def preview_height_grid_design_datum(
        grid_id: DraftingId, z_datum_mm: StrictInt | FiniteFloat, basis: Literal["operator_confirmed", "drawing_reviewed"],
        document_id: StrictStr, expected_revision: NonNegativeInt, submit_to_desktop: StrictBool = False,
    ) -> dict[str, Any]:
        """按网格 ID 声明设计基准；新流程传 submit_to_desktop=true，由桌面接收确认。不是工件零点。"""
        return call("preview_height_grid_design_datum", grid_id=grid_id, z_datum_mm=z_datum_mm, basis=basis,
                    document_id=document_id, expected_revision=expected_revision, submit_to_desktop=submit_to_desktop)

    @server.strict_tool
    def confirm_height_grid_design_datum(
        grid_id: DraftingId, preview_id: ProjectRecipeDraftId, plan_hash: ProjectRecipeDigest, confirmed: StrictBool,
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """取消同一提案；仅旧无来源网格的非桌面提案允许兼容确认。桌面票不能通过 MCP 确认。"""
        return call("confirm_height_grid_design_datum", grid_id=grid_id, preview_id=preview_id, plan_hash=plan_hash,
                    confirmed=confirmed, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def preview_relief_finishing(
        grid_id: DraftingId, spec: dict[str, Any], document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        plan_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """从单个原生网格及显式矩形、刀具和工件声明计算三维平行预览。只读分页，不生成机器文件。"""
        return call("preview_relief_finishing", grid_id=grid_id, spec=spec, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, plan_hash=plan_hash)

    @server.strict_tool
    def preview_relief_finishing_ball_end(
        grid_id: DraftingId, spec: dict[str, Any], document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        plan_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """独立复核矩形域、明确球头刀和原生网格的连续球尖包络；只读分页，不保存或输出。"""
        return call("preview_relief_finishing_ball_end", grid_id=grid_id, spec=spec, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, plan_hash=plan_hash)

    @server.strict_tool
    def preview_relief_finishing_l_boundary(
        grid_id: DraftingId, spec: dict[str, Any], corner_cutout_work_mm: WorkCellBounds,
        document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        plan_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """从原生浮雕网格及明确的 L 形工件域做只读三维分段预览，不保存或写设备文件。"""
        return call("preview_relief_finishing_l_boundary", grid_id=grid_id, spec=spec,
                    corner_cutout_work_mm=corner_cutout_work_mm, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, plan_hash=plan_hash)

    @server.strict_tool
    def preview_relief_finishing_rectangular_keepout(
        grid_id: DraftingId, spec: dict[str, Any], keepout_work_mm: WorkCellBounds,
        document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        plan_hash: str | None = None,
    ) -> dict[str, Any]:
        """从单个原生高度网格及明确内部闭保留矩形，做不触岛的离线三维精加工试算。"""
        return call("preview_relief_finishing_rectangular_keepout", grid_id=grid_id, spec=spec,
                    keepout_work_mm=keepout_work_mm, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, plan_hash=plan_hash)

    @server.strict_tool
    def preview_relief_process(
        grid_id: DraftingId, spec: dict[str, Any], document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        plan_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """仅按显式粗精列表对同一浮雕网格、矩形和刀具做只读分层预览；不保存工序或运行设备。"""
        return call("preview_relief_process", grid_id=grid_id, spec=spec, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, plan_hash=plan_hash)

    @server.strict_tool
    def preview_relief_process_two_tools(
        grid_id: DraftingId, spec: dict[str, Any], phase: Literal["rough", "finish"], document_id: StrictStr,
        expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50, plan_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """两把明确平底刀各自计算矩形浮雕粗、精阶段。只查询一个独立阶段，无换刀或跨阶段连接。"""
        return call("preview_relief_process_two_tools", grid_id=grid_id, spec=spec, phase=phase,
                    document_id=document_id, expected_revision=expected_revision,
                    offset=offset, limit=limit, plan_hash=plan_hash)

    @server.strict_tool
    def preview_relief_process_rough_ball_finish(
        grid_id: DraftingId, spec: dict[str, Any], phase: Literal["rough", "finish"], document_id: StrictStr,
        expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50, plan_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """分别核对平底分层粗相与球刀精相；不借前序去料、不保存或执行。"""
        return call("preview_relief_process_rough_ball_finish", grid_id=grid_id, spec=spec, phase=phase,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    plan_hash=plan_hash)

    @server.strict_tool
    def preview_relief_process_l_boundary(
        grid_id: DraftingId, spec: dict[str, Any], corner_cutout_work_mm: WorkCellBounds,
        document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        plan_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """共用同一已核 L 域精加工来源和显式粗精列表。只读分页，不保存工序或写设备文件。"""
        return call("preview_relief_process_l_boundary", grid_id=grid_id, spec=spec,
                    corner_cutout_work_mm=corner_cutout_work_mm, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, plan_hash=plan_hash)

    @server.strict_tool
    def preview_relief_process_rectangular_keepout(
        grid_id: DraftingId, spec: dict[str, Any], keepout_work_mm: WorkCellBounds,
        document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        plan_hash: str | None = None,
    ) -> dict[str, Any]:
        """同一矩形保留框精加工来源的显式粗精分层试算。只读，不保存工序或写文件。"""
        return call("preview_relief_process_rectangular_keepout", grid_id=grid_id, spec=spec,
                    keepout_work_mm=keepout_work_mm, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, plan_hash=plan_hash)

    @server.strict_tool
    def cam_commit_relief_process(grid_id: DraftingId, spec: dict[str, Any], document_id: StrictStr,
                                  expected_revision: NonNegativeInt, plan_hash: StrictStr,
                                  request_id: StrictStr) -> dict[str, Any]:
        """确认当前 S20 预览，将配方加入同一已存工序列表；不保存路径。"""
        return call("cam_commit_relief_process", grid_id=grid_id, spec=spec, document_id=document_id,
                    expected_revision=expected_revision, plan_hash=plan_hash, request_id=request_id)

    @server.strict_tool
    def cam_read_relief_process(operation_id: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt,
                                offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
                                plan_hash: StrictStr | None = None) -> dict[str, Any]:
        """仅对启用、来源仍匹配的保存浮雕工序，读取确认配方的当前只读 S20 动作。"""
        return call("cam_read_relief_process", operation_id=operation_id, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, plan_hash=plan_hash)

    @server.strict_tool
    def cam_refresh_relief_process_preview(operation_id: StrictStr, document_id: StrictStr,
                                           expected_revision: NonNegativeInt,
                                           spec: dict[str, Any] | None = None) -> dict[str, Any]:
        """按同一个网格重算已保存浮雕工序的现有或明确新配方；预览无写入。"""
        return call("cam_refresh_relief_process_preview", operation_id=operation_id, document_id=document_id,
                    expected_revision=expected_revision, spec=spec)

    @server.strict_tool
    def cam_refresh_relief_process_commit(operation_id: StrictStr, document_id: StrictStr,
                                          expected_revision: NonNegativeInt, refresh_hash: StrictStr,
                                          spec: dict[str, Any] | None = None) -> dict[str, Any]:
        """确认同版本、同目标的浮雕重算预览；保留工序顺序和原创建请求。"""
        return call("cam_refresh_relief_process_commit", operation_id=operation_id, document_id=document_id,
                    expected_revision=expected_revision, spec=spec, refresh_hash=refresh_hash)

    @server.strict_tool
    def cam_commit_relief_process_l_boundary(
        grid_id: DraftingId, spec: dict[str, Any], corner_cutout_work_mm: WorkCellBounds,
        document_id: StrictStr, expected_revision: NonNegativeInt, plan_hash: StrictStr, request_id: StrictStr,
    ) -> dict[str, Any]:
        """确认当前 L 形试算，只把输入和来源加入工程工序列表；不写盘、不存刀路。"""
        return call("cam_commit_relief_process_l_boundary", grid_id=grid_id, spec=spec,
                    corner_cutout_work_mm=corner_cutout_work_mm, document_id=document_id,
                    expected_revision=expected_revision, plan_hash=plan_hash, request_id=request_id)

    @server.strict_tool
    def cam_read_relief_process_l_boundary(
        operation_id: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        plan_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """离线复核启用且依赖匹配的已存 L 形粗精工序。只读分页，不供设备输出。"""
        return call("cam_read_relief_process_l_boundary", operation_id=operation_id, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, plan_hash=plan_hash)

    @server.strict_tool
    def cam_refresh_relief_process_l_boundary_preview(
        operation_id: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """按已存 L 形工序的原网格和原配方重算供核对；不自动确认。"""
        return call("cam_refresh_relief_process_l_boundary_preview", operation_id=operation_id,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def cam_refresh_relief_process_l_boundary_commit(
        operation_id: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt, refresh_hash: StrictStr,
    ) -> dict[str, Any]:
        """确认核过的同版本 L 工序重算；保留原 ID、顺序和创建请求，不写盘。"""
        return call("cam_refresh_relief_process_l_boundary_commit", operation_id=operation_id,
                    document_id=document_id, expected_revision=expected_revision, refresh_hash=refresh_hash)

    @server.strict_tool
    def cam_commit_relief_process_rectangular_keepout(
        grid_id: DraftingId, spec: dict[str, Any], keepout_work_mm: WorkCellBounds,
        document_id: StrictStr, expected_revision: NonNegativeInt, plan_hash: StrictStr, request_id: StrictStr,
    ) -> dict[str, Any]:
        """按当前保留框试算摘要确认，只将原声明加入工程内存，不保存轨迹或写盘。"""
        return call("cam_commit_relief_process_rectangular_keepout", grid_id=grid_id, spec=spec,
                    keepout_work_mm=keepout_work_mm, document_id=document_id,
                    expected_revision=expected_revision, plan_hash=plan_hash, request_id=request_id)

    @server.strict_tool
    def cam_read_relief_process_rectangular_keepout(
        operation_id: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50, plan_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """独立复算已启用且依赖匹配的矩形保留框工序；不提供设备输出。"""
        return call("cam_read_relief_process_rectangular_keepout", operation_id=operation_id, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, plan_hash=plan_hash)

    @server.strict_tool
    def cam_refresh_relief_process_rectangular_keepout_preview(
        operation_id: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """按原高度网格、原闭保留框及原阶段重算复核；不自动更新。"""
        return call("cam_refresh_relief_process_rectangular_keepout_preview", operation_id=operation_id,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def cam_refresh_relief_process_rectangular_keepout_commit(
        operation_id: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt, refresh_hash: StrictStr,
    ) -> dict[str, Any]:
        """确认精确匹配的本次保留框重算；只改原工序来源指纹，保持原 ID 与顺序，不写盘。"""
        return call("cam_refresh_relief_process_rectangular_keepout_commit", operation_id=operation_id,
                    document_id=document_id, expected_revision=expected_revision, refresh_hash=refresh_hash)

    @server.strict_tool
    def cam_commit_relief_process_two_tools(
        grid_id: DraftingId, spec: dict[str, Any], document_id: StrictStr, expected_revision: NonNegativeInt,
        plan_hash: StrictStr, request_id: StrictStr,
    ) -> dict[str, Any]:
        """确认完整双刀组；只将同一网格上两道原声明作为离线复核项加入工程内存。"""
        return call("cam_commit_relief_process_two_tools", grid_id=grid_id, spec=spec, document_id=document_id,
                    expected_revision=expected_revision, plan_hash=plan_hash, request_id=request_id)

    @server.strict_tool
    def cam_read_relief_process_two_tools(
        operation_id: StrictStr, phase: Literal["rough", "finish"], document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50, plan_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """重新核对这项已存双刀的全部相；仅在全部有效时分页所选相。"""
        return call("cam_read_relief_process_two_tools", operation_id=operation_id, phase=phase,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    plan_hash=plan_hash)

    @server.strict_tool
    def cam_refresh_relief_process_two_tools_preview(
        operation_id: StrictStr, phase: Literal["rough", "finish"], document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        refresh_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """按原网格和原双刀声明只读重算，返回完整组的专用确认摘要。"""
        return call("cam_refresh_relief_process_two_tools_preview", operation_id=operation_id, phase=phase,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    refresh_hash=refresh_hash)

    @server.strict_tool
    def cam_refresh_relief_process_two_tools_commit(
        operation_id: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt, refresh_hash: StrictStr,
    ) -> dict[str, Any]:
        """确认精确匹配的完整重算；只更新原网格依赖，不写盘或产生设备动作。"""
        return call("cam_refresh_relief_process_two_tools_commit", operation_id=operation_id, document_id=document_id,
                    expected_revision=expected_revision, refresh_hash=refresh_hash)

    @server.strict_tool
    def cam_commit_relief_process_rough_ball_finish(
        grid_id: DraftingId, spec: dict[str, Any], document_id: StrictStr, expected_revision: NonNegativeInt,
        plan_hash: StrictStr, request_id: StrictStr,
    ) -> dict[str, Any]:
        """确认完整平底粗与球刀精组；只将同一网格上两道原声明作为离线复核项加入工程内存。"""
        return call("cam_commit_relief_process_rough_ball_finish", grid_id=grid_id, spec=spec, document_id=document_id,
                    expected_revision=expected_revision, plan_hash=plan_hash, request_id=request_id)

    @server.strict_tool
    def cam_read_relief_process_rough_ball_finish(
        operation_id: StrictStr, phase: Literal["rough", "finish"], document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50, plan_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """重新核对这项已存平底粗与球刀精的全部相；仅在全部有效时分页所选相。"""
        return call("cam_read_relief_process_rough_ball_finish", operation_id=operation_id, phase=phase,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    plan_hash=plan_hash)

    @server.strict_tool
    def cam_refresh_relief_process_rough_ball_finish_preview(
        operation_id: StrictStr, phase: Literal["rough", "finish"], document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        refresh_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """按原网格和原平底粗与球刀精声明只读重算，返回完整组的专用确认摘要。"""
        return call("cam_refresh_relief_process_rough_ball_finish_preview", operation_id=operation_id, phase=phase,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    refresh_hash=refresh_hash)

    @server.strict_tool
    def cam_refresh_relief_process_rough_ball_finish_commit(
        operation_id: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt, refresh_hash: StrictStr,
    ) -> dict[str, Any]:
        """确认精确匹配的完整重算；只更新原网格依赖，不写盘或产生设备动作。"""
        return call("cam_refresh_relief_process_rough_ball_finish_commit", operation_id=operation_id, document_id=document_id,
                    expected_revision=expected_revision, refresh_hash=refresh_hash)

    @server.strict_tool
    def inspect_relief_playback(operation_id: StrictStr, spec: dict[str, Any], document_id: StrictStr,
                                expected_revision: NonNegativeInt) -> dict[str, Any]:
        """只读计算有效保存浮雕工序的名义圆刀采样点逐层播放，并回显已核工件坐标；不模拟实物或运行设备。"""
        return call("inspect_relief_playback", operation_id=operation_id, spec=spec, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def inspect_relief_playback_explicit_points(
        operation_id: StrictStr, spec: ReliefExplicitPointsInput, source_plan_hash: ProjectRecipeDigest,
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """按当前已存同刀矩形浮雕摘要与明确工件 XY 给出名义逐层样点，非设备仿真。"""
        return call("inspect_relief_playback_explicit_points", operation_id=operation_id, spec=spec.model_dump(),
                    source_plan_hash=source_plan_hash, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def read_relief_playback_explicit_points_frame(
        operation_id: StrictStr, spec: ReliefExplicitPointsInput, source_plan_hash: ProjectRecipeDigest,
        frame_index: NonNegativeInt, playback_hash: ProjectRecipeDigest, document_id: StrictStr,
        expected_revision: NonNegativeInt,
        offset: Annotated[StrictInt, Field(ge=0, le=MAX_RELIEF_EXPLICIT_POINTS)] = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """读明确工件 XY 的同一当前矩形名义样点帧及真实 S20/S19 动作来源。"""
        return call("read_relief_playback_explicit_points_frame", operation_id=operation_id, spec=spec.model_dump(),
                    source_plan_hash=source_plan_hash, frame_index=frame_index, playback_hash=playback_hash,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit)

    @server.strict_tool
    def inspect_relief_playback_l_boundary(
        operation_id: StrictStr, spec: dict[str, Any], document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """只读已存 L 形浮雕的名义样点逐层复核；闭缺角无料面值，不运行设备。"""
        return call("inspect_relief_playback_l_boundary", operation_id=operation_id, spec=spec,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def read_relief_playback_l_boundary_frame(
        operation_id: StrictStr, spec: dict[str, Any], frame_index: NonNegativeInt, playback_hash: StrictStr,
        document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """按已存 L 形播放摘要分页，只读同一工序的当前层样点与未评估缺角。"""
        return call("read_relief_playback_l_boundary_frame", operation_id=operation_id, spec=spec,
                    frame_index=frame_index, playback_hash=playback_hash, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit)

    @server.strict_tool
    def inspect_relief_playback_rectangular_keepout(
        operation_id: StrictStr, spec: dict[str, Any], document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """只读已存矩形保留框浮雕的明确工件 XY 样点逐层摘要。闭框不评估，不输出设备路径。"""
        return call("inspect_relief_playback_rectangular_keepout", operation_id=operation_id, spec=spec,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def read_relief_playback_rectangular_keepout_frame(
        operation_id: StrictStr, spec: dict[str, Any], frame_index: NonNegativeInt, playback_hash: StrictStr,
        document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """按严格播放摘要取同一 v16 工序的明确样点帧，列可核对的原始层动作。"""
        return call("read_relief_playback_rectangular_keepout_frame", operation_id=operation_id, spec=spec,
                    frame_index=frame_index, playback_hash=playback_hash, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit)

    @server.strict_tool
    def inspect_relief_playback_two_tools(
        operation_id: StrictStr, spec: dict[str, Any], document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """在一组明确工件 XY 上，比较有效已存双刀各自从原料顶开始的名义样点；不叠加两刀。"""
        return call("inspect_relief_playback_two_tools", operation_id=operation_id, spec=spec,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def read_relief_playback_two_tools_frame(
        operation_id: StrictStr, spec: dict[str, Any], phase: Literal["rough", "finish"], frame_index: NonNegativeInt,
        playback_hash: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """两相有效才可按同组摘要分页；每个接触/降深动作及 S19 索引均来自所选独立相。"""
        return call("read_relief_playback_two_tools_frame", operation_id=operation_id, spec=spec, phase=phase,
                    frame_index=frame_index, playback_hash=playback_hash, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit)

    @server.strict_tool
    def inspect_relief_rough_ball_finish_allowance(
        operation_id: StrictStr, source_plan_hash: StrictStr,
        action_indices: Annotated[list[NonNegativeInt], Field(min_length=1, max_length=MAX_RELIEF_ALLOWANCE_ACTIONS)],
        max_nominal_vertical_allowance_mm: StrictInt | FiniteFloat,
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """仅核当前 v20 所选球刀切段的完整局部名义余量界；不改工序或放行设备。"""
        return call("inspect_relief_rough_ball_finish_allowance", operation_id=operation_id,
                    source_plan_hash=source_plan_hash, action_indices=action_indices,
                    max_nominal_vertical_allowance_mm=max_nominal_vertical_allowance_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_relief_playback_rough_ball_finish(
        operation_id: StrictStr, spec: dict[str, Any], source_plan_hash: StrictStr, document_id: StrictStr,
        expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """以当前 v20 已存两相摘要审核同一明确工件 XY，只给各相独立的名义样点，不累计去料。"""
        return call("inspect_relief_playback_rough_ball_finish", operation_id=operation_id, spec=spec,
                    source_plan_hash=source_plan_hash, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def read_relief_playback_rough_ball_finish_frame(
        operation_id: StrictStr, spec: dict[str, Any], source_plan_hash: StrictStr, phase: Literal["rough", "finish"],
        frame_index: NonNegativeInt, playback_hash: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """两相完整验证才读所选相的名义 Z、球面高度界及真实动作；不写出。"""
        return call("read_relief_playback_rough_ball_finish_frame", operation_id=operation_id, spec=spec,
                    source_plan_hash=source_plan_hash, phase=phase, frame_index=frame_index,
                    playback_hash=playback_hash, document_id=document_id, expected_revision=expected_revision,
                    offset=offset, limit=limit)

    @server.strict_tool
    def read_relief_playback_frame(
        operation_id: StrictStr, spec: dict[str, Any], frame_index: NonNegativeInt, playback_hash: StrictStr,
        document_id: StrictStr, expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """按同工序、工程版本及采样摘要只读某层名义播放帧；帧 0 为原始料顶样点。"""
        return call("read_relief_playback_frame", operation_id=operation_id, spec=spec, document_id=document_id,
                    expected_revision=expected_revision, frame_index=frame_index, playback_hash=playback_hash,
                    offset=offset, limit=limit)

    @server.strict_tool
    def inspect_planar_playback(operation_id: StrictStr, spec: dict[str, Any], document_id: StrictStr,
                                expected_revision: NonNegativeInt) -> dict[str, Any]:
        """只读复核一道可用的已存二维平底刀工序，计算名义离散样点逐层播放，不操作设备。"""
        return call("inspect_planar_playback", operation_id=operation_id, spec=spec, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def inspect_planar_playback_cells(
        operation_id: DraftingId, model_hash: StrictStr,
        cells_work_xy_mm: Annotated[list[WorkCellBounds], Field(min_length=1, max_length=MAX_PROBE_CELLS)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """逐格复核一道有效已存直线工序；只有同一真实切线的平底刀名义足迹能包住整格才有证据。"""
        return call("inspect_planar_playback_cells", operation_id=operation_id, model_hash=model_hash,
                    cells_work_xy_mm=cells_work_xy_mm, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_planar_playback_cell_union(
        operation_id: DraftingId, model_hash: StrictStr, target_z_mm: StrictInt | FiniteFloat,
        cells_work_xy_mm: Annotated[list[WorkCellBounds], Field(min_length=1, max_length=MAX_UNION_CELLS)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """把明确的小矩形作精确二分，每个叶格仅用同一实际定深直线作证；无完整证据就保留未知。"""
        return call("inspect_planar_playback_cell_union", operation_id=operation_id, model_hash=model_hash,
                    target_z_mm=target_z_mm, cells_work_xy_mm=cells_work_xy_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def read_planar_playback_frame(
        operation_id: StrictStr, spec: dict[str, Any], frame_index: NonNegativeInt, playback_hash: StrictStr,
        document_id: StrictStr, expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """读取同一工序/版本/采样摘要的名义点帧；动作索引可在同一 S14 工序查询。"""
        return call("read_planar_playback_frame", operation_id=operation_id, spec=spec, document_id=document_id,
                    expected_revision=expected_revision, frame_index=frame_index, playback_hash=playback_hash,
                    offset=offset, limit=limit)

    @server.strict_tool
    def height_grid_section(grid_id: DraftingId, document_id: StrictStr, start_mm: DraftingXY,
                            end_mm: DraftingXY, sample_count: Annotated[StrictInt, Field(ge=2, le=512)] = 51) -> dict[str, Any]:
        """只读在明确 XY 毫米坐标之间取浮雕剖面。"""
        return call("height_grid_section", grid_id=grid_id, document_id=document_id,
                    start_mm=start_mm, end_mm=end_mm, sample_count=sample_count)

    @server.strict_tool
    def view_height_grid(grid_id: DraftingId, document_id: StrictStr, yaw_deg: FiniteFloat = -35,
                         pitch_deg: FiniteFloat = 35,
                         max_side: Annotated[StrictInt, Field(ge=2, le=64)] = 32) -> dict[str, Any]:
        """获取可旋转线框的只读正交投影，不写工程。"""
        return call("view_height_grid", grid_id=grid_id, document_id=document_id, yaw_deg=yaw_deg,
                    pitch_deg=pitch_deg, max_side=max_side)

    @server.strict_tool
    def compare_jdp_dxf_primitive(
        jdp_path: StrictStr, dxf_path: StrictStr,
        jdp_layer: Annotated[StrictStr, Field(min_length=1, max_length=JDP_LAYER_NAME_LIMIT)],
        dxf_layer: Annotated[StrictStr, Field(min_length=1, max_length=MAX_DXF_COMPARE_LAYER)],
        tolerance_mm: Annotated[StrictFloat, Field(ge=MIN_COMPARE_TOLERANCE_MM, le=MAX_COMPARE_TOLERANCE_MM,
                                                   allow_inf_nan=False)],
        dxf_source_unit: Literal["mm"] | None = None,
    ) -> dict[str, Any]:
        """只读对照明确图层的一条直线或一个完整圆；无单位的 R12 DXF 必须明确为 mm。"""
        return call("compare_jdp_dxf_primitive", jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer,
                    dxf_layer=dxf_layer, tolerance_mm=tolerance_mm, dxf_source_unit=dxf_source_unit)

    @server.strict_tool
    def compare_jdp_dxf_arc(
        jdp_path: StrictStr, dxf_path: StrictStr,
        jdp_layer: Annotated[StrictStr, Field(min_length=1, max_length=JDP_LAYER_NAME_LIMIT)],
        dxf_layer: Annotated[StrictStr, Field(min_length=1, max_length=MAX_DXF_COMPARE_LAYER)],
        tolerance_mm: Annotated[StrictFloat, Field(ge=MIN_COMPARE_TOLERANCE_MM, le=MAX_COMPARE_TOLERANCE_MM,
                                                   allow_inf_nan=False)],
        dxf_source_unit: Literal["mm"] | None = None,
    ) -> dict[str, Any]:
        """只读对照一条独立圆弧；结果是同扫角比例点位的保守毫米偏差上界。"""
        return call("compare_jdp_dxf_arc", jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer,
                    dxf_layer=dxf_layer, tolerance_mm=tolerance_mm, dxf_source_unit=dxf_source_unit)

    @server.strict_tool
    def compare_jdp_dxf_rounded_rectangle(
        jdp_path: StrictStr, dxf_path: StrictStr,
        jdp_layer: Annotated[StrictStr, Field(min_length=1, max_length=JDP_LAYER_NAME_LIMIT)],
        dxf_layer: Annotated[StrictStr, Field(min_length=1, max_length=MAX_DXF_COMPARE_LAYER)],
        tolerance_mm: Annotated[StrictFloat, Field(ge=MIN_COMPARE_TOLERANCE_MM, le=MAX_COMPARE_TOLERANCE_MM,
                                                   allow_inf_nan=False)],
        dxf_source_unit: Literal["mm"] | None = None,
    ) -> dict[str, Any]:
        """只读对照单个轴对齐圆角矩形闭环，逐段报告保守毫米偏差上界。"""
        return call("compare_jdp_dxf_rounded_rectangle", jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer,
                    dxf_layer=dxf_layer, tolerance_mm=tolerance_mm, dxf_source_unit=dxf_source_unit)

    @server.strict_tool
    def compare_jdp_dxf_open_line_arc_chain(
        jdp_path: StrictStr, dxf_path: StrictStr,
        jdp_layer: Annotated[StrictStr, Field(min_length=1, max_length=JDP_LAYER_NAME_LIMIT)],
        dxf_layer: Annotated[StrictStr, Field(min_length=1, max_length=MAX_DXF_COMPARE_LAYER)],
        tolerance_mm: Annotated[StrictFloat, Field(ge=MIN_COMPARE_TOLERANCE_MM, le=MAX_COMPARE_TOLERANCE_MM,
                                                   allow_inf_nan=False)],
        dxf_source_unit: Literal["mm"] | None = None,
    ) -> dict[str, Any]:
        """只读对照单条开放直线—真圆弧—直线，报告整链方向和首次超差段。"""
        return call("compare_jdp_dxf_open_line_arc_chain", jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer,
                    dxf_layer=dxf_layer, tolerance_mm=tolerance_mm, dxf_source_unit=dxf_source_unit)

    @server.strict_tool
    def compare_jdp_dxf_extended_open_chain(
        jdp_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        dxf_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        jdp_layer: Annotated[StrictStr, Field(min_length=1, max_length=JDP_LAYER_NAME_LIMIT)],
        dxf_layer: Annotated[StrictStr, Field(min_length=1, max_length=MAX_DXF_COMPARE_LAYER)],
        dxf_source_unit: Literal["mm"],
        expected_jdp_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_dxf_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
    ) -> dict[str, Any]:
        """只读比较 JDP 与毫米 R12 的四段开放真弧线稿、原接缝和整链方向。"""
        return call("compare_jdp_dxf_extended_open_chain", jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer,
                    dxf_layer=dxf_layer, dxf_source_unit=dxf_source_unit, expected_jdp_sha256=expected_jdp_sha256,
                    expected_dxf_sha256=expected_dxf_sha256)

    @server.strict_tool
    def compare_jdp_dxf_two_arc_open_chain(
        jdp_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        dxf_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        jdp_layer: Annotated[StrictStr, Field(min_length=1, max_length=JDP_LAYER_NAME_LIMIT)],
        dxf_layer: Annotated[StrictStr, Field(min_length=1, max_length=MAX_DXF_COMPARE_LAYER)],
        dxf_source_unit: Literal["mm"],
        expected_jdp_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_dxf_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
    ) -> dict[str, Any]:
        """只读对照两份真弧—直线—真弧源图；整链方向唯一通过才匹配，不写入。"""
        return call("compare_jdp_dxf_two_arc_open_chain", jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer,
                    dxf_layer=dxf_layer, dxf_source_unit=dxf_source_unit,
                    expected_jdp_sha256=expected_jdp_sha256, expected_dxf_sha256=expected_dxf_sha256)

    @server.strict_tool
    def inspect_rounded_reference_evidence(
        path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
    ) -> dict[str, Any]:
        """只读核对 100×60 R5 样件的两份文件摘要及几何，不认证来源或实机验收。"""
        return call("inspect_rounded_reference_evidence", path=path)

    @server.strict_tool
    def verify_rounded_reference_toolpath(
        path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        audit_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        expected_audit_sha256: Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")],
    ) -> dict[str, Any]:
        """按双源文件和固定圆角样件设置，只读复核既有离线刀路审核文件。"""
        return call("verify_rounded_reference_toolpath", path=path, audit_path=audit_path,
                    expected_audit_sha256=expected_audit_sha256)

    @server.strict_tool
    def verify_open_chain_source_audit(
        jdp_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        dxf_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        audit_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        jdp_layer: Annotated[StrictStr, Field(min_length=1, max_length=JDP_LAYER_NAME_LIMIT)],
        dxf_layer: Annotated[StrictStr, Field(min_length=1, max_length=MAX_DXF_COMPARE_LAYER)],
        expected_jdp_sha256: Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")],
        expected_dxf_sha256: Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")],
        expected_audit_sha256: Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")],
    ) -> dict[str, Any]:
        """只读核对一条无补偿开放描线审核，逐层匹配可信摘要指定的 JDP 与毫米 R12 原图。"""
        return call("verify_open_chain_source_audit", jdp_path=jdp_path, dxf_path=dxf_path, audit_path=audit_path,
                    jdp_layer=jdp_layer, dxf_layer=dxf_layer, expected_jdp_sha256=expected_jdp_sha256,
                    expected_dxf_sha256=expected_dxf_sha256, expected_audit_sha256=expected_audit_sha256)

    @server.strict_tool
    def verify_extended_trace_offline_audit(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        audit_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        expected_audit_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
    ) -> dict[str, Any]:
        """核对已存离线 v1 报告、给定原点及当前四段线稿的每层几何；不写文件、不执行。"""
        return call("verify_extended_trace_offline_audit", document_id=document_id, expected_revision=expected_revision,
                    entity_id=entity_id, audit_path=audit_path, expected_audit_sha256=expected_audit_sha256,
                    expected_work_origin_mm=expected_work_origin_mm)

    @server.strict_tool
    def verify_extended_trace_offline_depth_schedule(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        audit_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        expected_audit_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        expected_final_depth_mm: Annotated[StrictFloat, Field(gt=EPSILON, le=MAX_GEOMETRY_MM, allow_inf_nan=False)],
        expected_max_stepdown_mm: Annotated[StrictFloat, Field(gt=EPSILON, le=MAX_GEOMETRY_MM, allow_inf_nan=False)],
    ) -> dict[str, Any]:
        """先核对四段线稿几何，再按独立给定的终深及单层上限核对报告的每层深度；不执行。"""
        return call("verify_extended_trace_offline_depth_schedule", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, audit_path=audit_path,
                    expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
                    expected_final_depth_mm=expected_final_depth_mm,
                    expected_max_stepdown_mm=expected_max_stepdown_mm)

    @server.strict_tool
    def verify_two_arc_trace_offline_audit(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        audit_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        expected_audit_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        expected_final_depth_mm: Annotated[StrictFloat, Field(gt=EPSILON, le=MAX_GEOMETRY_MM, allow_inf_nan=False)],
        expected_max_stepdown_mm: Annotated[StrictFloat, Field(gt=EPSILON, le=MAX_GEOMETRY_MM, allow_inf_nan=False)],
    ) -> dict[str, Any]:
        """只读核对开放双真弧线稿和已存 v1 中心线报告的每层形状及独立预期深度；不写文件、不执行。"""
        return call("verify_two_arc_trace_offline_audit", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, audit_path=audit_path,
                    expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
                    expected_final_depth_mm=expected_final_depth_mm,
                    expected_max_stepdown_mm=expected_max_stepdown_mm)

    @server.strict_tool
    def verify_extended_trace_source_handoff(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        jdp_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        dxf_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        audit_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        jdp_layer: Annotated[StrictStr, Field(min_length=1, max_length=JDP_LAYER_NAME_LIMIT)],
        dxf_layer: Annotated[StrictStr, Field(min_length=1, max_length=MAX_DXF_COMPARE_LAYER)],
        dxf_source_unit: Literal["mm"],
        expected_jdp_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_dxf_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_audit_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        expected_final_depth_mm: Annotated[StrictFloat, Field(gt=EPSILON, le=MAX_GEOMETRY_MM, allow_inf_nan=False)],
        expected_max_stepdown_mm: Annotated[StrictFloat, Field(gt=EPSILON, le=MAX_GEOMETRY_MM, allow_inf_nan=False)],
    ) -> dict[str, Any]:
        """贯通核对两份来源、当前四段线稿与已存审核的平面和预期层深；不写入、不执行。"""
        return call("verify_extended_trace_source_handoff", document_id=document_id, expected_revision=expected_revision,
                    entity_id=entity_id, jdp_path=jdp_path, dxf_path=dxf_path, audit_path=audit_path,
                    jdp_layer=jdp_layer, dxf_layer=dxf_layer, dxf_source_unit=dxf_source_unit,
                    expected_jdp_sha256=expected_jdp_sha256, expected_dxf_sha256=expected_dxf_sha256,
                    expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
                    expected_final_depth_mm=expected_final_depth_mm,
                    expected_max_stepdown_mm=expected_max_stepdown_mm)

    @server.strict_tool
    def verify_two_arc_trace_source_handoff(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        jdp_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        dxf_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        audit_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        jdp_layer: Annotated[StrictStr, Field(min_length=1, max_length=JDP_LAYER_NAME_LIMIT)],
        dxf_layer: Annotated[StrictStr, Field(min_length=1, max_length=MAX_DXF_COMPARE_LAYER)],
        dxf_source_unit: Literal["mm"],
        expected_jdp_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_dxf_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_audit_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        expected_final_depth_mm: Annotated[StrictFloat, Field(gt=EPSILON, le=MAX_GEOMETRY_MM, allow_inf_nan=False)],
        expected_max_stepdown_mm: Annotated[StrictFloat, Field(gt=EPSILON, le=MAX_GEOMETRY_MM, allow_inf_nan=False)],
    ) -> dict[str, Any]:
        """贯通核对两份来源、当前双真弧线稿与已存审核的平面和预期层深；不写入、不执行。"""
        return call("verify_two_arc_trace_source_handoff", document_id=document_id, expected_revision=expected_revision,
                    entity_id=entity_id, jdp_path=jdp_path, dxf_path=dxf_path, audit_path=audit_path,
                    jdp_layer=jdp_layer, dxf_layer=dxf_layer, dxf_source_unit=dxf_source_unit,
                    expected_jdp_sha256=expected_jdp_sha256, expected_dxf_sha256=expected_dxf_sha256,
                    expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
                    expected_final_depth_mm=expected_final_depth_mm,
                    expected_max_stepdown_mm=expected_max_stepdown_mm)

    @server.strict_tool
    def import_jdp(path: str, document_id: str, expected_revision: StrictInt,
                   source_unit: Literal["mm"] | None = None) -> dict[str, Any]:
        """只读导入支持的 JDPaint 5.21 二维 0x5021 工程。"""
        return call("import_jdp", path=path, document_id=document_id, expected_revision=expected_revision,
                    source_unit=source_unit)

    @server.strict_tool
    def relief_preview(path: str, width_mm: StrictFloat, height_mm: StrictFloat,
                       z_min_mm: StrictFloat, z_max_mm: StrictFloat) -> dict[str, Any]:
        """只读预览项目内的灰度 PNG 高度场；返回毫米坐标和逐行高度。"""
        return call("relief_preview", path=path, width_mm=width_mm, height_mm=height_mm,
                    z_min_mm=z_min_mm, z_max_mm=z_max_mm)

    @server.strict_tool
    def relief_section(path: str, width_mm: StrictFloat, height_mm: StrictFloat,
                       z_min_mm: StrictFloat, z_max_mm: StrictFloat,
                       start_mm: Position, end_mm: Position, sample_count: StrictInt = 51) -> dict[str, Any]:
        """按起终点顺序双线性读取灰度浮雕直线剖面，不写工程。"""
        return call("relief_section", path=path, width_mm=width_mm, height_mm=height_mm,
                    z_min_mm=z_min_mm, z_max_mm=z_max_mm, start_mm=start_mm, end_mm=end_mm,
                    sample_count=sample_count)

    @server.strict_tool
    def relief_export_obj(path: str, output_path: str, width_mm: StrictFloat, height_mm: StrictFloat,
                          z_min_mm: StrictFloat, z_max_mm: StrictFloat,
                          base_z_mm: StrictFloat | None = None) -> dict[str, Any]:
        """导出三角 OBJ；提供底面毫米 Z 则封底和侧壁。不覆盖文件、不写工程。"""
        return call("relief_export_obj", path=path, output_path=output_path, width_mm=width_mm,
                    height_mm=height_mm, z_min_mm=z_min_mm, z_max_mm=z_max_mm, base_z_mm=base_z_mm)

    @server.strict_tool
    def relief_measure(path: str, width_mm: StrictFloat, height_mm: StrictFloat,
                       z_min_mm: StrictFloat, z_max_mm: StrictFloat,
                       base_z_mm: StrictFloat | None = None) -> dict[str, Any]:
        """量测灰度浮雕网格范围和上表面积；有底面才按三角网格计算体积。只读。"""
        return call("relief_measure", path=path, width_mm=width_mm, height_mm=height_mm,
                    z_min_mm=z_min_mm, z_max_mm=z_max_mm, base_z_mm=base_z_mm)

    @server.strict_tool
    def relief_crop_png(path: str, output_path: str, left_px: StrictInt, top_px: StrictInt,
                        width_px: StrictInt, height_px: StrictInt) -> dict[str, Any]:
        """按左上零基像素裁剪灰度 PNG；不缩放、不覆盖、不写工程。"""
        return call("relief_crop_png", path=path, output_path=output_path, left_px=left_px,
                    top_px=top_px, width_px=width_px, height_px=height_px)

    @server.strict_tool
    def relief_level_preview(path: str, width_mm: StrictFloat, height_mm: StrictFloat,
                             z_min_mm: StrictFloat, z_max_mm: StrictFloat, level_z_mm: StrictFloat) -> dict[str, Any]:
        """返回按 OBJ 三角剖分求得的单层等高线段；不合并、不写工程。"""
        return call("relief_level_preview", path=path, width_mm=width_mm, height_mm=height_mm,
                    z_min_mm=z_min_mm, z_max_mm=z_max_mm, level_z_mm=level_z_mm)

    @server.strict_tool
    def relief_level_paths(path: str, width_mm: StrictFloat, height_mm: StrictFloat,
                           z_min_mm: StrictFloat, z_max_mm: StrictFloat, level_z_mm: StrictFloat) -> dict[str, Any]:
        """连接单层等高线段为折线或闭环；分岔拆开并返回节点，不写工程。"""
        return call("relief_level_paths", path=path, width_mm=width_mm, height_mm=height_mm,
                    z_min_mm=z_min_mm, z_max_mm=z_max_mm, level_z_mm=level_z_mm)

    @server.strict_tool
    def relief_export_level_dxf(path: str, output_path: str, width_mm: StrictFloat, height_mm: StrictFloat,
                                z_min_mm: StrictFloat, z_max_mm: StrictFloat, level_z_mm: StrictFloat) -> dict[str, Any]:
        """将无分岔的非空等高线投影到 XY，导出新 R12 DXF，不改工程。"""
        return call("relief_export_level_dxf", path=path, output_path=output_path, width_mm=width_mm,
                    height_mm=height_mm, z_min_mm=z_min_mm, z_max_mm=z_max_mm, level_z_mm=level_z_mm)

    @server.strict_tool
    def relief_level_batch(path: str, width_mm: StrictFloat, height_mm: StrictFloat,
                           z_min_mm: StrictFloat, z_max_mm: StrictFloat,
                           levels_z_mm: Annotated[list[StrictFloat], Field(min_length=1, max_length=MAX_BATCH_LEVELS)]) -> dict[str, Any]:
        """按输入顺序预览多高度等高路径和分岔，保留空层，不写工程。"""
        return call("relief_level_batch", path=path, width_mm=width_mm, height_mm=height_mm,
                    z_min_mm=z_min_mm, z_max_mm=z_max_mm, levels_z_mm=levels_z_mm)

    @server.strict_tool
    def relief_export_batch_dxf(path: str, output_path: str, width_mm: StrictFloat, height_mm: StrictFloat,
                                z_min_mm: StrictFloat, z_max_mm: StrictFloat,
                                levels_z_mm: Annotated[list[StrictFloat], Field(min_length=1, max_length=MAX_BATCH_LEVELS)]) -> dict[str, Any]:
        """导出多高度的二维 R12 DXF；返回原始 Z 与非空层的映射，不覆盖、不写工程。"""
        return call("relief_export_batch_dxf", path=path, output_path=output_path, width_mm=width_mm,
                    height_mm=height_mm, z_min_mm=z_min_mm, z_max_mm=z_max_mm, levels_z_mm=levels_z_mm)

    @server.tool(structured_output=True)
    def get_selection(document_id: str) -> dict[str, Any]:
        """读取二维画布选区；另列可选的只读空间观察拾取，不属于二维编辑目标。"""
        return call("get_selection", document_id=document_id)

    @server.strict_tool
    def query_selection_candidates(query: SelectionCandidateQuery, document_id: StrictStr,
                                   expected_revision: NonNegativeInt, limit: GroupPageLimit = 50) -> dict[str, Any]:
        """以明确范围和精确过滤按图纸顺序读取候选，不会选中任何对象。"""
        return call("query_selection_candidates", query=query.model_dump(exclude_none=True, exclude_unset=True),
                    document_id=document_id, expected_revision=expected_revision, limit=limit)

    @server.strict_tool
    def read_selection_candidates(
        query: SelectionCandidateQuery, candidate_hash: StrictStr, document_id: StrictStr,
        expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt,
        offset: Annotated[StrictInt, Field(ge=0, le=MAX_CANDIDATES)] = 0, limit: GroupPageLimit = 50,
    ) -> dict[str, Any]:
        """在相同工程、修订、选区代数和候选摘要下读取候选分页。"""
        return call("read_selection_candidates", query=query.model_dump(exclude_none=True, exclude_unset=True),
                    candidate_hash=candidate_hash, document_id=document_id, expected_revision=expected_revision,
                    expected_selection_epoch=expected_selection_epoch, offset=offset, limit=limit)

    @server.strict_tool
    def confirm_selection_candidates(
        query: SelectionCandidateQuery, entity_ids: Annotated[list[DraftingId], Field(min_length=1, max_length=MAX_CHOICES)],
        candidate_hash: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt,
        expected_selection_epoch: NonNegativeInt,
    ) -> dict[str, Any]:
        """明确确认候选 ID，按给定次序仅替换当前选区；不会改图、历史、刀路或文件。"""
        return call("confirm_selection_candidates", query=query.model_dump(exclude_none=True, exclude_unset=True),
                    entity_ids=entity_ids, candidate_hash=candidate_hash, document_id=document_id,
                    expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch)

    @server.strict_tool
    def validate_edit_intent(
        steps: Annotated[list[TransactionStepInput], Field(min_length=1, max_length=MAX_EDIT_STEPS)],
        units: Literal["mm"], expected_workspace_key: Annotated[StrictStr, Field(pattern=r"^engraving-[a-f0-9]{24}$")],
        expected_document_id: DraftingId, expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt,
    ) -> dict[str, Any]:
        """A112 仅核对本次有序选区中明确 ID 的毫米平移或角色。原工作区、工程、修订、选区代数及 mm 单位均必填；不猜对象、不预览、不建票或改图。"""
        if expected_workspace_key != workspace_key(workspace):
            return error_reply("WORKSPACE_MISMATCH", "指令工作区与当前 MCP 配置不符，请重新读取交接。")
        declared_steps = [row.model_dump() for row in steps]
        response = call("validate_edit_intent", steps=declared_steps, units=units,
                        expected_workspace_key=expected_workspace_key, expected_document_id=expected_document_id,
                        expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch)
        result = response.get("result")
        if response.get("ok"):
            if not isinstance(result, dict) or result.get("workspace_key") != expected_workspace_key:
                return error_reply("WORKSPACE_MISMATCH", "返回的指令工作区不符，请重新读取交接。")
            if (result.get("document_id") != expected_document_id
                    or type(result.get("revision")) is not int or result["revision"] != expected_revision):
                return error_reply("STALE_DOCUMENT", "返回的指令工程或版本不符，请重新读取交接。")
            if (type(result.get("selection_epoch")) is not int or result["selection_epoch"] != expected_selection_epoch):
                return error_reply("STALE_SELECTION", "返回的指令选区不符，请重新读取交接。")
            if (result.get("scope") != "edit_intent_validation" or result.get("status") != "validated"
                    or result.get("units") != "mm" or result.get("steps") != declared_steps
                    or result.get("applied") is not False or result.get("writes_files") is not False
                    or result.get("preview_required") is not True or result.get("confirmation_required") is not True
                    or "preview_id" in result or "plan_hash" in result):
                return error_reply("INVALID_INTENT_RESPONSE", "返回的指令核对范围不符，请重新核对当前工作台。")
        return response

    @server.strict_tool
    def preview_edit_transaction(steps: Annotated[list[TransactionStepInput], Field(min_length=1, max_length=MAX_EDIT_STEPS)],
                                 document_id: StrictStr, expected_revision: NonNegativeInt,
                                 handoff: TransactionHandoffInput | None = None) -> dict[str, Any]:
        """仅预览毫米平移与轮廓角色。可显式提交 A112 handoff 工作区、原选区代数、mm 和 intent_hash；这种票据只能由本机桌面审阅确认，不由 MCP 代点。"""
        declared = [row.model_dump() for row in steps]
        if handoff is None:
            return call("preview_edit_transaction", steps=declared, document_id=document_id,
                        expected_revision=expected_revision)
        if handoff.expected_workspace_key != workspace_key(workspace):
            return error_reply("WORKSPACE_MISMATCH", "试算工作区与当前 MCP 配置不符。")
        response = call("preview_edit_transaction", steps=declared, document_id=document_id,
                        expected_revision=expected_revision, handoff=handoff.model_dump())
        if not response.get("ok"):
            return response
        result = response.get("result")
        if not isinstance(result, dict) or result.get("workspace_key") != handoff.expected_workspace_key:
            return error_reply("WORKSPACE_MISMATCH", "返回的试算工作区不符。")
        if (result.get("document_id") != document_id or type(result.get("revision")) is not int
                or result["revision"] != expected_revision):
            return error_reply("STALE_DOCUMENT", "返回的试算工程或版本不符。")
        if (type(result.get("selection_epoch")) is not int
                or result["selection_epoch"] != handoff.expected_selection_epoch):
            return error_reply("STALE_SELECTION", "返回的试算选区不符。")
        try:
            metadata = {"preview_id", "plan_hash", "confirmation_required", "expires_in_seconds",
                        "workspace_key", "intent_hash", "local_confirmation_required", "applied", "writes_files"}
            report = {key: value for key, value in result.items() if key not in metadata}
            same_steps = [{"operation": row["operation"], **row["parameters"]}
                          for row in report["steps"]] == declared
            ticket_id = result["preview_id"]
            valid_id = (type(ticket_id) is str and len(ticket_id) == 32
                        and all(char in "0123456789abcdef" for char in ticket_id))
            valid = (valid_id and same_steps and result.get("units") == "mm"
                     and result.get("scope") == "edit_transaction_preview"
                     and result.get("intent_hash") == handoff.intent_hash
                     and result.get("confirmation_required") is True
                     and result.get("local_confirmation_required") is True
                     and result.get("applied") is False and result.get("writes_files") is False
                     and result.get("plan_hash") == canonical_digest(report))
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
            valid = False
        if not valid:
            return error_reply("INVALID_HANDOFF_RESPONSE", "返回的接回试算摘要或参数不符；请在本机重新核对，不要重放写入。")
        return response

    @server.strict_tool
    def preview_r12_contour_role_edit(
        document_id: StrictStr, expected_revision: NonNegativeInt,
        source_id: Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{32}$")], source_sha256: ProjectRecipeDigest,
        proposals: Annotated[list[R12RoleProposalInput], Field(min_length=1, max_length=MAX_R12_ROLE_PROPOSALS)],
    ) -> dict[str, Any]:
        """按独立核对的原 SHA、导入实例、原序和明确提议复核，只预览新增角色。绝不覆盖、清除或应用。"""
        return call("preview_r12_contour_role_edit", document_id=document_id, expected_revision=expected_revision,
                    source_id=source_id, source_sha256=source_sha256,
                    proposals=[row.model_dump() for row in proposals])

    @server.strict_tool
    def confirm_edit_transaction(preview_id: Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{32}$")],
                                 plan_hash: Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")],
                                 document_id: StrictStr, expected_revision: NonNegativeInt,
                                 expected_selection_epoch: NonNegativeInt, confirmed: StrictBool) -> dict[str, Any]:
        """普通 S29：用户审阅同一预览并明确确认后调用。A113 handoff 票据拒绝 MCP 确认，须在本机桌面确认。"""
        return call("confirm_edit_transaction", preview_id=preview_id, plan_hash=plan_hash, document_id=document_id,
                    expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch,
                    confirmed=confirmed)

    @server.strict_tool
    def preview_drawing_batch(items: Annotated[list[DrawingBatchInput], Field(min_length=1, max_length=MAX_DRAWING_BATCH)],
                              document_id: StrictStr, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """预览现有图层的 line、circle、basic 或 curve，不写图。basic.spec.mode 可为 point、
        circle_diameter、circle_diameter_ends、circle_three_points、ellipse_box、ellipse_axes、ellipse_directed、
        rectangle_corners、polygon_inscribed、polygon_circumscribed、polygon_edge、star_two_radii。尺寸/坐标为毫米。
        椭圆默认保存为解析曲线；仅显式提供 tolerance_mm 才生成近似闭合折线。curve.spec.mode 为 segments 或 fit，见 docs/a203-native-curves.md。审阅后另用原确认入口；参数见 docs/a202-basic-drawing.md。"""
        return call("preview_drawing_batch", items=[item.model_dump() for item in items],
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def confirm_drawing_batch(preview_id: ChineseEditId, plan_hash: ChineseEditHash, document_id: StrictStr,
                              expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt,
                              confirmed: StrictBool) -> dict[str, Any]:
        """人工审阅后另行确认整批绘制，一次改图、可一次撤销，不改变选区或写文件。"""
        return call("confirm_drawing_batch", preview_id=preview_id, plan_hash=plan_hash, document_id=document_id,
                    expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch,
                    confirmed=confirmed)

    @server.strict_tool
    def read_drawing_batch_result(result_id: ChineseEditId, result_hash: ChineseEditHash, document_id: StrictStr,
                                  expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt) -> dict[str, Any]:
        """从当前图纸复核本次批绘制的真实原生对象，不重跑编辑。"""
        return call("read_drawing_batch_result", result_id=result_id, result_hash=result_hash, document_id=document_id,
                    expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch)

    @server.strict_tool
    def preview_chinese_drawing_task(task: ChineseDrawingText, document_id: StrictStr,
                                     expected_revision: NonNegativeInt) -> dict[str, Any]:
        """从空白工作台按固定句式预览原生直线／圆，不在预览时写图。"""
        return call("preview_chinese_drawing_task", task=task, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def confirm_chinese_drawing_task(preview_id: ChineseEditId, plan_hash: ChineseEditHash, document_id: StrictStr,
                                     expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt,
                                     confirmed: StrictBool) -> dict[str, Any]:
        """审阅固定中文绘制预览后另行确认，一笔内存操作，不改文件。"""
        return call("confirm_chinese_drawing_task", preview_id=preview_id, plan_hash=plan_hash,
                    document_id=document_id, expected_revision=expected_revision,
                    expected_selection_epoch=expected_selection_epoch, confirmed=confirmed)

    @server.strict_tool
    def read_chinese_drawing_result(result_id: ChineseEditId, result_hash: ChineseEditHash, document_id: StrictStr,
                                    expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt) -> dict[str, Any]:
        """复核本次中文批绘制的现有真实对象，不再次绘制或导出。"""
        return call("read_chinese_drawing_result", result_id=result_id, result_hash=result_hash,
                    document_id=document_id, expected_revision=expected_revision,
                    expected_selection_epoch=expected_selection_epoch)

    @server.strict_tool
    def prepare_chinese_drawing_rectangle_profile(
        result_id: ChineseEditId, result_hash: ChineseEditHash,
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=4, max_length=4)],
        spec: ChineseDrawingRectangleSpec, setup: dict[str, Any], intent: Literal["profile", "through_cut"],
        document_id: StrictStr, expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt,
    ) -> dict[str, Any]:
        """只核定本次定稿明确的 S17 四线矩形、排除件及加工参数，不生成刀路。"""
        return call("prepare_chinese_drawing_rectangle_profile", result_id=result_id, result_hash=result_hash,
                    edges=[edge.model_dump() for edge in edges], spec=spec.model_dump(), setup=setup, intent=intent,
                    document_id=document_id, expected_revision=expected_revision,
                    expected_selection_epoch=expected_selection_epoch)

    @server.strict_tool
    def preview_chinese_drawing_rectangle_profile(
        result_id: ChineseEditId, result_hash: ChineseEditHash,
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=4, max_length=4)],
        spec: ChineseDrawingRectangleSpec, setup: dict[str, Any], intent: Literal["profile", "through_cut"],
        review_hash: ChineseEditHash, document_id: StrictStr, expected_revision: NonNegativeInt,
        expected_selection_epoch: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50, model_hash: ChineseEditHash | None = None,
    ) -> dict[str, Any]:
        """提交同一定稿审阅摘要后，只读试算原 S17 矩形，分页不保存或连设备。"""
        return call("preview_chinese_drawing_rectangle_profile", result_id=result_id, result_hash=result_hash,
                    edges=[edge.model_dump() for edge in edges], spec=spec.model_dump(), setup=setup, intent=intent,
                    review_hash=review_hash, document_id=document_id, expected_revision=expected_revision,
                    expected_selection_epoch=expected_selection_epoch, offset=offset, limit=limit, model_hash=model_hash)

    @server.strict_tool
    def resolve_chinese_edit_task(task: ChineseEditText, document_id: StrictStr,
                                  expected_revision: NonNegativeInt) -> dict[str, Any]:
        """核对固定中文句式和本图精确候选，不自动选择、编辑或输出。"""
        return call("resolve_chinese_edit_task", task=task, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def preview_chinese_edit_task(task: ChineseEditText, resolution_hash: ChineseEditHash, document_id: StrictStr,
                                  expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt,
                                  choices: Annotated[list[ChineseTargetChoice], Field(max_length=MAX_CLAUSES)]) -> dict[str, Any]:
        """仅为歧义步骤传已展示的明确 ID；在同一选区代数试算整批，必须另行确认。"""
        return call("preview_chinese_edit_task", task=task, resolution_hash=resolution_hash, document_id=document_id,
                    expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch,
                    choices=[row.model_dump() for row in choices])

    @server.strict_tool
    def confirm_chinese_edit_task(task_preview_id: ChineseEditId, task_hash: ChineseEditHash, document_id: StrictStr,
                                  expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt,
                                  confirmed: StrictBool) -> dict[str, Any]:
        """操作者明确同意后，提交同一个仅限图纸编辑的任务一次并检查真实结果。"""
        return call("confirm_chinese_edit_task", task_preview_id=task_preview_id, task_hash=task_hash,
                    document_id=document_id, expected_revision=expected_revision,
                    expected_selection_epoch=expected_selection_epoch, confirmed=confirmed)

    @server.strict_tool
    def read_chinese_edit_result(result_id: ChineseEditId, result_hash: ChineseEditHash, document_id: StrictStr,
                                 expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt) -> dict[str, Any]:
        """用定稿版本核对已有实际结果；不重放编辑、推定设备动作或导出。"""
        return call("read_chinese_edit_result", result_id=result_id, result_hash=result_hash, document_id=document_id,
                    expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch)

    @server.strict_tool
    def prepare_chinese_edit_engraving_pair(
        result_id: ChineseEditId, result_hash: ChineseEditHash, spec: dict[str, Any], document_id: StrictStr,
        expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt,
    ) -> dict[str, Any]:
        """从实际确认过的当前中文编辑结果核对明确沿线及斜凸原 LINE 无岛配方；不改图、不计算或写出。"""
        return call("prepare_chinese_edit_engraving_pair", result_id=result_id, result_hash=result_hash, spec=spec,
                    document_id=document_id, expected_revision=expected_revision,
                    expected_selection_epoch=expected_selection_epoch)

    @server.strict_tool
    def preview_chinese_edit_engraving_pair(
        result_id: ChineseEditId, result_hash: ChineseEditHash, spec: dict[str, Any], handoff_hash: ChineseEditHash,
        document_id: StrictStr, expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt,
        operation_index: Annotated[StrictInt, Field(ge=0, le=1)] = 0, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=MAX_INTENT_PAGE)] = 50, review_hash: ChineseEditHash | None = None,
    ) -> dict[str, Any]:
        """仅凭同一定稿身份、原声明和专用交接摘要另行试算两道，整组有效才分页，不保存或输出。"""
        return call("preview_chinese_edit_engraving_pair", result_id=result_id, result_hash=result_hash, spec=spec,
                    handoff_hash=handoff_hash, document_id=document_id, expected_revision=expected_revision,
                    expected_selection_epoch=expected_selection_epoch, operation_index=operation_index,
                    offset=offset, limit=limit, review_hash=review_hash)

    @server.strict_tool
    def confirm_chinese_edit_engraving_pair_plan(
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        result_id: ChineseEditId, result_hash: ChineseEditHash, spec: dict[str, Any], handoff_hash: ChineseEditHash,
        review_hash: ChineseEditHash, document_id: StrictStr, expected_revision: NonNegativeInt,
        expected_selection_epoch: NonNegativeInt, confirmed: StrictBool,
        expected_plan_id: ProjectRecipeDraftId | None = None, expected_record_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """另行明确确认当前 S30 双道复核，只将原配方存为 v19 工程内存声明，不写出或启用加工。"""
        return call("confirm_chinese_edit_engraving_pair_plan", name=name, result_id=result_id, result_hash=result_hash,
                    spec=spec, handoff_hash=handoff_hash, review_hash=review_hash, document_id=document_id,
                    expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch, confirmed=confirmed,
                    expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash)

    @server.strict_tool
    def preview_chinese_edit_dxf(result_id: ChineseEditId, result_hash: ChineseEditHash, filename: ChineseDxfFilename,
                                 entity_ids: Annotated[list[DraftingId], Field(min_length=1, max_length=MAX_CHINESE_DXF_IDS)],
                                 format: Literal["dxf-r12"], document_id: StrictStr,
                                 expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt) -> dict[str, Any]:
        """只读核定当前中文任务结果中的明确 ID 子集和新的工作区根文件名。"""
        return call("preview_chinese_edit_dxf", result_id=result_id, result_hash=result_hash, filename=filename,
                    entity_ids=entity_ids, format=format, document_id=document_id, expected_revision=expected_revision,
                    expected_selection_epoch=expected_selection_epoch)

    @server.strict_tool
    def confirm_chinese_edit_dxf(result_id: ChineseEditId, result_hash: ChineseEditHash, filename: ChineseDxfFilename,
                                 export_preview_id: ChineseEditId, export_hash: ChineseEditHash, document_id: StrictStr,
                                 expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt,
                                 confirmed: StrictBool) -> dict[str, Any]:
        """操作者另行明确授权后，将本次核定的真实 R12 文件新建到当前工作区，不覆盖。"""
        return call("confirm_chinese_edit_dxf", result_id=result_id, result_hash=result_hash, filename=filename,
                    export_preview_id=export_preview_id, export_hash=export_hash, document_id=document_id,
                    expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch,
                    confirmed=confirmed)

    @server.strict_tool
    def read_chinese_edit_dxf(result_id: ChineseEditId, result_hash: ChineseEditHash, filename: ChineseDxfFilename,
                              export_id: ChineseEditId, file_sha256: ChineseEditHash, document_id: StrictStr,
                              expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt) -> dict[str, Any]:
        """以原结果和真实文件身份/哈希只读复核 R12 模型空间，不触发新导出或设备。"""
        return call("read_chinese_edit_dxf", result_id=result_id, result_hash=result_hash, filename=filename,
                    export_id=export_id, file_sha256=file_sha256, document_id=document_id,
                    expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch)

    @server.strict_tool
    def preview_chinese_drawing_dxf(result_id: ChineseEditId, result_hash: ChineseEditHash, filename: ChineseDxfFilename,
                                    entity_ids: Annotated[list[DraftingId], Field(min_length=1, max_length=MAX_CHINESE_DXF_IDS)],
                                    format: Literal["dxf-r12"], document_id: StrictStr,
                                    expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt) -> dict[str, Any]:
        """核对本次中文绘制定稿的全部原生直线、圆及新工作区根文件名；不写磁盘。"""
        return call("preview_chinese_drawing_dxf", result_id=result_id, result_hash=result_hash, filename=filename,
                    entity_ids=entity_ids, format=format, document_id=document_id, expected_revision=expected_revision,
                    expected_selection_epoch=expected_selection_epoch)

    @server.strict_tool
    def confirm_chinese_drawing_dxf(result_id: ChineseEditId, result_hash: ChineseEditHash, filename: ChineseDxfFilename,
                                    export_preview_id: ChineseEditId, export_hash: ChineseEditHash, document_id: StrictStr,
                                    expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt,
                                    confirmed: StrictBool) -> dict[str, Any]:
        """另行明确授权后新建已核定的 R12 文件，不覆盖并独立读回，不触发设备。"""
        return call("confirm_chinese_drawing_dxf", result_id=result_id, result_hash=result_hash, filename=filename,
                    export_preview_id=export_preview_id, export_hash=export_hash, document_id=document_id,
                    expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch,
                    confirmed=confirmed)

    @server.strict_tool
    def read_chinese_drawing_dxf(result_id: ChineseEditId, result_hash: ChineseEditHash, filename: ChineseDxfFilename,
                                 export_id: ChineseEditId, file_sha256: ChineseEditHash, document_id: StrictStr,
                                 expected_revision: NonNegativeInt, expected_selection_epoch: NonNegativeInt) -> dict[str, Any]:
        """只读核对同一次绘制、文件身份和哈希，不重新输出。"""
        return call("read_chinese_drawing_dxf", result_id=result_id, result_hash=result_hash, filename=filename,
                    export_id=export_id, file_sha256=file_sha256, document_id=document_id,
                    expected_revision=expected_revision, expected_selection_epoch=expected_selection_epoch)

    @server.strict_tool
    def list_entities(document_id: str, expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
                      limit: Annotated[StrictInt, Field(ge=1, le=ENTITY_PAGE_LIMIT)] = 50,
                      layer: str | None = None) -> dict[str, Any]:
        """枚举当前版本的对象 ID、类型、图层。不选择对象；按 next_offset 续页，可按图层过滤。"""
        return call("list_entities", document_id=document_id, expected_revision=expected_revision,
                    offset=offset, limit=limit, layer=layer)

    @server.tool(structured_output=True)
    def get_entity(document_id: str, entity_id: str, review_precision: StrictBool = False,
                   expected_revision: NonNegativeInt | None = None) -> dict[str, Any]:
        """读取单个对象。显式 review_precision=true 与当前版本返回有界二维表示报告，不改变原件。"""
        options = {}
        if review_precision or expected_revision is not None:
            options = {"review_precision": review_precision, "expected_revision": expected_revision}
        return call("get_entity", document_id=document_id, entity_id=entity_id, **options)

    @server.strict_tool
    def edit_entity_geometry(entity_id: DraftingId, geometry: SameTypeGeometryInput, document_id: str,
                             expected_revision: NonNegativeInt, preview: StrictBool = True) -> dict[str, Any]:
        """按毫米原位改同类型的二维几何，保持对象 ID、样式和所属组。圆弧用度，逆时针。
        geometry 只接受 type 和该类型的完整几何字段；默认只预览，明确传 preview=false 才提交。
        """
        return call("edit_entity_geometry", entity_id=entity_id, geometry=geometry.model_dump(),
                    document_id=document_id, expected_revision=expected_revision, preview=preview)

    @server.strict_tool
    def list_drawing_groups(document_id: str, expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
                            limit: GroupPageLimit = 50) -> dict[str, Any]:
        """只读分页查看当前工程各组的稳定 ID、名称、父组和直接成员数。"""
        return call("list_drawing_groups", document_id=document_id, expected_revision=expected_revision,
                    offset=offset, limit=limit)

    @server.strict_tool
    def get_drawing_group(group_id: DraftingId, document_id: str, expected_revision: NonNegativeInt,
                          offset: NonNegativeInt = 0, limit: GroupPageLimit = 50) -> dict[str, Any]:
        """只读按稳定组 ID 分页查询直接成员；子组用 list_drawing_groups 查 parent_id。"""
        return call("get_drawing_group", group_id=group_id, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit)

    @server.strict_tool
    def create_drawing_group(name: GroupName, entity_ids: Annotated[list[DraftingId],
                             Field(min_length=1, max_length=GROUP_MEMBER_LIMIT)],
                             document_id: str, expected_revision: NonNegativeInt,
                             parent_id: DraftingId | None = None) -> dict[str, Any]:
        """创建具名分组，可指定已存在的父组。只接受未归组、可编辑的显式对象 ID，不改几何。"""
        return call("create_drawing_group", name=name, entity_ids=entity_ids, parent_id=parent_id,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def rename_drawing_group(group_id: DraftingId, name: GroupName, document_id: str,
                             expected_revision: NonNegativeInt) -> dict[str, Any]:
        """按稳定组 ID 改名，不改变成员、几何或父子关系。"""
        return call("rename_drawing_group", group_id=group_id, name=name, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def select_drawing_group(group_id: DraftingId, document_id: str,
                             expected_revision: NonNegativeInt) -> dict[str, Any]:
        """显式把组和所有子组内的可见对象选入桌面选区；不改图纸或历史。"""
        return call("select_drawing_group", group_id=group_id, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def ungroup_drawing_group(group_id: DraftingId, document_id: str,
                              expected_revision: NonNegativeInt) -> dict[str, Any]:
        """解散指定分组。保留全部实体、释放其直接成员、把子组接到原父组。可撤销。"""
        return call("ungroup_drawing_group", group_id=group_id, document_id=document_id,
                    expected_revision=expected_revision)

    @server.tool(structured_output=True)
    def measure_bounds(document_id: str, entity_ids: list[str] | None = None) -> dict[str, Any]:
        """测量指定对象的精确毫米外框。省略 entity_ids 时测量全图。"""
        return call("measure_bounds", document_id=document_id, entity_ids=entity_ids)

    @server.tool(structured_output=True)
    def create_line(start_mm: list[float], end_mm: list[float],
                    document_id: str, expected_revision: int, layer: str = "0") -> dict[str, Any]:
        """用两个二维工件坐标创建一条直线。"""
        return call("create_line", start_mm=start_mm, end_mm=end_mm,
                    document_id=document_id, expected_revision=expected_revision, layer=layer)

    @server.strict_tool
    def construct_line(spec: dict[str, Any], document_id: str, expected_revision: StrictInt,
                       layer: str = "0", preview: StrictBool = False) -> dict[str, Any]:
        """约束绘线。mode 为 angle、bisector、parallel_distance、parallel_point、common_tangent、
        arc_perpendicular 或 parallel_arc。参照包含 entity_id，可附 segment_index 和 pick_mm。
        preview 列出候选，提交多解时在 spec 中提供零基 solution。角度用度，尺寸用毫米。
        """
        return call("construct_line", spec=spec, document_id=document_id, expected_revision=expected_revision,
                    layer=layer, preview=preview)

    @server.strict_tool
    def construct_arc(spec: dict[str, Any], document_id: str, expected_revision: StrictInt,
                      layer: str = "0", preview: StrictBool = False) -> dict[str, Any]:
        """约束画弧。mode 为 two_point、center_angles、center_length、tangent_one、
        tangent_two、tangent_three 或 two_lines。用 preview 返回候选，用零基 solution 提交。
        """
        return call("construct_arc", spec=spec, document_id=document_id, expected_revision=expected_revision,
                    layer=layer, preview=preview)

    @server.tool(structured_output=True)
    def create_circle(center_mm: list[float], radius_mm: float,
                      document_id: str, expected_revision: int, layer: str = "0") -> dict[str, Any]:
        """按毫米圆心和半径创建圆。用户给出直径时先除以二。"""
        return call("create_circle", center_mm=center_mm, radius_mm=radius_mm,
                    document_id=document_id, expected_revision=expected_revision, layer=layer)

    @server.strict_tool
    def create_rounded_rectangle(lower_left_mm: TracePixelPoint, width_mm: StrictFloat, height_mm: StrictFloat,
                                 radius_mm: StrictFloat, document_id: str, expected_revision: NonNegativeInt,
                                 layer: str = "0", preview: StrictBool = False) -> dict[str, Any]:
        """创建统一半径的精确二维圆角矩形；宽高和半径以毫米计，preview 不写工程。"""
        return call("create_rounded_rectangle", lower_left_mm=lower_left_mm, width_mm=width_mm,
                    height_mm=height_mm, radius_mm=radius_mm, document_id=document_id,
                    expected_revision=expected_revision, layer=layer, preview=preview)

    @server.strict_tool
    def create_capsule_outline(
        lower_left_mm: TracePixelPoint, width_mm: PositiveFiniteFloat, height_mm: PositiveFiniteFloat,
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        layer: StrictStr = "0", preview: StrictBool = False,
    ) -> dict[str, Any]:
        """创建轴向长圆，宽高为毫米，短边决定两端真半圆；preview 不写工程。"""
        return call("create_capsule_outline", lower_left_mm=lower_left_mm, width_mm=width_mm,
                    height_mm=height_mm, document_id=document_id, expected_revision=expected_revision,
                    layer=layer, preview=preview)

    @server.strict_tool
    def create_capsule_mounting_plate(
        lower_left_mm: TracePixelPoint, width_mm: PositiveFiniteFloat, height_mm: PositiveFiniteFloat,
        hole_diameter_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        outline_layer: StrictStr = "0", hole_layer: StrictStr = "0", preview: StrictBool = False,
    ) -> dict[str, Any]:
        """绘制轴向长圆和两个同轴安装孔，逐项检查设计净壁厚；预览不写工程。"""
        return call("create_capsule_mounting_plate", lower_left_mm=lower_left_mm, width_mm=width_mm,
                    height_mm=height_mm, hole_diameter_mm=hole_diameter_mm, minimum_wall_mm=minimum_wall_mm,
                    document_id=document_id, expected_revision=expected_revision,
                    outline_layer=outline_layer, hole_layer=hole_layer, preview=preview)

    @server.strict_tool
    def check_capsule_mounting_clearance(
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        minimum_wall_mm: PositiveFiniteFloat,
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """只读复核当前长圆内的两个圆孔，分别检查外壁及孔间净距。"""
        return call("check_capsule_mounting_clearance", outline_entity_id=outline_entity_id,
                    hole_entity_ids=hole_entity_ids, minimum_wall_mm=minimum_wall_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def verify_capsule_plate_offline_audit(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        audit_path: Annotated[StrictStr, Field(min_length=1, max_length=REFERENCE_MAX_PATH_CHARS)],
        expected_audit_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        expected_work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        expected_tool_diameter_mm: Annotated[StrictFloat, Field(gt=EPSILON, le=MAX_GEOMETRY_MM, allow_inf_nan=False)],
        expected_final_depth_mm: Annotated[StrictFloat, Field(gt=EPSILON, le=MAX_GEOMETRY_MM, allow_inf_nan=False)],
        expected_max_stepdown_mm: Annotated[StrictFloat, Field(gt=EPSILON, le=MAX_GEOMETRY_MM, allow_inf_nan=False)],
    ) -> dict[str, Any]:
        """只读核对水平双孔长圆当前图纸与已存 v1 离线内外补偿；不生成路径、不执行。"""
        return call("verify_capsule_plate_offline_audit", document_id=document_id, expected_revision=expected_revision,
                    outline_entity_id=outline_entity_id, hole_entity_ids=hole_entity_ids, audit_path=audit_path,
                    expected_audit_sha256=expected_audit_sha256, expected_work_origin_mm=expected_work_origin_mm,
                    expected_tool_diameter_mm=expected_tool_diameter_mm, expected_final_depth_mm=expected_final_depth_mm,
                    expected_max_stepdown_mm=expected_max_stepdown_mm)

    @server.strict_tool
    def preview_rounded_board_holes_then_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        minimum_wall_mm: PositiveFiniteFloat, work_origin_mm: TracePixelPoint,
        stock_bounds_mm: Annotated[Position, Field(min_length=4, max_length=4)],
        safety_z_mm: PositiveFiniteFloat, profile: CapsuleCamStageInput,
    ) -> dict[str, Any]:
        """核对一块四真圆角板和两个圆孔的净壁，再只读预览先孔后外框的分层刀心。"""
        return call("preview_rounded_board_holes_then_profile", document_id=document_id,
                    expected_revision=expected_revision, outline_entity_id=outline_entity_id,
                    hole_entity_ids=hole_entity_ids, minimum_wall_mm=minimum_wall_mm, work_origin_mm=work_origin_mm,
                    stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm, profile=profile.model_dump())

    @server.strict_tool
    def preview_rounded_board_engrave_then_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        engraving_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        stock_bounds_mm: Annotated[list[DepthCoordinate], Field(min_length=4, max_length=4)],
        safety_z_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        minimum_mark_clearance_mm: PositiveFiniteFloat, engraving: CapsuleCamStageInput, profile: CapsuleCamStageInput,
    ) -> dict[str, Any]:
        """核对真圆角板直刻线到外壁和两孔的净距，并分开预览浅刻、两孔和外形；不保存或执行。"""
        return call("preview_rounded_board_engrave_then_profile", document_id=document_id,
                    expected_revision=expected_revision, outline_entity_id=outline_entity_id,
                    hole_entity_ids=hole_entity_ids, engraving_entity_id=engraving_entity_id,
                    work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
                    minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
                    engraving=engraving.model_dump(), profile=profile.model_dump())

    @server.strict_tool
    def preview_capsule_plate_engrave_then_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        engraving_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        stock_bounds_mm: Annotated[list[DepthCoordinate], Field(min_length=4, max_length=4)],
        safety_z_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        minimum_mark_clearance_mm: PositiveFiniteFloat, engraving: CapsuleCamStageInput, profile: CapsuleCamStageInput,
    ) -> dict[str, Any]:
        """核对水平长圆木牌一条直刻线的净距；只读返回刻线、孔和外形的两组独立离线预览。"""
        return call("preview_capsule_plate_engrave_then_profile", document_id=document_id,
                    expected_revision=expected_revision, outline_entity_id=outline_entity_id,
                    hole_entity_ids=hole_entity_ids, engraving_entity_id=engraving_entity_id,
                    work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
                    minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
                    engraving=engraving.model_dump(), profile=profile.model_dump())

    @server.strict_tool
    def preview_capsule_plate_multiline_then_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        engraving_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                        Field(min_length=2, max_length=4)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        stock_bounds_mm: Annotated[list[DepthCoordinate], Field(min_length=4, max_length=4)],
        safety_z_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        minimum_mark_clearance_mm: PositiveFiniteFloat, minimum_between_marks_mm: PositiveFiniteFloat,
        engraving: CapsuleCamStageInput, profile: CapsuleCamStageInput,
    ) -> dict[str, Any]:
        """核对 2 至 4 条独立直刻线彼此以及到孔、外壁的净距；只读返回两组离线预览。"""
        return call("preview_capsule_plate_multiline_then_profile", document_id=document_id,
                    expected_revision=expected_revision, outline_entity_id=outline_entity_id,
                    hole_entity_ids=hole_entity_ids, engraving_entity_ids=engraving_entity_ids,
                    work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
                    minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
                    minimum_between_marks_mm=minimum_between_marks_mm,
                    engraving=engraving.model_dump(), profile=profile.model_dump())

    @server.strict_tool
    def preview_capsule_plate_polyline_then_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        engraving_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        stock_bounds_mm: Annotated[list[DepthCoordinate], Field(min_length=4, max_length=4)],
        safety_z_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        minimum_mark_clearance_mm: PositiveFiniteFloat, engraving: CapsuleCamStageInput, profile: CapsuleCamStageInput,
    ) -> dict[str, Any]:
        """只读复核水平长圆木牌一条开放直段折线的净距，保留转角并预览后续孔和外形。"""
        return call("preview_capsule_plate_polyline_then_profile", document_id=document_id,
                    expected_revision=expected_revision, outline_entity_id=outline_entity_id,
                    hole_entity_ids=hole_entity_ids, engraving_entity_id=engraving_entity_id,
                    work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
                    minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
                    engraving=engraving.model_dump(), profile=profile.model_dump())

    @server.strict_tool
    def preview_capsule_plate_semicircle_then_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        engraving_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        stock_bounds_mm: Annotated[list[DepthCoordinate], Field(min_length=4, max_length=4)],
        safety_z_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        minimum_mark_clearance_mm: PositiveFiniteFloat, engraving: CapsuleCamStageInput, profile: CapsuleCamStageInput,
    ) -> dict[str, Any]:
        """只读复核水平长圆木牌一条横弦真半圆的净距，保留弧心和扫角并预览后续孔和外形。"""
        return call("preview_capsule_plate_semicircle_then_profile", document_id=document_id,
                    expected_revision=expected_revision, outline_entity_id=outline_entity_id,
                    hole_entity_ids=hole_entity_ids, engraving_entity_id=engraving_entity_id,
                    work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
                    minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
                    engraving=engraving.model_dump(), profile=profile.model_dump())

    @server.strict_tool
    def preview_capsule_plate_line_arc_then_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        line_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        arc_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        stock_bounds_mm: Annotated[list[DepthCoordinate], Field(min_length=4, max_length=4)],
        safety_z_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        minimum_mark_clearance_mm: PositiveFiniteFloat, minimum_between_marks_mm: PositiveFiniteFloat,
        engraving: CapsuleCamStageInput, profile: CapsuleCamStageInput,
    ) -> dict[str, Any]:
        """只读核对横直线与真半圆刻纹的各项净距；依次预览两条独立刻纹、孔与外形。"""
        return call("preview_capsule_plate_line_arc_then_profile", document_id=document_id,
                    expected_revision=expected_revision, outline_entity_id=outline_entity_id,
                    hole_entity_ids=hole_entity_ids, line_entity_id=line_entity_id, arc_entity_id=arc_entity_id,
                    work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
                    minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
                    minimum_between_marks_mm=minimum_between_marks_mm,
                    engraving=engraving.model_dump(), profile=profile.model_dump())

    @server.strict_tool
    def preview_capsule_plate_by_role_layers(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        role_layers: CapsuleRoleLayersInput,
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        stock_bounds_mm: Annotated[list[DepthCoordinate], Field(min_length=4, max_length=4)],
        safety_z_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        minimum_mark_clearance_mm: PositiveFiniteFloat, minimum_between_marks_mm: PositiveFiniteFloat,
        engraving: CapsuleCamStageInput, profile: CapsuleCamStageInput,
    ) -> dict[str, Any]:
        """按当前图纸四个指定图层只读识别外框、双孔和两条刻纹，使用同一离线预览。"""
        return call("preview_capsule_plate_by_role_layers", document_id=document_id,
                    expected_revision=expected_revision, role_layers=role_layers.model_dump(),
                    work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
                    minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
                    minimum_between_marks_mm=minimum_between_marks_mm,
                    engraving=engraving.model_dump(), profile=profile.model_dump())

    @server.strict_tool
    def preview_capsule_plate_batch_by_role_layers(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        jobs: Annotated[list[CapsuleLayerBatchJobInput], Field(min_length=CAPSULE_BATCH_COUNT,
                                                              max_length=CAPSULE_BATCH_COUNT)],
    ) -> dict[str, Any]:
        """用同一图纸中的八个不同图层只读预览两块独立木牌，两件都通过才返回，不生成跨件空移。"""
        return call("preview_capsule_plate_batch_by_role_layers", document_id=document_id,
                    expected_revision=expected_revision, jobs=[job.model_dump() for job in jobs])

    @server.strict_tool
    def save_paired_plaque_setup(
        output_path: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PAIRED_SETUP_NAME)],
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        jobs: Annotated[list[CapsuleLayerBatchJobInput], Field(min_length=CAPSULE_BATCH_COUNT,
                                                              max_length=CAPSULE_BATCH_COUNT)],
    ) -> dict[str, Any]:
        """显式另存两件的离线配方，不覆盖，不写图纸或工序，返回文件 SHA-256。"""
        return call("save_paired_plaque_setup", output_path=output_path, document_id=document_id,
                    expected_revision=expected_revision, jobs=[job.model_dump() for job in jobs])

    @server.strict_tool
    def inspect_saved_paired_plaque_setup(
        path: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PAIRED_SETUP_NAME)],
        expected_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """按可信摘要只读配方，核对同一 CAD 的两件原始几何，再复算各自的离线预览。"""
        return call("inspect_saved_paired_plaque_setup", path=path, expected_sha256=expected_sha256,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def save_paired_plaque_check(
        path: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PAIRED_SETUP_NAME)],
        expected_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        output_path: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PAIRED_SETUP_NAME)],
    ) -> dict[str, Any]:
        """复核双木牌配方并另存全部层深、数量与工件 XY 范围的离线清单，不覆盖、不含设备指令。"""
        return call("save_paired_plaque_check", path=path, expected_sha256=expected_sha256,
                    document_id=document_id, expected_revision=expected_revision, output_path=output_path)

    @server.strict_tool
    def verify_saved_paired_plaque_check(
        path: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PAIRED_SETUP_NAME)],
        expected_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        recipe_path: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PAIRED_SETUP_NAME)],
        expected_recipe_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """按两份可信摘要及当前 CAD 复核双木牌每层离线清单。只读，不评估实机。"""
        return call("verify_saved_paired_plaque_check", path=path, expected_sha256=expected_sha256,
                    recipe_path=recipe_path, expected_recipe_sha256=expected_recipe_sha256,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def render_paired_plaque_setup_review(
        path: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PAIRED_SETUP_NAME)],
        expected_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")],
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        selections: Annotated[list[PairedPlaqueReviewSelection], Field(min_length=CAPSULE_BATCH_COUNT,
                                                                      max_length=CAPSULE_BATCH_COUNT)],
    ) -> dict[str, Any]:
        """校验双木牌配方与原 CAD，再按各工件名和深度索引返回一张同尺度四格 SVG。不写文件。"""
        return call("render_paired_plaque_setup_review", path=path, expected_sha256=expected_sha256,
                    document_id=document_id, expected_revision=expected_revision,
                    selections=[selection.model_dump() for selection in selections])

    @server.strict_tool
    def render_capsule_plate_layer_review(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        role_layers: CapsuleRoleLayersInput,
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        stock_bounds_mm: Annotated[list[DepthCoordinate], Field(min_length=4, max_length=4)],
        safety_z_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        minimum_mark_clearance_mm: PositiveFiniteFloat, minimum_between_marks_mm: PositiveFiniteFloat,
        engraving: CapsuleCamStageInput, profile: CapsuleCamStageInput,
        engraving_level_index: NonNegativeInt, profile_level_index: NonNegativeInt,
    ) -> dict[str, Any]:
        """按图层选取木牌，返回同尺度双阶段的静态离线 SVG 审图；两个深度索引均从 0 起。不写文件。"""
        return call("render_capsule_plate_layer_review", document_id=document_id, expected_revision=expected_revision,
                    role_layers=role_layers.model_dump(), work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm,
                    safety_z_mm=safety_z_mm, minimum_wall_mm=minimum_wall_mm,
                    minimum_mark_clearance_mm=minimum_mark_clearance_mm,
                    minimum_between_marks_mm=minimum_between_marks_mm,
                    engraving=engraving.model_dump(), profile=profile.model_dump(),
                    engraving_level_index=engraving_level_index, profile_level_index=profile_level_index)

    @server.strict_tool
    def verify_capsule_plate_layer_handoff(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        role_layers: CapsuleRoleLayersInput,
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        stock_bounds_mm: Annotated[list[DepthCoordinate], Field(min_length=4, max_length=4)],
        safety_z_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        minimum_mark_clearance_mm: PositiveFiniteFloat, minimum_between_marks_mm: PositiveFiniteFloat,
        engraving: CapsuleCamStageInput, profile: CapsuleCamStageInput,
        engraving_report: CapsuleAuditFileInput, profile_report: CapsuleAuditFileInput,
    ) -> dict[str, Any]:
        """只读核验两份 v1 归档与当前四角色图层、两个加工阶段的全部层深及顺序。"""
        return call("verify_capsule_plate_layer_handoff", document_id=document_id,
                    expected_revision=expected_revision, role_layers=role_layers.model_dump(),
                    work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
                    minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
                    minimum_between_marks_mm=minimum_between_marks_mm, engraving=engraving.model_dump(),
                    profile=profile.model_dump(), engraving_report=engraving_report.model_dump(),
                    profile_report=profile_report.model_dump())

    @server.strict_tool
    def verify_capsule_semicircle_handoff(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        engraving_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        stock_bounds_mm: Annotated[list[DepthCoordinate], Field(min_length=4, max_length=4)],
        safety_z_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        minimum_mark_clearance_mm: PositiveFiniteFloat, engraving: CapsuleCamStageInput, profile: CapsuleCamStageInput,
        engraving_report: CapsuleAuditFileInput, profile_report: CapsuleAuditFileInput,
    ) -> dict[str, Any]:
        """只读核对两份 v1 刻纹和轮廓审核是否与当前工程的两阶段预览完全对应。"""
        return call("verify_capsule_semicircle_handoff", document_id=document_id,
                    expected_revision=expected_revision, outline_entity_id=outline_entity_id,
                    hole_entity_ids=hole_entity_ids, engraving_entity_id=engraving_entity_id,
                    work_origin_mm=work_origin_mm, stock_bounds_mm=stock_bounds_mm, safety_z_mm=safety_z_mm,
                    minimum_wall_mm=minimum_wall_mm, minimum_mark_clearance_mm=minimum_mark_clearance_mm,
                    engraving=engraving.model_dump(), profile=profile.model_dump(),
                    engraving_report=engraving_report.model_dump(), profile_report=profile_report.model_dump())

    @server.strict_tool
    def resize_capsule_mounting_outline(
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        width_mm: PositiveFiniteFloat, height_mm: PositiveFiniteFloat, minimum_wall_mm: PositiveFiniteFloat,
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        preview: StrictBool = True,
    ) -> dict[str, Any]:
        """保留左下定位及两孔，预览水平长圆外形的新宽高；壁厚不足时不落图。"""
        return call("resize_capsule_mounting_outline", outline_entity_id=outline_entity_id,
                    hole_entity_ids=hole_entity_ids, width_mm=width_mm, height_mm=height_mm,
                    minimum_wall_mm=minimum_wall_mm, document_id=document_id,
                    expected_revision=expected_revision, preview=preview)

    @server.strict_tool
    def move_capsule_mounting_holes(
        outline_entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        hole_entity_ids: Annotated[list[Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)]],
                                   Field(min_length=2, max_length=2)],
        target_centers_mm: Annotated[list[TracePixelPoint], Field(min_length=2, max_length=2)],
        minimum_wall_mm: PositiveFiniteFloat, document_id: Annotated[StrictStr, Field(min_length=1)],
        expected_revision: NonNegativeInt, preview: StrictBool = True,
    ) -> dict[str, Any]:
        """预览两个圆孔的绝对目标坐标；净壁厚足够且明确关闭预览才整笔移动。"""
        return call("move_capsule_mounting_holes", outline_entity_id=outline_entity_id,
                    hole_entity_ids=hole_entity_ids, target_centers_mm=target_centers_mm,
                    minimum_wall_mm=minimum_wall_mm, document_id=document_id,
                    expected_revision=expected_revision, preview=preview)

    @server.tool(structured_output=True)
    def create_polyline(vertices_mm: list[list[float]], document_id: str,
                        expected_revision: int, closed: bool = False, layer: str = "0",
                        preview: StrictBool = False) -> dict[str, Any]:
        """创建二维多段线。顶点为 [X, Y] 或 [X, Y, bulge]。preview 返回几何并保留工程状态。"""
        return call("create_polyline", vertices_mm=vertices_mm, closed=closed,
                    document_id=document_id, expected_revision=expected_revision, layer=layer, preview=preview)

    @server.strict_tool
    def create_polyline_from_segments(start_mm: Position, segments: list[dict[str, Any]],
                                      document_id: str, expected_revision: StrictInt, layer: str = "0",
                                      closed: StrictBool = False, preview: StrictBool = False,
                                      smooth: StrictBool = False, auto_connect: StrictBool = False) -> dict[str, Any]:
        """用连续段绘制一条多义线。段模式为 line、three_point、center_sweep、chord_sweep、chord_radius、spline。
        各段从当前末点接续，圆弧方向由带符号扫角或 direction 指定。
        smooth 启用且已有上一段时，chord_radius 可只提供 end_mm。
        """
        return call("create_polyline_from_segments", start_mm=start_mm, segments=segments, closed=closed,
                    document_id=document_id, expected_revision=expected_revision, layer=layer, preview=preview,
                    smooth=smooth, auto_connect=auto_connect)

    @server.strict_tool
    def create_spline(points_mm: list[Position], document_id: str, expected_revision: StrictInt,
                      layer: str = "0", closed: StrictBool = False, start_tangent_mm: Position | None = None,
                      end_tangent_mm: Position | None = None, preview: StrictBool = False) -> dict[str, Any]:
        """绘制通过所给坐标的样条。开放曲线可给两个端矢量，成品为 0.005 mm 弦差的多段线。"""
        return call("create_spline", points_mm=points_mm, closed=closed, start_tangent_mm=start_tangent_mm,
                    end_tangent_mm=end_tangent_mm, document_id=document_id, expected_revision=expected_revision,
                    layer=layer, preview=preview)

    @server.strict_tool
    def create_double_line(points_mm: list[Position], width_mm: StrictFloat, document_id: str,
                           expected_revision: StrictInt, layer: str = "0", preview: StrictBool = False,
                           group_name: GroupName | None = None) -> dict[str, Any]:
        """沿所给路径绘制两条边线，宽度以毫米计。指定组名时一次建立两条成员及其分组，保留旧的无组调用。"""
        return call("create_double_line", points_mm=points_mm, width_mm=width_mm, document_id=document_id,
                    expected_revision=expected_revision, layer=layer, preview=preview, group_name=group_name)

    @server.strict_tool
    def create_arc(start_mm: Position, through_mm: Position, end_mm: Position,
                   document_id: str, expected_revision: StrictInt, layer: str = "0") -> dict[str, Any]:
        """创建穿过起点、中间点及终点的解析圆弧。"""
        return call("create_arc", start_mm=start_mm, through_mm=through_mm, end_mm=end_mm,
                    document_id=document_id, expected_revision=expected_revision, layer=layer)

    @server.strict_tool
    def create_polygon(center_mm: Position, radius_mm: StrictFloat, sides: StrictInt,
                       document_id: str, expected_revision: StrictInt, angle_deg: StrictFloat = 0,
                       layer: str = "0") -> dict[str, Any]:
        """按外接圆半径和首个顶点角度创建闭合正多边形。"""
        return call("create_polygon", center_mm=center_mm, radius_mm=radius_mm, sides=sides, angle_deg=angle_deg,
                    document_id=document_id, expected_revision=expected_revision, layer=layer)

    @server.strict_tool
    def inspect_contours(entity_ids: list[str], document_id: str, tolerance_mm: StrictFloat = 0.01,
                         issue_offset: NonNegativeInt = 0, expected_revision: NonNegativeInt | None = None) -> dict[str, Any]:
        """诊断线弧及端点。翻页保持对象次序与容差，传首轮 revision 为 expected_revision 和对应分类的下一起点。"""
        return call("inspect_contours", entity_ids=entity_ids, document_id=document_id, tolerance_mm=tolerance_mm,
                    issue_offset=issue_offset, expected_revision=expected_revision)

    @server.strict_tool
    def preview_engraving_intent(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        document_id: str, expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=MAX_INTENT_PAGE)] = 50, draft_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """逐对象复核离线工艺意图及自身端点，不修改图纸，不生成刀路。续页需要相同草案摘要。"""
        return call("preview_engraving_intent", assignments=[row.model_dump(exclude_unset=True) for row in assignments],
                    document_id=document_id, expected_revision=expected_revision, offset=offset,
                    limit=limit, draft_hash=draft_hash)

    @server.strict_tool
    def inspect_engraving_region(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, pocket_id: DraftingId,
        island_ids: Annotated[list[DraftingId], Field(min_length=1, max_length=MAX_REGION_ISLANDS)],
        document_id: str, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """只读复核明确外框与圆岛、单直边岛，或矩形外框和两个原生矩形岛；不补线或生成刀路。"""
        return call("inspect_engraving_region", assignments=[row.model_dump(exclude_unset=True) for row in assignments],
                    draft_hash=draft_hash, pocket_id=pocket_id, island_ids=island_ids,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_engraving_orthogonal_channels(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, pocket_id: DraftingId, island_ids: Annotated[list[DraftingId], Field(min_length=1, max_length=2)],
        region_hash: StrictStr, document_id: str, expected_revision: NonNegativeInt,
        units: Literal["mm"], width_axis: Literal["x", "y"], frame_id: DraftingId,
        origin_drawing_xy_mm: DraftingXY, cutter_diameter_mm: PositiveFiniteFloat,
    ) -> dict[str, Any]:
        """只读辨别已核正交原边间局部窄带；明确刀径和工件原点，不证明可进入或出刀路。"""
        return call("inspect_engraving_orthogonal_channels",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments], draft_hash=draft_hash,
                    pocket_id=pocket_id, island_ids=island_ids, region_hash=region_hash, document_id=document_id,
                    expected_revision=expected_revision, units=units, width_axis=width_axis, frame_id=frame_id,
                    origin_drawing_xy_mm=origin_drawing_xy_mm, cutter_diameter_mm=cutter_diameter_mm)

    @server.strict_tool
    def inspect_engraving_linear_island_clearance(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, pocket_id: DraftingId, island_id: DraftingId,
        region_hash: StrictStr, document_id: str, expected_revision: NonNegativeInt,
        cutter_diameter_mm: PositiveFiniteFloat | None = None,
    ) -> dict[str, Any]:
        """只测量一对严格包含的原生直边环的最小有限边净距；可比较声明刀径，不核可达性或出刀路。"""
        return call("inspect_engraving_linear_island_clearance",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments], draft_hash=draft_hash,
                    pocket_id=pocket_id, island_id=island_id, region_hash=region_hash,
                    document_id=document_id, expected_revision=expected_revision, cutter_diameter_mm=cutter_diameter_mm)

    @server.strict_tool
    def inspect_engraving_round_island_clearance(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, pocket_id: DraftingId, island_id: DraftingId,
        region_hash: StrictStr, document_id: str, expected_revision: NonNegativeInt,
        cutter_diameter_mm: PositiveFiniteFloat | None = None,
    ) -> dict[str, Any]:
        """只测量一个已核实严格包含的原生圆岛与外框间的图纸距离；可比较刀径，不核可达性或出刀路。"""
        return call("inspect_engraving_round_island_clearance",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments], draft_hash=draft_hash,
                    pocket_id=pocket_id, island_id=island_id, region_hash=region_hash,
                    document_id=document_id, expected_revision=expected_revision, cutter_diameter_mm=cutter_diameter_mm)

    @server.strict_tool
    def inspect_engraving_region_recipe(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, pocket_id: DraftingId,
        island_ids: Annotated[list[DraftingId], Field(min_length=1, max_length=MAX_REGION_ISLANDS)],
        region_hash: StrictStr, recipe: dict[str, Any], document_id: str, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """复核支持的闭合 S18 区域和明确的离线扫描配置，列出缺项，不试算。"""
        return call("inspect_engraving_region_recipe",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments], draft_hash=draft_hash,
                    pocket_id=pocket_id, island_ids=island_ids, region_hash=region_hash, recipe=recipe,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def preview_engraving_region_toolpath(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, pocket_id: DraftingId,
        island_ids: Annotated[list[DraftingId], Field(min_length=1, max_length=MAX_REGION_ISLANDS)],
        region_hash: StrictStr, recipe: dict[str, Any], recipe_hash: StrictStr,
        document_id: str, expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=MAX_INTENT_PAGE)] = 50, model_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """对已核闭合区域用原 S18 生成离线扫描预览；不保存工序、文件或控制设备。"""
        return call("preview_engraving_region_toolpath",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments], draft_hash=draft_hash,
                    pocket_id=pocket_id, island_ids=island_ids, region_hash=region_hash, recipe=recipe,
                    recipe_hash=recipe_hash, document_id=document_id, expected_revision=expected_revision,
                    offset=offset, limit=limit, model_hash=model_hash)

    @server.strict_tool
    def inspect_engraving_region_preview_points(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, pocket_id: DraftingId,
        island_ids: Annotated[list[DraftingId], Field(min_length=1, max_length=2)],
        region_hash: StrictStr, recipe: dict[str, Any], recipe_hash: StrictStr, model_hash: StrictStr,
        points_work_xy_mm: Annotated[list[DraftingXY], Field(min_length=1, max_length=MAX_PROBE_POINTS)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """以当前矩形外框双岛或正交 L 外框一至两个矩形岛的单道模型摘要复核工件 XY 样点；逐层名义点，不保存或操作设备。"""
        return call("inspect_engraving_region_preview_points",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments], draft_hash=draft_hash,
                    pocket_id=pocket_id, island_ids=island_ids, region_hash=region_hash, recipe=recipe,
                    recipe_hash=recipe_hash, model_hash=model_hash, points_work_xy_mm=points_work_xy_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_engraving_region_preview_cells(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, pocket_id: DraftingId,
        island_ids: Annotated[list[DraftingId], Field(min_length=2, max_length=2)],
        region_hash: StrictStr, recipe: dict[str, Any], recipe_hash: StrictStr, model_hash: StrictStr,
        cells_work_xy_mm: Annotated[list[WorkCellBounds], Field(min_length=1, max_length=MAX_PROBE_CELLS)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """只证明当前正交 L 外框双矩形岛单道预览中的一条真实切线足迹包住整格；未知不等于未切。"""
        return call("inspect_engraving_region_preview_cells",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments], draft_hash=draft_hash,
                    pocket_id=pocket_id, island_ids=island_ids, region_hash=region_hash, recipe=recipe,
                    recipe_hash=recipe_hash, model_hash=model_hash, cells_work_xy_mm=cells_work_xy_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_engraving_region_preview_cell_union(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, pocket_id: DraftingId,
        island_ids: Annotated[list[DraftingId], Field(min_length=2, max_length=2)],
        region_hash: StrictStr, recipe: dict[str, Any], recipe_hash: StrictStr, model_hash: StrictStr,
        target_z_mm: StrictInt | FiniteFloat,
        cells_work_xy_mm: Annotated[list[WorkCellBounds], Field(min_length=1, max_length=MAX_UNION_CELLS)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """只读当前双矩形岛单道离线试算的整格联合证据；完整子格证明才返回名义覆盖。"""
        return call("inspect_engraving_region_preview_cell_union",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments], draft_hash=draft_hash,
                    pocket_id=pocket_id, island_ids=island_ids, region_hash=region_hash, recipe=recipe,
                    recipe_hash=recipe_hash, model_hash=model_hash, target_z_mm=target_z_mm,
                    cells_work_xy_mm=cells_work_xy_mm, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_engraving_recipe(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, recipe: dict[str, Any], document_id: str, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """审查一组明确沿线对象和离线配方，列齐空缺的几何参数；从不试算或写入。"""
        return call("inspect_engraving_recipe", assignments=[row.model_dump(exclude_unset=True) for row in assignments],
                    draft_hash=draft_hash, recipe=recipe, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def preview_engraving_recipe_toolpath(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, recipe: dict[str, Any], recipe_hash: StrictStr, document_id: str,
        expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=MAX_INTENT_PAGE)] = 50, model_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """用已核对的明确配方计算原始沿线的 S17 离线动作，不保存、不输出文件。"""
        return call("preview_engraving_recipe_toolpath",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments],
                    draft_hash=draft_hash, recipe=recipe, recipe_hash=recipe_hash, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, model_hash=model_hash)

    @server.strict_tool
    def prepare_engraving_recipe_pair(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        operations: Annotated[list[EngravingPairDraftInput], Field(min_length=2, max_length=2)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """准备两道离线配方交接：须明确角色、对象、顺序及配方。原线斜凸单圆岛仅供 Commands／MCP 临时试算，不保存或导出。"""
        return call("prepare_engraving_recipe_pair",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments],
                    operations=[row.model_dump(exclude_unset=True) for row in operations],
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def capture_engraving_recipe_pair_preset(
        handoff: EngravingPairHandoffInput, document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """从当前已核对交接提取可手工保管的两道配方预设文本；不保存文件、路径或工程。"""
        return call("capture_engraving_recipe_pair_preset", handoff=handoff.model_dump(exclude_unset=True),
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def rebind_engraving_recipe_pair_preset(
        preset_json: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PAIR_HANDOFF_BYTES)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """原对象 ID 和几何完全匹配当前图纸才重新核对预设，得到新交接，不试算或写出。"""
        return call("rebind_engraving_recipe_pair_preset", preset_json=preset_json,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_project_recipe_pair_draft(document_id: StrictStr, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """读取当前工程单个离线配方草稿与来源状态；不重绑、不算刀路。"""
        return call("inspect_project_recipe_pair_draft", document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def store_project_recipe_pair_draft(
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        handoff: EngravingPairHandoffInput, preset_hash: ProjectRecipeDigest,
        document_id: StrictStr, expected_revision: NonNegativeInt,
        expected_draft_id: ProjectRecipeDraftId | None = None, expected_record_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """明确存入已提取的离线草稿；替换须原 ID 与摘要。在内存可撤销，不写文件或工序。"""
        return call("store_project_recipe_pair_draft", name=name, handoff=handoff.model_dump(exclude_unset=True),
                    preset_hash=preset_hash, document_id=document_id, expected_revision=expected_revision,
                    expected_draft_id=expected_draft_id, expected_record_hash=expected_record_hash)

    @server.strict_tool
    def remove_project_recipe_pair_draft(
        draft_id: ProjectRecipeDraftId, record_hash: ProjectRecipeDigest,
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """只移除明确核对的当前离线草稿；不删除文件、实体或工序。"""
        return call("remove_project_recipe_pair_draft", draft_id=draft_id, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def rebind_project_recipe_pair_draft(
        draft_id: ProjectRecipeDraftId, record_hash: ProjectRecipeDigest,
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """明确重绑草稿原对象到当前工程，仅生成待人工复核的新交接，不算刀路。"""
        return call("rebind_project_recipe_pair_draft", draft_id=draft_id, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_project_recipe_pair_plan(document_id: StrictStr, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """读取本工程已核两道离线方案及来源状态，不计算路径、写文件或启用加工。"""
        return call("inspect_project_recipe_pair_plan", document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def confirm_project_recipe_pair_plan(
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        handoff: EngravingPairHandoffInput, batch_hash: ProjectRecipeDigest, document_id: StrictStr,
        expected_revision: NonNegativeInt, confirmed: StrictBool, expected_plan_id: ProjectRecipeDraftId | None = None,
        expected_record_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """明确确认本次真实试算的两道离线方案，仅存入可撤销工程内存；不存动作或允许设备输出。"""
        return call("confirm_project_recipe_pair_plan", name=name, handoff=handoff.model_dump(exclude_unset=True),
                    batch_hash=batch_hash, document_id=document_id, expected_revision=expected_revision,
                    confirmed=confirmed, expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash)

    @server.strict_tool
    def read_project_recipe_pair_plan(
        plan_id: ProjectRecipeDraftId, name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
        operation_index: Annotated[StrictInt, Field(ge=0, le=1)] = 0, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=MAX_INTENT_PAGE)] = 50,
        review_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """重新计算已核方案内两道独立模型后才读指定动作页；不拼接、不出文件。"""
        return call("read_project_recipe_pair_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, operation_index=operation_index,
                    offset=offset, limit=limit, review_hash=review_hash)

    @server.strict_tool
    def remove_project_recipe_pair_plan(
        plan_id: ProjectRecipeDraftId, name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """明确移除准确指定的已核方案槽；不删图纸、草稿、工序或磁盘文件。"""
        return call("remove_project_recipe_pair_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_project_mixed_recipe_pair_plan(document_id: StrictStr, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """读取混合双岛已核方案原声明与失效状态，不重算或写出。"""
        return call("inspect_project_mixed_recipe_pair_plan", document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def confirm_project_mixed_recipe_pair_plan(
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        handoff: EngravingMixedPlanHandoffInput, batch_hash: ProjectRecipeDigest, document_id: StrictStr,
        expected_revision: NonNegativeInt, confirmed: StrictBool, expected_plan_id: ProjectRecipeDraftId | None = None,
        expected_record_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """对真实两道混合试算另行确认，只存原配方声明到当前工程内存。"""
        return call("confirm_project_mixed_recipe_pair_plan", name=name, handoff=handoff.model_dump(exclude_unset=True),
                    batch_hash=batch_hash, document_id=document_id, expected_revision=expected_revision,
                    confirmed=confirmed, expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash)

    @server.strict_tool
    def read_project_mixed_recipe_pair_plan(
        plan_id: ProjectRecipeDraftId, name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
        operation_index: Annotated[StrictInt, Field(ge=0, le=1)] = 0, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=MAX_INTENT_PAGE)] = 50,
        review_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """重新计算两道原离线模型和逐层混合岛见证；完整通过后才读一页。"""
        return call("read_project_mixed_recipe_pair_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, operation_index=operation_index,
                    offset=offset, limit=limit, review_hash=review_hash)

    @server.strict_tool
    def inspect_project_mixed_recipe_pair_plan_points(
        plan_id: ProjectRecipeDraftId, name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, review_hash: ProjectRecipeDigest,
        lanes: Annotated[list[MixedPlanProbeLaneInput], Field(min_length=2, max_length=2)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """按已核原次序检查两道在各自工件系中手填的名义样点，仅计真实切段。"""
        return call("inspect_project_mixed_recipe_pair_plan_points", plan_id=plan_id, name=name,
                    record_hash=record_hash, review_hash=review_hash,
                    lanes=[lane.model_dump(exclude_unset=True) for lane in lanes],
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def remove_project_mixed_recipe_pair_plan(
        plan_id: ProjectRecipeDraftId, name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """按明确混合方案身份移除内存记录，不删原图、旧草稿、工序或文件。"""
        return call("remove_project_mixed_recipe_pair_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_project_split_convex_recipe_pair_plan(document_id: StrictStr, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """查看独立的沿线与斜凸原 LINE 已核方案及来源状态，不生成刀路。"""
        return call("inspect_project_split_convex_recipe_pair_plan", document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def confirm_project_split_convex_recipe_pair_plan(
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        handoff: EngravingSplitConvexPlanHandoffInput, batch_hash: ProjectRecipeDigest, document_id: StrictStr,
        expected_revision: NonNegativeInt, confirmed: StrictBool, expected_plan_id: ProjectRecipeDraftId | None = None,
        expected_record_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """明确确认真实当前斜凸双道试算，只将原声明和摘要存入工程内存。"""
        return call("confirm_project_split_convex_recipe_pair_plan", name=name, handoff=handoff.model_dump(exclude_unset=True),
                    batch_hash=batch_hash, document_id=document_id, expected_revision=expected_revision,
                    confirmed=confirmed, expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash)

    @server.strict_tool
    def read_project_split_convex_recipe_pair_plan(
        plan_id: ProjectRecipeDraftId, name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
        operation_index: Annotated[StrictInt, Field(ge=0, le=1)] = 0, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=MAX_INTENT_PAGE)] = 50, review_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """完整复算两道原离线模型，并核对跨重开的证据摘要后才返回指定页。"""
        return call("read_project_split_convex_recipe_pair_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, operation_index=operation_index,
                    offset=offset, limit=limit, review_hash=review_hash)

    @server.strict_tool
    def inspect_project_split_convex_recipe_pair_plan_points(
        plan_id: ProjectRecipeDraftId, name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, review_hash: ProjectRecipeDigest,
        lanes: Annotated[list[MixedPlanProbeLaneInput], Field(min_length=2, max_length=2)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """按当前已存 v19 方案的完整复算审核两道各自工件 XY 样点；只计本道真实切段。"""
        return call("inspect_project_split_convex_recipe_pair_plan_points", plan_id=plan_id, name=name,
                    record_hash=record_hash, review_hash=review_hash,
                    lanes=[lane.model_dump(exclude_unset=True) for lane in lanes],
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def remove_project_split_convex_recipe_pair_plan(
        plan_id: ProjectRecipeDraftId, name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt, confirmed: StrictBool,
    ) -> dict[str, Any]:
        """按明确原身份及确认仅移除专用已核方案，不删图、旧槽或磁盘工程。"""
        return call("remove_project_split_convex_recipe_pair_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, confirmed=confirmed)

    @server.strict_tool
    def preview_engraving_recipe_pair(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr,
        operations: Annotated[list[EngravingTrialPairOperationInput], Field(min_length=2, max_length=2)],
        document_id: str, expected_revision: NonNegativeInt,
        operation_index: Annotated[StrictInt, Field(ge=0, le=1)] = 0, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=MAX_INTENT_PAGE)] = 50, batch_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """同图并列一道沿线及一道受支持离线区域配方，包括原线斜凸与单原圆岛；没有跨工序动作、保存或导出。"""
        return call("preview_engraving_recipe_pair",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments], draft_hash=draft_hash,
                    operations=[row.model_dump(exclude_unset=True) for row in operations],
                    document_id=document_id, expected_revision=expected_revision, operation_index=operation_index,
                    offset=offset, limit=limit, batch_hash=batch_hash)

    @server.strict_tool
    def inspect_engraving_split_convex_recipe_pair_points(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: ProjectRecipeDigest,
        operations: Annotated[list[EngravingSplitConvexProbeOperationInput], Field(min_length=2, max_length=2)],
        document_id: StrictStr, expected_revision: NonNegativeInt, batch_hash: ProjectRecipeDigest,
        lanes: Annotated[list[MixedPlanProbeLaneInput], Field(min_length=2, max_length=2)],
    ) -> dict[str, Any]:
        """在各自工件系中复核临时真沿线与斜凸原 LINE 无岛清料样点；只计本道真实切段。"""
        return call("inspect_engraving_split_convex_recipe_pair_points",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments], draft_hash=draft_hash,
                    operations=[row.model_dump(exclude_unset=True) for row in operations],
                    document_id=document_id, expected_revision=expected_revision, batch_hash=batch_hash,
                    lanes=[lane.model_dump(exclude_unset=True) for lane in lanes])

    @server.strict_tool
    def inspect_engraving_recipe_pair_eng_requirements(
        assignments: Annotated[list[EngravingIntentInput], Field(min_length=1, max_length=MAX_ASSIGNMENTS)],
        draft_hash: StrictStr, operations: Annotated[list[EngravingPairOperationInput], Field(min_length=2, max_length=2)],
        document_id: StrictStr, expected_revision: NonNegativeInt, batch_hash: StrictStr,
    ) -> dict[str, Any]:
        """解释当前临时两道配方的写出缺项；不是已存工序，不提供写出、动作页或设备授权。"""
        return call("inspect_engraving_recipe_pair_eng_requirements",
                    assignments=[row.model_dump(exclude_unset=True) for row in assignments], draft_hash=draft_hash,
                    operations=[row.model_dump(exclude_unset=True) for row in operations],
                    document_id=document_id, expected_revision=expected_revision, batch_hash=batch_hash)

    @server.strict_tool
    def preview_contour_repair(spec: dict[str, Any], document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """预览拼接、修剪或偏移，不写工程；返回与参数、几何、文档版本及桌面选区绑定的确认令牌。"""
        return call("preview_contour_repair", spec=spec, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def confirm_contour_repair(spec: dict[str, Any], confirmation_token: str, document_id: str,
                               expected_revision: NonNegativeInt) -> dict[str, Any]:
        """明确确认同一份修整预览；改图或改选区后旧令牌失效。"""
        return call("confirm_contour_repair", spec=spec, confirmation_token=confirmation_token,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def list_contour_roles(document_id: str, expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
                           limit: StrictInt = 50, unassigned_only: StrictBool = False) -> dict[str, Any]:
        """默认列已分配角色。unassigned_only=true 按工程顺序分页列未分类对象（含隐藏层），不改变选区。"""
        return call("list_contour_roles", document_id=document_id, expected_revision=expected_revision,
                    offset=offset, limit=limit, unassigned_only=unassigned_only)

    @server.strict_tool
    def review_r12_contour_roles(
        document_id: StrictStr, expected_revision: NonNegativeInt,
        source_id: Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{32}$")], source_sha256: ProjectRecipeDigest,
        proposals: Annotated[list[R12RoleProposalInput], Field(min_length=1, max_length=MAX_R12_ROLE_PROPOSALS)],
    ) -> dict[str, Any]:
        """按原 DXF SHA-256、导入实例和原序号核对明确提议的 S11 角色。只读，可能阻碍或冲突，绝不应用、不返回确认令牌。"""
        return call("review_r12_contour_roles", document_id=document_id, expected_revision=expected_revision,
                    source_id=source_id, source_sha256=source_sha256,
                    proposals=[row.model_dump() for row in proposals])

    @server.strict_tool
    def set_contour_roles(assignments: list[dict[str, Any]], document_id: str,
                          expected_revision: NonNegativeInt) -> dict[str, Any]:
        """按实体 ID 明确分配 on_line/region/outline/ignore；role 为 null 时清除，不生成加工工序。"""
        return call("set_contour_roles", assignments=assignments, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def cam_inspect(entity_ids: list[str], document_id: str, expected_revision: NonNegativeInt,
                    mode: CamMode = "closed_profile",
                    window_ids: Annotated[list[StrictStr], Field(min_length=1, max_length=8)] | None = None,
                    ) -> dict[str, Any]:
        """只读预检刀路选区；嵌套凹口袋须明确给出已选中的回开圆 window_ids，不会从套叠关系猜测。"""
        selection = {} if window_ids is None else {"window_ids": window_ids}
        return call("cam_inspect", entity_ids=entity_ids, document_id=document_id,
                    expected_revision=expected_revision, mode=mode, **selection)

    @server.strict_tool
    def cam_preview(entity_ids: list[str], spec: CamPreviewInput, document_id: str,
                    expected_revision: NonNegativeInt) -> dict[str, Any]:
        """生成离线刀心与分层预览；选入已存忽略对象时整批拒绝。闭环可指定走向和起点；不写工程、不生成控制器程序。"""
        return call("cam_preview", entity_ids=entity_ids, document_id=document_id,
                    expected_revision=expected_revision, spec=spec.model_dump(exclude_none=True, exclude_unset=True))

    @server.strict_tool
    def cam_audit(entity_ids: list[str], spec: CamPreviewInput, document_id: str,
                  expected_revision: NonNegativeInt, plan_hash: str,
                  level_index: NonNegativeInt, path_index: NonNegativeInt,
                  offset: NonNegativeInt = 0,
                  limit: Annotated[StrictInt, Field(ge=1, le=MAX_AUDIT_PAGE)] = 32) -> dict[str, Any]:
        """只读分页核查一层一条刀路，含矩形单/双圆岛、无岛矩形和圆形，或等刀径钻孔；索引从 0 起。"""
        return call("cam_audit", entity_ids=entity_ids, spec=spec.model_dump(exclude_none=True, exclude_unset=True),
                    document_id=document_id, expected_revision=expected_revision, plan_hash=plan_hash,
                    level_index=level_index, path_index=path_index, offset=offset, limit=limit)

    @server.strict_tool
    def cam_export_audit_json(output_path: str, entity_ids: list[str], spec: CamPreviewInput,
                              document_id: str, expected_revision: NonNegativeInt, plan_hash: str) -> dict[str, Any]:
        """将线上、闭环、U/L 单凹口、矩形单/双圆岛、无岛矩形/圆形或等刀径钻孔归档为离线 .cam-audit.json；不含机床指令。"""
        return call("cam_export_audit_json", output_path=output_path, entity_ids=entity_ids,
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), document_id=document_id,
                    expected_revision=expected_revision, plan_hash=plan_hash)

    @server.strict_tool
    def cam_verify_audit_json(path: str, expected_sha256: str | None = None) -> dict[str, Any]:
        """只读核查项目内离线报告，不加载原工程；可比对可信 SHA-256，不判断上机安全。"""
        return call("cam_verify_audit_json", path=path, expected_sha256=expected_sha256)

    @server.strict_tool
    def cam_commit(entity_ids: list[str], spec: CamPreviewInput, document_id: str,
                   expected_revision: NonNegativeInt, plan_hash: str, request_id: str) -> dict[str, Any]:
        """保存与当前预览哈希匹配的离线工序，支持请求重试和撤销。"""
        return call("cam_commit", entity_ids=entity_ids, document_id=document_id, expected_revision=expected_revision,
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), plan_hash=plan_hash, request_id=request_id)

    @server.strict_tool
    def cam_get(document_id: str, operation_id: str) -> dict[str, Any]:
        """重算可用的已保存预览；依赖变化或已存来源被忽略时只回报过期。"""
        return call("cam_get", document_id=document_id, operation_id=operation_id)

    @server.strict_tool
    def cam_list(document_id: str) -> dict[str, Any]:
        """列出当前工程的离线加工工序及其过期状态。"""
        return call("cam_list", document_id=document_id)

    @server.strict_tool
    def check_part_measurements(
        document_id: StrictStr, expected_revision: NonNegativeInt, units: Literal["mm"],
        checks: Annotated[list[PartMeasurementInput], Field(max_length=MAX_MEASUREMENT_CHECKS)],
    ) -> dict[str, Any]:
        """只读将图纸矩形宽高、圆径或圆心距与手填实测毫米值比较；留空标未量测，不证明实物合格。"""
        return call("check_part_measurements", document_id=document_id, expected_revision=expected_revision,
                    units=units, checks=[row.model_dump() for row in checks])

    @server.strict_tool
    def inspect_line_engraving_depth_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)],
        expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
        sample_fractions: Annotated[list[DepthFraction], Field(max_length=MAX_DEPTH_SAMPLES)] | None = None,
    ) -> dict[str, Any]:
        """只读查看单条直线的变深几何剖面，按源起终点及用户锚点插值，不生成刀路指令。"""
        return call("inspect_line_engraving_depth_profile", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, work_origin_mm=work_origin_mm,
                    anchors=[row.model_dump() for row in anchors], sample_fractions=sample_fractions)

    @server.strict_tool
    def inspect_polyline_engraving_depth_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)],
        expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
        sample_fractions: Annotated[list[DepthFraction], Field(max_length=MAX_DEPTH_SAMPLES)] | None = None,
    ) -> dict[str, Any]:
        """只读查看开放直段多段线的变深几何剖面，保留所有原始转角。"""
        return call("inspect_polyline_engraving_depth_profile", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, work_origin_mm=work_origin_mm,
                    anchors=[row.model_dump() for row in anchors], sample_fractions=sample_fractions)

    @server.strict_tool
    def inspect_arc_engraving_depth_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)],
        expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
        sample_fractions: Annotated[list[DepthFraction], Field(max_length=MAX_DEPTH_SAMPLES)] | None = None,
    ) -> dict[str, Any]:
        """只读按独立圆弧的真实弧长计算深度与工件坐标，保留各分段的圆弧参数。"""
        return call("inspect_arc_engraving_depth_profile", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, work_origin_mm=work_origin_mm,
                    anchors=[row.model_dump() for row in anchors], sample_fractions=sample_fractions)

    @server.strict_tool
    def inspect_mixed_trace_engraving_depth_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)],
        expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
        sample_fractions: Annotated[list[DepthFraction], Field(max_length=MAX_DEPTH_SAMPLES)] | None = None,
    ) -> dict[str, Any]:
        """只读沿单条开放直线—真圆弧—直线的累计长度查询深度；保留两个接头，不出机床指令。"""
        return call("inspect_mixed_trace_engraving_depth_profile", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, work_origin_mm=work_origin_mm,
                    anchors=[row.model_dump() for row in anchors], sample_fractions=sample_fractions)

    @server.strict_tool
    def inspect_extended_mixed_trace_depth_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
        sample_fractions: Annotated[list[DepthFraction], Field(max_length=MAX_DEPTH_SAMPLES)] | None = None,
    ) -> dict[str, Any]:
        """只读按累计真弧长度检查一条开放四段线稿；保留三个原始接头，不改图、不出机床程序。"""
        return call("inspect_extended_mixed_trace_depth_profile", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, work_origin_mm=work_origin_mm,
                    anchors=[row.model_dump() for row in anchors], sample_fractions=sample_fractions)

    @server.strict_tool
    def inspect_two_arc_trace_depth_profile(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
        sample_fractions: Annotated[list[DepthFraction], Field(max_length=MAX_DEPTH_SAMPLES)] | None = None,
    ) -> dict[str, Any]:
        """只读按真实累计长度查询圆弧—直线—圆弧线稿，保留两处真弧和接头，不输出设备程序。"""
        return call("inspect_two_arc_trace_depth_profile", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, work_origin_mm=work_origin_mm,
                    anchors=[row.model_dump() for row in anchors], sample_fractions=sample_fractions)

    @server.strict_tool
    def render_mixed_trace_engraving_depth_review(
        document_id: Annotated[StrictStr, Field(min_length=1)],
        expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
        sample_fractions: Annotated[list[DepthFraction], Field(max_length=MAX_DEPTH_SAMPLES)] | None = None,
    ) -> dict[str, Any]:
        """返回只读内存 SVG：平面真弧与按累计长度绘制的深度线，不写文件、不出机床指令。"""
        return call("render_mixed_trace_engraving_depth_review", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, work_origin_mm=work_origin_mm,
                    anchors=[row.model_dump() for row in anchors], sample_fractions=sample_fractions)

    @server.strict_tool
    def inspect_mixed_trace_v_groove_width(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
        cone: IdealVGrooveConeInput,
        sample_fractions: Annotated[list[DepthFraction], Field(max_length=MAX_DEPTH_SAMPLES)] | None = None,
    ) -> dict[str, Any]:
        """只读计算已验证直弧剖面的理想锥体理论槽宽；不推断实际切削或输出上机指令。"""
        return call("inspect_mixed_trace_v_groove_width", document_id=document_id, expected_revision=expected_revision,
                    entity_id=entity_id, work_origin_mm=work_origin_mm, anchors=[row.model_dump() for row in anchors],
                    cone=cone.model_dump(), sample_fractions=sample_fractions)

    @server.strict_tool
    def inspect_mixed_trace_v_groove_target_width(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        width_anchors: Annotated[list[TargetVGrooveWidthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
        cone: IdealVGrooveConeInput,
        sample_fractions: Annotated[list[DepthFraction], Field(max_length=MAX_DEPTH_SAMPLES)] | None = None,
    ) -> dict[str, Any]:
        """只读按理想截面目标槽宽求设计深度，并正算核对；不保存、不推断实际切削。"""
        return call("inspect_mixed_trace_v_groove_target_width", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, work_origin_mm=work_origin_mm,
                    width_anchors=[row.model_dump() for row in width_anchors], cone=cone.model_dump(),
                    sample_fractions=sample_fractions)

    @server.strict_tool
    def check_mixed_trace_v_groove_width_targets(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
        cone: IdealVGrooveConeInput,
        checks: Annotated[list[VGrooveWidthCheckInput], Field(min_length=1, max_length=MAX_WIDTH_CHECKS)],
    ) -> dict[str, Any]:
        """对现有深度剖面逐点核对理想槽宽与尺寸允差；不更改设计、不验收实切。"""
        return call("check_mixed_trace_v_groove_width_targets", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, work_origin_mm=work_origin_mm,
                    anchors=[row.model_dump() for row in anchors], cone=cone.model_dump(),
                    checks=[row.model_dump() for row in checks])

    @server.strict_tool
    def check_mixed_trace_v_groove_width_span(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
        cone: IdealVGrooveConeInput, span: VGrooveWidthSpanInput,
    ) -> dict[str, Any]:
        """用端点和区间内锚点核对整段理想槽宽与目标允差；不改设计、不验证实物。"""
        return call("check_mixed_trace_v_groove_width_span", document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, work_origin_mm=work_origin_mm,
                    anchors=[row.model_dump() for row in anchors], cone=cone.model_dump(), span=span.model_dump())

    @server.strict_tool
    def check_mixed_trace_v_groove_width_batch(
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        cone: IdealVGrooveConeInput,
        cases: Annotated[list[VGrooveWidthCaseInput], Field(min_length=1, max_length=MAX_WIDTH_BATCH_CASES)],
    ) -> dict[str, Any]:
        """按顺序核对同一工程多条独立线稿的理想槽宽。输入无效则整批拒绝，不改图、不输出设备程序。"""
        return call("check_mixed_trace_v_groove_width_batch", document_id=document_id,
                    expected_revision=expected_revision, work_origin_mm=work_origin_mm, cone=cone.model_dump(),
                    cases=[row.model_dump() for row in cases])

    @server.strict_tool
    def save_mixed_trace_v_groove_width_plan(
        output_path: Annotated[StrictStr, Field(min_length=1, max_length=120)],
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        cone: IdealVGrooveConeInput,
        cases: Annotated[list[VGrooveWidthCaseInput], Field(min_length=1, max_length=MAX_WIDTH_BATCH_CASES)],
    ) -> dict[str, Any]:
        """明确另存绑定当前多条线稿的槽宽验收标准；不覆盖、不改工程、不输出设备程序。"""
        return call("save_mixed_trace_v_groove_width_plan", output_path=output_path, document_id=document_id,
                    expected_revision=expected_revision, work_origin_mm=work_origin_mm, cone=cone.model_dump(),
                    cases=[row.model_dump() for row in cases])

    @server.strict_tool
    def inspect_saved_mixed_trace_v_groove_width_plan(
        path: Annotated[StrictStr, Field(min_length=1, max_length=120)],
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        expected_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")] | None = None,
    ) -> dict[str, Any]:
        """逐条验证方案绑定的稳定 ID 与原始几何，再整批重算当前工程的理论槽宽。"""
        return call("inspect_saved_mixed_trace_v_groove_width_plan", path=path, document_id=document_id,
                    expected_revision=expected_revision, expected_sha256=expected_sha256)

    @server.strict_tool
    def save_mixed_trace_depth_recipe(
        output_path: Annotated[StrictStr, Field(min_length=1, max_length=120)],
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        entity_id: Annotated[StrictStr, Field(min_length=1, max_length=MAX_ENTITY_ID_LENGTH)],
        work_origin_mm: Annotated[list[DepthCoordinate], Field(min_length=2, max_length=2)],
        anchors: Annotated[list[LineDepthAnchorInput], Field(min_length=2, max_length=MAX_DEPTH_ANCHORS)],
    ) -> dict[str, Any]:
        """明确另存一份绑定当前图形的离线深度配方，不覆盖、不修改工程、不输出机床文件。"""
        return call("save_mixed_trace_depth_recipe", output_path=output_path, document_id=document_id,
                    expected_revision=expected_revision, entity_id=entity_id, work_origin_mm=work_origin_mm,
                    anchors=[row.model_dump() for row in anchors])

    @server.strict_tool
    def inspect_saved_mixed_trace_depth_recipe(
        path: Annotated[StrictStr, Field(min_length=1, max_length=120)],
        document_id: Annotated[StrictStr, Field(min_length=1)], expected_revision: NonNegativeInt,
        expected_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")] | None = None,
        sample_fractions: Annotated[list[DepthFraction], Field(max_length=MAX_DEPTH_SAMPLES)] | None = None,
    ) -> dict[str, Any]:
        """只读对照当前图形的稳定 ID 和确切几何，匹配后按配方重新核对离线深度。"""
        return call("inspect_saved_mixed_trace_depth_recipe", path=path, document_id=document_id,
                    expected_revision=expected_revision, expected_sha256=expected_sha256,
                    sample_fractions=sample_fractions)

    @server.strict_tool
    def save_part_measurement_report(
        output_path: StrictStr, document_id: StrictStr, expected_revision: NonNegativeInt, units: Literal["mm"],
        checks: Annotated[list[PartMeasurementInput], Field(min_length=1, max_length=MAX_MEASUREMENT_CHECKS)],
    ) -> dict[str, Any]:
        """将当前图纸与手填数值的二维复核另存为新的 .part-measurements.json，不修改工程、不出机床程序。"""
        return call("save_part_measurement_report", output_path=output_path, document_id=document_id,
                    expected_revision=expected_revision, units=units, checks=[row.model_dump() for row in checks])

    @server.strict_tool
    def verify_part_measurement_report(
        path: StrictStr,
        expected_sha256: Annotated[StrictStr, Field(pattern=r"^[a-fA-F0-9]{64}$")] | None = None,
    ) -> dict[str, Any]:
        """不打开原图，只读复算量测记录及可选可信 SHA-256；不证明实物已量测或合格。"""
        return call("verify_part_measurement_report", path=path, expected_sha256=expected_sha256)

    @server.strict_tool
    def preview_design_toolpath(
        entity_ids: list[str], spec: CamPreviewInput, setup: dict[str, Any],
        intent: Literal["trace", "profile", "through_cut"], document_id: str, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        model_hash: str | None = None,
    ) -> dict[str, Any]:
        """从明确选中的设计和声明设置生成有序的只读 S14 线弧。选入已存忽略对象时整批拒绝。续页需要同一 model_hash；不保存工序或生成机床文件。"""
        return call("preview_design_toolpath", entity_ids=entity_ids,
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup, intent=intent,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    model_hash=model_hash)

    @server.strict_tool
    def preview_r12_trace_toolpath(
        source_id: ProjectRecipeDraftId, source_sha256: ProjectRecipeDigest, ordinals: R12TraceOrdinals,
        spec: R12TraceSpec, setup: dict[str, Any], intent: Literal["trace"],
        document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        model_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """只按明确排序的 R12 原序和独立核对的 SHA，试算已有沿线角色的开放原件；不代选，不写工序或文件。"""
        return call("preview_r12_trace_toolpath", source_id=source_id, source_sha256=source_sha256, ordinals=ordinals,
                    spec=spec.model_dump(), setup=setup, intent=intent, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, model_hash=model_hash)

    @server.strict_tool
    def inspect_project_r12_trace_plan(document_id: StrictStr, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """读取当前工程原序沿线声明和来源失效原因；不试算或修改。"""
        return call("inspect_project_r12_trace_plan", document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def confirm_project_r12_trace_plan(
        name: R12TracePlanName, source_id: ProjectRecipeDraftId, source_sha256: ProjectRecipeDigest,
        ordinals: R12TraceOrdinals, spec: R12TraceSpec, setup: dict[str, Any], intent: Literal["trace"],
        model_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt, confirmed: StrictBool,
    ) -> dict[str, Any]:
        """审阅当前 S17 原序试算后另行明确确认，只存具名声明到工程内存，不覆盖。"""
        return call("confirm_project_r12_trace_plan", name=name, source_id=source_id, source_sha256=source_sha256,
                    ordinals=ordinals, spec=spec.model_dump(), setup=setup, intent=intent, model_hash=model_hash,
                    document_id=document_id, expected_revision=expected_revision, confirmed=confirmed)

    @server.strict_tool
    def read_project_r12_trace_plan(
        plan_id: ProjectRecipeDraftId, name: R12TracePlanName, record_hash: ProjectRecipeDigest,
        document_id: StrictStr, expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50, review_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """重新核对同一 R12 原件及当前角色，从已存声明完整复算，只读分页。"""
        return call("read_project_r12_trace_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    review_hash=review_hash)

    @server.strict_tool
    def inspect_project_r12_trace_plan_points(
        plan_id: ProjectRecipeDraftId, name: R12TracePlanName, record_hash: ProjectRecipeDigest,
        review_hash: ProjectRecipeDigest,
        points_work_xy_mm: Annotated[list[ExactWorkXY], Field(min_length=1, max_length=MAX_R12_TRACE_PROBE_POINTS)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """按当前已核具名 R12 原序沿线声明复核明确工件 XY 样点，只计切段、不改工程或输出。"""
        return call("inspect_project_r12_trace_plan_points", plan_id=plan_id, name=name, record_hash=record_hash,
                    review_hash=review_hash, points_work_xy_mm=points_work_xy_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def remove_project_r12_trace_plan(
        plan_id: ProjectRecipeDraftId, name: R12TracePlanName, record_hash: ProjectRecipeDigest,
        document_id: StrictStr, expected_revision: NonNegativeInt, confirmed: StrictBool,
    ) -> dict[str, Any]:
        """明确移除匹配的工程内存声明，可撤销；不删除原图或文件。"""
        return call("remove_project_r12_trace_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, confirmed=confirmed)

    @server.strict_tool
    def preview_capsule_contour_toolpath(
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=4, max_length=4)],
        spec: SplitCapsuleContourSpec, setup: dict[str, Any], intent: Literal["profile", "through_cut"],
        document_id: str, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        model_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """只读计算明确四段原件的轴向长圆内/外轮廓；不连接原图、不保存或写出刀路。"""
        return call("preview_capsule_contour_toolpath", edges=[edge.model_dump() for edge in edges],
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup, intent=intent,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    model_hash=model_hash)

    @server.strict_tool
    def preview_rectangle_contour_toolpath(
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=4, max_length=4)],
        spec: SplitCapsuleContourSpec, setup: dict[str, Any], intent: Literal["profile", "through_cut"],
        document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        model_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """明确四个原生独立 LINE 的顺序和方向，计算轴向矩形内／外刀心；不拼接原图或保存输出。"""
        return call("preview_rectangle_contour_toolpath", edges=[edge.model_dump() for edge in edges],
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup, intent=intent,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    model_hash=model_hash)

    @server.strict_tool
    def preview_convex_line_contour_toolpath(
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=3, max_length=16)],
        spec: SplitCapsuleContourSpec, setup: dict[str, Any], intent: Literal["profile", "through_cut"],
        document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        model_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """只读按指定原 LINE 顺序及方向计算严格凸斜边闭环补偿；不拼接原图、不存工序或输出。"""
        return call("preview_convex_line_contour_toolpath", edges=[edge.model_dump() for edge in edges],
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup, intent=intent,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    model_hash=model_hash)

    @server.strict_tool
    def preview_convex_line_region_toolpath(
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=3, max_length=16)],
        spec: ConvexLineRegionSpec, setup: dict[str, Any], document_id: StrictStr,
        expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50, model_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """按原 LINE 明确顺序计算严格凸斜边无岛区域的离线扫描线，不拼 CAD、不保存、不输出。"""
        return call("preview_convex_line_region_toolpath", edges=[edge.model_dump() for edge in edges],
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup,
                    document_id=document_id, expected_revision=expected_revision, offset=offset,
                    limit=limit, model_hash=model_hash)

    @server.strict_tool
    def preview_multispan_line_region_toolpath(
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=4, max_length=16)],
        spec: MultispanLineRegionSpec, setup: dict[str, Any], document_id: StrictStr,
        expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50, model_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """由一个明确凹原线外环只读生成同排多个独立切段，保留原边；不猜岛、不写出。"""
        return call("preview_multispan_line_region_toolpath", edges=[edge.model_dump() for edge in edges],
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup,
                    document_id=document_id, expected_revision=expected_revision, offset=offset,
                    limit=limit, model_hash=model_hash)

    @server.strict_tool
    def preview_slanted_line_region_toolpath(
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=4, max_length=16)],
        spec: SlantedLineRegionSpec, setup: dict[str, Any], document_id: StrictStr,
        expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50, model_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """按明确顺序及方向的独立原 LINE 只读试算斜凹区无岛清料；不拼 CAD、不保存、不输出。"""
        return call("preview_slanted_line_region_toolpath", edges=[edge.model_dump() for edge in edges],
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup,
                    document_id=document_id, expected_revision=expected_revision, offset=offset,
                    limit=limit, model_hash=model_hash)

    @server.strict_tool
    def preview_convex_line_round_island_toolpath(
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=3, max_length=16)], island_id: DraftingId,
        spec: ConvexLineRoundIslandSpec, setup: dict[str, Any], document_id: StrictStr,
        expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50, model_hash: StrictStr | None = None,
    ) -> dict[str, Any]:
        """按明确原 LINE 和一个原 CIRCLE 生成只读离线清料，保留扫描端来源；不保存或输出。"""
        return call("preview_convex_line_round_island_toolpath", edges=[edge.model_dump() for edge in edges],
                    island_id=island_id, spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    model_hash=model_hash)

    @server.strict_tool
    def inspect_convex_line_round_island_preview_points(
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=3, max_length=16)], island_id: DraftingId,
        spec: ConvexLineRoundIslandSpec, setup: dict[str, Any], model_hash: StrictStr, scan_witness_hash: StrictStr,
        points_work_xy_mm: Annotated[list[ExactWorkXY], Field(min_length=1, max_length=MAX_CONVEX_ROUND_PROBE_POINTS)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """当前斜凸原 LINE＋单圆岛离线清料的明确工件 XY 名义样点；原圆边界及内部不评估。"""
        return call("inspect_convex_line_round_island_preview_points", edges=[edge.model_dump() for edge in edges],
                    island_id=island_id, spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup,
                    model_hash=model_hash, scan_witness_hash=scan_witness_hash, points_work_xy_mm=points_work_xy_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_project_capsule_contour_plan(document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """只读查看单个工程四件长圆声明及当前原件状态，不计算刀路。"""
        return call("inspect_project_capsule_contour_plan", document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def confirm_project_capsule_contour_plan(
        name: Annotated[StrictStr, Field(min_length=1, max_length=CAPSULE_CONTOUR_NAME_LIMIT)],
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=4, max_length=4)],
        spec: SplitCapsuleContourSpec, setup: dict[str, Any], intent: Literal["profile", "through_cut"],
        model_hash: ProjectRecipeDigest, document_id: str, expected_revision: NonNegativeInt, confirmed: StrictBool,
        expected_plan_id: ProjectRecipeDraftId | None = None, expected_record_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """确认真实 S17 试算后，向工程内存存一个原件声明。替换须核旧 ID/摘要；不保存动作或文件。"""
        return call("confirm_project_capsule_contour_plan", name=name, edges=[edge.model_dump() for edge in edges],
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup, intent=intent, model_hash=model_hash,
                    document_id=document_id, expected_revision=expected_revision, confirmed=confirmed,
                    expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash)

    @server.strict_tool
    def read_project_capsule_contour_plan(
        plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=CAPSULE_CONTOUR_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: str, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        review_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """重算确切的原四件及配置；续页需本次复核摘要。只读，不足以输出或连接设备。"""
        return call("read_project_capsule_contour_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    review_hash=review_hash)

    @server.strict_tool
    def inspect_project_capsule_contour_plan_points(
        plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=CAPSULE_CONTOUR_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, review_hash: ProjectRecipeDigest,
        points_work_xy_mm: Annotated[list[ExactWorkXY], Field(min_length=1, max_length=MAX_CAPSULE_CONTOUR_PROBE_POINTS)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """在当前已核长圆的实际四段线弧上检查明确工件毫米样点，不计进退、不保存或操作设备。"""
        return call("inspect_project_capsule_contour_plan_points", plan_id=plan_id, name=name, record_hash=record_hash,
                    review_hash=review_hash, points_work_xy_mm=points_work_xy_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def remove_project_capsule_contour_plan(
        plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=CAPSULE_CONTOUR_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: str, expected_revision: NonNegativeInt, confirmed: StrictBool,
    ) -> dict[str, Any]:
        """明确删除匹配的长圆声明槽，可撤销；不会改原图、其它工序或文件。"""
        return call("remove_project_capsule_contour_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, confirmed=confirmed)

    @server.strict_tool
    def inspect_project_convex_line_contour_plan(document_id: StrictStr, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """查看一个具名斜边凸闭环离线方案和原件状态，不计算、不输出。"""
        return call("inspect_project_convex_line_contour_plan", document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def confirm_project_convex_line_contour_plan(
        name: Annotated[StrictStr, Field(min_length=1, max_length=CONVEX_LINE_PLAN_NAME_LIMIT)],
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=3, max_length=16)],
        spec: SplitCapsuleContourSpec, setup: dict[str, Any], intent: Literal["profile", "through_cut"],
        model_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt, confirmed: StrictBool,
        expected_plan_id: ProjectRecipeDraftId | None = None, expected_record_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """明确确认完整当前 S17 试算后，只存原 LINE 及配置声明到内存，不存动作或写文件。"""
        return call("confirm_project_convex_line_contour_plan", name=name, edges=[edge.model_dump() for edge in edges],
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup, intent=intent,
                    model_hash=model_hash, document_id=document_id, expected_revision=expected_revision, confirmed=confirmed,
                    expected_plan_id=expected_plan_id, expected_record_hash=expected_record_hash)

    @server.strict_tool
    def read_project_convex_line_contour_plan(
        plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=CONVEX_LINE_PLAN_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        review_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """以确切身份复算全部原 LINE 和设置；以本次复核摘要续页，从不输出或控制设备。"""
        return call("read_project_convex_line_contour_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    review_hash=review_hash)

    @server.strict_tool
    def remove_project_convex_line_contour_plan(
        plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=CONVEX_LINE_PLAN_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt, confirmed: StrictBool,
    ) -> dict[str, Any]:
        """确认只移除匹配的斜边凸闭环内存声明，可撤销；不改原图或文件。"""
        return call("remove_project_convex_line_contour_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, confirmed=confirmed)

    @server.strict_tool
    def inspect_project_rectangle_contour_plan(document_id: StrictStr, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """读取具名四线矩形声明和来源状态，不计算或写出。"""
        return call("inspect_project_rectangle_contour_plan", document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def confirm_project_rectangle_contour_plan(
        name: Annotated[StrictStr, Field(min_length=1, max_length=RECTANGLE_PLAN_NAME_LIMIT)],
        edges: Annotated[list[CapsuleContourEdgeInput], Field(min_length=4, max_length=4)],
        spec: SplitCapsuleContourSpec, setup: dict[str, Any], intent: Literal["profile", "through_cut"],
        model_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt, confirmed: StrictBool,
    ) -> dict[str, Any]:
        """审阅 S17 完整试算后另行确认，只保存原四线、工件配置与来源摘要，不自动写盘或覆盖。"""
        return call("confirm_project_rectangle_contour_plan", name=name, edges=[edge.model_dump() for edge in edges],
                    spec=spec.model_dump(exclude_none=True, exclude_unset=True), setup=setup, intent=intent,
                    model_hash=model_hash, document_id=document_id, expected_revision=expected_revision, confirmed=confirmed)

    @server.strict_tool
    def read_project_rectangle_contour_plan(
        plan_id: ProjectRecipeDraftId, name: Annotated[StrictStr, Field(min_length=1, max_length=RECTANGLE_PLAN_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
        offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
        review_hash: ProjectRecipeDigest | None = None,
    ) -> dict[str, Any]:
        """从真实原四线和工件配置整体复算，只读给当前轮廓动作和来源。"""
        return call("read_project_rectangle_contour_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit,
                    review_hash=review_hash)

    @server.strict_tool
    def inspect_project_rectangle_contour_plan_points(
        plan_id: ProjectRecipeDraftId, name: Annotated[StrictStr, Field(min_length=1, max_length=RECTANGLE_PLAN_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, review_hash: ProjectRecipeDigest,
        points_work_xy_mm: Annotated[list[ExactWorkXY], Field(min_length=1, max_length=MAX_RECTANGLE_PLAN_PROBE_POINTS)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """用当前已核四线矩形的完整复算复核明确工件 XY 样点；只计实际切段，不改图、不输出。"""
        return call("inspect_project_rectangle_contour_plan_points", plan_id=plan_id, name=name, record_hash=record_hash,
                    review_hash=review_hash, points_work_xy_mm=points_work_xy_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def remove_project_rectangle_contour_plan(
        plan_id: ProjectRecipeDraftId, name: Annotated[StrictStr, Field(min_length=1, max_length=RECTANGLE_PLAN_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt, confirmed: StrictBool,
    ) -> dict[str, Any]:
        """明确移除匹配的内存矩形工艺声明，能撤销；不删除原图或文件。"""
        return call("remove_project_rectangle_contour_plan", plan_id=plan_id, name=name, record_hash=record_hash,
                    document_id=document_id, expected_revision=expected_revision, confirmed=confirmed)

    @server.strict_tool
    def inspect_toolpath_model(operation_ids: list[str], document_id: str,
                               expected_revision: NonNegativeInt) -> dict[str, Any]:
        """读取已声明设置的若干工序的统一离线路径摘要，采用工程中的工序顺序，不生成设备程序。"""
        return call("inspect_toolpath_model", operation_ids=operation_ids, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def read_toolpath_model_steps(operation_ids: list[str], operation_id: str, model_hash: str, document_id: str,
                                  expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
                                  limit: StrictInt = 50) -> dict[str, Any]:
        """按同一模型摘要分页读取工作坐标中的线弧、连接和动作，不写工程。"""
        return call("read_toolpath_model_steps", operation_ids=operation_ids, operation_id=operation_id,
                    model_hash=model_hash, document_id=document_id, expected_revision=expected_revision,
                    offset=offset, limit=limit)

    @server.strict_tool
    def inspect_ordered_offline_job(
        planar_operation_id: DraftingId, plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest,
        source_order: Annotated[list[Literal["saved_planar", "reviewed_pair"]], Field(min_length=2, max_length=2)],
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """仅按明确顺序复核一条当前已存二维与一份已核两道方案；不拼接动作、不输出。"""
        return call("inspect_ordered_offline_job", planar_operation_id=planar_operation_id, plan_id=plan_id,
                    name=name, record_hash=record_hash, source_order=source_order, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def read_ordered_offline_job_steps(
        planar_operation_id: DraftingId, plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest,
        source_order: Annotated[list[Literal["saved_planar", "reviewed_pair"]], Field(min_length=2, max_length=2)],
        document_id: StrictStr, expected_revision: NonNegativeInt, operation_id: DraftingId,
        review_hash: ProjectRecipeDigest, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """按本工程整组摘要读某原工序的毫米动作页；后一道失效也不返回先前动作。"""
        return call("read_ordered_offline_job_steps", planar_operation_id=planar_operation_id, plan_id=plan_id,
                    name=name, record_hash=record_hash, source_order=source_order, document_id=document_id,
                    expected_revision=expected_revision, operation_id=operation_id, review_hash=review_hash,
                    offset=offset, limit=limit)

    @server.strict_tool
    def inspect_ordered_offline_job_eng_requirements(
        planar_operation_id: DraftingId, plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest,
        source_order: Annotated[list[Literal["saved_planar", "reviewed_pair"]], Field(min_length=2, max_length=2)],
        document_id: StrictStr, expected_revision: NonNegativeInt, review_hash: ProjectRecipeDigest,
    ) -> dict[str, Any]:
        """只列当前三道独立原动作的 ENG 格式及转接缺证，不合并、不写出或授权设备。"""
        return call("inspect_ordered_offline_job_eng_requirements", planar_operation_id=planar_operation_id,
                    plan_id=plan_id, name=name, record_hash=record_hash, source_order=source_order,
                    document_id=document_id, expected_revision=expected_revision, review_hash=review_hash)

    @server.strict_tool
    def inspect_project_split_convex_recipe_pair_eng_requirements(
        plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
        review_hash: ProjectRecipeDigest,
    ) -> dict[str, Any]:
        """只列当前已核斜凸双道的原动作证据与 ENG 缺项；不读取参考、写出文件或授权设备。"""
        return call("inspect_project_split_convex_recipe_pair_eng_requirements", plan_id=plan_id, name=name,
                    record_hash=record_hash, document_id=document_id, expected_revision=expected_revision,
                    review_hash=review_hash)

    @server.strict_tool
    def inspect_relief_process_rough_ball_finish_eng_requirements(
        operation_id: DraftingId, source_plan_hash: ProjectRecipeDigest, preview_plan_hash: ProjectRecipeDigest,
        document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """只读列出已存 v20 的平底粗、球刀精及相间缺证；不写文件、提供动作页或授予设备权限。"""
        return call("inspect_relief_process_rough_ball_finish_eng_requirements", operation_id=operation_id,
                    source_plan_hash=source_plan_hash, preview_plan_hash=preview_plan_hash,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def inspect_eng_write_preflight(operation_ids: list[StrictStr], document_id: StrictStr,
                                    expected_revision: NonNegativeInt) -> dict[str, Any]:
        """只读列出已存当前工序尚缺的 ENG 写出证据，保持工程顺序。该入口不能写出文件。"""
        return call("inspect_eng_write_preflight", operation_ids=operation_ids, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def read_eng_write_preflight_steps(
        operation_ids: list[StrictStr], operation_id: StrictStr, preflight_hash: StrictStr,
        document_id: StrictStr, expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """按同一预检摘要查看单一工序的原始中立动作证据，不写文件或接受写出承诺。"""
        return call("read_eng_write_preflight_steps", operation_ids=operation_ids, operation_id=operation_id,
                    preflight_hash=preflight_hash, document_id=document_id, expected_revision=expected_revision,
                    offset=offset, limit=limit)

    @server.strict_tool
    def compare_eng_reference(path: StrictStr, spec: dict[str, Any], document_id: StrictStr,
                              expected_revision: NonNegativeInt) -> dict[str, Any]:
        """只读比较明确按序配对的 ENG 参考位置/真弧和已存工序，不推定设备运动。"""
        return call("compare_eng_reference", path=path, spec=spec, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def read_eng_comparison_rows(
        path: StrictStr, spec: dict[str, Any], comparison_hash: StrictStr, document_id: StrictStr,
        expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """按同一文件/工程/映射摘要读原序比较行，不跳过不匹配项或生成文件。"""
        return call("read_eng_comparison_rows", path=path, spec=spec, comparison_hash=comparison_hash,
                    document_id=document_id, expected_revision=expected_revision, offset=offset, limit=limit)

    @server.strict_tool
    def compare_eng_reference_to_project_r12_trace_plan(
        path: StrictStr, spec: dict[str, Any], plan_id: ProjectRecipeDraftId, name: R12TracePlanName,
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
        review_hash: ProjectRecipeDigest,
    ) -> dict[str, Any]:
        """按明确区间只读对照当前具名 R12 的实际切段，保留原序和真弧，不写出设备文件。"""
        return call("compare_eng_reference_to_project_r12_trace_plan", path=path, spec=spec, plan_id=plan_id,
                    name=name, record_hash=record_hash, document_id=document_id, expected_revision=expected_revision,
                    review_hash=review_hash)

    @server.strict_tool
    def read_project_r12_trace_eng_comparison_rows(
        path: StrictStr, spec: dict[str, Any], plan_id: ProjectRecipeDraftId, name: R12TracePlanName,
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
        review_hash: ProjectRecipeDigest, comparison_hash: ProjectRecipeDigest, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """重新核对同一当前复算、参考文件和明确区间后只读分页，不推定进退或块间运动。"""
        return call("read_project_r12_trace_eng_comparison_rows", path=path, spec=spec, plan_id=plan_id,
                    name=name, record_hash=record_hash, document_id=document_id, expected_revision=expected_revision,
                    review_hash=review_hash, comparison_hash=comparison_hash, offset=offset, limit=limit)

    @server.strict_tool
    def compare_eng_reference_to_ordered_job(
        path: StrictStr, spec: dict[str, Any], planar_operation_id: DraftingId, plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest,
        source_order: Annotated[list[Literal["saved_planar", "reviewed_pair"]], Field(min_length=2, max_length=2)],
        document_id: StrictStr, expected_revision: NonNegativeInt, review_hash: ProjectRecipeDigest,
    ) -> dict[str, Any]:
        """只读比较当前三道独立原动作与明示的三个参考切片，不导入、不推定设备运动。"""
        return call("compare_eng_reference_to_ordered_job", path=path, spec=spec, planar_operation_id=planar_operation_id,
                    plan_id=plan_id, name=name, record_hash=record_hash, source_order=source_order,
                    document_id=document_id, expected_revision=expected_revision, review_hash=review_hash)

    @server.strict_tool
    def read_ordered_job_eng_comparison_rows(
        path: StrictStr, spec: dict[str, Any], planar_operation_id: DraftingId, plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest,
        source_order: Annotated[list[Literal["saved_planar", "reviewed_pair"]], Field(min_length=2, max_length=2)],
        document_id: StrictStr, expected_revision: NonNegativeInt, review_hash: ProjectRecipeDigest,
        comparison_hash: ProjectRecipeDigest, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """按同一三道来源和字面参考的摘要逐行读取，不补零、不补动作或写文件。"""
        return call("read_ordered_job_eng_comparison_rows", path=path, spec=spec, planar_operation_id=planar_operation_id,
                    plan_id=plan_id, name=name, record_hash=record_hash, source_order=source_order,
                    document_id=document_id, expected_revision=expected_revision, review_hash=review_hash,
                    comparison_hash=comparison_hash, offset=offset, limit=limit)

    @server.strict_tool
    def compare_eng_reference_to_split_convex_recipe_pair(
        path: StrictStr, spec: dict[str, Any], plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
        review_hash: ProjectRecipeDigest,
    ) -> dict[str, Any]:
        """按原已核 v19 的两道分别对照参考位置和真弧，不验证虚拟空移、加工或输出。"""
        return call("compare_eng_reference_to_split_convex_recipe_pair", path=path, spec=spec, plan_id=plan_id,
                    name=name, record_hash=record_hash, document_id=document_id, expected_revision=expected_revision,
                    review_hash=review_hash)

    @server.strict_tool
    def read_split_convex_recipe_pair_eng_comparison_rows(
        path: StrictStr, spec: dict[str, Any], plan_id: ProjectRecipeDraftId,
        name: Annotated[StrictStr, Field(min_length=1, max_length=PROJECT_DRAFT_NAME_LIMIT)],
        record_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
        review_hash: ProjectRecipeDigest, comparison_hash: ProjectRecipeDigest, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """以同一工程、明确两道映射、本次复算和参考文件摘要读取原行；不写文件。"""
        return call("read_split_convex_recipe_pair_eng_comparison_rows", path=path, spec=spec, plan_id=plan_id,
                    name=name, record_hash=record_hash, document_id=document_id, expected_revision=expected_revision,
                    review_hash=review_hash, comparison_hash=comparison_hash, offset=offset, limit=limit)

    @server.strict_tool
    def compare_eng_reference_to_relief_process_rough_ball_finish(
        path: StrictStr, spec: dict[str, Any], operation_id: DraftingId, source_plan_hash: ProjectRecipeDigest,
        preview_plan_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
    ) -> dict[str, Any]:
        """明示已存 v20 粗、精区间各比参考 XYZ；不校准、不验证刀型和相间动作，不写文件。"""
        return call("compare_eng_reference_to_relief_process_rough_ball_finish", path=path, spec=spec,
                    operation_id=operation_id, source_plan_hash=source_plan_hash, preview_plan_hash=preview_plan_hash,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def read_rough_ball_relief_eng_comparison_rows(
        path: StrictStr, spec: dict[str, Any], operation_id: DraftingId, source_plan_hash: ProjectRecipeDigest,
        preview_plan_hash: ProjectRecipeDigest, document_id: StrictStr, expected_revision: NonNegativeInt,
        comparison_hash: ProjectRecipeDigest, offset: NonNegativeInt = 0,
        limit: Annotated[StrictInt, Field(ge=1, le=100)] = 50,
    ) -> dict[str, Any]:
        """再验同一已存混刀组、明确映射和参考文件后按原序读页；不补动作、不写文件。"""
        return call("read_rough_ball_relief_eng_comparison_rows", path=path, spec=spec, operation_id=operation_id,
                    source_plan_hash=source_plan_hash, preview_plan_hash=preview_plan_hash, document_id=document_id,
                    expected_revision=expected_revision, comparison_hash=comparison_hash, offset=offset, limit=limit)

    @server.strict_tool
    def get_machining_setup(operation_id: str, document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """读逐工序的毛坯、刀具、工件坐标与声明来源；历史记录未声明时返回 unknown。"""
        return call("get_machining_setup", operation_id=operation_id, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def preview_machining_setup(operation_id: str, spec: dict[str, Any], document_id: str,
                                expected_revision: NonNegativeInt) -> dict[str, Any]:
        """核对工序设置与原有参数和独立几何，返回精确绑定的确认令牌，不生成刀路。"""
        return call("preview_machining_setup", operation_id=operation_id, spec=spec, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def commit_machining_setup(operation_id: str, spec: dict[str, Any], confirmation_token: str,
                               document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """确认相同的逐工序设置预览；只保存配置，保持工序 ID、原参数、几何和顺序。"""
        return call("commit_machining_setup", operation_id=operation_id, spec=spec,
                    confirmation_token=confirmation_token, document_id=document_id, expected_revision=expected_revision)


    @server.strict_tool
    def cam_check_setup(document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """只读对照第一道已存工序的原点、毛坯和虚拟安全高度；标记过期，不重算或验证上机安全。"""
        return call("cam_check_setup", document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def cam_reorder(operation_ids: list[str], document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """以完整 ID 顺序重排已保存的离线工序，不改变刀路几何。"""
        return call("cam_reorder", operation_ids=operation_ids, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def cam_set_enabled(operation_id: DraftingId, enabled: StrictBool,
                        document_id: StrictStr, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """明确启用或停用已存二维工序；不自动重算，不改排序，支持撤销。"""
        return call("cam_set_enabled", operation_id=operation_id, enabled=enabled,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def cam_delete(operation_id: str, document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """删除一条已保存的离线预览工序；可撤销，不删除图形或文件。"""
        return call("cam_delete", operation_id=operation_id, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def cam_refresh_preview(operation_id: str, document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """用现存引用几何及已存参数重算离线预览；已忽略来源拒绝重算，不写工程。"""
        return call("cam_refresh_preview", operation_id=operation_id, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def cam_refresh_commit(operation_id: str, document_id: str, expected_revision: NonNegativeInt,
                           refresh_hash: str) -> dict[str, Any]:
        """确认重算预览并原位更新所选工序；不改变工序 ID 或参数，可撤销。"""
        return call("cam_refresh_commit", operation_id=operation_id, document_id=document_id,
                    expected_revision=expected_revision, refresh_hash=refresh_hash)

    @server.strict_tool
    def join_contours(entity_ids: list[str], document_id: str, expected_revision: StrictInt,
                      tolerance_mm: StrictFloat = 0.01, preview: StrictBool = False) -> dict[str, Any]:
        """按毫米容差拼接开放轮廓；所有原件须为同一已存角色，或全部未分配。预览不改图。"""
        return call("join_contours", entity_ids=entity_ids, tolerance_mm=tolerance_mm,
                    document_id=document_id, expected_revision=expected_revision, preview=preview)

    @server.strict_tool
    def close_contour(entity_id: str, document_id: str, expected_revision: StrictInt,
                      preview: StrictBool = False) -> dict[str, Any]:
        """用直边连接轮廓首尾并设置闭合。"""
        return call("close_contour", entity_id=entity_id, document_id=document_id,
                    expected_revision=expected_revision, preview=preview)

    @server.strict_tool
    def review_design_region(entity_ids: Annotated[list[StrictStr], Field(min_length=1, max_length=32)],
                             selection_epoch: NonNegativeInt, document_id: str, expected_revision: NonNegativeInt,
                             operation: Literal["union", "intersection", "difference"] | None = None,
                             subject_ids: Annotated[list[StrictStr], Field(max_length=31)] | None = None) -> dict[str, Any]:
        """只读区域边界、包含层级与冲突；给定 operation 和主体子集时还核对布尔结果，不建票据。"""
        return call("review_design_region", entity_ids=entity_ids, selection_epoch=selection_epoch,
                    document_id=document_id, expected_revision=expected_revision, operation=operation, subject_ids=subject_ids)

    @server.strict_tool
    def review_sheet_inventory(document_id: StrictStr, expected_revision: NonNegativeInt,
                               source_id: ProjectRecipeDraftId | None = None, source_sha256: ProjectRecipeDigest | None = None,
                               proposals: Annotated[list[SheetAnnotation], Field(max_length=MAX_R12_SOURCE_ROWS)] | None = None,
                               category: Literal["all","missing","conflict","unclassified","modified","current_only","restricted",
                                                 "unchanged","unknown","annotation"] = "all",
                               offset: NonNegativeInt = 0, limit: GroupPageLimit = 50,
                               lookup_id: DraftingId | None = None, lookup_ordinal: StrictInt | None = None) -> dict[str, Any]:
        """整图盘点：按原序或稳定 ID 双向定位，核对缺件、冲突、未分类。无原序则未知；标注不改变角色或选区。"""
        return call("review_sheet_inventory", document_id=document_id, expected_revision=expected_revision,
                    source_id=source_id, source_sha256=source_sha256, category=category, offset=offset, limit=limit,
                    lookup_id=lookup_id, lookup_ordinal=lookup_ordinal,
                    proposals=None if proposals is None else [item.model_dump() for item in proposals])

    @server.strict_tool
    def preview_sheet_restore(document_id: StrictStr, expected_revision: NonNegativeInt, selection_epoch: NonNegativeInt,
                              source_id: ProjectRecipeDraftId, source_sha256: ProjectRecipeDigest, source_path: StrictStr,
                              ordinals: Annotated[list[StrictInt], Field(min_length=1, max_length=32)]) -> dict[str, Any]:
        """从工作区指定的、与原序/摘要一致的毫米 R12 提议补回缺件；不能覆盖，不补角色。仅桌面能确认。"""
        return call("preview_sheet_restore", document_id=document_id, expected_revision=expected_revision,
                    selection_epoch=selection_epoch, source_id=source_id, source_sha256=source_sha256,
                    source_path=source_path, ordinals=ordinals)

    @server.strict_tool
    def preview_sheet_role_resolution(document_id: StrictStr, expected_revision: NonNegativeInt, selection_epoch: NonNegativeInt,
                                      expected_role: Literal[*CONTOUR_ROLES] | None, role: Literal[*CONTOUR_ROLES] | None,
                                      ordinal: StrictInt | None = None, entity_id: DraftingId | None = None,
                                      source_id: ProjectRecipeDraftId | None = None, source_sha256: ProjectRecipeDigest | None = None
                                      ) -> dict[str, Any]:
        """明确指出单选对象的原角色与目标角色，按核对过的原序或无原序对象的 ID 试算；桌面确认才能写入。"""
        return call("preview_sheet_role_resolution", document_id=document_id, expected_revision=expected_revision,
                    selection_epoch=selection_epoch, expected_role=expected_role, role=role, ordinal=ordinal,
                    entity_id=entity_id, source_id=source_id, source_sha256=source_sha256)

    @server.strict_tool
    def list_industry_routes() -> dict[str, Any]:
        """只读列出木作与装饰二维设计命令入口、适用边界及待核实扩展；不运行插件或修改当前工程。"""
        return call("list_industry_routes")

    @server.strict_tool
    def preview_industry_circles(entity_ids: Annotated[list[StrictStr], Field(min_length=1, max_length=1)],
                                 specification: dict[str, Any], selection_epoch: NonNegativeInt,
                                 document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """在一个真圆或轴对齐矩形设计边界内试排独立圆。明确 radius_mm、pitch_mm[XY]、anchor_mm[XY]
        和 edge_gap_mm。不避让其他对象，不代表钻孔。只有本机用户在桌面复核后可改图。"""
        return call("preview_industry_circles", entity_ids=entity_ids, specification=specification,
                    selection_epoch=selection_epoch, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def read_surface_paths(specification: dict[str, Any], document_id: StrictStr,
                           expected_revision: NonNegativeInt) -> dict[str, Any]:
        """工程毫米内生成仅供复核的无补偿投影/圆柱分行/包裹轨迹。三种 mode 均需 surface_id、
        depth_mm、chord_tol_mm；project 另需 entity_id、face_index（片填 null）；
        wrap 另需 entity_id、flat_origin_mm[XY]；rotate 另需 axial_range_mm、angle_range_deg、
        row_count、alternating。无工程写入、轴指令或设备输出。"""
        return call("read_surface_paths", specification=specification, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def read_corner_rest(operation_id: StrictStr, finish_tool_ref: StrictStr, document_id: StrictStr,
                         expected_revision: NonNegativeInt) -> dict[str,Any]:
        """重新计算区域锐角的局部名义补加工见证，仅供离线复核。"""
        return call("read_corner_rest",operation_id=operation_id,finish_tool_ref=finish_tool_ref,
                    document_id=document_id,expected_revision=expected_revision)

    @server.strict_tool
    def read_relief_rest(operation_id: StrictStr, ball_tool_ref: StrictStr,
                         nx: Annotated[StrictInt,Field(ge=1,le=64)], ny: Annotated[StrictInt,Field(ge=1,le=64)],
                         stepover_mm: PositiveFiniteFloat, max_span_mm: PositiveFiniteFloat,
                         safety_z_mm: PositiveFiniteFloat, document_id: StrictStr, expected_revision: NonNegativeInt,
                         offset: NonNegativeInt=0, limit: Annotated[StrictInt,Field(ge=1,le=100)]=40,
                         model_hash: StrictStr | None=None) -> dict[str,Any]:
        """独立生成小球刀备选段，与前序名义残料界核对；已证、未证与无增益分开。无写出。"""
        return call("read_relief_rest",operation_id=operation_id,ball_tool_ref=ball_tool_ref,nx=nx,ny=ny,
                    stepover_mm=stepover_mm,max_span_mm=max_span_mm,safety_z_mm=safety_z_mm,
                    document_id=document_id,expected_revision=expected_revision,offset=offset,limit=limit,
                    model_hash=model_hash)

    @server.strict_tool
    def read_relief_finish_zones(operation_id: StrictStr, ball_tool_ref: StrictStr, stepover_mm: PositiveFiniteFloat,
                                 max_span_mm: PositiveFiniteFloat, safety_z_mm: PositiveFiniteFloat,
                                 zone: Literal["all","gentle","steep"], grade_threshold: FiniteFloat,
                                 document_id: StrictStr, expected_revision: NonNegativeInt, offset: NonNegativeInt=0,
                                 limit: Annotated[StrictInt,Field(ge=1,le=100)]=40,
                                 model_hash: StrictStr | None=None) -> dict[str,Any]:
        """从声明加工域与原设计网格重新计算球刀名义精加工，按轨迹坡比筛选并核对截面。无写出。"""
        return call("read_relief_finish_zones",operation_id=operation_id,ball_tool_ref=ball_tool_ref,
                    stepover_mm=stepover_mm,max_span_mm=max_span_mm,safety_z_mm=safety_z_mm,zone=zone,
                    grade_threshold=grade_threshold,document_id=document_id,expected_revision=expected_revision,
                    offset=offset,limit=limit,model_hash=model_hash)

    @server.strict_tool
    def read_relief_rough_stock(operation_id: StrictStr, nx: Annotated[StrictInt, Field(ge=1, le=64)],
                                ny: Annotated[StrictInt, Field(ge=1, le=64)], view: Literal["cells","moves"],
                                document_id: StrictStr, expected_revision: NonNegativeInt,
                                offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 40,
                                model_hash: StrictStr | None = None) -> dict[str,Any]:
        """由工艺树中已存纯粗加工配方和当前设计网格试算定高切段及整格残料范围；只读，不授权上机。"""
        return call("read_relief_rough_stock", operation_id=operation_id,nx=nx,ny=ny,view=view,
                    document_id=document_id,expected_revision=expected_revision,offset=offset,
                    limit=limit,model_hash=model_hash)

    @server.strict_tool
    def read_process_review(operation_id: StrictStr, request: dict[str,Any], document_id: StrictStr,
                            expected_revision: NonNegativeInt) -> dict[str,Any]:
        """只读。按稳定工序 ID 读工艺依据；可显式比较备选参数、查看设计影响和当前基线材料帧。不确认、不改工程。"""
        return call("read_process_review",operation_id=operation_id,request=request,
                    document_id=document_id,expected_revision=expected_revision)

    @server.strict_tool
    def read_material_frame(source: dict[str,Any], nx: Annotated[StrictInt,Field(ge=1,le=48)],
                            ny: Annotated[StrictInt,Field(ge=1,le=48)], cursor: NonNegativeInt,
                            reference_z_mm: Annotated[StrictFloat, Field(allow_inf_nan=False)], holders: dict[str,Any], document_id: str,
                            expected_revision: NonNegativeInt, model_hash: StrictStr|None=None) -> dict[str,Any]:
        """复用已声明的二维衔接或球刀精加工试算。逐段看材料高度区间、比较面及显式夹头干涉；无设备输出。"""
        return call("read_material_frame",source=source,nx=nx,ny=ny,cursor=cursor,reference_z_mm=reference_z_mm,
                    holders=holders,document_id=document_id,expected_revision=expected_revision,model_hash=model_hash)

    @server.strict_tool
    def read_process_sequence(operation_ids: list[StrictStr], links: list[dict[str, Any]], document_id: str,
                              expected_revision: NonNegativeInt, offset: NonNegativeInt = 0,
                              limit: Annotated[StrictInt, Field(ge=1, le=100)] = 40,
                              sequence_hash: StrictStr | None = None) -> dict[str, Any]:
        """按树序复核连续的已存钻孔、轮廓、区域工序。每个边界显式声明 from_id、to_id、
        from_tool、to_tool、change_tool 和 clearance_z_mm。换刀仅为名义事件；不确认、写出或控制机床。"""
        return call("read_process_sequence", operation_ids=operation_ids, links=links, document_id=document_id,
                    expected_revision=expected_revision, offset=offset, limit=limit, sequence_hash=sequence_hash)

    @server.strict_tool
    def path_edit_catalog(document_id: str, expected_revision: NonNegativeInt) -> dict[str,Any]:
        """列出工程中的命名模板及人工编辑意图；不生成或确认刀路。"""
        return call("path_edit_catalog",document_id=document_id,expected_revision=expected_revision)

    @server.strict_tool
    def read_path_edit(operation: StrictStr,document_id: str,expected_revision: NonNegativeInt,
                       rest_tool: StrictStr | None = None,offset: NonNegativeInt = 0,
                       limit: Annotated[StrictInt,Field(ge=1,le=100)] = 40) -> dict[str,Any]:
        """从当前设计复算切段；过期人工标注不应用。仅离线分段，无跨段运动。"""
        return call("read_path_edit",operation=operation,rest_tool=rest_tool,document_id=document_id,
                    expected_revision=expected_revision,offset=offset,limit=limit)

    @server.strict_tool
    def preview_path_edit(specification: dict[str,Any],document_id: str,expected_revision: NonNegativeInt) -> dict[str,Any]:
        """仅提议 template/apply/rebind/discard。替换需匹配人工摘要及当前来源；请在桌面复核确认。"""
        return call("preview_path_edit",specification=specification,document_id=document_id,expected_revision=expected_revision)

    @server.strict_tool
    def read_process_tree(document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """按实际顺序读取离线工序的分组、来源、启停、过期原因；不返回历史刀路。"""
        return call("read_process_tree", document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def preview_process_tree(document_id: str, expected_revision: NonNegativeInt, specification: dict[str, Any]) -> dict[str, Any]:
        """提议 group / enable / order / refresh / create_planar。A405 用 create_planar + declared_drill；
        明确列出每个设计点/圆心的 ID、孔径和次序。A406 用 declared_contour：选一个设计原件，
        声明刻线/浅轮廓/到料底、方向、补偿侧和刀具版本；闭环显式提供工件起点参考。A407 用 declared_region，须指定外框、每个保留岛及回开区 ID、策略和刀具版本。均只由桌面确认。"""
        return call("preview_process_tree", document_id=document_id, expected_revision=expected_revision, specification=specification)

    @server.strict_tool
    def read_fixture_setup(document_id: str, expected_revision: NonNegativeInt,
                           points_model_mm: Annotated[list[list[StrictFloat | StrictInt]], Field(max_length=128)] | None = None) -> dict[str, Any]:
        """读取已保存装夹，按模型点列离线核对。不产生路径。"""
        return call("read_fixture_setup", document_id=document_id, expected_revision=expected_revision,
                    points_model_mm=points_model_mm)

    @server.strict_tool
    def preview_fixture_setup(document_id: str, expected_revision: NonNegativeInt, specification: dict[str, Any],
                              points_model_mm: Annotated[list[list[StrictFloat | StrictInt]], Field(max_length=128)] | None = None) -> dict[str, Any]:
        """提议毫米坐标与装夹声明。只有桌面能确认；不会连接设备。"""
        return call("preview_fixture_setup", document_id=document_id, expected_revision=expected_revision,
                    specification=specification, points_model_mm=points_model_mm)

    @server.strict_tool
    def query_process_catalog(document_id: str, expected_revision: NonNegativeInt,
                              kind: Literal["tool", "material"] | None = None, key: StrictStr | None = None,
                              search: StrictStr = "", include_history: StrictBool = False,
                              offset: NonNegativeInt = 0, limit: Annotated[StrictInt, Field(ge=1, le=100)] = 32) -> dict[str, Any]:
        """查询当前工程的版本化声明；未知值不是加工许可。"""
        return call("query_process_catalog", document_id=document_id, expected_revision=expected_revision,
                    kind=kind, key=key, search=search, include_history=include_history, offset=offset, limit=limit)

    @server.strict_tool
    def preview_process_catalog(document_id: str, expected_revision: NonNegativeInt, kind: Literal["tool","material"],
                                key: StrictStr, action: Literal["add","revise","copy","archive"],
                                base_version: Annotated[StrictInt, Field(ge=1, le=99999)] | None = None,
                                value: dict[str, Any] | None = None, new_key: StrictStr | None = None) -> dict[str, Any]:
        """提议工程库变更；仅当前桌面可确认，不更改工序或输出。"""
        return call("preview_process_catalog", document_id=document_id, expected_revision=expected_revision,
                    kind=kind, key=key, action=action, base_version=base_version, value=value, new_key=new_key)

    @server.strict_tool
    def list_artwork_library(document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """只读列出本工作台已由用户确认的会话模板；不搜索磁盘或读取其他工程。"""
        return call("list_artwork_library", document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def preview_artwork_library(entity_ids: Annotated[list[StrictStr], Field(max_length=64)],
                                action: Literal["capture", "insert", "serial", "number_selection", "replace"],
                                specification: dict[str, Any], selection_epoch: NonNegativeInt,
                                document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """候选图样或文字，必须回桌面确认。capture: name/origin_mm；insert: name/position_mm；
        serial 在 insert 上加 step_mm 或 grid(order/span/pitch_mm)，再给 rows 或 sequence；number_selection: template_text 与 rows 或
        sequence；replace: find/replacement。sequence 含 variable/start/increment/count/width。
        变量只做单次字面替换；不接收文件路径、脚本、字体许可确认或设备命令。"""
        return call("preview_artwork_library", entity_ids=entity_ids, action=action, specification=specification,
                    selection_epoch=selection_epoch, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def review_paper_preview(entity_ids: Annotated[list[StrictStr], Field(max_length=1024)],
                             specification: dict[str, Any], selection_epoch: NonNegativeInt,
                             document_id: str, expected_revision: NonNegativeInt) -> dict[str, Any]:
        """只读核对设计纸面。明确 scope(selection 或 visible)、page_size_mm、margins_mm（左上右下）、
        scale_denominator 与 fit。始终提供当前有序选区；不会打印、导出或证明实物尺寸。"""
        return call("review_paper_preview", entity_ids=entity_ids, specification=specification,
                    selection_epoch=selection_epoch, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def review_design_measurement(entity_ids: Annotated[list[StrictStr], Field(min_length=1, max_length=32)],
                                  kind: Literal["coordinate", "distance", "horizontal", "vertical", "length",
                                                "line_angle", "three_point_angle", "arc_sweep", "radius",
                                                "diameter", "bounds", "curve_length_estimate"],
                                  anchors: Annotated[list[StrictStr], Field(max_length=32)],
                                  selection_epoch: NonNegativeInt, document_id: str,
                                  expected_revision: NonNegativeInt) -> dict[str, Any]:
        """从当前有序选区及命名特征点进行临时只读测量，单位毫米或度，不保存标注。"""
        return call("review_design_measurement", entity_ids=entity_ids, kind=kind, anchors=anchors,
                    selection_epoch=selection_epoch, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def list_design_dimensions(document_id: str, expected_revision: NonNegativeInt,
                               offset: NonNegativeInt = 0,
                               limit: Annotated[StrictInt, Field(ge=1, le=32)] = 16) -> dict[str, Any]:
        """分页读取工程标注，包括失联原因。不会按最近位置寻找替代引用。"""
        return call("list_design_dimensions", document_id=document_id, expected_revision=expected_revision,
                    offset=offset, limit=limit)

    @server.strict_tool
    def preview_design_dimension(entity_ids: Annotated[list[StrictStr], Field(max_length=32)],
                                 action: Literal["create", "update", "remove"], specification: dict[str, Any],
                                 selection_epoch: NonNegativeInt, document_id: str,
                                 expected_revision: NonNegativeInt) -> dict[str, Any]:
        """只提议关联标注，须桌面人工确认。create 需要 kind、anchors、placement_mm、decimals、prefix；
        update 用 dimension_id 与三个样式字段，remove 仅传 dimension_id。不可写入实际测量值。"""
        return call("preview_design_dimension", entity_ids=entity_ids, action=action, specification=specification,
                    selection_epoch=selection_epoch, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def preview_design_paint(entity_ids: Annotated[list[StrictStr], Field(min_length=1, max_length=32)],
                             action: Literal["apply", "clear", "front", "back"], selection_epoch: NonNegativeInt,
                             document_id: str, expected_revision: NonNegativeInt,
                             specification: dict[str, Any] | None = None) -> dict[str, Any]:
        """仅提议二维设计显示外观，须选齐所涉及的已有样式组，并由桌面复核。
        apply 明确给出 fill_rgb / stroke_rgb（#RRGGBB；null 分别表示无填色 / 保留 ACI）、
        stroke_visible 布尔和 opacity 整数百分比。clear/front/back 不接受新参数。
        不改变加工域、几何、图层可见性或设备。"""
        return call("preview_design_paint", entity_ids=entity_ids, action=action, specification=specification,
                    selection_epoch=selection_epoch, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def preview_path_text(entity_ids: Annotated[list[StrictStr], Field(min_length=1, max_length=2)],
                          action: Literal["bind", "detach", "outlines"], selection_epoch: NonNegativeInt,
                          document_id: str, expected_revision: NonNegativeInt,
                          layout: dict[str, Any] | None = None) -> dict[str, Any]:
        """只提议。bind 按顺序选文字和基线，明确 distance_mm、offset_mm、alignment
        (start/center/end)、reverse 和 orientation(tangent/upright)。detach 恢复源锚点，
        outlines 只从一个当前关联的文字母版试算独立设计轮廓；这两者不传 layout。
        不写工程、不联系设备、不代替桌面的人工确认和字体授权复核。"""
        return call("preview_path_text", entity_ids=entity_ids, action=action, layout=layout,
                    selection_epoch=selection_epoch, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def preview_editable_text(entity_ids: Annotated[list[StrictStr], Field(max_length=1)],
                              specification: dict[str, Any], selection_epoch: NonNegativeInt,
                              document_id: str, expected_revision: NonNegativeInt, layer: StrictStr | None = None) -> dict[str, Any]:
        """仅试算原生可编辑文字；空选区新建，一个已选文字 ID 原位修改。新建可指定 layer。
        specification 必须明确给出 anchor_mm、text、font_family、fallback_family（不替代时 null）、
        direction（horizontal/vertical）、height_mm、letter_spacing_mm、line_spacing_mm。定位点为首字格左上角，
        间距均为额外毫米。返回本机字体核对及提案，不能远程确认、导出轮廓或加工。"""
        return call("preview_editable_text", entity_ids=entity_ids, specification=specification,
                    selection_epoch=selection_epoch, document_id=document_id, expected_revision=expected_revision, layer=layer)

    @server.strict_tool
    def preview_design_repair(entity_ids: Annotated[list[StrictStr], Field(min_length=1, max_length=32)],
                              specification: dict[str, Any], selection_epoch: NonNegativeInt, document_id: str,
                              expected_revision: NonNegativeInt) -> dict[str, Any]:
        """有序选区二维修整试算，不提交。trim/extend: 边界在前、目标在末，pick_mm 在目标上；
        fillet/chamfer: first_keep_mm、second_keep_mm、trim_inputs 和 radius_mm/distances_mm；
        join: tolerance_mm、allow_bridge、allow_close；offset: distance_mm、side、join，点侧加 pick_mm。
        region_boolean: mode(union/intersection/difference)、subject_ids；其余选中项为工具，始终保留所有输入。
        transform: 选 mode=move/rotate/mirror/shear/scale/rectangular/polar/along，及 keep_original；
        基点/角度/比例/阵列参数详见 docs/a209-transform.md。
        layout: 分组/集合/解组、方向、对齐、等尺寸、均分和有界排版。字段见 docs/a210-design-layout.md。桌面“接回几何修整提案”预览后才可应用。"""
        return call("preview_design_repair",entity_ids=entity_ids,specification=specification,
                    selection_epoch=selection_epoch,document_id=document_id,expected_revision=expected_revision)

    @server.strict_tool
    def preview_node_edit(entity_ids: Annotated[list[StrictStr], Field(min_length=1, max_length=2)],
                          specification: dict[str, Any], selection_epoch: StrictInt,
                          document_id: str, expected_revision: StrictInt) -> dict[str, Any]:
        """在有序选区内提议二维节点编辑，返回桌面接回的预览；不会提交。锚点从 0 编号。
        specification 指明 operation、index。insert 给 t，separate/delete/delete_chord/to_line/align_tangent 无附加字段，
        move 给 point_mm；fuse 给 other_index、可选 point_mm；to_arc 给 sweep_deg；
        to_cubic 给 out_mm 和 in_mm；handle 给 side (in/out)、point_mm；join 给 side、mode (corner/smooth/symmetric)。
        """
        return call("preview_node_edit", entity_ids=entity_ids, specification=specification,
                    selection_epoch=selection_epoch, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def edit_node(entity_id: str, operation: Literal["move", "insert", "delete"], index: StrictInt,
                  document_id: str, expected_revision: StrictInt, point_mm: Position | None = None,
                  preview: StrictBool = False) -> dict[str, Any]:
        """编辑零基编号的多段线节点。插入时 index 为原段起点。"""
        return call("edit_node", entity_id=entity_id, operation=operation, index=index, point_mm=point_mm,
                    document_id=document_id, expected_revision=expected_revision, preview=preview)

    @server.strict_tool
    def break_contour(entity_id: str, point_mm: Position, document_id: str, expected_revision: StrictInt,
                      preview: StrictBool = False) -> dict[str, Any]:
        """在投影到轮廓的点处打断，闭合路径在该处打开。"""
        return call("break_contour", entity_id=entity_id, point_mm=point_mm, document_id=document_id,
                    expected_revision=expected_revision, preview=preview)

    @server.strict_tool
    def explode_contours(entity_ids: list[str], document_id: str, expected_revision: StrictInt,
                         preview: StrictBool = False) -> dict[str, Any]:
        """将多段线拆为解析直线和圆弧，一次提交。"""
        return call("explode_contours", entity_ids=entity_ids, document_id=document_id,
                    expected_revision=expected_revision, preview=preview)

    @server.strict_tool
    def trim_contour(entity_id: str, boundary_ids: list[str], point_mm: Position, document_id: str,
                     expected_revision: StrictInt, preview: StrictBool = False) -> dict[str, Any]:
        """移除拾取点所在的修剪段；原目标标为忽略则所有保留片段仍标为忽略。"""
        return call("trim_contour", entity_id=entity_id, boundary_ids=boundary_ids, point_mm=point_mm,
                    document_id=document_id, expected_revision=expected_revision, preview=preview)

    @server.strict_tool
    def extend_contour(entity_id: str, boundary_ids: list[str], endpoint: Literal["start", "end"],
                       document_id: str, expected_revision: StrictInt, preview: StrictBool = False) -> dict[str, Any]:
        """沿现有轮廓的解析直线或圆弧将指定端点延伸至最近的边界。"""
        return call("extend_contour", entity_id=entity_id, boundary_ids=boundary_ids, endpoint=endpoint,
                    document_id=document_id, expected_revision=expected_revision, preview=preview)

    @server.strict_tool
    def edit_corner(first_id: str, second_id: str, point_mm: Position, document_id: str,
                    expected_revision: StrictInt, radius_mm: StrictFloat | None = None,
                    distances_mm: Position | None = None, preview: StrictBool = False) -> dict[str, Any]:
        """对两条邻接直线或同一多段线的角点做圆角或两边长度倒角。"""
        return call("edit_corner", first_id=first_id, second_id=second_id, point_mm=point_mm,
                    radius_mm=radius_mm, distances_mm=distances_mm, document_id=document_id,
                    expected_revision=expected_revision, preview=preview)

    @server.strict_tool
    def offset_contours(entity_ids: list[str], distance_mm: StrictFloat,
                        side: Literal["inside", "outside", "left", "right", "point"],
                        document_id: str, expected_revision: StrictInt, side_point_mm: Position | None = None,
                        join: Literal["miter", "round"] = "miter", keep_original: StrictBool = True,
                        preview: StrictBool = False) -> dict[str, Any]:
        """沿所选方向偏移解析轮廓。side 为 point 时须提供拾取点。"""
        return call("offset_contours", entity_ids=entity_ids, distance_mm=distance_mm, side=side,
                    side_point_mm=side_point_mm, join=join, keep_original=keep_original, preview=preview,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def boolean_contours(subject_ids: list[str], tool_ids: list[str], operation: Literal["union", "intersection", "difference"],
                         document_id: str, expected_revision: StrictInt, keep_original: StrictBool = True,
                         preview: StrictBool = False) -> dict[str, Any]:
        """对主体和工具闭合轮廓做并、交、差运算，识别嵌套孔洞。"""
        return call("boolean_contours", subject_ids=subject_ids, tool_ids=tool_ids, operation=operation,
                    keep_original=keep_original, preview=preview,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def list_layers(document_id: str) -> dict[str, Any]:
        """读取图层的名称、色号、关闭、冻结和锁定状态。"""
        return call("list_layers", document_id=document_id)

    @server.strict_tool
    def create_layer(name: str, document_id: str, expected_revision: StrictInt, color: StrictInt = 7) -> dict[str, Any]:
        """新建 ACI 图层。"""
        return call("create_layer", name=name, color=color, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def update_layer(name: str, document_id: str, expected_revision: StrictInt, new_name: str | None = None,
                     color: StrictInt | None = None, off: StrictBool | None = None, frozen: StrictBool | None = None,
                     locked: StrictBool | None = None) -> dict[str, Any]:
        """一次修改图层名称、色号、关闭、冻结和锁定状态。"""
        return call("update_layer", name=name, new_name=new_name, color=color, off=off, frozen=frozen, locked=locked,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def delete_layer(name: str, document_id: str, expected_revision: StrictInt) -> dict[str, Any]:
        """删除空的自定义图层。"""
        return call("delete_layer", name=name, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def set_entity_style(entity_ids: list[str], document_id: str, expected_revision: StrictInt,
                         layer: str | None = None, color: StrictInt | None = None) -> dict[str, Any]:
        """改变选定对象的图层或 ACI 色号。256 表示按图层。"""
        return call("set_entity_style", entity_ids=entity_ids, layer=layer, color=color,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def measure_geometry(document_id: str, entity_ids: list[str] | None = None,
                         points_mm: list[Position] | None = None) -> dict[str, Any]:
        """测量两点距离或对象总长度与闭合选区净面积。"""
        return call("measure_geometry", document_id=document_id, entity_ids=entity_ids, points_mm=points_mm)

    @server.strict_tool
    def create_text_outlines(text: str, font_family: str, height_mm: StrictFloat, baseline_mm: Position,
                             document_id: str, expected_revision: StrictInt, layer: str = "0",
                             preview: StrictBool = False, alignment: Literal["left", "center", "right"] = "left",
                             letter_spacing_mm: StrictFloat = 0) -> dict[str, Any]:
        """把本机字体单行文字转换为闭合轮廓，可指定基线锚点及毫米附加字距。"""
        return call("create_text_outlines", text=text, font_family=font_family, height_mm=height_mm,
                    baseline_mm=baseline_mm, layer=layer, preview=preview,
                    alignment=alignment, letter_spacing_mm=letter_spacing_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def create_arc_text_outlines(text: str, font_family: str, height_mm: StrictFloat, arc_entity_id: str,
                                 document_id: str, expected_revision: StrictInt, layer: str = "0",
                                 preview: StrictBool = False, alignment: Literal["left", "center", "right"] = "left",
                                 letter_spacing_mm: StrictFloat = 0, reverse: StrictBool = False) -> dict[str, Any]:
        """沿指定单圆弧布置单行闭合字形轮廓，预览不写入，保留原圆弧。"""
        return call("create_arc_text_outlines", text=text, font_family=font_family, height_mm=height_mm,
                    arc_entity_id=arc_entity_id, document_id=document_id, expected_revision=expected_revision,
                    layer=layer, preview=preview, alignment=alignment, letter_spacing_mm=letter_spacing_mm,
                    reverse=reverse)

    @server.tool(structured_output=True)
    def move_entities(entity_ids: list[str], delta_mm: list[float],
                      document_id: str, expected_revision: int) -> dict[str, Any]:
        """按毫米 X、Y 位移移动指定对象。"""
        return call("move_entities", entity_ids=entity_ids, delta_mm=delta_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def copy_entities(entity_ids: list[str], delta_mm: list[StrictFloat],
                      document_id: str, expected_revision: StrictInt) -> dict[str, Any]:
        """按毫米 X、Y 位移复制指定对象，返回新对象 ID。"""
        return call("copy_entities", entity_ids=entity_ids, delta_mm=delta_mm,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def rotate_entities(entity_ids: list[str], pivot_mm: list[StrictFloat], angle_deg: StrictFloat,
                        document_id: str, expected_revision: StrictInt,
                        keep_original: StrictBool = False) -> dict[str, Any]:
        """绕给定毫米基点旋转，逆时针角度为正。保留原件时返回新对象 ID。"""
        return call("rotate_entities", entity_ids=entity_ids, pivot_mm=pivot_mm, angle_deg=angle_deg,
                    document_id=document_id, expected_revision=expected_revision, keep_original=keep_original)

    @server.strict_tool
    def mirror_entities(entity_ids: list[str], axis_start_mm: list[StrictFloat], axis_end_mm: list[StrictFloat],
                        document_id: str, expected_revision: StrictInt,
                        keep_original: StrictBool = False) -> dict[str, Any]:
        """沿两个毫米坐标定义的轴线镜像。保留原件时返回新对象 ID。"""
        return call("mirror_entities", entity_ids=entity_ids, axis_start_mm=axis_start_mm, axis_end_mm=axis_end_mm,
                    document_id=document_id, expected_revision=expected_revision, keep_original=keep_original)

    @server.strict_tool
    def scale_entities(entity_ids: list[str], pivot_mm: list[StrictFloat], factor: StrictFloat,
                       document_id: str, expected_revision: StrictInt,
                       keep_original: StrictBool = False) -> dict[str, Any]:
        """绕给定毫米基点等比缩放。factor 是正倍率，例如 2 表示 200%。"""
        return call("scale_entities", entity_ids=entity_ids, pivot_mm=pivot_mm, factor=factor,
                    document_id=document_id, expected_revision=expected_revision, keep_original=keep_original)

    @server.strict_tool
    def snap_point(document_id: str, point_mm: list[StrictFloat], tolerance_mm: StrictFloat,
                   kinds: list[SnapKind] | None = None) -> dict[str, Any]:
        """查询毫米容差内的端点、中点、圆心，或通过 kinds 指定交点。"""
        return call("snap_point", document_id=document_id, point_mm=point_mm, tolerance_mm=tolerance_mm, kinds=kinds)

    @server.strict_tool
    def align_entities(document_id: str, expected_revision: StrictInt, entity_ids: list[str],
                       reference_id: str, mode: AlignMode, as_group: StrictBool = False) -> dict[str, Any]:
        """按选区中的固定基准对齐其他对象，返回实际移动的对象 ID。"""
        return call("align_entities", document_id=document_id, expected_revision=expected_revision,
                    entity_ids=entity_ids, reference_id=reference_id, mode=mode, as_group=as_group)

    @server.strict_tool
    def array_rectangular(document_id: str, expected_revision: StrictInt, entity_ids: list[str],
                          rows: StrictInt, columns: StrictInt, step_x_mm: StrictFloat,
                          step_y_mm: StrictFloat, spacing_mode: Literal["step", "gap"] = "step") -> dict[str, Any]:
        """行列包含原件。step 模式使用有符号步距，gap 模式使用非负净间隙。"""
        return call("array_rectangular", document_id=document_id, expected_revision=expected_revision,
                    entity_ids=entity_ids, rows=rows, columns=columns, step_x_mm=step_x_mm, step_y_mm=step_y_mm,
                    spacing_mode=spacing_mode)

    @server.strict_tool
    def array_polar(entity_ids: list[str], center_mm: Position, count: StrictInt,
                    document_id: str, expected_revision: StrictInt, sweep_deg: StrictFloat = 360,
                    rotate_items: StrictBool = True) -> dict[str, Any]:
        """创建环形阵列。数量包含原件，整圈的首尾位置不重复。"""
        return call("array_polar", entity_ids=entity_ids, center_mm=center_mm, count=count,
                    sweep_deg=sweep_deg, rotate_items=rotate_items,
                    document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def distribute_entities(entity_ids: list[str], axis: Literal["x", "y"],
                            document_id: str, expected_revision: StrictInt) -> dict[str, Any]:
        """固定两端对象，按边缘净间隙均匀分布中间对象。"""
        return call("distribute_entities", entity_ids=entity_ids, axis=axis, document_id=document_id,
                    expected_revision=expected_revision)

    @server.strict_tool
    def check_layout_frame(document_id: str, minimum_mm: Position, maximum_mm: Position,
                           entity_ids: list[str] | None = None) -> dict[str, Any]:
        """按工件框的两个角核对轮廓外框，返回越界对象。"""
        return call("check_layout_frame", document_id=document_id, minimum_mm=minimum_mm, maximum_mm=maximum_mm,
                    entity_ids=entity_ids)

    @server.tool(structured_output=True)
    def undo(document_id: str, expected_revision: int) -> dict[str, Any]:
        """撤销活动工程的上一次几何编辑。"""
        return call("undo", document_id=document_id, expected_revision=expected_revision)

    @server.tool(structured_output=True)
    def redo(document_id: str, expected_revision: int) -> dict[str, Any]:
        """重做活动工程已撤销的几何编辑。"""
        return call("redo", document_id=document_id, expected_revision=expected_revision)

    @server.tool(structured_output=True)
    def save_project_as(path: str, document_id: str, expected_revision: int) -> dict[str, Any]:
        """把活动工程写到项目中新建的 .cad.json 文件，保留对象 ID。"""
        return call("save_project_as", path=path, document_id=document_id, expected_revision=expected_revision)

    @server.strict_tool
    def start_image_trace(path: str, document_id: str, expected_revision: NonNegativeInt,
                          settings: TraceSettingsInput | None = None) -> dict[str, Any]:
        """在活动桌面中异步描线工作区图片。ROI 是原图的 [左, 上, 右, 下] 像素边界。
        标定使用原图的 p0_px、p1_px 和实际 length_mm。返回 job_id，用于查询复核状态。
        """
        options = settings.model_dump(exclude_unset=True) if settings is not None else None
        return call("start_image_trace", path=path, document_id=document_id,
                    expected_revision=expected_revision, settings=options)

    @server.strict_tool
    def get_image_trace(job_id: str, offset: NonNegativeInt = 0,
                        limit: Annotated[StrictInt, Field(ge=1, le=500)] = 100) -> dict[str, Any]:
        """查询与桌面共享的描线作业、标定及复核提示，按零基偏移量返回路径。"""
        return call("get_image_trace", job_id=job_id, offset=offset, limit=limit)

    @server.strict_tool
    def apply_image_trace(job_id: str, document_id: str, expected_revision: NonNegativeInt,
                          expected_review_revision: NonNegativeInt,
                          role_overrides: dict[str, Literal["body", "annotation", "ignored"]] | None = None,
                          confirm_issues: StrictBool = False) -> dict[str, Any]:
        """准备已标定的实际几何供桌面复核。按路径 ID 建议设计主体、标注或忽略。
        只生成预览；confirm_issues 不代表人工确认。必须由用户在本机确认后才写入设计图。
        """
        return call("apply_image_trace", job_id=job_id, document_id=document_id, expected_revision=expected_revision,
                    expected_review_revision=expected_review_revision, role_overrides=role_overrides,
                    confirm_issues=confirm_issues)

    @server.strict_tool
    def review_file_exchange(document_id: StrictStr, expected_revision: NonNegativeInt,
                             layer_names: list[StrictStr] | None = None) -> dict[str, Any]:
        """只读查询文件格式实际读写范围、毫米依据、当前整图或选层的 R12 损失；不读或写用户文件。"""
        return call("review_file_exchange", document_id=document_id, expected_revision=expected_revision,
                    layer_names=layer_names)

    @server.strict_tool
    def export_dxf(path: str, document_id: str, expected_revision: StrictInt,
                   layer_names: list[str] | None = None, expected_exchange_review: StrictStr | None = None) -> dict[str, Any]:
        """将活动工程导出为新的毫米 R12 DXF。先用 review_file_exchange 核对损失；可用返回的 review_key 绑定本次整图/选层范围。"""
        return call("export_dxf", path=path, document_id=document_id, expected_revision=expected_revision,
                    layer_names=layer_names, expected_exchange_review=expected_exchange_review)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    args = parser.parse_args()
    application = QCoreApplication([])
    make_server(args.workspace.resolve()).run(transport="stdio")
    application.quit()


if __name__ == "__main__":
    main()

