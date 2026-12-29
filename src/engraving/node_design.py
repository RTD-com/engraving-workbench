"""Directed node edits. Anchors, span parameters and handle sides are distinct addresses."""
from dataclasses import replace
from fractions import Fraction as F
from math import dist, hypot, radians, tan

from .geometry import (MAX_CURVE_STEPS, Arc, BezierPath, Circle, CurveChain, CurveStep, DesignPoint, Ellipse, Line, Polyline, Vertex,
                       arc_span, bulge_span, geometry_dict, make_bezier_path, make_curve_chain, make_ellipse, number, point)
from .geometry_review import require_new_shape


def chain(g):
    if isinstance(g, CurveChain):
        return g
    if isinstance(g, Line):
        return CurveChain(g.start, (CurveStep(g.end),), False)
    if isinstance(g, Arc):
        require_new_shape(g)
        span=arc_span(g)
        if not 0<span.sweep<360:
            raise ValueError("没有两个可辨端点，不可作为一条开放原生段编辑。")
        return CurveChain(span.at(span.start),(CurveStep(span.at(span.start+span.sweep),
                          tan(radians(span.sweep)/4)),),False)
    if isinstance(g, Polyline):
        if not g.closed and g.vertices[-1].bulge:
            raise ValueError("末点有未使用的历史凸度，不能静默舍弃。")
        if len(g.vertices) - (not g.closed) > MAX_CURVE_STEPS:
            raise ValueError("单次节点编修的原生跨度超限。")
        return CurveChain(g.vertices[0].xy, tuple(CurveStep(b.xy, a.bulge) for a,b in g.segments()), g.closed)
    if isinstance(g, BezierPath) and (len(g.points)-1)//3 <= MAX_CURVE_STEPS:
        return CurveChain(g.points[0], tuple(CurveStep(b, handles=(c,d)) for _,c,d,b in g.spans()), False)
    raise ValueError("请选择受支持的线、多段线、开放三次路径或原生多义曲线；圆、椭圆和未知图元不自动拆线。")


def anchors(c):
    return (c.start, *(s.end for s in (c.steps[:-1] if c.closed else c.steps)))


def markers(g):
    """Dimensional controls have no topology and cannot be split or fused."""
    if isinstance(g,DesignPoint): return ((g.location,"设计点"),)
    if isinstance(g,(Circle,Ellipse)):
        x,y=g.center
        if isinstance(g,Circle): return ((g.center,"圆心"),((x+g.radius,y),"半径尺寸（+X，非起点）"))
        u,v=g.major_axis,g.minor_axis
        return ((g.center,"中心"),((x+u[0],y+u[1]),"正长轴端"),((x+v[0],y+v[1]),"正短轴端"))
    return tuple((p,"锚点") for p in anchors(chain(g)))


def _dimension(g,i,p):
    pts=markers(g)
    _index(i,len(pts))
    if p==pts[i][0]: raise ValueError("控制点未变化。")
    if isinstance(g,DesignPoint):
        result=DesignPoint(p)
    elif i==0:
        result=Circle(p,g.radius) if isinstance(g,Circle) else make_ellipse(p,g.major_axis,g.ratio)
    else:
        x,y=point((p[0]-g.center[0],p[1]-g.center[1]))
        if isinstance(g,Circle):
            if y!=0 or x<=0: raise ValueError("半径尺寸只沿 +X 设置，不虚构圆起点。")
            result=Circle(g.center,x)
        elif i==1:
            length=number(hypot(x,y))
            if not length: raise ValueError("长轴不能为零。")
            result=make_ellipse(g.center,(x,y),number(hypot(*g.minor_axis))/length)
        else:
            result=make_ellipse(g.center,g.major_axis,number(hypot(x,y))/number(hypot(*g.major_axis)))
        if markers(result)[i][0]!=p:
            raise ValueError("目标不是可精确回读的轴端，不投影斜点或交换轴。")
    require_new_shape(result)
    return (result,)


def _pack(g,c):
    # Use the existing native validation, including arc support and exact closure.
    rows = geometry_dict(c)
    c = make_curve_chain(c.start, rows["steps"], c.closed, joins=c.joins)
    if isinstance(g, BezierPath) and not c.closed and not c.joins and all(s.handles for s in c.steps):
        result = make_bezier_path(c.points)
    elif any(s.handles for s in c.steps):
        result = c
    elif isinstance(g,Line) and len(c.steps)==1 and not c.closed and not c.steps[0].bulge:
        result = Line(c.start,c.steps[0].end)
    else:
        verts = [Vertex(*a,s.bulge) for a,s in zip(anchors(c),c.steps)]
        if not c.closed:
            verts.append(Vertex(*c.steps[-1].end))
        if c.closed and len(verts) < 3 and not any(v.bulge for v in verts):
            raise ValueError("闭合轮廓不能退化为一个点或往返直线。")
        result = Polyline(tuple(verts), c.closed)
    require_new_shape(result)
    return result


