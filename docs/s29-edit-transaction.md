# S29 · 审阅并确认整批编辑（Commands/MCP 阶段）

可按顺序预览一组明确的图纸编辑，核对原值、影响和将过期的工序，再明确确认。整个计划先在独立工程快照执行；既有规则或后续任何一步不通过，就不提交。本阶段没有新桌面表单，不解释自然语言，不涉及保存文件、生成路径、连接设备或应用设置。

## 1. 提交明确的试算参数

用 `get_document` 取得当前 `document_id`、`revision`，通过图纸列表或 [S28](s28-selection-candidates.md) 核对**稳定对象 ID**。调用 `preview_edit_transaction(steps, document_id, expected_revision)`。每步只允许以下两种格式：

```json
[
  {"operation":"move_entities","entity_ids":["请换成实际对象ID"],"delta_mm":[0.125,-0.3]},
  {"operation":"set_contour_roles","assignments":[{"entity_id":"请换成实际对象ID","role":"on_line"}]}
]
```

- 平移是图纸坐标中的有方向 XY 毫米量。不给默认移动量、不拿当前选区补缺对象、不尝试处理锁定、已隐藏/冻结或不存在的 ID。角色只接受 `on_line`、`region`、`outline`、`ignore` 或明确的 `null`（清除），不根据几何猜角色。
- 每步 1–32 个不重复的对象，整批最多 12 步并累计最多 128 次对象引用。允许跨步再次编辑同一对象，后一步以先前步骤的结果为起点。还限制图纸对象、几何验证工作量、报告控制点、工序依赖引用和报告体积；超限不返回半份计划。此入口核对指定对象的图纸坐标和外框在 ±10¹² mm 范围内。
- 每个规范控制点和轴量的**实际二进制位移**都要与声明同向、非零（声明为零则该轴不变），误差不得超过较小的 `1e-9 mm` 与该轴声明位移的百万分之一。允许普通十进制尾差，不允许远坐标把位移吞掉或变成明显不同的量。原生图形类型、有向圆弧参数和多段线凸度不改；原来非零的控制点轴差或真弧见证轴差不得坍缩、反转。试算显示实际前后毫米值，不把圆弧换成线段。

预览含 `steps`（有序的标准化 `parameters`、逐对象 `effects`，包括前后几何参数/外框/角色）、`targeted_entity_ids`（首次出现顺序）及 `affected_entity_ids`（全批最终仍有实际变化的 ID）。`newly_stale_operations` 按已存工序顺序，只列原依赖已知且当前、最终确实变过期的工序及原因。是否停用独立报告；旧来已过期或历史依赖未知者，不冒充本次从已核实状态变过期。引用无关设计的工序、原配方和网格不改，不偷偷重算。

## 2. 审阅后才确认

先把试算内容展示给操作者。只有收到明确同意，才单独调用：

`confirm_edit_transaction(preview_id, plan_hash, document_id, expected_revision, expected_selection_epoch, confirmed=true)`

其中 `preview_id`、`plan_hash`、`document_id`、`revision`（作为 `expected_revision`）及 `selection_epoch`（作为 `expected_selection_epoch`）来自**同一次**预览。`confirmed` 是调用者明确传入的布尔值，不是操作者身份认证，也不能由程序假定。未同意就不调用确认；`false` 不会更改图纸。

每个工作台实例只保留最近一次有效上下文的预览请求，5 分钟过期。试算新计划或改变工程、修订或原生选区（包括先换开再换回来）都使旧票据不可用。匹配并接受的票据在重核前即消费；包括无变化或随后失败，不能重放。改参需重新预览，不能把一份摘要换给其他票据。

确认时用相同版本重新隔离核对全部步骤和摘要，通过后一次修改当前工程；原生选区、文件及已存工序记录保持不变。整批一次撤销或重做。零移动、同角色或精确抵消后若最终图纸不变，不增加历史、不丢失已有重做。此命令不会自动写盘，只有既有手工保存才保存工程。见[顺序测试台账](jdpaint-test-ledger.md)，Windows 原生交互和原版流程留本地。
