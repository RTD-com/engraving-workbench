"""Read-only region checking on explicit native rims and supported keepouts."""

from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN
from fractions import Fraction
from itertools import combinations

from . import (
    cam, engraving_intent, pocket, pocket_channel_review, pocket_convex_island, pocket_cutout_islands, pocket_l_island,
    pocket_l_perimeter, pocket_mixed_islands, pocket_rectangular_island,
    pocket_slanted, pocket_slanted_islands, pocket_u_island, regions,
)
from .document import WorkbenchError
from .geometry import Circle, Polyline, positive_radius
from .segments import EPSILON

MAX_ISLANDS = pocket.MAX_ISLANDS
MAX_VERTICES = 128
XY_LIMIT_MM = 1_000_000
_S18_IDENTIFIERS = {
    "annular_pocket": pocket.identify_annular,
    "eccentric_pocket": pocket.identify_eccentric,
    "pocket_raster": pocket.identify,
    pocket_cutout_islands.MODE: pocket_cutout_islands.identify,
    pocket_slanted_islands.MODE: pocket_slanted_islands.identify,
    pocket_rectangular_island.MODE: pocket_rectangular_island.identify,
    pocket_rectangular_island.PAIR_MODE: pocket_rectangular_island.identify_pair,
    pocket_convex_island.MODE: pocket_convex_island.identify,
    pocket_l_island.MODE: pocket_l_island.identify,
    pocket_u_island.MODE: pocket_u_island.identify,
    pocket_l_perimeter.MODE: pocket_l_perimeter.identify,
    pocket_l_perimeter.PAIR_MODE: pocket_l_perimeter.identify_pair,
    pocket_mixed_islands.MODE: pocket_mixed_islands.identify,
}
S18_CANDIDATE_MODES = tuple(_S18_IDENTIFIERS)
_EPS = Fraction(EPSILON)


@dataclass(frozen=True, slots=True)
class _RoundGap:
    offset: Fraction
    radicand: Fraction
    radical_sign: int
    edge_index: int | None


def _error(code, text):
    return WorkbenchError(code, text)


def _object_ids(pocket_id, island_ids):
    if (type(pocket_id) is not str or not 1 <= len(pocket_id) <= 128 or type(island_ids) is not list
            or not 1 <= len(island_ids) <= MAX_ISLANDS
            or not all(type(key) is str and 1 <= len(key) <= 128 for key in island_ids)
            or pocket_id in island_ids or len(set(island_ids)) != len(island_ids)):
        raise _error("INVALID_ARGUMENT", f"须明确列出一个口袋外框及 1 至 {MAX_ISLANDS} 个不重复的保留岛。")
    return [pocket_id, *island_ids]


def _select(intent, doc, ids):
    by_id = {row["entity_id"]: row for row in intent["rows"]}
    entities = {e.id: e for e in doc.drawing.entities if e.id in ids}
    for index, key in enumerate(ids):
        row = by_id.get(key)
        role = "pocket" if index == 0 else "island"
        current_roles = (None, "region") if index == 0 else (None,)
        if (row is None or row["role"] != role or not row["layer_visible"] or row["layer_locked"]
                or row["stored_contour_role"] not in current_roles):
            raise _error("ENGRAVING_REGION_TARGET", f"对象 {key} 未以允许的当前角色显式分配给本区域。")
    return [(entities[key], by_id[key]) for key in ids]


def _identity(row):
    return {k: row[k] for k in ("entity_id", "entity_type", "source_geometry_hash", "source_closed", "endpoint_state")} | {
        "preview_closure_applied": False,
    }


def _circle(shape):
    try:
        origin = tuple(map(Fraction, shape.center))
        radius = Fraction(shape.radius)
    except (ValueError, OverflowError):
        raise _error("INVALID_ENGRAVING_REGION", "圆心或半径数值不可用。") from None
    if (any(abs(value) > XY_LIMIT_MM for value in origin) or not _EPS < radius <= XY_LIMIT_MM
            or any(x + shape.radius == x or x - shape.radius == x for x in shape.center)):
        raise _error("INVALID_ENGRAVING_REGION", "圆心或半径超出本次二维拓扑的表示范围。")
    return origin, radius


