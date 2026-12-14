# 木雕工艺草案 · 明确标注与原图端点复核

先按正确源单位导入图纸；没有单位声明的 R12 需另行明确毫米。用 `list_entities` 查找本工程中的稳定对象 ID。模块不根据文件名、导入顺序、图层颜色、对象形状或当前选区猜测加工语义。它不适用于签样、机床配置或真实加工确认。

## 逐对象表达意图

调用 `preview_engraving_intent(assignments, document_id, expected_revision, …)`，在每项填写 `entity_id` 和草案 `role`。同一个 ID 只能出现一次；未列出的对象不进入本次草案。

| 草案角色 | 意义 |
|---|---|
| `frame` | 定位用外框，不表示切穿。 |
| `ignore` | 排除，不把辅助几何加入工序。 |
| `hold` | 保留原图对象，即使是圆也不推定钻孔。 |
| `on_line` | 以原始几何作沿线意图；闭合笔画不变成挖空区域。 |
| `pocket` | 作为待核验的清料边界。 |
| `island` | 作为待核验的保留区边界。 |

草案和工程中已保存的 S11 轮廓角色分别显示，互不覆盖。每行另显示来源几何摘要和图层状态；可列出隐藏或锁定对象作为只读记录，不解锁、不选中，也不代表这些对象可以参加加工。列表按明确给出的顺序返回；它不是工序排序。

### 自身首尾是否建议合拢

- `endpoint_intent: "keep"` 是默认，不修复、不跨对象连接。未设闭合标记但首尾恰好同一点的对象会标为 `coincident_kept`，不改原开闭标记，也不增加零长段。
- `"inspect_keep"` 标记需要复核的非零开口，不自动判定它是断线。
- `"preview_close"` 只适用于 `pocket` 或 `island`。必须自己给出正有限 `max_gap_mm`（最多 10 mm，不提供推荐值）。仅当单条未闭合多段线具备至少三个顶点，且非零首尾直线距离不超过该上限，才返回一条原末端至原起点的 `preview_only` 示意线。阈值检查使用已表示坐标的精确差值，而不是四舍五入后的显示长度。不会修改原轮廓、任何节点和凸度，或自动连接、裁剪、延伸相邻对象。圆和已有闭合标记用源几何状态，不补线。

示意线不是认可的区域边界。报告不检查全局连通性、自交、线与岛的精确相交、岛归属、刀具能否进入窄区，也不自动修改存量工序。继续计算须走支持该几何的独立 CAM 预览和显式加工配方。毛坯、工件原点、用刀、切深、步距、进给及转速等未知时保持未知；图纸毫米原位不等于工件零点，空缺不按零或推荐工艺处理。此接口不生成或写入 CAM、ENG 或 NC 文件。

## 分页及失效

首次请求从 `offset=0` 开始，`limit` 为 1 至 100。传回相同标注、工程版本及 `draft_hash` 才可继续读取 `next_offset`。摘要绑定工程、版本、明确标注和每行来源；任何标注改动或编辑后重新计算，不能混用旧页。由于源 ID 都是显式参数，单独改变画布选区不影响已定义草案。缺失对象、无效标注或超限返回整个请求的错误，不交付一个看似完整的前缀。

CLI/桌面没有新增绘制或保存入口。Commands 与已注册 MCP 共用上述只读实现；公开测试用合成 R12、多个毫米位置的真线弧及注册 MCP，无需外部样件或控制器。Windows 原生、现场参数、设备、实物独立留待本地。

## 用明确配方试算一项沿线工序

当前可从草案里手工列出一组明确的 `on_line` 对象，使用现有 S17 计算一项离线刀路。它只用原图线弧，不使用首尾示意线，也不执行未列出的任务。选到未标注、定位框、保留对象、口袋、岛、隐藏或锁定对象，或和现有 S11 非沿线角色冲突，整次拒绝。闭合的沿线笔画不会改成挖空。复合口袋、岛归属、其他加工方式及区域核验不在此入口范围。

