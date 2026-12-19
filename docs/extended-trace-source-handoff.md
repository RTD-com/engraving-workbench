# 108 四段线稿：原图、当前工程及离线审核贯通复核

`verify_extended_trace_source_handoff` 检查同一条四段真弧线稿是否贯穿以下三处：

1. 选定的 JDP 0x5021 源图和毫米 R12 DXF 通过 [106 的双源对照](jdp-dxf-four-segment-comparison.md)，检查原始段序、真弧、长度和接缝。
2. 当前工程中的稳定对象通过原始几何检查，再以**绝对图纸坐标**分别对照两份来源。当前对象必须沿 DXF 的原方向；只会使用已声明的整链 JDP/DXF 方向对应，不另猜各段方向。对 JDP 与 R12 分别执行固定 0.00001 mm / 0.00002° 的同一差限，不能把两处误差相加后放宽。
3. 已存 v1 `on_line` 报告按 [105](extended-trace-offline-audit.md) 逐层核对当前图元、方向和独立工件原点，并用 [107](extended-trace-depth-schedule-audit.md) 核对调用者指定的预期深度序列。

调用用当前 `document_id`、`expected_revision` 和所选 `entity_id`。提供 `jdp_path`、`dxf_path`、`audit_path` 三个工作区相对路径、各自可信的 `expected_jdp_sha256`、`expected_dxf_sha256`、`expected_audit_sha256`，及 `jdp_layer`、`dxf_layer`、`dxf_source_unit="mm"`。另独立给出 `expected_work_origin_mm`、`expected_final_depth_mm` 和 `expected_max_stepdown_mm`。只核对传入字节的快照，结束前再次检查三份文件和工程版本。原来的 105–107 入口保持不变。

## 最小复现

- 用 `tests/test_extended_trace_handoff.py` 的合成五点 R5 样件：`(-5,0),(5,0),(10,-5),(10,-13),(18,-20)` mm。选正向 R12 中的对应图元和原位 JDP，用合成原点 `[-8,-16]`、终深 2.5 mm、单层上限 1.0 mm 的既有离线报告。正例得到三层 `[-1,-2,-2.5]`、12 个几何切段、20 行。换整链反向的 R12，只有使用对应的反向工程图元和报告才匹配。
- 把两份来源都横移 0.25 mm，保留原工程和报告：两份新来源仍各能通过双源对照，旧工程和报告仍能通过平面及分层核对，但组合会报**源图到工程第 1 段**。这能识别拿错同形图，而不只比对大小或工件坐标。
- 进一步让 DXF 比 JDP 横移 0.000006 mm，工程再移到距 JDP 0.000012 mm：两次邻接差异分别低于单一阈值，直接对照 JDP 仍拒绝。错深度、原点或摘要、旧工程版本和复核期间任一来源改变也不返回部分结果。

只提供离线几何和记录一致性的证据。摘要不证明来源身份，序列也不证明历史工艺设置或实切。本命令不导入、不修改选区、项目、文件或 CAM，不产生机床程序。重开同一项目可用当前版本重验同一稳定对象。

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_extended_trace_handoff.ExtendedTraceHandoffTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_extended_trace_handoff_through_desktop_stdio
```

第二项使用真实 Windows 桌面和 MCP stdio；人工可并排比较原位与同移 0.25 mm 的来源对，确认单独对照成功并不能代替整链核对。
