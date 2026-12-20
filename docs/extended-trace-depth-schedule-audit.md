# 107 四段线稿：已存离线报告的逐层深度核对

[105 的平面检查](extended-trace-offline-audit.md)能确认每层的直线、真弧与原图一致，但不核对是否按另给的目标深度分层。新命令 `verify_extended_trace_offline_depth_schedule` 在同一份已核验的报告上追加逐层核对。它不从报告、图纸或预览哈希推断输入参数，也不调用预览来决定什么深度算正确。

先提供当前 `document_id`、`expected_revision`、稳定 `entity_id`、工作区相对 `audit_path`、可信 `expected_audit_sha256` 和 `expected_work_origin_mm`，与 105 相同。再独立给出两个毫米正数：`expected_final_depth_mm`（终深）及 `expected_max_stepdown_mm`（每层上限）。两数必须大于 0.00000001 mm、不超过 1,000,000 mm，且得到的序列最多 100 层。这些是软件边界，不是推荐工艺。

令终深为 D、每层上限为 S。从输入的小数写法做精确计算，有 ⌈D/S⌉ 层，第 i 层为 `−min(D,i×S)`，最后一层允许余量。每层转成报告使用的有限数值后逐项精确比较，不设允差；预期相邻值在报告表示精度下过近时，直接拒绝。若不一致，指出第一处预期/报告深度、首个缺层或多层，不返回部分通过。相同序列无从证明原来的设置来源，因此明确保留 `depth_setup_identity="not_verified"`。

## 最小复现（合成 R5 样件）

1. 按 105 复现同一条四段线稿，原点用 `[-8,-16]`。沿用既有离线预览和审核 JSON，两份报告终深都是 2.5 mm，每层上限分别用 1.0、0.9 mm。应分别写出 `[-1,-2,-2.5]`、`[-0.9,-1.8,-2.5]`：同一 XY、同为三层、同一终深，只有中间层不同。
2. 两份文件提供各自可信摘要，均可通过 105。107 分别提供正确的独立参数，都返回 `depth_schedule_matches=true`；互换参数时在第 1 层失败。例如给 0.9 mm 上限却提交 1.0 mm 方案，会报“预期 Z = -0.9 mm；报告 Z = -1.0 mm”。这些数值仅为测试设置。
3. 缺层、多层、旧工程、错摘要或错原点均拒绝。若第 3 层第 4 段的平面终点移动 0.25 mm，即使摘要匹配、报告自身自洽，也先因几何不匹配而拒绝；不会用深度对上掩盖平面问题。
4. 人工可重开同一项目，取当前文档版本后重查同一稳定对象。工程、选区、CAM 和已存报告没有变化。此功能不核对机床、安全面、刀具身份或实切结果，也不验证变深轨迹或发出机床程序。

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_extended_trace_depth_schedule.ExtendedTraceDepthScheduleTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_extended_trace_depth_schedule_through_desktop_stdio
```

第二项使用真实 Windows 桌面与 MCP stdio。原 105 入口及 v1 报告格式保持不变。
