# 119 一块木牌，先预览刻线，再预览孔和外形

`preview_capsule_plate_engrave_then_profile` 是一个只读内部入口。它把水平长圆木牌的一条直浅刻线、两个圆孔和一个外轮廓合成一份有顺序的审图结果。四个明确选定的图元须各不相同且可见。它先核对设计净距，满足后才返回两组彼此独立的离线预览：浅刻线不补偿；轮廓每层按传入顺序先做两孔内补偿，再做外形外补偿。没有拼接两个工序之间的动作，也不会替换、保存工序或写文件。

## 参数

- 传当前 `document_id` 和 `expected_revision`、`outline_entity_id`、按顺序的 `hole_entity_ids`、`engraving_entity_id`。外形限 [114/118](capsule-mounting-plate.md) 的水平长圆默认四接点，刻线限单一非零直线。
- 明确共用 `work_origin_mm`（图纸坐标）、`stock_bounds_mm`（工件坐标中的左、下、右、上）和正的 `safety_z_mm`（离线预览退刀平面）。`engraving` 与 `profile` 各自传 `tool_diameter_mm`、正的 `depth_mm` 和 `max_stepdown_mm`，浅刻线终深须小于轮廓终深。不接受额外的方向、起点、步距或输出设置。
- `minimum_wall_mm` 衡量孔到外壁与孔间净距；独立的 `minimum_mark_clearance_mm` 衡量把浅刻线刀半径计入后，刻线边缘到两孔及外壁的净距。所有数值用毫米。计算采用有限线段到圆心的真实最近点；刻线对外壁须在两端都留足净距（侵蚀后的长圆为凸形）。
- 两组预览沿用各自的毛坯检查。毛坯框、设计净距及预览退刀数据都不代表材料、夹具、进退刀、机床安全或实切验收。任一部分不通过，只给拒绝，不返回第一段已通过这种部分结果。

按图纸坐标和实际浮点平移后的工件坐标分别核对孔壁、孔间、刻线至孔和外壁。任一侧不足均拒绝，不能用图纸净距代替工件净距。刻线显示两者中更小的下界；`mounting_wall_check` 和 `work_mounting_wall_check` 分别保留图纸与工件的孔壁证据。

## 合成复现

1. 建 60×20 mm 木牌，左下 `[10,-5]`、两个 Ø8 孔心 `(20,5)`、`(60,5)`，直线 `(30,5)` 到 `(50,5)`。设 `[10,-5]` 工件原点、毛坯框 `[-5,-5,65,25]`、预览退刀平面 5 mm。要求孔间/外壁净距和刻线净距都是 5 mm。
2. 使用浅刻线参数 Ø2 / 终深 0.5 / 单层 0.5，轮廓 Ø4 / 终深 2.5 / 单层 1。刻线到最近孔恰好剩 5 mm，外壁最少 9 mm。先见 1 层刻线，再见 3 层孔和外形；外形刀心为 64×24 mm，保留 R12 半圆。
3. 刻线整体向右平移 0.25 mm，指出第 2 孔净距只剩 4.75 mm，拒绝整件。另以靠上直线检查外壁不足，缩小毛坯令第二工序越界，均不返回部分预览。撤销并重开原图可复验，工程、选区、既有工序及文件不由本命令修改。
4. 自动回归：`python -m unittest -v test_capsule_job_preview.CapsuleJobPreviewTests`，Windows 桌面真实 MCP stdio：`test_bridge.BridgeTests.test_capsule_job_preview_through_desktop_stdio`。顺序见[台账](jdpaint-test-ledger.md)。
