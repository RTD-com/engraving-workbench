"""Enclose an analytic directed XY circular sweep using rational bounds."""

from dataclasses import dataclass
from fractions import Fraction as F
from functools import lru_cache

type Interval = tuple[F, F]
type Ray = tuple[Interval, Interval]
# Decimal enclosure of pi; bounded Taylor terms below never use libm.
_PI_LO = F("3.14159265358979323846264338327950288")
_PI_HI = F("3.14159265358979323846264338327950289")
_SCALE = 1 << 128
_AXES = ((1, 0), (0, 1), (-1, 0), (0, -1))


def _ceil_ratio(a, b):
    return -((-a) // b)


def _series(angle_lo: int, angle_hi: int, parity: int) -> Interval:
    """Number intervals in units 2^-128; include the alternating remainder."""
    square_lo = (angle_lo * angle_lo) // _SCALE
    square_hi = _ceil_ratio(angle_hi * angle_hi, _SCALE)
    term_lo, term_hi = (angle_lo, angle_hi) if parity else (_SCALE, _SCALE)
    lo, hi = term_lo, term_hi
    for n in range(1, 21):
        power = 2 * n + parity
        divisor = _SCALE * power * (power - 1)
        term_lo = (term_lo * square_lo) // divisor
        term_hi = _ceil_ratio(term_hi * square_hi, divisor)
        if n == 20:
            # Remaining alternating tail is positive and <= its first term.
            hi += term_hi
        elif n % 2:
            lo, hi = lo - term_hi, hi - term_lo
        else:
            lo, hi = lo + term_lo, hi + term_hi
    return F(lo, _SCALE), F(hi, _SCALE)


@lru_cache(maxsize=512)
def _ray(degrees: F) -> Ray:
    quadrant, tail = divmod(degrees % 360, 90)
    if tail == 0:
        x, y = map(F, _AXES[quadrant])
        return (x, x), (y, y)
    # Exact quadrant reductions keep the series on [0, pi/2]; from the
    # first omitted term onward magnitudes decrease (ratio < 1).
    low = tail * _PI_LO * _SCALE / 180
    high = tail * _PI_HI * _SCALE / 180
    low, high = low.numerator // low.denominator, _ceil_ratio(high.numerator, high.denominator)
    cos, sin = ((max(F(0), a), min(F(1), b)) for a, b in (_series(low, high, 0), _series(low, high, 1)))
    neg_cos, neg_sin = (-cos[1], -cos[0]), (-sin[1], -sin[0])
    return ((cos, sin), (neg_sin, cos), (neg_cos, neg_sin), (sin, neg_cos))[quadrant]


def _contact_ray(degrees: F, enclosure: Ray) -> Ray:
    """Refine the one exactly rational half component for nominal contact."""
    quadrant, tail = divmod(degrees % 360, 90)
    if tail == 30:  # sin(30°) = 1/2
        axis = 1
    elif tail == 60:  # cos(60°) = 1/2
        axis = 0
    else:
        return enclosure
    x, y = _AXES[(quadrant + axis) % 4]
    if x:
        half = F(x, 2)
        return (half, half), enclosure[1]
    half = F(y, 2)
    return enclosure[0], (half, half)


def _lower_dot(ray: Ray, x: F, y: F) -> F:
    return x * ray[0][x < 0] + y * ray[1][y < 0]


@dataclass(frozen=True, slots=True)
class ArcSweep:
    center: tuple[F, F]
    radius: F
    first: Ray
    last: Ray
    span: F
    bounds: tuple[F, F, F, F]

    @classmethod
    def make(cls, center, radius, start, sweep):
        # The CCW interval describes the set swept in either direction. Its
        # origin is the declared end for clockwise motion, not the short arc.
        first_angle = start if sweep > 0 else start + sweep
        first_angle %= 360
        span = abs(sweep)
        last_angle = first_angle + span
        first, last = _ray(first_angle), _ray(last_angle % 360)
        directions = (first, last, *(_ray(F(deg)) for deg in (0, 90, 180, 270)
                                      if (deg - first_angle) % 360 <= span))
        xlo, xhi = min(ray[0][0] for ray in directions), max(ray[0][1] for ray in directions)
        ylo, yhi = min(ray[1][0] for ray in directions), max(ray[1][1] for ray in directions)
        cx, cy = center
        bounds = (cx + radius*xlo, cy + radius*ylo, cx + radius*xhi, cy + radius*yhi)
        # The existing whole-arc stock envelope remains unchanged. Tighten
        # only the evidence rays for contact at an exact known angle.
        return cls(center, radius, _contact_ray(first_angle, first), _contact_ray(last_angle, last), span, bounds)

    def touches(self, x, y, cutter, cutter_squared):
        x, y = x - self.center[0], y - self.center[1]
        d2 = x*x + y*y
        nearest, farthest = max(F(0), self.radius - cutter), self.radius + cutter
        if not nearest*nearest <= d2 <= farthest*farthest:
            return False
        if self.span == 360 or d2 == 0:
            return True
        a = _lower_dot(self.first, y, -x)  # cross(first, p)
        b = _lower_dot(self.last, -y, x)  # cross(p, last)
        inside = (min(a, b) if self.span <= 180 else max(a, b)) >= 0
        if inside:
            return True
        # Otherwise the closest point is an endpoint, or sector inclusion
        # was uncertain. Only count a point if an endpoint proves contact.
        dot = max(_lower_dot(self.first, x, y), _lower_dot(self.last, x, y))
        return d2 + self.radius*self.radius - 2*self.radius*dot <= cutter_squared
