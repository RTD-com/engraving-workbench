# 双木牌配方的四格离线审图（133）

一张 SVG，按配方顺序排两行。每行左格是刻纹，右格是两孔与外形。四格的毫米比例一致，但每件显示自己的原点、毛坯和所选 Z 深度；两件不相接，不生成跨件路径。毛坯大的一件不会把另一件单独放大。绿色实线是离线预览刀心，紫色虚线是当件的空移，不是设备程序。

1. 按 [132 配方用法](paired-plaque-setup.md)保存两件，并保留可信的 `recipe_sha256`。重开同一工程后通过 `get_document` 读取当前 ID 和版本。
2. 内部命令与 MCP 均用 `render_paired_plaque_setup_review`，传 `path`、`expected_sha256`、`document_id`、`expected_revision` 以及两件的 `selections`。例如：

   ```json
   [
     {"label":"A 木牌","engraving_level_index":0,"profile_level_index":1},
     {"label":"B 木牌","engraving_level_index":0,"profile_level_index":2}
   ]
   ```

   两个索引都从 0 起，名称须和配方完全一致。反转选择行不会交换深度，只有配方本身的工件顺序决定上下两行。结果的每件每格都有实际 `z_mm`，`pixels_per_mm` 是 **SVG 内部单位**与毫米的关系，不是屏幕或打印尺。
3. 命令只返回 `svg` 文本与概要，不写 SVG、配方、CAD 或工序。文件摘要或原图不符、任一深度越界、比例下无法分辨线形、渲染期间文件变化或 SVG 超过 64 KiB，均拒绝整张。

## 测试与验收门槛

- **001、002**：`test_same_scale_svg_independent_coordinates_and_reversed_jobs`，真实桌面桥接 `test_paired_plaque_review_through_desktop_stdio`。独立毫米 R12 两件，比对 SVG 坐标反算、R4 上半圆起终点及方向、两孔和两段真半圆外形，不只对比相同代码的两个入口。手算 A/B 毛坯 70/75 mm，四格 5.76 SVG 单位/mm；左格分别 −0.5/−0.25，右格分别 −2/−2.25 mm。各件空移落在自己的毛坯，整图没有跨件连接。
- **003、006**：`test_strict_tool_has_no_output_path_or_guessed_depth`。只接受恰好两件、实名和各两项深度；一件/三件、不存在的深度或写入参数不可替代。错文件及第二件细改不返回半张。无岛/多岛口袋继续走已有预检回归。
- **001、005**：`test_tiny_projection_output_cap_and_file_rewrite_reject_whole_svg`，对比名义比例与超宽毛坯缩至不可分辨，体积上限恰等与差 1 字节；复用 132 原图及远原点净距检验，不放宽浮点几何。检查原文件不变、渲染期间变化不泄出结果，XML 名称按纯文本转义。
- **004、007**：不新增 Qt 悬停或钻孔算法；原菜单、钻孔远原点和重开投影保留。Windows 桌面 stdio 是自动联测，不当作人工鼠标、原版或设备验收。仅供离线审图。

见[验收门槛](acceptance-regression-gates.md)与[顺序清单](jdpaint-test-ledger.md)。本项不产生控制器文件、不发布、不上机。
