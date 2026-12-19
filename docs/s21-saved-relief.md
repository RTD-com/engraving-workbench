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

### 桌面确认和复核 L 形工序

1. 从「加工 → 浮雕粗精分层预览…」明确选 L 形域，填写原网格、工件坐标、缺角及阶段。计算并核对当前 XYZ、边界和工序后，另点「保存为 L 形浮雕工序」。仅该窗口的当前 L 预览可确认，矩形按钮不在此模式显示；改回原参数、切换、隐藏、关闭或工程改动也不能复用旧确认。进入列表的只有配方，可撤销；不会自动写盘。需要写入工程时，另用普通「保存」或「另存为」。
2. 从「加工 → 查看保存的工序…」选择标明 L 形的条目。在独立只读窗口核对原缺角与当前分层；可跳层、翻页，摘要提示列原边界、S19 来源、S20 分层及已存读取摘要。读取不修改任何工程内容。停用、缺网格或旧依赖错误时不会显示旧动作。
3. 原网格仍在且原配方未被改写，但高度采样或基准已变时，先点「重算预览」。同一窗口显示按原工件和原缺角得到的当前候选，尚未更新原工序。另点「确认更新原工序」后才更新来源依赖；关闭、隐藏、最小化、切换命令或改图会清除候选及确认。再次打开可看已更新结果；不自动写盘、不改原工序 ID 或队列位置。

