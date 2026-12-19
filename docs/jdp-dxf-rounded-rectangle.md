# JDP 与 R12 DXF 圆角矩形闭环对照（084）

这项只读检查在 [基础图元](jdp-dxf-primitive-compare.md) 和 [圆弧](jdp-dxf-arc-compare.md) 之上验证整条闭合边界。它能发现两份尺寸完全相同、但整体错位或圆角不同的轮廓。不导入源图、不改当前工程。

在支持 MCP 的工作区调用 `compare_jdp_dxf_rounded_rectangle`，例如：

```json
{
  "jdp_path": "rounded-source.jdp",
  "dxf_path": "rounded-reference.dxf",
  "jdp_layer": "JDP_R5",
  "dxf_layer": "R12_R5",
  "tolerance_mm": 0.00001,
  "dxf_source_unit": "mm"
}
```

- 路径必须位于当前工作区；图层原名严格匹配，每个选中图层恰有一个实体。接受已知 JDP 5.21 `0x5021` 复合记录及 R12 普通二维 `POLYLINE`；两边都必须标记闭合。R12 其他模型空间实体限可完整解码的普通 `LINE`、`CIRCLE`、`ARC`、`POLYLINE`；有图块、未支持记录、非平面实体或非空图纸空间时拒绝。R12 无单位必须显式填 mm。旧 082/083 的支持范围不变。
- 只接受沿坐标轴排列的四条有效直边、四条同半径凸角真圆弧，且交替相切。识别固定允许 0.001 mm、约 0.000573° 的数值差，直边长度、圆角半径和两方向的宽高减去两倍最大半径都须大于 0.004 mm。换起点或倒转整条轮廓可以通过；不允许斜边、切角、拼接、补齐、拟合或默许无闭合标志。
- JDP 使用原记录圆心、半径和起止角及每段原始端点，**不会先用旧导入逻辑吸附接头再比较**。R12 按顶点的圆弧凸度解码。识别容差不替换数据；报告包含每侧真实包围框及来源段的最大端点间隙。
- 分别按底、右、顶、左对应直边，按四个地理角对应圆弧。每条直边取配对端点距离的最大值；每段圆弧按逆时针同扫角比例用 083 的保守上界。八段最大值 `deviation_bound_mm` 不超过用户公差即通过。超差可能是保守上界所致，并非最小形状距离；也不代表路径方向、加工接缝、控制器程序或机床验收。识别容差与比较公差独立。

## 顺序复测

在仓库根目录按[测试清单](jdpaint-test-ledger.md)配置 Python。以下生成独立 JDP/R12 合成样件，不需要客户文件：

```powershell
$work = Join-Path ([System.IO.Path]::GetTempPath()) ("jdp084-" + [Guid]::NewGuid())
New-Item -ItemType Directory -Path $work | Out-Null
@'
from pathlib import Path
import sys
from test_jdp_dxf_rectangle import fixtures

fixtures(Path(sys.argv[1]))
'@ | & $py -X utf8 - $work
```

1. 在该工作区运行上面的调用。应得到宽 100、高 60，四个角半径 5 mm；左下外框坐标 `[-30,-20]`，右上 `[70,40]`。底边端点 `[-25,-20]` 和 `[65,-20]`；右下圆心 `[65,-15]`。上界小于 0.00001 mm。
2. R12 改选 `ROTATED_ORDER` 或 `REVERSED`，或 JDP 改选 `REVERSED`，仍通过。R12 改选 `SHIFTED` 宽高不变，但底边偏差 0.25 mm；改 `R12_R6` 宽高也相同，半径差使结果超差。
3. JDP 改选 `SMALL_GAP`，约 0.00025 mm 的原始端点差不会被吸附掉。R12 改选 `OPEN` 则拒绝。对照前后检查当前工程、两份源图字节不变。
