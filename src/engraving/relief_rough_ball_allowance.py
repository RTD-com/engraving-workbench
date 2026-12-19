"""Local nominal coarse-after height certificates for selected actual v20 ball cuts."""

from dataclasses import dataclass
from fractions import Fraction as F
import json
from math import isfinite

from . import cam, relief_finishing, relief_rough_ball_playback
from .document import WorkbenchError

SCOPE = "offline_saved_rough_ball_selected_cut_allowance"
MAX_ACTIONS = 8
_MAX_DEPTH = 8
_DENOMINATOR = 1 << _MAX_DEPTH
_MAX_NODES = 192
_MAX_CHECKS = 60_000
_MAX_LEAVES = 128
_MAX_PROOF_BYTES = 160 * 1024


def arguments(indices, allowance):
    if (type(indices) is not list or not 1 <= len(indices) <= MAX_ACTIONS
            or any(type(i) is not int or i < 0 for i in indices) or len(set(indices)) != len(indices)):
        raise WorkbenchError("INVALID_ARGUMENT", f"须明确给出 1 至 {MAX_ACTIONS} 个不同的精相动作号。")
    try:
        if type(allowance) not in (int, float) or not isfinite(allowance) or float(allowance) != allowance or allowance < 0:
            raise ValueError
    except (ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_ARGUMENT", "须给有限、准确可表示且非负的名义垂直余量上限（毫米）。") from error
    return tuple(indices), F(allowance)


def _exact(value):
    # A clipped trajectory parameter is generally not dyadic. JSON integers
    # are decimal strings so no consumer can silently round a witness.
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


@dataclass(frozen=True, slots=True)
class _Cut:
    index: int
    layer: int
    a: tuple[F, F, F]
    b: tuple[F, F, F]


@dataclass(frozen=True, slots=True)
class _Sweep:
    cut: _Cut
    t0: F
    t1: F
    left: F
    right: F

    def witness(self, source_indices):
        return {"action_index": self.cut.index, "layer_index": self.cut.layer,
                "source_s19_action_index": source_indices[self.cut.index],
                "start_work_xyz_mm": list(map(float, self.cut.a)), "end_work_xyz_mm": list(map(float, self.cut.b)),
                "clip_t": [_exact(self.t0), _exact(self.t1)]}


def _cuts(layers):
    return tuple(_Cut(i, layer.layer.layer_index, a, b) for layer in layers
                 for i, (motion, a, b) in enumerate(layer.motions, layer.layer.first_step_index) if motion == "cut")


def _at_depth(cut, height):
    """Exact closed parametric subset of a finite linear-Z cut at or below height."""
    az, bz = cut.a[2], cut.b[2]
    if min(az, bz) > height:
        return None
    start, end = F(0), F(1)
    if az > height:
        start = (height-az)/(bz-az)
    elif bz > height:
        end = (height-az)/(bz-az)
    dx = cut.b[0]-cut.a[0]
    left, right = sorted((cut.a[0]+start*dx, cut.a[0]+end*dx))
    return _Sweep(cut, start, end, left, right)


def _contains_box(box, sweep, rr):
    left, low, right, high = box
    far_x = max(abs(x-min(sweep.right, max(sweep.left, x))) for x in (left, right))
    cy = sweep.cut.a[1]
    far_y = max(abs(low-cy), abs(high-cy))
    # The finite segment and circle form a convex capsule. This is an
    # exact four-corner maximum, not a sample grid or infinite-line test.
    return far_x*far_x+far_y*far_y <= rr


class _Unknown(Exception):
    pass


@dataclass(slots=True)
class _Budget:
    checks: int = 0
    leaves: int = 0
    bytes: int = 0

    def prove(self, rectangle, sweeps, radius):
        nodes = 0
        rr = radius*radius

        def visit(box, indices, available, level):
            nonlocal nodes
            if nodes >= _MAX_NODES:
                raise _Unknown("PROOF_NODE_LIMIT")
            nodes += 1
            x0, y0, x1, y1 = box
            intersecting = []
            for sweep in available:
                if self.checks >= _MAX_CHECKS:
                    raise _Unknown("PROOF_CHECK_LIMIT")
                self.checks += 1
                cy = sweep.cut.a[1]
                if x0 > sweep.right+radius or x1 < sweep.left-radius or y0 > cy+radius or y1 < cy-radius:
                    continue
                if _contains_box(box, sweep, rr):
                    return [(indices, sweep)]
                intersecting.append(sweep)
            if not intersecting:
                raise _Unknown("NO_ROUGH_SWEEP_BOUND_AT_REQUIRED_Z")
            if level >= _MAX_DEPTH:
                raise _Unknown("PROOF_SUBDIVISION_LIMIT")
            u0, v0, u1, v1 = indices
            if x1-x0 >= y1-y0:
                t, m = (x0+x1)/2, (u0+u1)//2
                parts = (((x0, y0, t, y1), (u0, v0, m, v1)), ((t, y0, x1, y1), (m, v0, u1, v1)))
            else:
                t, m = (y0+y1)/2, (v0+v1)//2
                parts = (((x0, y0, x1, t), (u0, v0, u1, m)), ((x0, t, x1, y1), (u0, m, u1, v1)))
            first, second = (visit(child, subgrid, intersecting, level+1) for child, subgrid in parts)
            proof = first + second
            if len(proof)+self.leaves > _MAX_LEAVES:
                raise _Unknown("PROOF_LEAF_LIMIT")
            return proof

        try:
            if not sweeps:
                raise _Unknown("NO_ROUGH_CUT_AT_REQUIRED_Z")
            if self.leaves >= _MAX_LEAVES:
                raise _Unknown("PROOF_LEAF_LIMIT")
            proof = visit(rectangle, (0, 0, _DENOMINATOR, _DENOMINATOR), sweeps, 0)
            return nodes, proof, None
        except _Unknown as error:
            # Incomplete tiling yields no certified partial leaves.
            return nodes, (), str(error)


def _row(cut, rough_cuts, operands, source_indices, stock, cap, budget):
    flat_radius, ball_radius = operands.radii
    low_x, high_x = sorted((cut.a[0], cut.b[0]))
    y = cut.a[1]
    box = (low_x-ball_radius, y-ball_radius, high_x+ball_radius, y+ball_radius)
    if not (stock[0] <= box[0] < box[2] <= stock[2] and stock[1] <= box[1] < box[3] <= stock[3]):
        raise WorkbenchError("INVALID_RELIEF_PLAYBACK_PATH", "球刀真实切段的整个二维包围框超出声明毛坯。")
    tip = min(cut.a[2], cut.b[2])
    level = min(F(0), tip+cap)
    output = {"finish_action": {"action_index": cut.index, "layer_index": cut.layer, "source_s19_action_index": cut.index,
                                "start_work_xyz_mm": list(map(float, cut.a)), "end_work_xyz_mm": list(map(float, cut.b))},
              "ball_sweep_bounds_work_xy_mm_exact": list(map(_exact, box)),
              "lowest_ball_tip_mm": float(tip), "required_rough_surface_z_mm_exact": _exact(level),
              "certified_nominal_vertical_allowance_upper_mm": None, "reason": None,
              "proof": None, "nodes_visited": 0}
    if level == 0:
        # This follows purely from the untouched stock top. Label it
        # separately so it never counts as cross-tool evidence.
        return output | {"status": "proven_original_stock_bound",
                         "certified_nominal_vertical_allowance_upper_mm": relief_finishing._up(-tip)}
    sweeps = tuple(path for rough in rough_cuts if (path := _at_depth(rough, level)) is not None)
    nodes, leaves, reason = budget.prove(box, sweeps, flat_radius)
    if reason is not None:
        return output | {"status": "unknown", "reason": reason, "nodes_visited": nodes}
    witnesses = {sweep.cut.index: sweep for _, sweep in leaves}
    proof = {"dyadic_denominator": _DENOMINATOR,
             "leaves": [{"dyadic_bounds": list(area), "rough_action_index": sweep.cut.index} for area, sweep in leaves],
             "rough_witnesses": [witnesses[i].witness(source_indices) for i in sorted(witnesses)]}
    size = len(json.dumps(proof, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    if budget.bytes + size > _MAX_PROOF_BYTES:
        return output | {"status": "unknown", "reason": "PROOF_REPORT_LIMIT", "nodes_visited": nodes}
    budget.bytes += size
    budget.leaves += len(leaves)
    return output | {"status": "proven_nominal_rough_bound", "proof": proof, "nodes_visited": nodes,
                     "certified_nominal_vertical_allowance_upper_mm": relief_finishing._up(level-tip)}


def build(saved, finish_indices, cap):
    checked = relief_rough_ball_playback.validate_source_actions(saved)
    rough, finish = saved.preview.operands
    rough_cuts = _cuts(checked.layers[0])
    finish_cuts = {cut.index: cut for cut in _cuts(checked.layers[1])}
    if any(i not in finish_cuts for i in finish_indices):
        raise WorkbenchError("INVALID_ARGUMENT", "只接受实际球刀精相切段动作号，不接受进退、空移或其它工序。")
    spec = finish.source.parameters
    if cap > F(spec["stock_thickness_mm"]):
        raise WorkbenchError("INVALID_ARGUMENT", "名义垂直余量上限不可超过当前声明毛坯厚度。")
    budget = _Budget()
    stock = tuple(map(F, checked.bounds))
    results = [_row(finish_cuts[i], rough_cuts, checked, rough.source_indices, stock, cap, budget) for i in finish_indices]
    preview = saved.preview
    report = {"scope": SCOPE, "schema_version": 1, "units": "mm", "document_id": finish.source.document_id,
              "revision": finish.source.revision, "operation_id": saved.operation_id, "grid_id": finish.source.grid_id,
              "stock_id": preview.stock_id, "material_id": preview.material_id, "work_frame": spec["frame"],
              "stock_bounds_work_mm": list(checked.bounds), "stock_thickness_mm": spec["stock_thickness_mm"],
              "source_plan_hash": saved.plan_hash, "preview_plan_hash": preview.plan_hash,
              "rough_phase_hash": rough.phase_hash, "finish_phase_hash": finish.phase_hash,
              "rough_tool": rough.source.parameters["tool"], "finish_tool": spec["tool"],
              "finish_action_indices": list(finish_indices), "max_nominal_vertical_allowance_mm": float(cap),
              "proof_basis": "closed_ball_sweep_box_and_clipped_nominal_flat_rough_cuts",
              "checks": budget.checks, "results": results, "review_only": True,
              "stock_transition_verified": False, "coverage_verified": False, "physical_verified": False,
              "inter_phase_connection": None, "tool_change_planned": False, "machine_ready": False,
              "supports_save": False, "supports_export": False, "writes_files": False, "can_write_eng": False}
    return report | {"evidence_hash": cam.canonical_digest(report)}
