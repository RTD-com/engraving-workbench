"""Conservative source-to-source comparison for open arc–line–arc drawings."""

from dataclasses import dataclass
from fractions import Fraction
from math import dist, fsum, radians
from pathlib import Path
from re import fullmatch

from .document import WorkbenchError
from .jdp_dxf_compare import _read_r12_shape, _validate_args
from .jdp_dxf_extended_chain import (SWEEP_TOLERANCE_DEG, XY_TOLERANCE_MM, _check_sources_current,
                                     _pattern, _read_directed_composite, _recognize_raw_chain, _segment, _source)
from .jdp_dxf_open_chain import _Edge
from .jdp_rounded_evidence import _Snapshot
from .two_arc_trace_depth import _GAP, _axis_clearance, _checked_two_arc_trace


_ERROR = "COMPARE_TWO_ARC_OPEN_CHAIN"


def _bad(source: str, reason: str) -> WorkbenchError:
    return WorkbenchError(_ERROR, f"{source}：{reason}")


def _read_dxf(snapshot: _Snapshot, layer: str) -> tuple[tuple[_Edge, ...], str]:
    try:
        shape, units = _read_r12_shape(snapshot.resolved, layer, "mm", allow_arc=True, allow_polyline=True,
                                      snapshot=snapshot.data, require_visible_layer=True)
        _, _, pieces = _checked_two_arc_trace(shape)
    except WorkbenchError as error:
        if error.code in {"COMPARE_ROUNDED_RECTANGLE", "UNSUPPORTED_DEPTH_PROFILE_GEOMETRY",
                          "INVALID_DEPTH_PROFILE_TWO_ARC_TRACE"}:
            raise _bad("R12 DXF", f"不是可核对的开放真弧—直线—真弧。{error}") from error
        raise
    return tuple(_Edge(s.start, s.end, s.arc) for s in pieces), units


def _raw_jdp_topology(edges: tuple[_Edge, ...]) -> None:
    first, bridge, second = edges
    if _pattern(edges) != (True, False, True):
        raise _bad("JDP", "仅接受真弧—直线—真弧。")
    disks = [(tuple(Fraction(n) for n in s.arc.center), Fraction(s.arc.radius)**2) for s in (first, second)]
    if not _axis_clearance(*disks):
        raise _bad("JDP", "两处原始支持圆盘无法沿 X 或 Y 证明分离。")
    b, c = [tuple(Fraction(n) for n in p) for p in (bridge.start, bridge.end)]
    for i, (a, z, (center, square_radius)) in enumerate(((b, c, disks[0]), (c, b, disks[1])), 1):
        radial = tuple(p-o for p, o in zip(a, center, strict=True))
        direction = tuple(q-p for p, q in zip(a, z, strict=True))
        dot = sum(d*v for d, v in zip(radial, direction, strict=True))
        # Work on the original straight endpoints, never on a rejoined or
        # snapped polyline. A genuine small gap remains in the comparison.
        if (sum(d*d for d in radial) < square_radius or dot <= 0
                or dot**2 <= _GAP**2 * sum(v*v for v in direction)):
            raise _bad("JDP", f"第 {i} 个原接头的中间直段穿入或没有明确背离支持圆。")


def _compare_orientation(jdp: tuple[_Edge, ...], dxf: tuple[_Edge, ...], reverse: bool,
                         bad_joint: int | None) -> tuple[bool, float, bool, list[dict]]:
    peer = tuple(edge.reversed() for edge in reversed(dxf)) if reverse else dxf
    rows = [_segment(a, b, i, reverse, segment_count=3) for i, (a,b) in enumerate(zip(jdp, peer, strict=True),1)]
    endpoint_bound = max(dist(jdp[0].start, peer[0].start), dist(jdp[-1].end, peer[-1].end))
    return bad_joint is None and all(row["within_tolerance"] for row in rows), endpoint_bound, reverse, rows


def _length(edges: tuple[_Edge, ...]) -> float:
    return fsum(e.arc.radius*radians(abs(e.arc.sweep)) if e.arc else dist(e.start,e.end) for e in edges)


@dataclass(frozen=True, slots=True)
class _TwoArcSourceEvidence:
    jdp: tuple[_Edge, ...]
    dxf: tuple[_Edge, ...]
    snapshots: tuple[_Snapshot, _Snapshot]
    report: dict

    def check_current(self, workspace: Path) -> None:
        _check_sources_current(workspace, *self.snapshots)


