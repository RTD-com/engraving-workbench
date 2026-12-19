"""Four-panel SVG, using the verified setup preview rather than rerouting cuts."""

from xml.sax.saxutils import escape

from .capsule_layer_batch import CAPSULE_BATCH_COUNT, CAPSULE_BATCH_LABEL_LIMIT
from .capsule_layer_review import PANEL_X, STAGE_LABELS, _Projection, _panel, _selected_levels, _stock_fit_scale
from .document import WorkbenchError


MAX_PAIRED_REVIEW_BYTES = 64 * 1024
SCOPE = "offline_paired_plaque_setup_review_only"
_FIELDS = {"label", "engraving_level_index", "profile_level_index"}


def validate_selections(selections) -> dict[str, tuple[int, int]]:
    if type(selections) is not list or len(selections) != CAPSULE_BATCH_COUNT:
        raise WorkbenchError("INVALID_ARGUMENT", "须给出两块木牌各自的名称以及两个深度索引。")
    result = {}
    for row in selections:
        if type(row) is not dict or row.keys() != _FIELDS:
            raise WorkbenchError("INVALID_ARGUMENT", "每件只接受名称、刻纹深度索引和孔与外形深度索引。")
        label = row["label"]
        if (type(label) is not str or not 1 <= len(label) <= CAPSULE_BATCH_LABEL_LIMIT
                or label != label.strip() or not label.isprintable() or label in result):
            raise WorkbenchError("INVALID_ARGUMENT", "工件名称须明确、可显示且不重复。")
        indexes = (row["engraving_level_index"], row["profile_level_index"])
        if any(type(index) is not int or index < 0 for index in indexes):
            raise WorkbenchError("INVALID_ARGUMENT", "深度索引须为从 0 开始的整数。")
        result[label] = indexes
    return result


def _coords(values):
    return ", ".join(f"{value:.12g}" for value in values)


def render_paired_plaque_review(verified, choices):
    batch = verified["preview"]
    jobs = batch["jobs"]
    if choices.keys() != {job["label"] for job in jobs}:
        raise WorkbenchError("PAIRED_REVIEW_LABEL_MISMATCH", "深度设置须准确对应配方的两块木牌，不能猜测。")
    ready = []
    for job in jobs:
        preview = job["preview"]
        label = job["label"]
        try:
            indexes = choices[label]
            levels = _selected_levels(preview, indexes)
            ready.append((label, preview, indexes, levels))
        except WorkbenchError as error:
            raise WorkbenchError(error.code, f"工件「{label}」：{error}") from error

    scale = min(_stock_fit_scale(preview["stock_bounds_mm"])[2] for _, preview, _, _ in ready)
    sections, summary = [], []
    for row, (label, preview, indexes, levels) in enumerate(ready, 1):
        y = 138 + (row-1)*403
        stock = preview["stock_bounds_mm"]
        projection = _Projection(stock, scale=scale)
        prefix = f"plaque-{row}"
        head = f'''<text class="part-label" x="24" y="{y-38}" font-size="19" font-weight="bold">{row} · {escape(label)}</text>
<text x="24" y="{y-15}" font-size="13">图纸原点 ({_coords(preview["work_origin_mm"])}) mm · 工件毛坯 [{_coords(stock)}] mm</text>'''
        panels, stages = [], []
        for x, title, stage, level, ix, part in zip(
                PANEL_X, STAGE_LABELS, preview["stages"], levels, indexes, ("engraving", "profile"), strict=True):
            panel, cuts, travels = _panel(projection, x, title, level, f"{prefix}-{part}", ix, y=y)
            panels.append(panel)
            stages.append({"kind": stage["kind"], "level_index": ix, "z_mm": level["z_mm"],
                           "cut_path_count": cuts, "drawn_travel_count": travels})
        sections.append(f'<g id="{prefix}">\n{head}\n' + "\n".join(panels) + "\n</g>")
        summary.append({"label":label, "work_origin_mm":preview["work_origin_mm"], "stock_bounds_mm":stock,
                        "stages":stages})
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="950" viewBox="0 0 1040 950" role="img" aria-labelledby="title description" data-pixels-per-mm="{scale!r}">
<title id="title">双木牌离线审图</title>
<desc id="description">两个独立工件，各有刻纹和孔外形两格；统一毫米比例，不共享原点，不生成跨件空移。仅供离线审图。</desc>
<rect width="1040" height="950" fill="#f6f1e9"/>
<g font-family="sans-serif" fill="#282c32">
<text x="24" y="34" font-size="25" font-weight="bold">双木牌离线审图</text>
<text x="24" y="59" font-size="14">四格同尺度 · {scale:.12g} SVG 单位/mm · 各用自己的工件坐标 · 不能上机</text>
{chr(10).join(sections)}
<g font-size="13">
<path d="M 24 898 H 53" stroke="#006458" stroke-width="2.5"/><text x="63" y="903">实线：刀心</text>
<path d="M 157 898 H 186" stroke="#783e8c" stroke-width="1.7" stroke-dasharray="5 5"/><text x="196" y="903">虚线：空移</text>
<rect x="295" y="891" width="25" height="14" fill="#f1ece2" stroke="#ab9d88"/><text x="330" y="903">底框：该件毛坯</text>
<text x="24" y="929">不连接两个工件；屏幕比例不可作实物量尺。</text>
</g>
</g>
</svg>'''
    if len(svg.encode("utf-8")) > MAX_PAIRED_REVIEW_BYTES:
        raise WorkbenchError("PAIRED_REVIEW_LIMIT", "四格审图超过 64 KiB，未返回部分结果。")
    return {"scope": SCOPE, "machine_acceptance": "not_assessed", "document_id": batch["document_id"],
            "revision": batch["revision"], "recipe_sha256": verified["recipe_sha256"], "units": "mm",
            "cross_piece_transitions": "not_generated", "pixels_per_mm": scale, "jobs": summary,
            "svg_media_type": "image/svg+xml", "svg": svg}
