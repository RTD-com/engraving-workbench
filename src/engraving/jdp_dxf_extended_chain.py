"""Read-only source comparison of one four-segment, one-arc open 2D chain."""

from dataclasses import dataclass
from hashlib import sha256
from math import degrees, dist, isfinite, radians, ulp
from pathlib import Path
from re import fullmatch
from stat import S_ISREG

from .document import WorkbenchError
from .extended_mixed_trace_depth import _checked_extended_mixed_trace
from .geometry import ArcSpan
from .jdp import _read_selected_composite
from .jdp_dxf_compare import _ARC_GUARD_DEG, _arc_deviations, _read_r12_shape, _validate_args
from .jdp_dxf_open_chain import _Edge
from .jdp_rounded_evidence import MAX_SOURCE_BYTES, _Snapshot, _snapshot, _workspace_path


XY_TOLERANCE_MM = 1e-5
SWEEP_TOLERANCE_DEG = 2e-5
_RECOGNITION_MM = .001
_ERROR = "COMPARE_EXTENDED_OPEN_CHAIN"


def _bad(source: str, reason: str):
    return WorkbenchError(_ERROR, f"{source}：{reason}")


def _plain_source(workspace: Path, path: Path) -> None:
    try:
        for part in (path, *path.parents):
            if part == workspace:
                break
            if part.is_symlink() or part.is_junction():
                raise WorkbenchError("INVALID_FILE", "来源文件及父目录不能通过链接读取。")
        info = path.lstat()
    except FileNotFoundError as error:
        raise WorkbenchError("FILE_NOT_FOUND", "工作区中找不到来源图纸。") from error
    except OSError as error:
        raise WorkbenchError("INVALID_FILE", "无法检查来源文件。") from error
    if not S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise WorkbenchError("INVALID_FILE", "来源必须是独立的普通文件。")


def _source(workspace: Path, name: str, suffix: str, expected: str):
    path = _workspace_path(workspace, name, suffix)
    _plain_source(workspace, path)
    saved = _snapshot(workspace, path, MAX_SOURCE_BYTES)
    if saved.resolved != path:
        raise WorkbenchError("INVALID_FILE", "不通过链接读取来源图纸。")
    digest = sha256(saved.data).hexdigest()
    if digest != expected.lower():
        raise WorkbenchError("REFERENCE_SHA_MISMATCH", f"{suffix[1:].upper()} 与提供的可信摘要不符。")
    return saved, digest


def _read_jdp(snapshot, layer: str) -> tuple[_Edge, ...]:
    return _read_directed_composite(snapshot, layer, 4, "四", _bad)


def _read_directed_composite(snapshot: _Snapshot, layer: str, count: int, count_word: str, bad) -> tuple[_Edge, ...]:
    try:
        shape = _read_selected_composite(snapshot.resolved, layer, snapshot=snapshot.data, require_visible_layer=True)
    except WorkbenchError as error:
        if error.code == "COMPARE_ROUNDED_RECTANGLE":
            raise bad("JDP", "指定图元须为开放复合线链。") from error
        raise
    if shape.closed or len(shape.segments) != count:
        raise bad("JDP", f"须为恰{count_word}段且未声明闭合的复合线链。")
    rows = []
    for segment in shape.segments:
        arc = None
        if segment.arc is not None:
            if segment.source_angles_rad is None:
                raise bad("JDP", "圆弧缺少原始有向角。")
            start, end = segment.source_angles_rad
            arc = ArcSpan(segment.arc.center, segment.arc.radius, degrees(start), degrees(end-start))
        rows.append(_Edge(segment.start, segment.end, arc))
    return tuple(rows)


def _read_dxf(snapshot, layer: str) -> tuple[tuple[_Edge, ...], str]:
    try:
        shape, evidence = _read_r12_shape(snapshot.resolved, layer, "mm", allow_arc=True, allow_polyline=True,
                                         snapshot=snapshot.data, require_visible_layer=True)
        _, _, segments, _ = _checked_extended_mixed_trace(shape)
    except WorkbenchError as error:
        if error.code in {"COMPARE_ROUNDED_RECTANGLE", "UNSUPPORTED_DEPTH_PROFILE_GEOMETRY",
                          "INVALID_DEPTH_PROFILE_MIXED_TRACE", "INVALID_DEPTH_PROFILE_EXTENDED_MIXED_TRACE"}:
            raise _bad("R12 DXF", f"须为合法的四段二维开放多段线。{error}") from error
        raise
    return tuple(_Edge(s.start,s.end,s.arc) for s in segments), evidence


