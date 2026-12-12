# 桌面双木牌配方审图（134）

1. 在工作台打开原来的 CAD 工程。进入「加工 → 双木牌配方审图…」。
2. 点「选配方…」，选择当前工作区顶层已保存的配方。把保存时留下的可信 SHA-256 粘贴到输入框，点「核验配方」。应用不会替陌生文件现算摘要并当作原来的记录。
3. 按屏幕上的两件名称，分别选刻纹和孔与外形的深度，再点「生成审图」。进入“四格审图”页，狭窄窗口可滚动。四格同尺度，保留各自的原点、毛坯和实际 Z；不把两件绘成连通刀路。

此入口复用 [132 的配方核验](paired-plaque-setup.md) 和 [133 的同尺度 SVG](paired-plaque-review.md)，交给 Qt 桌面渲染，不启动浏览器。选择文件取消时原来有效的审图仍可看；改配方、摘要或深度后旧图立即撤下。改图、隐藏指定图层、工程重新打开、另存换名或配方文件变动须重新核验。只变画布选区不撤下有效审图。关闭此窗后再开，从空白开始。没有另存、写工序、控制器文件或设备操作。

## 回归与样件

- **001、002**：`test_menu_renders_exact_four_panels_at_wide_and_narrow_sizes`。独立 R12 两件原点 (10,−5)/(165,−3)，同一 5.76 SVG 单位/mm，分别显示 A −0.5/−2、B −0.25/−2.25。实际送往 Qt 的 SVG 核原刻线端点、真弧方向、孔圆心和统一尺度；在 920×710、405×330 桌面尺寸观察四格状态，不以两个入口的代码相同替代独立几何。复跑 132 远原点阈值与 133 超小投影/读时改写。
- **003、006**：深度控件只在两件核验后提供，四项需明确选择；未选、错摘要、无可用角色不显示半张。无岛/多岛加工预检不属于此入口，保持既有测试。
- **004**：`test_depth_cancel_bad_digest_file_watcher_and_reopen_clear_stale_sheet`。等 Qt 可观察状态，普通等待上限 3 秒，含真实文件变化通知。取消、重开、换层或换深度都有明确状态；保留顶部 hover、离开和重进测试。这里是 Windows 自动 Qt 离屏，不声称原生鼠标实操。
- **005、007**：`test_second_plaque_mismatch_and_during_compute_parameter_race_show_no_partial_result`。B 只移动内线 0.25 mm、外框不变也得整张拒绝，参数改回不复活旧图。保留 005 窄缝和 007 钻孔远原点门槛；不新增任何刀路算法。
- 真实 MCP stdio 回归保留 `test_paired_plaque_review_through_desktop_stdio` 和 `test_paired_plaque_setup_through_desktop_stdio`，与新桌面 UI 各记证据。检查不改原始 DXF、工程、配方或目录；不作为原版、控制器或木料实切验收。

见 [001–007 验收门槛](acceptance-regression-gates.md)及[顺序清单](jdpaint-test-ledger.md)。
