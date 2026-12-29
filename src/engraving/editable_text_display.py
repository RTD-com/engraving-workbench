"""Ephemeral Qt display for a portable text master. No glyph paths enter the document.

Horizontal rows use the local shaping engine (including bidi/ligatures); vertical
columns are *upright cells*, not a claim of OpenType vertical layout. Every font
candidate is explicitly named. Never accept Qt's quiet replacement of a family.
"""
from dataclasses import dataclass
from math import isfinite
import unicodedata

from PySide6.QtCore import QRectF, QThread, Qt
from PySide6.QtGui import (QFontDatabase, QFontMetricsF, QGuiApplication, QPainterPath, QRawFont,
                           QTextLayout, QTextOption, QTransform)

from .editable_text import EditableText
from .glyphs import local_outline_font


_MAX_PATH_ELEMENTS = 120_000
_MAX_GLYPHS = 8_192


class _Unavailable(Exception):
    def __init__(self, status, message, missing=()):
        super().__init__(message)
        self.status = status
        self.missing = tuple(missing)


@dataclass
class Display:
    path: QPainterPath  # scene coordinates: +X right, +Y down
    report: dict


def _frame(master):
    l, b, r, t = master.layout_box_mm()
    rect = QRectF(l, -t, r-l, t-b)
    path = QPainterPath()
    path.addRect(rect)
    path.moveTo(rect.topLeft())
    path.lineTo(rect.bottomRight())
    path.moveTo(rect.topRight())
    path.lineTo(rect.bottomLeft())
    return path


def _upright_cell(c):
    """No silent decomposition into single glyphs for a joining/combined script."""
    name = unicodedata.name(c, "")
    return (c.isspace() or c.isascii() or
            unicodedata.category(c)[0] not in {"M", "C"} and name.startswith(
                ("CJK ", "IDEOGRAPHIC ", "HIRAGANA ", "KATAKANA ", "HANGUL SYLLABLE ",
                 "LATIN ", "FULLWIDTH ", "HALFWIDTH KATAKANA LETTER ")))


def _shape(master, family, available_elements):
    h, spacing = master.height_mm, master.letter_spacing_mm
    base = local_outline_font(family)
    face = QRawFont.fromFont(base)
    if not face.isValid() or face.familyName().casefold() != family.casefold():
        raise _Unavailable("missing_font", "本机未返回指定字体的确切字面。")
    # A renderer may drop a missing scalar completely, so inspecting glyph 0
    # alone cannot prove every requested visible character has a nominal glyph.
    required = {ch for ch in master.text if not ch.isspace() and unicodedata.category(ch) != "Cf"}
    absent = sorted(ord(ch) for ch in required if not face.supportsCharacter(ord(ch)))
    if absent:
        raise _Unavailable("missing_glyph", "指定字体不能覆盖全部字符。", absent)
    fm = QFontMetricsF(base)
    em = fm.ascent() + fm.descent()
    if not isfinite(em) or em <= 0 or not isfinite(h/em) or h/em == 0:
        raise _Unavailable("display_limit", "当前字号或字体度量不适合显示。")
    scale = h / em
    # qt stores spacing in fixed point. Never silently clamp outside our supported range.
    px_spacing = spacing/scale if master.direction == "horizontal" else 0.0
    if not isfinite(px_spacing) or px_spacing > 16384:
        raise _Unavailable("display_limit", "字距超出本机文字预览支持范围，母版仍保留。")
    font = local_outline_font(family, px_spacing)
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    missing, count, cost = set(), 0, 0
    options = QTextOption()
    options.setWrapMode(QTextOption.WrapMode.NoWrap)
    options.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute)
    flags = QTextLayout.GlyphRunRetrievalFlag
    flags = flags.RetrieveGlyphIndexes | flags.RetrieveGlyphPositions | flags.RetrieveStringIndexes
    for row, content in enumerate(master.text.split("\n")):
        if not content.strip():
            continue
        horizontal = master.direction == "horizontal"
        for col, part in enumerate((content,) if horizontal else content):
            if not part.strip():
                continue
            u16, source = 0, {}
            for ch in part:
                source[u16] = ch
                u16 += 2 if ord(ch) > 0xffff else 1
            layout = QTextLayout(part, font)
            layout.setTextOption(options)
            layout.beginLayout()
            line = layout.createLine()
            # No wrapping; natural width (not a billion-pixel RTL virtual edge).
            if not line.isValid():
                layout.endLayout()
                raise _Unavailable("unsupported_layout", "本机未能排版此文字。")
            line.setNumColumns(u16)
            layout.endLayout()
            runpath = QPainterPath()
            runpath.setFillRule(Qt.FillRule.WindingFill)
            runs = layout.glyphRuns(0, -1, flags)
            for run in runs:
                face = run.rawFont()
                # Enumerated foundry-qualified families may not equal the raw
                # face name. Be conservative, never silently accept a substitute.
                if not face.isValid() or face.familyName().casefold() != family.casefold():
                    raise _Unavailable("missing_font", "实际排版字体与指定字体族不一致。")
                ids, positions, indices = run.glyphIndexes(), run.positions(), run.stringIndexes()
                count += len(ids)
                if count > _MAX_GLYPHS or len(ids) != len(positions) or len(ids) != len(indices):
                    raise _Unavailable("display_limit", "字形数或排版映射超出支持范围。")
                for glyph, pos, idx in zip(ids, positions, indices, strict=True):
                    ch = source.get(idx)
                    if ch is None:
                        raise _Unavailable("unsupported_layout", "无法把本机字形对应回文字母版。")
                    if glyph == 0:
                        missing.add(ord(ch))
                        continue
                    ink = face.pathForGlyph(glyph)
                    if ink.isEmpty():
                        if not ch.isspace() and unicodedata.category(ch) != "Cf":
                            missing.add(ord(ch))
                        continue
                    cost += ink.elementCount()
                    if cost > min(_MAX_PATH_ELEMENTS, available_elements):
                        raise _Unavailable("display_limit", "本机文字显示路径超过复杂度上限。")
                    runpath.addPath(ink.translated(pos.x(), pos.y()))
            if runpath.isEmpty():
                if not missing and any(unicodedata.category(c) != "Cf" and not c.isspace() for c in part):
                    raise _Unavailable("missing_glyph", "未取得此行可显示的字形。")
                continue
            # Fit only ink overhangs into the portable row/cell. Do not enlarge
            # proportional Latin text to the width of full em cells.
            cell_w = (len(part)*h + (len(part)-1)*spacing) if horizontal else h
            inkbox = runpath.boundingRect()
            left, top = min(0.0, inkbox.left()), min(0.0, inkbox.top())
            width = max(inkbox.right(),0.0)-left
            height = max(em,inkbox.bottom())-top
            if not all(map(isfinite, (cell_w, width, height))) or cell_w <= 0 or height <= 0:
                raise _Unavailable("display_limit", "文字显示超出数值范围。")
            fit = min(scale, cell_w/width if width else scale, h/height)
            x = 0 if horizontal else -row*(h + master.line_spacing_mm)
            y = row*(h + master.line_spacing_mm) if horizontal else col*(h + spacing)
            if not all(map(isfinite,(cell_w, width, height, fit, x, y))) or fit <= 0:
                raise _Unavailable("display_limit", "文字显示超出数值范围。")
            path.addPath(QTransform(fit, 0, 0, fit, x-left*fit, y-top*fit).map(runpath))
    if missing:
        raise _Unavailable("missing_glyph", "字体缺少可显示字形。", sorted(missing))
    if path.isEmpty():
        raise _Unavailable("missing_glyph", "没有可显示的字形。")
    rect = path.boundingRect()
    path.translate(master.anchor_mm[0], -master.anchor_mm[1])
    mapped = path.boundingRect()
    if not all(map(isfinite, (mapped.left(), mapped.right(), mapped.top(), mapped.bottom()))) or (
            rect.width() and not mapped.width()) or (rect.height() and not mapped.height()):
        raise _Unavailable("display_limit", "当前位置不能可靠显示字形。")
    return path


