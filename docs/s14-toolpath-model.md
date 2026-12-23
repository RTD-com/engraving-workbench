# S14 · 通用离线刀路对象

「加工 → 查看统一离线刀路…」勾选已保存且明确声明 [S13 设置](s13-machining-setup.md)的工序，点「查看摘要」。按工程保存的顺序列出各工序、刀具和坐标系，不按勾选顺序改排。过期几何、缺少设置、动作断开或圆弧无法正确表示时拒绝整次读取，不会跳过某道工序或自动补连接。界面只读。

MCP `inspect_toolpath_model(operation_ids, document_id, expected_revision)` 返回摘要和 `model_hash`。用相同工序列表、当前版本、摘要及指定 `operation_id` 调用 `read_toolpath_model_steps`，按 `offset` 和 `limit`（最多 100）浏览动作。两道不同工件坐标的工序总是解读为各自独立的工作，不存在隐式跨工件移动，也不为预览编造换刀或停顿。钻孔的圆形投影不是闭合切削段。

## 格式约定

- `engraving.toolpath_model.Toolpath` 为不可变、版本化的毫米结构。根字段为 `schema_version: 1`、`scope: "neutral_offline_toolpath"`、`units: "mm"`、`operations`。各工序有 `operation_id`、`tool`、`frame`、`source`、有序 `steps`。刀具和坐标声明沿用 S13；坐标为工件 XY、料顶 Z=0 的离线推演，不是机床坐标。来源记录包含种类、标识和引用实体，计算结果须关联已声明参数来源。
- 线和弧有 `motion`、首末三维坐标、来源 `entity_id`，以及零基 `path_ref: [层, 路径]` 和原开闭标记 `path_closed`。解析弧还存圆心、半径、`start_angle_deg`（0≤角度<360）及 `sweep_deg`（逆时针为正、顺时针为负）。不会靠弦近似，不以首末点猜短弧或长弧。通用结构支持单段整周弧；适配既有软件预览时保留其原有的解析分段和真实起点。无对应路径/设计对象的参考记录可明确填 `null`，不可把未知默认为已计算。
- `motion` 为 `cut`、`connect`、`approach`、`retract` 或 `drill`。`type: "event"` 的 `pause` 或 `tool_change` 必须有与序列相接的 `at_mm`；换刀标签只能出现在首次运动之前，且必须指定同一工序声明的刀具。它们是不执行的注记，不是控制器代码。
- `parse_toolpath` 和 `read_toolpath_json` 校验版本、类型、有限数值、有向弧、开闭、来源、顺序、连续性及各标识的一致性；`to_json()` 在内存往返。不支持的字段不会被吞掉。整份上限 100 道工序、32,000 个动作、16 MiB，实际读取失败不交付部分结果。

每道工序独立报告 min_mm、max_mm、line_count、arc_count 和 length_mm。XYZ 包含进退和连接运动，弧按有向扫角计算极值和弧长。事件不增加距离，不推断工序间移动。桌面显示三位小数，MCP 返回数值。

不修改工程格式、不生成新刀路、不读取或写出 ENG、NC，不操作设备。外部原版刀路、仿真和设备参数仍须后续单独对照。
