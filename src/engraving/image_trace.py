"""Extract editable stroke graphs and fit calibrated planar geometry."""
from collections import defaultdict
from dataclasses import dataclass, replace
from math import degrees, isfinite

import numpy as np

from .document import WorkbenchError
from .geometry import Arc, Circle, Geometry, Line, Point, Polyline, Vertex


@dataclass(frozen=True, slots=True)
class TraceSettings:
    roi: tuple[int, int, int, int] | None = None
    threshold: int | None = None
    invert: bool = False
    refine: bool = False
    mode: str = "centerline"
    flip_x: bool = False
    flip_y: bool = False
    image_view: str = "original"


@dataclass(frozen=True, slots=True)
class TracePath:
    id: str
    points_px: tuple[Point, ...]
    closed: bool = False
    start_node: str | None = None
    end_node: str | None = None


@dataclass(frozen=True, slots=True)
class TraceIssue:
    code: str
    message: str
    path_ids: tuple[str, ...]
    location_px: Point


@dataclass(frozen=True, slots=True)
class TraceResult:
    paths: tuple[TracePath, ...]
    issues: tuple[TraceIssue, ...]
    threshold: int


@dataclass(frozen=True, slots=True)
class FittedPath:
    path_id: str
    geometries: tuple[Geometry, ...]
    max_deviation_mm: float
    p95_deviation_mm: float
    max_sample_interval_mm: float = 0.


@dataclass(frozen=True, slots=True)
class FitResult:
    paths: tuple[FittedPath, ...]


def _check(cancelled):
    if cancelled and cancelled():
        raise WorkbenchError("TRACE_CANCELLED", "已取消图片描线。")


def _limit(message):
    raise WorkbenchError("TRACE_LIMIT", message)


