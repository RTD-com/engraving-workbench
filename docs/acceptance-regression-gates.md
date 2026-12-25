# 主线 001–016 验收教训与后续回归

记录的是合并提交相对其第一父提交的实际改动，不把最初开发功能、后来补的断言和 PR 描述中的人工复核混为一谈。新功能按下方门槛设计测试，同时保留旧用例。发现同类错误时修实现并加针对性回归，不降低精度或放宽成功条件让测试变绿。

| 主线验收 | 实际新增或加强的测试 | 后续应用 |
|---|---|---|
| [001 / PR #4](https://github.com/RTD-com/engraving-workbench/pull/4)，`fdddfe8` | 远原点会压扁圆弧、折叠直线或让坐标不可表示，必须明确拒绝，不许改工程。整周 DXF ARC 的进退点要对着真实起点。最小化/恢复保留有效预览，改图清空旧叠图与深度并禁用保存。工具栏离屏测试改真实 Qt 进入事件和有截止时间的等待。 | 坐标变换同时测普通、远偏移、临界退化；对弧独立断言起点、方向和连续性。UI 区分仅隐藏窗口与数据真正失效。 |
| [002 / PR #5](https://github.com/RTD-com/engraving-workbench/pull/5)，`cc76f28` | 单圆岛扫描断段、跨岛只空移；两套坐标分别核对外壁、岛、步距与原端点，大坐标、小步距和往返舍入不能漏判。保存重开、移岛过期及入口一致性。**大图 ROI 的等待修订也在这里合入**：普通 3 秒，仅大图解码和 ROI 审核 15 秒，等待目标状态仍必须得到一条闭合轮廓，失败、取消、过期立即失败。 | 核对有限线段和最危险处，不用外接框或端点代替全段余量；仅为具体慢操作调整有截止的等待，不削弱结果检查。 |
| [003 / PR #6](https://github.com/RTD-com/engraving-workbench/pull/6)，`488bbca` | 只选合法矩形外框时，无岛预检只返回外框，且只读。实测 13 条完整扫描线、端点余量、步距、换向和重开一致；区分刀具余量不足与工件坐标塌缩。已支持的单岛不回退。 | 可选项为零不是非法输入；明确测零/一/多个（适用时）和非法选择，对照错误类型、输出和副作用。 |
| [004 / PR #7](https://github.com/RTD-com/engraving-workbench/pull/7)，`be994f8` | 本次实际只改 `tests/test_desktop.py`：两组工具菜单移入启动计时、提前移出立即停计时；再次移入能展开，Escape 可关、键盘入口不依赖悬停。不是本次新改 ROI。 | 事件驱动测试要有取消/离开、重新进入和替代入口；Qt 离屏事件不当作原生系统鼠标验收。 |
| [005 / PR #8](https://github.com/RTD-com/engraving-workbench/pull/8)，`d95f99e` | Ø4 刀具拒绝 3.999999 mm 岛间隙，普通原点和远原点结果一致；最窄点刻意放在扫描行之间。另核双岛跨行拆三段、间隙/相切/越界、只在预览安全面空移和移动后旧工序失效。 | 边界测试包含刚合格、刚不合格和恰好边界；用两坐标系中更严格的结果，不靠恰好采中最近点。 |
| [006 / PR #9](https://github.com/RTD-com/engraving-workbench/pull/9)，`7c6460b` | `test_inspection_reports_zero_one_and_multiple_islands`：外框优先、岛按 ID、只选岛拒绝，全程只读。 | 预检确保稳定身份与合法缺省，不把选区顺序当几何顺序。 |
| [007 / PR #10](https://github.com/RTD-com/engraving-workbench/pull/10)，`b099eeb` | `test_work_origin_rounding_cannot_merge_targets_or_hide_projection_overhang`、`test_saved_drill_preview_labels_the_green_circles_as_projections`：远原点不能隐藏圆心合并、移位、投影吞边或失真；重开仍不能把投影当作切削轨迹。 | 先比较中心至毛坯边而非显示外框；复核工作图和图纸往返、不放宽几何容差，重开标签表意一致。 |
| [008 / PR #11](https://github.com/RTD-com/engraving-workbench/pull/11)，`494dd78` | `test_desktop_distinguishes_saved_operations_with_the_same_id_prefix`、`test_stale_desktop_order_blocks_confirmation_until_reopened`：同前缀的同类工序显示原位次，完整 ID 有工具提示；并发改序后首次确认禁用旧窗口。原序不改 revision 和重做，保存重开仍同几何。 | 用户可辨识标识，不用缩略 ID 提交；确认核当前工程，取消、重复、未知、截短、过期不写。 |
| [009 / PR #12](https://github.com/RTD-com/engraving-workbench/pull/12)，`ce79a85` | `test_small_stepover_cannot_round_up_or_collapse_rows`、`test_chords_must_remain_inside_in_work_and_drawing_coordinates`、`test_stock_limits_use_radius_even_when_bounds_round_to_the_wall`：远原点的扫描行不能重合或超步距，两坐标刀心弦端必须严格内收。防止圆外框真实越界被浮点包围盒舍入隐藏。 | 对每行两端和实际步进分别验证；先比较圆心距毛坯边缘和半径，再画外接框；真正的圆不能用边界看似齐平判定。 |

| [010 / PR #14](https://github.com/RTD-com/engraving-workbench/pull/14) | `test_drawing_rounding_must_not_touch_island` 检查工件刀心弦段回到图纸后是否因舍入贴岛。 | 两坐标系都查全段内外壁余量，使用更严格结果。 |
| [011 / PR #15](https://github.com/RTD-com/engraving-workbench/pull/15) | `test_precision_loss_on_return_to_drawing_is_read_only` 验证凸外框扫行在图纸侧不会丢余量、重行或误保存。 | 核查边与整段距离、实际行距和唯一性；无法表示时只读拒绝。 |
| [012 / PR #16](https://github.com/RTD-com/engraving-workbench/pull/16) | 同前缀工序在列表及确认框用完整 ID 区分，默认取消；截短 ID、旧版本不写。 | 确认框核完整身份；保存重开保留剩余工序和顺序。 |
| [013 / PR #17](https://github.com/RTD-com/engraving-workbench/pull/17)，`e53f3ee` | 再次编辑或隐藏面板立即清除叠图和待确认结果，按钮禁用；令牌不跨工序或版本，原位确认维持 ID、参数、排序和重试。 | S11/S21/S29 的预览都要单测 UI 立刻不可确认和后端拒绝旧版本；区分隐藏拥有者面板与最小化主窗口。 |

| [014 / PR #18](https://github.com/RTD-com/engraving-workbench/pull/18) | `test_work_origin_cannot_shift_only_the_island`：外圆可表示不代表偏心岛可表示；只偏移岛心也必须只读拒绝。扫描方向、实际刀具余量和跨岛空移逐项检查。 | S13/S18 同时核对每个独立基准点、公差与两套坐标，以实际端点和有限线段为准。 |

| [015 / PR #19](https://github.com/RTD-com/engraving-workbench/pull/19) | Windows 离屏未枚举字体时尝试注册已有系统字体；`test_preserves_old_origin_and_aligns_by_typographic_advance` 独立核基线与排版宽度，相同 O 字的孔洞保留。 | 把输入缺失与正确输出分开；旧基线不漂移、预览只读、确认或重开后仍同图。 |

| [016 / PR #20](https://github.com/RTD-com/engraving-workbench/pull/20) | 直排与沿弧测试共用系统字体后备入口。原弧、内孔、正反和起中末对齐均作独立校验，取消、版本过期和非法弧不能写入。 | 信息改变的位置与方向必须单独核对；完整保留原始参考、含孔方向和确认前后状态。 |

| [017 / PR #21](https://github.com/RTD-com/engraving-workbench/pull/21)，`abacc51` | `test_rejects_transparency_depth_malformed_limits_and_escapes` 拒绝损坏附加块校验值，源图与工程不变；`test_mcp_and_desktop_height_preview_match_and_never_edit_project` 使用解析后的工作区路径，比较三列两行的读数与方向。 | 共享灰度 PNG 解码先核每块校验值，Qt 可容忍不代表允许读取；路径别名必须用同一规范形比较。原生 Windows 证据以本地 PR 为准。 |

## 新功能测试门槛

每个新增编号写明下面各项的**测试名称或不适用的理由**，先跑本批定向测试及相关旧回归，再跑全量。仅只读 MCP 功能不必为了检查框补桌面入口，但已有桌面和 MCP 流程都不能退化。

1. **独立真值**：手算或独立输入/读回核对至少一组值；同一算法从两个入口调用只证明入口一致。涉及坐标、圆弧、深度时，独立核对图纸与工件坐标、真实扫角/起点、每层 Z 和必要的有限线段距离。
2. **边界与组合**：临界值、远偏移、小步距、合法缺省、错误类型、重复或反序按功能选取；不要只抽端点或正常大小，刻意构造样点之间的最窄处。
3. **失效与不写入**：改图、改参数、换工程或重开后不能沿用旧结果。检查合理的有效操作保持（例如最小化、不会影响按层预览的选区变化）；拒绝或取消不留部分工序、目标文件或旧叠图。对工作区读写功能复核原文件及允许的输出集合。
4. **交互与异步**：等可观察状态，给出有上限的超时和明确的失败原因；用例检查成功状态，也覆盖离开、取消、重进、过期。人工原生鼠标/键盘检查与自动 Qt 离屏联测分别记。
5. **可复现证据**：记测试对应的草稿 SHA、实际被测提交/树、命令和 GitHub Windows 结果及跳过数，分开写云测、Windows 桌面/MCP、原版对照、实切。失败先复现再修；权限或环境不足记为未验，不当作通过。

### 现有基线复跑

在相同依赖、独立工作区复跑（仓库根目录；变量见[测试台账](jdpaint-test-ledger.md#测试准备)）。这不是替代新功能的独立用例：

```powershell
& $py -m unittest -v test_cam.CamTests test_pocket.PocketTests
& $py -m unittest -v test_desktop.DesktopTests.test_cam_preview_survives_window_minimize_and_restore test_desktop.DesktopTests.test_cam_edit_clears_pending_preview_and_disables_save test_desktop.DesktopTests.test_top_command_tabs_open_on_hover_and_share_original_actions test_trace_desktop.TraceDesktopTests.test_large_scan_stays_available_for_selecting_a_region
& $py -m unittest -v test_bridge.BridgeTests.test_cam_preview_and_commit_over_desktop_stdio
```

第三条用真实桌面桥接；不要用打桩结果替代该条的实测。例：同图双木牌预览应独立算出两件不同原点下的端点和全深度表；反序不串件，第二件无效时不能返回半份；两件各自预览，不能出现跨件空移。
