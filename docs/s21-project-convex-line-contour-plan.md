# S21 · 斜边凸闭环具名离线方案

在一份工程中可明确留存一项已核斜边凸闭环。它以真实 [S17 试算](s17-design-toolpath.md#三至十六条原生直线的斜边凸闭环) 为前置条件，不拼原图，不是活动加工工序，不继承任何设备或输出权限，与四件长圆、两道方案及已存浮雕各自独立。本阶段通过 Commands／登记 MCP 使用；加工菜单中的斜边凸闭环仍是只读试算，尚不提供桌面存档入口。

1. 按明确原序和方向指定 3–16 件独立原生 `LINE`，至少一条斜边；提供 S13 毫米平底刀、刀径、毛坯与工件坐标、全部计算设置及普通轮廓或到声明料底的意图。先调用 `preview_convex_line_contour_toolpath`，取得当前完整 `model_hash`，检查真实有向外圆角或内移交点。
2. 另行调用 `confirm_project_convex_line_contour_plan(name, edges, spec, setup, intent, model_hash, document_id, expected_revision, confirmed=true)`。留存核对通过的声明；已有记录时，不会自动覆盖，另提供先前读到的 `expected_plan_id` 和 `expected_record_hash`。相同记录与设置不产生重复项或额外撤销步骤。新建或实际替换只改工程内存、支持撤销；按正常的「保存／另存」才写工程。
3. 开工程后通过 `inspect_project_convex_line_contour_plan(document_id, expected_revision)` 查看 `empty`（无记录）、`ready_to_recalculate`（原线仍匹配，尚未重算）或 `stale`（已过期）。`source_issues` 逐项报告原 LINE 的 ID、从零起的原边序号与原因。被引用原线的几何或角色发生变化，或原件消失、隐藏、冻结、锁定时，禁止读取旧刀路；无关图元、选区、图层改名和显示颜色不令该声明失效。恢复匹配的原件后可再次以新版本重算。若确实要采用新几何或配置，重新做 S17 试算并明确替换。
4. 确切提供名称、方案 ID、记录摘要和当前工程版本，显式调用 `read_project_convex_line_contour_plan`。用原声明整体重算，得到真实 S14 动作页和 `cut_sources` 逐边原始来源；依原意图保留真有向外弧或原边内移交角。续页用 `next_offset` 和本次 `review_hash`；S17 的 `model_hash`、`current_model_hash`、旧工程或旧版本的复核摘要不能替代。任一原件或置信条件失败时不返回任何页。
5. `remove_project_convex_line_contour_plan(plan_id, name, record_hash, document_id, expected_revision, confirmed=true)` 只移除匹配声明，即使它已经过期也能移除，可撤销；原图、其它方案和文件不动。

只有工程含此记录时才提升为 v18。归档包含稳定方案与原 LINE 身份、按序反向、各边原几何摘要和角色，以及明确的规范设置／意图；不保存任何动作、图形快照、临时模型或复核摘要、进给转速或设备信息。记录摘要用于绑定声明，不证明实物加工条件。v1–17 保持原编码和读取；v18 可与较早方案和 v17 双刀复核并存。删除此记录后，普通保存仍按剩余内容决定最低支持版本。坏字段、错误摘要或非规范声明拒绝开档，不静默补值。

这条复核不进入旧 S14 已存工序组、S23 写入预检、旧 S24 设备参考比较或设备输出。刀心和离线结果不等于物理切削、安全、ENG/NC 或设备可用。仅用公开自编 R12、登记 MCP 与临时工程作软件回归；未做原版、原生 Windows 或设备验收。
