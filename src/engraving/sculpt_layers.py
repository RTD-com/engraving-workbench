"""A312: independently authored design-grid layer state. No brush, device, or file output."""
from base64 import b64encode
from dataclasses import dataclass, field, replace
from hashlib import sha256
from math import isfinite
import re
from struct import Struct

from .geometry import number
from .height_grid import DESIGN_Z, SOURCE_Z, HeightGrid, _blob
from .spatial_design import Origin, _id

F = Struct("<f")
MAX_POINTS = 1_048_576  # Aggregate across all layer copies.
MAX_AXIS = 65_536  # Bound section knot arrays even on one-row inputs.
MAX_MODELS = 8
MODES = ("initialize", "configure", "mark_color", "set_sample", "solidify", "liquefy", "erase_flow")
LAYERS = ("solid", "flow", "composite")


def _vec(value, n, fn):
    if not isinstance(value, (tuple, list)) or len(value) != n:
        raise ValueError(f"需要 {n} 个分量。")
    return tuple(fn(v) for v in value)


def _byte(v):
    if type(v) is not int or not 0 <= v <= 255:
        raise ValueError("色样每个通道须为 0–255 整数。")
    return v


def _exact(v):
    if not isfinite(v) or abs(v) > 3.4028234663852886e38:
        raise ValueError("超出设计网格有限数范围。")
    raw = F.pack(v)
    if F.unpack(raw)[0] != v:
        raise ValueError("此高度无法在两层和原生采样精度下无损表示。")
    return raw


def _sum(a, b):
    # Preserve the original signed zero when no flow is present.
    if b==0:return a
    s=a+b
    # A binary64 provisional sum can itself lose a tiny, nonzero float32
    # flow (e.g. 2**100 + 1). Refuse before checking float32 round-trip.
    residual=(a-s)+b if abs(a)>=abs(b) else (b-s)+a
    if residual!=0:raise ValueError("两层高度相加不能无损表示。")
    return s


@dataclass(frozen=True, slots=True)
class Policy:
    box: tuple | None = None           # inclusive design XY mm; not a contour-interior test
    color_mode: str = "off"
    color: tuple | None = None        # exact triplet identity, no assumed RGB/BGR conversion
    height_mode: str = "both"

    def __post_init__(self):
        if self.box is not None:
            box = _vec(self.box, 4, number)
            if box[0] > box[2] or box[1] > box[3]:
                raise ValueError("工作框的最小值不可大于最大值。")
            object.__setattr__(self, "box", box)
        if self.color_mode not in ("off", "inside", "outside") or self.height_mode not in ("both", "raise", "lower"):
            raise ValueError("颜色或高度限制模式无效。")
        if self.color is not None:
            object.__setattr__(self, "color", _vec(self.color, 3, _byte))
        if (self.color_mode == "off") != (self.color is None):
            raise ValueError("启用颜色约束须指定一个当前色样；关闭时不应指定色样。")

    def wire(self):
        return dict(box=self.box, color_mode=self.color_mode, color=self.color, height_mode=self.height_mode)

    def allows(self, grid, labels, index):
        row, col = divmod(index, grid.nx)
        if self.box is not None:
            x = grid.origin_xy_mm[0] + col * grid.pitch_xy_mm[0]
            y = grid.origin_xy_mm[1] + row * grid.pitch_xy_mm[1]
            if not (self.box[0] <= x <= self.box[2] and self.box[1] <= y <= self.box[3]):
                return False
        if self.color_mode == "off":
            return True
        offset = 4 * index
        # Unknown is neither "inside" nor "outside"; never silently grant write access.
        return labels[offset] == 1 and ((labels[offset+1:offset+4] == bytes(self.color)) == (self.color_mode == "inside"))


def source_fingerprint(g):
    # Semantic geometry + color, not a GUI label, source file path or machine datum.
    meta = repr((g.id, g.nx, g.ny, g.origin_xy_mm, g.pitch_xy_mm, g.z_basis,
                 g.z_datum_mm, g.color_marker_raw, g.color_triplets is not None)).encode("utf-8")
    h = sha256(meta); h.update(g.elevations)
    if g.color_triplets is not None: h.update(g.color_triplets)
    return h.hexdigest()


def frame(g):
    return (*g.origin_xy_mm,*g.pitch_xy_mm,g.z_basis,g.z_datum_mm)