def _pattern(edges: tuple[_Edge, ...]) -> tuple[bool, ...]:
    return tuple(edge.arc is not None for edge in edges)


def _recognize(source: str, edges: tuple[_Edge, ...]) -> tuple[float, ...]:
    if _pattern(edges) not in ((False,True,False,False),(False,False,True,False)):
        raise _bad(source, "只接受直—弧—直—直或整链反向。")
    return _recognize_raw_chain(source, edges, _bad)


def _recognize_raw_chain(source: str, edges: tuple[_Edge, ...], bad) -> tuple[float, ...]:
    for edge in edges:
        a = edge.arc
        values = (*edge.start, *edge.end) + ((*a.center, a.radius) if a is not None else ())
        if any(not isfinite(n) or 16*ulp(n) > XY_TOLERANCE_MM for n in values):
            raise bad(source, "坐标或半径无法满足固定复核差限。")
        if dist(edge.start, edge.end) <= _RECOGNITION_MM:
            raise bad(source, "段端距离不足或退化。")
        if a is not None and (
            not _ARC_GUARD_DEG < abs(a.sweep) < 360-_ARC_GUARD_DEG
            or a.radius <= 0 or max(dist(edge.start,a.at(a.start)),
                                    dist(edge.end,a.at(a.start+a.sweep))) > XY_TOLERANCE_MM
        ):
            raise bad(source, "不是可核对原端点和走向的非退化真圆弧。")
    if dist(edges[0].start,edges[-1].end) <= _RECOGNITION_MM:
        raise bad(source, "首尾实际闭合或过近。")
    gaps = tuple(dist(a.end,b.start) for a,b in zip(edges,edges[1:]))
    if any(gap > _RECOGNITION_MM for gap in gaps):
        raise bad(source, "接缝超出读入范围或局部错向，不补线、不吸附。")
    return gaps


def _segment(a: _Edge, b: _Edge, i: int, reverse: bool, *, segment_count: int = 4) -> dict:
    ends = [dist(a.start,b.start),dist(a.end,b.end)]
    bound = max(ends)
    details = {}
    if a.arc is None:
        a_dx, a_dy = a.end[0]-a.start[0], a.end[1]-a.start[1]
        same_direction = a_dx*(b.end[0]-b.start[0]) + a_dy*(b.end[1]-b.start[1]) > 0
        length_delta = abs(dist(a.start,a.end)-dist(b.start,b.end))
    else:
        ar, br = a.arc, b.arc
        curve_bound, details = _arc_deviations(ar,br)
        sweep_delta = abs(ar.sweep-br.sweep)
        same_direction = (ar.sweep > 0) == (br.sweep > 0)
        bound = max(bound,curve_bound)
        length_delta = abs(ar.radius*radians(abs(ar.sweep)) - br.radius*radians(abs(br.sweep)))
        details["sweep_difference_deg"] = sweep_delta
    match = (same_direction and max(bound,length_delta) <= XY_TOLERANCE_MM
             and details.get("sweep_difference_deg",0) <= SWEEP_TOLERANCE_DEG)
    return {**details, "jdp_source_segment":i,"dxf_source_segment":segment_count+1-i if reverse else i,
            "kind":"line" if a.arc is None else "arc","same_direction":same_direction,
            "deviation_bound_mm":bound,"length_difference_mm":length_delta,"within_tolerance":match,
            "endpoint_deviations_mm":ends,"jdp_endpoints_mm":[list(a.start),list(a.end)],
            "dxf_endpoints_mm":[list(b.start),list(b.end)]}


@dataclass(frozen=True, slots=True)
class _ExtendedSourceEvidence:
    jdp: tuple[_Edge, ...]
    dxf: tuple[_Edge, ...]
    snapshots: tuple[_Snapshot, _Snapshot]
    report: dict

    def check_current(self, workspace: Path) -> None:
        _check_sources_current(workspace, *self.snapshots)


def _check_sources_current(workspace: Path, *snapshots: _Snapshot) -> None:
    for image in snapshots:
        try:
            _plain_source(workspace, image.original)
            image.check_current(workspace)
        except WorkbenchError as error:
            raise WorkbenchError("REFERENCE_FILE_CHANGED", "对照期间来源文件或路径发生改变。") from error