def _index(i,n):
    if type(i) is not int or not 0 <= i < n:
        raise ValueError("零基锚点或段号越界；开放末点没有出段。")
    return i


def _exact_float(q,origin):
    value = number(float(q))
    if q != F(origin) and value == origin:
        raise ValueError("毫米坐标舍入吞掉了非零位移/控制柄分量。")
    return value


def _shift(p,a,b):
    return tuple(_exact_float(F(x)+F(v)-F(u),x) for x,u,v in zip(p,a,b))


def _lerp(a,b,t):
    return tuple((1-t)*x+t*y for x,y in zip(a,b))


def _subdivide(a,s,t):
    t = F(number(t))
    if not 0 < t < 1:
        raise ValueError("分段参数必须严格位于 (0,1)。")
    if s.bulge:
        span = bulge_span(Vertex(*a,s.bulge), Vertex(*s.end))
        if span is None:
            raise ValueError("原有圆弧不可表示。")
        p = point(span.at(span.start+float(t)*span.sweep))
        b1,b2 = (number(tan(radians(span.sweep)*float(u)/4)) for u in (t,1-t))
        if not b1 or not b2:
            raise ValueError("圆弧分段后方向不可表示。")
        halves = CurveStep(p,b1), CurveStep(s.end,b2)
    else:
        level = [tuple(map(F,p)) for p in (a,*s.handles,s.end)]
        left,right = [level[0]],[level[-1]]
        while len(level)>1:
            level=[_lerp(x,y,t) for x,y in zip(level,level[1:])]
            left.append(level[0])
            right.append(level[-1])
        def represented(control):
            return tuple(point(tuple(map(float,p))) for p in control)
        L,R = represented(left),represented(right[::-1])
        for exact, actual in ((left,L),(right[::-1],R)):
            if any(x!=y and px==py for x,y,px,py in zip(exact,exact[1:],actual,actual[1:])):
                raise ValueError("细分使非零控制边退化。")
        halves = CurveStep(L[-1],handles=L[1:-1]),CurveStep(R[-1],handles=R[1:-1])
    if halves[0].end in (a,s.end):
        raise ValueError("新锚点不能与该段的已有端点重合。")
    return halves


def _reverse(c):
    starts = (c.start,*(s.end for s in c.steps[:-1]))
    n=len(c.steps)
    return CurveChain(c.steps[-1].end,tuple(CurveStep(a,-s.bulge,s.handles[::-1])
                      for a,s in reversed(tuple(zip(starts,c.steps)))),c.closed,
                      tuple(sorted(((n-i)%n if c.closed else n-i,m) for i,m in c.joins)))


def _rotate(c,i):
    n=len(c.steps)
    return CurveChain(anchors(c)[i],c.steps[i:]+c.steps[:i],True,
                      tuple(sorted(((k-i)%n,m) for k,m in c.joins)))


def _move(c,i,p):
    a=anchors(c)[i]
    steps=list(c.steps)
    if i or c.closed:
        s=steps[i-1]
        hs=(s.handles[0],_shift(s.handles[1],a,p)) if s.handles else ()
        steps[i-1]=replace(s,end=p,handles=hs)
    if i<len(steps) and (s:=steps[i]).handles:
        steps[i]=replace(s,handles=(_shift(s.handles[0],a,p),s.handles[1]))
    return replace(c,start=p if i==0 else c.start,steps=tuple(steps))


def _handle(c,i,side,p,mode):
    if side not in ("in","out"):
        raise ValueError("需要明确编辑入柄或出柄。")
    n=len(c.steps)
    def slot(which):
        j=(i-1 if which=="in" else i)
        if c.closed: j%=n
        return (j,1 if which=="in" else 0) if 0<=j<n and c.steps[j].handles else None
    src=slot(side)
    if not src: raise ValueError("该锚点的指定侧不是三次控制柄。")
    a=anchors(c)[i]
    steps=list(c.steps)
    def put(slot,value):
        j,k=slot
        hs=list(steps[j].handles)
        hs[k]=value
        steps[j]=replace(steps[j],handles=tuple(hs))
    put(src,p)
    if mode in ("symmetric","smooth"):
        other=slot("out" if side=="in" else "in")
        if not other or p==a:
            raise ValueError("双柄连接需要内部节点和非零的两侧三次控制柄。")
        old=c.steps[other[0]].handles[other[1]]
        dx,dy=(F(x)-F(y) for x,y in zip(p,a))
        scale=F(1)
        if mode=="smooth":
            if old==a:
                raise ValueError("旧对侧控制柄长度为零，不能指定平滑方向。")
            scale=F(number(dist(old,a)))/F(number(hypot(float(dx),float(dy))))
        put(other,tuple(_exact_float(F(x)-scale*d,x) for x,d in zip(a,(dx,dy))))
    return replace(c,steps=tuple(steps))


