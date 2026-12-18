# S21 · 四条原生 LINE 的轴向矩形具名离线声明

工程可以在审阅实际 S17 轮廓后明确留下一项具名配置。此入口只接轴向矩形的四条原生 LINE，与已有斜边凸闭环、长圆、双道预设和浮雕工序分开。从中文绘制定稿的桌面试算页可新建，但不能替换或移除；Commands／登记 MCP 仍可单独创建或移除。桌面可只读复核已存声明的明确样点。不接现有活动 CAM 工序或设备。

1. 先按明确的闭环原件顺序与方向调用 [`preview_rectangle_contour_toolpath`](s17-design-toolpath.md#四条原生直线的轴向矩形轮廓)。检查内外补偿、原线、毫米工件系、毛坯、平底刀、层深和用途。若来自中文绘制定稿，可先通过[定稿矩形审阅](s30-chinese-edit-task.md#从同一定稿单独审阅一个已有-s17-矩形轮廓)确认原线范围和排除的圆孔。
2. 审阅后另行调用 `confirm_project_rectangle_contour_plan(name, edges, spec, setup, intent, model_hash, document_id, expected_revision, confirmed=true)`。须用实际 S17 模型摘要；若通过中文定稿工具计算，则用其 `s17_model_hash`，不能传其外层分页摘要。确认以同一现行 S17 整体模型重核，不接受预检或一段路径替代。已有声明不覆盖；同名同设置且新鲜完整模型相同可核验，不多写撤销项。确认只改工程内存，可撤销；普通保存才写盘。
3. 重开后用 `inspect_project_rectangle_contour_plan(document_id, expected_revision)` 查看 `empty`、`ready_to_recalculate` 或 `stale`；不自动计算。通过确切 `plan_id`、名称、`record_hash` 及当前版本调用 `read_project_rectangle_contour_plan`，从原四线和保存好的工件设置完整复算，再按本次 `review_hash` 分页。原线变更／缺失、变角色、隐藏或锁定、数值边界失败或摘要错误时不返回动作页。不推断邻近圆孔或其它加工。
4. 只有显式调用 `remove_project_rectangle_contour_plan(plan_id,name,record_hash,document_id,expected_revision,confirmed=true)` 才移除匹配的已存声明；也可移除已过期配置，不改原图、不自动落盘。若确需新的配置，先明确移除，再从原图重新试算并存入。

**桌面：把已试算的四条原线留给下次重开。** 在「绘制 → 空白图纸：中文批绘制… → 3. 定稿四线轮廓试算」审阅并试算之后，手填方案名，点 **确认将此方案存入工程内存**。绘制确认与试算均不代替此步。只保留当前顺序、方向和声明；不覆盖已有方案、也不增加活动 CAM。窗口、原参数、选区或确认中的名称发生变化时不会沿用旧确认。成功后页面显示从当前工程复读的方案名和 ID，旧绘制定稿／DXF 入口失效。一笔撤销不删原图。要带到下次打开，请另用 **文件 → 保存**；重开后选 **加工 → 已存四线矩形：样点复核…**，再选对应名称／ID、手填工件 XY 样点。本轮不新增桌面移除入口或设备权限。

重算后的当前 `review_hash` 也可另行用于 [S22 明确工件 XY 样点](s22-planar-playback.md#已核-v21-四线矩形的明确样点)，不改变声明或原路径。

含声明的工程保存为 v21；只写按序的稳定原 ID、逐边几何摘要与角色及规范化的配置，不存动作、原图替身、缓存或设备信息。无该声明不提升工程版本；其它历史方案与工序字段保持其独立语义。离线试算不等于连续去料、设备安全、实机验证或允许 ENG/NC 输出。见[测试台账](jdpaint-test-ledger.md)。
