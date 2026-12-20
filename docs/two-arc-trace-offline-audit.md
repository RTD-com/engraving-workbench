# 111 双真弧线稿：离线刀路逐层核对

`verify_two_arc_trace_offline_audit` 针对一条开放的真弧—直线—真弧。它使用 [109](two-arc-trace-depth.md) 的支持圆盘分离和两接头背离判定，对已经保存的离线 v1 `on_line` 报告逐层核对。只接受每层一条无补偿中心线、三段且与原图顶点顺序相同。不会把反向、相反半弧或不同的层深报告当成等价证据。

提供当前 `document_id`、`expected_revision`、稳定 `entity_id`、工作区相对 `audit_path`（独立普通文件，结尾为 `.cam-audit.json`，最多 256 KiB）、可信 `expected_audit_sha256` 和独立工件原点 `expected_work_origin_mm`。另外给出独立的毫米正数 `expected_final_depth_mm` 与 `expected_max_stepdown_mm`，不能由报告反推。XY 端点、弧的保守偏差及各段和总长度固定差限 0.00001 mm，带符号扫角差限 0.00002°；不认作加工公差。逐层深度沿用 [107](extended-trace-depth-schedule-audit.md) 的精确报告数值核验，不设差限，最多 100 层。文件和工程版本在返回前再次检查；任一不符均不返回部分通过。报告摘要正确不证明真实来源，不验证安全面、变深轨迹、机床动作或实切。

## 最小人工复现（合成 R5 样件）

1. 在离线工程创建一条开放多段线：`[[-5,0,1],[5,0,0],[15,0,1],[25,0,0]]`。工作原点 `[-8,-16]`；两个 R5 弧在工件坐标中的圆心为 `(8,16)` 和 `(28,16)`，正向都扫 +180°，中间段长 10 mm，整条约 41.41592654 mm。
2. 用现有 `cam_preview` 和 `cam_export_audit_json` 为该对象保存无补偿开放线审核。单纯用于复现的设置：终深 2.5、每层上限 1.0、刀径 2、安全面 5、范围 `[0,6,36,26]`，全部为 mm。确认报告名和摘要后，用与报告独立提供的相同目标原点/层深运行新入口。预期 `depth_schedule_matches=true`、三层 `[-1,-2,-2.5]`、9 个切段、17 审核行。重开工程取新文档 ID/版本，同一对象可复验。
3. 在一个合成工程副本中保留对象 ID、两端点与原点，仅把第三个顶点的凸度改为 -1，另存独立审核。它能通过普通摘要和结构检查，也可以通过副本自身的逐层检查；拿回原工程应在第 1 层第 3 段被拒绝。整条反向同理，必须用相应方向的报告。
4. 用相同原图、同终深 2.5、单层上限 0.9 生成第二份报告；若核对时独立指定上限 1.0，会报第 1 层预期 Z -1.0、报告为 -0.9。错摘要、错原点、过期文档、报告路径替换与缺多层也不能当成功。检查前后已存报告与工程内容不变。

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_two_arc_trace_audit.TwoArcTraceAuditTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_two_arc_trace_audit_through_desktop_stdio
```

第一项含严格 MCP 参数及合成场景自测。第二项用于 Windows 桌面与 MCP stdio 联测。旧四段命令和 v1 格式未扩展；本命令完全只读，不输出设备文件。
