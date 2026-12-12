# 桌面真圆角双孔木板预览（140）

1. 在图纸中框选一个闭合真圆角外框和两个圆孔，打开「加工 → 真圆角双孔木板预览…」。面板按图纸 X、Y，再按 ID 显示孔 1 和孔 2；悬停标识可核对完整 ID。多选无关图元时不能计算。
2. 确认最小净壁、刀径、总深、单层上限、安全 Z、工件原点和以工件坐标表示的毛坯框。毛坯默认值只是以打开时选中的外框为参考；改原点后请重新核对毛坯框。
3. 点「计算离线预览」，检查图纸与工件坐标的每孔和孔间净壁下界。显示值向下取到 0.001 mm，实际通过条件不靠显示舍入。深度下拉可逐层切换；绿实线是刀心，紫虚线是离线空移。两孔先于外形。任一孔不合格时给出孔号及其不足的边或圆角，不画半份结果。

面板复用 [139 的核心命令](rounded-board-preview.md)和既有刀心叠图。对同一组图元仅改变选择次序，或只最小化再恢复窗口，仍显示原结果。改参数、改选区、改图、关闭面板或重开 CAD 时清空旧净壁、叠图和深度。计算中变化即使改回也不会显示旧结果。这个面板没有提交、另存或设备导出入口。

## 合成 R12 与门槛

100×60 mm R10，Ø4 孔 (7,6) 与 (90,50)。工件原点 (10,5)，Ø2 离线预览，孔的刀心 R1、外形四弧 R11；−1、−2、−2.5 mm 三层。图纸和工件中孔 1 的真实净壁均为 3 mm、孔 2 为 8 mm。将孔 2 移到 (93.25,54)，会定位「第 2 孔／右上圆角」，整个叠图消失。四图元、墙厚 3.25、重开与竞态另测。

- **001 / 004**：`test_real_menu_dock_at_two_sizes_preserves_layers_and_minimize` 通过实际「加工」菜单进面板，验证宽窄窗、三个真实叠图、深度与最小化/恢复；等待有截止，不是人工系统桌面验证。保留 `test_top_command_tabs_open_on_hover_and_share_original_actions`。
- **002**：无新几何或 ROI，用 139 独立数值和双坐标回归 `test_hand_authored_r12_corner_truth_hole_order_and_readonly`；真实桌面 MCP 独立运行 `test_rounded_board_preview_through_desktop_stdio`。
- **003 / 006**：选区固定数量和类型，不把错误选区当缺省。保留 `test_inspection_reports_zero_one_and_multiple_islands`；本项不改岛口袋规则。
- **005**：`test_edits_rejected_second_hole_and_reopen_clear_the_overlay`、`test_reentrant_parameter_or_selection_change_cannot_show_stale_success` 覆盖参数改回、改图/改选、关闭/重开及不写工序。保留对远原点不掩盖圆角不足与圆岛窄缝的旧测试。
- **007 / 008 / 009**：叠图是轮廓刀心，不是钻孔投影。不改排序、圆形口袋；保留 `test_work_origin_rounding_cannot_merge_targets_or_hide_projection_overhang`、`test_stale_desktop_order_blocks_confirmation_until_reopened`、`test_small_stepover_cannot_round_up_or_collapse_rows` 和 `test_stock_limits_use_radius_even_when_bounds_round_to_the_wall`。

运行方式见[台账 140](jdpaint-test-ledger.md)。仅合成离线样件；未经 JDPaint 原版、设备或实切验收。
