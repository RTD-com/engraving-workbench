# 森鑫墨琢 · SenxinCraft

桌面标题显示工程名和产品名，安装版另显示版本号。沿用现有工程格式、启动文件名和 MCP 配置。

[二维内置助手（A-219）](docs/a219-builtin-assistant.md)：从“视图 → 内置助手”为本机选区起草平移或轮廓角色任务，或选择模型、逐次核对外发内容。助手和外部 MCP 共用工程，编辑先预览、经人工确认后可整批撤销。

[整图原序与角色清单（A-218）](docs/a218-sheet-inventory.md)：查缺件、角色冲突与未分类对象；按稳定 ID 和原序互查。补件只重读已明确核对过的原 R12，桌面确认后才恢复。

[行业设计工具与装饰圆阵（A-217）](docs/a217-industry-design.md)：查看木牌、发饰与鞋形图案可以复用的二维命令，或在单个圆/矩形内排放独立真圆；需要原版专用插件的部分另列，不生成钻孔或机床路径。

[用户图库、批量文字与纸面预览（A-216）](docs/a216-artwork-and-paper.md)：保存自己的图样、按行列生成不同编号，以毫米核对纸面比例；不会给打印机或机床发任务。

[图面排版（A-210）](docs/a210-design-layout.md)：按参考对象对齐、匹配尺寸，保持整组均分间隔；也可在明确的矩形边界内有序排放闭合样件。只改二维设计，不生成加工文件。

设计图形先试算再确认：见[二维精确变换、基点与阵列（A-209）](docs/a209-transform.md)。

[二维区域诊断与保留原件的布尔提案（A-208）](docs/a208-region-topology.md)：查看外环、孔、岛、接触和重边；独立核对结果后再确认。

[二维几何修整（A-207）](docs/a207-design-repair.md)：先选边界或保留侧，再预览修剪、延伸、倒角、拼接或设计线偏移；AI 提案由桌面确认。

[原生节点编辑（A-206）](docs/a206-native-node-edit.md)：在编辑菜单拾取或直接拖动锚点、控制柄；AI 可提出同样的节点改动，需桌面复核确认。

[文件交换能力与损失预检（A-205）](docs/a205-file-exchange.md)：从文件菜单或 MCP 查实际读写方向，确认单位与整图/选层范围，再另存 R12 几何副本。

[S01 开发样件适配](docs/s01-dev-fixtures.md)可在没有私库时生成三种基础样件及双峰浮雕、双幅缺陷图和旋转增减孔变体。

[S03 工程数据和来源](docs/s03-project-metadata.md)保留已有工程格式读取；新工程元数据可保存分组、来源单位及已应用的坐标变换。

**产品目标**是做一款可独立安装和使用的 Windows 精雕软件。以北京精雕 JDPaint 5.21 为首个对照版本，逐项对齐功能、操作习惯和结果。用户既能在桌面直接操作，也能让 AI 在同一工程中完成任务，逐步预览、确认和撤销。[产品目标与验收方法](docs/product-goal.md)

**当前主线**支持二维绘图与编辑、图片描线、部分 JDP 5.21 二维图形只读迁移、R12 DXF 互通和离线二维加工预览。桌面和 Codex 的本地 MCP 共享工程、选区和撤销历史。原版等价性需逐项实测，当前预览不输出机床程序。

[桌面与 MCP 的统一命令清单（A-101）](docs/a1-command-catalog.md)：在「视图 → 命令清单…」只读检查入口、单位、当前条件及桥接对应，不会触发命令。

[工程生命周期（A-102）](docs/a1-project-lifecycle.md)：取消打开或导入不会清空旧图；只读原件请另存新文件。窗口关闭与「文件 → 退出工作台」使用同一道保存保护。

[工作面板与布局恢复（A-103）](docs/a1-workspace-layout.md)：在「视图 → 工作面板」打开属性、图层或已保存工序，拖动标题停靠，重置只动窗口。底栏“可连接”仅表示本地监听，不表示 AI 已接入。

[命令搜索、入口与键盘（A-104）](docs/a1-desktop-actions.md)：从「视图」菜单或顶部「视图与选择」进入命令清单，查中文名、ID、键位，定位原菜单或工具栏；定位不执行。编辑、弹窗和输入法优先接收自己的按键。

[工具切换与取消（A-105）](docs/a1-command-state.md)：切命令后迟到的点击无效；中键平移不拾取点，换绘制层清除旧拾取及预览，数值表单可继续填写。

[二维视口与坐标（A-106）](docs/a1-view.md)：支持全图、选区、两角局部、中心或光标缩放、中键平移、上次观察及重画；底栏显示毫米坐标，不更改工程历史。

[选择与拾取（A-107）](docs/a1-selection.md)：普通方向框选保持原行为，Shift 点选/方向框选追加；通过「查找和确认候选对象」按鼠标位置、原始色号过滤，明确替换、加选或减选。

[捕捉、正交与点输入（A-108）](docs/a1-snap-input.md)：底栏显示实际捕捉和参考对象；鼠标画线及多段线支持正交，“输入坐标…”可精确输入绝对、相对或极坐标。

[图层与属性（A-109）](docs/a1-properties.md)：工作面板列多选混合属性、完整层状态和组定位；批量改色须明确指定，不默认覆盖混合值。

[编辑事务与历史（A-110）](docs/a1-history.md)：整批编辑审阅列全批初值、末值和抵消，分别核对已存工序依赖；显示实际可撤销、重做步数，净零确认保留已有重做。

[Codex 接入与当前选区复核（A-111）](docs/a1-handoff.md)：从「视图 → Codex 交接复核…」核对工作区键、工程、修订、有序选区和对象高亮；MCP 使用 `get_document(review_selection=true)` 显式读取相同上下文。只读，不确认任何写入；监听和实际请求处理区分。