def _fuse(c,i,d,j,at):
    if c.closed or (d is not None and d.closed):
        raise ValueError("仅开放路径的两个端点可融合。")
    n=len(c.steps)
    if i not in (0,n) or type(j) is not int or j not in (0,len(d.steps) if d else n):
        raise ValueError("融合必须分别指定两端点。")
    if d is None and i==j:
        raise ValueError("闭合需要两个不同的端点。")
    if d is not None:
        if i==0: c=_reverse(c)
        if j!=0: d=_reverse(d)
    a,b=c.steps[-1].end,(d or c).start
    if at is None and a!=b:
        raise ValueError("端点并不重合；须明确提供融合后坐标，不自动取中点或补线。")
    if at is not None:
        p=point(at)
        c=_move(c,n,p)
        if d is None: c=_move(c,0,p)
        else: d=_move(d,0,p)
    if d is None:
        return replace(c,closed=True)
    return replace(c,steps=c.steps+d.steps,joins=c.joins+tuple((k+n,m) for k,m in d.joins))


_FIELDS={
    "insert":{"t"}, "delete":set(), "delete_chord":set(), "separate":set(), "move":{"point_mm"},
    "fuse":{"other_index"}, "to_line":set(), "to_arc":{"sweep_deg"},
    "to_cubic":{"out_mm","in_mm"}, "handle":{"side","point_mm"}, "join":{"mode","side"}, "align_tangent":set(),
}


