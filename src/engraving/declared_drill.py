"""A405 fixed-diameter ordered point jobs, independently calculated from design geometry.

The declared ideal cylindrical footprint is not a drill-tip, holder or machine model.
"""
from dataclasses import replace
from fractions import Fraction
import json
from math import hypot

from . import fixture_setup as fixture
from .document import WorkbenchError
from .geometry import Circle, DesignPoint, number
from .machining_setup import _checked
from .process_catalog import snapshot
from .segments import EPSILON

MODE = "declared_drill"
LIMIT = 64


def error(code, message):
    raise WorkbenchError(code, message)


def parameters(raw):
    # Origin and stock XY are part of the saved nominal planar convention. Never infer them
    # from a drawing's extent; reconcile both with the current fixture below on every solve.
    from .cam import parameters as base
    fields = {"mode", "tool_id", "tool_diameter_mm", "work_origin_mm", "stock_bounds_mm",
              "safety_z_mm", "max_stepdown_mm", "depth_mm", "targets"}
    if type(raw) is not dict or raw.keys() != fields:
        error("POINT_JOB_FIELDS", "钻孔清单须填写全部字段，不接受默认工艺。")
    ref = raw["tool_id"]
    if type(ref) is not str or not 1 <= len(ref) <= 80:
        error("POINT_JOB_TOOL", "刀具须选工程刀具库确切版本。")
    rows = raw["targets"]
    if type(rows) is not list or not 1 <= len(rows) <= LIMIT:
        error("POINT_JOB_TARGETS", "请显式列出 1–64 个目标，首行为首孔。")
    out, keys = [], set()
    for i, row in enumerate(rows, 1):
        if type(row) is not dict or row.keys() != {"entity_id", "feature", "diameter_mm"}:
            error("POINT_JOB_TARGETS", f"第 {i} 行需要对象、取点方式和目标孔径。")
        key, feature = row["entity_id"], row["feature"]
        if type(key) is not str or not 1 <= len(key) <= 128 or feature not in ("design_point", "circle_center"):
            error("POINT_JOB_TARGETS", f"第 {i} 行来源或取点方式无效。")
        if key in keys:
            error("POINT_JOB_REPEATED_ID", f"第 {i} 行重复引用了 {key}。")
        keys.add(key)
        try:
            size = number(row["diameter_mm"])
        except (ValueError, OverflowError, TypeError) as exc:
            raise WorkbenchError("POINT_JOB_DIAMETER", f"{key} 未明确孔径。") from exc
        if not EPSILON < size <= 1_000_000:
            error("POINT_JOB_DIAMETER", f"{key} 孔径应为有效正毫米值。")
        out.append(dict(entity_id=key, feature=feature, diameter_mm=size))
    spec = base({**{k: raw[k] for k in fields - {"targets", "tool_id", "mode"}}, "mode":"drill_points"})
    del spec["compensation"]
    return dict(spec, mode=MODE, targets=out, tool_id=ref)


def fixture_fields(drawing):
    if not drawing.fixture_setup_json:
        error("POINT_JOB_FIXTURE", "先声明 A403 装夹和加工表面。")
    try:
        f = fixture.normalized(json.loads(drawing.fixture_setup_json), drawing.process_catalog)
    except (ValueError, TypeError, OverflowError) as exc:
        raise WorkbenchError("POINT_JOB_FIXTURE", str(exc)) from exc
    if any(f[k] is None for k in (*fixture.FRAMES, "stock_bounds", "device_bounds", "clamps_stock")):
        error("POINT_JOB_FIXTURE", "装夹信息不完整，不生成钻孔清单。")
    model, stock = f["model_to_work"], f["stock_to_work"]
    if any(p["turn"] or p["flip_x"] for p in (model, stock)):
        error("POINT_JOB_FIXTURE", "当前二维钻孔仅支持模型和毛坯轴平行工件轴的平移装夹。")
    if f["work_to_device"]["flip_x"] and not f["work_to_device"]["flip_confirmed"]:
        error("POINT_JOB_FIXTURE", "设备翻面尚未确认。")
    x,y,z = map(Fraction, stock["offset"])
    l,b,_,r,t,top = map(Fraction, f["stock_bounds"])
    if top+z != 0:
        error("POINT_JOB_DATUM", "钻孔深度从明确设为工件 Z=0 的毛坯上表面量起。")
    box = [_checked(float(n), n) for n in (l+x,b+y,r+x,t+y)]
    return f, [-v for v in model["offset"][:2]], box