def render_text(master: EditableText, *, available_elements=_MAX_PATH_ELEMENTS) -> Display:
    from .path_text import PathText
    if isinstance(master, PathText):
        from .path_text_display import render_path_text
        return render_path_text(master, available_elements=available_elements)
    report = dict(requested_family=master.font_family, fallback_family=master.fallback_family,
                  used_family=None, missing_codepoints=[], attempts=[], license_status="not_checked",
                  machining_geometry=False, layout="shaped_rows" if master.direction=="horizontal" else "upright_cells")
    def unresolved(status, message):
        return Display(_frame(master), {**report, "status":status, "message":message})
    if available_elements <= 0:
        return unresolved("display_limit", "画布文字显示预算已用完；字格占位不影响母版。")
    app = QGuiApplication.instance()
    if not isinstance(app,QGuiApplication) or QThread.currentThread() != app.thread():
        return unresolved("unavailable", "无可用的本机图形字体环境；显示字格占位，保留可编辑内容。")
    if any(0xfe00 <= ord(c) <= 0xfe0f or 0xe0100 <= ord(c) <= 0xe01ef for c in master.text):
        return unresolved("unsupported_layout", "无法核实此字体的变体选择符字形；显示占位而非猜测变体。")
    if master.direction == "vertical" and any(c!="\n" and not _upright_cell(c) for c in master.text):
        return unresolved("unsupported_layout", "正立竖排不拆分组合字符或复杂文字；仅显示占位。")
    families = {name.casefold():name for name in QFontDatabase.families()}
    failures = []
    for key, requested in (("primary",master.font_family),("substituted",master.fallback_family)):
        if requested is None:
            continue
        family = families.get(requested.casefold())
        try:
            if family is None:
                raise _Unavailable("missing_font","未找到此字体族。")
            path = _shape(master, family, available_elements)
        except _Unavailable as exc:
            codes = [f"U+{n:04X}" for n in exc.missing[:32]]
            attempts = dict(family=requested, status=exc.status, missing_codepoints=codes,
                            missing_count=len(exc.missing))
            report["attempts"].append(attempts)
            failures.append(exc)
            if exc.status not in ("missing_font","missing_glyph"):
                return unresolved(exc.status,str(exc))
            continue
        message = ("显示指定字体" if key=="primary" else "整段显示显式替代字体") + f"：{family}。"
        return Display(path,{**report,"status":key,"message":message,"used_family":family})
    failure = next((e for e in failures if e.status == "missing_glyph"),failures[0])
    report["missing_codepoints"] = [f"U+{n:04X}" for n in failure.missing[:32]]
    return unresolved(failure.status,str(failure) + " 原文未改；交叉框仅为显示占位。")


def font_report(master: EditableText) -> dict:
    """Read-only, host-specific diagnostic. Never persist as evidence of a face or license."""
    return render_text(master).report
