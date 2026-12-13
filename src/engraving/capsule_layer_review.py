"""Portable two-panel review of trusted internal plaque previews. No file I/O."""

from math import dist, isfinite, radians, sin, sqrt
from xml.sax.saxutils import escape

from .cam_display import depth_text
from .document import WorkbenchError
from .geometry import Arc, Circle, Line, Polyline, arc_span, bulge_span, geometry_from_dict


PANEL_X = (24, 534)
BOARD = (25, 73, 457, 306)
MIN_VISIBLE_PX = .04
STAGE_LABELS = ("1 · 横直线与真半圆", "2 · 两孔与外形")
ROLE_LABELS = (("outline", "外框"), ("holes", "圆孔"), ("line", "直刻线"), ("arc", "半圆刻纹"))


def validate_indexes(engraving_level_index, profile_level_index):
    for name, value in zip(STAGE_LABELS, (engraving_level_index, profile_level_index), strict=True):
        if type(value) is not int or value < 0:
            raise WorkbenchError("INVALID_ARGUMENT", f"{name}的深度索引须为从 0 开始的整数。")


def _unrenderable():
    raise WorkbenchError("UNRENDERABLE_PLAQUE_REVIEW", "审图比例下无法准确区分线形，请查看数值预览。")


def _num(n):
    if not isfinite(n):
        _unrenderable()
    s = f"{n:.10f}".rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def _xy(p):
    return " ".join(_num(n) for n in p)


def _stock_fit_scale(stock):
    xmin, ymin, xmax, ymax = stock
    x0, y0, x1, y1 = BOARD
    w, h = xmax - xmin, ymax - ymin
    if not (isfinite(w) and w > 0 and isfinite(h) and h > 0):
        _unrenderable()
    return w, h, min((x1 - x0) / w, (y1 - y0) / h)


class _Projection:
    def __init__(self, stock, *, scale=None):
        self.xmin, _, _, self.ymax = stock
        x0, y0, x1, y1 = BOARD
        w, h, fit_scale = _stock_fit_scale(stock)
        self.scale = fit_scale if scale is None else scale
        if not isfinite(self.scale) or not 0 < self.scale <= fit_scale:
            _unrenderable()
        self.w, self.h = w * self.scale, h * self.scale
        self.x0 = (x0 + x1 - self.w) / 2
        self.y0 = (y0 + y1 - self.h) / 2

    def at(self, p):
        return (self.x0 + (p[0] - self.xmin) * self.scale,
                self.y0 + (self.ymax - p[1]) * self.scale)

    def stock_rect(self):
        x, y, w, h = map(_num, (self.x0, self.y0, self.w, self.h))
        return (f'<rect class="stock" x="{x}" y="{y}" width="{w}" height="{h}"'
                ' fill="#f1ece2" stroke="#ab9d88" stroke-width="1"/>')

    def stroke(self, a, b):
        a, b = self.at(a), self.at(b)
        if dist(a, b) < MIN_VISIBLE_PX:
            _unrenderable()
        return f"M {_xy(a)} L {_xy(b)}"

    def arc_to(self, span, start, end):
        # The Y reflection reverses SVG's sweep flag. Confirm that SVG's
        # endpoint representation can still recover the projected arc center.
        a, b = self.at(start), self.at(end)
        r = span.radius * self.scale
        chord = dist(a, b)
        large, sweep = int(abs(span.sweep) > 180), int(span.sweep < 0)
        if (not isfinite(r) or r > 1e7 or chord < MIN_VISIBLE_PX
                or 2 * r * sin(radians(span.sweep) / 4)**2 < MIN_VISIBLE_PX
                or chord / 2 > r + MIN_VISIBLE_PX):
            _unrenderable()
        offset = sqrt(max(0., (r - chord / 2) * (r + chord / 2)))
        if large == sweep:
            offset = -offset
        ax, ay = a
        bx, by = b
        center = ((ax + bx) / 2 + (ay - by) * offset / chord,
                  (ay + by) / 2 - (ax - bx) * offset / chord)
        if dist(center, self.at(span.center)) > MIN_VISIBLE_PX:
            _unrenderable()
        radius = _num(r)
        return f"A {radius} {radius} 0 {large} {sweep} {_xy(b)}"

    def geometry(self, shape, ident):
        if isinstance(shape, Circle):
            x, y = map(_num, self.at(shape.center))
            r = shape.radius * self.scale
            if not isfinite(r) or r < MIN_VISIBLE_PX:
                _unrenderable()
            return f'<circle id="{ident}" cx="{x}" cy="{y}" r="{_num(r)}"/>'
        if isinstance(shape, Line):
            data = self.stroke(shape.start, shape.end)
        elif isinstance(shape, Arc):
            span = arc_span(shape)
            if not 0 < span.sweep < 360:
                _unrenderable()
            start, end = span.at(span.start), span.at(span.start + span.sweep)
            data = f"M {_xy(self.at(start))} " + self.arc_to(span, start, end)
        elif isinstance(shape, Polyline):
            parts = ["M " + _xy(self.at(shape.vertices[0].xy))]
            for a, b in shape.segments():
                span = bulge_span(a, b)
                if span is None:
                    if dist(self.at(a.xy), self.at(b.xy)) < MIN_VISIBLE_PX:
                        _unrenderable()
                    parts.append("L " + _xy(self.at(b.xy)))
                else:
                    parts.append(self.arc_to(span, a.xy, b.xy))
            if shape.closed:
                parts.append("Z")
            data = " ".join(parts)
        else:
            _unrenderable()
        return f'<path id="{ident}" d="{data}"/>'


