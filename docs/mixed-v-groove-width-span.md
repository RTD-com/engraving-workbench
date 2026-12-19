# 101 · 整段核对理论槽宽

`check_mixed_trace_v_groove_width_span` 核对一段连续的直弧线稿，而不是只查你挑的几个点。比如两个端点都符合宽度，中间的宽峰仍能被找出来。只读，不改图纸、配方、CAM 或文件；不验收实物，也不输出设备程序。

## 输入与证据

传当前工程 ID、版本、对象 ID、工件原点以及 [095 的已有深度锚点](mixed-trace-engraving-depth-profile.md)和 [098 的理想锥体参数](mixed-v-groove-width.md)。`span` 只有以下四个字段：

- `start_fraction`、`end_fraction`：沿源图形方向的累计长度比例，满足 0 ≤ 起点 < 终点 ≤ 1，遵守 095 的最小间距。整条线用 0 和 1。
- `target_width_mm`、`tolerance_mm`：整段共享一个目标和容差，范围同 [100](mixed-v-groove-width-check.md)。原剖面超出模型有效直径时，不用裁剪来放过它。

连续性的依据：深度在相邻锚点之间随弧长线性变化，理想宽度是深度乘固定斜率再加平端直径。于是每小段宽度与偏差的极值可由端点覆盖，无需猜一个采样间距。输出区间两端和区间内部的所有深度锚点；重合的端点与锚点只记一次。没有深度锚点的几何接头不改变宽度变化规律。两端 XY 仍按真实线段或圆弧计算。

报告给出最窄、最宽和最大绝对偏差的位置、宽度和正负偏差；相同值固定选沿源图形方向最先的一处。沿用 100 三种判定：明确超差优先，其次数字边界（不当作通过），最后整段符合。零深仍为无切入。这里的连续性只指理想截面模型，不判断刀具扫掠、木材或实际尺寸。

## 自制 R5 样件

沿用 [099 的 R5 样件](mixed-v-groove-target-width.md#自制验收样件)，工件原点 `[-8,-16]`。60°、平端 0.4 mm、有效直径上限 6 mm。三个深度锚点（起点、半弧、尾点）是 1、1.25、1 mm；目标 `0.4+2/√3` mm，容差 0.10 mm。

- 两端符合，但 `(18−5/√2,16−5/√2)` 的半弧理论偏宽 `0.5/√3 ≈ 0.289 mm`，整段超差。把半弧深度换成 0.75 mm，能识别同样幅度的偏窄。
- 裁剪到弧长 1%–10% 不含宽峰，应符合；从半弧开始时该处只记一次；零深平坦段最早位置是三个极值见证点。反向换算比例仍指向同一工件坐标。数字边界不通过，反序、等端、太短、超限、旧版本或错图形拒绝。

按[测试清单](jdpaint-test-ledger.md)的 PowerShell 环境：

```powershell
& $py -m unittest -v test_mixed_v_groove_width_span.MixedVGrooveWidthSpanTests test_mixed_v_groove_width_check.MixedVGrooveWidthCheckTests
& $py -m unittest -v test_bridge.BridgeTests.test_mixed_v_groove_width_span_through_desktop_stdio
```
