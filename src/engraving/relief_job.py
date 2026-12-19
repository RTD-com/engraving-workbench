"""Revision-independent definitions for saved S20 relief recipes."""

from dataclasses import dataclass
from hashlib import sha256
import json
import re

from . import cam, relief_finishing, relief_keepout, relief_process, relief_rough_ball, relief_two_tools
from .document import KeepoutReliefOperation, LReliefOperation, PROJECT_UNITS, RoughBallReliefOperation, TwoToolReliefOperation
from .height_grid import HeightGrid

KIND = "relief_process"
L_KIND = "relief_process_l_boundary"
KEEP_OUT_KIND = "relief_process_rectangular_keepout"
TWO_TOOL_KIND = "relief_process_two_tools"
ROUGH_BALL_KIND = "relief_process_rough_ball_finish"
PLANAR = "planar"
SAVED_SCOPE = "offline_saved_relief_process_preview"
L_SAVED_SCOPE = "offline_saved_relief_l_boundary_process_preview"
KEEP_OUT_SAVED_SCOPE = "offline_saved_relief_rectangular_keepout_process_preview"
TWO_TOOL_SAVED_SCOPE = "offline_saved_relief_two_tool_review"
ROUGH_BALL_SAVED_SCOPE = "offline_saved_relief_flat_rough_ball_finish_review"
ROUGH_BALL_REFRESH_SCOPE = "offline_saved_relief_flat_rough_ball_finish_refresh_review"
REFRESH_SCOPE = "offline_saved_relief_refresh"
L_REFRESH_SCOPE = "offline_saved_relief_l_boundary_refresh"
KEEP_OUT_REFRESH_SCOPE = "offline_saved_relief_rectangular_keepout_refresh"
TWO_TOOL_REFRESH_SCOPE = "offline_saved_relief_two_tool_refresh_review"


@dataclass(frozen=True, slots=True)
class SavedReliefSnapshot:
    preview: relief_process.ProcessSnapshot
    operation_id: str
    plan_hash: str
    scope: str = SAVED_SCOPE

    @property
    def steps(self):
        return self.preview.steps

    def page(self, offset: int, limit: int) -> dict:
        return self.preview.page(offset, limit) | {
            "scope": self.scope, "operation_id": self.operation_id,
            "preview_plan_hash": self.preview.plan_hash, "plan_hash": self.plan_hash,
        }


@dataclass(frozen=True, slots=True)
class SavedTwoToolReliefSnapshot:
    preview: relief_two_tools.TwoToolPreview
    operation_id: str
    plan_hash: str

    def page(self, phase, offset, limit):
        return self.preview.page(phase, offset, limit) | {
            "scope": TWO_TOOL_SAVED_SCOPE, "operation_id": self.operation_id, "review_only": True,
            "preview_plan_hash": self.preview.plan_hash, "plan_hash": self.plan_hash,
        }


@dataclass(frozen=True, slots=True)
class SavedRoughBallReliefSnapshot:
    preview: relief_rough_ball.RoughBallReview
    operation_id: str
    plan_hash: str
    scope: str = ROUGH_BALL_SAVED_SCOPE

    def page(self, phase, offset, limit):
        page = self.preview.page(phase, offset, limit)
        self.preview.require_page(page, phase, offset, limit)
        return page | {"scope": self.scope, "operation_id": self.operation_id, "review_only": True,
                       "preview_plan_hash": self.preview.plan_hash, "plan_hash": self.plan_hash}


def two_tool_refresh_page(preview, operation_id, refresh_hash, phase, offset, limit):
    return preview.page(phase, offset, limit) | {
        "scope": TWO_TOOL_REFRESH_SCOPE, "operation_id": operation_id, "review_only": True,
        "plan_hash": refresh_hash,
    }


def require_grid_id(grid_id: str) -> None:
    if type(grid_id) is not str or re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", grid_id) is None:
        raise ValueError("浮雕工序需要一个有效的高度网格 ID。")


def normalized_settings(spec) -> dict:
    setup, stages = relief_process.parameters(spec)
    return {"setup": setup, "connection": relief_process.CONNECTION, "stages": [stage.report() for stage in stages]}


