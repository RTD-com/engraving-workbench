# 098 · 理想 V 槽理论宽度核对

`inspect_mixed_trace_v_groove_width` 沿 [095 数值剖面](mixed-trace-engraving-depth-profile.md) 核对**理想直锥与平坦表面的局部截面宽度**。它不计算扫掠实体、曲线内侧重叠、装夹、干涉、材料反应、跳动或刀具实际尺寸，不输出 CAM 工序或机床程序，也不验证木件成品。

## 参数和边界

沿用 095 的当前工程 ID、版本、对象 ID、工件原点、锚点与可选抽查。额外参数 `cone` 必须明确给：

- `tip_flat_diameter_mm`：平端直径，可以为 0。
- `included_angle_deg`：整个夹角（不是半角），10° 至 120°。
- `max_effective_diameter_mm`：模型有效直径上限，至少 0.000001 mm、须大于平端直径；两种直径均不超过 1,000,000 mm。不从刀号猜值。

深度为表面以下 `d ≥ 0`，理论宽度是 `平端直径 + 2*d*tan(夹角/2)`。结果含全链最小/最大、各原始接头、深度锚点、分段端点及抽查点；圆弧仍是真圆弧。零深处返回平端直径**仅作为几何极限**，`positive_depth=false`，不表示会切出同宽槽。深度沿弧长分段线性，因此只需判断最深锚点，就能覆盖整条线；超出模型范围整次拒绝，不限幅或返回半份结果。

最大宽度与有效直径上限相差不超过上限数值的 8 个浮点间隔（ULP）时标记 `at_numeric_boundary`，仍返回未截断理论宽度。这只处理计算舍入，不是加工公差。超过该上边界返回 `V_GROOVE_EFFECTIVE_DIAMETER_EXCEEDED`。

## 合成验收

- R5 开放直弧样件，原点 `[-8,-16]`；深度 0、1.25、2 mm，1.25 位于半弧点。在 60°、平端 0.4 mm、模型上限 6 mm 条件下，宽度分别是 `0.4`、`0.4+2.5/√3` 与 `0.4+4/√3` mm。半弧点工件位置仍为 `(18−5/√2,16−5/√2)`，接头和扫角不变。
- 反向并对应改变深度比例，应在同一 XY 得到同一宽度；全零深度标为无正深，尖端为 0 的模型在零深宽 0。上限恰到最大宽反映边界，低 0.0000000001 mm 即拒绝。抽查没取到最深锚点也不能逃过超限判断。
- 错尺寸、错角、旧版工程、自交和额外参数拒绝。复查 095 结果、原文件、工程、选区和工序未修改。

从仓库根、沿用[测试清单](jdpaint-test-ledger.md)的 PowerShell 环境：

```powershell
& $py -m unittest -v test_mixed_v_groove_width.MixedVGrooveWidthTests test_mixed_trace_depth_profile.MixedTraceDepthProfileTests
& $py -m unittest -v test_bridge.BridgeTests.test_mixed_v_groove_width_through_desktop_stdio
```

独立桌面联测通过 Windows MCP stdio；上述证据仅为合成几何验证。
