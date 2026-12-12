# 099 · 先定理论槽宽，再反算深度

`inspect_mixed_trace_v_groove_target_width` 是独立的只读 MCP 命令。先在一条 [095 支持的开放直线—真圆弧—直线](mixed-trace-engraving-depth-profile.md) 上指定几个位置的理想截面宽度，再查看对应的设计深度。它不改图纸、选区、工程文件或 CAM，也不输出设备程序。

## 输入与结果

传入当前 `document_id`、`expected_revision`、`entity_id`、`work_origin_mm`，以及 [098 定义的理想锥体 `cone`](mixed-v-groove-width.md)。`width_anchors` 为 2 至 32 行，每行仅有 `fraction`（沿源图形实际累计长度的比例）和 `target_width_mm`。首尾必须为 0 和 1，中间严格递增。允许锚点恰好在真实接头，但不允许在数值上过近却不重合。可用 `sample_fractions` 查看中间位置，不改变设计。不能同时提供深度或设备字段。

- 在明确的有效宽度区间内，以 `(目标宽度 - 平端直径) / (2*tan(完整夹角/2))` 求候选深度；恰等于平端时是零深，只表示几何极限。尖端为零可输入零宽。宽度低于平端或高于有效直径，哪怕只差一个可表示步长，也整体拒绝，不夹值。若对应深度超出 095 的几何范围，也不返回结果。
- 用 095 重新验证图形、锚点与接头，再用 098 正算。每个锚点同时给出 `target_width_mm`、正算的 `theoretical_width_mm`、绝对差值和数值上限（目标的 8 ULP）。算不出可区分的正深或不同目标宽度正算后重合，返回 `V_GROOVE_WIDTH_NOT_RESOLVED`；这个数值边界**不是**木件加工允差。
- `candidate_depth_anchors` 是可另行交给深度审图或配方命令的 `fraction/depth_mm` 数据，本命令不会自动保存。源接头、分段的真实圆弧、抽查位置和正算宽度继续返回；未指定目标的位置没有“目标宽度”。零深报告宽度不是实际切出的槽宽。

## 自制验收样件

直线 `(-5,0) → (5,0)`、R5 正 90° 圆弧至 `(10,-5)`、直线至 `(10,-13)`；工件原点 `[-8,-16]`。总长 `10+5π/2+8`，半弧锚点比例为 `(10+5π/4)/(10+5π/2+8)`。给出 60°、平端 0.4 mm、模型上限 6 mm；首 / 半弧 / 尾目标设为 `0.4`、`0.4+2.5/√3`、`0.4+4/√3` mm，预期分别反算为 0 / 1.25 / 2 mm，并在 `(18−5/√2,16−5/√2)` 核对半弧。整条反向并变换比例，位置及深度一致，圆弧扫角变号。另验证未指定位置的宽度、精确接头、零深、零宽尖端、边缘超限、数值不可分辨、非法字段、旧版本、错对象、自交和只读不变。

按[测试清单](jdpaint-test-ledger.md)的 PowerShell 环境：

```powershell
& $py -m unittest -v test_mixed_v_groove_target_width.MixedVGrooveTargetWidthTests test_mixed_v_groove_width.MixedVGrooveWidthTests
& $py -m unittest -v test_bridge.BridgeTests.test_mixed_v_groove_target_width_through_desktop_stdio
```

Windows 用例走实际桌面进程和 MCP stdio；这些是合成几何测试，不验证材料、实际刀具、扫掠干涉、设备或实物。
