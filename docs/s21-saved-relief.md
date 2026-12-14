# S21 · 保存浮雕粗精配方（阶段交付）

已保存的二维工序和原生高度网格浮雕配方进入同一工序列表，用同一 ID、请求防重、启停、重排、删除、撤销及重做。浮雕项只保存配方，不保存刀路、仿真结果或参考文件。当前新建、读取与确认重算通过 Commands/MCP；现有桌面工序列表能辨认、排序和启停混合工序，桌面保存与重算入口尚未接入。

## 明确确认并读取

1. 按 [S20](s20-relief-process.md) 用当前工程版本、所选原生网格和完整 `spec` 调用 `preview_relief_process`。核对只读预览里的阶段、工件坐标和虚拟安全平面。
2. 用**同一版本、网格、配方及预览摘要**调用 `cam_commit_relief_process(grid_id, spec, document_id, expected_revision, plan_hash, request_id)`。相同请求的原始配方和摘要重试只返回原工序 ID，不重复保存，不恢复启用、不刷新依赖。请求 ID 与二维工序共用，同一请求用不同配方/摘要会拒绝。
3. `cam_list`、`cam_get` 分别标明 `kind: "planar"` 或 `kind: "relief_process"`，对浮雕项只给元数据，不返回未校验的保存路径。已启用且依赖仍匹配时，用 `cam_read_relief_process(operation_id, document_id, expected_revision, offset=0, limit=50, plan_hash=null)` 读取同一计算器的当前预览。后页须用本入口首屏的 `plan_hash`，它绑定工程版本和已存工序 ID；不能用原 S20 预览摘要、其他工序摘要或旧页。每页最多 100 步。
4. 保存的三维浮雕不是二维或恒定 Z 刀路。S14 二维工序摘要/分页收到含浮雕的请求时整组拒绝；要复核二维工序，可明确单独选它们。二维毛坯设置和重算不用于浮雕配方。

## 过期、启停和重算

- 源摘要核对原网格 ID、原始高度值、行列、毫米原点和间距、设计 Z 基准及其数值；配置摘要核对按字典规范化后的工件和配方。网格改名、颜色、无关设计编辑、选区及重开不是加工依赖，不会仅因此报过期。网格缺失、实际几何或配方变化可在列表看到原因，不能领取旧路径。
- 停用不求解；重新启用也不自动重算。可用 `cam_refresh_relief_process_preview(operation_id, document_id, expected_revision, spec=null)` 对同一个网格做显式重算。省略 `spec` 延用旧设置，也可以明确填新的完整 S20 配方。回复含 `proposed_parameters`、首屏和 `refresh_hash`；要继续检查候选预览可用 `preview_relief_process` 的常规翻页，传首屏内部的 S20 摘要。
- 审阅后用同一版本、同一 `spec`（若原来省略则继续省略）以及 `refresh_hash` 调用 `cam_refresh_relief_process_commit`。确认才重新绑定，保留原工序 ID、顺序和原创建请求。无变更时不增加版本；缺失网格不能换成另一个。工程改动后旧预览不能提交。

工程含浮雕工序才保存为 v10，并严格区分两类工序字段；v1–v9 的旧二维工序仍可读。故障保存/读取遵循原工程事务和原子写入，不覆盖其他输出，也不会因为重开重新确认工序。这里的步骤只用于离线复核，不生成 ENG/NC、不启动设备、不作实际材料去除。见[顺序测试台账](jdpaint-test-ledger.md)。
