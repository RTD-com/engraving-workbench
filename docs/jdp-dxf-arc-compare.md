# JDP 与 R12 DXF 独立圆弧对照（083）

和[直线、圆对照（082）](jdp-dxf-primitive-compare.md)一样，这项检查只读两个文件，不更改图纸。它区分跨零度的短弧和端点相同、但从另一侧绕行的长弧。

```json
{
  "jdp_path": "jdp-arcs.jdp",
  "dxf_path": "r12-arcs.dxf",
  "jdp_layer": "CROSSING",
  "dxf_layer": "R12_SHORT",
  "tolerance_mm": 0.001,
  "dxf_source_unit": "mm"
}
```

在工作区调用 MCP `compare_jdp_dxf_arc`。两份源文件都需完整可读，图层名精确匹配并各含一条独立圆弧。只支持现有 JDP 5.21 `0x5021` 的已验证独立圆弧记录和 R12 `ARC`，不把圆或多段线拆成圆弧。R12 模型空间可有验证通过的 LINE、CIRCLE、ARC；未知图元、非平面或非空图纸空间不跳过。缺单位明确传 `mm`，冲突即拒绝；毫米公差须为 0.000000001–1000。拒绝零扫角、整周或跨多周角差，以及离 0° / 360° 不超过约 0.0000573° 的不确切圆弧。

## 如何判定

- 将两份图纸的形状用逆时针角区间表示，起角归到一周内，终角可超过 360°。为 DXF **整个区间**加同一整周偏移，使两弧区间中点最接近，不单独调换或归一两个端点。
- 在相同扫角比例位置，角差在起末角差之间变化。取两个角差绝对值的最大值 `max_unwrapped_angle_difference_deg`；用较小半径的弦长上限计算角贡献，超过 180° 时取直径。再加上两圆心距离与半径差，得到 `deviation_bound_mm`。
- 上界等于公差也通过；超差是成功读入后的量测结果。它可能比实际最大距离大，不是最小形状距离。回报也给出两边原点位、扫角和对应的端点偏差。扫描方向是比较约定，不是 JDP 原记录方向、刀路方向或真实加工验收。

## 合成样件

在仓库根目录按[顺序测试清单](jdpaint-test-ledger.md)配置 Python，用独立工件目录生成样件：

```powershell
$work = Join-Path ([System.IO.Path]::GetTempPath()) ("jdp083-" + [Guid]::NewGuid())
New-Item -ItemType Directory -Path $work | Out-Null
@'
from pathlib import Path
import sys
from test_jdp_dxf_arc_compare import fixtures

fixtures(Path(sys.argv[1]))
'@ | & $py -X utf8 - $work
```

1. 对 `$work` 启动工作台和 MCP。调用示例，R10 的 350°→10° 短弧应通过，上界小于 0.00001 mm；换成整周等价层 `R12_EQUIV` 结果相同。
2. 把 DXF 图层改为 `R12_LONG`。端点集合仍相同，但扫角 340°，上界 20 mm，判超差。
3. 改用 `BOUNDARY` / `R12_BOUNDARY` 两层，上界 0.125 mm；公差 0.125 通过，0.124999999 不通过。错图层、跨工作区或省略这个无单位样件的单位，均应报错且不写入。