def _tool(drawing, ref):
    rows = [r for r in drawing.process_catalog if r.kind == "tool"]
    e = next((r for r in rows if r.identity == ref), None)
    if e is None or any(r.key == e.key and r.archived for r in rows):
        error("POINT_JOB_TOOL", f"刀具版本 {ref} 不存在或已归档。")
    item = snapshot(e)
    if item["value"]["fields"]["shape"] != "drill":
        error("POINT_JOB_TOOL", "此工序须显式登记钻头；不将平底刀、球刀、V 刀或未知刀形推定为钻头。")
    diameter = item["dimensions_mm"]["diameter_mm"]
    if diameter is None:
        error("POINT_JOB_TOOL", f"刀具 {ref} 没有声明直径。")
    return diameter


def _sweep_check(f, a, b, radius, label):
    """Work XYZ segment versus boxes, expanded XY by radius (conservative at corners)."""
    for frame, pose, inverse in (("stock", f["stock_to_work"], True), ("device", f["work_to_device"], False)):
        pts = [fixture._move(p, pose, inverse=inverse) for p in (a, b)]
        if frame == "device":
            lo = f["device_bounds"][:3]; hi = f["device_bounds"][3:]
            for p in pts:
                for dim,margin in enumerate((radius, radius, 0)):
                    if p[dim]-margin < lo[dim] or p[dim]+margin > hi[dim]:
                        error("POINT_JOB_TRAVEL", f"{label} 超出声明行程。")
        else:
            for j, box in enumerate(f["clamps_stock"]):
                # Right-angle poses preserve the nominal XY radius.
                low, high = list(map(Fraction,box[:3])), list(map(Fraction,box[3:]))
                for dim in (0,1):
                    low[dim] -= radius
                    high[dim] += radius
                if fixture._touches(*pts, low+high):
                    error("POINT_JOB_CLAMP", f"{label} 可能触碰第 {j+1} 个夹具。")


