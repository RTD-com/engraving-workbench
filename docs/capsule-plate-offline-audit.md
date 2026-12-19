# 117 改图后核对长圆双孔离线刀路

`verify_capsule_plate_offline_audit` 只读当前图纸和已保存的审核 JSON。适用于 [114 的横向长圆双孔木牌](capsule-mounting-plate.md)：外形从左下切点开始向右，两端是真半圆；两个孔为互不接触、位于外形内的圆，可以 [移孔](capsule-hole-move.md)。只核对既有 v1 `closed_profile` 报告的默认方向和起点，顺序为调用时指定的两孔内补偿、外形外补偿。不支持纵向、另选起点、翻向或不同加工模式。已存报告是否匹配以现有图元位置为准，不以历史文档 ID 或报告中的预览哈希代替几何。

## 内部调用和独立依据

传当前 `document_id`、`expected_revision`、一个 `outline_entity_id`、两个不同且有顺序的 `hole_entity_ids`、工作区相对 `audit_path`（`*.cam-audit.json`）、独立可信的 `expected_audit_sha256`。另给设计核对依据 `expected_work_origin_mm`、`expected_tool_diameter_mm`、`expected_final_depth_mm`、`expected_max_stepdown_mm`，后两项用正值。不要从准备核对的报告回填这些值。不同工程重开后稳定图元 ID 不变时，使用当前文档 ID 和版本重新核验。

先校对文件摘要和 v1 结构，再独立计算各层应有的刀心：孔心不变、孔半径减刀半径；长圆两直边向外移刀半径、端弧同心且半径加刀半径。逐层核对图元、角色、顺序、刀半径、直线和有方向的半圆、端点和长度（XY/长度差限 0.00001 mm，扫角差限 0.00002°），Z 层与独立层深数值直接相等。失败定位层、孔或段，不给部分通过。不生成路径、不改工程、原报告或保存的 CAM。摘要匹配不能证明文件来源身份；本项不核对机床、材料、夹具、控制器或实切。

## 合成复现

1. 左下角 `[10,-5]`，60×20 mm 木牌、两个 Ø8 孔图纸坐标 `(20,5)` 与 `(60,5)`。存一份图纸。以 `[10,-5]` 为工件原点、Ø4、终深 2.5 mm、单层上限 1 mm 做默认自动补偿预览，显式另存审核 JSON，记录其中的 SHA-256 作为这次合成基线。
2. 核对三层 `[-1,-2,-2.5]` 的 9 条闭合路径、24 个切段。每层先切两个 R2 刀心圆，再是 64×24 mm 外刀心，端弧 R12。外路径首四点依序为 `(10,-2)`、`(50,-2)`、`(50,22)`、`(10,22)`。
3. 左孔右移 0.5 mm。原报告通过一般摘要与结构检查，但在本工具指出第一层第一个孔不匹配。对新位置另存的报告通过；撤销移孔后重开旧图，只原报告匹配。
4. 仅翻第三层的外弧方向、不改端点和长度，定位第三层外轮廓第 2 段。改用 0.9 mm 分层，即便仍为三层、终深相同，按 1 mm 的要求核对也不通过。

回归入口：`python -m unittest -v test_capsule_plate_audit.CapsulePlateAuditTests`，以及 Windows 桌面真实 MCP stdio 的 `test_bridge.BridgeTests.test_capsule_plate_audit_through_desktop_stdio`。详见[递增测试清单](jdpaint-test-ledger.md)。
