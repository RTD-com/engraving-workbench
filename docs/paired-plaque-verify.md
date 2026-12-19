# 只读复核已归档的双木牌清单（137）

使用 `verify_saved_paired_plaque_check` 区分两件事：文件是否与保存时的原件一致，以及文件里的层表是否真的与当前 CAD 和原配方一致。仅知道文件能打开、散列相符或终深相同，都不算复核成功。

| 参数 | 含义 |
|---|---|
| `document_id`、`expected_revision` | 当前打开的、由原配方绑定的原生 CAD 工程和修订。重开后取新值。 |
| `path`、`expected_sha256` | 136 的顶层 `.paired-plaque-check.json` 文件名及归档时记录的清单 SHA-256。 |
| `recipe_path`、`expected_recipe_sha256` | 132 的顶层 `.paired-plaque-setup.json` 文件名及原配方 SHA-256。 |

两个摘要各用自己的可信记录，不用疑似被替换的文件即时算出一个新摘要来替代。先按原始文件字节核对摘要，只接受非链接的有界普通文件和严格 v1 JSON。清单对象不能有重复键、未声明字段或非有限数字。校验重新识别两件各自的角色与原图形，复算原点、毛坯和刀径，逐阶段比对所有层的 Z、路径数和刀心包络。十进制数值精确比较，不先转成浮点再容许错误舍入。

成功只返回两个摘要、匹配标识及每件各阶段核对过的层数。不返回路径、坐标序列、动作或控制器字段；不改图、不补写清单。问题会尽量定位到具体工件、阶段、层和字段，例如「工件 2『B 木牌』 / 阶段 2 / 第 1 层 / z_mm」。两文件和当前工程在结束前重新检查，任一不符没有部分成功。状态不是实机验收。

## 独立样件与验收门槛

- 以手写毫米 R12 分层样件和[136 手算真值](paired-plaque-check.md)复测。B 刻纹弧顶 Y=10，端点仅 Y=6。B 的合法配方首层 −0.75 与另一合法配方首层 −0.9 的末层同为 −2.25；即使重新签出含错层的清单摘要，仍应停在第 2 件、第 2 阶段、第 1 层。
- **001**：`test_known_sha_wrong_first_layer_and_exact_arc_bounds_are_located` 核验独立样件弧顶、两原点和全深度；远偏移近边界另保留 `test_boundary_remote_origin_cannot_mask_second_plaque_gap`。没有新增缩窗。
- **002**：`test_decimal_rounding_duplicate_keys_links_and_bounded_file` 拒绝能被浮点吞掉的错数、重复字段和过长输入；不新增轨迹、空移、大图 ROI 或等待。
- **003 / 006**：同一独立样件测试确保反序、错角色和缺层可定位；不改变矩形岛预检，保留 `test_inspection_reports_zero_one_and_multiple_islands`。
- **004**：不改控件或悬停逻辑，保留 `test_top_command_tabs_open_on_hover_and_share_original_actions`。真实 Windows 桌面进程通过 `test_paired_plaque_verify_through_desktop_stdio` 联测，不称人工桌面验证。
- **005**：`test_both_snapshots_and_the_project_are_rechecked_before_success` 覆盖第二次校验前文件改动、同字节换路径、改图和另存项目；保留 `test_rejects_narrow_island_gap_hidden_by_work_origin_rounding`。
- **007**：未改钻孔/投影；保留 `test_work_origin_rounding_cannot_merge_targets_or_hide_projection_overhang` 和 `test_saved_drill_preview_labels_the_green_circles_as_projections`。清单不包含扫掠体积或机床可接受的尺寸声明。

单独的定向及 Windows 命令见[测试台账 137](jdpaint-test-ledger.md)。没有原版、机床、实件或安装包验证。