def edit(shapes,spec):
    if type(spec) is not dict or not isinstance(op:=spec.get("operation"),str) or op not in _FIELDS:
        raise ValueError("需要明确节点操作。")
    fields={"operation","index"}|_FIELDS[op]
    if spec.keys()!=fields and not (op=="fuse" and spec.keys()==fields|{"point_mm"}):
        raise ValueError("节点参数有缺失或多余；不猜默认值。")
    if len(shapes) not in ((1,2) if op=="fuse" else (1,)):
        raise ValueError("除两对象端点融合以外，一次只编辑一个对象。")
    if "point_mm" in spec and spec["point_mm"] is None:
        raise ValueError("坐标必须是两个有限毫米值；重合端点原位融合不应提供坐标字段。")
    g=shapes[0]
    if isinstance(g,(DesignPoint,Circle,Ellipse)):
        if op!="move": raise ValueError("位置或尺寸控制点不可增删或融合。")
        return _dimension(g,spec["index"],point(spec["point_mm"]))
    c=chain(g)
    _pack(g,c)  # reject unreadable legacy spans rather than altering a second, unseen location.
    aa=anchors(c)
    i=_index(spec["index"],len(aa))
    n=len(c.steps)
    steps=list(c.steps)
    links=dict(c.joins)
    if op=="move":
        result=_move(c,i,point(spec["point_mm"]))
    elif op=="insert":
        _index(i,n)
        steps[i:i+1]=_subdivide(aa[i],steps[i],spec["t"])
        result=replace(c,steps=tuple(steps),joins=tuple((k+(k>i),m) for k,m in c.joins))
    elif op=="separate":
        if c.closed:
            opened=_rotate(c,i)
            return (_pack(g,replace(opened,closed=False,joins=tuple(x for x in opened.joins if x[0]!=0))),)
        if not 0<i<n:
            raise ValueError("开放端点已经断开。")
        return (_pack(g,CurveChain(c.start,c.steps[:i],False,tuple((k,m) for k,m in c.joins if k<i))),
                _pack(g,CurveChain(aa[i],c.steps[i:],False,tuple((k-i,m) for k,m in c.joins if k>i))))
    elif op=="fuse":
        d=None if len(shapes)==1 else chain(shapes[1])
        if d is not None: _pack(shapes[1],d)
        result=_fuse(c,i,d,spec["other_index"],spec.get("point_mm"))
    elif op in ("delete","delete_chord"):
        if n==1:
            raise ValueError("删除将移除整个对象；请用明确的删除对象命令。")
        if not c.closed and i in (0,n):
            result=(CurveChain(aa[1],c.steps[1:],False,tuple((k-1,m) for k,m in c.joins if k>1)) if i==0
                    else replace(c,steps=c.steps[:-1],joins=tuple((k,m) for k,m in c.joins if k<n-1)))
        else:
            # Removing an interior anchor replaces exactly the two adjacent spans with a single chord.
            if c.closed and i==0:
                c=_rotate(c,1)
                i=n-1
            a,b=c.steps[i-1:i+1]
            if (a.handles or b.handles or a.bulge or b.bulge) and op!="delete_chord":
                raise ValueError("相邻含弧或三次曲线；若确定替换为弦，须明确选择删点并用直弦替换。")
            result=replace(c,steps=c.steps[:i-1]+(CurveStep(b.end),)+c.steps[i+1:],
                           joins=tuple((k-(k>i),m) for k,m in c.joins if k!=i))
    elif op in ("to_line","to_arc","to_cubic"):
        _index(i,n)
        s=steps[i]
        if op=="to_arc":
            sweep=number(spec["sweep_deg"])
            if not 0<abs(sweep)<360: raise ValueError("请输入不为零且绝对值小于 360° 的有向扫角。")
            bulge=number(tan(radians(sweep)/4))
            if not bulge: raise ValueError("非零扫角在当前精度下退化。")
            steps[i]=CurveStep(s.end,bulge)
        elif op=="to_cubic":
            steps[i]=CurveStep(s.end,handles=(point(spec["out_mm"]),point(spec["in_mm"])))
        else:
            steps[i]=CurveStep(s.end)
        result=replace(c,steps=tuple(steps))
    elif op=="align_tangent":
        if not c.closed and not 0<i<n:
            raise ValueError("单侧端点没有相邻的定向段。")
        before,after=steps[i-1],steps[i]
        if bool(before.handles)==bool(after.handles):
            raise ValueError("请选择一侧三次曲线、另一侧直线或圆弧的锚点。")
        # Directed chord rotated by +/- half the signed sweep. Work from native
        # bulge, not a tessellated neighbor. The line/arc never changes shape.
        cubic_after=bool(after.handles)
        fixed=before if cubic_after else after
        start=aa[(i-1)%len(aa)] if cubic_after else aa[i]
        dx,dy=(F(v)-F(u) for u,v in zip(start,fixed.end))
        b=F(fixed.bulge)*(1 if cubic_after else -1)
        ca,sa=1-b*b,2*b
        tx,ty=ca*dx-sa*dy,sa*dx+ca*dy
        largest=max(abs(tx),abs(ty))
        if not largest: raise ValueError("固定段没有可判的切线。")
        tx,ty=tx/largest,ty/largest
        h=after.handles[0] if cubic_after else before.handles[1]
        a=aa[i]
        if a==h: raise ValueError("原控制柄没有可保留的长度。")
        factor=F(number(dist(a,h)))/F(number(hypot(float(tx),float(ty))))*(1 if cubic_after else -1)
        p=tuple(_exact_float(F(x)+q*factor,x) for x,q in zip(a,(tx,ty)))
        actual=tuple((F(x)-F(y))*(1 if cubic_after else -1) for x,y in zip(p,a))
        dot=tx*actual[0]+ty*actual[1]
        if dot<=0 or abs(tx*actual[1]-ty*actual[0])>dot*F(1,10**12):
            raise ValueError("当前坐标无法可靠对齐实际手柄方向。")
        result=_handle(c,i,"out" if cubic_after else "in",p,"corner")
    elif op=="handle":
        result=_handle(c,i,spec["side"],point(spec["point_mm"]),links.get(i,"corner"))
    else:
        mode,side=spec["mode"],spec["side"]
        if mode not in ("corner","smooth","symmetric") or side not in ("in","out"):
            raise ValueError("需要连接方式和主导柄侧。")
        j=(i-1 if side=="in" else i)
        if c.closed: j%=n
        if not 0<=j<n or not steps[j].handles:
            raise ValueError("主导柄侧不存在。")
        if mode=="corner":
            links.pop(i,None)
            result=c
        else:
            result=_handle(c,i,side,steps[j].handles[1 if side=="in" else 0],mode)
            links[i]=mode
        result=replace(result,joins=tuple(sorted(links.items())))
    if len(shapes)==1 and result==c:
        raise ValueError("该操作没有改变对象，不改变原有图元类型。")
    shape=_pack(g,result)
    if len(shapes)==1 and shape==g:
        raise ValueError("该操作没有改变对象。")
    return (shape,)
