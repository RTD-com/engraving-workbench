# 二维精雕工作台 · Engraving Workbench

**产品目标**是做一款可独立安装和使用的 Windows 精雕软件。以北京精雕 JDPaint 5.21 为首个对照版本，逐项对齐功能、操作习惯和结果。用户既能在桌面直接操作，也能让 AI 在同一工程中完成任务，逐步预览、确认和撤销。[产品目标与验收方法](docs/product-goal.md)

**当前主线**支持二维绘图与编辑、图片描线、部分 JDP 5.21 二维图形只读迁移、R12 DXF 互通和离线二维加工预览。桌面和 Codex 的本地 MCP 共享工程、选区和撤销历史。原版等价性需逐项实测，当前预览不输出机床程序。

[发布版本](https://github.com/RTD-com/engraving-workbench/releases) · [变更日志](CHANGELOG.md) · [参与开发](CONTRIBUTING.md) · [反馈问题](https://github.com/RTD-com/engraving-workbench/issues)

## 安装与启动

需要 Windows 和 64 位 Python 3.12。下载安装包可从 Releases 获取 Wheel。也可克隆仓库，在仓库根目录用 PowerShell 创建项目环境。

```powershell
py -3.12 -m venv .venv
& '.\.venv\Scripts\python.exe' -m pip install -r requirements.lock
& '.\.venv\Scripts\python.exe' -m pip install --no-deps -e .
& .\start.ps1 -Workspace .
```

安装 Wheel 后可用 `engraving-workbench --workspace .` 启动。源码启动脚本也可接收 `-Drawing` 和 `-SourceUnit mm` 来打开 DXF 或已支持的 JDP。工作区决定 Codex 本地文件命令的范围。

使用滚轮缩放、中键拖动平移、左键点选或框选。`F` 适合窗口，`Ctrl+A` 全选，`Esc` 清空选区。右侧显示全图或选区的精确毫米外框。直线、圆和矩形采用参数表单。

选中图形后，在「变换」中使用定距复制、旋转、镜像或等比缩放。坐标与位移以毫米输入。旋转的正角度沿逆时针，镜像轴由两点确定，缩放倍率 2 表示 200%。旋转、镜像和缩放的表单提供「保留原件」。按 `Alt` 聚焦菜单，用方向键切换后按回车展开。

顶部工具栏采用磨砂样式。「绘制与编辑」「视图与选择」独立于主菜单，鼠标停留或点击即可展开；也可用 Tab 聚焦后按空格打开。左侧不再占用画布，右侧属性面板保持不透明。窄窗口会自动收起属性面板，可从「视图 → 显示属性面板」重新打开。最小窗口为 820 × 460 逻辑像素。

## 绘制、修图与排版

- 「绘制」中的连续多段线和闭合轮廓在画布逐点输入，按 `Enter` 一次提交，按 `Esc` 取消。三点圆弧、正多边形和文字转轮廓也可从画布拾取参数。底栏默认捕捉端点、中点和圆心，勾选「交点」加入交点候选。
- 「绘制 → 约束直线」提供角度、角平分、圆弧公切线、圆弧直线垂线，以及按距离、过点、切圆弧的三种平行线。先选择模式并拾取参照，再预览并选择结果。多段线可拾取一个直段或弧段作为参照。
- 「绘制 → 逐段多义线」从起点逐段添加直线、圆弧或样条。填写参数后可预览当前段，再点「添加本段」。可以撤回一段重画，最后选择开放或闭合并一次提交。平滑连接使用前段末端切向，自动连接用于接续已有开放多义线的重合端点。
- 「约束圆弧」提供两点、圆心半径角度、圆心半径弧长，以及与一个至三个图形相切等模式。「样条曲线」输入通过点，可指定开放样条两端的切向。「双线」沿逐点绘制的中心路径生成两条边，宽度为两边的间距。
- 用「绘制 → 精确多段线」按行填写毫米坐标和凸度，每行为 `X, Y[, bulge]`。可选择闭合并先预览。预览在视口之外时会适窗，确认后才添加一个可编辑轮廓。Codex 的 `create_polyline` 也接受 `preview: true`。
- 在「编辑 → 轮廓」使用拼接、闭合、断口检查、节点编辑、打断、分解、修剪、延伸、圆角、倒角、偏移和布尔运算。修剪选择目标和边界后，拾取要移除的那一段。延伸可直接拾取端点。布尔表单勾选主体，其余选中轮廓作为工具。
- 在「编辑 → 图层」管理隐藏、冻结、锁定、图层和色号。右侧「绘制图层」决定新对象归层。「视图」中可测量长度、闭合选区净面积和两点距离，并设定工件框。
- 「变换」支持整体对齐、水平及垂直等净距分布、按净间隙或步距排列的矩形阵列，以及环形阵列。阵列数量包含原件。矩形步距允许负数，环形总角度允许两种方向。每次阵列最多新增 10,000 个对象。

「预览」显示计划结果，按「确定」后才提交编辑。偏移和布尔默认保留原件。文字使用本机字体生成单行中英文闭合轮廓，字高按字体的标称字号换算为毫米。

## 图片逆向描线

1. 选择「文件 → 导入图片描线…」打开 PNG、JPEG 或 BMP。右侧显示中心线、底图透明度和描线提示。「限定范围」使用图上的两个对角点，适合选取单个正投影视图或处理超过 800 万像素的图纸。调整阈值或反色后点击「重算中心线」。
2. 点击「两点标定」，在原图取已知长度的两个端点，输入毫米值。用「复核尺寸」测另一条边或孔径。「标定线对齐 X 轴」可把两点方向用作图形方向。
3. 在列表或画布选中路径，将文字、尺寸线和引出线改为「标注」。可选中区域内的完整路径、在交叉点附近分段、补接开放端点，或把确认无需的路径设为「排除」。提示可按编号定位。放大叠图后确认完整性。
4. 点击「应用线稿」把几何写入独立的主体和标注层。一次撤销或重做处理整批。另存 `.cad.json` 可重开编辑生成的几何和图层。底图、标定和复核状态在当前描线会话中使用。
5. 点击「导出图层」或「文件 → 按图层导出 DXF」，勾选要写入文件的图层。可生成仅主体和带标注两份 DXF。在精雕导入时选择毫米、放于原位置，关闭自动居中和自动连接断点。

可用 [四孔板示例](examples/four-hole.png) 试跑。已标定、未复核的图会在面板提示。尺寸误差取决于原图和标定，合格精度以独立尺寸与样图测量为准。

## 在 Codex 中使用

启动工作台后，在本地 Codex 项目配置中注册 `engraving`。以下示例路径换成实际的 Python 环境和启动时的工作区。

```toml
[mcp_servers.engraving]
command = 'D:\Projects\engraving-workbench\.venv\Scripts\python.exe'
args = ["-B", "-X", "utf8", "-m", "engraving.mcp_bridge", "--workspace", 'D:\Projects\engraving-workbench']
```

`get_document` 返回写操作所需的 `document_id` 和 `revision`。过期或超时后，先读取当前状态再重试。

> 读取当前工程，在原点创建一个直径 10 mm 的圆，再导出为工作区里的新 DXF。

> 用我在画布选中的图形做 2×2 矩形阵列，X 步距 320 mm，Y 步距 250 mm。报告对象数和全图外框。

用 `join_contours` 拼接，`trim_contour` 和 `extend_contour` 修剪或延伸，`offset_contours` 和 `boolean_contours` 做轮廓运算。支持预览的命令可传 `preview: true` 查看几何。用 `get_selection` 读取画布已有选区。每次有效编辑生成一条撤销记录。副本分配新对象 ID，原地变换沿用原对象 ID。

用 `construct_line` 或 `construct_arc` 按约束绘制，两者的候选编号从 0 开始。`create_polyline_from_segments` 接收起点及各段的绘制参数。`create_spline` 按通过点绘制，`create_double_line` 按中心路径和线宽生成双线。

- `start_image_trace` 接收项目内图片路径和 `settings`。例如 `{"roi":[154,116,481,262],"calibration":{"p0_px":[299,210],"p1_px":[432,210],"length_mm":80}}`。标定和选区也可在工作台里点取。
- `get_image_trace` 按作业 ID 查询。`offset` 和 `limit` 同时用于候选路径和提示的页。状态为 `loaded` 时底图已可显示，可调整选区或参数。状态为 `review` 时可核对分层与提示。
- `apply_image_trace` 使用当前文档版本、候选的 `review_revision` 及已确认的路径角色。确认后查到 `applied`，用返回图层名传给 `export_dxf(layer_names=...)`。MCP 和桌面使用同一个作业。

## 离线二维加工预览

桌面「加工」面板、MCP 和 CLI 共用离线二维加工预览，支持分层轮廓、轴对齐矩形口袋、无岛圆形口袋、同心圆环口袋和等直径圆心钻孔。矩形口袋可以仅选外框，也可以加选最多 8 个圆岛。桌面与 MCP 可保存预览工序，编辑引用几何后工序会标为过期。输出限于工序和离线预览数据。 [AI 二维加工预览](docs/ai-cam-preview.md)

MCP 的 `cam_inspect` 可只读预检矩形口袋选区，先返回外框，再按 ID 返回圆岛。

「凸多边形口袋：无岛」选择一条 3 至 128 个顶点的严格凸闭合直边多段线。MCP 和 CLI 使用 `convex_pocket` 与 `stepover_mm`。不接受弧段、自交或共线顶点。

「圆形口袋：偏心圆岛」选外圆和一个严格嵌套的偏心小圆。MCP 与 CLI 使用 `eccentric_pocket` 和 `stepover_mm`，跨岛处拆成两段。

圆环口袋选两个同心圆。在「加工 → 二维刀路预览」选择「圆环口袋：同心圆」，较小的圆作为岛。MCP 和 CLI 使用 `annular_pocket` 与 `stepover_mm`。

圆形口袋只选一个圆。在「加工 → 二维刀路预览」中选择「圆形口袋：无岛」，设置刀径和步距后计算。MCP 和 CLI 使用 `round_pocket` 模式与 `stepover_mm` 参数。

在「加工 → 查看保存的工序」选择已过期的工序，先点「重算预览」核对叠图，再点「确认更新原工序」。MCP 使用 `cam_refresh_preview` 后将返回的 `refresh_hash` 连同工序 ID 和相同的工程版本传给 `cam_refresh_commit`。原对象被删除时需重新创建工序。

「加工 → 删除保存的工序」按序号和完整 ID 选择工序，确认框默认取消。MCP 使用 `cam_delete`，提交完整工序 ID、工程 ID 和当前版本。删除只影响指定预览工序，可撤销、重做。

保存两道以上工序后，可在「加工 → 调整工序顺序」中上移或下移工序，点「确定」后保存工程。MCP 可用 `cam_list` 读取列表和版本，再用 `cam_reorder` 提交全部工序的完整 ID。排序支持撤销和重做，保留各工序的刀路与过期状态。

## 文件互通

- `.cad.json` 读取 v1、v2 和 v3；含加工预览工序的工程保存为 v3，其余保存为 v2，保留对象 ID。可在「文件 → 导入 JDP 5.21」或用 `import_jdp` 只读迁移已验证的 `0x5021` 二维工程。遇到其他版本或未覆盖的对象时，可先在原版导出 R12 DXF。
- DXF 支持二维直线、圆、圆弧和带凸度的二维多段线。工作台的 R12 导出使用毫米、GBK 和 Windows CRLF。原版导入时选择毫米，关闭自动连接断点，放于原始位置。
- 桌面导入保留 DXF 图层状态。Codex 调用 `import_dxf` 时传 `preserve_layer_state: true` 可保留隐藏、冻结和锁定。JDPaint 5.21 会把 DXF 冻结层保存为隐藏层，图层名、颜色和几何仍可读回。
- Codex 文件命令限项目内路径。保存副本和导出需要新的文件名。每个项目同时连接一个工作台窗口。

在 JDPaint 5.21 Ultimate 实测了支架主体、带标注支架和斜角四孔留验件。三份 DXF 导入、保存、重开后保留图层与闭合状态，最大矢量互通采样偏差约 0.00000425 mm。清晰样图的主体描线和普通截图的尺寸量测分别记录在首版发布说明中。[变更日志](CHANGELOG.md)

## 测试与版本维护

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
& '.\.venv\Scripts\python.exe' -B -X utf8 -m unittest discover -s tests -v
```

测试覆盖几何编辑、图片描线、分层、撤销、工程重开、DXF 回读和 stdio 桥接。需要原版软件历史保存件的可选测试会检查本机案例数据。

更新 `main` 或提交 PR 时，GitHub Actions 只运行 Windows 回归测试，不创建版本、标签或安装包。准备发布时，在 GitHub 的 **Actions → Windows tests and release → Run workflow** 中选择 `main` 后手动运行；只有这次手动运行通过 Windows 回归后，才生成版本号、变更日志、Git 标签、Wheel 和 SHA-256。用于提交的约定是 `feat:` 提升次版本，带 `!` 或 `BREAKING CHANGE` 的变更提升主版本，其他变更提升修订版本。发布提交可能领先本地分支，下次修改前用 `git pull --ff-only` 同步。[GitHub Actions](https://github.com/RTD-com/engraving-workbench/actions)

开发改动在独立分支完成，通过 Pull Request 提交到 `main`。公开贡献者可从 Fork 发起 PR，受邀协作者可推送同仓库的开发分支。合并前通过 `Windows regression` 检查。[分支协作说明](CONTRIBUTING.md)