[结构化指令与参数核对（A-112）](docs/a1-intent.md)：MCP 的 `validate_edit_intent` 仅核对同一工作区和当前有序选区中明确的对象 ID、毫米平移及轮廓角色；不猜单位、目标，不生成预览票据或实际编辑，原中文向导和 S29 保持。

[外部试算与本机确认（A-113）](docs/a1-confirm.md)：既有 S29 预览可选带入 A112 的工作区、选区代数、毫米单位及指令摘要；在「Codex 交接复核」明确接回同一真实票据，仅本机审阅按钮能应用。过期、换参、取消、改选和断开本地监听都不重放；只编辑内存，不保存或重算。

[编辑影响与独立重算（A-114）](docs/a1-impact.md)：同一试算区分实际新增过期、原过期、未知、无关和具名方案；从「加工 → 工序影响复核…」只读查看当前状态，明确打开原工序的重算入口，另行预览和确认。不会随图形编辑或检查自动计算、启停或导出。

[MCP 连接与隐私（A-115）](docs/a1-privacy.md)：状态栏分辨实际本地监听、真实短请求、已知中断与未知持久客户端；`get_bridge_status` 是最少字段只读探针，无项目/令牌数据。已知未完整送达仅撤当次明确 managed 票，不重放写入；原模型建议按次授权不变。

[本机工程恢复（A-116）](docs/a1-recovery.md)：独立有界恢复仓定期记录已提交的未保存图纸，完整清单原子发布；启动可明确预览、另存为新工程或忽略。原件、当前工程保存点和 AI 票据不被自动恢复/覆盖；故障保留上一完整记录。

[操作帮助与错误引导（A-117）](docs/a1-feedback.md)：「帮助 → 操作与故障帮助…」用真实命令目录定位现有入口；基础操作、数值表单及中文/整批编辑的已知错误给出安全原因和纠正位置。复制诊断仅含固定类别和有界步骤，不包含原始路径、凭据、对象或任务。

[普通木牌二维图纸跨入口联验（A-118）](docs/a1-workflow.md)：新增两套非同构公开合成图的真实 Qt 鼠标和 SDK stdio 联验源码，覆盖实际图层/选区/本机审阅确认、共同历史、保存重开及 ABA/陈旧上下文拒绝。真实 Codex、Windows 和本地验收仍待执行，不新增操作权限。

[Windows 11 x64 独立安装程序源（A-119）](docs/a1-candidate.md)：提供中文安装向导、原生桌面/MCP 入口及自带核验运行时的构建定义、明确用户路径、版本绑定、升级回退与登记文件真实卸载。普通最终用户不需要 Python 或 Codex；成品编译、签名及 A118/Windows 原生验收仍由本地完成，当前未提供/发布 EXE。

[安装器分发加固与复核（A-509）](docs/a509-distribution.md)：实际冻结 Git blob/原档案/候选与独立下载件的只读核对、Windows 目标及依赖矩阵、签名/原生证据缺失明确阻断、脱敏安装诊断；修补 Qt 用户数据根重叠和大型所有权登记上限。Win10/7 待独立评估，未完成本地 A118/A120、原生签名及正式分发验收，不称已发布。

[依赖许可、来源与数据隐私（A-512）](docs/a512-distribution.md)：独立核对实际原档案与运行成员、许可通知身份、本地许可和数据审核记录；缺项拒绝分发，公开诊断不含原文/私有路径。现有按次模型审阅、手工与 MCP 权限不变；许可权、Windows 和正式发布仍待本地核实。

[用户入门、公开练习与故障支持（A-513）](docs/a513-user-guide.md) · [内置助手与外部 Codex 分流练习](docs/a513-assistant-practice.md) · [故障、恢复和隐私反馈](docs/a513-support.md)。两份 R12 入门图和一份含可编辑文字、关联标注的二维整图；练习从空白构图、修图到以毫米独立读回几何交换副本。指南交付不等于两种环境已经验收或软件可发布。

[按层读取 JDP 原始设计（A-204）](docs/a204-jdp-design-layers.md)：鼠标或 AI 按图层与组内原序查看组合对象，并可明确只取一个设计层；未知记录不臆造，既有刀路不当设计。

[基础图形与约束（A-202）](docs/a202-basic-drawing.md)：鼠标画点列、三点圆、解析椭圆、多种正多边形、圆角矩形与具名双线；查看内部批绘输入、明确近似和导出范围。

[二维几何约定与精度报告（A-201）](docs/a201-geometry-conventions.md)：单选对象查看毫米单位、图纸方向、闭合语义和数值表示损失；桌面属性与现有 `get_entity` 的只读选项共用报告。不是原版或机床精度验收。