def settings_json(spec) -> str:
    return json.dumps(normalized_settings(spec), sort_keys=True, allow_nan=False)


def normalized_two_tool_settings(spec) -> dict:
    stock, material, rows = relief_two_tools.parameters(spec)
    return {"stock_id": stock, "material_id": material,
            "phases": [{"setup": setup, "stage": stage.report()} for setup, stage in rows]}


def two_tool_settings_json(spec) -> str:
    return json.dumps(normalized_two_tool_settings(spec), sort_keys=True, allow_nan=False)


def normalized_rough_ball_settings(spec) -> dict:
    stock, material, phases = relief_rough_ball.parameters(spec)
    return {"stock_id": stock, "material_id": material,
            "phases": [{"setup": setup, "stage": stage.report()} for setup, stage in phases]}


def rough_ball_settings_json(spec) -> str:
    return json.dumps(normalized_rough_ball_settings(spec), sort_keys=True, allow_nan=False)


def normalize_l_corner(settings, corner) -> tuple[float, float, float, float]:
    return tuple(relief_finishing.corner_parameters(settings["setup"], corner))


def normalize_keepout(settings, bounds) -> tuple[float, float, float, float]:
    return tuple(relief_keepout.parameters(settings["setup"], bounds))


def kind_of(operation):
    if isinstance(operation, RoughBallReliefOperation):
        return ROUGH_BALL_KIND
    if isinstance(operation, TwoToolReliefOperation):
        return TWO_TOOL_KIND
    if isinstance(operation, KeepoutReliefOperation):
        return KEEP_OUT_KIND
    return L_KIND if isinstance(operation, LReliefOperation) else KIND


def source_hash(grid: HeightGrid) -> str:
    # Display metadata is intentionally not a saved recipe dependency.
    return cam.canonical_digest({
        "schema": 1, "units": PROJECT_UNITS, "grid_id": grid.id, "size": [grid.nx, grid.ny],
        "origin_xy_mm": grid.origin_xy_mm, "pitch_xy_mm": grid.pitch_xy_mm,
        "z_basis": grid.z_basis, "z_datum_mm": grid.z_datum_mm,
        "elevations_sha256": sha256(grid.elevations).hexdigest(),
    })


def dependency_hash(grid_id: str, settings: dict) -> str:
    return cam.canonical_digest({"schema": 1, "kind": KIND, "grid_id": grid_id, "parameters": settings})


def l_dependency_hash(grid_id: str, settings: dict, corner: tuple[float, float, float, float]) -> str:
    return cam.canonical_digest({"schema": 1, "kind": L_KIND, "grid_id": grid_id, "parameters": settings,
                                 "corner_cutout_work_mm": corner})


def keepout_dependency_hash(grid_id: str, settings: dict, bounds: tuple[float, float, float, float]) -> str:
    return cam.canonical_digest({"schema": 1, "kind": KEEP_OUT_KIND, "grid_id": grid_id, "parameters": settings,
                                 "keepout_work_mm": bounds})


def two_tool_dependency_hash(grid_id: str, settings: dict) -> str:
    return cam.canonical_digest({"schema": 1, "kind": TWO_TOOL_KIND, "grid_id": grid_id, "parameters": settings})


def rough_ball_dependency_hash(grid_id: str, settings: dict) -> str:
    return cam.canonical_digest({"schema": 1, "kind": ROUGH_BALL_KIND, "grid_id": grid_id, "parameters": settings})


def saved_plan_identity(operation, preview_plan_hash: str, scope: str) -> str:
    return cam.canonical_digest({"scope": scope, "operation_id": operation.id,
                                 "source_hash": operation.source_hash, "dependency_hash": operation.dependency_hash,
                                 "preview_plan_hash": preview_plan_hash})


def refresh_identity(operation, updated, document_id: str, revision: int, preview_plan_hash: str, scope: str) -> str:
    return cam.canonical_digest({
        "scope": scope, "operation_id": operation.id,
        "document_id": document_id, "revision": revision, "prior_source_hash": operation.source_hash,
        "prior_dependency_hash": operation.dependency_hash, "source_hash": updated.source_hash,
        "dependency_hash": updated.dependency_hash, "preview_plan_hash": preview_plan_hash,
    })
