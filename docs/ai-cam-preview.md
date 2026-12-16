# AI 二维加工预览

这是一条独立实现的离线预览链，不是 JDPaint 控制程序，不做碰撞、刀具/夹具、材料去除或实机安全验证。没有 NC/ENG 导出或机床控制。轮廓与矩形口袋的横向检查框核对**刀心包围盒**，圆形口袋核对**整个圆形外框**，圆心钻孔核对**圆形投影**。

## 桌面与 MCP

1. 导入 DXF。缺单位的 R12 文件必须明确选择来源单位。也可以用绘图命令自建样件。
2. 桌面选中同一加工域中的闭合对象，打开「加工 → 二维刀路预览」。可选择开放路径的线上方式、工件原点、刀径、单层上限、总深度、安全平面和检查框。检查框使用以工件原点为基准的毫米坐标；Z=0 表示样件顶面。
3. 「计算预览」不改工程。分层选择器显示刀心实线与空移虚线。工程编辑使当前预览失效，需要重新计算后才能保存工序。保存工序后，再使用常规「保存」持久化。当引用实体删除或几何改变时，已存工序显示过期。
4. 已存工序可用「加工 → 查看保存的工序」重新预览。保存的工序随撤销/重做；普通无工序工程继续使用 v2，有工序用 v3。老程序不能读含 v3 工序的文件；用 DXF 只移交几何，不能移交工序。

MCP 提供 `cam_inspect`、`cam_preview`、`cam_commit`、`cam_list`、`cam_get` 和 `cam_reorder`。先用 `get_document` 取得工程和版本，再传入明确的实体 ID。预览返回 `plan_hash`。保存使用同一参数、工程和版本，以及唯一的 `request_id`。重试同一个有效请求只保存一次。修改或重开工程后先重新读取状态。

### 从外部图纸开始，不依赖鼠标选区

1. 用 `get_document` 读当前工程和版本，然后 `import_dxf`。R12 无单位时明确传 `source_unit: "mm"`；要保留图层状态传 `preserve_layer_state: true`。
2. 用导入**后的** `document_id` 与 `expected_revision` 调 `list_entities`，可传 `layer` 筛选（不区分大小写）。结果给出图纸顺序的 `id`、`type`、`layer`，独立于当前画布选区；读取隐藏和锁定层也不会解除限制。默认 50 条、最多 100 条。从 `offset: 0` 开始，并保持相同版本与筛选，用 `next_offset` 接续；为 `null` 即读完。版本或工程已变会返回 `STALE_DOCUMENT`，重新读工程并从第一页开始。用 `get_entity` 看单项参数，用 `measure_bounds` 核对毫米尺寸。
3. 改图后用最新修订执行 `cam_inspect`、`cam_preview`。确认结果再用预览的哈希调用 `cam_commit`；引用几何改动后，旧工序不会自动更新。用新文件名 `save_project_as`，再 `open_project`，用新的文档 ID 查询保存的工序。普通 `export_dxf` 可按层导出原几何，不含离线工序。另存和导出不会覆盖同名文件。

工件坐标转换使路径退化时，预览返回 `DEGENERATE_GEOMETRY`。其他错误也返回稳定代码，例如 `OPEN_CONTOUR`、`DUPLICATE_EDGE`、`SELF_INTERSECTION`、`AMBIGUOUS_NESTING`、`OFFSET_COLLAPSE`、`OUT_OF_BOUNDS` 和 `STALE_DOCUMENT`。未经补偿的整周圆弧沿用图纸的起点进行进退刀预览。

## 无界面入口

```powershell
& .\.venv\Scripts\python.exe -m engraving.cam_cli --workspace . --drawing plate.dxf --source-unit mm --settings preview.json --all-entities
```

或改用一个或多个 `--entity` 指定项目中已知的对象 ID。只从工作区读取，输出 JSON 到标准输出，失败在标准错误输出诊断且不写图纸。四孔板的**离线测试**参数示例：

```json
{
  "mode": "closed_profile",
  "tool_diameter_mm": 4,
  "depth_mm": 2.5,
  "max_stepdown_mm": 1,
  "safety_z_mm": 5,
  "stock_bounds_mm": [-5, -5, 105, 65],
  "work_origin_mm": [0, 0]
}
```