def _native_linear_ring(shape):
    return isinstance(shape, Polyline) and shape.closed and not any(v.bulge for v in shape.vertices)


def _polygon(shape, label="外框"):
    if len(shape.vertices) > MAX_VERTICES:
        raise _error("TOO_COMPLEX", f"环形复核最多检查 {MAX_VERTICES} 个原直边{label}顶点。")
    points = tuple(tuple(map(Fraction, v.xy)) for v in shape.vertices)
    if any(abs(x) > XY_LIMIT_MM for pos in points for x in pos):
        raise _error("INVALID_ENGRAVING_REGION", f"{label}坐标超出本次二维拓扑的表示范围。")
    count = len(points)
    edges = tuple(zip(points, points[1:] + points[:1], strict=True))
    if count < 3 or len(set(points)) != count:
        return None, "DEGENERATE_PERIMETER"
    for i, (b, c) in enumerate(edges):
        a = points[i-1]
        if (not pocket_slanted._cross(a, b, c)
                and pocket_slanted._dot(pocket_slanted._delta(b, a), pocket_slanted._delta(c, b)) < 0):
            return None, "ADJACENT_BACKTRACK"
    for a, b in combinations(range(count), 2):
        if b - a not in (1, count - 1) and pocket_slanted._intersects(*edges[a], *edges[b]):
            return None, "SELF_CONTACT_OR_CROSSING"
    try:
        regions.validate_simple_ring(shape)
    except (ValueError, OverflowError):
        return None, "ANALYTIC_RING_NOT_VERIFIED"
    return edges, None


def _sq_distance(a, b):
    dx, dy = (x - y for x, y in zip(a, b, strict=True))
    return dx * dx + dy * dy


def _to_circle(rim, island):
    center, radius = rim
    child, protected_radius = island
    distance = _sq_distance(center, child)
    difference = radius - protected_radius
    if difference < 0:
        return "not_contained", distance
    if difference == 0 and distance == 0:
        return "coincident", distance
    threshold = difference * difference
    return ("strict_inside" if distance < threshold else
            "touching" if distance == threshold else "not_contained"), distance


def _to_polygon(edges, island):
    center, radius = island
    distance, index = min((pocket_slanted._point_segment_sq(center, a, b), i)
                          for i, (a, b) in enumerate(edges))
    if distance == radius * radius:
        return "touching", index, distance
    if pocket_slanted._inside(center, edges) and distance > radius * radius:
        return "strict_inside", index, distance
    return "not_contained", index, distance


def _linear_ring_relation(perimeter, island):
    # Both inputs are strictly simple rings. A pair of disjoint Jordan boundaries
    # has a constant inside/outside classification along each entire boundary.
    first_contact = None
    for rim_index, (a, b) in enumerate(perimeter):
        for island_index, (c, d) in enumerate(island):
            if not pocket_slanted._intersects(a, b, c, d):
                continue
            contact = (rim_index, island_index)
            side = pocket_slanted._cross
            if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
                return "crosses_boundary", contact
            if first_contact is None:
                first_contact = contact
    if first_contact is not None:
        # Covers endpoint contact, overlap and vertex crossings; don't invent a tangent.
        return "boundary_contact", first_contact
    inside = pocket_slanted._inside
    if inside(island[0][0], perimeter):
        return "strict_inside", (None, None)
    if inside(perimeter[0][0], island):
        return "encloses_perimeter", (None, None)
    return "outside", (None, None)


def _between_islands(a, b):
    p, r = a
    q, s = b
    distance = _sq_distance(p, q)
    reach = (r + s) ** 2
    return "separate" if distance > reach else "touching" if distance == reach else "overlap_or_nested"


