# 105 四段真弧：已存离线报告逐层对照原图

`verify_extended_trace_offline_audit` 用当前工作台项目中的单条四段线稿，复核一份既有的 v1 `on_line` 审核报告。先核对提供的文件摘要，再检查报告自身结构和各层记录，最后按原图顺序逐段比较：直段方向与端点，真弧圆心、半径、有符号扫角，以及单段和单层长度。相同外框、可单独读回、甚至文件摘要正确，都不等于与当前图纸一致。

调用需要当前 `document_id`、`expected_revision`、稳定 `entity_id`、工作区相对 `audit_path`（`*.cam-audit.json`）、独立可信的 `expected_audit_sha256` 和独立给定的 `expected_work_origin_mm`。调用者给出的工件原点必须与文件内记录相同。报告只允许一条无补偿开放中心线、每层恰四段、对象 ID 不变。重开工程产生新的内存文档 ID 不妨碍同一对象复核，必须传入重开后的当前版本。不自动反向、补线或找近似对象。

## 合成 R5 复现

1. 按 [104 合成线稿](extended-mixed-trace-depth.md) 导入毫米 R12 DXF。用 `FORWARD` 层，工件原点 `[-8,-16]`；点为 `(3,16), (13,16), (18,11), (18,3), (26,-4)`，圆心 `(18,16)`、第二段为 R5 +90°。长度应为 `10+5π/2+8+√113` mm。
2. 用既有 `cam_preview`、`cam_export_audit_json` 生成测试审核文件：`on_line`、`compensation=none`、合成刀径 2 mm、深度 2.5 mm、每层上限 1 mm、虚拟安全面 5 mm、合成毛坯框 `[-3,-10,31,23]`。这些数值**只用于合成测试，不是实切参数**。离线报告为 −1、−2、−2.5 mm 三层，每层四个几何切段，共 12 切段、20 审核行。
3. 给新命令该文件的回执摘要和已知工件原点，检查 `sha256_matches`、`report_structure_valid`、`geometry_matches` 均为真，并核对圆弧、坐标和长度最大差值。反向线稿用自己的报告，通过时保留 −90° 原顺序。
4. 负例：在第三层只将末切段终点横移 0.25 mm，同时让退刀记录和该层长度保持自洽。即使该变体的摘要正确、能被既有独立回读接受，绑定原图仍应报“第 3 层第 4 段”。原图同外框换弧或整体平移，也不能沿用旧报告。

固定差限为 0.00001 mm 和 0.00002°，是几何数据比较阈值，不是物料或实机公差。最多 256 KiB；拒绝越界及链接，且计算完再核对文件没有变化。只读取现有报告，不修改图纸、选区、CAM 或输入文件；不证明报告的来源身份，不执行或输出设备程序，不验收实切或 JDPaint。

## 复测

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_extended_trace_audit.ExtendedTraceAuditTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_extended_trace_audit_through_desktop_stdio
```

人工复测可重开同一项目重查正例，再保留同一 ID、只改弧凸度为 0.2，确认外框相同也不通过。检查项目、原 DXF 和既有报告保持不变。
