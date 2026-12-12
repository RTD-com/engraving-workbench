# JDP 与 R12 DXF 基础轮廓对照（082）

原版迁移时，可先用两份图纸核对一条直线或一个圆，避免只看外观、长度或包围框。此命令检查**所选图元的位置和大小**，不改源文件、不替换当前工程，不生成刀路。

## 调用

在同一工作区打开工作台和 MCP，调用 `compare_jdp_dxf_primitive`：

```json
{
  "jdp_path": "source-profile.jdp",
  "dxf_path": "exchange-profile.dxf",
  "jdp_layer": "MARK",
  "dxf_layer": "ETCH",
  "tolerance_mm": 0.25,
  "dxf_source_unit": "mm"
}
```

- 两个路径解析后都必须位于工作区，图层名分别按来源图纸精确填写（区分大小写）。每层恰好一个对照实体。
- JDP 必须可严格读取为 `0x5021` 二维工程，不跳过阻塞图元或加工声明。在选层内，只接受两顶点、开放、无弧的单直线，或现有读取器识别出的完整圆。
- DXF 必须是 R12，模型空间仅含完整的平面 `LINE` / `CIRCLE`。不忽略别层的未知对象，不展开图块；非空图纸空间、非零 Z、非 +Z 法向、厚度、隐藏实体或坏记录拒绝。DXF 标注毫米时可省略 `dxf_source_unit`；无单位要显式传 `mm`，单位冲突拒绝。
- `tolerance_mm` 必填，范围 0.000000001–1000 mm。直线比较两种端点配对，取较小的最大点偏差；允许两端互换而不移动图形。圆用**圆心距离 + 半径绝对差**作为圆周偏差上界。正好在公差上限算通过；没有显示值舍入后再判的步骤。
- `within_tolerance` 和 `outside_tolerance` 都是成功读入并量测的结果；不满足条件则返回错误，没有比较结果。两边一致不等于整份图纸一致，也不验证原版行为、木件或控制器。

## 合成样件与手工复测

从仓库根目录按[顺序测试清单](jdpaint-test-ledger.md)配置 Python。在临时空目录生成两份独立构造的图纸：

```powershell
$work = Join-Path ([System.IO.Path]::GetTempPath()) ("jdp082-" + [Guid]::NewGuid())
New-Item -ItemType Directory -Path $work | Out-Null
@'
from pathlib import Path
import sys
from test_jdp_dxf_compare import make_sources

make_sources(Path(sys.argv[1]))
'@ | & $py -X utf8 - $work
```

1. 对 `$work` 启动工作台和 MCP，照示例核对直线。两端是 (2,3) 和 (12,3) mm，DXF 方向相反。应见 `dxf_reversed: true`、偏差为 0。
2. 将参数中的两层改为 `HOLE` 和 `BORE`。两圆圆心 (20,30) mm、半径 5 mm，应通过。自动化反例把 DXF 圆心横移 0.125 mm、半径增 0.25 mm；两项合计 0.375 mm，大于示例公差。
3. 省略无单位样件的 `dxf_source_unit` 或填错图层。应报错且不改变工作台或源文件。此复测只使用合成资料。