def _shape_candidate(entities):
    edge = entities[0].geometry
    if len(entities) == 2 and all(isinstance(item.geometry, Polyline) for item in entities):
        cases = (pocket_rectangular_island.MODE, pocket_convex_island.MODE,
                 pocket_l_island.MODE, pocket_l_perimeter.MODE, pocket_u_island.MODE)
    elif pocket_rectangular_island.native_rectangle_pair(entities):
        cases = (pocket_rectangular_island.PAIR_MODE,)
    elif pocket_l_perimeter.native_rectangle_pair(entities):
        cases = (pocket_l_perimeter.PAIR_MODE,)
    elif pocket_mixed_islands.native_mixed_pair(entities):
        cases = (pocket_mixed_islands.MODE,)
    elif any(not isinstance(item.geometry, Circle) for item in entities[1:]):
        return None
    elif isinstance(edge, Circle):
        if len(entities) != 2:
            return None
        cases = ("annular_pocket", "eccentric_pocket")
    else:
        cases = ("pocket_raster", pocket_cutout_islands.MODE, pocket_slanted_islands.MODE)
    for mode in cases:
        try:
            _S18_IDENTIFIERS[mode](entities)
        except (WorkbenchError, ValueError, OverflowError):
            continue
        return mode
    return None


def _inspect(doc, assignments, draft_hash, pocket_id, island_ids):
    if (type(draft_hash) is not str or len(draft_hash) != 64 or any(c not in "0123456789abcdef" for c in draft_hash)):
        raise _error("INVALID_ARGUMENT", "需要当前明确标注的草案摘要。")
    ids = _object_ids(pocket_id, island_ids)
    intent = engraving_intent.snapshot(doc, assignments, draft_hash)
    selected = _select(intent, doc, ids)
    ((rim, rim_row), *children) = selected
    perimeter = _identity(rim_row)
    islands = [_identity(row) | {"relation": "not_checked", "nearest_edge_index": None} for _, row in children]
    diagnostics = []
    pairs = []

    def issue(code, *targets):
        diagnostics.append({"code": code, "entity_ids": list(targets)})

    edges, circle = None, None
    linear_pair = (len(children) == 1 and _native_linear_ring(rim.geometry)
                   and _native_linear_ring(children[0][0].geometry))
    bound_entities = [e for e, _ in selected]
    rectangle_pair = (pocket_rectangular_island.native_rectangle_pair(bound_entities)
                      or pocket_l_perimeter.native_rectangle_pair(bound_entities))
    mixed_pair = not rectangle_pair and pocket_mixed_islands.native_mixed_pair(bound_entities)
    unsupported = False
    if not perimeter["source_closed"]:
        issue("PERIMETER_NOT_NATIVE_CLOSED", pocket_id)
        unsupported = True
    elif isinstance(rim.geometry, Circle):
        circle = _circle(rim.geometry)
    elif _native_linear_ring(rim.geometry):
        edges, problem = _polygon(rim.geometry)
        if problem:
            issue(problem, pocket_id)
            unsupported = problem == "ANALYTIC_RING_NOT_VERIFIED"
    else:
        issue("UNSUPPORTED_PERIMETER_GEOMETRY", pocket_id)
        unsupported = True

    child_rings = []
    if linear_pair:
        child, _ = children[0]
        result = islands[0]
        result.update(perimeter_edge_index=None, island_edge_index=None)
        child_edges, problem = _polygon(child.geometry, "岛")
        child_rings.append(child_edges)
        if problem:
            issue("ISLAND_" + problem, child.id)
            unsupported |= problem == "ANALYTIC_RING_NOT_VERIFIED"
        if not diagnostics:
            relation, (rim_index, island_index) = _linear_ring_relation(edges, child_edges)
            result.update(relation=relation, perimeter_edge_index=rim_index, island_edge_index=island_index)
            if relation != "strict_inside":
                issue("ISLAND_" + relation.upper(), pocket_id, child.id)
    elif rectangle_pair or mixed_pair:
        for (child, _), result in zip(children, islands, strict=True):
            result.update(perimeter_edge_index=None, island_edge_index=None)
            child_ring, problem = _polygon(child.geometry, "岛")
            child_rings.append(child_ring)
            if problem:
                issue("ISLAND_" + problem, child.id)
                unsupported |= problem == "ANALYTIC_RING_NOT_VERIFIED"
            elif edges is not None:
                relation, (rim_index, island_index) = _linear_ring_relation(edges, child_ring)
                result.update(relation=relation, perimeter_edge_index=rim_index, island_edge_index=island_index)
                if relation != "strict_inside":
                    issue("ISLAND_" + relation.upper(), pocket_id, child.id)
        relation = (pocket_mixed_islands.pair_relation(bound_entities) if mixed_pair
                    else pocket_rectangular_island.pair_relation([e for e, _ in children]))
        pairs.append({"island_ids": list(island_ids), "relation": relation})
        if relation != "separate":
            issue("ISLAND_PAIR_" + relation.upper(), *island_ids)
    else:
        for e, row in children:
            if not isinstance(e.geometry, Circle):
                issue("ISLAND_NOT_NATIVE_CIRCLE" if row["source_closed"] else "ISLAND_NOT_NATIVE_CLOSED", e.id)
                unsupported = True

    round_gap = None
    if not (linear_pair or rectangle_pair or mixed_pair) and not diagnostics:
        disks = [_circle(e.geometry) for e, _ in children]
        for disk, row in zip(disks, islands, strict=True):
            if circle is not None:
                row["relation"], distance = _to_circle(circle, disk)
                offset, radical_sign = circle[1] - disk[1], -1
            else:
                row["relation"], row["nearest_edge_index"], distance = _to_polygon(edges, disk)
                offset, radical_sign = -disk[1], 1
            if row["relation"] != "strict_inside":
                issue("ISLAND_" + row["relation"].upper(), pocket_id, row["entity_id"])
            elif len(disks) == 1:
                round_gap = _RoundGap(offset, distance, radical_sign, row["nearest_edge_index"])
        for i, j in combinations(range(len(disks)), 2):
            relation = _between_islands(disks[i], disks[j])
            targets = (island_ids[i], island_ids[j])
            pairs.append({"island_ids": list(targets), "relation": relation})
            if relation != "separate":
                issue("ISLAND_PAIR_" + relation.upper(), *targets)

    valid = None if unsupported else not diagnostics
    mode = _shape_candidate(bound_entities) if valid is True else None
    output = {
        "scope": "offline_engraving_region_review", "units": "mm", "schema_version": 1,
        "document_id": intent["document_id"], "revision": intent["revision"], "draft_hash": draft_hash,
        "status": "unsupported" if unsupported else ("verified" if valid else "invalid"),
        "topology_checked": not unsupported, "topology_valid": valid, "perimeter": perimeter, "islands": islands,
        "pairs": pairs, "diagnostics": diagnostics, "s18_candidate_mode": mode,
        "toolpath_generated": False, "machine_ready": False,
    }

    linear_edges = (edges, *child_rings) if (linear_pair or rectangle_pair) and valid is True else None
    return output | {"region_hash": cam.canonical_digest(output)}, linear_edges, round_gap


