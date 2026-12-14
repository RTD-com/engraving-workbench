# S30 · 中文编辑任务、人工确认与实际读回

本阶段是本地 Commands 和 MCP 工作流，不调用模型，也不解释任意指令。仅支持明确图纸对象的毫米平移或轮廓角色。查找、试算、确认和读回分离；上下文过期不写图。没有新增桌面任务框，不读写文件、不导出 DXF/ENG/NC、不连接机器、不重算已有路径。实际工序影响只依据工程中的依赖状态。

## 1. 用明确的语句查找对象

调用 `resolve_chinese_edit_task(task, document_id, expected_revision)`。`task` 是一行，最多 12 个步骤，用 `；` 分隔，最后可加一个 `。`。以下示例中的 `实际对象ID` 要换成该图纸的稳定 ID：

```text
把对象「实际对象ID」平移 X+0.125毫米，Y-0.375毫米
把图层「内框」的圆弧平移 X0毫米，Y2毫米
把对象「实际对象ID」的轮廓角色设为沿线
把图层「标记」的直线的轮廓角色清除
```

- 对象指定方式二选一：`对象「完整ID」` 或 `图层「确切层名」的类型`。类型可用 `直线`、`圆`、`圆弧`、`多段线`、`贝塞尔曲线`。图层名沿用 [S28](s28-selection-candidates.md) 的精确匹配规则；ID 区分大小写。不会从“附近”“那个”“刚选的”推断对象，也不会替操作者更改当前选区。
- 平移必须写明 `X`、`Y` 和各自的 `毫米`；不移动的一轴也要写 `0`。可写正负、整数或最多 12 位小数，不接收科学计数法或省略单位。输入值及实际控制点须通过 [S29](s29-edit-transaction.md) 的几何与精度限制；不能把非零的位移默默当成零。角色写 `沿线`、`区域`、`外框`、`忽略`，或明确写 `清除`。
- 只读报告给每一步的 `clause_index`（从 0 开始）、真实 `candidates` 和逐步状态。`unique` 是唯一精确命中；`ambiguous` 时列出独立稳定 ID，即使它们的几何重合也不合并。`missing`、`missing_layer`、`hidden`、`locked` 等明确区分。每步最多展示 24 项；较大的匹配报告标为 `too_many`，须缩小范围或改用完整 ID，并非可确认的前缀。

## 2. 有歧义时明确取舍，再试算一次

展示候选报告。用相同原句、同一工程/修订/选区代数和 `resolution_hash` 调用：

`preview_chinese_edit_task(task, resolution_hash, document_id, expected_revision, expected_selection_epoch, choices)`。

`choices` 在没有歧义时为 `[]`；否则每个歧义步骤恰给一项 `{"clause_index":0,"entity_id":"操作者明确选的稳定ID"}`，不能替换唯一命中。任何缺失、不可编辑、太多或逾期的目标都会阻止整批试算。新发布的有效解析报告（即使同一句、或有未能解决的目标）会使同一工作台旧的中文任务试算失效。语法错误不撤回已审阅的试算。其他 S29 调用者的新票据不会被撤回。候选报告 5 分钟内有效。

试算用原 [S29](s29-edit-transaction.md) 实际编辑命令，报告 `resolved_targets` 及 `edit_preview` 中的全部前后几何、毫米外框、角色、实际将过期的已存工序。试算时不修改工程、选区或文件，不暴露可脱离中文任务使用的底层确认票据。

## 3. 获得明确同意后确认并核对结果

操作者逐步审阅后，只有明确同意才调用 `confirm_chinese_edit_task(task_preview_id, task_hash, document_id, expected_revision, expected_selection_epoch, confirmed=true)`，使用同一次试算返回的参数。`true` 是调用者提交的明确确认，不是身份认证。工程版本或原生选区改变（即使后来选回）、底层试算过期/被替换或任何后续步骤失败，旧票据不能提交；试算不能重放。通过才一次改图、可整批撤销。没有净变化不新增历史。

返回值使用**提交后**的 `revision` 和 `selection_epoch`。`readback_status: "current"` 时含 `result_id`、`result_hash`、真实 `entities` 几何/图层/角色及新过期工序的真实依赖状态。可用 `read_chinese_edit_result(result_id, result_hash, document_id, expected_revision, expected_selection_epoch)` 在同一工程、定稿修订和选区下复核这份结果，不能用它重放编辑。撤销、打开别的工程或随后编辑后不能把旧结果当作当前结果。若已执行，但刷新过程中版本又变了，明确返回 `applied` 和 `readback_status: "unavailable"`，不把另一版本的图形或工序当成这次结果。

见[顺序测试台账](jdpaint-test-ledger.md)。Windows 原生传输、桌面专用操作、独立文件写出/回读与实际加工验收不在本次范围。
