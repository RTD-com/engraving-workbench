# 118 木牌外形改尺寸，两个孔原位不动

`resize_capsule_mounting_outline` 只改 [114 双孔木牌](capsule-mounting-plate.md)当前的**水平长圆外形**，外框左下角不动。两孔的圆心、孔径、图层、样式和 ID 都不改，也不动现有选择。两端仍是真半圆；高度决定端弧直径。

输入当前 `document_id`、`expected_revision`、一个 `outline_entity_id`、两个不同的 `hole_entity_ids`、目标 `width_mm`（大于高）、`height_mm` 和独立的正数 `minimum_wall_mm`。默认 `preview:true`，返回新旧外框、候选轮廓、逐孔外边净距和孔间净距。只有净距通过且显式给 `preview:false` 才改外形，一笔撤销。等尺寸不创建历史，净距不足时，即使给了应用选项也不写。拒绝外轮廓隐藏或锁定、非默认起点和方向、过期版本；不能精确保留实存左下定位的数值组合也不写。孔仅供读数，不要求解锁。

应用后，引用旧外轮廓的保存 CAM 工序按原规则标为过期，不会刷新、覆盖它或生成设备指令。已有诊断报告仍可读，但 [117](capsule-plate-offline-audit.md) 会指出和现图不符的外轮廓。计算是设计净距，不是木材强度、夹具或实机判断。

## 合成复现

1. 绘图左下 `[10,-5]`、60×20 mm 横向长圆，Ø8 圆孔 `(20,5)`、`(60,5)`，要求至少 5 mm。现图左右净壁均为 6 mm。
2. 预览 59×20 mm：右边界从 X=70 缩到 X=69，右孔净壁恰好 5 mm，左孔仍是 6 mm。改为 58.75×20，右孔净壁只有 4.75 mm，应拒绝且不写。应用 59×20，只改一笔外形，两个孔仍原位，闭环仍有两条 R10 半圆。
3. 旧离线报告摘要仍可核验，但按现图比对会报第一层外轮廓第 1 段不符。显式预览并单独保存更新后的报告可通过。撤销恢复原形，已存旧工序又能匹配；从新图另存 DXF 后，在毫米 R12 中独立读回两弧及两圆。
4. 自动复测：`python -m unittest -v test_capsule_resize.CapsuleResizeTests`。Windows 桌面 MCP stdio：`test_bridge.BridgeTests.test_capsule_resize_through_desktop_stdio`。顺序见[台账](jdpaint-test-ledger.md)。
