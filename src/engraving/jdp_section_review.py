"""Explicit section review for mixed design imports. Never decode CAM records here."""
from dataclasses import dataclass, field
from math import dist, isfinite

from . import jdp
from .geometry import MAX_CURVE_STEPS, make_curve_chain, make_polyline

MAX_LINK_MM = 0.01


@dataclass
class SectionReview:
    remaining: int
    objects: int = 0
    source_spans: int = 0
    links: int = 0
    max_gap_mm: float = 0.
    examples: list = field(default_factory=list)

    def report(self):
        return dict(objects=self.objects, source_spans=self.source_spans, links=self.links,
                    max_gap_mm=self.max_gap_mm, limit_mm=MAX_LINK_MM,
                    examples=self.examples, examples_truncated=self.links > len(self.examples))

    def decode(self, data, start, end):
        closed, count, pos = jdp._composite_header(data, start, end)
        if count > MAX_CURVE_STEPS:
            raise jdp._unsupported(start, "复合曲线子段过多。")
        # The frame index already charged one step per section.
        budget = min(MAX_CURVE_STEPS, self.remaining + count)
        steps = []
        first = last = None

        def append(step, *, link=False):
            nonlocal last
            if len(steps) >= budget:
                raise jdp._unsupported(start, "曲线展开或补接后超过段数上限。")
            if last == step["end"]:
                raise jdp._unsupported(start, "不支持首尾锚点重合的单段。")
            steps.append(step)
            if not link:
                self.source_spans += 1
            last = step["end"]

        def connect(point):
            nonlocal first, last
            if first is None:
                first = last = point
            elif last != point:
                gap = dist(last, point)
                if gap > MAX_LINK_MM:
                    raise jdp._unsupported(start, f"相邻端点间距 {gap:.8g} mm 超出复核上限。")
                if len(self.examples) < 16:
                    self.examples.append(dict(object_offset=start-jdp._OBJECT.size, step=len(steps),
                                              start=last, end=point, gap_mm=gap))
                self.links += 1
                self.max_gap_mm = max(self.max_gap_mm, gap)
                append(dict(kind="line", end=point), link=True)

        for _ in range(count):
            kind, = jdp._read(jdp._UINT16, data, pos, end)
            if kind == jdp._ARC_SEGMENT:
                arc, pos = jdp._segment(data, pos, end)
                connect(arc.start)
                append(dict(kind="arc", end=arc.end, bulge=arc.bulge))
                continue
            if kind not in (jdp._LINE_SEGMENT, jdp._CURVE_SEGMENT):
                raise jdp._unsupported(pos, "未识别的设计子段。")
            n, = jdp._read(jdp._UINT16, data, pos+2, end)
            cubic = kind == jdp._CURVE_SEGMENT
            stride = 3 if cubic else 1
            if n < stride+1 or (n-1) % stride or (n-1)//stride > budget-len(steps):
                raise jdp._unsupported(pos, "曲线或折线点数无效或超出上限。")
            pos += 4
            points = []
            flags = []
            for _point in range(n):
                x, y, flag = jdp._read(jdp._CURVE_POINT, data, pos, end)
                if not isfinite(x) or not isfinite(y):
                    raise jdp._invalid(pos, "设计子段坐标不是有限数。")
                points.append((x,y))
                flags.append(flag)
                pos += jdp._CURVE_POINT.size
            # A previously supported open format uses 1 only at the first anchor.
            marked = cubic and flags == [1 if i == 0 else 0 if i == n-1 or i%3 else 2
                                          for i in range(n)]
            if not marked and any(f not in ((0,2) if cubic else (0,)) for f in flags):
                raise jdp._unsupported(pos-n*jdp._CURVE_POINT.size, "未确认的设计点标记。")
            connect(points[0])
            for i in range(stride, n, stride):
                if cubic:
                    append(dict(kind="cubic", end=points[i], out_control=points[i-2],
                                in_control=points[i-1]))
                else:
                    append(dict(kind="line", end=points[i]))
        if pos != end:
            raise jdp._unsupported(pos, "设计曲线有未识别的剩余字节。")
        if closed:
            connect(first)
        self.remaining -= len(steps)-count
        self.objects += 1
        try:
            chain = make_curve_chain(first, steps, closed)
            if any(s.handles for s in chain.steps):
                return chain
            # Straight/arc-only chains use the native signed bulge representation.
            vertices = []
            a = chain.start
            for step in chain.steps:
                vertices.append((*a, step.bulge))
                a = step.end
            if not closed:
                vertices.append(a)
            return make_polyline(vertices, closed)
        except (ValueError, OverflowError) as error:
            raise jdp._invalid(start, str(error)) from error
