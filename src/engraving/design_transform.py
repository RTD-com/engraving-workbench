"""Staged, bounded transformations of ordinary design entities. No device output."""
from dataclasses import replace
from fractions import Fraction
from math import atan2, copysign, degrees, hypot, radians, remainder, tan
from time import monotonic
from uuid import uuid4
import json

from . import edit_transaction
from .document import MAX_PROJECT_METADATA_ROWS, validate_project_metadata
from .geometry import (Arc, BezierPath, Circle, CurveChain, DesignPoint, EditableText, Ellipse, Line, Polyline,
                       Vertex, _map_similarity, arc_span, make_ellipse, mirror, number,
                       point, rotate, scale_uniform, translate, validate_extents)
from .geometry_review import check_similarity, require_new_shape
from .precision import rectangular_offsets, polar_angles
from .segments import is_closed, segments_of


MAX_RESULTS = 128
MAX_CONTROLS = 4096
MODES = {"move", "rotate", "mirror", "shear", "scale", "rectangular", "polar", "along"}


def keys(spec, *names):
    if set(spec) != {"operation", "mode", "keep_original", *names}:
        raise ValueError("所选变换的参数不齐或含无关参数。")


def flag(value):
    if type(value) is not bool:
        raise ValueError("请明确指定是或否。")
    return value


def vector(a, b):
    return point((b[0]-a[0], b[1]-a[1]))


def direction(a, b):
    x, y = vector(a,b)
    if x == y == 0:
        raise ValueError("基点与方向点不能相同。")
    return degrees(atan2(y,x))


def checked_translate(shape, delta):
    result = translate(shape, delta)
    if any(delta):
        edit_transaction.verify_translation(shape, result, delta, allow_existing_straight_repeats=True)
    return result


def rotation(shape, pivot, angle):
    result=rotate(shape,pivot,angle)
    if angle % 360:
        for before,after in zip(locations(shape),locations(result),strict=True):
            if before!=pivot and after==before:
                raise ValueError("不在旋转中心的点未发生可表示的位移。")
    return result


def checked_mirror(shape, a, b):
    # ARC is intrinsically CCW. To preserve its actual start and directed traversal
    # use signed circular spans, never swap endpoints or discretize to chords.
    if isinstance(shape, Arc):
        span = arc_span(shape)
        if span.sweep == 0:
            raise ValueError("零扫角圆弧不能自动转换。")
        if span.sweep == 360:
            directed = Polyline((Vertex(*span.at(span.start), 1),
                                 Vertex(*span.at(span.start+180), 1)), True)
        else:
            directed = Polyline((Vertex(*span.at(span.start), tan(radians(span.sweep)/4)),
                                 Vertex(*span.at(span.start+span.sweep))))
        return mirror(directed, a, b)
    return mirror(shape, a, b)


def affine(shape, origin, matrix, axes=None):
    """Exact affine map of linear/cubic control coordinates before one float rounding."""
    if isinstance(shape,Circle) and axes is not None:
        x,y=axes
        c=affine(DesignPoint(shape.center), origin, matrix).location
        u=(number(shape.radius*x),0) if x>=y else (0,number(shape.radius*y))
        return make_ellipse(c,u,min(x,y)/max(x,y))
    if (isinstance(shape,(Arc,Circle,Ellipse)) or
        isinstance(shape,Polyline) and any(v.bulge for v in shape.vertices) or
        isinstance(shape,CurveChain) and any(s.bulge for s in shape.steps)):
        raise ValueError("非相似变换会产生椭圆或椭圆弧；此组合不能精确表达，不会转为折线。")
    ox,oy=map(Fraction,origin)
    a,b,c,d=matrix
    if a*d-b*c==0:
        raise ValueError("变换矩阵退化。")
    def mapped(p):
        x,y=Fraction(p[0])-ox,Fraction(p[1])-oy
        exact=(ox+a*x+b*y,oy+c*x+d*y)
        out=point(tuple(float(i) for i in exact))
        if any(k!=Fraction(src) and dst==src for k,dst,src in zip(exact,out,p)):
            raise ValueError("变换位移在当前坐标精度下消失。")
        return out
    # All remaining types are affine-covariant point/line/cubic definitions;
    # this mapper preserves directed spans, closure, seam and validates saved joins.
    return _map_similarity(shape,mapped)