def inspect(doc, assignments, draft_hash, pocket_id, island_ids):
    return _inspect(doc, assignments, draft_hash, pocket_id, island_ids)[0]


def _bound_region(doc, assignments, draft_hash, pocket_id, island_ids, region_hash):
    result = _inspect(doc, assignments, draft_hash, pocket_id, island_ids)
    if type(region_hash) is not str or region_hash != result[0]["region_hash"]:
        raise _error("STALE_ENGRAVING_REGION", "当前外框或保留岛复核已变化，请重新核对本区域。")
    return result


def inspect_orthogonal_channels(doc, assignments, draft_hash, pocket_id, island_ids, region_hash, **settings):
    region, rings, _ = _bound_region(doc, assignments, draft_hash, pocket_id, island_ids, region_hash)
    return pocket_channel_review.inspect(region, rings, **settings)


def _cutter_diameter(value):
    try:
        return None if value is None else positive_radius(value)
    except (TypeError, ValueError, OverflowError):
        raise _error("INVALID_ARGUMENT", "声明刀径须为有限正毫米数；不比较时可省略或填 null。") from None


def _ratio(value):
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


def inspect_linear_island_clearance(doc, assignments, draft_hash, pocket_id, island_id, region_hash,
                                    cutter_diameter_mm):
    region, rings, _ = _bound_region(doc, assignments, draft_hash, pocket_id, [island_id], region_hash)
    if rings is None:
        raise _error("ENGRAVING_REGION_NOT_ELIGIBLE", "只测量已核实严格包含的一对原生闭合直边环。")

    diameter = _cutter_diameter(cutter_diameter_mm)
    perimeter, island = rings
    # Compare whole finite segments. Exact ties use original edge order, not winding or drawing position.
    gap_sq, rim_index, island_index = min(
        (pocket_slanted._segment_distance_sq(*rim_edge, *island_edge), i, j)
        for i, rim_edge in enumerate(perimeter) for j, island_edge in enumerate(island)
    )
    relation = None
    if diameter is not None:
        diameter_sq = Fraction(diameter) ** 2
        relation = "less" if gap_sq < diameter_sq else "greater" if gap_sq > diameter_sq else "equal"

    # Presentation only: squaring a valid tiny drawing gap need not fit in binary64.
    # Keep the comparison and returned squared evidence rational.
    calc = Context(prec=34, rounding=ROUND_HALF_EVEN)
    display = Context(prec=18, rounding=ROUND_HALF_EVEN)
    approx = calc.sqrt(calc.divide(Decimal(gap_sq.numerator), Decimal(gap_sq.denominator)))
    return {
        "scope": "offline_engraving_linear_island_clearance", "schema_version": 1, "units": "mm",
        "document_id": region["document_id"], "revision": region["revision"],
        "draft_hash": draft_hash, "region_hash": region_hash, "pocket_id": pocket_id, "island_id": island_id,
        "perimeter_edge_index": rim_index, "island_edge_index": island_index,
        "minimum_gap_squared_mm2": _ratio(gap_sq),
        "minimum_gap_mm_approx": str(display.normalize(approx)),
        "cutter_diameter_mm": diameter, "gap_vs_cutter": relation,
        "cutter_reach_verified": False, "s18_candidate_mode": None,
        "toolpath_generated": False, "machine_ready": False,
    }