1. 在 `inspect_engraving_recipe(assignments, draft_hash, recipe, document_id, expected_revision)` 填写以下配置。未知项可留空或给 `null`。返回全部几何必需缺项 `missing_fields` 和配置摘要 `recipe_hash`；不会运行 CAM。只有显式的 `[0,0]` 才表示图纸上的工件原点在零点，缺省并不表示同一个位置。
2. 核对或补齐后，传相同输入及 `recipe_hash` 至 `preview_engraving_recipe_toolpath`。无缺项只表示配置齐备，不保证几何合法；实际重新验证每个明确对象、刀具边界、真实坐标和路径层。任一项不成立，连首屏也不交付部分动作。用相同草案、配方和版本，以及返回的 `model_hash`、`next_offset` 分页。改变本次配方，即使几何动作未变，也不能继续使用旧页。
3. 结果只供离线查看，保留原线、解析的带方向圆弧、深度层和虚拟空移；不写工序或文件，也不发换刀或设备事件。`source.kind` 为 `offline_recipe_preview`，不是 S21 已存工序，不能用于 S23 写出前置检查或机床。

| `recipe` 字段 | 声明内容 |
|---|---|
| `entity_ids` | 当前草案中明确且有序的非空沿线 ID 列表，不重复。 |
| `mode` / `compensation` / `units` | 显式填写 `on_line` / `none` / `mm`；本入口不推断或替代别的工序。 |
| `stock` | `stock_id`、`bounds_work_mm: [左,下,右,上]`、`thickness_mm`，均为明确工件声明。 |
| `tool` | `tool_id`、`kind: "flat_end"`、`diameter_mm`；第一版仅平底刀。 |
| `frame` | `frame_id`、`origin_drawing_xy_mm: [X,Y]`、`xy_axes: "drawing_xy_aligned"`、`z_zero: "stock_top"`，不涉及设备坐标或旋转。 |
| `depth_mm` / `max_stepdown_mm` / `safety_z_mm` | 明确的几何深度及分层上限、虚拟安全平面。沿线深度应小于毛坯厚度，不是切穿。 |
| `sources` | 对 `mode`、`compensation`、`stock`、`tool`、`frame`、`depth_mm`、`max_stepdown_mm`、`safety_z_mm` 逐项声明来源。无现场证据的临时假设明确写 `offline_trial_value`，不是人工确认或已批准工艺，不会进入普通 S13 保存或普通 S17。其它来源词只在确有相应依据时使用。 |
| `feed_mm_min` / `spindle_rpm` | 可选的独立记录项。缺省或 `null` 时仍是未知，只读显示；即使填写也不参与几何、不作为设备动作、不代表机床可用。 |

未读取或采用真实机床、控制器或参考刀路的配置。不论是否补齐进给和转速，`machine_ready` 始终为 `false`。注册 MCP 和 Commands 共用这一流程，真实 Windows、JDSimu、控制器或现场工艺验收仍在本地。

## 只读复核一组明确的口袋边界和圆岛

用 `inspect_engraving_region(assignments, draft_hash, pocket_id, island_ids, document_id, expected_revision)` 复核一个明确的口袋外框和 1 至 8 个不同的圆岛。两个区域分别请求，不从相邻闭环或当前选区推断归属，也不代表两组可合并加工。外框须有当前 `pocket` 草案角色，岛须有当前 `island` 草案角色；拒绝未明确标注、隐藏、锁定或与已存 S11 角色冲突的对象。保留岛的角色不覆盖原工程的 S11 意义。

