# 二维精雕工作台 · Engraving Workbench

**当前分工**　云端只按[开发任务清单](docs/cloud-development.md)逐项实现并推送分支，从 S01 开始。所有验证、原版对照、仿真、合并和发布均由本地负责。私有样件及其派生数据不得进入公开仓库。

[S01 开发样件适配](docs/s01-dev-fixtures.md)按清单分离源码之外的设计、只读参考和输出；不设私库也能生成三种自建样件。

[S03 工程数据和来源](docs/s03-project-metadata.md)保留已有工程格式读取；新工程元数据可保存分组、来源单位及已应用的坐标变换。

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

安装 Wheel 后可用 `engraving-workbench --workspace .` 启动。源码启动脚本也可接收 `-Drawing` 和 `-SourceUnit mm` 来打开 DXF 或已支持的 JDP。工作区决定 Codex 本地文件命令的范围。 对同一工作区的路径别名按实际目录判断；解析后指向工作区外的文件或导出目录仍会被拒绝。

开发草稿的 [S33 候选包与每用户版本保护](docs/s33-install-candidate.md)可离线构建、核对完整 SHA-256 和逐文件清单，然后在与工作区分开的安装根中登记或复核版本。[Windows 普通用户手册](docs/s33-windows-user.md)说明如何核对便携 Python/Qt、安装、启动、回滚或撤用。可从独立核对的官方 CPython 和全套锁定 wheel [制作便携环境](docs/s33-offline-runtime.md)，不联网、不执行包内代码。升级失败保留活动版本，撤用保留用户文件。Windows 原生验证仍留本地，不替代现有 Wheel 发布。

使用滚轮缩放、中键拖动平移、左键点选或框选。`F` 适合窗口，`Ctrl+A` 全选，`Esc` 清空选区。右侧显示全图或选区的精确毫米外框。直线、圆和矩形采用参数表单。

选中图形后，在「变换」中使用定距复制、旋转、镜像或等比缩放。坐标与位移以毫米输入。旋转的正角度沿逆时针，镜像轴由两点确定，缩放倍率 2 表示 200%。旋转、镜像和缩放的表单提供「保留原件」。按 `Alt` 聚焦菜单，用方向键切换后按回车展开。

顶部工具栏采用磨砂样式。「绘制与编辑」「视图与选择」独立于主菜单，鼠标停留或点击即可展开；也可用 Tab 聚焦后按空格打开。左侧不再占用画布，右侧属性面板保持不透明。窄窗口会自动收起属性面板，可从「视图 → 显示属性面板」重新打开。最小窗口为 820 × 460 逻辑像素。

切换绘制、编辑或加工命令时，旧预览和未确认的请求会清除。拾取中按 Esc 返回表单并保留参数；缩放和最小化不会清除仍有效的预览。见 [S04 桌面操作与复验](docs/s04-desktop-command-state.md)。

## 绘制、修图与排版

- 「绘制 → 圆角矩形」输入左下角、宽高和统一圆角半径，可先预览再提交。生成一条闭合多段线，含四条直线和四段精确 90° 圆弧；半径必须小于短边的一半。MCP 用 `create_rounded_rectangle`，尺寸以毫米计。
- 「绘制」中的连续多段线和闭合轮廓在画布逐点输入，按 `Enter` 一次提交，按 `Esc` 取消。三点圆弧、正多边形和文字转轮廓也可从画布拾取参数。底栏默认捕捉端点、中点和圆心，勾选「交点」加入交点候选。
- 「绘制 → 约束直线」提供角度、角平分、圆弧公切线、圆弧直线垂线，以及按距离、过点、切圆弧的三种平行线。先选择模式并拾取参照，再预览并选择结果。多段线可拾取一个直段或弧段作为参照。
- 「绘制 → 逐段多义线」从起点逐段添加直线、圆弧或样条。填写参数后可预览当前段，再点「添加本段」。可以撤回一段重画，最后选择开放或闭合并一次提交。平滑连接使用前段末端切向，自动连接用于接续已有开放多义线的重合端点。
- 「约束圆弧」提供两点、圆心半径角度、圆心半径弧长，以及与一个至三个图形相切等模式。「样条曲线」输入通过点，可指定开放样条两端的切向。「双线」沿逐点绘制的中心路径生成两条边，宽度为两边的间距。
- 用「绘制 → 精确多段线」按行填写毫米坐标和凸度，每行为 `X, Y[, bulge]`。可选择闭合并先预览。预览在视口之外时会适窗，确认后才添加一个可编辑轮廓。Codex 的 `create_polyline` 也接受 `preview: true`。
- 在「编辑 → 轮廓」使用拼接、闭合、断口检查、节点编辑、打断、分解、修剪、延伸、圆角、倒角、偏移和布尔运算。修剪选择目标和边界后，拾取要移除的那一段。延伸可直接拾取端点。布尔表单勾选主体，其余选中轮廓作为工具。
- 选中单个图形后，用「编辑 → 数值编辑对象…」原位修改参数，可先预览。用「编辑 → 分组」建组、选择含子组的可见成员、改名或解组；原生工程保存稳定成员 ID。[S05 用法和复验](docs/s05-drafting-and-groups.md)
- 在「编辑 → 图层」管理隐藏、冻结、锁定、图层和色号。右侧「绘制图层」决定新对象归层。「视图」中可测量长度、闭合选区净面积和两点距离，并设定工件框。
- 「变换」支持整体对齐、水平及垂直等净距分布、按净间隙或步距排列的矩形阵列，以及环形阵列。阵列数量包含原件。矩形步距允许负数，环形总角度允许两种方向。每次阵列最多新增 10,000 个对象。

「预览」显示计划结果，按「确定」后才提交编辑。偏移和布尔默认保留原件。文字使用本机字体生成单行中英文闭合轮廓，字高按字体的标称字号换算为毫米。

