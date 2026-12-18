# S21 · R12 原序沿线具名离线声明

只在 Commands／已登记 MCP 提供此步骤。它保存经确认的一份沿线试算的**原件身份与工艺声明**，不保存动作，不是活动 CAM，也不产生刀路文件、放行机床或替代本地验收。

1. [按明确 R12 原序试算](s17-design-toolpath.md#按明确的-r12-原序试算已标沿线的开放原件)。先核对导入实例、原 DXF 的完整 SHA-256、按加工试算顺序的 1–12 个原序号、每件已有的“沿线”角色，以及明确的毫米工件和参数声明。保留本次 S17 的 `model_hash`；普通沿线预览的摘要不能替代它。
2. 审阅后另行调用 `confirm_project_r12_trace_plan(name, source_id, source_sha256, ordinals, spec, setup, intent, model_hash, document_id, expected_revision, confirmed=true)`。确认会按原 S17 规则重新核对全部原件与本次完整模型。每工程仅一份，不覆盖；重新试算后确认完全相同的现有声明不增加历史。确认只改工程内存，可撤销。普通工程保存才写盘。
3. 重开工程后先调用 `inspect_project_r12_trace_plan(document_id, expected_revision)` 查看名称、记录 ID、摘要及状态。它不计算路径；`ready_to_recalculate` 只表示原件核对没有发现失效。明确调用 `read_project_r12_trace_plan(plan_id, name, record_hash, document_id, expected_revision)`，用原图和保存的设置重新计算。可用 `offset` 与 `limit` 分页，续页只接受这次首屏的 `review_hash`，不能传原 S17 摘要或上次打开工程的摘要。
4. 原件移动、变形、删除、更换角色或所在图层隐藏、冻结、锁定时，检查报告对应原件与原因；重算拒绝整批，不找同形件替代。编辑事务和中文任务向导也列出本次编辑会导致的具名方案失效。若不再需要声明，核对确切身份后调用 `remove_project_r12_trace_plan(plan_id, name, record_hash, document_id, expected_revision, confirmed=true)`。过期声明也可移除，不删除原图或文件；需要持久化请另行保存。

有此声明时才用工程格式 **v23**，保留原设计格式和来源索引；无此声明的已建索引工程仍保存为 v22，不改变其它工程的格式。记录只含有序原件的索引证据和明确参数，不含原 DXF 字节、原文件路径、已算动作或模型分页摘要。重开不要求原 DXF 在线；摘要用于工程内一致性检查，不认证磁盘上的外部来源。