100×60 mm 矩形、四个直径 10 mm 的孔：补偿后外边刀心包围盒为 104×64 mm，孔刀心直径为 6 mm，深度为 −1、−2、−2.5 mm，每层孔优先。外/孔基于几何包含关系而不是输入顺序；碰触或相交不自动修复。此版不同路径按安全平面分隔，并不生成控制机器的轨迹文件。

## 矩形口袋预览（可选圆岛）

选中闭合的轴对齐四顶点矩形，最多加选 8 个圆岛，再选择「口袋：矩形外框（可选圆岛）」。输入小于或等于刀径的横向步距。无岛时每行是一条完整扫描线，逐行换向。遇到圆岛的行会分成独立段，跨岛只在预览安全平面空移。圆岛触边或刀具补偿后外框余量不足时会报错。补偿后的圆岛相切或重叠时返回 `POCKET_ISLAND_CLEARANCE`。切换模式后请重新预览。

MCP 的 `cam_inspect` 可用 `"mode": "pocket_raster"` 对矩形外框和最多 8 个圆岛做只读预检。`contours` 以外框开头，其余圆岛按 ID 升序排列。只选圆岛时返回 `POCKET_SELECTION`。

MCP 和 CLI 的预览使用 `"mode": "pocket_raster"`，并提供 `"stepover_mm"`。预览核对理想平面模型中切削段的几何余量。无岛预览标注 `analytic_2d_rectangular_clearance`。单圆岛预览标注 `analytic_2d_circle_island_clearance`，扫描段包含 `island_entity_id`。多圆岛预览标注 `analytic_2d_multiple_circle_island_clearance`，扫描段包含按 ID 排序的 `island_entity_ids`。

预览在图纸坐标和工件坐标中检查圆岛间距，并核对实际生成的刀心段及桌面画布的叠图。刀心段因坐标舍入而失去外框或圆岛余量，或扫描行超出最大步距时，返回 `DEGENERATE_GEOMETRY`。可以调整工件原点，再重新计算。

## 无岛圆形口袋预览

只选一个圆，打开「加工 → 二维刀路预览」，选择「圆形口袋：无岛」。MCP 的 `cam_inspect` 使用 `mode="round_pocket"`，返回一个 `pocket_boundary`。MCP 和 CLI 预览参数使用 `"mode": "round_pocket"`，并指定大于零且不超过刀径的 `stepover_mm`。矩形口袋仍使用 `pocket_raster`。

例如，圆心为 (30, 20) mm，工件原点为 (10, 5) mm，圆直径 20 mm，刀径 4 mm，最大步距 3 mm。每层有 6 条交替换向的水平弦线，端点到工件圆心 (20, 15) mm 的距离均小于 8 mm。紫色虚线表示预览安全平面上的空移。

多选、选中非圆对象、刀具补偿后余量不足、外框超出毛坯或扫描超过 250 行时会拒绝预览。工件坐标或图纸坐标的舍入导致圆心失真、扫描行重合、超步距或刀具余量不足时返回 `DEGENERATE_GEOMETRY`。预览仅核对二维几何，不能证明材料已完全清除。

## 等直径圆心钻孔（仅离线）

选取一个或多个圆，选择「钻孔：等直径圆心」。MCP 和 CLI 使用 `"mode": "drill_points"`。目标圆的直径须与工序刀径相等。`cam_inspect` 按 X、Y 顺序返回图纸坐标中的圆心和直径。

预览按深度层列出工件坐标中的 `drill_xy_mm`、投影 `footprint` 以及竖直下钻和退刀。桌面绿圈表示钻孔投影，紫色虚线表示预览安全平面上的空移。非圆对象、重复圆心、直径不匹配或投影越出毛坯检查框时，预览返回错误。工件坐标舍入造成圆心重合、移位或投影尺寸失真时，返回 `DEGENERATE_GEOMETRY`。

## 已保存工序排序

至少保存两道工序后，打开「加工 → 调整工序顺序」。选中一行，点「上移」或「下移」。每行的原序号对应打开窗口时的位置，悬停可查看完整工序 ID。点「取消」或按 Esc 放弃调整。点「确定」后，列表从上到下就是新顺序。再保存工程，重开时会保留这个顺序。