内部 MCP 的 [长圆轮廓](docs/capsule-outline.md)能直接画横向或纵向木牌；短边决定两端真半圆，预览后可按当前版本提交。
[带两孔的长圆木牌](docs/capsule-mounting-plate.md)可在一次编辑中画出外轮廓和双安装孔，分别核对孔到外边和孔间的净距。
[改图后复核孔壁厚](docs/capsule-hole-clearance.md)可直接检查已有长圆和两个圆孔，不重画、不自动移孔。
[先核对再移孔](docs/capsule-hole-move.md)默认只预览两孔的绝对目标，壁厚不足时保留原图，合格后可整笔应用。
[复核保存的木牌离线刀路](docs/capsule-plate-offline-audit.md)逐层检查当前水平长圆、两个孔、独立刀径和深度；移孔后旧报告不能当作当前刀路。
[孔位不动改外形](docs/capsule-resize.md)只改水平长圆的宽高，固定左下定位，净壁不够时不落图。
[木牌的刻线和轮廓整件预览](docs/capsule-job-preview.md)先查刻线净距，按先刻线、再孔和外形的顺序返回两个离线预览，不写入工序。
[多条独立刻线](docs/capsule-multiline-preview.md)可一次核对 2–4 条刻线彼此及到孔、外壁的净距，通过才返回同一块木牌的两组预览。
[一笔连贯折线刻纹](docs/capsule-polyline-preview.md)保留转角，逐段检查到孔和外壁的净距，并拦截回折和非相邻段相交。
[真半圆刻纹](docs/capsule-semicircle-preview.md)保留原圆弧，检查端点之外的弧顶、弧底和到孔的最近点。
[两阶段离线交付核对](docs/capsule-semicircle-handoff.md)检查已存刻纹和轮廓是否对应同一打开工程与修订；不会改工程或旧报告。
「加工 → 真半圆木牌整件预览…」可在桌面[分阶段和深度查看](docs/capsule-desktop-preview.md)，改图或参数后不保留旧刀路。
[同板横直线与真半圆](docs/capsule-line-arc-preview.md)通过内部命令同时核对两条刻纹与孔、外壁及彼此的净距。
[按图层预览 DXF 木牌](docs/capsule-role-layers.md)在导入后按指定的四个角色识别图元，不用逐个点选。桌面也可从「加工 → 按图层预览木牌…」[指定图层、分阶段审图](docs/capsule-layer-panel.md)。
[同图双木牌独立预览](docs/capsule-layer-batch.md)可显式指定八个角色图层和两套工作坐标，两个都合格才返回，各自预览。
[双木牌保存与重开复核](docs/paired-plaque-setup.md)可另存离线设置，用可信摘要和原始图形重新计算，不另存图纸或工序。
[双木牌四格离线审图](docs/paired-plaque-review.md)可从已核验配方返回一张同尺度 SVG，保留两件各自的工件坐标与阶段深度。
[桌面双木牌配方审图](docs/paired-plaque-desktop.md)位于「加工」菜单，可核验已有配方并在桌面查看四格，不写工序。
[桌面新建双木牌配方](docs/paired-plaque-author.md)可给两件分别设置角色及工艺，预检后显式另存配方并取得摘要。
[双木牌全层离线清单](docs/paired-plaque-check.md)按可信配方核对两件、另存每一层的深度、刀心 XY 范围与路径数量；不是机器可执行文件。
[复核已归档双木牌清单](docs/paired-plaque-verify.md)用两份原可信摘要按打开的 CAD 逐层复算，定位工件、阶段和不一致的字段；只读。
[真圆角双孔木板](docs/rounded-board-preview.md)从指定的三个图元核对两孔的真实弧壁、再做先孔后外形的离线分层预览。 桌面可从「加工 → 真圆角双孔木板预览…」[核对净壁与切换深度](docs/rounded-board-desktop.md)，不用调用 MCP。

[双孔板加直刻线](docs/rounded-board-engrave.md)通过内部命令检查整条刻线与真圆角和两孔的净距，分别预览浅刻、孔与外框，不写工程。 桌面也可从「加工 → 真圆角双孔木板刻线预览…」[切换两个阶段和各层深度](docs/rounded-board-engrave-desktop.md)。
[桌面复核交接清单](docs/paired-plaque-check-desktop.md)位于「加工」菜单；选两份文件并填各自原可信摘要，可直接查看通过的层数或差错位置。
[木牌两阶段离线审图 SVG](docs/capsule-layer-review.md)由内部命令返回，两阶段可各选一层，并排共用同一工件坐标与比例。桌面可在按图层预览面板[另存这张 SVG](docs/capsule-review-save.md)。
[配对核验分层木牌的刀路归档](docs/capsule-layer-handoff.md)可对照当前四图层，一次核对独立的刻纹与双孔外框报告的全部深度。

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

### 单行文字排版

单圆弧布字的正反向和三种对齐已独立进入主线；不改变作为基线的原圆弧。

直排文字字距和基线对齐已在主线独立验收；正常使用仍需选择本机已有字体。

「绘制 → 文字转轮廓」支持输入毫米附加字距，在基线锚点左对齐、居中或右对齐。字高是字体标称高度，对齐按字体的排版宽度而非字形外框；字距默认 0，仍使用字体原有间距。附加字距为非负且不超过字高 16 倍。预览不写工程，确认后生成可撤销、可保存的闭合轮廓，不保留可编辑文字。MCP `create_text_outlines` 使用 `alignment`（`left`/`center`/`right`）、`letter_spacing_mm` 和原有 `baseline_mm`；仍需本机安装指定字体。

选中一条开放圆弧，从「绘制 → 沿圆弧布字」按起点、居中或终点排版；可反向。每个字沿局部切线放置，不拉伸、不镜像。排版总宽不能超过弧长，但不会裁掉字形外伸。MCP `create_arc_text_outlines` 用圆弧的 `arc_entity_id`，无需 `baseline_mm`，可传 `reverse`。预览不写，确认只生成轮廓，原弧保留；不支持整圆或任意曲线。

## 二维加工预览（开发中）

[S14：统一离线刀路](docs/s14-toolpath-model.md)按工序查询有方向的真弧、直线、连接与动作来源，不补跨工序移动；不是 ENG 或设备程序。