- **可核拓扑**：真实圆形外框，或原生闭合、无凸度且可证明简单的直边外框；子项必须是原生真圆。直边会核相邻回折、重复和非相邻段交叉，并复用解析闭合环核对。以原图的已表示毫米坐标精确比较整圆与外框及各圆之间的关系。只看圆心在凹区内不够；圆盘穿边、恰好相切、互相接触或套叠均不能通过。直边外框可查看最近边的零起索引。
- **不能核拓扑**：打开的多段线、已有仅预览的首尾示意线、混合曲边外框、非圆岛或数值证明不足均不会近似成支持形态。即使开口首尾重合，也不自动改为原生闭合；本调用永不应用示意线，不修改图形，也不计算刀路。能力有界：直边外框最多 128 顶点，图纸坐标与圆半径不超过一百万毫米。
- **形状候选不等于工艺可用**：`topology_checked` 表示判定在本段支持范围内，`topology_valid` 为通过、未通过或未核（`null`）。通过之后才尝试既有 S18 形状识别：如同心/偏心圆环、矩形及现有缺口或斜凹框带圆岛。若形状超出这些算法，拓扑可能成立但 `s18_candidate_mode` 仍为 `null`。即使得到候选模式，仍没有评估刀具余量、狭缝、步距、毛坯和工件变换、切层或机床适用性；输出永远 `toolpath_generated:false`、`machine_ready:false`。

只用当前版本的原始几何和显式草案生成 `region_hash`。返回所选外框与岛、独立岛间关系及对象定位诊断，不改变选区、工程历史或文件。Commands 与已注册 MCP 共用实现；无设备、ENG/NC 或 Windows 原生验收。

### 只对已核且受支持的区域试算清料

一组明确的圆岛和原闭合外框通过上述拓扑复核，并得到非空的 `s18_candidate_mode` 后，才能另行填配方。该步不把区域复核后的拓扑“通过”当作真实可加工。允许的形状模式仍限 S18 实际支持的 `pocket_raster`、`cutout_island_pocket`、`slanted_island_pocket`、`annular_pocket` 和 `eccentric_pocket`。矩形、单缺口、限定的直边斜凹扫描带或单圆岛圆环以外的任意曲边、任意嵌套或未闭合边界不会被近似或自动修补。

1. 调用 `inspect_engraving_region_recipe(assignments, draft_hash, pocket_id, island_ids, region_hash, recipe, document_id, expected_revision)`。使用原区域复核的相同 IDs 和摘要；配方内不可另传选区或补偿。明确给出同一个 `mode`、`units: "mm"`、上表所述 `stock/tool/frame`、`depth_mm/max_stepdown_mm/safety_z_mm`，再给出 `stepover_mm`。步距须为明确正数，不能超过声明刀径。 `sources` 明确为 `mode`、`stock`、`tool`、`frame`、`depth_mm`、`max_stepdown_mm`、`safety_z_mm`、`stepover_mm` 逐项填写来源；可用 `offline_trial_value` 记临时假设。S18 模式自身的刀具补偿不另选，不能关闭对圆岛的保护。可选的进给/转速仍只作独立记录。本步列全几何缺项、返回 `recipe_hash`，不会运行 CAM。
2. 用相同配置、区域与草案摘要，加上回传的 `recipe_hash` 调用 `preview_engraving_region_toolpath`。整组先按照现有 S13、S18 校验明确坐标、毛坯、工具和扫描步距，再实际计算。切深必须小于声明料厚。如果轮廓和岛在图上是合法拓扑，但刀具补偿后无法保留间隙、扫描带或可信路径，全部拒绝，不能少切一部分后当作通过。区域、配方或工程变化后重新核对，用 `model_hash`、`next_offset` 读取同一结果的动作页。
3. 返回的 `verification` 如实标记既有 CAM 使用的离线几何算法。来源仍为 `offline_recipe_preview`，保留外框、岛 ID、工件坐标和虚拟安全面，`machine_ready` 仍为 `false`。不是实切、连续清料保证或设备可用证明；不保存工序、不生成 ENG/NC、不调用机床，也不提升为已批准配方。

回归核对近远图纸、全线段的圆岛和墙边净隔、不同形状沿用的现有 S18 路径、过大刀具或不足余量整次拒绝，以及注册 MCP 和文档/文件状态保持。正式原版、Windows、JDSimu 和设备验收仍在本地。