def _round_comparison(gap, diameter):
    if diameter is None:
        return None
    value = Fraction(diameter)
    if gap.radical_sign == 1:
        lhs, rhs = gap.radicand, (value - gap.offset) ** 2
    else:
        threshold = gap.offset - value
        if threshold < 0:
            return "less"  # Squaring a negative threshold would give the wrong inequality.
        lhs, rhs = threshold ** 2, gap.radicand
    return "less" if lhs < rhs else "greater" if lhs > rhs else "equal"


def _round_gap_approx(gap):
    # In either proven arrangement, rationalize the subtraction before evaluating:
    # gap = |d² - a²| / (sqrt(d²) + |a|). The numerator stays exact and positive.
    numerator = gap.radical_sign * (gap.radicand - gap.offset ** 2)
    calc = Context(prec=34, rounding=ROUND_HALF_EVEN)
    display = Context(prec=18, rounding=ROUND_HALF_EVEN)

    def decimal(value):
        return calc.divide(Decimal(value.numerator), Decimal(value.denominator))

    denominator = calc.add(calc.sqrt(decimal(gap.radicand)), decimal(abs(gap.offset)))
    return str(display.normalize(calc.divide(decimal(numerator), denominator)))


def inspect_round_island_clearance(doc, assignments, draft_hash, pocket_id, island_id, region_hash,
                                   cutter_diameter_mm):
    region, _, gap = _bound_region(doc, assignments, draft_hash, pocket_id, [island_id], region_hash)
    if gap is None:
        raise _error("ENGRAVING_REGION_NOT_ELIGIBLE", "只测量已核实严格位于原生直边或圆形外框内的单个原生圆岛。")
    diameter = _cutter_diameter(cutter_diameter_mm)
    return {
        "scope": "offline_engraving_round_island_clearance", "schema_version": 1, "units": "mm",
        "document_id": region["document_id"], "revision": region["revision"],
        "draft_hash": draft_hash, "region_hash": region_hash, "pocket_id": pocket_id, "island_id": island_id,
        "perimeter_kind": "circle" if gap.radical_sign == -1 else "straight_ring",
        "perimeter_edge_index": gap.edge_index,
        "gap_expression": {"offset_mm": _ratio(gap.offset), "radicand_mm2": _ratio(gap.radicand),
                           "radical_sign": gap.radical_sign},
        "minimum_gap_mm_approx": _round_gap_approx(gap),
        "cutter_diameter_mm": diameter, "gap_vs_cutter": _round_comparison(gap, diameter),
        "cutter_reach_verified": False, "toolpath_generated": False, "machine_ready": False,
    }