[S14：两种已存来源的顺序复核](docs/s14-toolpath-model.md#同图按明确顺序复核两种已存来源)可在 Commands／MCP 明确排序一道已存二维与一份已核两道方案。三道都核对成功才分页；保留原工件坐标和真弧，跨道转接仍未解决，不拼接、不写出。

[S15：ENG 结构与参考动作](docs/s15-eng-reference.md)可只读查看刀表、块目录，以及模式 1 至 6 已证实的参考动作（含三轴直线，模式 1、5 还支持有向 XY 弧）；未证实的参数和操作码明确拒绝，不导入工程、不生成或执行加工文件。

[S17：从设计直接生成统一离线刀路](docs/s17-design-toolpath.md)可把当前选中的沿线或闭环设计转成分页的真实线弧，不用先保存工序。须声明刀具、毛坯厚度和工件坐标；切穿只在指定闭环且深度正好到声明料底时单独标识。

[S18：凹区域内保留圆岛](docs/s18-cutout-islands.md)支持在 L 形或单矩形凹口内扫描，避开明确选中的一个或多个圆岛。刀具间隙不足时拒绝预览，不跳过难加工区域。支持通过显式 ID 指定圆岛内的[圆形回开区](docs/s18-cutout-islands.md#显式回开圆)，保留中间圆环。另可预览[单个无岛的斜边凹区](docs/s18-cutout-islands.md#斜边凹区无岛)，或在其中[明确选入圆岛](docs/s18-cutout-islands.md#斜边凹区内的指定圆岛)，不自动加入附近图形。

[S19：设计浮雕平行精加工预览](docs/s19-relief-finishing.md)从一个已声明基准的原生高度网格和明确加工矩形生成分段三维走线。逐段核对完整平底刀扫掠范围内的设计高点，并给出保守的离面间隙。仅供离线复核。 在桌面打开「加工 → 浮雕精加工与余量上界…」，明确选择网格并填写刀具、工件与加工参数。扫掠段按间隙上界着色，点选查看工件 XYZ；灰色没有经过评估。 同一窗口也可[手选 L 形加工域](docs/s19-relief-finishing.md#桌面改选-l-形加工域)并明确填缺角，按同一 Commands/MCP 快照查看两条原臂的实际切段；缺角没有余量数据。现有矩形流程、已存工序及输出范围不变。

[S20：同一浮雕的粗精分层预览](docs/s20-relief-process.md)用显式粗/精列表配置同一刀具、工件和 XY 扫描。按声明留量及实际表示的深度核对切入和层间下降，禁用项不生成动作。在「加工 → 浮雕粗精分层预览…」选阶段，按层翻阅端点与名义下切。默认矩形；也可[手选 L 形加工域](docs/s20-relief-process.md#只读-l-形工件域粗精试算)并填四个缺角坐标，查看与登记 MCP 相同的原双臂实际切段。两种预览均不生成设备文件。

[S21：二维工序启停和过期保护](docs/s21-cam-operation-state.md)可明确启用或停用已保存工序、撤销及重排。旧依赖未知或关联对象发生变化时，先核对并确认重算；统一刀路不会静默跳过不合格工序。矩形和 [L 形浮雕配方](docs/s21-saved-relief.md#桌面确认和复核-l-形工序)都可在桌面核对后分别确认，并在「查看保存的工序…」读取或明确重算；两类窗口与各自 Commands/MCP 入口共用同一分层预览。确认只修改工程内存，不自动写盘或放行设备操作。

[S21：工程内离线配方草稿](docs/s21-project-recipe-pair-draft.md)可用 Commands/MCP 明确存入、替换或移除一份具名的两道预设。桌面可从「加工 → 两道离线配方复核… → 工程配方草稿」[读取、存入或确认替换／移除](docs/s21-project-recipe-pair-draft.md#在原两道配方窗口使用)。只保存设置与原对象指纹，不增加加工工序、不自动写盘；重开后明确重绑并载入，再另行核对与试算。

[S21：保存后仍可复算的两道离线方案](docs/s21-project-recipe-pair-plan.md)在原「两道离线配方复核… → 工程已核方案」或 Commands／MCP 另行明确确认一次真实两道预览。只保留一道原线／真弧与一道矩形外框单矩形岛的原设置、对象与顺序；正常保存后重开可明确读取并重算，按新摘要查看两道独立的实际动作。与具名草稿分开，不保存动作、不自动写盘、不进入加工工序或 ENG。

[S21：四件长圆具名离线方案](docs/s21-project-capsule-contour-plan.md)可在「加工 → 四件长圆刀路预览…」或 Commands／MCP 另行确认当前 S17 试算。通过「查看四件长圆离线方案…」读取原声明，明确重算或移除。只存四个原件的顺序、方向、几何及角色指纹和明确声明；正常保存后重开，再按当前原件独立复算和分页。与普通加工工序分开，不合并图形、不存动作、不自动写盘或供设备输出。

[S22：已存浮雕的逐层样点复核](docs/s22-relief-playback.md)可在「加工 → 浮雕分层播放…」明确选择已存矩形或 L 形工序，按毫米间距查看名义样点与原动作。桌面与各自的 Commands/MCP 共用同一帧。L 形的闭缺角单独标为未评估，无深度或动作定位。不代表连续覆盖、实物去料或设备安全。

[S22：已存二维工序的逐层样点复核](docs/s22-planar-playback.md)可在「加工 → 二维工序分层播放…」按层播放和定位样点，回查直线或带方向圆弧的真实工件坐标；Commands/MCP 共用同一 S13/S14 快照。只评估名义离散样点，不支持钻孔、设备或原版验证。

[S22：已核四件长圆的明确样点](docs/s22-planar-playback.md#已核四件长圆的明确样点)可在 Commands／MCP 对当前具名方案的原真实线弧按层检查工件毫米点。只计实际切段的名义刀盘足迹，保留对应原件与动作定位，不需要转为普通工序，不算连续覆盖或出设备文件。

[S22：已存二维工序的整格复核](docs/s22-planar-playback.md#桌面复核已存工序整格)可从「二维工序分层播放…」的独立页读取当前工序模型，再手填矩形复核；与 Commands/MCP 共用单工序 S14 摘要。只证明定深直线的名义足迹覆盖整格；真弧不转弦，仍可走原样点播放。不是实际去料，不更新工程或输出。

[S22：已存二维工序的整格联合证据](docs/s22-planar-playback.md#已存二维工序的整格联合证据)可在 Commands/MCP 指定目标工件 Z。不同定深直线可分别证明不同子格，只有完整拼回原矩形才报告名义覆盖；未能证明则为未知，不拼样点、不断言实际去料、不输出。

[S22/S18：临时双矩形岛](docs/s22-planar-playback.md#临时双矩形岛配方的明确样点)及正交 L 外框与[单岛](docs/s22-planar-playback.md#正交-l-外框与单矩形岛的明确样点)或[双矩形岛](docs/s22-planar-playback.md#正交-l-外框与双矩形岛的明确样点)单道试算成功后，可打开「样点复核」，逐层查看毛坯内明确工件 XY 点的名义高度和原动作号。Commands/MCP 用同一预览摘要和判定。不用先保存、不改图或输出设备文件。

[S22：临时区域整格联合证据](docs/s22-planar-playback.md#临时正交-l-外框双矩形岛的整格联合证据)通过 Commands/MCP 绑定正交 L 外框与两个原矩形岛的当前单道试算，在明确目标深度用多条真实定深切线分别证明各个完整子格。缺证为未知，保留区和虚拟空移不会变成切削证据，不保存、不输出。

[S22：临时区域整格复核](docs/s22-planar-playback.md#临时双岛区域的明确整格复核)可在当前正交 L 外框双矩形岛单道试算后打开独立「整格复核」页，与 Commands/MCP 共用判定。手填工件毫米矩形，只有一条真切线的平底刀名义足迹能包住整格才给出深度与原动作号；无证明就是未知。不替代样点，不计算实际去料、不保存或输出。

[S23：ENG 写出前置检查](docs/s23-eng-write-preflight.md)通过 Commands/MCP 复核明确选定的已存二维或浮雕工序，按真实来源列出未证实的格式、运动和设备兼容要求。本阶段不写出 ENG。 [临时两道配方也可单独诊断缺项](docs/s23-eng-write-preflight.md#临时两道配方只读诊断)：区分已有离线预览、临时来源不可写，以及尚缺的文件和控制器证据。桌面在「加工 → 两道离线配方复核…」试算两道后，可点[「查看 ENG 写出缺项…」](docs/s23-eng-write-preflight.md#桌面查看两道配方的写出缺项)；该页不会保存工序或生成文件。

[S23：三道顺序复核的格式与转接缺证](docs/s23-eng-write-preflight.md#已存二维与已核双道的顺序复核缺证)按当前 S14 摘要报告各道真正的真弧、深度、虚拟横移和相邻原动作位置。各道坐标仍独立，不把两处未知转接或相同声明当作机械验证；不会输出 ENG。

[S24：ENG 参考只读对照](docs/s24-eng-reference-compare.md)可在「加工 → 对照 ENG 参考记录…」按明确工件坐标和顺序逐条核对参考块的实际字节、位置、真弧与刀具观测；Commands/MCP 共用比较，不写出或推定设备动作。

[S17：四件原线弧长圆轮廓](docs/s17-design-toolpath.md#四个原件的轴向长圆不先编辑拼接)可从「加工 → 四件长圆刀路预览…」或 Commands/MCP 用明确有序的两条切线和两个真半圆计算内／外刀心。桌面按实际层查看真弧及每段原件，不编辑拼接或导出。

[S18：原正交边局部窄带诊断](docs/engraving-intent.md#核对原正交边之间的局部窄带)可在「加工 → 区域边界复核…」或 Commands/MCP 绑定已核外框与保留岛，再明确工件原点、轴和刀径。点击桌面结果高亮原有限边与条带，区分无严格刀具余量、单个已证中心和未知；不推断全局可达、去料或设备可用。

[S24：三道原动作的分块参考对照](docs/s24-eng-reference-compare.md#三道独立顺序复核与参考记录的对照)可在「加工 → 三道顺序复核 · 对照 ENG 参考…」或 Commands/MCP 先绑定当前 S14 顺序复核，再为每道明确选择参考块、区间、坐标平移和容差。只比较可证位置与有向真弧，任一道或所选块失效都不返局部结果；不改路径、不写出。

[S28：对象候选与明确确认](docs/s28-selection-candidates.md)可从「编辑 → 查找和确认候选对象…」按稳定 ID、图层、类型、用途或分组筛选。画布用橙色外框标出当前页可选项，只有勾选并确认才更新与 Commands/MCP 共用的原生选区。唯一项也不自选；改条件、工程或选区会清除旧候选。

[S29：整批编辑的预览与确认](docs/s29-edit-transaction.md)可在「编辑 → 预览并确认整批编辑…」安排明确对象的毫米平移和轮廓角色，与 Commands/MCP 共用前后几何及将过期的工序报告。逐步核对后明确确认，一次申请全部通过才写入当前图纸，可整批撤销，不自动保存或重算刀路。

[S30：中文编辑任务与实际读回](docs/s30-chinese-edit-task.md)在「编辑 → 中文任务向导…」或通过 Commands/MCP 用固定中文句式查找图纸对象、明确消歧并审阅整批编辑。取得明确同意后才应用，按定稿修订复核图形和新过期工序。编辑本身不写文件。在同一向导的「另行交接 DXF」页明确勾选本次定稿对象、输入工作区根的新文件名、预检并另行确认新建 [R12 DXF](docs/s30-chinese-edit-task.md#桌面文件交接)。核对真实文件与 SHA-256；文件不内嵌单位，导入时明确选择毫米。不覆盖已有文件，不生成设备格式或连接机器。

[可选模型建议](docs/model-suggestion.md)位于「编辑 → 中文任务向导… → 3. 可选模型建议」。可选 OpenAI-compatible Chat Completions 或第一方 Claude Messages；没有默认站点或模型，不自动发送。逐次审阅实际目的、协议及正文，再单独同意；它只给文字建议，不上传工程或代替 S30 查找、预览和确认，不新增 MCP 工具。

[S13：工序毛坯、刀具与坐标](docs/s13-machining-setup.md)明示每道原有工序的边界、刀具、XY 原点、材料上表面和参数来源。预览确认后存工程，未声明的旧工序明确显示未知。

偏心圆岛口袋要求两个严格嵌套且不同心的圆。工件和图纸坐标都检查外边和岛的余量；远原点不能保留岛心时拒绝预览。

「加工 → 查看保存的工序」可重算过期离线工序，确认后原位更新。再次编辑或隐藏面板会清空旧结果并禁用确认；需要重新预览。MCP 将 `cam_refresh_preview` 返回的令牌与同一工序和版本传给 `cam_refresh_commit`。

主分支已独立验收基础二维轮廓、矩形无岛及多圆岛口袋、等直径圆心钻孔、工序显式排序和无岛圆形口袋，并补充 Windows 桌面回归。仅选轴对齐矩形外框即可预览逐行换向的扫描线；圆岛按需加选。草稿开发分支还包括下列离线功能；验收结果不等于设备通过。

支持桌面「加工」面板和 MCP 的离线二维刀心预览、分层及工序持久化；闭合轮廓可沿用原走向或指定顺、逆时针，也可按工件坐标选最近的既有刀路节点作为起点，包含无岛、同心圆岛及单个偏心圆岛的圆形口袋，已存工序可在原几何变动后显式重算。工序排序显示原序号与可悬停的完整 ID，工程变化后须重开排序窗。无岛圆形口袋在工件和图纸坐标中核对每行步距与刀具余量。详见 [AI 二维加工预览](docs/ai-cam-preview.md)。MCP `cam_audit` 可逐段核对闭环、线上、U/L 单凹口、无岛矩形与[无岛圆形口袋](docs/ai-cam-preview.md#无岛圆形逐段核查070)的刀路线段和屏幕预览动作，并报告理想圆刀相对毛坯四边的余量。[矩形单圆岛](docs/ai-cam-preview.md#矩形单圆岛逐段核查074)另报每段理想刀具余量，[可独立回读归档](docs/ai-cam-preview.md#矩形单圆岛离线审核文件075)。[矩形双圆岛](docs/ai-cam-preview.md#矩形双圆岛逐段核查076)也能逐段复核两岛余量并[另存为可独立复核的报告](docs/ai-cam-preview.md#矩形双圆岛离线审核文件077)；闭环及线上保留真圆弧。[等刀径孔可逐孔核查](docs/ai-cam-preview.md#逐孔核查066)，[支持钻孔离线报告](docs/ai-cam-preview.md#钻孔离线审核文件067)。不生成 NC/ENG，也不控制机床。AI 可用 `list_entities` 按工程版本和图层分页发现导入后的对象 ID，不需要先在画布上选中。[U 形单凹口](docs/ai-cam-preview.md#单矩形凹口的正交口袋060)与 [L 形角缺口](docs/ai-cam-preview.md#l-形角缺口袋063)可在桌面加工面板、MCP 或 CLI 分别预览。[L 形 DXF 验收](docs/corner-pocket-acceptance.md)涵盖逐段核查、工程重开及 R12 原图回读。

MCP `cam_export_audit_json` 可把同一份固定深度预览（含等刀径钻孔、无岛矩形和无岛圆形口袋）的完整核查保存为 [离线审核 JSON](docs/ai-cam-preview.md#保存离线审核报告)，不改工程，不输出机床指令。收到报告后，可用 `cam_verify_audit_json` 独立核查，不需要原工程。

[开放描线源图审核](docs/jdp-open-source-audit.md)可用 MCP `verify_open_chain_source_audit` 把既有离线审核逐层对上 JDP 和毫米 R12 原图；需提供三份文件的可信 SHA-256。只限单条开放直线—真圆弧—直线，不验证设备。

[单线变深剖面](docs/line-engraving-depth-profile.md)通过 MCP `inspect_line_engraving_depth_profile` 在一条直线上按指定比例检查几何深度，不保存工序、不输出机床程序。

[开放折线变深剖面](docs/polyline-engraving-depth-profile.md)通过 MCP `inspect_polyline_engraving_depth_profile` 按累计长度查看深浅，保留每个源顶点；限无弧开放多段线。

[开放真圆弧变深剖面](docs/arc-engraving-depth-profile.md)通过 MCP `inspect_arc_engraving_depth_profile` 按真实弧长查询深度，每段保留弧心、半径与扫角。
[直弧混合变深剖面](docs/mixed-trace-engraving-depth-profile.md)通过 MCP 按直线和真实弧长核对单条开放图形的深度，保留两个原始接头。
[四段真弧线稿复核](docs/extended-mixed-trace-depth.md)另支持附加一段直线并保留第三个接头，正反均按真实累计长度计算。
[双真弧线稿复核](docs/two-arc-trace-depth.md)新增两条分离圆弧带中间直段的离线几何检查，不把两弧简化为直线。
[四段离线报告对照](docs/extended-trace-offline-audit.md)逐层核对当前同一线稿与已存审核，能识别只在末层出现的尾段偏移。
[四段报告逐层深度核对](docs/extended-trace-depth-schedule-audit.md)以独立给定的终深和单层上限核对每层，不把同一终深和层数误当作同一方案。
[四段 JDP 与 R12 对照](docs/jdp-dxf-four-segment-comparison.md)只读核对两份来源的段序、真弧和原接缝，支持整链反向。
[双真弧 JDP 与 R12 对照](docs/jdp-dxf-two-arc-comparison.md)核对两个源弧和中间直段，只在整链方向唯一通过时报告匹配。

[双真弧离线刀路核对](docs/two-arc-trace-offline-audit.md)逐层检查原形、方向及独立给定的层深；不更改当前工程。

[双真弧原图与审核串验](docs/two-arc-trace-source-handoff.md)把独立 JDP、R12、当前线稿和已有审核对到一起，防止各自合格但拿错工程。
[原图到审核的贯通核对](docs/extended-trace-source-handoff.md)把两份来源、当前四段线稿和已存离线审核对到一起，防止两边各自合格却拿错工程。
[直弧混合深度审图](docs/mixed-depth-review-svg.md)可把同一线稿的平面真弧和累计深度放在一张静态 SVG 中，仅供离线核对。
[木雕工艺草案](docs/engraving-intent.md)可用 MCP 明确标注定位框、忽略、保留、线刻、口袋边界和岛，单独复核自身首尾；只按明确的毫米上限显示闭合示意，不改图、不自动钻孔或生成刀路。可另行显式核对一项[离线沿线配方](docs/engraving-intent.md#用明确配方试算一项沿线工序)：几何必需参数齐备后才用原 S17 试算，进给和转速仍可未知，不出设备文件。另有[口袋与保留岛拓扑复核](docs/engraving-intent.md#只读复核一组明确的口袋边界和圆岛)，区别已核包含关系和 S18 形状候选；单个原生闭合直边岛通过拓扑复核后，还可用 MCP [定位原边之间的最小间距](docs/engraving-intent.md#测量单个直边岛的最小间距)，另行比较声明刀径，不自动合拢或走刀。单个原生圆岛也可用 MCP [测到外框的最小边距](docs/engraving-intent.md#测量单个圆岛到外框的最小间距)，不推断可加工。桌面可从「加工 → 区域边界复核…」明确选一个外框与最多八个原生圆岛或两个原生矩形岛，查看每个岛与外框及岛对关系和原图边号；单个直边岛也可复核；通过严格包含复核的单个直边岛或单个原生圆岛可显示最小边距，刀径可留空或单独填写，仅作比较。仅支持的区域可另填[清料试算配方](docs/engraving-intent.md#只对已核且受支持的区域试算清料)，以现有 S18 检查刀具和保留岛净隔后查看离线路径。[单矩形岛](docs/engraving-intent.md#桌面填写矩形岛离线配方)或[双矩形岛](docs/engraving-intent.md#桌面填写双矩形岛离线配方)在桌面区域边界复核通过后，可分别打开对应的离线配方，明确填参、核对，再另行试算并逐层查看切线；双岛同一行可以保留三段。不保存工序或生成设备文件。

通过 MCP 可对[一个矩形外框和两个指定矩形岛](docs/engraving-intent.md#两个矩形保留岛的保守扫描)试算清料：两岛的方角缓冲必须相离，每条切段核对两个保留区和外框。不保存/导出，不保证完整去料。

通过 Commands/MCP 可试算[一个原矩形外框和一个原生斜边凸直边岛](docs/engraving-intent.md#单个斜边凸直边岛的保守扫描)。用保留斜边的保守外扩，不把岛当作外接矩形；逐段校验原边净距，仍可能留料。桌面从「加工 → 区域边界复核…」可打开[凸直边岛离线配方](docs/engraving-intent.md#桌面填写凸直边岛离线配方)，同源试算后按层查看切线；不保存或导出。

Commands/MCP 也可[单独试算矩形外框与一个原生六顶点正交 L 形岛](docs/engraving-intent.md#单个正交-l-形保留岛的保守扫描)。逐臂补偿并验证实际扫描切段进入原缺角；狭窄或失精整次拒绝。桌面在「加工 → 区域边界复核…」可明确填写[正交 L 岛离线配方](docs/engraving-intent.md#桌面填写正交-l-岛离线配方)并按层查看切线，不宣称完整清料，不保存或导出。

Commands/MCP 可[独立试算一个原生正交 L 外框和一个原生矩形岛](docs/engraving-intent.md#正交-l-外框内一个矩形岛)。沿真实缺角及岛边校验每条完整切段，两臂都须有可核切线；桌面可从「加工 → 区域边界复核…」明确选原外框和岛，打开[「正交 L 外框与矩形岛离线配方…」](docs/engraving-intent.md#桌面填写正交-l-外框与矩形岛离线配方)分别核对、试算，再按层查看真实切线，不保存或导出。

[S18：正交 U 形保留岛](docs/engraving-intent.md#单个正交-u-形保留岛的保守扫描)可通过 Commands/MCP 独立试算一个矩形外框内的一个八点原生 U 岛。从「加工 → 区域边界复核…」核对原对象后，也可另填[「正交 U 岛离线配方…」](docs/engraving-intent.md#桌面填写正交-u-岛离线配方)，试算并按层查看实际切线。原凹道有切线不代表完整清料；不画虚拟连接，不保存或输出设备文件。也可在同一张 R12 图上[与一道有向沿线并列复核](docs/engraving-intent.md#r12-导入后并列复核沿线与正交-u-岛)，两道工件坐标、刀具及动作仍独立。

Commands/MCP 也可[离线复核原生正交 L 外框与两个明确的矩形岛](docs/engraving-intent.md#正交-l-外框内两个矩形岛)。桌面在「加工 → 区域边界复核…」明确核对这三个原对象后，可打开[「正交 L 外框与双矩形岛离线配方…」](docs/engraving-intent.md#桌面填写正交-l-外框与双矩形岛离线配方)，先明确填参核对，再单独试算。同排经过两岛会保留三条独立切段，按层只显示两原臂和两岛都已复核的实际切线，不画虚拟空移。可能留余料，不保证完整清料；可另查当前单道预览的明确样点，不保存或输出设备文件。

用 MCP [并列复核沿线与清料](docs/engraving-intent.md#并列复核一道沿线和一道矩形岛)，可在同一修订查看一道沿线与一道单矩形岛、双矩形岛、单个正交 L 或 U 岛，或正交 L 外框与一个／[两个矩形岛](docs/engraving-intent.md#r12-导入后并列复核沿线与-l-外框双矩形岛)的离线试算。R12 可[明确选毫米导入后另行标注](docs/engraving-intent.md#r12-导入后并列复核沿线与正交-l-岛)，不从图层或文件名猜角色。双岛须明确两个原始 ID，并使用同序的已核对区域。两道保留各自工件坐标及动作，任一项失败都不返回部分路径；不补跨工序连接、不保存或导出。
可用 [`prepare_engraving_recipe_pair`](docs/engraving-intent.md#一次准备两道配方的交接-json) 一次准备两道参数，缺项按道列出，齐全后直接复制 `handoff_json`，不用手抄摘要；准备不会试算。[跨会话保留两道配方](docs/engraving-intent.md#保留两道配方预设与重新绑定)可手工复制预设 JSON；重开图纸后须明确重新绑定到原稳定 ID 和同一几何、再核对当下条件，不能沿用旧刀路或整组摘要。桌面能在核对交接后手动复制，再到同窗「配方预设」页粘贴、重绑和载入新交接，不读写文件。桌面从「加工 → 两道离线配方复核…」[粘贴交接参数、先核对再试算](docs/engraving-intent.md#桌面交接和逐道查看)，逐道分页核查真实工件 XYZ 与有向圆弧，不修改工程。 以上六种清料组合也可与一道沿线[从空白表单准备交接](docs/engraving-intent.md#桌面用表单准备两道交接)，不用手写 JSON；先明确选清料模式和顺序，双岛按第 1、2 个原 ID 交接。

[离线深度配方](docs/mixed-depth-recipe.md)可另存直弧线稿的工件原点和深度锚点；重开相同工程，核对原图形后再复算。
[理想 V 槽理论宽度](docs/mixed-v-groove-width.md)可顺同一条直弧线稿复核深度与截面宽度，不推断实际切削。
[按目标槽宽反算深度](docs/mixed-v-groove-target-width.md)可先指定设计宽度，再用同一模型正算对照，不修改图纸。
[核对设计槽宽](docs/mixed-v-groove-width-check.md)能报告在哪些位置偏宽、偏窄或落在数值边界，不修改现有深度设计。
[整段槽宽验收](docs/mixed-v-groove-width-span.md)能定位两端之间的宽峰或窄点，不必事先猜检查位置。
[多线稿槽宽验收](docs/mixed-v-groove-width-batch.md)在同一工程一次核对最多 8 条独立线稿，保留逐条结果，不改图纸。
[另存槽宽验收方案](docs/mixed-v-width-review-plan.md)后，重开项目可按原标准复核；线稿几何有改动会明确拦下。

[三工序木雕样板](docs/mixed-wood-sample-acceptance.md)用同一幅 DXF 验证圆袋、钻孔、外轮廓的离线审核和保存重开。移动图纸中的孔，只让对应的钻孔工序过期。 MCP `cam_check_setup` 可按当前工程与版本[预检多工序设置](docs/mixed-wood-sample-acceptance.md#多工序设置预检073)：原点、毛坯、虚拟安全高度不一致或工序过期会阻止通过；刀径不同只提示，不重算刀路、不修改工程。

MCP `check_part_measurements` 可[复核二维图纸尺寸与手填实测值](docs/part-measurement-acceptance.md)：矩形宽高、指定圆孔直径和两圆心距离，按当前工程版本逐项对照明确的毫米公差。未量测不算通过；不改图、不生成机床程序。 可用 `save_part_measurement_report` [另存版本化量测记录](docs/part-measurement-acceptance.md#量测记录文件079)，不覆盖文件，也不把手填数值当成实物合格证明。 空工作区可用 `verify_part_measurement_report` [独立核对记录](docs/part-measurement-acceptance.md#独立回读量测记录080)的误差、判定和可选可信 SHA-256。

### 灰度浮雕高度预览

在「加工 → 灰度浮雕高度预览」打开 8 位不透明灰度 PNG（每边 2–128 像素，文件最多 1 MiB），设定毫米宽、高、黑色 Z 和白色 Z，查看俯视高度图及四角读数。黑到白线性映射 Z，不自动旋转、不重采样，不接受 RGB、透明、16 位、数据块校验失败或不完整的图片。它只用于预览，不把数据写进工程、不输出网格或刀路。MCP `relief_preview` 在项目目录内读取图片，返回毫米采样坐标和逐行 `z_mm`；第一行是上侧 Y=高度，最后一行是下侧 Y=0，X 从左到右递增，两端都落在工件边界。

「加工 → 灰度浮雕剖面」对同样的 PNG 输入两组工件毫米坐标，按起点至终点取 2–512 个等距采样（含两端），显示距离–Z 曲线和读数。MCP `relief_section` 返回 `samples` 中的 `distance_mm`、`xy_mm` 和 `z_mm`；网格间用双线性插值，端点越界或重合时拒绝，不外推、不修改工程。显示的高度范围是本次取样范围，不是曲线的连续极值。

「加工 → 灰度浮雕导出 OBJ」用同一高度图输出三角网格，默认不加底、不封边、不生成刀路。每个像素对应一个顶点，每格两面，按左上到右下剖分；从 +Z 看面为逆时针。OBJ 数字按毫米写入（查看器可能不识别单位注释），网格内按三角面线性变化，不等同于双线性剖面。MCP `relief_export_obj` 另需 `output_path`，输入输出都须在工作区内。请填写新的 .obj 文件名，输出目录须支持同目录硬链接（例如 NTFS）；不覆盖、不改工程。

导出时可选填「底面 Z (mm)」，或通过 MCP 提供 `base_z_mm`。底面 Z 必须在 ±1,000,000 mm 内，且至少比实际最低采样点低 0.000001 mm；工作台用平底和垂直侧壁封闭网格，不修改上表面。留空或省略保持开放。

「加工 → 灰度浮雕网格量测」和 MCP `relief_measure` 共用 OBJ 的三角剖分，不导出、不写工程。报告边界、实际顶部高度范围和上表面积（不含侧壁及底面）。提供有效 `base_z_mm` 时，按每个三角面到平底的线性厚度积分，得到模型体积；未设底面时体积为 `null`，不是 0。

「加工 → 灰度浮雕裁剪 PNG」和 MCP `relief_crop_png` 按左上零基像素 `left_px`、`top_px` 及 `width_px`、`height_px` 生成新的灰度 PNG。每边至少 2 像素，原样保留像素，不缩放、不覆盖。MCP 的 `path` 和 `output_path` 必须在工作区，目标目录须支持硬链接。PNG 不保存毫米定位或 Z 映射；若需保留原步距，新工件尺寸 =（新点数 − 1）× 原步距，读取时沿用原黑白 Z。

「加工 → 灰度浮雕等高线」和 MCP `relief_level_preview` 用给定 `level_z_mm` 与 OBJ 同一三角网格求交。返回毫米 XY 线段、不拼接、不生成图元或刀路。共面三角形只显示区域外边界，不绘制内部边或填充，单点接触不输出。无交线返回空结果；单层超过 4096 段返回错误，请先裁剪，不截断。

在等高线窗口勾选「拼接线段，标出分岔」，或使用 MCP `relief_level_paths`，只沿完全相同的共享端点拼接，分岔处停住，不把邻近点自动吸合。返回每条路径的 `points_mm` 和 `closed`；闭环的首尾点相同，并在 `junctions` 列出分岔的毫米坐标和度数。桌面用橙点标记分岔。不改变原线段命令，也不把路径写入工程。

在同一等高线窗口点「导出二维 DXF」，或调用 MCP `relief_export_level_dxf`（另传 `output_path`），可把无分岔的单层路径输出到新的 R12 DXF 的 `RELIEF_LEVEL_XY` 图层，保留开闭状态和原 XY 数值。文件为二维，选定的 Z 仅随 MCP 结果返回；R12 接收端需明确按毫米导入。空结果或有分岔不导出，不覆盖、不修改工程。

「加工 → 灰度浮雕多高度等高线」可用逗号分隔输入高度，在下拉框逐层查看。MCP `relief_level_batch` 的 `levels_z_mm` 是 1–12 个互不重复的毫米高度，按输入顺序返回，包括无等高线的层。所有层最多 4096 段，超限整次拒绝，不返回截断结果。原图只读取一次，不写文件或工程。

同一窗口的「导出分层二维 DXF」或 MCP `relief_export_batch_dxf`（相同参数外加 `output_path`），将非空高度投影到一个新的 R12 DXF，每个输入位置对应一个短图层名，例如 `RELIEF_Z_01`。结果的 `levels` 按输入顺序列出从 1 起的 `level_index`、精确 `level_z_mm` 和图层名；空层为 `null`，文件中不建空层。原 Z 不写进二维文件，需保留返回的映射；接收端按毫米导入。所有层均空或任一层有分岔则不生成文件，不覆盖、不改变当前工程。

MCP 的 `cam_inspect` 可只读预检矩形口袋的选区，先返回外框，再按 ID 返回明确选中的圆岛。

删除保存的离线工序时，桌面按序号与完整 ID 选择，确认框默认取消；MCP `cam_delete` 需要完整工序 ID 和当前版本。删除不改变图形或其余工序，可撤销。

## 文件互通

- `.cad.json` 读取 v1–v6，保留对象 ID。普通工程沿用旧写入版本，分组与来源用 v4、原生 Bézier 用 v5、含高度网格的工程用 v6。旧工作台不能打开新增版本。可在「文件 → 导入 JDP 5.21」或用 `import_jdp` 只读迁移已验证的 `0x5021` 二维工程。遇到其他版本或未覆盖的对象时，可在原版导出 R12 DXF。
- 「文件 → 预检 JDP 5.21」和 MCP `preflight_jdp` 可只读核查 `0x5021` 文件：分层报告可读图元、阻塞的记录和文件偏移，并把加工等尾部声明单列。即使前 20 条都是同一种问题，仍能定位每个已统计类型的第一处。不会更改工程或部分导入。参见 [JDP 导入预检](docs/jdp-preflight.md)与[合成样件往返验收](docs/jdp-plate-acceptance.md)。导入后可直接保存离线工序并重开，不需要先另存一次图纸；旧稿如误报过期，可核对后显式重算。 JDP 未知曲线的[独立对照样件与观察规约](docs/jdp-curve-reference.md)用于后续原版核对；[只读 DXF 核对器](docs/jdp-curve-reference.md#用只读核对器检查交换-dxf059)可检查这三种对照轮廓的单位、闭合和尺寸，不代表新增兼容。
- MCP `inspect_jdp_layer_blockers` 可[按确切图层分页定位阻塞对象](docs/jdp-preflight.md#指定图层阻塞定位081)，返回原层序号、父记录字节范围及首个问题；不读未知几何、不导入或生成刀路。
- 已确认的开放类型 3 三次 Bézier 可[原样导入和保存](docs/s06-jdp-curve-record.md)，保留原节点、控制柄和方向，不折线化。MCP `inspect_jdp_curve_record` 另可核对原始点及标记。未知、闭合或混合子段仍不部分导入；这项不输出 Bézier DXF 或刀路。
- 含分组、浮雕及已有路径的 JDP 可走[单独的「仅导入二维设计」入口](docs/s07-jdp-design-sections.md)。已支持的二维图元和组进工程；浮雕采样和已有路径另行只读查看，不会成为加工工序。
- 「文件 → JDP 5.21：追加浮雕网格…」或 `import_jdp_height_grid` 可把一个浮雕存入当前工程。原点、间距、原始高度和颜色字节保存重开不变；来源 Z 基准未确认时不猜，已有刀路不导入。[高度网格用法](docs/s08-height-grid.md)
- 「加工」菜单可[从灰度 PNG 建浮雕、按掩膜编辑并旋转查看线框与截面](docs/s09-height-design.md)。修改先预览再确认，可撤销；视图不改图纸，不生成刀路。 小数边界可按设计坐标输入；不扩大真实越界的容差。
- MCP `compare_jdp_dxf_primitive` 可[核对 JDP 与 R12 DXF 的一条直线或一个圆](docs/jdp-dxf-primitive-compare.md)，按明确毫米公差检查端点或圆周偏差，不写图纸和刀路。
- MCP `compare_jdp_dxf_arc` 可[对照 JDP 与 R12 DXF 的独立圆弧](docs/jdp-dxf-arc-compare.md)，区分跨零短弧与共端点的长弧，报告保守毫米上界，不改图纸。
- MCP `compare_jdp_dxf_rounded_rectangle` 可[对照 JDP 与 R12 DXF 的圆角矩形闭环](docs/jdp-dxf-rounded-rectangle.md)，分四边四角比较原始几何，不按宽高近似或修改工程。
- [双源圆角木件验收](docs/jdp-rounded-cam-roundtrip.md)从 JDP 和 R12 分别导入，复核顺时针外补偿、三个深度、逐段审核和保存重开。
- MCP `inspect_rounded_reference_evidence` 按[只读证据清单](docs/jdp-rounded-reference-evidence.md)核对 100×60 R5 样件的双源 SHA-256 与原始几何；不认证来源，不代表实际设备验收。
- MCP `verify_rounded_reference_toolpath` 可[核对既有的圆角样件离线刀路审核文件](docs/jdp-rounded-toolpath-binding.md)是否属于这两份图纸；按三个深度逐段复算，两份图均须匹配，不重新生成刀路。
- MCP `compare_jdp_dxf_open_line_arc_chain` 可[只读对照两份开放描线](docs/jdp-dxf-open-chain.md)的直线、真圆弧、直线，允许整链反向，报告首次超差段。
- [双源沿线验收](docs/jdp-open-cam-roundtrip.md)逐层核对 JDP 或 R12 描线的三段离线刀心、虚拟空移与保存重开，不是设备程序。
- [沿线审核真弧复核](docs/on-line-arc-readback.md)独立复算半径、带符号扫角和跨层一致性，通过不等于与源图相符。
- [S11：轮廓诊断、修整与角色](docs/s11-contour-repair.md)：定位断口、重复和交叉；拼接、修剪和偏移须预览确认。沿线、区域、外框、忽略由用户指定并写入工作台工程。
- [S10：R12 双幅二维图](docs/s10-r12-import.md)无单位时明确选毫米并保留图层状态；原位导入真弧、凸度、开闭，不自动拼接、居中或丢对象。纸空间图元和不支持的模型对象会阻止整次导入。
- 「文件 → 预检 DXF」和 MCP `preflight_dxf` 在不换工程、不写文件的情况下核对普通 DXF。报告文件单位来源或需显式选择的单位、模型空间类型/图层计数以及不支持的对象；问题示例最多 20 条，类型和图层各限 32 组，其余单列总数。没有有效单位时，尚未做完整的几何检查。选择与正式导入相同的 `source_unit`、`preserve_layer_state`；预检不跳过问题对象，也不自动导入。桌面可在同窗口选择[图块展开、直角旋转和文件里的等比倍率](docs/dxf-translated-blocks.md#桌面确认导入050)，重新预检通过后才可点击「按本次预检设置导入」。
- MCP 预检与导入可显式传入 [`spline_tolerance_mm`（毫米）](docs/dxf-spline.md)，把支持的开放或闭合二维三次样条转换为保留原图层的折线。开放样条支持部分多跨度曲线；闭合仅接受首尾精确同点的单跨度。默认仍拒绝样条；可先核对预检的近似对象与顶点计数。
- MCP 也可独立传入 [`ellipse_tolerance_mm`（毫米）](docs/dxf-ellipse.md)，预检及导入标准的二维完整 DXF 椭圆为闭合折线；保留图层和色号，不自动封闭椭圆弧。
- DXF 椭圆弧另用 [`ellipse_arc_tolerance_mm`](docs/dxf-ellipse.md#开放椭圆弧) 显式导入；如今只支持非绕回的二维弧段，保留原端点和开放状态。
- MCP 可用 [`flatten_translated_blocks: true`](docs/dxf-translated-blocks.md) 预检及展开只平移的内部二维图块；再给 `allow_quarter_turn_blocks: true` 才允许精确的 90°、180°、270° 旋转；另设 `allow_uniform_scale_blocks: true` 可按文件里严格一致的正 XY 倍率展开。两个选项互不替代。不支持的引用阻止整图。参见[混合倍率四孔板离线验收](docs/rotated-block-plate-acceptance.md#混合倍率四孔板053)。
- [曲边工件离线验收样件](docs/curved-part-acceptance.md)演示从 DXF 曲线导入、闭合外框到核对补偿和回读工程；不产生上机程序。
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
