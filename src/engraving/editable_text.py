"""Portable design text. Store the user's words, not the host's glyphs or fonts."""

from dataclasses import dataclass
from math import isfinite, ulp
import unicodedata


TEXT_FIELDS = frozenset(("anchor_mm", "text", "font_family", "fallback_family", "direction",
                         "height_mm", "letter_spacing_mm", "line_spacing_mm"))
MAX_CHARACTERS = 2048
MAX_LINES = 128


def _mm(value):
    if type(value) not in (int, float):
        raise ValueError("文字毫米参数须为有限数。")
    original = value
    try:
        value = float(value)
    except OverflowError as error:
        raise ValueError("文字毫米参数超出范围。") from error
    if not isfinite(value):
        raise ValueError("文字毫米参数须为有限数。")
    if type(original) is int and value != original:
        raise ValueError("文字毫米整数超出精确表示范围。")
    return value


def _font(value):
    # Family names are identifiers, never font paths or remote URLs.
    if (type(value) is not str or not 1 <= len(value) <= 128 or not value.strip()
            or value.strip() != value or any(c in "/\\:" or unicodedata.category(c)[0] == "C"
                                             for c in value)):
        raise ValueError("须提供明确的字体族名称，不接受文件路径或网址。")
    return value


@dataclass(frozen=True, slots=True)
class EditableText:
    anchor_mm: tuple[float, float]
    text: str
    font_family: str
    fallback_family: str | None
    direction: str
    height_mm: float
    letter_spacing_mm: float
    line_spacing_mm: float

    def __post_init__(self):
        if type(self.anchor_mm) not in (tuple, list) or len(self.anchor_mm) != 2:
            raise ValueError("文字基点需要二维毫米坐标。")
        object.__setattr__(self, "anchor_mm", tuple(_mm(v) for v in self.anchor_mm))
        for key in ("height_mm", "letter_spacing_mm", "line_spacing_mm"):
            object.__setattr__(self, key, _mm(getattr(self, key)))
        if self.height_mm <= 0 or min(self.letter_spacing_mm, self.line_spacing_mm) < 0:
            raise ValueError("字高应为正，字距及行距为非负的附加毫米数。")
        if (type(self.text) is not str or not 1 <= len(self.text) <= MAX_CHARACTERS
                or not self.text.strip() or self.text.count("\n") >= MAX_LINES):
            raise ValueError("请提供非空文字；每对象最多 2048 个 Unicode 码点、128 行。")
        if any(c != "\n" and unicodedata.category(c) in {"Cc", "Cs", "Zl", "Zp"} for c in self.text):
            raise ValueError("换行使用 LF；文字不能包含制表符、代理项或其他控制字符。")
        if self.direction not in ("horizontal", "vertical"):
            raise ValueError("文字方向只接受 horizontal 或 vertical。")
        _font(self.font_family)
        if self.fallback_family is not None and _font(self.fallback_family).casefold() == self.font_family.casefold():
            raise ValueError("替代字体不能与指定字体相同。")
        self.layout_box_mm()  # Reject nonfinite or locally indistinguishable logical cells.

    def as_fields(self):
        return dict(anchor_mm=list(self.anchor_mm), text=self.text, font_family=self.font_family,
                    fallback_family=self.fallback_family, direction=self.direction, height_mm=self.height_mm,
                    letter_spacing_mm=self.letter_spacing_mm, line_spacing_mm=self.line_spacing_mm)

    def layout_box_mm(self):
        """Logical design grid (xmin,ymin,xmax,ymax), not measured ink or machining geometry.

        First logical cell's upper left is the anchor. Lines descend, vertical columns
        progress to the left. Blank lines take a row/column. One nominal cell per code
        point; a real face's shaping, overhangs and grapheme clusters can differ.
        """
        lines = self.text.split("\n")
        advance = self.height_mm + self.letter_spacing_mm
        pitch = self.height_mm + self.line_spacing_mm
        x, y = self.anchor_mm
        nx = max(map(len, lines)) - 1
        ny = len(lines) - 1
        h = self.height_mm
        if (not isfinite(advance) or not isfinite(pitch)
                or (nx and self.letter_spacing_mm and advance == h)
                or (ny and self.line_spacing_mm and pitch == h)):
            raise ValueError("文字间距超出可表示范围。")
        if self.direction == "horizontal":
            xmin, ymin, xmax, ymax = x, y - ny * pitch - h, x + nx * advance + h, y
        else:
            xmin, ymin, xmax, ymax = x - ny * pitch, y - nx * advance - h, x + h, y
        if (not all(map(isfinite, (xmin, ymin, xmax, ymax, xmax - xmin, ymax - ymin)))
                or not (xmin < xmax and ymin < ymax)
                or not (xmin + h > xmin and xmax - h < xmax and ymin + h > ymin and ymax - h < ymax)):
            raise ValueError("当前位置不能区分文字字格；请缩小坐标或改变字高。")
        # A positive layout gap must not become two touching cells merely because
        # the anchor is far from the origin. This is a float-representation limit,
        # not a fixed world-space tolerance. Only test gaps actually used.
        x_resolution, y_resolution = max(ulp(xmin), ulp(xmax)), max(ulp(ymin), ulp(ymax))
        inline, across = ((x_resolution, y_resolution) if self.direction == "horizontal"
                          else (y_resolution, x_resolution))
        if ((nx and 0 < self.letter_spacing_mm < 2 * inline)
                or (ny and 0 < self.line_spacing_mm < 2 * across)):
            raise ValueError("文字非零字距或行距在当前位置不能可靠区分。")
        return xmin, ymin, xmax, ymax


def make_editable_text(fields):
    if type(fields) is not dict or fields.keys() != TEXT_FIELDS:
        raise ValueError("文字对象字段必须完整且不含未知参数。")
    return EditableText(**fields)
