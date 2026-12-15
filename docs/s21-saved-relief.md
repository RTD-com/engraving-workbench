# S21 · 保存浮雕粗精配方（阶段交付）

已保存的二维工序和原生高度网格浮雕配方进入同一工序列表，用同一 ID、请求防重、启停、重排、删除、撤销及重做。浮雕项只保存配方，不保存刀路、仿真结果或参考文件。桌面与 Commands/MCP 共享确认、读取和重算检查；同一列表能辨认、排序和启停混合工序。

## 桌面操作

1. 打开「加工 → 浮雕粗精分层预览…」，保留原矩形模式，明确选择网格和粗/精阶段，填写设置，再点「计算离线分层预览」。核对分层动作和工件 XYZ 后点「保存为浮雕工序」。它只把配方加入当前工程，可撤销，不自动写盘；要写入工程文件，请另用「文件 → 保存」或「另存为」。
2. 打开「加工 → 查看保存的工序…」，选择浮雕工序。依赖仍匹配且已启用时，在分层表里看与 MCP 相同的当前动作，按层跳转或翻页；仅查看不会更新工序。停用、原网格缺失或依赖已过期时不显示旧路径，并说明原因。
3. 若过期但原网格还在，先确保工序已启用，再点「重算预览」。桌面沿用原配方；需要换配方设置时仍可用下方的 Commands/MCP 入口。验证本次预览后点「确认更新原工序」，原工序 ID 和队列位置保留，更新也可撤销。确认后可重开检查已存预览。
4. 改参数或网格、工程版本变化、关闭、隐藏、最小化、切换命令或计算失败时，旧预览不能确认。取消不保存，重新启用不补算，重复点击不创建第二道工序。

## 明确确认并读取

1. 按 [S20](s20-relief-process.md) 用当前工程版本、所选原生网格和完整 `spec` 调用 `preview_relief_process`。核对只读预览里的阶段、工件坐标和虚拟安全平面。
2. 用**同一版本、网格、配方及预览摘要**调用 `cam_commit_relief_process(grid_id, spec, document_id, expected_revision, plan_hash, request_id)`。相同请求的原始配方和摘要重试只返回原工序 ID，不重复保存，不恢复启用、不刷新依赖。请求 ID 与二维工序共用，同一请求用不同配方/摘要会拒绝。
3. `cam_list`、`cam_get` 分别标明 `kind: "planar"` 或 `kind: "relief_process"`，对浮雕项只给元数据，不返回未校验的保存路径。已启用且依赖仍匹配时，用 `cam_read_relief_process(operation_id, document_id, expected_revision, offset=0, limit=50, plan_hash=null)` 读取同一计算器的当前预览。后页须用本入口首屏的 `plan_hash`，它绑定工程版本和已存工序 ID；不能用原 S20 预览摘要、其他工序摘要或旧页。每页最多 100 步。
4. 保存的三维浮雕不是二维或恒定 Z 刀路。S14 二维工序摘要/分页收到含浮雕的请求时整组拒绝；要复核二维工序，可明确单独选它们。二维毛坯设置和重算不用于浮雕配方。

## 过期、启停和重算

- 源摘要核对原网格 ID、原始高度值、行列、毫米原点和间距、设计 Z 基准及其数值；配置摘要核对按字典规范化后的工件和配方。网格改名、颜色、无关设计编辑、选区及重开不是加工依赖，不会仅因此报过期。网格缺失、实际几何或配方变化可在列表看到原因，不能领取旧路径。
- 停用不求解；重新启用也不自动重算。可用 `cam_refresh_relief_process_preview(operation_id, document_id, expected_revision, spec=null)` 对同一个网格做显式重算。省略 `spec` 延用旧设置，也可以明确填新的完整 S20 配方。回复含 `proposed_parameters`、首屏和 `refresh_hash`；要继续检查候选预览可用 `preview_relief_process` 的常规翻页，传首屏内部的 S20 摘要。
- 审阅后用同一版本、同一 `spec`（若原来省略则继续省略）以及 `refresh_hash` 调用 `cam_refresh_relief_process_commit`。确认才重新绑定，保留原工序 ID、顺序和原创建请求。无变更时不增加版本；缺失网格不能换成另一个。工程改动后旧预览不能提交。

只有矩形浮雕且无后续类型的工程仍使用原 v10，带原离线配方草稿的仍使用 v11；v1–v9 同样可读。故障保存/读取遵循原工程事务和原子写入，不覆盖其他输出，也不会因为重开重新确认工序。这里的步骤只用于离线复核，不生成 ENG/NC、不启动设备、不作实际材料去除。见[顺序测试台账](jdpaint-test-ledger.md)。

## 明确存入 L 形浮雕配方

1. 在 Commands/MCP 用 [S20 的 L 试算](s20-relief-process.md#只读-l-形工件域粗精试算)核对工件坐标、真实双臂、显式阶段及缺角。决定保留时，用同一版本、网格、`spec`、`corner_cutout_work_mm` 和该次 L 试算的 `plan_hash` 调用 `cam_commit_relief_process_l_boundary(grid_id, spec, corner_cutout_work_mm, document_id, expected_revision, plan_hash, request_id)`。矩形、已存读取和 S19 摘要不接受。相同的创建请求和摘要重试仅返回原 ID；不同类型、输入或摘要不能复用请求。
2. 工序列表的 `kind` 为 `"relief_process_l_boundary"`，缺角跟随同一原工件坐标单独列示。只留原网格及显式的参数、缺角、创建/依赖摘要和工序状态，不保存切线、帧、机器权限或设备输出。沿用工序编号、重排、启停、删除和撤销；仅明确普通保存或另存为才写工程。**只有含已存 L 形工序时**才写 v12，可同时保留原 v11 具名两道配方草稿。
3. 用 `cam_read_relief_process_l_boundary(operation_id, document_id, expected_revision, offset=0, limit=50, plan_hash=null)` 查看当前有效的已存 L 工序。它使用同一 S20 L 计算，返回 `scope: "offline_saved_relief_l_boundary_process_preview"`，其 `plan_hash` 单独绑定已存工序 ID 与当前依赖。续页使用该摘要，不使用 `preview_plan_hash`、其他工序或工程重开前的旧页。停用、缺网格、已过期或失配时不返回任何切线。
4. 仅网格内容改变且原网格仍可用时，可以先用 `cam_refresh_relief_process_l_boundary_preview(operation_id, document_id, expected_revision)` 核对按原声明和缺角重算的结果。另调 `cam_refresh_relief_process_l_boundary_commit(operation_id, document_id, expected_revision, refresh_hash)`，提交同版本的该次确认摘要才重新绑定；保留原 ID、顺序和创建请求。原声明与归档摘要不符时明确拒绝重算，不能假作原配方。要更换设置、网格、缺角或工序类型，请走另一次完整预览和确认。

桌面现有列表能辨认 L 形条目并启停、重排；暂不提供桌面 L 工序保存、读取或重算。专用存档不把 L 工序重新解释为矩形、二维模型、旧浮雕播放或 ENG 来源，也不证明材料已去除或设备可用。
