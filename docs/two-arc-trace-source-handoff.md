# 112 双真弧原图、当前工程及离线审核串验

用内部只读 MCP `verify_two_arc_trace_source_handoff` 一次核对双真弧线稿交接。它先按 [110](jdp-dxf-two-arc-comparison.md) 比较指定图层中的原始 JDP 和 R12 DXF，再把**每份**原图分别与当前对象直接比较，最后按 [111](two-arc-trace-offline-audit.md) 核对已存的 v1 `on_line` 审核及独立分层。两个旧入口仍可单独用。只支持 [109](two-arc-trace-depth.md) 能证明简单拓扑的开放真弧—直段—真弧，不混用补偿、定深与变深。

- 给出当前 `document_id`、`expected_revision` 和稳定 `entity_id`。用 `jdp_path`、`dxf_path`、`audit_path` 指明三个工作区相对文件，逐一给出可信的 `expected_jdp_sha256`、`expected_dxf_sha256`、`expected_audit_sha256`；图层为 `jdp_layer`、`dxf_layer`，R12 单位必须明确确认 `dxf_source_unit: "mm"`。
- 当前对象按原 R12 顺序。仅在整链方向唯一匹配时才对齐 JDP，保留原始接缝。每份源直接比绝对 XY，几何差限 0.00001 mm、扫角差限 0.00002°；不平移对齐，不叠加两次差限。方向不唯一时不猜原段号。
- 另给独立的 `expected_work_origin_mm`、`expected_final_depth_mm`、`expected_max_stepdown_mm`。只对审核转换至工件坐标并精确核每层 Z。成功前重新检查三份文件及当前工程版本；失败不返回部分成功。摘要不证明文件或设置的出处，差限不是加工公差，不证明机床可接收或实物通过。命令本身不写报告、工程或设备文件。

## 最小复现（合成双 R5）

1. 按 [110](jdp-dxf-two-arc-comparison.md) 准备两份独立的双弧来源：`(-5,0),(5,0),(15,0),(25,0)`，弧凸度为 +1，中心分别为 `(0,0)` 与 `(20,0)`。将毫米 R12 导入工程并取该图元 ID，按 [111](two-arc-trace-offline-audit.md) 建离线审核：原点 `[-8,-16]`、终深 2.5 mm、单层上限 1.0 mm。预期三层 `[-1,-2,-2.5]`、9 个切段、17 行，直接原图至工程的两路偏差均在限内。
2. 提供三份摘要和参数，运行串验。正向通过；只将原 JDP 全链反向、另给其摘要/图层，仍可与原 R12、工程和审核通过。只倒 R12 而不更新当前对象与报告时拒绝。
3. 两份来源同时右移 0.25 mm，重新取得两份摘要，保持工程和审核在原位。旧 110 可核两原图相符，旧 111 可核工程与审核相符，完整串验却在第 1 段拒绝。再试 JDP 在原位、R12 右移 0.000006 mm、工程右移 0.000012 mm 并用相符的新审核，JDP 到工程的直接比较仍在第 1 段拒绝，即使相邻差值都没超过单次限制。
4. 翻第二弧、改变单层上限、错任一摘要、错原点、任一文件在读取后变化、使用旧工程版本，都不可通过。人工可以重开原工程、用新文档版本和相同图元 ID 复验，并确认三个证据文件无改动。

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_two_arc_trace_handoff.TwoArcTraceHandoffTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_two_arc_trace_handoff_through_desktop_stdio
```
