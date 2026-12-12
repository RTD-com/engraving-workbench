# 102 · 一次核对多条独立线稿的整段槽宽

`check_mixed_trace_v_groove_width_batch` 将 1 至 8 条线稿交给同一个 [101 整段验收](mixed-v-groove-width-span.md)逐条核对。结果按输入顺序返回，每条仍保留完整的单查证据。只适用于已有的开放直线—真圆弧—直线形状。

## 输入与判定

- 共同输入：当前 `document_id`、`expected_revision`、工作原点 `work_origin_mm` 和用户给定的 [理想锥体 `cone`](mixed-v-groove-width.md)。不使用选区或图层猜对象。
- `cases` 每项只接受 `entity_id`、该线稿的深度 `anchors`、一个 `span`。对象 ID 一批内不得重复。各线稿可以有不同锚点、区间、目标和容差，都以毫米和源图形方向的真实弧长核对。
- 输出 `cases` 含从 1 开始的 `case_index`、对象 ID 和原样的 101 报告。全批按**线稿**计数，不把各证据点混在一起。明确超差优先，数值边界其次，最后才是全部模型符合。超差是有效报告；无效输入或不支持的对象则整批失败。单条错误包含序号和原错误码，不返回部分结果。
- 多条线稿的报告不会互相影响或改写，也不计算它们之间的扫掠、碰撞或重叠。零深仍标无切入。这里的尺寸是理想截面，不是实际切削或实物验收，不保存、不改工程、不出设备程序。

## 最小复测

同一份 R12 DXF 中有两条 R5 自制线稿：第一条沿 [101 的示例几何](mixed-v-groove-width-span.md)，第二条整体平移 (40, −17) mm 并反向，工件原点仍为 [−8, −16]。两者都用 60°、平端 0.4 mm、有效直径上限 6 mm、目标 `0.4+2/√3` mm、容差 ±0.10 mm。第一条全长深度 1 mm，第二条两端深度 1 mm、半弧深度 1.25 mm。

第一条符合；第二条在 `(58−5/√2, −1−5/√2)` 理论偏宽约 0.289 mm，整体超差。分别跑 101，所得报告须和 102 对应条目完全一致。再验单条、逆序 8 条上限、重复对象、第二条不支持或错误、旧工程、边界不作为通过，以及文件、工程、选区与 CAM 不变。

按[测试清单](jdpaint-test-ledger.md)的 PowerShell 环境：

```powershell
& $py -m unittest -v test_mixed_v_groove_width_batch.MixedVGrooveWidthBatchTests test_mixed_v_groove_width_span.MixedVGrooveWidthSpanTests
& $py -m unittest -v test_bridge.BridgeTests.test_mixed_v_groove_width_batch_through_desktop_stdio
```