def geometry_key(shape):
    """Same-layer duplicate copies, also insensitive to line reversal and closed seam."""
    if isinstance(shape,Line):
        return ("line",tuple(sorted((shape.start,shape.end))))
    if isinstance(shape,Ellipse):
        u=shape.major_axis
        return ("ellipse",shape.center, min(u,(-u[0],-u[1])),shape.ratio) if shape.ratio!=1 else ("circle",shape.center,hypot(*u))
    if isinstance(shape,Circle):
        return ("circle",shape.center,shape.radius)
    if isinstance(shape,Arc):
        s=arc_span(shape)
        return ("circle",s.center,s.radius) if s.sweep==360 else ("arc",s.center,s.radius,s.start%360,s.sweep)
    if isinstance(shape,Polyline):
        if shape.closed and len(shape.vertices)==2 and all(abs(v.bulge)==1 for v in shape.vertices) and shape.vertices[0].bulge==shape.vertices[1].bulge:
            a,b=(v.xy for v in shape.vertices)
            return ("circle",(a[0]/2+b[0]/2,a[1]/2+b[1]/2),hypot((a[0]-b[0])/2,(a[1]-b[1])/2))
        return ("poly",shape.closed,tuple(sorted(min((a.xy,b.xy,a.bulge),(b.xy,a.xy,-a.bulge))
                                                   for a,b in shape.segments())))
    if isinstance(shape,BezierPath):
        return ("cubic",min(shape.points,shape.points[::-1]))
    if isinstance(shape,CurveChain):
        return ("chain",shape.closed,tuple(sorted((geometry_key(g) for g in shape.pieces()),key=repr)))
    return shape


def cost(shape):
    if isinstance(shape,Polyline): return len(shape.vertices)
    if isinstance(shape,CurveChain): return 1+sum(1+len(s.handles) for s in shape.steps)
    if isinstance(shape,BezierPath): return len(shape.points)
    return 4


