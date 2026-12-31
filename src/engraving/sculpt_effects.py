"""A315: independent sample labels, height-changing effect and read-only directed sections."""
from bisect import bisect_right
from collections import deque
from dataclasses import replace
from fractions import Fraction
from math import hypot

from .sculpt_brush import MAX_XY_MM, _bounds, _f32, _pair, _value
from .sculpt_layers import F, LAYERS, _byte, _sum, _vec


def _neighbours(i, nx, ny):
    row, col = divmod(i, nx)
    if col: yield i - 1
    if col + 1 < nx: yield i + 1
    if row: yield i - nx
    if row + 1 < ny: yield i + nx


def effect(g, r, mode, *, cell=None, swatch=None, side=None, strength=None):
    _bounds(g)
    # Freeze masks and source heights for the entire operation. Newly coloured
    # cells may not become new donors and one smoothing pass is not a scan-order filter.
    allowed = [r.policy.allows(g, r.labels, i) for i in range(g.count)]
    z = [x for x, in F.iter_unpack(g.elevations)]
    changed = []
    maximum = 0.
    if mode == "polish":
        if any(v is not None for v in (cell, swatch, side)):
            raise ValueError("整体磨光不接受色样或取点参数。")
        weight = _value(strength)
        if not 0 < weight <= 1:
            raise ValueError("磨光强度应在 (0,1]。")
        flow = bytearray(r.flow)
        for i, original in enumerate(z):
            if not allowed[i]:
                continue
            donors = [z[j] for j in _neighbours(i, g.nx, g.ny) if allowed[j]]
            if not donors:
                continue
            dest = _f32(original + weight * sum(v-original for v in donors)/len(donors))
            if dest == original or (r.policy.height_mode == "raise" and dest < original
                                    or r.policy.height_mode == "lower" and dest > original):
                continue
            solid, = F.unpack_from(r.solid, i*4)
            component = _f32(dest - solid)
            if _sum(solid, component) != dest:
                raise ValueError("目标不能无损分解到既有固化层，整次磨光已拒绝。")
            F.pack_into(flow, i*4, component)
            changed.append(i)
            maximum = max(maximum, abs(dest-original))
        model = replace(r, flow=bytes(flow))
        out = replace(g, elevations=model.composite())
        params = {"strength":weight, "passes":1, "neighbours":4}
    elif mode in ("seed_color", "level_color"):
        if strength is not None or (mode == "seed_color" and side is not None):
            raise ValueError("颜色操作与高度效果参数不可混用。")
        if not isinstance(cell,(list,tuple)) or len(cell)!=2 or any(type(v) is not int for v in cell):
            raise ValueError("颜色基点应为 [行,列] 零基样点。")
        row,col = cell
        if not (0 <= row < g.ny and 0 <= col < g.nx):
            raise ValueError("取点在网格外。")
        seed = row*g.nx + col
        if not allowed[seed]:
            raise ValueError("取点在保护范围之外。")
        color = bytes(_vec(swatch, 3, _byte))
        label = bytes((1,))+color
        params = {"cell_rc":(row,col), "swatch_raw":tuple(color)}
        if mode == "seed_color":
            target = r.labels[4*seed:4*seed+4]
            if target[0] != 1:
                raise ValueError("种子色未知，不能把所有未知采样解释成同一颜色。")
            queue = deque([seed]); points = {seed}
            while queue:
                for j in _neighbours(queue.popleft(), g.nx, g.ny):
                    if j not in points and allowed[j] and r.labels[4*j:4*j+4] == target:
                        queue.append(j); points.add(j)
        else:
            if side not in ("at_least", "at_most"):
                raise ValueError("等高填色须指定不低于或不高于基点。")
            points = (i for i,v in enumerate(z) if allowed[i] and
                      (v >= z[seed] if side == "at_least" else v <= z[seed]))
            params.update(side=side, threshold_mm=z[seed])
        labels = bytearray(r.labels)
        for i in points:
            if r.labels[4*i:4*i+4] != label:
                labels[4*i:4*i+4] = label
                changed.append(i)
        model, out = replace(r, labels=bytes(labels)), g
    else:
        raise ValueError("未知颜色或效果。")
    if not changed:
        raise ValueError("没有可修改的样点。")
    rows, cols = zip(*(divmod(i,g.nx) for i in changed))
    return model, out, dict(parameters=params, changed_points=len(changed),
                            changed_cells_xy=(min(cols),min(rows),max(cols),max(rows)),
                            changed_channel="flow_height" if mode=="polish" else "raw_swatch",
                            max_height_change_mm=maximum)


