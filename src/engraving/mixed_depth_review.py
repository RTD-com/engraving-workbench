"""Static SVG review of an internal, validated 095 profile. No file I/O."""

from collections.abc import Callable
from math import dist, isfinite, radians, sin, sqrt

from .document import WorkbenchError
from .geometry import ArcSpan, Point


WIDTH, HEIGHT = 720, 544
PLAN_BOX = (34, 86, 686, 270)
CHART_LEFT, CHART_RIGHT, CHART_TOP, CHART_BOTTOM = 90, 675, 378, 480
# Below this, distinct boundaries/curvature cannot usefully be shown at the
# built-in review scale, despite remaining available in the 095 numeric view.
MIN_VISIBLE_PX = .04


def _number(value: float) -> str:
    if not isfinite(value):
        raise WorkbenchError("UNRENDERABLE_DEPTH_REVIEW", "审图出现无法显示的几何数值。")
    digits = f"{value:.10f}".rstrip("0").rstrip(".")
    return "0" if digits == "-0" else digits


def _label(value: float) -> str:
    return f"{value:.6g}"


def _separate(distance: float) -> None:
    if distance < MIN_VISIBLE_PX:
        raise WorkbenchError("UNRENDERABLE_DEPTH_REVIEW", "固定审图比例下无法区分相邻边界或弧与弦，请使用 095 数值剖面。")


def _xy(point: Point) -> str:
    return " ".join(_number(n) for n in point)


def _arc(data: dict) -> ArcSpan:
    return ArcSpan(tuple(data["center_mm"]), data["radius_mm"], data["start_deg"], data["sweep_deg"])


def _plan(segments: list[dict]) -> tuple[str, Callable[[dict], Point]]:
    points = [tuple(row["start"]["work_xy_mm"]) for row in segments]
    points.append(tuple(segments[-1]["end"]["work_xy_mm"]))
    arc_specs = [s["arc"] for s in segments if "arc" in s]
    spans = [_arc(d) for d in arc_specs]
    for span in spans:
        points.extend(span.at(a) for a in (0, 90, 180, 270) if span.includes(a))
    xs, ys = zip(*points, strict=True)
    xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
    dx, dy = xmax - xmin, ymax - ymin
    x0, y0, x1, y1 = PLAN_BOX
    scale = min((x1-x0) / dx if dx else float("inf"), (y1-y0) / dy if dy else float("inf"))
    xbase, ybase = (x0+x1-dx*scale) / 2, (y0+y1-dy*scale) / 2

    def project(p: Point) -> Point:
        return xbase + (p[0]-xmin)*scale, ybase + (ymax-p[1])*scale

    def locate(row: dict) -> Point:
        return project(tuple(row["work_xy_mm"]))

    full_sweep = abs(arc_specs[-1]["end_unwrapped_deg"] - arc_specs[0]["start_deg"])
    # Sagitta formula stays stable near a flat sweep: 1-cos(theta/2)
    # loses significant bits. Check the source arc, not each anchor split.
    _separate(2 * spans[0].radius * scale * sin(radians(full_sweep)/4)**2)
    path = ["M " + _xy(locate(segments[0]["start"]))]
    for s in segments:
        a, b = locate(s["start"]), locate(s["end"])
        chord = dist(a, b)
        _separate(chord)
        if "arc" not in s:
            path.append("L " + _xy(b))
            continue
        arc = _arc(s["arc"])
        radius = arc.radius * scale
        large, sweep = int(abs(arc.sweep) > 180), int(arc.sweep < 0)
        # SVG recovers the circle from endpoints, radius and two flags.
        # If finite-precision endpoint data makes it recover a different
        # center perceptibly (e.g. amplified error near a half-turn), fail.
        ax, ay = a
        bx, by = b
        offset = sqrt(max(0.0, (radius-chord/2)*(radius+chord/2)))
        if large == sweep:
            offset = -offset
        recovered = ((ax+bx)/2 + (ay-by)*offset/chord, (ay+by)/2 - (ax-bx)*offset/chord)
        if (radius > 1e7 or chord/2 > radius + MIN_VISIBLE_PX
                or dist(recovered, project(arc.center)) > MIN_VISIBLE_PX):
            raise WorkbenchError("UNRENDERABLE_DEPTH_REVIEW", "审图比例下无法准确恢复圆弧，请使用 095 数值剖面。")
        r = _number(radius)
        path.append(f"A {r} {r} 0 {large} {sweep} {_xy(b)}")
    return " ".join(path), locate


def _markers(joins: list[dict], anchors: list[dict], at: Callable[[dict], Point], prefix: str) -> str:
    nodes = []
    for row in anchors:
        x, y = map(_number, at(row))
        nodes.append(f'<circle id="{prefix}-anchor-{row["anchor_index"]}" cx="{x}" cy="{y}" r="5"'
                     ' fill="#fbfaf6" stroke="#6840a4" stroke-width="2"/>')
    for row in joins:
        x, y = at(row)
        r = 2.7
        diamond = " ".join(_xy(p) for p in ((x, y-r), (x+r, y), (x, y+r), (x-r, y)))
        nodes.append(f'<polygon id="{prefix}-join-{row["source_vertex_index"]}" points="{diamond}" fill="#ac5425"/>')
    return "\n".join(nodes)