def _placements(spec, items):
    mode=spec["mode"]
    if mode=="move":
        keys(spec,"base_mm","target_mm")
        delta=vector(point(spec["base_mm"]),point(spec["target_mm"]))
        return [lambda g: checked_translate(g,delta)]
    if mode in {"rotate","shear"}:
        picked="target_mm" in spec
        angular="target_mm" if picked else "angle_deg"
        keys(spec,"base_mm","reference_mm", angular)
        base,ref=point(spec["base_mm"]),point(spec["reference_mm"])
        theta=direction(base,ref)
        angle=direction(base,point(spec[angular]))-theta if picked else number(spec[angular])
        angle=remainder(angle,360) if picked else angle
        if mode=="rotate":
            return [lambda g:rotation(g,base,angle)]
        if not -90 < angle < 90:
            raise ValueError("倾斜角须在 -90° 与 90° 之间，不含端点。")
        x,y=map(Fraction,vector(base,ref))
        # Displacement along the left normal is proportional to reference-axis projection.
        k=Fraction(tan(radians(angle)))/(x*x+y*y)
        matrix=(1-k*x*y,-k*y*y,k*x*x,1+k*x*y)
        return [lambda g:affine(g,base,matrix)]
    if mode=="mirror":
        keys(spec,"base_mm","target_mm")
        a,b=point(spec["base_mm"]),point(spec["target_mm"])
        direction(a,b)
        return [lambda g:checked_mirror(g,a,b)]
    if mode=="scale":
        keys(spec,"base_mm","factors")
        pivot=point(spec["base_mm"]);x,y=point(spec["factors"])
        if min(x,y)<=0:raise ValueError("缩放需两个正倍率；翻转请明确使用镜像。")
        if x==y:
            def scaled(g):
                out=scale_uniform(g,pivot,x)
                for a,b in zip(locations(g),locations(out),strict=True):
                    if x!=1 and any(v!=origin and w==v for origin,v,w in zip(pivot,a,b)):
                        raise ValueError("缩放的轴向位移在当前坐标精度下消失。")
                return out
            return [scaled]
        return [lambda g:affine(g,pivot,(Fraction(x),0,0,Fraction(y)),(x,y))]
    if not spec["keep_original"]:
        raise ValueError("阵列只创建副本，不能隐式移除原件。")
    if mode=="rectangular":
        keys(spec,"rows","columns","step_mm")
        rows,cols=spec["rows"],spec["columns"]
        dx,dy=point(spec["step_mm"])
        offsets=rectangular_offsets(rows,cols,len(items),dx,dy,MAX_RESULTS)
        if rows==cols==1:raise ValueError("没有新增阵列位置。")
        return [lambda g,v=v:checked_translate(g,v) for v in offsets]
    count=spec.get("count")
    if mode=="polar":
        orient=flag(spec.get("rotate_items"))
        keys(spec,"base_mm","count","sweep_deg","rotate_items",*([] if orient else ["anchor_mm"]))
        center=point(spec["base_mm"]);sweep=number(spec["sweep_deg"])
        angles=polar_angles(count,len(items),sweep,MAX_RESULTS)
        if orient:return [lambda g,t=t:rotation(g,center,t) for t in angles]
        anchor=point(spec["anchor_mm"])
        return [lambda g,v=vector(anchor,rotation(DesignPoint(anchor),center,t).location):checked_translate(g,v)
                for t in angles]
    # Unlike a polar array, every along-curve station creates a new copy.
    if type(count) is not int or not 1<=count<=MAX_RESULTS:
        raise ValueError("阵列数量无效或超出预算。")
    keys(spec,"anchor_mm","start_mm","spacing_mm","count","reverse","rotate_items")
    anchor=point(spec["anchor_mm"]);start=number(spec["start_mm"]);spacing=number(spec["spacing_mm"])
    rev=flag(spec["reverse"]);orient=flag(spec["rotate_items"])
    if len(items)<2 or count*(len(items)-1)>MAX_RESULTS or start<0 or spacing<0 or count>1 and not spacing:
        raise ValueError("曲线阵列末项须为导线；指定非负起距和有效间距。")
    guide=items[-1].geometry
    if not isinstance(guide,(Line,Arc,Circle,Polyline)):
        raise ValueError("导线仅支持解析直线/圆弧，不采样样条。")
    if cost(guide)>MAX_CONTROLS:raise ValueError("导线点数超过预算。")
    require_new_shape(guide)
    if isinstance(guide,Arc) and arc_span(guide).sweep==360:
        # segments_of a whole ARC normalizes its seam to zero. Here station zero
        # is an operator-visible datum and must remain the actual stored seam.
        from .segments import circular_segment
        from .geometry import ArcSpan
        span=arc_span(guide)
        edges=tuple(circular_segment(ArcSpan(span.center,span.radius,span.start+t,180)) for t in (0,180))
    else:
        edges=segments_of(guide)
    if rev:edges=tuple(e.reversed() for e in reversed(edges))
    ends=[];s=0.
    for edge in edges:
        s1=number(s+edge.length)
        if s1<=s:raise ValueError("导线段在累计弧长中消失。")
        ends.append(s1);s=s1
    from bisect import bisect_left
    placements=[]
    previous=-1
    for i in range(count):
        at=number(start+i*spacing)
        if at<=previous or not edges or at>s or (is_closed(guide) and at==s and start==0 and i):
            raise ValueError("阵列站点重复、越过导线终点或重复闭合接缝。")
        previous=at
        j=bisect_left(ends,at)
        edge=edges[j]
        if orient and j<len(edges)-1 and at==ends[j]:
            raise ValueError("站点在两段公共端点；切向不唯一时不代选。")
        t=1 if at==ends[j] else (at-(ends[j-1] if j else 0))/edge.length
        dest=point(edge.at(t))
        heading=(edge.arc.start+t*edge.arc.sweep+copysign(90,edge.arc.sweep) if edge.arc else
                 direction(edge.start,edge.end)) if orient else 0
        delta=vector(anchor,dest)
        placements.append(lambda g,v=delta,h=heading:checked_translate(rotation(g,anchor,h),v))
    return placements