@dataclass(frozen=True, slots=True)
class Layers:
    grid_id: str
    source_id: str
    source_hash: str
    nx: int
    ny: int
    coordinate_frame: tuple
    solid: bytes
    flow: bytes
    labels: bytes                     # [known, raw0, raw1, raw2] per sample
    policy: Policy
    _combined: bytes = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        _id(self.grid_id); _id(self.source_id)
        if self.grid_id == self.source_id or not isinstance(self.source_hash, str) or not re.fullmatch("[0-9a-f]{64}", self.source_hash):
            raise ValueError("雕塑副本必须有独立 ID 与来源指纹。")
        if type(self.nx) is not int or type(self.ny) is not int or min(self.nx, self.ny) < 1 or max(self.nx,self.ny) > MAX_AXIS or self.nx*self.ny > MAX_POINTS:
            raise ValueError("雕塑分层尺寸超出支持范围。")
        f=self.coordinate_frame
        if not isinstance(f,(tuple,list)) or len(f)!=6:
            raise ValueError("雕塑模型缺少 XY 间距或高度基准状态。")
        xy=tuple(number(v) for v in f[:4])
        if min(xy[2:])<=0 or f[4] not in (SOURCE_Z,DESIGN_Z) or (f[4]==SOURCE_Z)!=(f[5] is None):
            raise ValueError("雕塑工作坐标或高度基准无效。")
        object.__setattr__(self,"coordinate_frame",(*xy,f[4],None if f[5] is None else number(f[5])))
        if type(self.policy) is not Policy or any(type(t) is not bytes or len(t) != 4*self.nx*self.ny for t in (self.solid,self.flow,self.labels)):
            raise ValueError("雕塑层和色样必须与模型相同尺寸。")
        for i in range(0,len(self.labels),4):
            if self.labels[i] not in (0,1) or self.labels[i] == 0 and self.labels[i+1:i+4] != bytes(3):
                raise ValueError("未知色样不能携带伪造的颜色。")
        # Also rejects nonfinite components and a sum impossible to store in the grid.
        object.__setattr__(self, "_combined", self._combine())

    def composite(self):
        return self._combined

    def _combine(self):
        # Both inputs are immutable bytes. Keep signed zeros in an untouched base.
        if self.flow.count(0) == len(self.flow):
            if not all(isfinite(v) for v, in F.iter_unpack(self.solid)):
                raise ValueError("雕塑层包含非有限高度。")
            return self.solid
        out = bytearray()
        for (a,), (b,) in zip(F.iter_unpack(self.solid), F.iter_unpack(self.flow)):
            if not (isfinite(a) and isfinite(b)):
                raise ValueError("雕塑层包含非有限高度。")
            out.extend(_exact(_sum(a,b)))
        return bytes(out)

    def bytes_for(self, layer):
        if layer == "solid": return self.solid
        if layer == "flow": return self.flow
        if layer == "composite": return self.composite()
        raise ValueError("显示层须为固化、流动或复合。")

    def wire(self):
        return dict(grid_id=self.grid_id, source_id=self.source_id, source_hash=self.source_hash,
                    nx=self.nx, ny=self.ny, coordinate_frame=self.coordinate_frame, policy=self.policy.wire(),
                    **{k:b64encode(getattr(self,k)).decode("ascii") for k in ("solid","flow","labels")})


class ChangedCells:
    """Streaming extent for edits that visit each changed sample once."""

    def __init__(self):
        self.count = 0

    def add(self, x, y):
        if self.count:
            left, bottom, right, top = self.bounds
            self.bounds = min(x, left), min(y, bottom), max(x, right), max(y, top)
        else:
            self.bounds = x, y, x, y
        self.count += 1


def check_budget(sizes):
    total = 0
    for x, y in sizes:
        if type(x) is not int or type(y) is not int or min(x,y) < 1 or max(x,y) > MAX_AXIS:
            raise ValueError(f"雕塑每轴须为 1–{MAX_AXIS:,} 个采样。")
        total += x*y
        if total > MAX_POINTS:
            raise ValueError(f"雕塑分层总采样超过 {MAX_POINTS:,} 点，未自动降采样。")


def initialize(g, new_id, progress=None):
    check_budget([(g.nx, g.ny)])
    labels = bytearray(4*g.count)
    for start in range(0, g.count, 16384):
        if progress:
            progress(start, g.count)
        if g.color_triplets is not None:
            end = min(start+16384, g.count)
            labels[4*start:4*end:4] = bytes([1])*(end-start)
            for j in range(3):
                labels[4*start+j+1:4*end:4] = g.color_triplets[3*start+j:3*end:3]
    r=Layers(new_id,g.id,source_fingerprint(g),g.nx,g.ny,frame(g),g.elevations,bytes(4*g.count),bytes(labels),Policy())
    # Clear inherited recipe/source bindings. Source remains untouched in the project.
    derived=HeightGrid(new_id,("雕塑："+g.name)[:120],g.nx,g.ny,g.origin_xy_mm,g.pitch_xy_mm,g.elevations,
                       g.color_triplets,g.color_marker_raw,g.z_basis,g.z_datum_mm,design_origin=Origin("authored"))
    return r, derived


