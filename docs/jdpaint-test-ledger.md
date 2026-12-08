# JDPaint 复刻：按提交顺序执行的测试清单

这是 [Codex 回归交接](jdpaint-codex-handoff.md) 的执行清单。每完成一个核心功能，提交并推送一次：功能代码、自动化用例和下一条清单同批提交，不把数个核心功能压在一起。已推送历史不重写。已有提交直接用表中哈希；新条目的「同批提交」用 `git log -1 --format=%H --grep='<功能标题>'` 定位，避免在提交内部引用自身哈希。仅开发自测，不代替用户安排的 Windows 真实回归或原版对照。

## 测试准备

使用独立测试工作区，先安装当前 checkout 的锁定依赖和项目。以下是仓库根目录 PowerShell 命令，测试模块不需要打包：

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'tests')
$env:QT_QPA_PLATFORM = 'offscreen'
$py = '.\.venv\Scripts\python.exe'
```

从最新草稿分支头按编号依次跑。失败就记录编号、SHA、入口、预期、实际、日志，再检出该条提交复跑以区分首次引入还是后续回归。失败项不能自动判通过；不依赖该项的后续行继续执行，并单独标结果。逐项过后在最新分支跑完整回归，再到原版和有真实窗口的 Windows 做对应的验收。

| 顺序 | 核心功能和首个提交 | 执行 | 成功标准 |
|---|---|---|---|
| 001 | 二维轮廓与 AI 调用 · `bfc00c24afb56db7fc5b27649f801e91787f8ee4` | `& $py -m unittest -v test_cam.CamTests` | 四孔板外刀心 104×64 mm，孔刀心直径 6 mm；孔优先、三层深度；非法轮廓无写入，CLI/MCP、保存重开、撤销及过期均有覆盖。 |
| 002 | 矩形加单圆岛 · `3ce1b0af845f250935f7c29ffef2e6b638dc9e08` | `& $py -m unittest -v test_pocket.PocketTests.test_independent_minimum_distance_and_noncutting_transfers test_pocket.PocketTests.test_offset_origin_persists_and_move_marks_old_preview_stale` | 穿过岛的扫描行断开；切削段不侵入保护圆，跨段仅在预览安全平面，移动岛后工序标过期。 |
| 003 | 无岛矩形 · `c70a7e05575a6992f1393f5134e0cd55c88d72d8` | `& $py -m unittest -v test_pocket.PocketTests.test_plain_rectangle_cli_round_trip_and_clearance` | 仅选外框可整行扫描；满足边界内缩、步距、换向，CLI 不改工程，保存重开所得刀路一致。 |
| 004 | 回归测试稳定性修订 · `bf873f01869a3c6ed474609174d57393d39c01a0` | `& $py -m unittest -v test_desktop.DesktopTests.test_top_command_tabs_open_on_hover_and_share_original_actions test_trace_desktop.TraceDesktopTests.test_large_scan_stays_available_for_selecting_a_region` | 两菜单均实际展开并可关闭，大图 ROI 仍能进 review 并保留闭合轮廓；真实鼠标行为单独实测。 |
| 005 | 矩形多圆岛 · `fa3dbbcb8e7fe97067c73aa3feb9b3c9f0b94b15` | `& $py -m unittest -v test_pocket.PocketTests.test_two_islands_split_the_same_scan_and_reload test_pocket.PocketTests.test_denies_multi_island_tangency_and_narrow_clearance test_pocket.PocketTests.test_mcp_schema_and_desktop_render_share_raster_geometry` | 双岛穿越行拆三段，保留余量，拒绝过窄或越界；桌面与 MCP 结果一致，重开保留预览。 |
| 006 | 口袋 AI 预检 · 同批提交 `fix: inspect all pocket islands`（前置 005） | `& $py -m unittest -v test_pocket.PocketTests.test_inspection_reports_zero_one_and_multiple_islands` | 60×40 矩形选 0、1、2 圆岛，外框在前、岛按 ID 排序且不写工程；只选圆岛返回 POCKET_SELECTION。开发自测见本批，Windows 与原版待验。 |
| 007 | 等直径离线钻孔 · 同批提交 `feat: preview fixed diameter drilling`（前置 001、006） | `& $py -m unittest -v test_drill.DrillTests` | Ø4 两孔，工件原点 (10,5)，深度 2.5 mm、分层上限 1 mm。工作坐标 (10,10)/(35,20)，三深度、竖直预览且重开可读；非圆、圆心重复、径不符或投影越界拒绝。人工打开加工面板确认绿圈为投影；Windows、原版待验。 |
| 008 | 保存工序显式排序 · 同批提交 `feat: reorder saved CAM operations`（前置 001、007） | `& $py -m unittest -v test_cam_order.CamOrderTests` | 保存三条离线走线工序，调顺序只增一次版本、刀路不变、可撤销重做及重开；重复、遗漏或过期版本拒绝。桌面上移/下移后取消不改工程，确定后与 MCP 列表同序。Windows、原版待验。 |
| 009 | 圆形外框无岛口袋 · 同批提交 `feat: preview single round pockets`（前置 003、005） | `& $py -m unittest -v test_round_pocket.RoundPocketTests` | Ø20 圆、Ø4 刀具、3 mm 最大步距产生六条往返弦线，端点距圆心小于 8 mm；CLI、MCP、桌面一致并可回读。人工切到「圆形口袋：无岛」核对六行；多选、刀径过大和超毛坯拒绝，真实 Windows 与原版待验。 |
| 010 | 同心圆环口袋 · 同批提交 `feat: preview concentric annular pockets`（前置 005、009） | `& $py -m unittest -v test_annular_pocket.AnnularPocketTests` | Ø24 外圆、Ø8 同心岛、Ø4 刀具、3 mm 最大步距：七行，中间五行被拆成两段；各切削段距圆心大于 6 mm、端点小于 10 mm。人工选择「圆环口袋：同心圆」检查中间断开；偏心、余量不足和超毛坯拒绝，Windows、原版待验。 |
| 011 | 凸直边无岛口袋 · 同批提交 `feat: preview convex polygon pockets`（前置 003、009） | `& $py -m unittest -v test_convex_pocket.ConvexPocketTests` | 三角形 (10,10)/(50,10)/(20,40) 和旋转矩形，Ø4 刀具、最大步距 3 mm。所有刀心端点离每条边至少 2 mm，重开及三入口结果一致；凹形、自交、弧段、塌缩、越界拒绝。人工选「凸多边形口袋：无岛」复核斜边内缩；Windows、原版待验。 |
| 012 | 删除保存的离线工序 · 同批提交 `feat: delete saved CAM operations`（前置 001、008） | `& $py -m unittest -v test_cam_delete.CamDeleteTests` | 三条自制走线工序重排后删中间一条，其他工序顺序和刀路及图形不变，可撤销/重做及重开。人工在「加工」选删除，默认取消不写；完整 ID 才能通过 MCP，过期版本拒绝。Windows、原版待验。 |
| 013 | 原位重算过期离线工序 · 同批提交 `feat: refresh stale CAM operations`（前置 001、008） | `& $py -m unittest -v test_cam_refresh.CamRefreshTests` | 三条走线加目标线 (20,5)–(20,30)，Ø4、深 2 mm、每层 1 mm；目标线右移 3 mm 后预览起点 (23,5)，预览不写，确认后原 ID、位置、参数和创建请求重试保留。桌面在「查看保存的工序」重算后检查叠图，再点确认；验证撤销/重做与重开。错误令牌、跨工序、过期版本、超范围和缺失几何均拒绝。开发自测通过；Windows、原版待验。 |
| 014 | 圆形外框加单个偏心圆岛 · 同批提交 `feat: preview eccentric circular island pockets`（前置 009、010、013） | `& $py -m unittest -v test_eccentric_pocket.EccentricPocketTests test_round_pocket.RoundPocketTests test_annular_pocket.AnnularPocketTests` | 外圆 (30,20) Ø28、岛 (34,23) Ø6，Ø4 刀具、最大步距 3 mm、原点 (10,−5)：八行，第 4–7 行各断为两段，端点距外圆心小于 12 mm，整段距岛心大于 5 mm，跨岛为空移。桌面选「圆形口袋：偏心圆岛」核对偏移方向与断行；预检、CLI、MCP、重开结果一致。相切、交叉、补偿后通道不足、超毛坯拒绝。同心和无岛原样件不变；开发自测通过，Windows、原版待验。 |
| 015 | 单行文字直排：附加字距及基线对齐 · 同批提交 `feat: lay out straight text outlines`（前置：既有文字轮廓 DRAW-10） | `& $py -m unittest -v test_text_layout.TextLayoutTests test_drawing_data.GlyphOutlineTests` | 自制 HH，字高 20 mm、锚点 (100,30)、附加字距 2.5 mm：相较零附加字距，图形总宽增加约 2.5 mm；居中/右对齐按字体排版宽度左移半宽/全宽，Y 不变。人工打开「绘制 → 文字转轮廓」，切三种基线对齐并预览；确认才写，撤销和重开轮廓一致，OO 的两个内孔保留；负字距和过期版本拒绝。开发自测通过，Windows、原版待验。 |
| 016 | 单圆弧布字 · 同批提交 `feat: lay out text along one circular arc`（前置 015、DRAW-10） | `& $py -m unittest -v test_arc_text.ArcTextTests test_text_layout.TextLayoutTests` | 半径 40 mm 的 90° 圆弧，字高 10 mm，HH 字距 2.5 mm。比较起点、居中、终点的弧长与各字局部切线；O 保留内孔，反向不镜像。人工选圆弧，打开「沿圆弧布字」，预览正反向，取消不写，确认只新增轮廓；撤销及重开一致。半径 2 mm 的四分之一弧、整圆或过期版本拒绝。开发自测通过；Windows、原版待验。 |
| 017 | 灰度 PNG 高度场预览 · 同批提交 `feat: preview grayscale relief heightfields`（前置：TRACE-06、TRACE-07 的首个离线切片，无提交依赖） | `& $py -m unittest -v test_relief.ReliefTests` | 自制 3×2 像素灰度 PNG：上行 0/128/255，下行 255/64/16；宽 40、高 20 mm、Z −1 至 3 mm。像素落在边界节点，左上 (0,20,−1)，右上 (40,20,3)，左下 (0,0,3)，中灰 128 对应约 1.007843 mm。人工「加工 → 灰度浮雕高度预览」核对四角与上下方向；透明、非 8 位灰度、损坏或超限拒绝，桌面和 MCP 均不写工程。开发自测通过；Windows、原版待验。 |
| 018 | 灰度浮雕直线剖面 · 同批提交 `feat: sample grayscale relief sections`（前置 017；TRACE-11 部分范围） | `& $py -m unittest -v test_relief_section.ReliefSectionTests test_relief.ReliefTests` | 自制 2×2 PNG，上行 0/255、下行 128/64，宽 40、高 20 mm、Z 0–255 mm。由 (0,20) 至 (40,0) 取 5 点，Z 应为 0、75.8125、111.75、107.8125、64 mm；反向顺序相反，距离仍从零开始。人工在「加工 → 灰度浮雕剖面」核对曲线和两端读数，改坐标会清掉旧图。越界、重合、非法样本数拒绝，不写工程。开发自测通过，真实 Windows 与原版待验。 |
| 019 | 灰度浮雕开放表面 OBJ · 同批提交 `feat: export grayscale relief mesh OBJ`（前置 017；TRACE-12 部分范围） | `& $py -m unittest -v test_relief_obj.ReliefObjTests test_relief_section.ReliefSectionTests test_relief.ReliefTests` | 2×2（0/255、128/64）与 3×2（0/128/255、255/64/16），40×20 mm、Z 0–255 mm。分别 4/6 顶点与 2/4 面，左上 (0,20,0)，从 +Z 看逆时针，四周开放。人工在「加工 → 灰度浮雕导出 OBJ」输出到支持硬链接的目录，用通用查看器核对方向、开口与三角面；同名拒绝，不改工程。MCP 越界拒绝；导出失败不留下目标半文件。开发自测通过，真实 Windows 与原版待验。 |
| 020 | 灰度浮雕封底及侧壁 · 同批提交 `feat: seal relief OBJ with an optional base`（前置 019） | `& $py -m unittest -v test_relief_solid.ReliefSolidTests test_relief_obj.ReliefObjTests` | 3×3 灰度 PNG（20/30/40、10/20/30、0/10/20），40×20 mm、Z 0–255 mm、底面 −2 mm：18 顶点、32 面、每边双面反向，法线朝外，体积 17600 mm³。人工填 −2 后检查底面及垂直壁；留空仍开放。相切、近零厚度、越界或同名拒绝，不改工程。开发自测通过，真实 Windows 与原版待验。 |
| 021 | 灰度浮雕网格量测 · 同批提交 `feat: measure relief mesh area and volume`（前置 019、020） | `& $py -m unittest -v test_relief_measure.ReliefMeasureTests test_relief_solid.ReliefSolidTests test_relief_obj.ReliefObjTests` | 自制 40×20 mm 的 2×2 灰度 PNG（0/0、0/60），Z 0–255 mm，底面 −2 mm：上表面积 400×(√3.25+√10) mm²，体积 17600 mm³，与实际 OBJ 积分一致；另核对平顶及斜面。人工「加工 → 灰度浮雕网格量测」填底面读出体积，清空应显示无体积；越界或非法底面拒绝，无文件/工程写入。开发自测通过，真实 Windows 与原版待验。 |
| 022 | 灰度浮雕区域裁剪 · 同批提交 `feat: crop grayscale relief PNG by pixel bounds`（前置 017、019） | `& $py -m unittest -v test_relief_crop.ReliefCropTests test_relief_obj.ReliefObjTests test_relief.ReliefTests` | 自制 5×3 灰度图（0–4、10–14、20/21/22/23/255），左列 2、顶行 1、宽 3、高 2：新 PNG 回读为 12/13/14、22/23/255。人工在「加工 → 灰度浮雕裁剪 PNG」导出，再以 20×10 mm、Z 0–255 mm 预览核对四角；全图裁剪不失真，越界、过小、同名及发布失败不写坏原图或工程。开发自测通过，真实 Windows 与原版待验。 |
| 023 | 浮雕单层等高线预览 · 同批提交 `feat: preview relief level segments`（前置 019、021） | `& $py -m unittest -v test_relief_level.ReliefLevelTests test_relief_measure.ReliefMeasureTests` | 40×20 mm、2×2 灰度图（0/100、0/100）在 Z=50 时为 X=20 的两段，Y=0/10/20；非共面样件（0/0、0/60）在 Z=30 于 (20,10) 转折。人工在「加工 → 灰度浮雕等高线」核对俯视图，改 Z 清空旧图；全平只见外边界、共享边只出一次、单点省略，越界路径与超 4096 段拒绝。开发自测通过，真实 Windows 与原版待验。 |
| 024 | 等高线段拼接 · 同批提交 `feat: stitch relief level paths`（前置 023） | `& $py -m unittest -v test_relief_level_paths.ReliefLevelPathTests test_relief_level.ReliefLevelTests` | 40×20 mm 斜坡 Z=50：两段拼成 X=20、Y=0/10/20 一条开放折线；全平四边形成闭环；3×3 样件（0/100/0、0/50/0、0/100/0）中心 (20,10) 为四分岔，不猜走向。人工勾选「拼接线段，标出分岔」看橙点和计数；近点不吸附、每段只用一次、超段数拒绝，不改工程。开发自测通过，真实 Windows 与原版待验。 |
| 025 | 浮雕等高线导出二维 DXF · 同批提交 `feat: export relief level paths as R12 DXF`（前置 024） | `& $py -m unittest -v test_relief_level_dxf.ReliefLevelDxfTests test_relief_level_paths.ReliefLevelPathTests` | 40×20 mm 斜坡 Z=50 导出为 X=20、Y=0/10/20 的开放折线；全平 Z=25 导出闭合矩形、不重复首点。人工在等高线窗口点「导出二维 DXF」，按毫米读回，XY 保持原坐标且所有 DXF 顶点 Z=0。无交线、分岔、同名和项目外路径拒绝。不改工程。开发自测通过，真实 Windows 与原版待验。 |
| 026 | 多高度等高线预览 · 同批提交 `feat: preview multiple relief contour levels`（前置 024） | `& $py -m unittest -v test_relief_batch.ReliefBatchTests test_relief_level_paths.ReliefLevelPathTests` | 40×20 mm 斜坡（0/100、0/100）输入 Z=75、125、25，三层顺序不变，分别为 X=30、空、X=10；各层与单层结果一致。人工用下拉框切换，修改输入清除旧图；重复、非法高度及合计超 4096 段整次拒绝，不写工程。开发自测通过，真实 Windows 与原版待验。 |

每个新增项写明：前置编号、最小复现样件与参数、自动化命令、人工验收动作（如适用）、一个失败用例、预期输出和验证状态。开发自测、Windows、原版对照标记分开。不要把虚拟刀路的测试结果用于真实设备。