如果调整期间工程或版本发生变化，点「确定」时窗口会提示重开并禁用确认。关闭窗口后重新打开，按最新列表调整。

通过 MCP 调整时，先用 `get_document` 取得 `document_id`，再调用 `cam_list(document_id)`。按新顺序排列所有 `operation_id`，将完整列表作为 `operation_ids`，将列表返回的 `revision` 作为 `expected_revision`，调用 `cam_reorder(operation_ids, document_id, expected_revision)`。

每个 ID 必须恰好出现一次。重复、遗漏或未知 ID 返回 `INVALID_OPERATION_ORDER`，工程或版本不符返回 `STALE_DOCUMENT`，均不写入。顺序相同返回 `changed: false`，不增加版本或撤销记录。实际调整只增加一次版本，可撤销和重做，单道工序的刀路与过期状态保持不变。

## 当前范围与后续

- 轮廓复用工作台原有解析几何。闭环输入必须已连接成实体，散段先走原有轮廓编辑。单线支持沿线，不支持左右补偿。闭环可选自动内外、全部向内、全部向外或不补偿；有补偿时采用固定刀径和圆角连接，不承诺和 JDPaint 默认值完全一致。
- 单工序至多 1000 个输入段和 100 层，并限制输出量。没有通用区域清底、工艺模板、真实机床模型或后处理。后续再拓展其他岛形与残料证明。
- 不修改发布流程，不包含原软件安装文件、帮助副本、凭证或用户图纸。原版行为比对需要可信、授权的目标构建和独立样件。

## 同心圆环口袋

选取外圆与一个同心圆岛，在加工面板选择「圆环口袋：同心圆」；MCP 和 CLI 使用 `annular_pocket`。模型收缩外圆、扩大内岛；扫到岛的扫描行拆成两段，跨岛只显示空移。偏心、内外半径相同、刀具补偿后余量不足或外框超过毛坯时拒绝。不改变 `round_pocket` 和 `pocket_raster`。上述验证只检查二维切削段是否留在外框内并避开岛，不证明实际材料清理或设备安全。

## 圆形外框加单个偏心圆岛

选中一个大圆和严格嵌在其中的偏心小圆，选择「圆形口袋：偏心圆岛」。MCP 和 CLI 使用 `mode: "eccentric_pocket"`。预检按外框、岛排序；预览分别以内外圆各自圆心求交，穿岛扫描行断开。相切、相交、补偿后间隙不足及原始外框超出毛坯均拒绝，同心仍走 `annular_pocket`。这仅校核二维预览余量，不承诺完整清料或设备安全。

## 凸直边多边形无岛口袋

选一条严格凸、无弧段的闭合多段线，例如三角形或旋转矩形，在加工面板选择「凸多边形口袋：无岛」。MCP 和 CLI 使用 `convex_pocket`。预览使用每条边向内移出的半平面裁剪逐行区间，保留刀具半径余量；任一外框顶点超出毛坯、轮廓凹陷、含弧段、自交、退化或补偿塌缩都会拒绝。不同于任意多边形或带岛口袋，这里只检查每条直线的二维几何余量。

## 删除保存的工序

在「加工 → 删除保存的工序」选一项，明确确认后才删除，默认按钮为「取消」。MCP 的 `cam_delete(operation_id, document_id, expected_revision)` 需要完整工序 ID 和当前版本。只移除一条离线工序，不删除图形、文件或其他工序；和普通工程编辑一样支持撤销、重做和保存重开。

## 原位重算过期工序

从「加工 → 查看保存的工序」选一条过期工序，点「重算预览」查看新的分层叠图。只有点「确认更新原工序」才写工程；没确认就关面板不会更新。仍引用原对象，沿用原参数；对象缺失或新几何不合规时拒绝。更新后原工序的 ID 和顺序不变；可撤销、重做，使用常规「保存」持久化。

AI 先用 `cam_list` 取得工序 ID 与版本，再用 `cam_refresh_preview(operation_id, document_id, expected_revision)`。核对返回的 `preview` 后，把 `refresh_hash` 和同一工程 ID、版本、工序 ID 传给 `cam_refresh_commit`。工程变动后重新预览；相同几何的确认返回 `changed: false`，不增加撤销记录。原创建请求仍按原契约重试，不会重复添加工序。
