"""Bounded exact partition certificates of nominal planar cut footprints."""

from dataclasses import dataclass
from fractions import Fraction as F
import json
from math import isfinite

from . import cam, planar_playback as planar
from .document import WorkbenchError

SCOPE = "offline_saved_planar_cell_union"
REGION_SCOPE = "offline_engraving_region_cell_union"
MAX_CELLS = 8
MAX_SPLITS = 8
DYADIC_DENOMINATOR = 1 << MAX_SPLITS
MAX_NODES_PER_CELL = 127
MAX_CUT_CHECKS = 150_000
MAX_REPORT_BYTES = 160 * 1024


def request_cells(raw):
    return planar.probe_cells(raw, max_count=MAX_CELLS)


def request_depth(raw):
    try:
        if type(raw) not in (int, float) or not isfinite(raw) or raw >= 0 or float(raw) != raw:
            raise ValueError
        return F(raw)
    except (ValueError, OverflowError) as error:
        raise WorkbenchError("INVALID_ARGUMENT", "目标 Z 需要明确的、有限可表示且低于料顶的工件毫米值。") from error


@dataclass(frozen=True, slots=True)
class Sweep:
    move: planar._Move
    bounds: planar.Box

    def witness(self):
        return {"action_index": self.move.index, "layer_index": self.move.step.path_ref[0],
                "path_ref": list(self.move.step.path_ref), "start_work_xyz_mm": list(self.move.step.start),
                "end_work_xyz_mm": list(self.move.step.end)}


@dataclass(frozen=True, slots=True)
class PartitionJob:
    cells: tuple[tuple[float, float, float, float], ...]
    boxes: tuple[planar.Box, ...]
    sweeps: tuple[Sweep, ...]
    radius: F
    target: F


def prepare(source: planar.Source, cells, target, *, saved=True):
    corners, cuts, radius, bottom = planar._validated_cell_cuts(source, cells, saved=saved)
    if target < bottom:
        raise WorkbenchError("INVALID_ARGUMENT", "目标 Z 不得低于声明的毛坯底面。")
    sweeps = tuple(Sweep(m, (m.box[0]-radius, m.box[1]-radius, m.box[2]+radius, m.box[3]+radius))
                   for layer in cuts for m in layer if m.a[2] <= target)
    boxes = tuple((*vertices[0], *vertices[-1]) for vertices in corners)
    return PartitionJob(cells, boxes, sweeps, radius, target)


class _Unknown(Exception):
    pass


@dataclass(slots=True)
class _Work:
    checks: int = 0

    def search(self, rectangle, sweeps, radius):
        nodes = 0
        squared = radius * radius

        def visit(box, grid, level, possible):
            nonlocal nodes
            if nodes >= MAX_NODES_PER_CELL:
                raise _Unknown("NODE_LIMIT")
            nodes += 1
            x0, y0, x1, y1 = box
            vertices = ((x0, y0), (x0, y1), (x1, y0), (x1, y1))
            overlapping = []
            for sweep in possible:  # Deterministic original S14 action order.
                if self.checks >= MAX_CUT_CHECKS:
                    raise _Unknown("CHECK_LIMIT")
                self.checks += 1
                a, b, c, d = sweep.bounds
                if x0 > c or x1 < a or y0 > d or y1 < b:
                    continue
                if planar._cut_contains_cell(sweep.move, vertices, radius, squared):
                    return [{"dyadic_bounds": list(grid), "witness": sweep.witness()}]
                overlapping.append(sweep)
            if not overlapping:
                raise _Unknown("NO_OVERLAPPING_CUT_BOUNDS")
            if level >= MAX_SPLITS:
                raise _Unknown("SUBDIVISION_LIMIT")
            u0, v0, u1, v1 = grid
            if x1-x0 >= y1-y0:
                t, s = (x0 + x1)/2, (u0 + u1)//2
                left = visit((x0, y0, t, y1), (u0, v0, s, v1), level+1, overlapping)
                right = visit((t, y0, x1, y1), (s, v0, u1, v1), level+1, overlapping)
            else:
                t, s = (y0 + y1)/2, (v0 + v1)//2
                left = visit((x0, y0, x1, t), (u0, v0, u1, s), level+1, overlapping)
                right = visit((x0, t, x1, y1), (u0, s, u1, v1), level+1, overlapping)
            return left + right  # Only returned when BOTH closed halves are fully covered.

        if not sweeps:
            return nodes, (), "NO_CUT_AT_TARGET_DEPTH"
        try:
            leaves = visit(rectangle, (0, 0, DYADIC_DENOMINATOR, DYADIC_DENOMINATOR), 0, sweeps)
        except _Unknown as undecided:
            return nodes, (), str(undecided)
        return nodes, leaves, None


def _dyadic(value):
    # Inputs are the exact binary64 values; decimal numerator is a string so
    # a client with fixed-width JSON numbers need not round the integer.
    return {"numerator": str(value.numerator), "power_of_two_denominator": value.denominator.bit_length()-1}


def certify(job: PartitionJob):
    work = _Work()
    rows = []
    for index, (cell, box) in enumerate(zip(job.cells, job.boxes, strict=True)):
        nodes, leaves, reason = work.search(box, job.sweeps, job.radius)
        rows.append({
            "index": index, "bounds_work_xy_mm": list(cell), "root_bounds_dyadic": [_dyadic(v) for v in box],
            "status": "unknown" if reason else "proven_nominal", "unknown_reason": reason,
            "nodes_visited": nodes, "leaves": list(leaves),
        })
    return {
        "target_z_mm": float(job.target), "target_z_dyadic": _dyadic(job.target), "dyadic_denominator": DYADIC_DENOMINATOR,
        "cell_count": len(rows), "eligible_cut_count": len(job.sweeps), "candidate_cut_checks": work.checks,
        "limits": {"max_cells": MAX_CELLS, "max_splits": MAX_SPLITS, "max_nodes_per_cell": MAX_NODES_PER_CELL,
                   "max_candidate_cut_checks": MAX_CUT_CHECKS, "max_report_bytes": MAX_REPORT_BYTES},
        "cells": rows,
    }


def bind_report(result):
    """Apply the same digest/byte guard to both saved and temporary certificates."""
    response = result | {"union_probe_hash": cam.canonical_digest(result)}
    encoded = json.dumps(response, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_REPORT_BYTES:
        raise WorkbenchError("PLANAR_CELL_UNION_REPORT_LIMIT", "整格联合证据报告超限，请减少明确矩形；不返回部分证据。")
    return response