def update(g, r, mode, *, policy=None, swatch=None, cell=None, height_mm=None, target=None):
    """All operations use the stored policy; configuring it is one separately reviewed edit."""
    if mode == "configure":
        if type(policy) is not Policy or any(v is not None for v in (swatch,cell,height_mm,target)):
            raise ValueError("设置限制只接收完整的保护条件。")
        if r.policy == policy: raise ValueError("限制没有变化。")
        return replace(r,policy=policy),g,0
    if policy is not None or mode not in MODES[2:]:
        raise ValueError("未知操作，或将修改与改变保护条件混在同一步。")
    if (mode=="mark_color") != (swatch is not None):
        raise ValueError("标色操作须提供色样；高度操作不接受色样。")
    if swatch is not None: swatch=bytes(_vec(swatch,3,_byte))
    if mode=="set_sample":
        if target not in ("composite","flow"): raise ValueError("固化层不能直接赋高。")
        if not isinstance(cell,(list,tuple)) or len(cell)!=2 or any(type(i) is not int for i in cell):
            raise ValueError("请给出 [行,列] 零基整点。")
        row,col=cell
        if not (0<=row<g.ny and 0<=col<g.nx): raise ValueError("采样点在网格之外。")
        h=number(height_mm);_exact(h)
        indices=(row*g.nx+col,)
    else:
        if any(v is not None for v in (cell,height_mm,target)):
            raise ValueError("此操作不接受单点高度参数。")
        indices=range(g.count)
    solid = bytearray(r.solid) if mode in ("solidify", "liquefy") else r.solid
    flow = r.flow if mode == "mark_color" else bytearray(r.flow)
    labels = bytearray(r.labels) if mode == "mark_color" else r.labels
    changed=0
    for i in indices:
        if not r.policy.allows(g,r.labels,i):continue
        j=4*i
        a=F.unpack_from(r.solid,j)[0];b=F.unpack_from(r.flow,j)[0]
        z=_sum(a,b)
        if mode=="mark_color":
            raw=b"\x01"+swatch
            if raw!=labels[j:j+4]:labels[j:j+4]=raw;changed+=1
            continue
        if mode=="solidify":aa,bb=z,0.
        elif mode=="liquefy":aa,bb=(z if z==0 else 0.),z
        elif mode=="erase_flow":aa,bb=a,0.
        else:aa,bb=a,(h-a if target=="composite" else h)
        new=_sum(aa,bb)
        if mode=="set_sample" and target=="composite" and new!=h:
            raise ValueError("层差不能精确表示指定复合高度。")
        if (r.policy.height_mode=="raise" and new<z) or (r.policy.height_mode=="lower" and new>z):continue
        av,bv=_exact(aa),_exact(bb);_exact(new)
        if av!=solid[j:j+4] or bv!=flow[j:j+4]:
            if av != solid[j:j+4]:
                solid[j:j+4] = av
            flow[j:j+4]=bv;changed+=1
    if not changed:raise ValueError("没有可修改的采样；请核对保护区、升降限制和目标值。")
    n=replace(r,solid=bytes(solid),flow=bytes(flow),labels=bytes(labels))
    elev=n.composite()
    return n,(g if elev==g.elevations else replace(g,elevations=elev)),changed


def read_rows(rows):
    if type(rows) is not list or not 1<=len(rows)<=MAX_MODELS:raise ValueError("雕塑模型数量无效。")
    if any(type(row) is not dict for row in rows):
        raise ValueError("雕塑记录字段无效。")
    check_budget((row.get("nx"), row.get("ny")) for row in rows)
    result=[]
    for row in rows:
        if type(row) is not dict or set(row)!={"grid_id","source_id","source_hash","nx","ny","coordinate_frame","policy","solid","flow","labels"}:
            raise ValueError("雕塑记录字段无效。")
        x,y=row["nx"],row["ny"]
        p=row["policy"]
        if type(p) is not dict or set(p)!={"box","color_mode","color","height_mode"}:raise ValueError("保护规则字段无效。")
        result.append(Layers(row["grid_id"],row["source_id"],row["source_hash"],x,y,row["coordinate_frame"],
                             *(_blob(row[k],4*x*y,k) for k in ("solid","flow","labels")),Policy(**p)))
    return tuple(result)


def validate(d):
    rows=d.sculpt_layers
    if type(rows) is not tuple or len(rows)>MAX_MODELS:raise ValueError("无效的雕塑模型列表。")
    check_budget((r.nx, r.ny) for r in rows if type(r) is Layers)
    grids={g.id:g for g in d.height_grids};seen=set()
    for r in rows:
        if type(r) is not Layers or r.grid_id in seen:raise ValueError("无效或重复的雕塑模型。")
        seen.add(r.grid_id);g=grids.get(r.grid_id)
        if (g is None or (g.nx,g.ny)!=(r.nx,r.ny) or frame(g)!=r.coordinate_frame or
                g.elevations!=r.composite() or g.design_origin!=Origin("authored")):
            raise ValueError("雕塑模型缺失，或复合层、坐标与实际网格不一致。")
    if any(r.source_id in seen for r in rows):raise ValueError("不可循环引用或将其他雕塑副本冒充原始网格。")
