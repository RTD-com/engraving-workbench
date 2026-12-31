"""One explicit design-datum declaration on an already-present native grid."""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256

from . import cam
from .document import Document, Drawing, ReliefOperation
from .height_grid import DESIGN_Z, HeightGrid

SCOPE = "design_height_grid_datum_declaration"
PREVIEW_SECONDS = 300


@dataclass(frozen=True, slots=True)
class Ticket:
    document: Document
    drawing: Drawing
    revision: int
    grid: HeightGrid
    preview_id: str
    plan_hash: str
    basis: str
    new_datum_mm: float
    expires_at: float
    desktop_review: bool

    def current(self, document: Document, now: float) -> bool:
        return (document is self.document and document.drawing is self.drawing
                and document.revision == self.revision and now < self.expires_at)


def _digest(raw: bytes | None):
    return None if raw is None else sha256(raw).hexdigest()


def design_datum(basis, value):
    return {"z_basis": basis, "z_datum_mm": value}


def source_record(summary):
    # The editable sample buffer and the original image are distinct evidence.
    # No path lookup, re-import or source inference for older grids.
    return {"origin": summary.get("design_origin"), "pixel_mapping": summary.get("image_mapping")}


def preview(document, grid, preview_id, datum_mm, basis, desktop_review=False):
    """Freeze current dimensions and bytes without resampling or copying sample arrays."""
    before = design_datum(grid.z_basis, grid.z_datum_mm)
    after = design_datum(DESIGN_Z, datum_mm)
    changes = before != after
    if not changes:
        after = before.copy()
    summary = grid.summary() | grid.source_identity_fields()
    sampling = {key: summary[key] for key in ("nx", "ny", "sample_count", "origin_xy_mm", "pitch_xy_mm",
                                              "last_xy_mm", "z_range_mm", "color_layout", "color_marker_raw")}
    coordinates = {"before": sampling, "after": deepcopy(sampling),
                   "elevations_sha256": _digest(grid.elevations), "color_triplets_sha256": _digest(grid.color_triplets)}
    dependent = [op.id for op in document.drawing.cam_operations
                 if isinstance(op, ReliefOperation) and op.grid_id == grid.id]
    identity = {"schema_version": 1, "scope": SCOPE, "units": "mm",
                "document_id": document.id, "revision": document.revision, "grid_id": grid.id,
                "grid_name": grid.name, "preview_id": preview_id, "basis": basis,
                "source_record": source_record(summary), "desktop_confirmation_required": desktop_review,
                "design_datum_before": before, "design_datum_after": after, "unchanged_sampling": coordinates,
                "dependent_relief_operation_ids": dependent, "would_change": changes}
    return identity | {"plan_hash": cam.canonical_digest(identity), "expires_in_seconds": PREVIEW_SECONDS,
                       "sample_values_changed": False, "work_zero_changed": False, "motion_generated": False,
                       "writes_files": False, "basis_recorded_in_project": False,
                       "meaning": "只声明原始设计坐标的 Z 基准；不平移、归零或缩放样点。"
                                  "工件 Z=0 仍须独立声明料顶的设计高度，不由此基准决定。"
                                  "依据是本次调用者声明，不是来源或设备认证；工程只保存设计基准类型及数值。"}