[发布版本](https://github.com/RTD-com/engraving-workbench/releases) · [变更日志](CHANGELOG.md) · [参与开发](CONTRIBUTING.md) · [反馈问题](https://github.com/RTD-com/engraving-workbench/issues)

## 安装与启动

需要 Windows 和 64 位 Python 3.12。下载安装包可从 Releases 获取 Wheel。也可克隆仓库，在仓库根目录用 PowerShell 创建项目环境。

```powershell
py -3.12 -m venv .venv
& '.\.venv\Scripts\python.exe' -m pip install -r requirements.lock
& '.\.venv\Scripts\python.exe' -m pip install --no-deps -e .
& .\start.ps1 -Workspace .
```

安装 Wheel 后可用 `engraving-workbench --workspace .` 启动。源码启动脚本也可接收 `-Drawing` 和 `-SourceUnit mm` 来打开 DXF 或已支持的 JDP。工作区决定 Codex 本地文件命令的范围。对同一工作区的路径别名按实际目录判断；解析后指向工作区外的文件或导出目录仍会被拒绝。

使用滚轮缩放、中键拖动平移、左键点选或框选。普通左键从左往右拖框只选完全在框内的对象，从右往左也选与框相交的对象；拖动途中改向会更新命中规则。按 Ctrl 拖框仍沿用原来的全包加选。`F` 适合窗口，`Ctrl+A` 全选，`Esc` 清空选区。右侧显示全图或选区的精确毫米外框。直线、圆和矩形均保留数值表单，也可从「绘制」菜单直接用鼠标画图。

选中图形后，在「变换」中使用定距复制、旋转、镜像或等比缩放。坐标与位移以毫米输入。旋转的正角度沿逆时针，镜像轴由两点确定，缩放倍率 2 表示 200%。旋转、镜像和缩放的表单提供「保留原件」。按 `Alt` 聚焦菜单，用方向键切换后按回车展开。

顶部工具栏采用磨砂样式。「绘制与编辑」「视图与选择」独立于主菜单，鼠标停留或点击即可展开；也可用 Tab 聚焦后按空格打开。左侧不再占用画布，右侧属性面板保持不透明。窄窗口会自动收起属性面板，可从「视图 → 显示属性面板」重新打开。最小窗口为 820 × 460 逻辑像素。

切换绘制、编辑或加工命令时，旧预览和未确认的请求会清除。拾取中按 Esc 返回表单并保留参数；缩放和最小化不会清除仍有效的预览。见 [S04 桌面操作与复验](docs/s04-desktop-command-state.md)。

## 绘制、修图与排版

[沿线排字（A-212）](docs/a212-path-text.md)：点选文字和设计基线，调整方向、字姿与位置。桌面确认后保留关联；可另行复核字体使用权，生成独立的设计轮廓副本。
[二维设计外观（A-213）](docs/a213-design-paint.md)：为同层闭环着色并保留孔和岛，单独调整描边、透明度与遮挡顺序；不改工艺边界或刀路。
[设计测量和关联尺寸标注（A-214）](docs/a214-design-dimensions.md)：临时量测不改工程；标注在本机确认后保存，随原图元更新，失联不猜测替代图元。

[可编辑文字母版（A-211）](docs/a211-editable-text.md)：鼠标定位横排或竖排文字，保留原文、字距、行距和指定字体；外部 AI 的提案由桌面确认。不同于生成字形轮廓。

「文件 → 新建工程」在当前窗口开始一个未命名的空白工程。旧工程有未保存修改时，先选择保存、不保存并新建或取消；默认取消，保存取消或失败也不会清空当前工程。打开与导入的原规则不变。[本地复核](docs/v12-blank-canvas-regression.md#同一窗口新建空白工程)

[同一空白窗口的六图元鼠标练习与回归](docs/v12-blank-canvas-regression.md)：外框、圆孔、开放线弧、开闭折线、撤销与保存重开。[从自建 R12 导入到鼠标修整和重开](docs/v14-imported-mouse-workflow.md)：明确单位、诊断行定位、修剪、拼接和闭合，保留原有开放笔画。

- 「绘制 → 鼠标画直线」先在画布点起点，移动鼠标看预览，再点不同的终点提交一条真实直线。两点可捕捉；底栏「取消绘制」或 `Esc` 可结束草稿。原「绘制 → 直线」保留精确坐标输入。
- 「绘制 → 鼠标画三点圆弧」先点起点和弧必须经过的一点，移动鼠标看真圆弧预览，再点终点。三点不得重合或共线；终点无效时可继续重选。底栏「取消绘制」或 `Esc` 清除草稿。沿用原圆弧的存储表达，这个画图动作不指定走刀方向。原「三点圆弧」仍可输入精确坐标。
- 「绘制 → 鼠标画圆」先在画布点圆心，移动鼠标看圆的预览，再点圆周上的一点提交。圆心和圆周点均可捕捉；重合时保留圆心供重选。底栏「取消绘制」或 `Esc` 清除草稿。原「绘制 → 圆」继续用于输入精确圆心和直径。
- 「绘制 → 鼠标画矩形」在画布依次点两个对角点，方向不限。移动鼠标可预览，第二个角必须同时改变 X 和 Y，提交后是一条四边闭合多段线。底栏「取消绘制」或 `Esc` 可清除草稿。原「绘制 → 矩形」保留精确尺寸输入。
- 「绘制 → 圆角矩形」输入左下角、宽高和统一圆角半径，可先预览再提交。生成一条闭合多段线，含四条直线和四段精确 90° 圆弧；半径必须小于短边的一半。MCP 用 `create_rounded_rectangle`，尺寸以毫米计。若当前坐标精度无法保留宽高、相切点或圆弧的圆心和半径，预览和提交都会拒绝，不改工程。
- 「绘制 → 连续多段线／连续闭合轮廓」在画布逐点输入。开放多段线至少两点，闭合轮廓至少三点，均要求不同的点。点够后，单击底栏的「完成绘制」或「闭合轮廓」，一次提交一个对象；也可单击「取消绘制」清除草稿。仍可用 `Enter` 完成、`Esc` 取消。三点圆弧、正多边形和文字转轮廓也可从画布拾取参数。底栏默认捕捉端点、中点和圆心，勾选「交点」加入交点候选。
- 「绘制 → 约束直线」提供角度、角平分、圆弧公切线、圆弧直线垂线，以及按距离、过点、切圆弧的三种平行线。先选择模式并拾取参照，再预览并选择结果。多段线可拾取一个直段或弧段作为参照。
- 「绘制 → 逐段多义线」从起点逐段添加直线、圆弧或样条。填写参数后可预览当前段，再点「添加本段」。可以撤回一段重画，最后选择开放或闭合并一次提交。平滑连接使用前段末端切向，自动连接接续可见且未锁定图层中已有开放多义线的重合端点。
- 「约束圆弧」提供两点、圆心半径角度、圆心半径弧长，以及与一个至三个图形相切等模式。「样条曲线」输入通过点，可指定开放样条两端的切向。「双线」沿逐点绘制的中心路径生成两条边，宽度为两边的间距。
- 用「绘制 → 精确多段线」按行填写毫米坐标和凸度，每行为 `X, Y[, bulge]`。可选择闭合并先预览。预览在视口之外时会适窗，确认后才添加一个可编辑轮廓。Codex 的 `create_polyline` 也接受 `preview: true`。
- 在「编辑 → 轮廓」使用拼接、闭合、断口检查、节点编辑、打断、分解、修剪、延伸、圆角、倒角、偏移和布尔运算。断口检查中点一行可在画布高亮涉及的原图对象，不改变选区；点击「全部问题点」返回总览。[拼接前核对加工角色](docs/s11-contour-repair.md)：所有原件须为同一角色或均未分配。「鼠标拼接…」可逐条点选开放曲线，无需预选；分叉须明确取舍，预览后确认。「鼠标闭合…」点一个开放轮廓，预览后以直边接首尾，不吸合或移动端点。「鼠标修剪…」无需预选，可逐条点边界，再点目标与待移除段，预览后确认。「修剪」保留圈选和坐标用法；换目标须重新拾取。原目标标为「忽略」时，裁剪后保留的每个片段仍为「忽略」。延伸可直接拾取端点。布尔表单勾选主体，其余选中轮廓作为工具。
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
[双木牌全层离线清单](docs/paired-plaque-check.md)把两件全部层深、计数和工件范围原子另存为独立文件。
[复核双木牌交接清单](docs/paired-plaque-verify.md)按两份可信摘要与当前工程只读比对每层真值。
[真圆角双孔木板](docs/rounded-board-preview.md)从指定的三个图元核对两孔的真实弧壁、再做先孔后外形的离线分层预览。桌面也可在「加工」菜单[打开真圆角双孔木板预览面板](docs/rounded-board-desktop.md)。
[双孔板加直刻线](docs/rounded-board-engrave.md)通过内部命令检查整条刻线与真圆角和两孔的净距，分别预览浅刻、孔与外框，不写工程。 桌面也可从「加工 → 真圆角双孔木板刻线预览…」[切换两个阶段和各层深度](docs/rounded-board-engrave-desktop.md)。
[桌面复核双木牌交接清单](docs/paired-plaque-check-desktop.md)把两份摘要核对放进「加工」菜单，文件或图纸变更即撤下旧结果。
[木牌两阶段离线审图 SVG](docs/capsule-layer-review.md)由内部命令返回，两阶段可各选一层，并排共用同一工件坐标与比例。桌面可在按图层预览面板[另存这张 SVG](docs/capsule-review-save.md)。
[配对核验分层木牌的刀路归档](docs/capsule-layer-handoff.md)可对照当前四图层，一次核对独立的刻纹与双孔外框报告的全部深度。

### 单行文字排版

「绘制 → 文字转轮廓」支持输入毫米附加字距，在基线锚点左对齐、居中或右对齐。字高是字体标称高度，对齐按字体的排版宽度而非字形外框；字距默认 0，仍使用字体原有间距。附加字距为非负且不超过字高 16 倍。预览不写工程，确认后生成可撤销、可保存的闭合轮廓，不保留可编辑文字。MCP `create_text_outlines` 使用 `alignment`（`left`/`center`/`right`）、`letter_spacing_mm` 和原有 `baseline_mm`；仍需本机安装指定字体。

## 图片逆向描线

1. 选择「文件 → 导入图片描线…」打开 PNG、JPEG 或 BMP。右侧显示中心线、底图透明度和描线提示。「限定范围」使用图上的两个对角点，适合选取单个正投影视图或处理超过 800 万像素的图纸。调整阈值或反色后点击「重算中心线」。
2. 点击「两点标定」，在原图取已知长度的两个端点，输入毫米值。用「复核尺寸」测另一条边或孔径。「标定线对齐 X 轴」可把两点方向用作图形方向。
3. 在列表或画布选中路径，将文字、尺寸线和引出线改为「标注」。可选中区域内的完整路径、在交叉点附近分段、补接开放端点，或把确认无需的路径设为「排除」。提示可按编号定位。放大叠图后确认完整性。
4. 点击「应用线稿」把几何写入独立的主体和标注层。一次撤销或重做处理整批。另存 `.cad.json` 可重开编辑生成的几何和图层。底图、标定和复核状态在当前描线会话中使用。
5. 点击「导出图层」或「文件 → 按图层导出 DXF」，勾选要写入文件的图层。可生成仅主体和带标注两份 DXF。在精雕导入时选择毫米、放于原位置，关闭自动居中和自动连接断点。

可用 [四孔板示例](examples/four-hole.png) 试跑。已标定、未复核的图会在面板提示。尺寸误差取决于原图和标定，合格精度以独立尺寸与样图测量为准。

## 在 Codex 中使用

启动工作台后，在本地 Codex 项目配置中注册 `engraving`。以下示例路径换成实际的 Python 环境和启动时的工作区。先用 [最小连接探针](docs/a1-privacy.md) 核对同一工作区，不必为检查连接读取工程或填写模型凭据。

```toml
[mcp_servers.engraving]
command = 'D:\Projects\engraving-workbench\.venv\Scripts\python.exe'
args = ["-B", "-X", "utf8", "-m", "engraving.mcp_bridge", "--workspace", 'D:\Projects\engraving-workbench']
```

`get_document` 返回写操作所需的 `document_id` 和 `revision`。过期或超时后，先读取当前状态再重试。

> 读取当前工程，在原点创建一个直径 10 mm 的圆，再导出为工作区里的新 DXF。

> 用我在画布选中的图形做 2×2 矩形阵列，X 步距 320 mm，Y 步距 250 mm。报告对象数和全图外框。

用 `join_contours` 拼接，`trim_contour` 和 `extend_contour` 修剪或延伸，`offset_contours` 和 `boolean_contours` 做轮廓运算。支持预览的命令可传 `preview: true` 查看几何。用 `get_selection` 读取画布已有选区。每次有效编辑生成一条撤销记录。副本分配新对象 ID，原地变换沿用原对象 ID。

用 `construct_line` 或 `construct_arc` 按约束绘制，两者的候选编号从 0 开始。`create_polyline_from_segments` 接收起点及各段的绘制参数。启用平滑连接后，已有上一段提供切向时，`chord_radius` 段可只传 `end_mm`，由切向与末点确定半径、方向和扫角。`create_spline` 按通过点绘制。闭合样条按弦长插值，首尾共用接缝处的切向。`create_double_line` 按中心路径和线宽生成双线。

- `start_image_trace` 接收项目内图片路径和 `settings`。例如 `{"roi":[154,116,481,262],"calibration":{"p0_px":[299,210],"p1_px":[432,210],"length_mm":80}}`。标定和选区也可在工作台里点取。
- `get_image_trace` 按作业 ID 查询。`offset` 和 `limit` 同时用于候选路径和提示的页。状态为 `loaded` 时底图已可显示，可调整选区或参数。状态为 `review` 时可核对分层与提示。
- `apply_image_trace` 准备将写入的毫米几何，不是自动提交。即使传 `confirm_issues=true` 也不能代替本机人工确认。确认后可用返回图层名另存 R12 的设计线稿。
- [A-215 非破坏性图像处理与描线](docs/a215-image-trace.md)：在原图坐标中框选、翻转、观察灰度或二值前景，分别提取中心线或内外轮廓；准备后的最终几何与写入后的几何一致。

选中一条开放圆弧，从「绘制 → 沿圆弧布字」按起点、居中或终点排版；可反向。每个字沿局部切线放置，不拉伸、不镜像。排版总宽不能超过弧长，但不会裁掉字形外伸。MCP `create_arc_text_outlines` 用圆弧的 `arc_entity_id`，无需 `baseline_mm`，可传 `reverse`。预览不写，确认只生成轮廓，原弧保留；不支持整圆或任意曲线。

## 离线二维加工预览

[U 形单凹口](docs/ai-cam-preview.md#单矩形凹口的正交口袋060)与 [L 形角缺口](docs/ai-cam-preview.md#l-形角缺口袋063)可在桌面加工面板、MCP 或 CLI 分别预览。[L 形 DXF 验收](docs/corner-pocket-acceptance.md)涵盖逐段核查、工程重开及 R12 原图回读。

[旋转图块四孔板示例](docs/rotated-block-plate-acceptance.md)覆盖偏置孔位、三层刀路、审核报告和图纸回读。

[图块四孔板验收示例](docs/block-plate-acceptance.md)说明如何从重复插入的孔块核对补偿、审核报告与原图坐标。

[椭圆带孔工件验收示例](docs/oval-part-acceptance.md)展示从绘图坐标到工件坐标的换算、预览核查和 R12 回读。
MCP `cam_audit` 的 `stock_sweep` 按理想圆刀的二维切削范围列出毛坯四边余量，负值表示越界。空移不参与计算，不能据此判断上机安全。

整周圆弧按预览的原始起点拆为两个连续半圆，逐段核查和导出的核查记录都保留该起点。

MCP `cam_audit` 可逐段核对闭环、线上、U/L 单凹口、无岛矩形与[无岛圆形口袋](docs/ai-cam-preview.md#无岛圆形逐段核查070)的刀路线段和屏幕预览动作；[矩形单圆岛](docs/ai-cam-preview.md#矩形单圆岛逐段核查074)另报每段的理想刀具余量，仅限即时核查；闭环及线上保留真圆弧。[等刀径孔可逐孔核查](docs/ai-cam-preview.md#逐孔核查066)，[支持钻孔离线报告](docs/ai-cam-preview.md#钻孔离线审核文件067)。

闭环起点参考可填工件坐标 X,Y，按距离选补偿后的既有节点。MCP 和 CLI 使用 `start_near_mm`，留空时省略此参数。

闭合轮廓可沿用原走向，或在补偿后指定顺时针、逆时针。MCP 和 CLI 使用 `direction` 字段，默认沿用原走向。

桌面「加工」面板、MCP 和 CLI 共用离线二维加工预览，支持分层轮廓、轴对齐矩形口袋、无岛圆形口袋、同心圆环口袋和等直径圆心钻孔。矩形口袋可以仅选外框，也可以加选最多 8 个圆岛。桌面与 MCP 可保存预览工序，编辑引用几何后工序会标为过期。输出限于工序和离线预览数据。 [AI 二维加工预览](docs/ai-cam-preview.md)。AI 可用 `list_entities` 按工程版本和图层分页发现导入后的对象 ID，不需要先在画布上选中。

MCP 的 `cam_inspect` 可只读预检矩形口袋选区，先返回外框，再按 ID 返回圆岛。

「凸多边形口袋：无岛」选择一条 3 至 128 个顶点的严格凸闭合直边多段线。MCP 和 CLI 使用 `convex_pocket` 与 `stepover_mm`。不接受弧段、自交或共线顶点。

「圆形口袋：偏心圆岛」选外圆和一个严格嵌套的偏心小圆。MCP 与 CLI 使用 `eccentric_pocket` 和 `stepover_mm`，跨岛处拆成两段。

圆环口袋选两个同心圆。在「加工 → 二维刀路预览」选择「圆环口袋：同心圆」，较小的圆作为岛。MCP 和 CLI 使用 `annular_pocket` 与 `stepover_mm`。

圆形口袋只选一个圆。在「加工 → 二维刀路预览」中选择「圆形口袋：无岛」，设置刀径和步距后计算。MCP 和 CLI 使用 `round_pocket` 模式与 `stepover_mm` 参数。

在「加工 → 查看保存的工序」选择已过期的工序，先点「重算预览」核对叠图，再点「确认更新原工序」。MCP 使用 `cam_refresh_preview` 后将返回的 `refresh_hash` 连同工序 ID 和相同的工程版本传给 `cam_refresh_commit`。原对象被删除时需重新创建工序。

「加工 → 删除保存的工序」按序号和完整 ID 选择工序，确认框默认取消。MCP 使用 `cam_delete`，提交完整工序 ID、工程 ID 和当前版本。删除只影响指定预览工序，可撤销、重做。

保存两道以上工序后，可在「加工 → 调整工序顺序」中上移或下移工序，点「确定」后保存工程。MCP 可用 `cam_list` 读取列表和版本，再用 `cam_reorder` 提交全部工序的完整 ID。排序支持撤销和重做，保留各工序的刀路与过期状态。

MCP `cam_export_audit_json` 可把同一份固定深度预览（含等刀径钻孔、无岛矩形和无岛圆形口袋）的完整核查保存为 [离线审核 JSON](docs/ai-cam-preview.md#保存离线审核报告)，不改工程，不输出机床指令。收到报告后，可用 `cam_verify_audit_json` 独立核查，不需要原工程。

[开放描线源图审核](docs/jdp-open-source-audit.md)可用 MCP `verify_open_chain_source_audit` 把既有离线审核逐层对上 JDP 和毫米 R12 原图；需提供三份文件的可信 SHA-256。只限单条开放直线—真圆弧—直线，不验证设备。

[单线变深剖面](docs/line-engraving-depth-profile.md)通过 MCP `inspect_line_engraving_depth_profile` 在一条直线上按指定比例检查几何深度，不保存工序、不输出机床程序。

[开放折线变深剖面](docs/polyline-engraving-depth-profile.md)通过 MCP `inspect_polyline_engraving_depth_profile` 按累计长度查看深浅，保留每个源顶点；限无弧开放多段线。

[开放真圆弧变深剖面](docs/arc-engraving-depth-profile.md)通过 MCP `inspect_arc_engraving_depth_profile` 按真实弧长插值深度并保留分段圆弧参数，不改工程或输出机床程序。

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
[离线深度配方](docs/mixed-depth-recipe.md)可另存直弧线稿的工件原点和深度锚点；重开相同工程，核对原图形后再复算。
[理想 V 槽理论宽度](docs/mixed-v-groove-width.md)可顺同一条直弧线稿复核深度与截面宽度，不推断实际切削。
[按目标槽宽反算深度](docs/mixed-v-groove-target-width.md)可先指定设计宽度，再用同一模型正算对照，不修改图纸。
[核对设计槽宽](docs/mixed-v-groove-width-check.md)能报告在哪些位置偏宽、偏窄或落在数值边界，不修改现有深度设计。
[整段槽宽验收](docs/mixed-v-groove-width-span.md)能定位两端之间的宽峰或窄点，不必事先猜检查位置。
[多线稿槽宽验收](docs/mixed-v-groove-width-batch.md)在同一工程一次核对最多 8 条独立线稿，保留逐条结果，不改图纸。
[另存槽宽验收方案](docs/mixed-v-width-review-plan.md)后，重开项目可按原标准复核；线稿几何有改动会明确拦下。

[三工序木雕样板](docs/mixed-wood-sample-acceptance.md)用同一幅 DXF 验证圆袋、钻孔、外轮廓的离线审核和保存重开。移动图纸中的孔，只让对应的钻孔工序过期。MCP `cam_check_setup` 可按当前工程与版本[预检多工序设置](docs/mixed-wood-sample-acceptance.md#多工序设置预检073)：原点、毛坯、虚拟安全高度不一致或工序过期会阻止通过；刀径不同只提示，不重算刀路、不修改工程。

MCP `check_part_measurements` 可[复核二维图纸尺寸与手填实测值](docs/part-measurement-acceptance.md)：矩形宽高、指定圆孔直径和两圆心距离，按当前工程版本逐项对照明确的毫米公差。未量测不算通过；不改图、不生成机床程序。 可用 `save_part_measurement_report` [另存版本化量测记录](docs/part-measurement-acceptance.md#量测记录文件079)，不覆盖文件，也不把手填数值当成实物合格证明。 空工作区可用 `verify_part_measurement_report` [独立核对记录](docs/part-measurement-acceptance.md#独立回读量测记录080)的误差、判定和可选可信 SHA-256。

### 灰度浮雕高度预览

在「加工 → 灰度浮雕高度预览」打开 8 位不透明灰度 PNG（每边 2–128 像素，文件最多 1 MiB），设定毫米宽、高、黑色 Z 和白色 Z，查看俯视高度图及四角读数。黑到白线性映射 Z，不自动旋转、不重采样，不接受 RGB、透明、16 位或不完整图片。它只用于预览，不把数据写进工程、不输出网格或刀路。MCP `relief_preview` 在项目目录内读取图片，返回毫米采样坐标和逐行 `z_mm`；第一行是上侧 Y=高度，最后一行是下侧 Y=0，X 从左到右递增，两端都落在工件边界。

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

## 文件互通

- `.cad.json` 读取 v1–v6 和带原序索引的 v22，保留对象 ID。普通工程沿用旧写入版本，分组与来源用 v4、原生 Bézier 用 v5、含高度网格的工程用 v6。旧工作台不能打开新增版本。可在「文件 → 导入 JDP 5.21」或用 `import_jdp` 只读迁移已验证的 `0x5021` 二维工程。遇到其他版本或未覆盖的对象时，可在原版导出 R12 DXF。
- 「文件 → 预检 JDP 5.21」和 MCP `preflight_jdp` 可只读核查 `0x5021` 文件：分层报告可读图元、阻塞的记录和文件偏移，并把加工等尾部声明单列。即使前 20 条都是同一种问题，仍能定位每个已统计类型的第一处。不会更改工程或部分导入。参见 [JDP 导入预检](docs/jdp-preflight.md)与[合成样件往返验收](docs/jdp-plate-acceptance.md)。导入后可直接保存离线工序并重开，不需要先另存一次图纸；旧稿如误报过期，可核对后显式重算。 JDP 未知曲线的[独立对照样件与观察规约](docs/jdp-curve-reference.md)用于后续原版核对；[只读 DXF 核对器](docs/jdp-curve-reference.md#用只读核对器检查交换-dxf059)可检查这三种对照轮廓的单位、闭合和尺寸，不代表新增兼容。
- MCP `inspect_jdp_layer_blockers` 可[按确切图层分页定位阻塞对象](docs/jdp-preflight.md#指定图层阻塞定位081)，返回原层序号、父记录字节范围及首个问题；不读未知几何、不导入或生成刀路。
- 已确认的开放类型 3 三次 Bézier 可[原样导入和保存](docs/s06-jdp-curve-record.md)，保留原节点、控制柄和方向，不折线化。严格导入在替换工程前复核工程和修订；读取期间改图即使已撤销，也会拒绝旧请求。MCP `inspect_jdp_curve_record` 另可核对原始点及标记。未知、闭合或混合子段仍不部分导入；这项不输出 Bézier DXF 或刀路。
- 含分组、浮雕及已有路径的 JDP 可走[单独的「仅导入二维设计」入口](docs/s07-jdp-design-sections.md)。检查区段时可分页查看二维阻塞对象。全部二维图元受支持时才将图形和组导入工程；浮雕采样和已有路径另行只读查看，不会成为加工工序。
- 另存重开后，用「文件 → 核对工程中的 JDP 来源…」或 MCP `inspect_project_jdp_sources` 查看某一导入实例当前保留的实体、图层和直接组。这里只认工程记录，不读取原件；没有记录的原文件身份、导入方式和当时排除的浮雕/路径数量显示为未知，不按 0 处理。
- 「文件 → JDP 5.21：追加浮雕网格…」或 `import_jdp_height_grid` 可把一个浮雕存入当前工程。原点、间距、原始高度和颜色字节保存重开不变；来源 Z 基准未确认时不猜，已有刀路不导入。[高度网格用法](docs/s08-height-grid.md)
- 「加工」菜单可[从灰度 PNG 建浮雕、按灰度或矢量掩膜编辑并旋转查看线框与截面](docs/s09-height-design.md)。修改先预览再确认，可撤销；视图不改图纸，不生成刀路。小数边界可按设计坐标输入；不扩大真实越界的容差。
- MCP `compare_jdp_dxf_primitive` 可[核对 JDP 与 R12 DXF 的一条直线或一个圆](docs/jdp-dxf-primitive-compare.md)，按明确毫米公差检查端点或圆周偏差，不写图纸和刀路。
- MCP `compare_jdp_dxf_arc` 可[对照 JDP 与 R12 DXF 的独立圆弧](docs/jdp-dxf-arc-compare.md)，区分跨零短弧与共端点的长弧，报告保守毫米上界，不改图纸。
- MCP `compare_jdp_dxf_rounded_rectangle` 可[对照 JDP 与 R12 DXF 的圆角矩形闭环](docs/jdp-dxf-rounded-rectangle.md)，分四边四角比较原始几何，不按宽高近似或修改工程。
- [双源圆角木件验收](docs/jdp-rounded-cam-roundtrip.md)从 JDP 和 R12 分别导入，复核顺时针外补偿、三个深度、逐段审核和保存重开。
- MCP `inspect_rounded_reference_evidence` 按[只读证据清单](docs/jdp-rounded-reference-evidence.md)核对 100×60 R5 样件的双源 SHA-256 与原始几何；不认证来源，不代表实际设备验收。
- MCP `verify_rounded_reference_toolpath` 可[核对既有的圆角样件离线刀路审核文件](docs/jdp-rounded-toolpath-binding.md)是否属于这两份图纸；按三个深度逐段复算，两份图均须匹配，不重新生成刀路。
- MCP `compare_jdp_dxf_open_line_arc_chain` 可[只读对照两份开放描线](docs/jdp-dxf-open-chain.md)的直线、真圆弧、直线，允许整链反向，报告首次超差段。
- [双源沿线验收](docs/jdp-open-cam-roundtrip.md)逐层核对 JDP 或 R12 描线的三段离线刀心、虚拟空移与保存重开，不是设备程序。
- [沿线审核真弧复核](docs/on-line-arc-readback.md)独立复算半径、带符号扫角和跨层一致性，通过不等于与源图相符。
- [S14 统一离线刀路](docs/s14-toolpath-model.md)在「加工 → 查看统一离线刀路…」按工序核对 XYZ 范围、线弧、动作和运动长度。需要先声明 S13 设置。
- [S15：ENG 结构与参考动作](docs/s15-eng-reference.md)可只读查看刀表、块目录，以及模式 1 至 6 已证实的参考动作（含三轴直线，模式 1、5 还支持有向 XY 弧）；未证实的参数和操作码明确拒绝，不导入工程、不生成或执行加工文件。
- [S17：从设计直接生成统一离线刀路](docs/s17-design-toolpath.md)可把当前选中的沿线或闭环设计转成分页的真实线弧，不用先保存工序。须声明刀具、毛坯厚度和工件坐标；切穿只在指定闭环且深度正好到声明料底时单独标识；含已标“忽略”的对象时整批拒绝。
- [S18：凹区域内保留圆岛](docs/s18-cutout-islands.md)支持在 L 形或单矩形凹口内扫描，避开明确选中的一个或多个圆岛。刀具间隙不足时拒绝预览，不跳过难加工区域。支持通过显式 ID 指定圆岛内的[圆形回开区](docs/s18-cutout-islands.md#显式回开圆)，保留中间圆环。另可预览[单个无岛的斜边凹区](docs/s18-cutout-islands.md#斜边凹区无岛)，或在其中[明确选入圆岛](docs/s18-cutout-islands.md#斜边凹区内的指定圆岛)，不自动加入附近图形。
- [S19：设计浮雕平行精加工预览](docs/s19-relief-finishing.md)从一个已声明基准的原生高度网格和明确加工矩形生成分段三维走线，逐段核对完整平底刀扫掠范围内的设计高点并给出保守离面间隙，可在「加工 → 浮雕平行精加工预览…」查看或经 MCP 只读分页。
- [S20：同一浮雕的粗精分层预览](docs/s20-relief-process.md)用显式粗/精列表配置同一刀具、矩形和 XY 扫描。按声明留量及实际表示的深度核对切入和层间下降，禁用项不生成动作。在「加工 → 浮雕粗精分层预览…」选阶段，按层翻阅端点与名义下切。桌面、Commands、MCP 共用同一只读预览，不生成设备文件。
- [S21：二维工序启停和过期保护](docs/s21-cam-operation-state.md)可明确启用或停用已保存工序、撤销及重排。旧依赖未知或关联对象发生变化时，先核对并确认重算；统一刀路不会静默跳过不合格工序。[S21 浮雕配方存档](docs/s21-saved-relief.md)可在桌面预览后选「保存为浮雕工序」，或通过 Commands/MCP 确认同一配方。到「查看保存的工序…」分页核对或明确重算；确认只修改工程内存，不自动写盘。
- [S22：已存浮雕的逐层样点复核](docs/s22-relief-playback.md)可在「加工 → 浮雕分层播放…」按明确毫米间距播放、跳层及定位样点对应动作；Commands/MCP 共用同一帧数据。不代表连续覆盖、实物去料或设备安全。
- [S22：已存二维工序的逐层样点复核](docs/s22-planar-playback.md)可在「加工 → 二维工序分层播放…」按层播放和定位样点，回查直线或带方向圆弧的真实工件坐标；Commands/MCP 共用同一 S13/S14 快照。只评估名义离散样点，不支持钻孔、设备或原版验证。
- [S23：ENG 写出预检诊断](docs/s23-eng-write-preflight.md)可通过 MCP `inspect_eng_write_preflight` 与 `read_eng_write_preflight_steps` 按工程顺序只读列出所选已存工序尚缺的 ENG 写出证据。`can_write_eng` 恒为 `false`，不生成设备文件。
- [S24：ENG 参考区间只读对比](docs/s24-eng-reference-compare.md)可在「加工 → ENG 参考对比…」或经 MCP `compare_eng_reference` / `read_eng_comparison_rows` 按明确配对比较已存工序与 S15 参考位置、真弧起止半径误差（含近似显示提示与精确越界方向），不推定设备运动或整文件完整性。
- [S28：明确选区候选绑定](docs/s28-selection-candidates.md)可在「视图与选择」或「编辑」菜单打开，经 MCP `query_selection_candidates`、`read_selection_candidates`、`confirm_selection_candidates` 按当前工程、修订与选区代数分页核对并替换选区。
- [S29：原子批量编辑与 R12 新增角色预览](docs/s29-edit-transaction.md)可经 `preview_edit_transaction` / `preview_r12_contour_role_edit` / `confirm_edit_transaction` 或桌面菜单审阅影响范围与将过期工序，确认后作为单步可撤销编辑写入。
- [S30：本地中文编辑任务与无覆盖 R12 交接](docs/s30-chinese-edit-task.md)可按固定句式解析、消歧、确认并新建 R12 DXF（含开放带凸度多义线），不覆盖已有文件；[授权模型建议](docs/model-suggestion.md)仅在桌面单次明确授权后发出请求。
- [S33：离线候选包与每用户版本保护](docs/s33-install-candidate.md)支持离线构建与校验 SHA-256/逐文件清单，并在独立安装根登记或复核版本。[Windows 普通用户手册](docs/s33-windows-user.md)说明便携环境核对、安装、启动、回滚与撤用；[制作便携环境](docs/s33-offline-runtime.md)与[固定 Windows x64 来源清单](docs/s33-pinned-windows-sources.md)不联网、不执行包内代码，并强制检查 `QtCore.pyd`、`QtGui.pyd`、`QtWidgets.pyd`。已装 CPython 3.12.0 x64 的用户可[就地核对管理解释器](docs/s33-existing-manager.md)。
- Wave 2 扩展与工程格式 `v11`–`v21`/`v23` 覆盖离线雕刻区域/多岛口袋/配方对（`v11`/`v13`/`v15`）、浮雕 L 边界/保留框/双刀/平底粗+球刀精（`v12`/`v16`/`v17`/`v20`）、高度网格 Z 基准与 JDP 浮雕选择、命名轮廓与原序 R12 描线方案（`v14`/`v18`/`v19`/`v21`/`v23`）以及中文空白起图与 DXF 交接；详见证据索引 [docs/s-series-evidence.md](docs/s-series-evidence.md)。
- [S13：工序毛坯、刀具与坐标](docs/s13-machining-setup.md)可为已有二维离线工序声明工件边界、厚度、刀形、图纸上的工件原点和参数来源。先预览再确认，支持撤销和工程重开。未声明的旧工序显示未知。
- [S11：轮廓诊断、修整与角色](docs/s11-contour-repair.md)：定位断口、重复和交叉；拼接、修剪和偏移须预览确认。在「编辑 → 轮廓 → 定位未分类轮廓…」逐项选中漏标对象，明确指定沿线、区域、外框或忽略。记录原序后还可以用「文件 → 核对 R12 角色提议…」只读比对。
- [S10：R12 双幅二维图](docs/s10-r12-import.md)无单位时明确选毫米并保留图层状态；原位导入真弧、凸度、开闭，不自动拼接、居中或丢对象。纸空间图元和不支持的模型对象会阻止整次导入。若标注使用原图序号，可另开「文件 → 导入 R12 并记录原序号…」，明确毫米、预检再确认；之后在「核对 R12 原序号…」选导入实例、填独立核对的完整原文件 SHA-256 和原序号。[桌面和 Commands／MCP 共用索引](docs/s10-r12-import.md#按原模型空间序号核对)，不把拼接后的列表行号当原件，不修改选区或图纸，普通导入不记录。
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

原生混合多义线与通过点样条：见 [桌面点取、AI 参数、接缝及本地验证](docs/a203-native-curves.md)。
