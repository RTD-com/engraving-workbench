# 真圆角双孔板加一条直刻线

通过内部命令 `preview_rounded_board_engrave_then_profile` 查看同一木板的两份独立离线预览：先看浅刻线，再看两孔及外形。适用几何是 [139 的轴对齐真圆角板](rounded-board-preview.md)、两个完整圆和一条非零直线；四个对象须在可见图层。

## MCP 请求示例

用毫米导入图纸后，用 `get_document`、`list_entities` 取得当前版本和四个完整的图元 ID。下面的 ID 是占位符，按自己的孔顺序填写，不依赖画布选区。

```json
{
  "document_id": "current-document-id",
  "expected_revision": 1,
  "outline_entity_id": "board-outline-id",
  "hole_entity_ids": ["first-hole-id", "second-hole-id"],
  "engraving_entity_id": "mark-line-id",
  "work_origin_mm": [10, 5],
  "stock_bounds_mm": [-11, -6, 91, 56],
  "safety_z_mm": 6,
  "minimum_wall_mm": 3,
  "minimum_mark_clearance_mm": 3,
  "engraving": {"tool_diameter_mm": 2, "depth_mm": 0.5, "max_stepdown_mm": 0.5},
  "profile": {"tool_diameter_mm": 2, "depth_mm": 2.5, "max_stepdown_mm": 1}
}
```

`mark_clearance` 分别列出图纸和工件坐标中的净距下界：刻线到外壁、各端点最近的真实圆角或直边，以及到两个孔的全段最小距离。到孔的净距减去孔半径和刻刀半径；到外壁则减去刻刀半径。图纸和工件坐标都须通过；无法无损表示端点、接点或圆心时拒绝。下界用于报告，边界判定不使用显示舍入。

这项预览不会改图、写文件或保存工序，也不会把两个阶段连成一段。没有新增桌面入口，不生成控制器程序；原版对照和实切仍未验证。

## 独立毫米 R12 验收

- 外框 100×60、四个 R10，两个 Ø4 孔心为 (7,6)、(50,36)，刻线为 (30,30) 到 (70,30)。第 2 孔在刻线中段最近，刀口净距为 6−2−1 = 3 mm。孔移到 y=35.75，仅剩 2.75 mm，整单拒绝；移到 36.25 则通过。孔在 (77,30) 时，应测有限终点而不是无限延长线，净距为 4 mm。
- 起点 (4,56) 即便外接框看似留足 3 mm，离左上真实圆角的净距仍只有 9−√72 mm，须拒绝；(6,54) 为 9−√32 mm，可通过。
- 近、远原点都复核。浅刻独立走 −0.5，第二阶段在 −1、−2、−2.5 mm 各走 R1 两孔再走四个 R11 圆角；空移只在本阶段的虚拟安全面。第二阶段无法补偿时，不能只给浅刻结果。
