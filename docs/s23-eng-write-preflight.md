# S23 · ENG 写出前置检查（只读阶段）

本阶段回答「这批已保存的独立工序要写成 ENG，还缺什么证据」。**任何报告都不表示能写出 ENG。** 无论当前路径是否齐全，结果都为 `status: "blocked"`、`can_write_eng: false`、`writes_files: false`。本阶段没有写出入口，不接受输出路径、由调用者宣称已验证的标记或目标格式断言。未证明的关键字段不填猜测，也不产出代替文件。

## 选择与读取

1. `inspect_eng_write_preflight(operation_ids, document_id, expected_revision)` 仅接受当前工程版本与明确的、不重复的已存工序 ID。所选工序采用**工程内顺序**，各自保留该工件的坐标和刀具声明。二维来源是 [S14](s14-toolpath-model.md) 的当前单工序模型及 [S13](s13-machining-setup.md) 声明；已存浮雕来源是 [S20/S21](s21-saved-relief.md) 的当前冻结快照。不会从只读 ENG 参考、样件字节、未保存的预览或另一道工序借路径。
2. 每道工序返回原工程零基位置 `operation_index`、`kind`、`source_scope`、`source_hash`、`source_action_hash`、毛坯/刀具/工件坐标/虚拟安全平面与动作计数。已存二维的 `source_hash` 对应同版本 S14 单工序 `model_hash`；浮雕对应 `cam_read_relief_process` 的已存 `plan_hash`。工件只是各自的离线声明，不是统一机床坐标。不拼接跨工序运动，不把同名但实际不同的声明合并。
3. `read_eng_write_preflight_steps(operation_ids, operation_id, preflight_hash, document_id, expected_revision, offset=0, limit=50)` 按同一摘要读单道工序的原动作页。二维保留工件 XYZ、带方向真圆弧和层/路径来源；浮雕保留真实可变 Z、阶段与层/行/段、包络与名义下切字段。坐标、弧段及顺序不改写；分页仍标明不能写出。原版或控制器指令不从这些名义动作推断。
4. 工序不存在、停用、依赖未知或已变化、缺 S13 声明、浮雕网格丢失、动作无效等会**拒绝整次读取**。即使只读早期工序的第一页，稍后故障也不会发出部分路径。错误定位真实工序，在可知时包含原层/路径/动作和坐标；无法定位的部分不编造。版本、选区或来源改动后旧摘要不能混页。总限额为 100 道工序、32,000 个动作、16 MiB 有界中立动作数据、2 MiB 摘要，每页最多 100 步。

## 缺项怎么读

- 全局要求包括目标文件封装与必需头字段、刀表、块开始/结束和编码规则、单位/轴/Z/偏置及精度、运动分类、进给/主轴，以及目标读回兼容性。这些不因 [S15 只读解析](s15-eng-reference.md)支持部分记录而自动满足。
- 仅在本次来源实际出现时增加有向圆弧、连续变 Z、虚拟安全连接、钻孔、明确辅助事件或低于已声明料底等要求。多工序、多个实际不同的刀具声明、多个实际不同的工件坐标声明分别报告，绝不把多刀或层切换当作已经有合法换刀、停顿或空移动作。条件要求给准确的影响条数 `affected_count` 和最多前 8 个示例位置；全局要求没有对应动作，计数为 `null`。
- 做过预检不能证明文件可加载、设备能安全运行、毛坯实际去料或任何原版行为。此阶段只接 Commands / MCP；保留现有 S22 桌面播放及 S15 只读参考工具。真正的写出、独立差异回读与原版/控制器及现场验证尚未在本阶段进行。见[顺序测试台账](jdpaint-test-ledger.md)。

## 临时两道配方只读诊断

此入口不接受已存工序 ID，也不会把临时配方变为已存工序。它回答：[一道沿线与一道单矩形岛或双矩形岛清料](engraving-intent.md#并列复核一道沿线和一道矩形岛)已有可复核的离线动作时，离可验证写出还缺哪些证据。旧有已存预检及动作分页仍不接收临时来源。

1. 先调用 `preview_engraving_recipe_pair`，取得同一当前工程修订、明确对象与声明顺序的 `batch_hash`。然后在 Commands/MCP 调用 `inspect_engraving_recipe_pair_eng_requirements(assignments, draft_hash, operations, document_id, expected_revision, batch_hash)`，传原两道预览的参数（不含页范围）和原 `batch_hash`。不接受任意动作、文件路径、目标控制器声明或「已验通过」断言。两道独立复核一致且完整才返回诊断；任一道有错误、图纸过期或配方/顺序改变时整组拒绝，不返回前一道的部分诊断。
2. 每道的 `design_preview_available: true` 只表示当前真的算出了该道设计预览。它仍有 `eligible_eng_source: false` 和 `ENG_TEMPORARY_PREVIEW_NOT_ELIGIBLE`，不是已存、被批准或能写出的来源。`operation_index` 是声明的**复核顺序**（零基），不是已存工序序号、工序间设备动作或生产顺序。保留原道模型和动作摘要、各自工件坐标与刀具；`observational_machine_parameters` 若有填值也只是记录，不满足实机进给/主轴要求。
3. 各道的 `common_unverified_codes` 引用全局的文件封装、工具映射、坐标编码、运动、进给和控制器等缺项。`action_requirements` 列出该道确实出现的真弧、虚拟连接等对应条件，统计受影响动作、列最多前八处原位置；没有动作的场景不编造动画或程序。整组 `requirements` 复用同一 S23 分类，并单列确实存在的不同刀具、不同工件坐标及工序间过渡缺证。这里不推断换刀、坐标切换、抬刀或连接。
4. `diagnostic_hash` 是本次诊断摘要，不是已存预检摘要，不能用来读写出动作页或授权设备。报告永远是 `status: "blocked"`、`can_write_eng: false`、`writes_files: false`。原动作仍从两道预览各自分页查看。不改图纸、选区、历史或工序；不读取参考文件、不生成 ENG/NC、不连接设备。原版、Windows 原生和控制器/实物验证留本地。