def solve(drawing, entities, spec):
    from . import cam
    if drawing is None:
        error("POINT_JOB_FIXTURE", "须在声明刀具和装夹的工程中计算。")
    f, origin, bounds = fixture_fields(drawing)
    if spec["work_origin_mm"] != origin or spec["stock_bounds_mm"] != bounds:
        error("POINT_JOB_DATUM", "工序坐标原点或毛坯范围与当前装夹不符。")
    diameter = spec["tool_diameter_mm"]
    if _tool(drawing, spec["tool_id"]) != diameter:
        error("POINT_JOB_TOOL", "工序声明与刀具版本的标称直径不一致。")
    targets = spec["targets"]
    by_id = {e.id:e for e in entities}
    hidden = {layer.name.casefold() for layer in drawing.layers if not layer.visible}
    for e in entities:
        if e.layer.casefold() in hidden:
            error("POINT_JOB_HIDDEN", f"孔源 {e.id} 所在层不可见，不能在清单中悄悄采用。")
    wanted = {row["entity_id"] for row in targets}
    if len(by_id) != len(entities) or wanted != set(by_id):
        error("POINT_JOB_SELECTION", f"选择和清单不一致。选择中缺少：{sorted(wanted-set(by_id))}；清单中缺少：{sorted(set(by_id)-wanted)}。")
    centers, synthetic, review = [], [], []
    for rank, row in enumerate(targets, 1):
        key, feature = row["entity_id"], row["feature"]
        e = by_id[key]; g = e.geometry
        if feature == "circle_center" and isinstance(g, Circle):
            at = g.center
            if abs(Fraction(g.radius)*2 - Fraction(row["diameter_mm"])) > EPSILON:
                error("POINT_JOB_DIAMETER", f"第 {rank} 孔 {key} 的圆径与目标不符。")
        elif feature == "design_point" and isinstance(g, DesignPoint):
            at = g.location
        else:
            error("POINT_JOB_FEATURE", f"第 {rank} 孔 {key} 的对象类型与取点声明不符。")
        if abs(Fraction(row["diameter_mm"]) - Fraction(diameter)) > EPSILON:
            error("POINT_JOB_DIAMETER", f"第 {rank} 孔 {key} 与刀径不符；请按孔径拆分，不代替扩孔。")
        for prev, p in centers:
            if hypot(at[0]-p[0], at[1]-p[1]) <= EPSILON:
                error("POINT_JOB_DUPLICATE", f"第 {rank} 孔 {key} 与 {prev} 的位置重合。")
        centers.append((key, at))
        # Only this one already confirmed feature becomes a solver footprint. No drawing mutation.
        synthetic.append(replace(e, geometry=Circle(at, diameter/2)))
        review.append(dict(row, order=rank, model_xy_mm=list(at)))
    prior = {r["entity_id"]: i for i,r in enumerate(targets)}
    legacy = {k:v for k,v in spec.items() if k not in ("targets","tool_id")}
    legacy.update(mode="drill_points", compensation="none")
    coords = sorted(cam._drill_paths(synthetic, legacy), key=lambda x: prior[x[0]["entity_id"]])
    radius = Fraction(diameter)/2; safe = Fraction(spec["safety_z_mm"]); depth = Fraction(spec["depth_mm"])
    model_surface = -Fraction(f["model_to_work"]["offset"][2])
    top = _checked(float(model_surface), model_surface)
    bottom = _checked(float(model_surface-depth), model_surface-depth)
    prev = None; first = None
    sx,sy,sz = map(Fraction,f["stock_to_work"]["offset"])
    lo = list(map(Fraction, f["stock_bounds"][:3])); hi = list(map(Fraction,f["stock_bounds"][3:]))
    for (key,at),(_,footprint,_,_),r in zip(centers,coords,review,strict=True):
        try:
            fixture.require_fixture_probe(drawing, [[*at,top],[*at,bottom]])
        except (ValueError, TypeError, OverflowError) as exc:
            raise WorkbenchError("POINT_JOB_FIXTURE", f"{key}：{exc}") from exc
        x,y = (Fraction(at[i]) - Fraction(origin[i]) for i in (0,1))
        nominal = tuple(map(Fraction, footprint.center))
        # Test both analytic coordinates and their rendered binary equivalents, keeping the
        # envelope conservative even if the coordinate converter allowed a fractional ULP.
        for px,py in ((x,y), nominal):
            if not (lo[0]+radius <= px-sx <= hi[0]-radius and lo[1]+radius <= py-sy <= hi[1]-radius
                    and lo[2] <= -depth-sz <= hi[2]):
                error("POINT_JOB_STOCK", f"{key} 的标称孔体超出毛坯。")
            _sweep_check(f, (px,py,safe), (px,py,-depth), radius, key)
        pos = (*nominal, safe)
        if first is None:
            first = pos
        if prev is not None:
            _sweep_check(f, prev, pos, radius, "移至 "+key)
        prev=pos
        r["work_xy_mm"] = list(footprint.center)
    if depth > Fraction(spec["max_stepdown_mm"]):
        _sweep_check(f, prev, first, radius, "下一层返回首孔")
    result = cam._finish_preview(coords, legacy, "declared_nominal_drill_projection")
    result["parameters"] = spec
    result["point_job_review"] = {"targets":review, "levels_work_z_mm":[l["z_mm"] for l in result["levels"]],
                                  "order":"layer_then_declared_target", "tool_id":spec["tool_id"],
                                  "material_ref": f["material_ref"], "fixture_checked":True,
                                  "tip_allowance_mm":None, "feed_mm_min":None, "spindle_rpm":None,
                                  "machine_output_allowed":False, "machining_approved":False}
    return result