def _panel(projection, x, title, selected, prefix, index, *, y=129):
    cuts, travel = [], []
    for i, row in enumerate(selected["paths"], 1):
        path = row["centerline"]
        cuts.append(projection.geometry(geometry_from_dict(path["type"], path), f"{prefix}-cut-{i}"))
        for motion in row["motions"]:
            if motion["kind"] == "travel":
                a, b = motion["from_mm"][:2], motion["to_mm"][:2]
                # An in-place administrative move has no visible XY segment.
                if a != b:
                    travel.append(f'<path id="{prefix}-travel-{len(travel)+1}" d="{projection.stroke(a, b)}"/>')
    depth = selected["z_mm"]
    panel = f'''<g id="{prefix}" transform="translate({x} {y})">
<rect width="482" height="327" rx="14" fill="#fffcf7" stroke="#e1d8ca"/>
<text x="22" y="31" font-size="19" font-weight="bold">{title}</text>
<text x="22" y="56" font-size="14" fill="#474c51">第 {index+1} 层 · Z = {depth_text(depth)} mm</text>
{projection.stock_rect()}
<g class="travel" fill="none" stroke="#783e8c" stroke-width="1.7" stroke-dasharray="5 5">
{chr(10).join(travel)}
</g>
<g class="cut" fill="none" stroke="#006458" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
{chr(10).join(cuts)}
</g>
</g>'''
    return panel, len(cuts), len(travel)


def _selected_levels(preview, choices):
    validate_indexes(*choices)
    levels = []
    for title, i, stage in zip(STAGE_LABELS, choices, preview["stages"], strict=True):
        available = stage["preview"]["levels"]
        if i >= len(available):
            raise WorkbenchError("PLAQUE_REVIEW_LEVEL_OUT_OF_RANGE",
                                 f"{title}只有 {len(available)} 层，深度索引 {i} 不存在。")
        levels.append(available[i])
    return levels


def render_capsule_layer_review(preview, engraving_level_index, profile_level_index):
    """The input is the result of Commands.preview_capsule_plate_by_role_layers."""
    choices = (engraving_level_index, profile_level_index)
    levels = _selected_levels(preview, choices)

    projection = _Projection(preview["stock_bounds_mm"])
    panels, summary = [], []
    for x, title, level, stage, prefix, ix in zip(
            PANEL_X, STAGE_LABELS, levels, preview["stages"], ("engraving", "profile"), choices, strict=True):
        panel, cut_count, travel_count = _panel(projection, x, title, level, prefix, ix)
        panels.append(panel)
        summary.append({"kind": stage["kind"], "level_index": ix, "z_mm": level["z_mm"],
                        "plan_hash": stage["preview"]["plan_hash"],
                        "cut_path_count": cut_count, "drawn_travel_count": travel_count})
    layers = {key: preview["roles"][key]["layer"] for key, _ in ROLE_LABELS}
    labels = []
    for i, (key, name) in enumerate(ROLE_LABELS):
        layer = layers[key]
        visible = escape(layer if len(layer) <= 29 else layer[:28] + "…")
        x, y = PANEL_X[i % 2], 81 + 22 * (i // 2)
        labels.append(f'<text x="{x}" y="{y}"><title>{escape(layer)}</title>{name}图层：{visible}</text>')
    origin = ", ".join(f"{n:.12g}" for n in preview["work_origin_mm"])
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="535" viewBox="0 0 1040 535" role="img" aria-labelledby="title description">
<title id="title">木牌两阶段离线审图</title>
<desc id="description">两图用同一工件毫米坐标、毛坯边界和相同比例。仅供离线审图，不能上机。</desc>
<rect width="1040" height="535" fill="#f6f1e9"/>
<g font-family="sans-serif" fill="#282c32">
<text x="24" y="33" font-size="25" font-weight="bold">木牌两阶段离线审图</text>
<text x="24" y="56" font-size="14">仅供离线审图，不能上机 · 工件毫米 / 同尺度 / 工程修订 {preview["revision"]}</text>
<g font-size="13">
{chr(10).join(labels)}
</g>
{chr(10).join(panels)}
<g font-size="13">
<path d="M 24 478 H 53" stroke="#006458" stroke-width="2.5"/><text x="63" y="483">实线：刀心</text>
<path d="M 157 478 H 186" stroke="#783e8c" stroke-width="1.7" stroke-dasharray="5 5"/><text x="196" y="483">虚线：空移</text>
<rect x="295" y="471" width="25" height="14" fill="#f1ece2" stroke="#ab9d88"/><text x="330" y="483">底框：同一毛坯</text>
<text x="24" y="511">工件原点在图纸中：({origin}) mm。屏幕比例不可作实物量尺。</text>
</g>
</g>
</svg>'''
    return {"scope": "offline_capsule_layer_review_only", "machine_acceptance": "not_assessed",
            "document_id": preview["document_id"], "revision": preview["revision"], "units": "mm",
            "role_layers": layers, "work_origin_mm": preview["work_origin_mm"], "stock_bounds_mm": preview["stock_bounds_mm"],
            "pixels_per_mm": projection.scale, "stages": summary, "svg_media_type": "image/svg+xml", "svg": svg}
