# 双木牌全部分层离线验收清单（136）

135 可创建配方，134 可逐层审图。136 新增独立的 `save_paired_plaque_check`：从可信配方复算两件，把每一层都归档，而不是只记四格审图选中的深度。用它逐项比较层表和范围，不用它驱动机器。

## 调用与文件

1. 在同一工作区打开配方绑定的原生 `.cad.json`，取当前 `document_id` 和 `revision`。
2. 提供原配方的顶层文件名 `path`、保存时记录的 `expected_sha256` 和当前 `expected_revision`。
3. 显式指定一个未占用的顶层 `output_path`，如 `复核.paired-plaque-check.json`。返回文件名、字节数、归档 SHA-256 和来源配方 SHA-256；不覆盖已有文件。

清单为确定性的 UTF-8 JSON（版本 1，上限 64 KiB）。保持原配方两件的顺序。每件记录标签、实际图层名、自身原点和工件毫米毛坯；每阶段记录刀径和全部有序层。每层有 `z_mm`、`cut_path_count` 和 `centerline_bounds_mm`（左、下、右、上），范围是该层切削刀心的整体 XY 外接框，不是毛坯范围、扫掠面积或孔坐标清单。储存的是统计，不含单独路径、顺序动作、设备字段或跨件移动；`machine_acceptance` 固定为 `not_assessed`。原配方、CAD 和工序不写入。不含桌面新入口。

输出临时文件读回哈希后，在原子创建前再次检查原配方快照、当前工程路径、图形及修订。任何一件不符、来源在读写期间变化、目标已有、链接或错误命名、字节超限都未保存归档；不留下第一件的半份结果。

## 独立样件与门槛

`test_archive_all_levels_independent_bounds_and_same_terminal_depth` 从独立毫米 R12 读入两件，重开原生 CAD，以普通 JSON 读回校验严格字段、原文件、每层数据与归档散列；真值不调用生产几何函数。

| 工件 | 原点 | 刻纹：两条，Z / 范围 | 孔和外形：三条，Z / 范围 |
|---|---|---|---|
| A | (10, −5) | −0.5 / [24, 8, 36, 15] | −1、−2、−2.5 / [−2, −2, 62, 22] |
| B | (165, −3) | −0.25 / [29, 3, 41, 10] | −0.75、−1.5、−2.25 / [3, −4, 67, 20] |

B 构造令直线低于 R4 半圆；弧端 Y=6，弧顶 Y=10，端点的包络会漏掉 4 mm。倒序另存并改 B 首层为 −0.9（末层仍 −2.25），原点与分层不能串件。只改 B 横线，合法图形仍拒绝旧配方。自动化入口见[台账 136](jdpaint-test-ledger.md)。

- **001**：`test_archive_all_levels_independent_bounds_and_same_terminal_depth` 独立核对真弧极值、两套原点与全部 Z；远原点边界保留 `test_boundary_remote_origin_cannot_mask_second_plaque_gap`；不新增缩窗或动画。
- **002**：`test_max_bytes_exact_link_rejection_and_temporary_readback` 精确上限和少一字节，破坏临时内容必失败；不做新轨迹、异步 ROI 或空移。
- **003 / 006**：按显式工件顺序，各自四个角色；第二件无效没有部分归档。不改变矩形岛配置，保留 `test_inspection_reports_zero_one_and_multiple_islands`。
- **004**：无新增控件，保留 `test_top_command_tabs_open_on_hover_and_share_original_actions` 和 135 桌面菜单回归。真实 Windows 桌面进程的 stdio 独立联测 `test_paired_plaque_check_through_desktop_stdio`，不是人工系统鼠标验收。
- **005**：新增 `test_recipe_revision_and_save_as_changes_during_temporary_verification_leave_no_output` 核对写入中失效，继续保留 `test_rejects_narrow_island_gap_hidden_by_work_origin_rounding`。
- **007**：未修改钻孔投影；保留 `test_work_origin_rounding_cannot_merge_targets_or_hide_projection_overhang` / `test_saved_drill_preview_labels_the_green_circles_as_projections`。归档明确标成刀心范围而非物理尺寸。

只有离线自测和 Windows 自动联测。未做原版实机对照、原生人工操作或切削测试，不可用于真实设备。
