# 桌面复核双木牌交接清单（138）

1. 打开配方原来绑定的 CAD，到「加工 → 复核双木牌交接清单…」。
2. 分别从工作区顶层选之前保存的 `.paired-plaque-check.json` 清单与 `.paired-plaque-setup.json` 原配方。
3. 分别填保存或接收时记录的原可信 SHA-256，点「复核两件」。界面不会重新计算并替你填入可信摘要；换文件也要重新填写对应摘要。
4. 通过会显示工件名和各自「刻纹」「孔与外形」复核过几层，以及「未做实机验证」。未通过显示实际失败的位置，例如第 2 件、第 2 阶段、第 1 层的 `z_mm` 不符；不显示另一件的部分成功。

桌面直接调用[137 只读复核](paired-plaque-verify.md)，不另算图形或放松复核。退出文件选择、只改变选区不会清掉有效的结果；改变图形、换工程、修改任一文件或摘要，均清除旧显示。复核时改摘要再改回、改图再撤销，或即刻用相同字节替换文件，不能沿用本次结果。在小窗口中可上下滚动。仅供离线交接复核，不改 CAD、配方、清单或工序，不输出设备文件。

## 定向与验收门槛

- **001**：`test_real_cam_menu_two_explicit_hashes_and_results_at_wide_and_narrow_sizes` 从独立 R12 重开工程，以真实加工菜单和 Qt 按键分别输入原摘要。在 920×690、405×350 均包含两件各自刻纹 1 层、孔与外形 3 层。独立弧顶与两坐标系仍由 `test_known_sha_wrong_first_layer_and_exact_arc_bounds_are_located` 和 `test_boundary_remote_origin_cannot_mask_second_plaque_gap` 保证。
- **002**：文件选择和 watcher 等待有 3 秒截止，检查实际状态。大图 ROI/空移不受这个入口变动，保留 `test_large_scan_stays_available_for_selecting_a_region`。
- **003 / 006**：`test_reject_bad_hash_outside_and_same_final_depth_with_exact_error_location` 验证 B 首层 −0.75 和 −0.9 不同、但终深同为 −2.25 时，拒绝全部；检查错清单摘要、错配方摘要和非顶层选择。不改矩形岛检查，保留 `test_inspection_reports_zero_one_and_multiple_islands`。
- **004**：实际加工 QAction 打开/重开、鼠标点击 Qt 复核按钮、取消选取、点击画布选区后结果仍有效；继续保留 `test_top_command_tabs_open_on_hover_and_share_original_actions`。自动离屏测试不等同人工实机点击。
- **005**：`test_both_file_watches_and_cad_or_input_races_clear_old_success` 检查两个文件的独立 watcher、重开、同字节替换、改图、改两份摘要再复原均清掉成功数据。保留 `test_rejects_narrow_island_gap_hidden_by_work_origin_rounding`。
- **007**：不新增钻孔投影或坐标变换；保留 `test_work_origin_rounding_cannot_merge_targets_or_hide_projection_overhang` 和 `test_saved_drill_preview_labels_the_green_circles_as_projections`。MCP 继续真实桌面 stdio，界面不把离线通过当作机器放行。

复跑命令见[台账 138](jdpaint-test-ledger.md)。未与第三方原版、控制器或实际切削做人工对比。
