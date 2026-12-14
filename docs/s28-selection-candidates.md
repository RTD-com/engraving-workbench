# S28 · 桌面选区与 MCP 的共用候选原语（阶段交付）

按明确范围读取当前图纸的稳定对象 ID。不用自然语言猜对象，不把几何相同或重叠的对象合并，不自动选中唯一结果。候选报告给出可供后续高亮的原对象及外框，不直接绘制高亮。桌面原有选区、分组选取和已有查询入口保持原方式；此阶段尚未接新的桌面候选表单或模型服务。

## 明确查询及翻页

`query_selection_candidates(query, document_id, expected_revision, limit=50)` 只读取当前工程和修订。所有已填写条件按交集匹配，顺序始终为工程绘图顺序：

| `query` 字段 | 取值 |
|---|---|
| `scope`（必填） | `"drawing"` 查当前图纸；`"selected"` 只查当前选区，即使为空也不扩大到全图。 |
| `layer_state` | 默认 `"visible"`（显示可见的未锁和已锁对象）；`"selectable"` 仅可见未锁；`"all"` 另含隐藏或冻结对象。 |
| 其它可选条件 | `layer` 为确切图层名（与现有 DXF 图层行为一致，不区分大小写）；`entity_type` 为 `LINE`、`CIRCLE`、`ARC`、`POLYLINE`、`BEZIERPATH`；`role` 为 `on_line`、`region`、`outline`、`ignore` 或 `unassigned`；`group_id` 为确切稳定组 ID（包括子组）；`entity_id` 为确切对象 ID（区分大小写）。没有文字模糊匹配、空间推断或默认角色。 |

报告含 `status: "not_found" | "unique" | "ambiguous"`，这些只表示**查询命中的数量**，不是可选资格。另有 `total`、`selectable_count`、`highlightable_count`；每条候选含原 ID、图纸中的零基索引、图层、原类型/角色/直接父组、选区状态、可见和锁定状态。可见对象提供原图毫米外框；可见但锁定只可高亮，不可通过候选确认。隐藏或冻结对象不提供高亮外框，也不可确认。

`read_selection_candidates(query, candidate_hash, document_id, expected_revision, expected_selection_epoch, offset=0, limit=50)` 必须带原候选摘要和原选区代数 `selection_epoch`。摘要绑定归一化查询、工程/版本、选区代数和完整候选，不接受拿别的筛选结果混页。这包括先换到另一组选区、再换回原选区的情况，虽然图纸没有改，也必须重新查找。每页最多 100 个；全次最多扫描 100,000 个对象、返回 4,096 个候选、核定 120,000 个外框计算点。超限明确拒绝，不返回假装完整的前缀。

## 确认当前选区

使用 `confirm_selection_candidates(query, entity_ids, candidate_hash, document_id, expected_revision, expected_selection_epoch)`。调用者应先展示候选，再由用户明确指定一到 100 个不重复的候选 ID。该入口按传入次序**仅替换选区**，和已有桌面选区使用同一个文档。不会默认选择首项、唯一项或整组，不会为补足数量换到别的图形。任一 ID 缺失、不在候选内或不可选时拒绝整次确认；同值不增加选区代数。返回当前选区 ID、版本、选区代数和是否变化。

查候选、翻页和确认都不修改几何、角色、已存工序、撤销历史或文件，不连接任何模型或设备。实际 MCP 行为和顺序见[开发回归台账](jdpaint-test-ledger.md)；Windows 原生交互留本地。
