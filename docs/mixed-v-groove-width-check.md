# 100 · 核对现有设计的理论槽宽

`check_mixed_trace_v_groove_width_targets` 用现有深度设计计算各检查位置的理想截面宽度，与目标和容差对照。它不重新求深度，不自动修改图纸或配方。与 [099 从目标反算](mixed-v-groove-target-width.md) 是独立步骤。

## 调用

传当前工程的 `document_id`、`expected_revision`、开放直线—真圆弧—直线的 `entity_id`、`work_origin_mm`、已有深度 `anchors` 与 [098 的理想锥 `cone`](mixed-v-groove-width.md)。深度锚点也可取自 [097 已复算的离线配方](mixed-depth-recipe.md)。另传 `checks`：

- 1 到 32 个检查点，各行仅含 `fraction`、`target_width_mm`、`tolerance_mm`。比例按当前图形方向的真实累计长度，允许只查一个点；多点须递增，不能重复或过密。
- 目标在平端直径至有效直径上限之间。容差须为 0.000000001 至 1,000,000 mm 的有限正数。这是数字输入范围，不是木件尺寸建议。若剖面本身超出模型有效直径，不能靠少取检查点绕过 098。
- 每项给出实际**模型**宽度 `theoretical_width_mm`、目标、签名差值（模型减目标，正值偏宽，负值偏窄）、绝对差、容差及判定。保留真实弧长、工件 XY、源接头和工程版本。零深标 `no_penetration`：即使几何极限尺寸符合，也没有切出槽。
- 若绝对差与容差之差不超过 `8 × max(ULP(模型宽度), ULP(目标宽度), ULP(容差))`，结果是 `numeric_boundary`，不算通过。否则在内是 `within`，在外是 `outside`。整体明确超差优先，其次数字边界，最后全部符合。该边界不是额外放宽的容差，也不是实际测量误差证明。

## 自制 R5 样件

沿用 [099 的 R5、正 90° 样件](mixed-v-groove-target-width.md#自制验收样件)，原点 `[-8,-16]`，深度 0 / 1.25 / 2 mm，60°、0.4 mm 平端、6 mm 有效上限。模型理论宽为 `0.4+2*d/√3`，半弧仍是 `(18−5/√2,16−5/√2)`。

| 位置 | 目标宽（mm） | 容差（mm） | 期望 |
|---|---:|---:|---|
| 首点 | 0.4 | 0.01 | 模型符合，但没有切入 |
| 半弧 | 0.4 + 2.5/√3 − 0.2 | 0.1 | 偏宽 0.2，明确超差 |
| 尾点 | 0.4 + 4/√3 + 0.1 | 0.1 | 偏窄约 0.1，数字边界 |

整体为超差；单查尾点时不能算通过。反向并换算比例结果一致。另查正负边界、负超差、非锚点和接头，拒绝非法字段、过密、旧版本、错对象和自交；文件、工程、选区、CAM 及 098/099 的原结果不变。

按[测试清单](jdpaint-test-ledger.md)的 PowerShell 环境：

```powershell
& $py -m unittest -v test_mixed_v_groove_width_check.MixedVGrooveWidthCheckTests test_mixed_v_groove_width.MixedVGrooveWidthTests test_mixed_v_groove_target_width.MixedVGrooveTargetWidthTests
& $py -m unittest -v test_bridge.BridgeTests.test_mixed_v_groove_width_check_through_desktop_stdio
```

桌面联测从 Windows MCP stdio 执行。这里仅核对理想几何，不判断材料、扫掠干涉或实物公差，不产生设备程序。
