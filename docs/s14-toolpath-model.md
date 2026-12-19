# S14 · 通用离线刀路对象

「加工 → 查看统一离线刀路…」勾选已保存且明确声明 [S13 设置](s13-machining-setup.md)的工序，点「查看摘要」。按工程保存的顺序列出各工序、刀具和坐标系，不按勾选顺序改排。工序停用、[依赖已过期或未知](s21-cam-operation-state.md)、缺少设置、动作断开或圆弧无法正确表示时拒绝整次读取，不会跳过某道工序或自动补连接。界面只读。

MCP `inspect_toolpath_model(operation_ids, document_id, expected_revision)` 返回摘要和绑定工程版本的 `model_hash`。用相同工序列表、当前版本、摘要及指定 `operation_id` 调用 `read_toolpath_model_steps`，按 `offset` 和 `limit`（最多 100）浏览动作。两道不同工件坐标的工序总是解读为各自独立的工作，不存在隐式跨工件移动，也不为预览编造换刀或停顿。钻孔的圆形投影不是闭合切削段。

## 格式约定

- `engraving.toolpath_model.Toolpath` 为不可变、版本化的毫米结构。根字段为 `schema_version: 1`、`scope: "neutral_offline_toolpath"`、`units: "mm"`、`operations`。各工序有 `operation_id`、`tool`、`frame`、`source`、有序 `steps`。刀具和坐标声明沿用 S13；坐标为工件 XY、料顶 Z=0 的离线推演，不是机床坐标。来源记录包含种类、标识和引用实体，计算结果须关联已声明参数来源。
- 线和弧有 `motion`、首末三维坐标、来源 `entity_id`，以及零基 `path_ref: [层, 路径]` 和原开闭标记 `path_closed`。解析弧还存圆心、半径、`start_angle_deg`（0≤角度<360）及 `sweep_deg`（逆时针为正、顺时针为负）。不会靠弦近似，不以首末点猜短弧或长弧。通用结构支持单段整周弧；适配既有软件预览时保留其原有的解析分段和真实起点。无对应路径/设计对象的参考记录可明确填 `null`，不可把未知默认为已计算。
- `motion` 为 `cut`、`connect`、`approach`、`retract` 或 `drill`。`type: "event"` 的 `pause` 或 `tool_change` 必须有与序列相接的 `at_mm`；换刀标签只能出现在首次运动之前，且必须指定同一工序声明的刀具。它们是不执行的注记，不是控制器代码。
- `parse_toolpath` 和 `read_toolpath_json` 校验版本、类型、有限数值、有向弧、开闭、来源、顺序、连续性及各标识的一致性；`to_json()` 在内存往返。不支持的字段不会被吞掉。整份上限 100 道工序、32,000 个动作、16 MiB，实际读取失败不交付部分结果。

见[顺序台账](jdpaint-test-ledger.md)。不修改工程格式、不生成新刀路、不读取或写出 ENG、NC，不操作设备。外部原版刀路、仿真和设备参数仍须后续单独对照。

## 同图按明确顺序复核两种已存来源

如需把一道当前已启用的普通二维工序，和一份[已核两道离线方案](s21-project-recipe-pair-plan.md)放在同一张复核清单，调用新的 Commands／MCP `inspect_ordered_offline_job`。**这是三道动作的并列查看，不是合并、连续加工或者新的通用刀路。** 新范围为 `neutral_ordered_offline_job_review`，不是可读入旧 S14 解析器的 `neutral_offline_toolpath`，也不是已存 CAM 工序或 ENG 写出的输入。

1. 给出本图的 `planar_operation_id`、已核方案的 `plan_id`、原 `name` 和 `record_hash`，以及当前 `document_id` 与 `expected_revision`。明确给 `source_order`：`["saved_planar","reviewed_pair"]` 或反过来。没有默认顺序；已核方案里原有的两道顺序不重排。普通二维沿原 S14 取得实际当前工序，已核方案沿原 S21 按各自声明重算两道。
2. `sources` 列出两个实际来源的原记录 ID、范围、有序工序 ID、来源摘要及其原指纹。 `operations` 列出实际三道的整组零基索引、来源及其组内零基索引，保留原稳定来源、原模型和动作摘要、几何参数、独立刀具／毛坯／工件坐标，不做坐标归一或工件位置推断。来自普通二维设置的名义警告保留，不变成实体加工结论。动作内原有的虚拟连接仍只属于本道。
3. 同名刀具或坐标系如有不同定义、同名毛坯有不同声明或其工件坐标含义不同、原记录/工序/对象不能唯一归属，整组拒绝。如实相同的声明可以同名，但不证明同装夹或已规定工具切换。 `transitions` 只注明相邻两道原索引和待解决条件；不同来源的边界用 `cross_source:true` 标记，两处边界都没有新增运动、换刀或暂停。同坐标声明也不表示相邻两道可以连接运行。
4. 用 `read_ordered_offline_job_steps` 携带相同参数，再加首屏 `review_hash` 和所要看的**原工序** `operation_id`，可按 `offset`、`limit`（最多 100）读一页。保留轴值、来源、层、原道内动作序号、XY 真弧半径和带符号扫角。任何已停用、过期、缺设置、模型不符或后一道损坏，即使想读较早的第一页也整次拒绝。顺序或工程版本变更不沿用旧摘要。总上限为 32,000 动作，三道源模型及复核摘要合计最多 16 MiB。

不改图、选区、工序或存档，不做跨道连线、机床坐标、输出文件或设备操作。未新增桌面入口；既有 S14、S21、S23 和仅本地的原生 Windows、原版及实物验收均不变。
