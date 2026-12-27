# A-111 · Codex 接入与当前选区复核

**状态：云端源码及合成用例代码交接，尚未本地执行测试或验收。** 前置 A-107、A-110。开发基准 main `da84a591a7fb4fed6acae2e49876d91cd0878f11`，草稿父提交 `0266cea292066a36fec62fb8d92b1457f0f6f030`。

依据：S28 候选、S29 编辑事务、S30 中文编辑任务及手册 R020 的对象/单位/结果与版本复核原则。手册汇编有多版本差异；下面的本地 MCP 复核机制是本软件独立设计，不声称原版 5.21 有这种入口。

## 同一工作区，当前选区

1. 在工作台选择对象，打开「视图 → Codex 交接复核…」。空选区明确为零，不自动选择图中对象；多选明确显示实际数量和顺序。查看工作区键、当前工程 ID、修订、选区代数和毫米单位。
2. 外部 Codex 的 **同一目录** MCP 调用 `get_document`，参数为 `{"review_selection":true}`。返回一次只读快照：`workspace_key`、`document_id`、`revision`、`selection_epoch`、`units`、`dirty`、`document_label`、`project_location`、`entity_count`、`count`、`offset`、`limit`、`next_offset`、`entities`。每个对象有 `id`、零起始 `selection_index`、`type`、`layer`、`editable`、`blocked_reasons` 和图纸毫米 `bounds_mm`。表格显示从 1 开始的选区顺序，而非图纸排列顺序。
3. 对照窗口和 MCP 返回的四个上下文字段，核对具体 ID；可在该页鼠标点「高亮」显示紫色虚线对应的真实绘制轮廓及选区编号。锁定图层允许可见原件的只读复核，不是可写确认。重叠同形无法仅凭轮廓区分，仍须核对完整 ID。
4. 每页 1 至 100 项，默认 50 项，桌面每页 12 项。使用 `next_offset` 续页，直到它为 null。续页必须把第一次返回的工作区键、工程 ID、修订及选区代数分别带入 `expected_workspace_key`、`expected_document_id`、`expected_revision`、`expected_selection_epoch`，加上 `offset` 和可选 `limit`，例如：

```json
{"review_selection":true,"expected_workspace_key":"替换为刚读取的工作区键","expected_document_id":"替换为当前工程ID","expected_revision":0,"expected_selection_epoch":0,"offset":12,"limit":12}
```

这里只是参数示意；实际值全部从同一次当前快照取得，不能照填。错工作区、过期工程或改选（即使选回原对象）明确拒绝。无完整上下文的续页拒绝，不返回半套。图层锁定仅为本地编辑条件摘要，不代表所有业务命令都可执行。旧 `get_document()` 和 `get_selection(document_id)` 的返回结构保持原样；未启用复核时不接受扩展上下文。无新增 MCP 工具或写入权限。复核接口不返回完整工程/工作区路径、请求内容或凭据；当前项目绑定到另一目录时请从该工作区打开或另存，不自动换窗。工作区键沿用既有规范化 socket 名，只用于核对，不是认证凭证。

复核不会选中、取消选中、修改历史、保存、生成计划或确认旧事务；不会改变捕捉和视口。高亮与 S28 候选、加工、拾取预览为独立标记，翻页、关闭、最小化、切换命令、工程及选区变化时失效。点击「重新读取」才取得新快照，不静默替换原任务目标。

## 桥接状态

底栏“可连接”只表示本地同用户监听成功。最近一次请求确实处理后，复核窗口及底栏提示才显示处理结果；不记录请求参数或响应内容，不表示响应已被外部客户端收到、不确认 Codex 身份和持续在线。每次请求完成即正常关闭 socket。监听关闭清除该次监听的处理记录。

- `APP_OFFLINE`：先打开相同工作区的工作台。
- `WORKSPACE_MISMATCH`：核对窗口及 MCP 的工作区，不自动重定向。
- `STALE_DOCUMENT` / `STALE_SELECTION`：重新读取，而不是重用旧快照。
- `APP_TIMEOUT`：读回当前工程状态再决定下一步；超时不证明此前写请求未执行，不自动重放。
- 若老桌面不认识新增参数，明确失败，不能用两次旧读取冒充交接快照。

A112 参数核对、A113 预览确认、A114 工序影响、A115 会话/隐私诊断分别属于后续任务。本项不设置模型、连接设备或生成机床文件。

## 本地逐项复核

本地从最新已验收主线独立提取本提交；若旧主线未含前置 A102–A110，按它们的各项验收提交顺序移植，不合入整条长期草稿。用自建非对称、锁层、隐藏层、两份同名不同目录的小图执行：

```text
python -m unittest discover -s tests -p "test_a1_handoff.py" -v
```

预期：空选区及旧字典不变；有序分页及锁层原因、错工作区及参数拒绝、同版本重开和选区 ABA、读取中变化拒绝旧快照；桌面真实目标高亮不改选择/历史，旧行/翻页/关窗/切换失效；实际本地请求反馈与监听区别；两个独立工作区和重连分别验证。检查 A101 注册表参数和 effect=read，既有文件/写入限制。不以合成用例替代 Windows 原生操作与真实外部 Codex 核对。建议再按本地流程执行 `test_a1_catalog.py`、`test_a1_layout.py`、`test_a1_selection.py`、`test_a1_properties.py`、`test_a1_history.py`、`test_bridge.py`、`test_s28_selection_candidates.py`、S29/S30 相邻用例。

本地人工操作还需核实：两个不同实际工作区同开，分别用正确 Codex 配置请求；关一个窗口，原接口返回离线；重启相同目录，旧工程上下文拒绝；核对紫色轮廓与对象 ID，重叠、放大、最小化及已有轮廓预览并存。云端不代报通过，不上传本机项目、日志、路径或真实数据。
