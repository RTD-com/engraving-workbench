# 二维木雕样板：三工序离线验收（072）

一幅自制的木雕样板验证三个已实现的工序能在同一工程中分别预览、审核、保存和重开。不改变刀路算法或文件格式，不验证原版 JDPaint、跨工序机床动作或真实加工。

## 样件

R12 DXF 不声明单位，预检和导入均显式传 `source_unit: "mm"`。图纸原点取 (110,−25)，以下工件坐标由图纸坐标减去原点。三种工序用 Ø4 刀具、虚拟 Z=6 mm、每层深度上限 1 mm、工件坐标下的毛坯框 [−5,−5,115,75]。按表中顺序保存，不依照 DXF 绘制顺序。

| 工序 | 图层与图形 | 离线核对值 |
| --- | --- | --- |
| `round_pocket` | `ROUND_RECESS`：图纸 (145,0) 的 Ø20 圆，工件圆心 (35,25) | 最大步距 3 mm，深 −1、−2、−2.5 mm；每层 6 道，三层 71 个动作 |
| `drill_points` | `DRILL`：图纸 (190,15) 的 Ø4 圆，工件孔心 (80,40) | 同样三层；共 6 个竖直动作，无 XY 切削线；理想投影框 [78,38,82,42] |
| `closed_profile` | `OUTLINE`：闭合 110×70 mm 矩形，图纸左下 (110,−25) | 外补偿，深 −1、−2、−3 mm；每层 4 段 R2 圆角与 4 个直段，三层 30 个动作。刀心框 [−2,−2,112,72]，扫掠框 [−4,−4,114,74] |

## 验收顺序

1. 先试未指定单位，应得到 `UNIT_REQUIRED` 且原工程不变；随后用毫米预检并导入。用 `list_entities` 按层取得三个对象 ID，画布无需选中。
2. 使用当前工程版本分别调用 `cam_preview`、`cam_audit` 和 `cam_export_audit_json`，核对同一预览哈希下每道的动作；用 `cam_commit` 逐项保存。保存一个工序会改变当前版本，下一项先重读。把三个审核文件单独复制到空白工作区，用 `cam_verify_audit_json` 比对各自可信文件 SHA-256，核对层、路径和动作数。
3. 另存工程并重新打开，核对三项工序的 ID、顺序、几何、原点和未过期状态。用 `export_dxf` 回读到新文件，应只含原矩形和两个圆，保留图纸坐标与图层，不含加工轨迹。
4. 重开后先取钻孔的实时预览哈希。把孔平移 (+2,−1) mm，工件孔心应变为 (82,39)。只有钻孔工序过期；旧哈希导出被拒且没有部分文件，圆袋与外轮廓的预览、原图和三个历史审核文件都不变。

安装项目后，在 Windows 项目根目录运行：

```powershell
$py = ".\.venv\Scripts\python.exe"
$env:PYTHONPATH = "tests"
$env:QT_QPA_PLATFORM = "offscreen"
& $py -m unittest -v test_mixed_wood_sample_roundtrip.MixedWoodSampleRoundtripTests
& $py -m unittest -v test_bridge.BridgeTests.test_mixed_wood_sample_through_desktop_stdio
```

第一项在测试中调用内部命令的 MCP 入口；第二项启动独立桌面和 MCP 进程运行同一份验收。三个报告分别记录各自的动作，不能拼成机床程序，也不证明实际走刀或成品精度。

## 多工序设置预检（073）

先读 `get_document`，把当前 `document_id` 和 `revision` 分别传给 `cam_check_setup` 的 `document_id`、`expected_revision`。旧版本或重开前的标识返回 `STALE_DOCUMENT`。预检最多完整返回 100 道已保存工序，以保存顺序的第一项为参照；不会自动重排或修改。每项含工序 ID、模式、以毫米计的设置、过期状态、差异与提示码。

- 072 三项共用原点 [110,−25]、毛坯框 [−5,−5,115,75]、虚拟安全高度 Z=6 mm，`ready_for_offline_review` 为 true。加一个同设置、仅换 Ø2 刀和配套步距的圆袋，只提示 `TOOL_DIAMETER_DIFFERS`，不会阻止通过。
- 给新圆袋用原点 [111,−25]、毛坯框 [−6,−5,115,75]、虚拟高度 Z=7 mm，分别报告 `WORK_ORIGIN_MISMATCH`、`STOCK_BOUNDS_MISMATCH`、`VIRTUAL_SAFETY_Z_MISMATCH`。比较已归一并保存的值，不替用户转换坐标或用容差掩盖不同设置。
- 移动孔会标记对应工序过期，汇总含 `STALE_OPERATION`。空工程返回 `NO_SAVED_OPERATIONS`。有任一阻断码时 `ready_for_offline_review` 为 false；第一项过期也不改用别的参照。

按上述 Windows 环境运行 `& $py -m unittest -v test_cam_setup.CamSetupTests test_bridge.BridgeTests.test_cam_setup_preflight_through_desktop_stdio`。有桌面窗口时，另存 072 样板后可从同一工作区的 MCP 重复调用，改孔、撤销并重开，核对过期标志和参照顺序。预检本身不重算刀路，不改选择、文档、撤销历史或文件；通过只代表设置与过期状态可供离线审核，不验证跨工序运动或上机安全。