def _threshold(gray):
    hist = np.bincount(gray.ravel(), minlength=256)
    counts = hist.cumsum()
    moments = (hist * np.arange(256)).cumsum()
    valid = (counts > 0) & (counts < gray.size)
    if not valid.any():
        return 127
    score = np.zeros(256)
    # Floating point before multiplication also handles large images.
    between = moments[-1] * counts.astype(float) - moments * float(gray.size)
    score[valid] = between[valid]**2 / (counts[valid] * (gray.size - counts[valid]))
    maxima = np.flatnonzero(score == score.max())
    return int((maxima[0] + maxima[-1]) // 2)


def _thin(mask, cancelled):
    padded = np.pad(mask.astype(np.uint8), 1)
    center = padded[1:-1, 1:-1]
    ring = (padded[:-2,1:-1], padded[:-2,2:], padded[1:-1,2:], padded[2:,2:],
            padded[2:,1:-1], padded[2:,:-2], padded[1:-1,:-2], padded[:-2,:-2])
    north, _, east, _, south, _, west, _ = ring
    for _ in range(512):
        changed = False
        for phase in (0, 1):
            _check(cancelled)
            degree = sum(ring)
            transitions = sum((a == 0) & (b == 1) for a,b in zip(ring, ring[1:] + ring[:1]))
            removable = (center == 1) & (degree >= 2) & (degree <= 6) & (transitions == 1)
            if phase:
                removable &= ((north * east * west) == 0) & ((north * south * west) == 0)
            else:
                removable &= ((north * east * south) == 0) & ((east * south * west) == 0)
            if removable.any():
                # A phase can delete an entire isolated 2×2 component at once.
                # Keep one pixel so the graph reports a reviewable mark.
                compact = removable & (degree == 3)
                blocks = compact[:-1, :-1] & compact[:-1, 1:] & compact[1:, :-1] & compact[1:, 1:]
                removable[:-1, :-1][blocks] = False
                center[removable] = 0
                changed = True
        if not changed:
            return padded
    _limit("笔画过厚，请缩小选区。")


def _graph(padded, x0, y0, cancelled):
    w = padded.shape[1]
    flat = padded.ravel()
    if np.count_nonzero(flat) > 250_000:
        _limit("中心线节点过多，请缩小选区。")
    # The one-pixel zero border makes all neighbour offsets valid.
    links = {}
    for i, v in enumerate(np.flatnonzero(flat).tolist()):
        if i % 2048 == 0:
            _check(cancelled)
        adj = [v+d for d in (-w,-1,1,w) if flat[v+d]]
        for dy in (-w,w):
            for dx in (-1,1):
                if flat[v+dy+dx] and not (flat[v+dy] or flat[v+dx]):
                    adj.append(v+dy+dx)
        links[v] = sorted(adj)

    def xy(v):
        return (v % w + x0 - 1, v // w + y0 - 1)

    owner, positions, issues = {}, {}, []
    for v, adj in links.items():
        if len(adj) == 2 or v in owner:
            continue
        label = "n%d" % v
        owner[v] = label
        group = [v]
        for u in group:
            if len(group) % 1024 == 0:
                _check(cancelled)
            if len(adj) >= 3:
                for n in links[u]:
                    if len(links[n]) >= 3 and n not in owner:
                        owner[n] = label
                        group.append(n)
        coords = [xy(u) for u in group]
        positions[label] = tuple(sum(c)/len(c) for c in zip(*coords))
        if not adj:
            issues.append(TraceIssue("isolated", "孤立像素，请确认。", (), xy(v)))

    visited, paths = set(), []
    def take(v, n):
        edge = (min(v,n), max(v,n))
        if edge in visited:
            return False
        visited.add(edge)
        return True

    def walk(v, n):
        start = owner.get(v)
        if not take(v,n) or (start is not None and owner.get(n) == start):
            return
        pts = [positions[start] if start else xy(v)]
        prev, curr = v, n
        while curr not in owner and curr != v:
            if len(pts) % 1024 == 0:
                _check(cancelled)
            pts.append(xy(curr))
            a, b = links[curr]
            nxt = b if a == prev else a
            take(curr,nxt)
            prev,curr = curr,nxt
        end = owner.get(curr)
        closed = (curr == v or (start is not None and start == end))
        if not closed:
            pts.append(positions[end])
        if len(pts) >= (3 if closed else 2):
            paths.append(TracePath(f"p{len(paths)+1}",tuple(pts),closed,start,end))

    for vertices in (owner, links):
        for i, v in enumerate(vertices):
            if i % 1024 == 0:
                _check(cancelled)
            for n in links[v]:
                walk(v,n)
    incident = defaultdict(list)
    for p in paths:
        for node in (p.start_node,p.end_node):
            if node:
                incident[node].append(p.id)
    for node, ids in incident.items():
        junction = len(ids) >= 3
        issues.append(TraceIssue("junction" if junction else "endpoint",
                                 "分叉位置，请确认笔画归属。" if junction else "开放端点，请确认缺口。",
                                 tuple(dict.fromkeys(ids)),positions[node]))
    return paths, issues


def _mask_issues(mask, gray, invert, x0, y0, paths, cancelled):
    issues = []
    h,w = mask.shape
    # Use original ink at the ROI edge: thinning can retreat several pixels
    # from the end of a thick, clipped stroke.
    borders = ((mask[0],lambda u:(u,0)), (mask[-1],lambda u:(u,h-1)),
               (mask[:,0],lambda u:(0,u)), (mask[:,-1],lambda u:(w-1,u)))
    path_at = {}
    if any(edge.any() for edge,_ in borders):
        for p in paths:
            _check(cancelled)
            for x,y in p.points_px:
                if min(x-x0,y-y0,w-1-x+x0,h-1-y+y0) <= 24:
                    path_at[(round(x-x0),round(y-y0))] = p.id
        for edge,position in borders:
            changes = np.flatnonzero(np.diff(np.pad(edge.astype(np.int8),1)))
            for left,right in zip(changes[::2],changes[1::2]):
                _check(cancelled)
                x,y = position(int((left+right-1)//2))
                # Follow foreground pixels only, so a neighbouring unconnected
                # stroke cannot inherit a border warning.
                queue,seen = [(x,y)], {(x,y)}
                found = None
                for u,v in queue:
                    found = path_at.get((u,v))
                    if found or len(seen) >= 2048:
                        break
                    for a,b in ((u-1,v),(u+1,v),(u,v-1),(u,v+1)):
                        if 0<=a<w and 0<=b<h and mask[b,a] and (a,b) not in seen:
                            seen.add((a,b))
                            queue.append((a,b))
                issues.append(TraceIssue("clipped","笔画触及选区边界。",
                                         (found,) if found else (), (x+x0,y+y0)))
                if len(issues) >= 16384:
                    _limit("触边笔画过多，请缩小选区。")
    if h >= 3 and w >= 3:
        # Excluded, locally darker isolated marks often disappear under Otsu.
        # Require a clear difference from every neighbour to ignore a gradient.
        ink = gray if not invert else 255-gray
        adjacent = np.full((h-2,w-2),255,np.uint8)
        for dy in range(3):
            for dx in range(3):
                if (dx,dy) != (1,1):
                    np.minimum(adjacent,ink[dy:dy+h-2,dx:dx+w-2],out=adjacent)
        weak = ~mask[1:-1,1:-1] & (adjacent.astype(np.int16)-ink[1:-1,1:-1] >= 16)
        if np.count_nonzero(weak) > 16384:
            _limit("孤立弱像素过多，请缩小选区或调整阈值。")
        for y,x in zip(*np.nonzero(weak)):
            issues.append(TraceIssue("weak","此弱点低于前景识别强度，请复核。",
                                     (), (x0+int(x)+1,y0+int(y)+1)))
    return issues


def _sample(gray, xy):
    x,y = xy.T
    h,w = gray.shape
    x,y = np.clip(x,0,w-1),np.clip(y,0,h-1)
    ix,iy = x.astype(int),y.astype(int)
    jx,jy = np.minimum(ix+1,w-1),np.minimum(iy+1,h-1)
    fx,fy = x-ix,y-iy
    return ((gray[iy,ix]*(1-fx)+gray[iy,jx]*fx)*(1-fy)
            +(gray[jy,ix]*(1-fx)+gray[jy,jx]*fx)*fy)


def _refine(path,gray,threshold,invert,origin,cancelled):
    _check(cancelled)
    if len(path.points_px) < 7:
        return path
    pts = np.asarray(path.points_px,dtype=float)-origin
    before = pts-np.roll(pts,2,axis=0)
    after = np.roll(pts,-2,axis=0)-pts
    length = np.linalg.norm(before,axis=1)*np.linalg.norm(after,axis=1)
    valid = (length>0) & ((before*after).sum(axis=1) >= .9*length)
    if not path.closed or path.start_node is not None:
        valid[:3] = valid[-3:] = False
    direction = before+after
    normal = direction[:,::-1].copy()
    normal[:,0] *= -1
    normal /= np.maximum(np.linalg.norm(normal,axis=1),1e-12)[:,None]
    # Interpolate threshold crossings along both sides of the local normal.
    # A missing edge, corner or ambiguous correction retains the skeleton point.
    center = _sample(gray,pts)-threshold
    polarity = 1 if invert else -1
    center *= polarity
    valid &= center > 0
    edges = []
    for sign in (-1,1):
        edge = np.full(len(pts),np.nan)
        prev = center
        for distance in range(1,13):
            _check(cancelled)
            xy = pts+sign*distance*normal
            inside = ((xy[:,0]>=0) & (xy[:,0]<=gray.shape[1]-1)
                      & (xy[:,1]>=0) & (xy[:,1]<=gray.shape[0]-1))
            current = (_sample(gray,xy)-threshold)*polarity
            cross = np.isnan(edge) & (prev>0) & (current<=0) & inside
            slope = prev-current
            strong = cross & (slope >= 8)
            edge[cross] = np.inf
            edge[strong] = distance-1+prev[strong]/slope[strong]
            prev = current
        edges.append(edge)
    both = valid & np.isfinite(edges[0]) & np.isfinite(edges[1])
    correction = np.zeros(len(pts))
    correction[both] = .5*(edges[1][both]-edges[0][both])
    correction[abs(correction)>.85] = 0
    refined = pts+correction[:,None]*normal+origin
    return replace(path,points_px=tuple(map(tuple,refined.tolist())))


def trace_centerlines(source, settings=TraceSettings(), cancelled=None):
    _check(cancelled)
    try:
        w,h = source.width,source.height
        if any(type(n) is not int or n <= 0 for n in (w,h)):
            raise ValueError
        gray = np.frombuffer(source.gray,np.uint8).reshape(h,w)
        x0,y0,x1,y1 = (0,0,w,h) if settings.roi is None else settings.roi
        if (any(type(n) is not int for n in (x0,y0,x1,y1)) or
            not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h)):
            raise ValueError
        if (x1-x0)*(y1-y0) > 8_000_000:
            _limit("描线选区超过 800 万像素。")
        gray = gray[y0:y1,x0:x1]
        t = _threshold(gray) if settings.threshold is None else settings.threshold
        if type(t) is not int or not 0 <= t <= 255 or type(settings.invert) is not bool:
            raise ValueError
    except (ValueError,TypeError,AttributeError) as exc:
        raise WorkbenchError("INVALID_TRACE","图像缓冲、选区或阈值无效。") from exc
    mask = gray > t if settings.invert else gray <= t
    skeleton = _thin(mask, cancelled)
    paths,issues = _graph(skeleton,x0,y0,cancelled)
    issues.extend(_mask_issues(mask,gray,settings.invert,x0,y0,paths,cancelled))
    if settings.refine:
        paths = [_refine(p,gray,t,settings.invert,(x0,y0),cancelled) for p in paths]
    if int(gray.max())-int(gray.min()) < 40:
        pos = paths[0].points_px[0] if paths else (x0,y0)
        issues.append(TraceIssue("low_contrast","选区对比度较低，请核对阈值。",
                                 (paths[0].id,) if paths else (),pos))
    return TraceResult(tuple(paths),tuple(issues),t)


def reconnect_paths(paths):
    """Join chains only through surviving degree-two nodes, after role selection."""
    paths = tuple(paths)
    at = defaultdict(list)
    for idx,p in enumerate(paths):
        for node in (p.start_node,p.end_node):
            if node is not None:
                at[node].append(idx)
    used, result = set(), []
    def add(i, reverse):
        p = paths[i]
        if p.closed:
            used.add(i)
            result.append(p)
            return
        pts = list(reversed(p.points_px)) if reverse else list(p.points_px)
        start,end = (p.end_node,p.start_node) if reverse else (p.start_node,p.end_node)
        used.add(i)
        ids = [p.id]
        while end is not None and len(at[end]) == 2:
            others = [j for j in at[end] if j not in used]
            if not others:
                break
            j = others[0]
            q = paths[j]
            seq = q.points_px if q.start_node == end else q.points_px[::-1]
            if q.closed or seq[0] != pts[-1]:
                break
            pts.extend(seq[1:])
            used.add(j)
            ids.append(q.id)
            end = q.end_node if q.start_node == end else q.start_node
        closed = start is not None and start == end and pts[0] == pts[-1]
        result.append(TracePath("+".join(ids),tuple(pts[:-1] if closed else pts),closed,start,end))

    for i,p in enumerate(paths):
        if i in used:
            continue
        if p.closed or len(at[p.start_node]) != 2:
            add(i,False)
        elif len(at[p.end_node]) != 2:
            add(i,True)
    for i in range(len(paths)):
        if i not in used:
            add(i,False)
    return tuple(result)


def _line_error(points):
    # A monotonic pairing maps the entire source chain onto its endpoint chord.
    # Between paired vertices both interpolants are linear, so endpoint errors
    # bound both directed distances everywhere on that segment.
    direction = points[-1] - points[0]
    length2 = direction @ direction
    if length2 == 0:
        return np.linalg.norm(points-points[0], axis=1)
    distance = np.clip(((points-points[0]) @ direction) / length2, 0, 1)
    fractions = np.maximum.accumulate(distance)
    return np.linalg.norm(points - (points[0] + fractions[:,None]*direction), axis=1)


def _circle_candidate(points, closed, tolerance):
    if len(points) < (8 if closed else 5):
        return None
    origin = points.mean(axis=0)
    local = points - origin
    if closed:
        matrix = np.column_stack((2*local, np.ones(len(points))))
        solution, _, rank, _ = np.linalg.lstsq(matrix,(local*local).sum(axis=1),rcond=None)
        if rank != 3:
            return None
        center = origin + solution[:2]
        radius = float(np.mean(np.linalg.norm(points-center,axis=1)))
    else:
        # Constrain the center to the perpendicular bisector, making the fitted
        # arc meet both original endpoints (including shared junctions) exactly.
        chord = points[-1]-points[0]
        length = np.linalg.norm(chord)
        if length == 0:
            return None
        normal = np.array([-chord[1],chord[0]])/length
        mid = points[0]+chord/2
        rel = points-mid
        projection = 2*(rel @ normal)
        denom = projection @ projection
        if denom <= np.finfo(float).eps * length**2:
            return None
        height = projection @ ((rel*rel).sum(axis=1) - length**2/4) / denom
        center = mid + normal*height
        radius = float(np.linalg.norm(points[0]-center))
    if not isfinite(radius) or radius <= 0:
        return None
    seq = np.vstack((points,points[0])) if closed else points
    offset = seq-center
    angles = np.unwrap(np.arctan2(offset[:,1],offset[:,0]))
    delta = np.diff(angles)
    sweep = angles[-1]-angles[0]
    if (abs(sweep) < np.pi/12 or abs(sweep) > 2*np.pi+1e-8 or
            (closed and abs(abs(sweep)-2*np.pi) > 1e-8) or
            np.any(np.sign(sweep)*delta < -1e-9)):
        return None
    radial = abs(np.linalg.norm(offset,axis=1)-radius)
    # Pair each source edge with its angular interval. The radial endpoint
    # errors plus the maximum circular sagitta bound both directions even at
    # the unsampled interior of the edge and at the closing seam.
    sagitta = 2*radius*np.sin(delta/4)**2
    bounds = np.maximum(radial[1:],radial[:-1])+sagitta
    if bounds.max() > tolerance:
        return None
    xy = tuple(float(n) for n in center)
    if closed:
        geo = Circle(xy,radius)
    else:
        start = degrees(angles[0] if sweep > 0 else angles[-1]) % 360
        geo = Arc(xy,radius,start,start+degrees(abs(sweep)))
    return geo,bounds


def _polyline(points,closed,tolerance,cancelled,anchors=()):
    seq = np.vstack((points, points[0])) if closed else points
    last = len(seq)-1
    keep = {0, last, *anchors}
    if closed:
        # Two distinct anchors prevent a collapsed ring under loose tolerance.
        thirds = (len(points)//3,2*len(points)//3)
        keep.update(thirds)
    ordered = sorted(keep)
    pending = list(zip(ordered, ordered[1:]))
    errors = np.zeros(len(seq))
    budget = 16*len(seq)
    while pending:
        _check(cancelled)
        a,b = pending.pop()
        if b-a <= 1:
            continue
        budget -= b-a+1
        if budget < 0:
            keep.update(range(a,b+1))
            continue
        deviation = _line_error(seq[a:b+1])
        worst = int(np.argmax(deviation))
        if deviation[worst] <= tolerance:
            errors[a:b+1] = deviation
        else:
            split = a + max(1,min(worst,b-a-1))
            keep.add(split)
            pending.extend(((a,split),(split,b)))
    if closed:
        keep.remove(last)
    vertices = tuple(Vertex(float(seq[i,0]),float(seq[i,1])) for i in sorted(keep))
    return Polyline(vertices,closed),errors


def fit_paths(paths,calibration,tolerance_mm,cancelled=None,*,anchors_px=()):
    _check(cancelled)
    result = []
    try:
        if (isinstance(tolerance_mm,bool) or not isfinite(tolerance_mm) or tolerance_mm <= 0 or
            not isfinite(calibration.mm_per_px) or calibration.mm_per_px <= 0):
            raise ValueError
        total = 0
        fixed = frozenset(anchors_px)
        for p in paths:
            _check(cancelled)
            total += len(p.points_px)
            if total > 500_000:
                _limit("拟合点数超出预算。")
            coords = []
            for i,pt in enumerate(p.points_px):
                if i % 1024 == 0:
                    _check(cancelled)
                coords.append(calibration.to_world(pt))
            pts = np.asarray(coords,dtype=float)
            if (pts.ndim != 2 or pts.shape[1] != 2 or len(pts) < (3 if p.closed else 2)
                    or not np.isfinite(pts).all()):
                raise ValueError
            anchors = [index for index, point in enumerate(p.points_px) if point in fixed]
            if p.closed and p.start_node is not None and 0 not in anchors:
                anchors.append(0)
            candidate = None
            if not p.closed and np.any(pts[0] != pts[-1]):
                deviation = _line_error(pts)
                if deviation.max() <= tolerance_mm and all(deviation[i] <= 1e-8 for i in anchors):
                    candidate = Line(tuple(pts[0]),tuple(pts[-1])),deviation
            if candidate is None:
                candidate = _circle_candidate(pts,p.closed,tolerance_mm)
                if candidate and anchors:
                    curve = candidate[0]
                    if any(abs(np.linalg.norm(pts[i] - curve.center) - curve.radius) > 1e-8 for i in anchors):
                        candidate = None
            if candidate is None:
                candidate = _polyline(pts,p.closed,tolerance_mm,cancelled,anchors)
            geo, errors = candidate
            samples = np.vstack((pts,pts[0])) if p.closed else pts
            interval = np.linalg.norm(np.diff(samples,axis=0),axis=1).max()
            result.append(FittedPath(p.id,(geo,),float(errors.max()),
                                     float(np.percentile(errors,95)),float(interval)))
    except (TypeError,AttributeError,ValueError,OverflowError,np.linalg.LinAlgError) as exc:
        raise WorkbenchError("INVALID_TRACE","路径、标定或拟合容差无效。") from exc
    return FitResult(tuple(result))