def copy_groups(groups, mappings):
    """Rebuild copies of participating group subtrees; original memberships are immutable."""
    if not groups or not mappings:return groups
    parents={g.id:g.parent_id for g in groups}
    selected=mappings[0].keys()
    needed=set()
    for g in groups:
        if not any(k in selected for k in g.entity_ids):continue
        key=g.id
        while key is not None and key not in needed:
            needed.add(key);key=parents[key]
    if len(groups)+len(needed)*len(mappings)>MAX_PROJECT_METADATA_ROWS:
        raise ValueError("分组副本超过工程上限，未应用。")
    extra=[]
    for mapping in mappings:
        keys={g.id:uuid4().hex for g in groups if g.id in needed}
        extra.extend(replace(g,id=keys[g.id],parent_id=keys.get(g.parent_id),
                             entity_ids=tuple(mapping[k] for k in g.entity_ids if k in mapping))
                     for g in groups if g.id in keys)
    return groups+tuple(extra)


def locations(shape):
    if isinstance(shape,(Circle,Ellipse,Arc)):return (shape.center,)
    if isinstance(shape,DesignPoint):return (shape.location,)
    if isinstance(shape,Line):return (shape.start,shape.end)
    if isinstance(shape,Polyline):return tuple(v.xy for v in shape.vertices)
    return shape.points


def stage(doc,items,spec,epoch):
    from .design_repair import Repair
    mode=spec.get("mode")
    if type(mode) is not str or mode not in MODES:raise ValueError("未知精确变换方式。")
    copy=flag(spec.get("keep_original"))
    moving=items[:-1] if mode=="along" else items
    if not moving:raise ValueError("需要图形与末项导线。")
    if any(isinstance(e.geometry, EditableText) for e in moving):
        raise ValueError("请在文字对象编辑中修改定位和大小；不将文字作为普通曲线变换。")
    transforms=_placements(spec,items)
    if len(transforms)*sum(cost(e.geometry) for e in moving)>MAX_CONTROLS:
        raise ValueError("试算控制点数超过预算，请拆分。")
    base=doc.drawing;ids=tuple(e.id for e in items)
    if not len(transforms)*len(moving)<=MAX_RESULTS:raise ValueError("试算对象数超过预算。")
    mappings=[];results=[];changes={};ignored=[];roles=dict(base.contour_roles)
    seen={(e.layer.casefold(),geometry_key(e.geometry)) for e in items} if copy else set()
    for transform in transforms:
        mapping={};witnesses={}
        for e in moving:
            geom=transform(e.geometry)
            if type(geom) is type(e.geometry):
                check_similarity(e.geometry,geom)
            else:
                require_new_shape(geom)
            validate_extents(geom)
            if type(geom) is type(e.geometry) or isinstance(e.geometry,Circle) and isinstance(geom,Ellipse):
                for old,new in zip(locations(e.geometry),locations(geom),strict=True):
                    if witnesses.setdefault(new,old)!=old:
                        raise ValueError("选区中不同位置在同一变换下变成了同一点，未提交。")
            if copy:
                if mode=="mirror" and isinstance(e.geometry,Arc):
                    native=mirror(e.geometry,point(spec["base_mm"]),point(spec["target_mm"]))
                    if (e.layer.casefold(),geometry_key(native)) in seen:
                        raise ValueError("镜像弧的几何支撑和范围与选中原件重合，不新增反向副本。")
                key=(e.layer.casefold(),geometry_key(geom))
                if key in seen:raise ValueError("新副本与当前选区或本批副本同层重合，未提交。")
                seen.add(key)
            item=replace(e,id=uuid4().hex if copy else e.id,geometry=geom)
            results.append(item);mapping[e.id]=item.id
            if copy and roles.get(e.id)=="ignore":ignored.append((item.id,"ignore"))
            if not copy:changes[e.id]=item
        if copy:mappings.append(mapping)
    if not copy and all(e==changes[e.id] for e in moving):
        raise ValueError("变换没有改变图形。")
    entities=base.entities+tuple(results) if copy else tuple(changes.get(e.id,e) for e in base.entities)
    staged=replace(base,entities=entities,groups=copy_groups(base.groups,mappings),contour_roles=base.contour_roles+tuple(ignored))
    validate_project_metadata(staged)
    note=("保留原图及其分组/来源；各批副本保留选中成员的组层次，不冒充导入原件或加工角色" if copy else "保留原对象 ID、分组、来源和角色")
    return Repair(doc,base,doc.revision,epoch,ids,doc.project_path,doc.source_path,uuid4().hex,
                  monotonic()+300,staged,tuple(e.id for e in results),json.dumps(spec,allow_nan=False),
                  f"{note}；预览 {len(results)} 项，确认后整批可撤销。")