def render_review(report: dict) -> dict:
    sections = report["segments"]
    shape, plan_at = _plan(sections)
    anchors, joins = report["anchors"], report["source_vertices"][1:-1]
    length, deepest = report["total_length_mm"], report["max_depth_mm"]

    def chart_at(row: dict) -> Point:
        x = CHART_LEFT + (CHART_RIGHT-CHART_LEFT)*(row["distance_mm"]/length)
        y = CHART_TOP + (CHART_BOTTOM-CHART_TOP)*(row["depth_mm"]/deepest if deepest else 0.0)
        return x, y

    profile_rows = [s["start"] for s in sections] + [sections[-1]["end"]]
    chart_points = [chart_at(row) for row in profile_rows]
    for left, right in zip(chart_points, chart_points[1:]):
        _separate(right[0] - left[0])
    chart = " ".join(_xy(p) for p in chart_points)
    first_x, first_y = map(_number, plan_at(anchors[0]))
    end_x, end_y = plan_at(anchors[-1])
    bottom = (f'<path d="M 90 480 H 675" stroke="#e5ddd3" stroke-dasharray="4 5"/>'
              f'<text x="82" y="484" text-anchor="end">{_label(deepest)}</text>'
              if deepest else '<text x="98" y="412">全段深度为 0 mm</text>')
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" width="{WIDTH}" height="{HEIGHT}" role="img" aria-labelledby="title description">
<title id="title">直弧混合 · 雕刻深度审图</title>
<desc id="description">上方是真实平面线形，下方是沿线累计距离与表面以下深度。仅供离线核对，不能上机。</desc>
<rect width="{WIDTH}" height="{HEIGHT}" fill="#f5f1eb"/>
<rect x="18" y="64" width="684" height="222" rx="12" fill="#fbfaf6"/>
<rect x="18" y="330" width="684" height="180" rx="12" fill="#fbfaf6"/>
<g font-family="sans-serif" fill="#262a2f">
<text x="24" y="28" font-weight="bold" font-size="20">直弧混合 · 雕刻深度审图</text>
<text x="24" y="50" font-size="12" fill="#585653">平面线形 / 工件毫米 · 仅供离线核对，不可上机</text>
<text x="24" y="314" font-weight="bold" font-size="16">沿线深度剖面</text>
<text x="675" y="314" font-size="12" fill="#585653" text-anchor="end">累计长度 {_label(length)} mm</text>
<path id="plan" d="{shape}" fill="none" stroke="#225975" stroke-width="2.8" stroke-linejoin="round" stroke-linecap="round"/>
{_markers(joins, anchors, plan_at, "plan")}
<circle id="plan-start" cx="{first_x}" cy="{first_y}" r="2.6" fill="#262a2f"/>
<rect id="plan-end" x="{_number(end_x-2.4)}" y="{_number(end_y-2.4)}" width="4.8" height="4.8" fill="#262a2f"/>
<g font-size="12" fill="#585653">
<text x="34" y="354">表面以下深度 / mm ↓</text>
<path d="M 90 489 V 378 H 675" fill="none" stroke="#b1a397"/>
<text x="82" y="382" text-anchor="end">0</text>
{bottom}
<text x="90" y="499">0</text>
<text x="675" y="499" text-anchor="end">{_label(length)} mm →</text>
<text x="116" y="530">源接头</text><text x="204" y="530">深度锚点</text>
<polygon points="104 521 108 525 104 529 100 525" fill="#ac5425"/>
<circle cx="191" cy="525" r="5" fill="#fbfaf6" stroke="#6840a4" stroke-width="2"/>
<circle cx="302" cy="525" r="2.6" fill="#262a2f"/><text x="314" y="530">平面起点</text>
<rect x="392.6" y="522.6" width="4.8" height="4.8" fill="#262a2f"/><text x="407" y="530">平面终点</text>
</g>
<polyline id="depth" points="{chart}" fill="none" stroke="#225975" stroke-width="2.8" stroke-linejoin="round" stroke-linecap="round"/>
{_markers(joins, anchors, chart_at, "depth")}
</g>
</svg>'''
    return {
        "scope": "offline_mixed_trace_engraving_depth_review_only",
        "document_id": report["document_id"], "revision": report["revision"], "entity_id": report["entity_id"],
        "units": "mm", "total_length_mm": length, "min_depth_mm": report["min_depth_mm"], "max_depth_mm": deepest,
        "source_join_count": len(joins), "anchor_count": len(anchors), "svg_media_type": "image/svg+xml",
        "svg": svg, "machine_acceptance": "not_assessed",
    }
