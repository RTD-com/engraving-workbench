# S21 · 在工程保留一份具名离线配方草稿

不必把两道配方预设另行保存在剪贴板或文件。本阶段允许在**当前原生工作台工程**内明确保留一份具名草稿，包括一道沿线和一道已支持的清料。只存原对象声明、工件/刀具和离线试算输入及原几何指纹，不存任何动作、旧交接/版本、批次摘要、进给或主轴记录、文件路径或写出许可。草稿不出现在已存加工工序中，不启用、不实际切削或导出。原桌面「配方预设」文本用法不变，本阶段由 Commands 和已登记 MCP 操作；工程草稿专用桌面界面另议。

## 先核对，明确存入或替换

1. 在同一当前工程，用 [`prepare_engraving_recipe_pair`](engraving-intent.md#一次准备两道配方的交接-json) 核对明确原对象、两道声明顺序和完整离线设置，取得 `handoff`，再用 `capture_engraving_recipe_pair_preset(handoff, document_id, expected_revision)` 明确提取，保留其中的 `preset.preset_hash`。这两步不试算或更改图纸。
2. `inspect_project_recipe_pair_draft(document_id, expected_revision)` 读取槽。当前为空时调用 `store_project_recipe_pair_draft(name, handoff, preset_hash, document_id, expected_revision)` 明确存入。名称 1–80 字，支持中文与中间空格，不是路径。只接受同一当前版本上确实可提取出该预设摘要的交接。
3. 已有草稿**不会被覆盖**。若确实要替换，用本次重新核对的交接和预设摘要，并同传刚读取的 `expected_draft_id`、`expected_record_hash`。替换保留原记录 ID，变更名称或声明会得到新记录摘要；同值不加历史。去除用 `remove_project_recipe_pair_draft(draft_id, record_hash, document_id, expected_revision)`，只移除准确指定的那份草稿。存、替换及移除只改工程内存，均可用普通撤销/重做。**要写工程文件，另用原「保存」或「另存为」**；这些草稿命令无路径参数，不自动写盘、覆盖或删除文件。

## 以后重开，只能明确重绑并再审阅

- 读取可能为 `empty`、`ready_to_rebind` 或 `stale`。有草稿时返回 `draft: {id, name, preset, record_hash}` 及原对象状态；已删除、几何变化、隐藏、锁定或有效加工角色冲突会报告来源原因。允许保留、保存和重开失效草稿，但不能拿相似对象代替原 ID。颜色、图层改名、不涉及声明的图形和单纯选区变化不是切线的几何证据。
- `rebind_project_recipe_pair_draft(draft_id, record_hash, document_id, expected_revision)` 只对匹配的现行记录重新核对本工程原 ID、原几何及各道角色与参数。它可生成**新的待人工复核交接**，不自动试算；把该 `handoff_json` 交给旧「两道离线配方复核…」核对并另外试算，或用原 Commands/MCP 两道试算入口。换工程、旧修订、错 ID、错摘要或失效来源不给旧交接及部分路径。
- `record_hash` 核对记录本身，`preset_hash` 核对预设声明；均不是签名、机床设置证明或输出授权。重开后记录内容可相同，工程 ID/版本和新交接仍须重新核对，不能复用旧预览页。

## 工程版本

有草稿时原生 `.cad.json` 用 v11，保留以前的图纸、图层、二维和浮雕工序字段。v11 草稿有固定字段、有限数值、精确摘要和 256 KiB 预设上限；任何未声明字段（含轨迹或进给）、资料结构错误或摘要不符都拒绝整个工程，不静默丢弃原草稿。原 v1–v10 继续可读，不因查看或重开主动升级；没有草稿照原规则选择最低适用的存储版本。仅以前置字段清晰、可逆的工程副本测试。Windows 原生、原版与实际设备未验，现有 S14、S15、S22、S23 及 CAD 导出前提不变。
