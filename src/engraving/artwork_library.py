"""Detached artwork in native project millimetres. Pure staging; no I/O or execution."""
from dataclasses import fields, replace
from fractions import Fraction
from math import isfinite
import re
from uuid import uuid4

from .design_transform import checked_translate, cost, locations
from .document import Drawing, Entity, Layer, validate_project_metadata
from .edit_transaction import verify_translation
from .editable_text import EditableText, MAX_CHARACTERS
from .geometry import (Arc, BezierPath, Circle, CurveChain, DesignPoint, Ellipse, Line,
                       Polyline, geometry_dict, geometry_from_dict, geometry_type,
                       point, validate_extents)
from .geometry_review import check_similarity, require_new_shape
from .path_text import PathText

MAX_TEMPLATE_ENTITIES = 64
MAX_ROWS = 64
MAX_VARIABLES = 16
MAX_OUTPUT_ENTITIES = 256
MAX_TEMPLATE_CONTROLS = 4096
MAX_BATCH_CONTROLS = 16384
_MAX_INTEGER = 10**18 - 1
_NAME = re.compile(r"[A-Za-z_][A-Za-z_0-9]{0,31}")
_SHAPES = (EditableText, Line, Circle, Arc, Ellipse, BezierPath, Polyline, DesignPoint, CurveChain)
_EMPTY = Drawing()


def _xy(value):
    try:
        xy = point(value)
    except OverflowError as exc:
        raise ValueError("毫米坐标超出可表示范围。") from exc
    if any(old != new for old, new in zip(value, xy)):
        raise ValueError("毫米整数无法精确表示。")
    return xy


def _id(value):
    return type(value) is str and 1 <= len(value) <= 128 and value.isprintable() and bool(value.strip())


def _selected(drawing, ids):
    if (type(ids) not in (tuple, list) or not 1 <= len(ids) <= MAX_TEMPLATE_ENTITIES
            or not all(map(_id, ids)) or len(set(ids)) != len(ids)):
        raise ValueError("请选择 1–64 个不重复的有效对象，保留选择顺序。")
    wanted = set(ids)
    by_id = {e.id: e for e in drawing.entities if e.id in wanted}
    if len(by_id) != len(ids) or sum(e.id in wanted for e in drawing.entities) != len(ids):
        raise ValueError("对象已缺失或身份重复；请重新选择。")
    return tuple(by_id[k] for k in ids)


def _layers(drawing):
    by_name = {}
    for layer in drawing.layers:
        if type(layer) is not Layer or not _id(layer.name) or layer.name.casefold() in by_name:
            raise ValueError("图层名称无效、过长或大小写重复。")
        if (type(layer.color) is not int or not 1 <= layer.color <= 255
                or any(type(v) is not bool for v in (layer.off, layer.frozen, layer.locked))):
            raise ValueError("图层 ACI 或状态无效。")
        by_name[layer.name.casefold()] = layer
    if "0" not in by_name:
        raise ValueError("工作台图纸需要默认图层 0。")
    return by_name


def _writable(layer):
    if layer is None or not layer.visible or layer.locked:
        raise ValueError("对象引用缺失、隐藏、冻结或锁定图层；不自动重建或解锁。")
    return layer


def _type_budget(entities, copies=1):
    if any(type(e.geometry) not in _SHAPES for e in entities):
        raise ValueError("图库仅支持独立二维图形和普通可编辑文字；不拆开沿线文字或其他对象。")
    n = sum(cost(e.geometry) for e in entities)
    if n > MAX_TEMPLATE_CONTROLS or n * copies > MAX_BATCH_CONTROLS:
        raise ValueError("模板或整批控制点超过预算，请分批设计。")


def _fonts(entities):
    pairs = dict.fromkeys((e.geometry.font_family, e.geometry.fallback_family)
                          for e in entities if type(e.geometry) is EditableText)
    return [dict(font_family=f, fallback_family=b) for f, b in pairs]