def _compare_extended_sources(
    workspace: Path, *, jdp_path: str, dxf_path: str, jdp_layer: str, dxf_layer: str, dxf_source_unit: str,
    expected_jdp_sha256: str, expected_dxf_sha256: str,
) -> _ExtendedSourceEvidence:
    _validate_args(jdp_layer,dxf_layer,XY_TOLERANCE_MM,dxf_source_unit)
    if dxf_source_unit != "mm":
        raise WorkbenchError("UNIT_REQUIRED", "必须明确核实 R12 DXF 来源单位为毫米。")
    for wanted in (expected_jdp_sha256,expected_dxf_sha256):
        if type(wanted) is not str or fullmatch(r"[a-fA-F0-9]{64}",wanted) is None:
            raise WorkbenchError("INVALID_ARGUMENT", "两份来源图纸均须提供独立可信的 64 位 SHA-256。")
    workspace = workspace.resolve()
    j_file, j_sha = _source(workspace,jdp_path,".jdp",expected_jdp_sha256)
    d_file, d_sha = _source(workspace,dxf_path,".dxf",expected_dxf_sha256)
    jdp = _read_jdp(j_file,jdp_layer)
    dxf, units = _read_dxf(d_file,dxf_layer)
    j_gaps = _recognize("JDP",jdp)
    d_gaps = _recognize("R12 DXF",dxf)
    # The sole arc's ordinal fixes the only allowed whole-chain alignment.
    # Never choose each segment's orientation independently.
    reverse = _pattern(jdp) != _pattern(dxf)
    matched = tuple(e.reversed() for e in reversed(dxf)) if reverse else dxf
    rows = [_segment(a,b,i,reverse) for i,(a,b) in enumerate(zip(jdp,matched,strict=True),1)]
    bad_joint = next((i for i,(a,b) in enumerate(zip(j_gaps,d_gaps[::-1] if reverse else d_gaps,strict=True),1)
                      if max(a,b) > XY_TOLERANCE_MM),None)
    suspects = [r["jdp_source_segment"] for r in rows if not r["within_tolerance"]]
    if bad_joint is not None:
        suspects.append(bad_joint)
    first = min(suspects,default=None)
    report = {
        "scope":"selected_four_segment_open_chain_sources_only","units":"mm","jdp_version":"0x5021",
        "jdp_layer":jdp_layer,"dxf_layer":dxf_layer,"dxf_source_unit_evidence":units,
        "direction_reference":"jdp_raw_segment_order","dxf_reversed":reverse,
        "sha256":{"jdp":j_sha,"r12_dxf":d_sha},"sha256_matches":True,
        "geometry_matches":first is None,"source_identity":"not_verified","machine_acceptance":"not_assessed",
        "status":"within_tolerance" if first is None else "outside_tolerance",
        "xy_tolerance_mm":XY_TOLERANCE_MM,"sweep_tolerance_deg":SWEEP_TOLERANCE_DEG,
        "deviation_bound_mm":max(r["deviation_bound_mm"] for r in rows),
        "jdp_joint_gaps_mm":list(j_gaps),"dxf_joint_gaps_mm":list(d_gaps),
        "first_excess_joint_after_jdp_segment":bad_joint,
        "first_excess_jdp_segment":first,"first_excess_dxf_segment":
            None if first is None else rows[first-1]["dxf_source_segment"],
        "segments":rows,
    }
    return _ExtendedSourceEvidence(jdp, dxf, (j_file, d_file), report)


def compare_jdp_dxf_extended_open_chain(
    workspace: Path, *, jdp_path: str, dxf_path: str, jdp_layer: str, dxf_layer: str, dxf_source_unit: str,
    expected_jdp_sha256: str, expected_dxf_sha256: str,
) -> dict:
    evidence = _compare_extended_sources(
        workspace, jdp_path=jdp_path, dxf_path=dxf_path, jdp_layer=jdp_layer, dxf_layer=dxf_layer,
        dxf_source_unit=dxf_source_unit, expected_jdp_sha256=expected_jdp_sha256,
        expected_dxf_sha256=expected_dxf_sha256,
    )
    evidence.check_current(workspace.resolve())
    return evidence.report