专用存档及桌面入口均不会把 L 工序重新解释为矩形、二维模型、旧浮雕播放或 ENG 来源。需要逐层复核名义样点时，另用 [S22 专用 L 形样点](s22-relief-playback.md#已存-l-形浮雕的明确样点)，它也不证明实际材料已去除或设备可用。

## 明确存入矩形保留框浮雕配方

1. 先经 [S20 矩形保留框](s20-relief-process.md#只读矩形保留框粗精试算)试算同一原生网格、明确闭保留框和粗精阶段。核对后另调 `cam_commit_relief_process_rectangular_keepout(grid_id, spec, keepout_work_mm, document_id, expected_revision, plan_hash, request_id)`。只接受当前约束完全相同的真试算摘要，其他边界、已存读取及 S19 摘要不适用。原创建请求按同一摘要与声明幂等，重复不会新建、重新启用或改变配方；冲突请求整次拒绝。
2. `cam_list`／`cam_get` 列为 `kind: "relief_process_rectangular_keepout"`，明确列原网格、阶段和 `keepout_work_mm`。只在内存加入原声明、原网格/设置依赖指纹、创建请求和启停状态，保留原列表的 ID、顺序、删除、启停与撤销重做。普通工程保存或另存才写盘，**存在本类型才选 v16**。可同存既有矩形/L 工序、原工程草稿及普通或混合两道已核方案、长圆方案；v1–15 原规则不变。不存旧切线、阶层动作、见证、帧、参考文件或任何机器许可。
3. 重开后调用 `cam_read_relief_process_rectangular_keepout(operation_id, document_id, expected_revision, offset=0, limit=50, plan_hash=null)`，明确按原配置重新核对并计算完整有序阶段，包含当前真实见证。停用、有误或失效时不给部分页。返回独立范围 `offline_saved_relief_rectangular_keepout_process_preview`；后页用本结果的已存复核摘要，不能用其 `preview_plan_hash`、旧修订或其他工序摘要。改显示名、颜色等不改变已存源指纹；改高度网格数据、原始网格尺寸或坐标基准则可见过期原因，网格缺失不能换用另一网格。
4. 仅原网格内容变动且原配方仍绑定时，可先调 `cam_refresh_relief_process_rectangular_keepout_preview(operation_id, document_id, expected_revision)`，按旧参数和旧保留框给出候选、`would_change` 和明确的 `refresh_hash`。再经 `cam_refresh_relief_process_rectangular_keepout_commit(operation_id, document_id, expected_revision, refresh_hash)` 才允许重绑原来源；保留 ID、顺序与原创建请求，失败不替换，没有变化不增修订。两条重算命令都不接新框或新阶段；声明失配拒绝，若有意换设置，须另行完整试算和确认新配方。

### 桌面确认和复核矩形保留框工序

1. 在「加工 → 浮雕粗精分层预览…」明确选矩形保留框，填原网格、工件设置、保留框四边及阶段，再计算。核对当前试算后，另点「保存为矩形保留框浮雕工序」。这只把原声明加入当前工程、可撤销；不保存分层动作或四侧见证，不写磁盘。要写入工程文件，另用普通「保存」或「另存为」。
2. 打开「加工 → 查看保存的工序…」，选择标明矩形保留框的条目。有效且已启用时核对原网格 ID、原闭框、实际分层和已存复核摘要。仅在明确选层时画当前层实际切段，点选四侧可定位本层动作及对应 S19 原动作号；虚拟横移仅在表中。保留区始终排除、未评估。停用、缺失或过期时不显示旧切段。
3. 若原网格数据变化且原声明仍匹配，先点「重算预览」。候选沿用原网格、闭框和阶段，仅供复核；另点「确认更新原工序」才按本次摘要更新来源，保留原工序 ID 和次序，仍不写盘。改参（包括改回原值）、工程或选区变化、关闭、隐藏、最小化和换命令均清除旧表、图、见证和未提交确认。

桌面与专用 Commands／MCP 使用同一来源、分层和确认校验。S14 二维、既有 S22 播放、S23/ENG 和设备输出仍不接这个类型。当前离线复核不证明完整覆盖、真实去料、Windows 原生或实机验收。

## 保存双刀离线复核配方

1. 用 [S20 矩形双刀独立试算](s20-relief-process.md#矩形浮雕双刀独立试算)核对两道，另外调用 `cam_commit_relief_process_two_tools(grid_id, spec, document_id, expected_revision, plan_hash, request_id)`。必须使用当前同一网格、原声明及**完整 S20 组摘要**，不能用其中一相、另一工序、已存分页或重算确认摘要。两相重新全部通过才一次加入工程内存；同一创建请求和原摘要、原声明的重试只回读已存 ID，不改变启停、依赖或排序。
2. 工序列表标为 `kind: "relief_process_two_tools"`、`review_only: true`、`machine_ready: false`。两相是一个离线复核项，沿用通用启停、排序、删除和撤销／重做。**仅存在该类记录才选工程格式 v17**，仍可同存 v11–v16 的草稿、已核方案、长圆和其他浮雕；删除最后一项后按剩余内容用原版本。普通工程「保存」或「另存为」才写盘。只存同一原网格 ID、同一毛坯及材质标签、完整的两套声明、原创建与依赖摘要及状态；不存轨迹、分层动作、计算后表面、后处理或设备权限。
3. 重开后使用 `cam_read_relief_process_two_tools(operation_id, phase, document_id, expected_revision, offset=0, limit=50, plan_hash=null)`。有效且已启用时才按原网格和旧声明重算两相；任一相失败都没有局部页。每页最多 100 步，显式选择 `phase: "rough"|"finish"`。返回两相摘要以及所选相的动作，序号各相独立；续页使用本次 `offline_saved_relief_two_tool_review` 的 `plan_hash`，不混用 S20 试算摘要、其他工序或重开前的旧摘要。精相仍从原始料顶核对下切，不推断粗刀已去料。
4. 原网格缺失、停用或存档依赖改变不能领取旧路径。若原网格仍在、原配方未被改写，可先调 `cam_refresh_relief_process_two_tools_preview(operation_id, phase, document_id, expected_revision, offset=0, limit=50, refresh_hash=null)`，按原配置试算完整候选并经 `refresh_hash` 继续翻阅；页属于 `offline_saved_relief_two_tool_refresh_review`，尚未更新。核对两相后另调 `cam_refresh_relief_process_two_tools_commit(operation_id, document_id, expected_revision, refresh_hash)`。仅通过完整同版本复算才重新绑定原网格来源；保留原 ID、排序、配置和创建请求。没有变化不增加工程修订；失败、过期、错类型或配方失配不更新，不自动写盘。

旧单刀保存、S14、旧 S22 播放、S23 预检和 S24 参考路径比较均不消费这个复核项。两相之间没有运动、物理转移、已去料信用或换刀指令，不是设备路径。


### 桌面确认和复核双刀配方

1. 在「加工 → 浮雕双刀独立试算…」填好两把刀与原网格，完成整组试算。在对照页查看两个阶段的刀径、切削刀心 XY 范围和分层动作，再点「确认加入工程（仅配方）」。只加入一次、可撤销；要保留到下次打开，另用普通「保存」或「另存为」。改参数、网格、工程或选区，隐藏或关闭窗口，均使旧试算不能确认。
2. 在「加工 → 查看保存的工序…」选择标明「浮雕双刀离线复核」的条目。窗口列出原工序、网格和毛坯／材质 ID。当前有效的条目读取两个阶段，可单独选择粗或精、跳层及翻页；动作和组摘要与专用 MCP 一致。翻阅同一冻结组不重新计算，也不改工程。若只隐藏并恢复窗口，需明确点「读取已存双刀复核」后才会再次显示。
3. 原网格已改变且原配方仍匹配时，先点「仅重算并查看两相候选」。两个阶段都通过才展示候选；候选不替代原记录。核对后另点「确认更新原双刀复核项」才在内存中绑定新的原网格来源，原 ID、配置和排序不变。无需更新时不改修订。取消或晚期校验失败不会更新；停用、缺网格、旧声明不符或工程已变化时不提供旧动作，不用另一网格代替。

## 保存平底粗与球刀精的独立复核声明

1. 先执行 [S20 平底粗与球头精](s20-relief-process.md#平底粗相与球头精相的独立复核) 的完整试算，再调用 `cam_commit_relief_process_rough_ball_finish(grid_id, spec, document_id, expected_revision, plan_hash, request_id)` 明确确认。同一原网格、明确两相声明和本次 S20 **完整组**摘要才能一次加入内存；单相、已存分页或刷新摘要不能确认。原请求 ID、声明和创建摘要一致的重试只回已有 ID，不重复添加或刷新。普通「保存／另存为」才写文件，可启停、排序、删除和撤销／重做。
2. `cam_read_relief_process_rough_ball_finish(operation_id, phase, document_id, expected_revision, offset=0, limit=50, plan_hash=null)` 验原网格和配方依赖，并完整复算两相，随后按明确的 `rough` 或 `finish` 分页。页含本次 S20 原 `preview_plan_hash`；换相或后页使用专属 `plan_hash`（后页必填），不与原试算或刷新页互换。精相始终用原料顶独立校核下切，不借粗刀去料。球尖下界、名义平底／球面间隙和源动作索引仍按各自阶段报告。
3. 缺网格、已停用或当前声明不符时不返回任何动作；原网格变化则标为过期。明确调用 `cam_refresh_relief_process_rough_ball_finish_preview(operation_id, phase, document_id, expected_revision, offset=0, limit=50, refresh_hash=null)` 用同一网格 ID 与原声明重算；只有两相都通过才返回专属 `refresh_hash`，后页须带该值。另行调用 `cam_refresh_relief_process_rough_ball_finish_commit(operation_id, document_id, expected_revision, refresh_hash)` 才更新原来源指纹，保留原 ID、两相声明及排序。无需更新时同次确认不改修订；旧页、坏后相和晚期工程变化整次拒绝。

工程只留原生网格身份与来源／配置摘要、创建请求及已核组摘要、两套原声明与启停状态。没有动作、球面见证缓存、路径、跨相连接或换刀；重开按现网格重新生成证据。只有存在 `relief_process_rough_ball_finish` 项才写 v20；不含它仍按旧规则选择所需格式，不改变既有 v1–v19 的读取。可与 v17 双平底及 v19 两道方案同存；旧版工作台无法打开 v20，原有旧格式文件不会因其他工程的保存被改写。

此类型与 v10、L、保留框及 v17 的接口不相混。样点须用 [S22 v20 专用同点复核](s22-relief-playback.md#已存-v20-平底粗与球刀精的明确样点)。不接 S14 或通用 ENG 预检／对照。可另用 [S23 v20 缺项](s23-eng-write-preflight.md#已存-v20-平底粗与球刀精的写出缺项)或 [S24 v20 专用参考 XYZ 对照](s24-eng-reference-compare.md#v20-平底粗与球刀精的独立参考-xyz-对照)，均只读，不代表实际去料、机器可用或 ENG／NC 输出。


### 桌面确认和复核平底粗与球刀精

1. 在「加工 → 平底粗与球头精独立预览…」填好原生网格、两套刀具和工艺参数并计算。在结果页核对后，另点「确认加入工程（仅配方）」。只加入工程内存、可撤销，不覆盖其它项；另用普通「保存」或「另存为」才写工程。改动设置或离开结果页后，需要重新试算才能确认。
2. 重开后从「加工 → 查看保存的工序…」选择标明「平底粗与球刀精离线复核」的项。点「读取已存两相」后才完整复算，选择一相查看独立的刀具、层和真实工件 XYZ；显示同一工件框及原网格，页与专用 MCP 一致。换相、跳层与翻页都不重算，也不启动播放。
3. 若原网格变化且原配方仍匹配，先点「仅重算并查看两相候选」，核对后再点「确认更新原复核配方」。原 ID、声明和排序不变，不自动写盘。任一相失败、停用、缺网格或声明不符时不显示半组或旧动作。关闭、隐藏、最小化、换命令或工程／选区变化使本窗待确认项失效，不影响其它调用者。

要另试一组参数，在当前已存项成功「读取已存两相」后点「复制设置到新草稿…」。
工作台仅把已核的原高度网格、坐标系及两相参数带到普通可编辑的 S20 设置页，不带任何动作或确认票。
停用、过期、未完整复算或仅有更新候选时不能复制。先检查并编辑新草稿，再另点计算；
只有独立试算成功并明确「确认加入工程（仅配方）」才新增一条。原项与磁盘不因复制或关闭而改变。