def validate_artwork(template):
    """Validate an origin-relative native Drawing, including one read from disk.

    Only default layer 0 may stand empty. No hidden project sidecars, source
    provenance, CAM or saved measurements hitch a ride in a reusable motif.
    """
    if (type(template) is not Drawing or type(template.entities) is not tuple or
            not 1 <= len(template.entities) <= MAX_TEMPLATE_ENTITIES or
            type(template.layers) is not tuple or not 1 <= len(template.layers) <= MAX_TEMPLATE_ENTITIES + 1):
        raise ValueError("图库模板必须是有界的独立二维工程，包含 1–64 个对象。")
    if any(getattr(template, f.name) != getattr(_EMPTY, f.name) for f in fields(Drawing)
           if f.name not in ("entities", "layers")):
        raise ValueError("模板含来源、分组、标注、外观、加工或其他工程记录；拒绝丢弃。")
    layers = _layers(template)
    ids = set()
    used = set()
    for e in template.entities:
        if type(e) is not Entity or not _id(e.id) or e.id in ids or not _id(e.layer):
            raise ValueError("模板对象身份重复或无效。")
        if type(e.color) is not int or not 0 <= e.color <= 256:
            raise ValueError("对象 ACI 色号无效。")
        ids.add(e.id)
        used.add(e.layer.casefold())
        _writable(layers.get(e.layer.casefold()))
    if set(layers) - {"0"} - used:
        raise ValueError("模板中有未被任何对象使用的额外图层。")
    _type_budget(template.entities)
    for e in template.entities:
        g = e.geometry
        # Reuse the actual project constructors (including native cubic joins,
        # font declarations and signed arcs), never the display tessellation.
        if geometry_from_dict(geometry_type(g), geometry_dict(g)) != g:
            raise ValueError("模板几何不能无损重建。")
        require_new_shape(g)
        validate_extents(g)
    return dict(unit="mm", anchor_mm=[0, 0], entity_count=len(ids),
                layer_names=[l.name for k, l in layers.items() if k in used],
                font_requests=_fonts(template.entities))


def _capture_dependencies(drawing, ids):
    if (any(not ids.isdisjoint(g.entity_ids) for g in drawing.groups)
            or any(not ids.isdisjoint(s.entity_ids) for s in drawing.sources)
            or any(k in ids for k, _ in drawing.contour_roles)
            or any(not ids.isdisjoint(p.ids) for p in drawing.design_paints)
            or any(not ids.isdisjoint(d.ids) for d in drawing.dimensions)
            or any(not ids.isdisjoint(getattr(op, "entity_ids", ())) for op in drawing.cam_operations)
            or any(isinstance(e.geometry, PathText) and e.geometry.baseline_id in ids for e in drawing.entities)):
        raise ValueError("所选对象带有分组、来源、角色、外观、标注、文字基线或工序关联；不作有损建库。")
    # An archived plan is not a list of transferable contours. Fail closed
    # instead of guessing its ownership from historical JSON.
    if any(getattr(drawing, f.name) is not None for f in fields(Drawing)
           if f.name.endswith(("_plan", "_draft"))):
        raise ValueError("图中有具名加工方案或草案；本入口无法证明其依赖范围。")


def _fresh(reserved):
    for _ in range(16):
        key = uuid4().hex
        if key not in reserved:
            reserved.add(key)
            return key
    raise ValueError("不能分配新的独立对象 ID。")


def _move(shape, delta):
    if type(shape) is EditableText:
        anchor = checked_translate(DesignPoint(shape.anchor_mm), delta).location
        return replace(shape, anchor_mm=anchor)
    moved = checked_translate(shape, delta)
    check_similarity(shape, moved)
    require_new_shape(moved)
    validate_extents(moved)
    return moved


def _controls(g):
    return (g.anchor_mm,) if type(g) is EditableText else locations(g)


def _check_positions(pairs):
    # Within-object checks alone miss two separate holes coalescing after a
    # far-origin translation. Repeated shared endpoints may remain shared.
    for axis in (0, 1):
        order = sorted({(p[axis], q[axis]) for p, q in pairs})
        if any(a < b and c >= d for (a, c), (b, d) in zip(order, order[1:])):
            raise ValueError("平移会折叠或颠倒不同对象的毫米位置。")


