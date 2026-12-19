# 真圆角双孔矩形木板离线预览（139）

`preview_rounded_board_holes_then_profile` 明确要求当前 `document_id`、`expected_revision`、外轮廓 ID `outline_entity_id`、序列 `hole_entity_ids` 中两个不同圆 ID、自定正值 `minimum_wall_mm`、`work_origin_mm`、`stock_bounds_mm`、`safety_z_mm`，及 `profile` 的刀径、终深与最大分层深度（`tool_diameter_mm`、`depth_mm`、`max_stepdown_mm`）。R12 导入时明确 `source_unit="mm"`，再用 `list_entities` 按图层取回 ID，无需改变桌面选区。

外轮廓限轴对齐八段闭合多段线、四个相切等 R 的标准 90° 真圆角和四直边。四角需有精确相同的名义半径，采用标准四分之一圆的双精度凸度；可整圈反向或从不同接点开始，不能单独翻一个圆角、近似拟合或补缝。两个完整圆与外轮廓须在可见层。图纸与工件坐标限 ±1,000,000 mm，工件转换须无损保存接点及圆心；不可靠的原点保守拒绝，不改变其他预览入口可接受的范围。

这里检查真实净壁，不是孔到外接矩形的距离：圆角矩形等于有限内矩形扩展一个半径，角区据此用平方距离检查四分之一圆的实际余量；单侧用有限直边，另检查两孔之间的净距。判定不使用界面上舍入过的结果。工具返回两套坐标的保守净壁下界和离线预览，不改变工程。现有 `closed_profile` 自动补偿先走两孔、再走外形，各层保留四真弧；毛坯检查框须容纳外形的全部补偿刀心。不会保存工序也不会导出设备文件，`machine_acceptance="not_assessed"`。

## 独立样件

毫米 R12 的 100×60 mm 板为 R10，两个 Ø4 孔在 (7, 6) 与 (90, 50)。第一个孔到左下圆角的圆心 (10, 10) 距 5 mm，净壁 = 10−5−2 = 3 mm，恰好符合。只改 X 到 6.75 时实际不足 3 mm，虽然未倒角外框还会误判合格；7.25 时真实通过。采用工件原点 (10, 5)，用 Ø2 刀具做离线轮廓：孔的刀心半径 R1，外形仍为四段 90° 真弧、半径 R11。层深 −1、−2、−2.5 mm，外形刀心范围 [−11, −6, 91, 56]，毛坯刚好容纳才通过。较大的刀径使孔补偿退化或任何输入失败，都无部分预览。

## 与主线验收对照

- **001**：`test_hand_authored_r12_corner_truth_hole_order_and_readonly` 独立核对分层、两个圆孔和四真弧弦长/角度；`test_far_origin_keeps_exact_geometry_but_rejects_rounded_hole_coordinate` 抓住坐标丢位。
- **002**：同一 R12 用例比较两套坐标、有限角区和侧边，毛坯恰好容纳和内缩一 ULP。无新增 ROI、跨图或异步界面。
- **003 / 006**：本项不是矩形口袋，两个圆孔都必选。重复、非圆或两孔净壁不足整份拒绝；保留 `test_inspection_reports_zero_one_and_multiple_islands`。
- **004**：不改界面与悬停，保留 `test_top_command_tabs_open_on_hover_and_share_original_actions`。Windows 通过真实桌面进程 MCP stdio 的 `test_rounded_board_preview_through_desktop_stdio`，不当作原生人工。
- **005**：`test_inside_or_outside_arc_by_ulp_winding_and_true_tangency` 跨刚合格和刚不合格，不只看外接框；移动圆孔后旧版本拒绝，两孔距离和下限需独立核对。
- **007**：圆孔刀路是既有闭环轮廓模式，不是等直径钻孔投影；保留 `test_work_origin_rounding_cannot_merge_targets_or_hide_projection_overhang`。
- **008 / 009**：不新增保存/排序或圆形口袋。保留 `test_stale_desktop_order_blocks_confirmation_until_reopened`、`test_desktop_distinguishes_saved_operations_with_the_same_id_prefix`、`test_small_stepover_cannot_round_up_or_collapse_rows`、`test_chords_must_remain_inside_in_work_and_drawing_coordinates` 和 `test_stock_limits_use_radius_even_when_bounds_round_to_the_wall`。

复跑见 [台账 139](jdpaint-test-ledger.md)。这是二维离线试样，不能据此证明 JDPaint 原版、控制器或真实木料加工。
