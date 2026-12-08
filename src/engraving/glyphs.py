"""Shape local font glyphs into closed outlines in workpiece coordinates."""

from collections.abc import Iterator
from unicodedata import category

from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QPainterPath, QTextLayout, QTextOption

from .curve_sampling import flatten_bezier
from .geometry import Point, Polyline, Vertex, number, point, positive_radius, validate_extents


_FONT_PIXELS = 1024
_CHORD_ERROR_MM = 0.005
_MAX_VERTICES = 250_000
_MAX_SPACING_PIXELS = 16_384


def _path_contours(path: QPainterPath, scale: float, remaining: int) -> Iterator[list[Point]]:
    def at(index: int) -> Point:
        element = path.elementAt(index)
        return number(element.x * scale), number(-element.y * scale)

    elements = QPainterPath.ElementType
    index = 0
    points = []
    while index < path.elementCount():
        kind = path.elementAt(index).type
        if kind == elements.MoveToElement:
            if points:
                yield points
            points = [at(index)]
            remaining -= 1
        elif kind == elements.LineToElement:
            points.append(at(index))
            remaining -= 1
        elif kind == elements.CurveToElement:
            controls = (points[-1], at(index), at(index + 1), at(index + 2))
            points_from_curve = flatten_bezier(controls, _CHORD_ERROR_MM)
            for curve_point in points_from_curve:
                points.append(curve_point)
                remaining -= 1
                if remaining < 0:
                    raise ValueError("字形轮廓的顶点数量超过上限。")
            index += 2
        else:
            raise ValueError("无法读取字形中的曲线段。")
        if remaining < 0:
            raise ValueError("字形轮廓的顶点数量超过上限。")
        index += 1
    if points:
        yield points


def text_contours(text: str, font_family: str, height_mm: float, baseline_mm: Point, *,
                  alignment: str = "left", letter_spacing_mm: float = 0) -> tuple[Polyline, ...]:
    """Shape one line with a nominal em height and anchor its typographic advance."""
    if (not isinstance(text, str) or not text.strip()
            or any(category(character) in {"Cc", "Cs", "Zl", "Zp"} for character in text)):
        raise ValueError("请输入一行文字。")
    if not isinstance(font_family, str) or not font_family.strip():
        raise ValueError("请选择本机字体。")
    if alignment not in ("left", "center", "right"):
        raise ValueError("文字对齐必须是左对齐、居中或右对齐。")
    spacing = number(letter_spacing_mm)
    height = positive_radius(height_mm)
    scale = height / _FONT_PIXELS
    if scale == 0 or not 0 <= spacing <= 16 * height:
        raise ValueError("附加字距必须非负，且不超过字高的 16 倍。")
    spacing_pixels = min(spacing / scale, _MAX_SPACING_PIXELS)
    baseline_x, baseline_y = point(baseline_mm)
    if not isinstance(QGuiApplication.instance(), QGuiApplication):
        raise ValueError("文字轮廓需要在图形应用中生成。")
    family_names = {family.casefold(): family for family in QFontDatabase.families()}
    family = family_names.get(font_family.strip().casefold())
    if family is None:
        raise ValueError(f"本机没有字体「{font_family}」。")
    font = QFont(family)
    font.setPixelSize(_FONT_PIXELS)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.NoFontMerging | QFont.StyleStrategy.PreferOutline)
    if spacing:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing_pixels)

    layout = QTextLayout(text, font)
    options = QTextOption()
    options.setWrapMode(QTextOption.WrapMode.NoWrap)
    layout.setTextOption(options)
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(1e9)
    layout.endLayout()
    baseline = line.y() + line.ascent()
    if alignment != "left":
        advance = number(line.horizontalAdvance() * scale)
        baseline_x = number(baseline_x - advance / (2 if alignment == "center" else 1))
    original_characters = {}
    offset = 0
    for character in text:
        original_characters[offset] = character
        offset += 2 if ord(character) > 0xFFFF else 1

    flags = QTextLayout.GlyphRunRetrievalFlag
    glyph_runs = layout.glyphRuns(
        0, -1, flags.RetrieveGlyphIndexes | flags.RetrieveGlyphPositions | flags.RetrieveStringIndexes,
    )
    outlines = []
    remaining = _MAX_VERTICES
    for run in glyph_runs:
        font_outline = run.rawFont()
        for glyph, position, source in zip(run.glyphIndexes(), run.positions(), run.stringIndexes(), strict=True):
            character = original_characters[source]
            path = font_outline.pathForGlyph(glyph)
            empty_outline = path.isEmpty()
            if glyph == 0 or (empty_outline and not character.isspace()):
                raise ValueError(f"字体「{family}」缺少字形轮廓 U+{ord(character):04X}。")
            if empty_outline:
                continue
            x = number(baseline_x + position.x() * scale)
            y = number(baseline_y - (position.y() - baseline) * scale)
            for contour in _path_contours(path, scale, remaining):
                remaining -= len(contour)
                vertices = []
                for dx, dy in contour:
                    vertex = Vertex(number(x + dx), number(y + dy))
                    if not vertices or vertex != vertices[-1]:
                        vertices.append(vertex)
                if len(vertices) > 1 and vertices[0] == vertices[-1]:
                    vertices.pop()
                if len(set(vertices)) < 3:
                    raise ValueError("字形轮廓小于当前位置可表达的几何精度。")
                outline = Polyline(tuple(vertices), closed=True)
                validate_extents(outline)
                outlines.append(outline)
    if not outlines:
        raise ValueError("文字没有可用的字形轮廓。")
    return tuple(outlines)