def capture_artwork(drawing, entity_ids, anchor_mm):
    items = _selected(drawing, entity_ids)
    _type_budget(items)
    _capture_dependencies(drawing, set(entity_ids))
    layers = _layers(drawing)
    delta = tuple(-v for v in _xy(anchor_mm))
    reserved = {e.id for e in drawing.entities}
    used, copies, pairs = set(), [], []
    # Preserve drawing (paint) order, not the order of clicks.
    chosen = set(entity_ids)
    for e in drawing.entities:
        if e.id not in chosen:
            continue
        layer = _writable(layers.get(e.layer.casefold()))
        used.add(layer.name.casefold())
        require_new_shape(e.geometry)
        g = _move(e.geometry, delta)
        pairs.extend(zip(_controls(e.geometry), _controls(g), strict=True))
        copies.append(replace(e, id=_fresh(reserved), layer=layer.name, geometry=g))
    _check_positions(pairs)
    target_layers = tuple(l for k, l in layers.items() if k in used)
    if "0" not in used:
        target_layers = (Layer("0"),) + target_layers
    template = Drawing(layers=target_layers, entities=tuple(copies))
    validate_artwork(template)
    return template


def _parts(source):
    """Compile only literal chunks and dollar-braced ASCII identifiers."""
    if type(source) is not str or not 1 <= len(source) <= MAX_CHARACTERS:
        raise ValueError("模板文字需为 1–2048 个码点。")
    parts = []
    i = 0
    while (j := source.find("${", i)) != -1:
        end = source.find("}", j + 2)
        if end == -1 or not _NAME.fullmatch(name := source[j+2:end]):
            raise ValueError("模板变量必须形如 ${name}；不支持表达式、属性或格式指令。")
        parts.extend(((False, source[i:j]), (True, name)))
        i = end + 1
    parts.append((False, source[i:]))
    return tuple(parts)


def _checked_rows(rows, names):
    if not 1 <= len(names) <= MAX_VARIABLES:
        raise ValueError("流水号模板须包含 1–16 个具名变量。")
    if type(rows) not in (list, tuple) or not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError("每批需要 1–64 行显式变量。")
    out = []
    for index, row in enumerate(rows, 1):
        if type(row) is not dict or len(row) != len(names) or row.keys() != names:
            raise ValueError(f"第 {index} 行变量与模板不一致；不能忽略或猜测字段。")
        converted = {}
        for name, value in row.items():
            if type(value) is int and abs(value) <= _MAX_INTEGER:
                value = str(value)
            if type(value) is not str or len(value) > MAX_CHARACTERS:
                raise ValueError(f"第 {index} 行只接受有界文字或不超过 18 位的整数。")
            converted[name] = value
        out.append(converted)
    return out


def _expand(parts, row):
    chunks = [row[s] if variable else s for variable, s in parts]
    if sum(map(len, chunks)) > MAX_CHARACTERS:
        raise ValueError("变量展开后的文字超过 2048 个码点，不作截断。")
    return "".join(chunks)


def serial_rows(name, start, increment, count, width):
    """Return a bounded decimal sequence. Width is digits excluding sign; zero = natural."""
    if type(name) is not str or not _NAME.fullmatch(name):
        raise ValueError("变量名须是 1–32 个 ASCII 字母、数字、下划线且不能以数字开头。")
    if (type(start) is not int or abs(start) > _MAX_INTEGER or type(increment) is not int
            or abs(increment) > _MAX_INTEGER or type(count) is not int or not 1 <= count <= MAX_ROWS
            or type(width) is not int or not 0 <= width <= 18 or count > 1 and increment == 0):
        raise ValueError("流水号需有限整数、1–64 行、0–18 位宽；多行步进不能为零。")
    rows = []
    for i in range(count):
        value = start + i * increment
        digits = str(abs(value))
        if abs(value) > _MAX_INTEGER or width and len(digits) > width:
            raise ValueError("流水号超出指定位宽或 18 位范围，不循环、不截断。")
        rows.append({name: ("-" if value < 0 else "") + digits.zfill(width)})
    return rows