def _compare_two_arc_sources(
    workspace: Path, *, jdp_path: str, dxf_path: str, jdp_layer: str, dxf_layer: str, dxf_source_unit: str,
    expected_jdp_sha256: str, expected_dxf_sha256: str,
) -> _TwoArcSourceEvidence:
    _validate_args(jdp_layer, dxf_layer, XY_TOLERANCE_MM, dxf_source_unit)
    if dxf_source_unit != "mm":
        raise WorkbenchError("UNIT_REQUIRED", "须明确确认 R12 DXF 是毫米。")
    for expected in (expected_jdp_sha256, expected_dxf_sha256):
        if type(expected) is not str or fullmatch(r"[a-fA-F0-9]{64}", expected) is None:
            raise WorkbenchError("INVALID_ARGUMENT", "两份图纸均须提供可信的 64 位 SHA-256。")
    workspace = workspace.resolve()
    j_file, j_sha = _source(workspace, jdp_path, ".jdp", expected_jdp_sha256)
    d_file, d_sha = _source(workspace, dxf_path, ".dxf", expected_dxf_sha256)
    jdp = _read_directed_composite(j_file, jdp_layer, 3, "三", _bad)
    dxf, units = _read_dxf(d_file, dxf_layer)
    j_gaps = _recognize_raw_chain("JDP", jdp, _bad)
    d_gaps = _recognize_raw_chain("R12 DXF", dxf, _bad)
    _raw_jdp_topology(jdp)
    bad_joint = next((i for i,gap in enumerate(j_gaps,1) if gap > XY_TOLERANCE_MM), None)
    # R12 edges are contiguous by construction; if that decoder contract
    # changes, never silently treat an R12 gap as a successful match.
    if any(gap > XY_TOLERANCE_MM for gap in d_gaps):
        raise _bad("R12 DXF", "源多段线接缝无法通过核对。")
    forward, backward = (_compare_orientation(jdp, dxf, reverse, bad_joint) for reverse in (False, True))
    successful = [case for case in (forward,backward) if case[0]]
    verdict, rows, reverse, bound, first, peer = "direction_ambiguous", [], None, None, None, None
    if len(successful) == 1:
        _, _, reverse, rows = successful[0]
        verdict = "within_tolerance"
    elif not successful and abs(forward[1]-backward[1]) > 2*XY_TOLERANCE_MM:
        # Endpoints may establish direction for a useful mismatch
        # diagnosis; they can never make the overall comparison pass.
        _, _, reverse, rows = min((forward,backward), key=lambda row: row[1])
        verdict = "outside_tolerance"
        misses = [r["jdp_source_segment"] for r in rows if not r["within_tolerance"]]
        if bad_joint is not None:
            misses.append(bad_joint)
        first = min(misses)
        peer = rows[first-1]["dxf_source_segment"]
    if rows:
        bound = max(row["deviation_bound_mm"] for row in rows)
    report = {
        "scope": "selected_two_arc_open_chain_sources_only", "units": "mm", "jdp_version": "0x5021",
        "jdp_layer": jdp_layer, "dxf_layer": dxf_layer, "dxf_source_unit_evidence": units,
        "sha256": {"jdp": j_sha, "r12_dxf": d_sha}, "sha256_matches": True,
        "geometry_matches": verdict == "within_tolerance", "status": verdict,
        "source_identity": "not_verified", "machine_acceptance": "not_assessed",
        "direction_reference": "jdp_raw_segment_order", "dxf_reversed": reverse,
        "endpoint_bounds_by_orientation_mm": {"forward": forward[1], "reversed": backward[1]},
        "xy_tolerance_mm": XY_TOLERANCE_MM, "sweep_tolerance_deg": SWEEP_TOLERANCE_DEG,
        "deviation_bound_mm": bound, "first_excess_jdp_segment": first, "first_excess_dxf_segment": peer,
        "first_excess_joint_after_jdp_segment": bad_joint,
        "jdp_joint_gaps_mm": list(j_gaps), "dxf_joint_gaps_mm": list(d_gaps), "segments": rows,
        "jdp_source_length_mm": _length(jdp), "dxf_source_length_mm": _length(dxf),
    }
    return _TwoArcSourceEvidence(jdp, dxf, (j_file, d_file), report)


def compare_jdp_dxf_two_arc_open_chain(
    workspace: Path, *, jdp_path: str, dxf_path: str, jdp_layer: str, dxf_layer: str, dxf_source_unit: str,
    expected_jdp_sha256: str, expected_dxf_sha256: str,
) -> dict:
    evidence = _compare_two_arc_sources(
        workspace, jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer, dxf_layer=dxf_layer,
        dxf_source_unit=dxf_source_unit, expected_jdp_sha256=expected_jdp_sha256,
        expected_dxf_sha256=expected_dxf_sha256,
    )
    evidence.check_current(workspace.resolve())
    return evidence.report
