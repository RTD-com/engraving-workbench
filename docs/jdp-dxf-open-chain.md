# 088 · 开放描线双源几何对照

用于核对同一条二维木雕描线在两个来源中的几何位置，不需要导入或打开工程。工具名 `compare_jdp_dxf_open_line_arc_chain`。只接受工作区内的相对路径、各自指定的原名图层、一个支持的 JDP `0x5021` 复合对象与一个 R12 文本二维 `POLYLINE`（不超过 4 MiB）。缺少 DXF 单位时必须明示 `"mm"`，不能覆盖冲突的英寸标注。

```json
{
  "jdp_path": "wood-line.jdp",
  "dxf_path": "wood-line.dxf",
  "jdp_layer": "JDP_LINE",
  "dxf_layer": "R12_LINE",
  "tolerance_mm": 0.00001,
  "dxf_source_unit": "mm"
}
```

仅识别“直线、真圆弧、直线”三段，两端必须分离。固定识别门槛为 0.001 mm：段端与整链首末端必须大于该值；两道接头不能超过该值；圆弧表示出来的端点也必须与记录端点相符。该门槛用于识别，不是建议加工公差，也不修改端点。不闭合、不补线、不吸附、不插值。非平面/拟合多段线、整圆或接近整周的歧义、选层多对象和任何不支持的来源记录都拒绝，而不是跳过。

比较按 JDP 原顺序（1、2、3）。只尝试 DXF 整体同向或整体反向，取三段最大保守上界更小的一种（相等时保留原顺序）。`dxf_source_segment` 保留 DXF 段号；带正负的弧扫角显示对照方向。线段按有向端点比较，最大端点误差是全段等比例对应点的上界。圆弧按实际扫角，使用同一个整周角度对齐，并合计圆心差、半径差和扫角贡献的弦长上界；保留原始段端点和两道接头偏差。若 `deviation_bound_mm` 超过公差，报告 `first_excess_segment`。上界超差意味着未能通过这条保守检查，不等于每个点都超差。

## 复测（前置 082–084）

1. 从仓库根目录配置 `PYTHONPATH=src;tests`（Windows PowerShell：`$env:PYTHONPATH = "src;tests"`），使用 Python 3.12 和仓库锁定依赖。运行 `python -m unittest -v test_jdp_dxf_open_chain.JdpDxfOpenChainTests`。样件生成器 `fixtures` 独立用二进制记录与 ezdxf 生成两个来源，不经过工作台导入/导出。
2. 两个文件在 R10、圆心 (−20,−15)、跨零 20° 中弧的三段应通过；对任一来源整体换向也应通过。以同一对端点绕另一侧 340° 时，第 2 段超差，保守上界约 20 mm。只将同尺寸 DXF 移动 0.25 mm 时，第 1 段超差。
3. JDP 第一接头改动约 0.00025 mm 时，先保留并报告原差，再用给定比较公差判断；超过 0.001 mm 就拒绝，不修缝。将任意端标记闭合、只反向一段、插入多余记录或令顶点 Z=10⁻¹² mm，也拒绝。无有效对照时不返回几何结果。
4. Windows 进程联测：`python -m unittest -v test_bridge.BridgeTests.test_jdp_dxf_open_line_arc_chain_comparison_through_desktop_stdio`。桌面进程与 MCP 客户端分开，核对成功/失败回执、两份文件字节和当前文档不变。

这份对照只覆盖独立合成样件，不证明来源真实性、JDPaint 原版行为、刀路生成、设备兼容或实物精度；不会生成刀路或上机文件。