def _placements(at_mm, step_mm, n, grid):
    at = _xy(at_mm)
    if grid is None:
        step = _xy(step_mm)
        if n > 1 and not any(step):
            raise ValueError("多份图案的毫米步距不能为零。")
        indices = [(i, i) for i in range(n)]
    else:
        if (step_mm is not None or type(grid) is not dict or grid.keys() != {"order", "span", "pitch_mm"}
                or grid["order"] not in ("row_major", "column_major")
                or type(grid["span"]) is not int or not 1 <= grid["span"] <= MAX_ROWS):
            raise ValueError("网格和线性步距二选一；请给出行优先/列优先、1–64 个换行/列位置及 XY 间距。")
        span = grid["span"]
        step = _xy(grid["pitch_mm"])
        indices = [(i % span, i // span) if grid["order"] == "row_major" else (i // span, i % span)
                   for i in range(n)]
        if any(not pitch and any(index[axis] for index in indices) for axis, pitch in enumerate(step)):
            raise ValueError("网格中实际使用的排版方向须有非零间距。")
    # Compute each destination from its integer grid address, not by repeated
    # float additions. Keep the *requested* signed pitch across wraps for the
    # per-control spacing witness, independently of rounded paper positions.
    placements = []
    seen = set()
    previous = (0, 0)
    for index in indices:
        movement = tuple((i - j) * Fraction(v) for i, j, v in zip(index, previous, step))
        try:
            pos = tuple(float(Fraction(a) + i * Fraction(v)) for i, a, v in zip(index, at, step))
        except OverflowError as exc:
            raise ValueError("排版位置超出可表示范围。") from exc
        if not all(map(isfinite, pos)) or pos in seen:
            raise ValueError("排版位置溢出或多个位置在图纸坐标精度下重合。")
        if placements:
            verify_translation(DesignPoint(placements[-1][0]), DesignPoint(pos), movement)
        placements.append((pos, movement))
        seen.add(pos)
        previous = index
    return placements


def _stage(drawing, template, at_mm, step_mm, rows, grid=None):
    info = validate_artwork(template)
    sources = template.entities
    if rows is None:
        compiled, values = {}, [None]
    else:
        compiled = {e.id: _parts(e.geometry.text) for e in sources if type(e.geometry) is EditableText}
        names = {s for parts in compiled.values() for var, s in parts if var}
        values = _checked_rows(rows, names)
    n = len(values)
    if n * len(sources) > MAX_OUTPUT_ENTITIES:
        raise ValueError("单批最多新增 256 个图元。")
    _type_budget(sources, n)
    placements = _placements(at_mm, step_mm, n, grid)
    layers = _layers(drawing)
    extra = []
    used = {e.layer.casefold() for e in sources}
    for src in template.layers:
        k = src.name.casefold()
        if k not in used:
            continue
        if k not in layers:
            layers[k] = src
            extra.append(src)
        elif _writable(layers[k]).color != src.color:
            raise ValueError(f"目标同名图层 {src.name} 的 ACI 不同；不覆盖图层或改变外观。")
    reserved = {e.id for e in drawing.entities}
    reserved.update(e.id for e in sources)
    reserved.update(k for d in drawing.dimensions for k in d.ids)
    reserved.update(k for op in drawing.cam_operations for k in getattr(op, "entity_ids", ()))
    reserved.update(e.geometry.baseline_id for e in drawing.entities if isinstance(e.geometry, PathText))
    if drawing.r12_source_index is not None:
        reserved.update(x.original_id for x in drawing.r12_source_index.entries)
    added, seen, previous_copy = [], set(), {}
    for (pos, movement), row in zip(placements, values, strict=True):
        pairs, labels = [], []
        for e in sources:
            src = e.geometry
            if e.id in compiled:
                value = _expand(compiled[e.id], row)
                labels.append(value)
                # Validate text at the *final* anchor, not at the source anchor
                # where different line lengths may not even be representable.
                g = replace(src, text=value, anchor_mm=checked_translate(DesignPoint(src.anchor_mm), pos).location)
            else:
                g = _move(src, pos)
            if e.id in previous_copy:
                # Stable row origins alone do not prove that remote object
                # controls actually moved by the requested pitch.
                old = previous_copy[e.id]
                if type(g) is EditableText:
                    verify_translation(DesignPoint(old.anchor_mm), DesignPoint(g.anchor_mm), movement)
                else:
                    verify_translation(old, g, movement, allow_existing_straight_repeats=True)
            previous_copy[e.id] = g
            pairs.extend(zip(_controls(src), _controls(g), strict=True))
            added.append(replace(e, geometry=g, id=_fresh(reserved), layer=layers[e.layer.casefold()].name))
        _check_positions(pairs)
        if row is not None and tuple(labels) in seen:
            raise ValueError("有不同排版行产生相同的完整铭牌文字；未应用。")
        seen.add(tuple(labels))
    candidate = replace(drawing, entities=drawing.entities + tuple(added), layers=drawing.layers + tuple(extra))
    validate_project_metadata(candidate)
    return candidate, tuple(e.id for e in added), dict(copies=n, added_count=len(added),
            placements_mm=[list(pos) for pos, _ in placements], new_layers=[l.name for l in extra],
            layer_names=info["layer_names"], font_requests=info["font_requests"])


def insert_artwork(drawing, template, at_mm):
    return _stage(drawing, template, at_mm, (0, 0), None)


def serial_artwork(drawing, template, at_mm, step_mm, rows, *, grid=None):
    if rows is None:
        raise ValueError("流水号排版需要明确提供行数据。")
    return _stage(drawing, template, at_mm, step_mm, rows, grid)


def _text_targets(drawing, ids):
    items = _selected(drawing, ids)
    layers = _layers(drawing)
    for e in items:
        _writable(layers.get(e.layer.casefold()))
        if type(e.geometry) is not EditableText:
            raise ValueError("请选择普通可编辑文字；不修改轮廓或沿线文字的母版。")
    return items


def _replace_targets(drawing, items, strings, matches):
    changes = {e.id: replace(e, geometry=replace(e.geometry, text=s))
               for e, s in zip(items, strings, strict=True) if s != e.geometry.text}
    if not changes:
        raise ValueError("未找到匹配或替换结果无变化，不产生空历史。")
    candidate = replace(drawing, entities=tuple(changes.get(e.id, e) for e in drawing.entities))
    validate_project_metadata(candidate)
    return candidate, tuple(changes), dict(changed_count=len(changes), row_count=len(items),
                                          match_count=matches, font_requests=_fonts(changes.values()))


def replace_artwork_text(drawing, entity_ids, find, replacement):
    """Case-sensitive nonoverlapping literal matches; only explicitly selected texts."""
    if (type(find) is not str or not 1 <= len(find) <= MAX_CHARACTERS or
            type(replacement) is not str or len(replacement) > MAX_CHARACTERS):
        raise ValueError("查找内容不能为空，查找和替换输入各限 2048 个码点。")
    items = _text_targets(drawing, entity_ids)
    strings, matches = [], 0
    for e in items:
        s = e.geometry.text
        hits = s.count(find)
        if len(s) + hits * (len(replacement) - len(find)) > MAX_CHARACTERS:
            raise ValueError("替换结果超过 2048 个码点，不截断。")
        strings.append(s.replace(find, replacement))
        matches += hits
    return _replace_targets(drawing, items, strings, matches)


def serial_selected_text(drawing, entity_ids, template_text, rows):
    """Apply one field template across existing texts, in explicit selection order."""
    items = _text_targets(drawing, entity_ids)
    parts = _parts(template_text)
    values = _checked_rows(rows, {s for var, s in parts if var})
    if len(values) != len(items):
        raise ValueError("数据行数必须与所选文字对象一一对应。")
    strings = [_expand(parts, row) for row in values]
    if len(set(strings)) != len(strings):
        raise ValueError("编号展开后重复；未应用。")
    return _replace_targets(drawing, items, strings, len(items))