def properties(g, r):
    xmax,ymax = _bounds(g)
    return dict(grid_id=g.id, source_id=r.source_id, vertices=g.count, shape_yx=(g.ny,g.nx),
                origin_xy_mm=g.origin_xy_mm, last_xy_mm=(xmax,ymax), pitch_xy_mm=g.pitch_xy_mm,
                span_xy_mm=(xmax-g.origin_xy_mm[0],ymax-g.origin_xy_mm[1]),
                z_basis=g.z_basis, z_datum_mm=g.z_datum_mm, composite_range_mm=g.z_range_mm,
                known_swatch_count=sum(r.labels[::4]), unknown_swatch_count=g.count-sum(r.labels[::4]),
                swatch_semantics="raw_triplet", design_only=True)


def section(g, r, start, end, layer, samples):
    """Clip a finite line to the sample-centre domain, then sample bilinearly.
    Rational clipping avoids cancelling a short intersection of very long lines.
    Axis knots use the same actual binary64 XY as the renderer, including at the far edge.
    """
    _bounds(g)
    a,b = _pair(start),_pair(end)
    if a==b or max(abs(v) for p in (a,b) for v in p)>MAX_XY_MM:
        raise ValueError("截面线须有方向，坐标不能超出设计域。")
    if layer not in LAYERS or type(samples) is not int or not 2 <= samples <= 256:
        raise ValueError("显式指定层，采样数为 2–256。")
    axes = tuple([Fraction(o+j*p) for j in range(n)]
                 for o,p,n in zip(g.origin_xy_mm,g.pitch_xy_mm,(g.nx,g.ny)))
    if any(any(r <= l for l,r in zip(axis,axis[1:])) for axis in axes):
        raise ValueError("该坐标范围的相邻样点不可区分。")
    af,bf = tuple(map(Fraction,a)),tuple(map(Fraction,b))
    delta = tuple(y-x for x,y in zip(af,bf))
    t0,t1 = Fraction(0),Fraction(1)
    for o,d,axis in zip(af,delta,axes):
        if d==0:
            if not axis[0]<=o<=axis[-1]: raise ValueError("截面线不经过模型。")
        else:
            lo,hi=sorted(((axis[0]-o)/d,(axis[-1]-o)/d))
            t0,t1=max(t0,lo),min(t1,hi)
    if t0>=t1: raise ValueError("与模型没有正长度交段（仅碰一点不构成截面）。")
    def bracket(axis,p):
        k=min(len(axis)-1,bisect_right(axis,p)-1)
        if axis[k]==p or k+1==len(axis):return k,k,Fraction(0)
        return k,k+1,(p-axis[k])/(axis[k+1]-axis[k])
    buf = r.bytes_for(layer)
    def val(y,x):
        return Fraction(F.unpack_from(buf,4*(y*g.nx+x))[0])
    length=hypot(b[0]-a[0],b[1]-a[1]); points=[]
    for i in range(samples):
        t=t0+(t1-t0)*i/(samples-1)
        x,y=(u+t*d for u,d in zip(af,delta))
        x0,x1,wx=bracket(axes[0],x);y0,y1,wy=bracket(axes[1],y)
        z=(1-wy)*((1-wx)*val(y0,x0)+wx*val(y0,x1))+wy*((1-wx)*val(y1,x0)+wx*val(y1,x1))
        points.append(dict(x_mm=float(x),y_mm=float(y),height_mm=float(z),
                           distance_from_clipped_start_mm=float(t-t0)*length))
    return dict(grid_id=g.id,source_id=r.source_id,layer=layer,z_basis=g.z_basis,z_datum_mm=g.z_datum_mm,
                original_xy_mm=(a,b),clipped=(t0!=0 or t1!=1),interpolation="bilinear_sampled",
                samples=points,design_only=True)
