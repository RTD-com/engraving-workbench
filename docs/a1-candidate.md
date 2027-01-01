# A-119 · Windows 11 x64 普通用户独立安装程序

当前源码的安装向导、启动与卸载提示、桌面快捷方式和卸载登记显示森鑫墨琢 SenxinCraft。新包的窗口、启动器和安装器共用仓库内的多尺寸 I4 图标。继续使用原程序名、AppId 和工作区参数。跨安装管理器版本会触发 HOST_VERSION_CONFLICT，原安装及已登记快捷方式保持原状。请保留工程与恢复记录，按原安装器的卸载流程移除旧程序再安装新版。不同安装管理器不能原位升级。

**云端候选仅包含安装源、构建定义、合成测试代码与交接。未编译/打包/签名/安装/运行测试，未发布。** 主线基准 88c8864f479236c9e1de760065b1875310fc8e32（#173 已合 A103），草稿父 c7fa1867dcb1005ff0fc9e88977a05cb810d4314（A118 已提交回归源码、真实 A118 联验待 AGY）。依据 S33 原候选、离线运行环境和最新 A119 六子项。当前仅普通二维木工设计工作台、外部 MCP、安装与恢复，非内置模型、加工设备或正式交付。A120 必须由本地 AGY 对被冻结版本作门槛验收；不能跳过 A118、从草稿制造正式安装包或假造签名。

## 安装与使用（实际构建并经本地验收后）

1. 从独立可信通道核对 Setup.exe 全包摘要、版本、来源、签名状态及实际运行支持。如果未知或与本地证据不符，停止；本源码提交未提供成品安装 EXE。安装程序为普通用户中文向导，只接受原生 Windows 11 x64 工作站和普通本地 NTFS 固定卷，不需管理员、联网、另装 Python、Qt、pip、虚拟环境或 Codex。选定独立程序目录（A509 后默认 LocalAppData 下的 Engraving Workbench Program，与 Qt 用户配置和恢复目录分离；允许用户明确选择其他本地固定 NTFS 盘普通新目录；父目录须存在），且与既有工程目录、系统、用户根、安装材料及其祖先/子目录隔离。不能接管非空陌生目录。空间不足、权限、路径别名/重解析点或目标不存在均明确拒绝，不自动改盘。
2. 明确选择已经存在的独立普通工程目录、是否建立本用户桌面快捷方式，核对向导版本、真实位置，点击“安装”才进行事务。未确认/取消不安装。版本采用实际 pyproject.toml 和候选清单；当前源为 1.1.1，不能用另一同名版本覆盖此前 1.1.1。升级保留已登记默认工作区和现有快捷方式，首次未建立时可以明确新增；不因升级自动删除已有快捷方式。已登记程序、陌生文件、系统目录、Python/其他应用、项目和用户恢复数据不被覆盖。
3. 安装后从桌面快捷方式（若选择）或程序目录 bin\EngravingWorkbench.exe 启动，不依赖源码或开发工具。标题栏以实际已核对源码版本显示；用户手工画线、圆、矩形，保存、关闭、重开。可独立用现有 --workspace 参数指定另一已存在工作区；未指定时使用安装向导明确选定的目录。该软件自己的 A116 本机恢复和原项目生命周期保持。任何启动错误都报告固定原因，不自动再次执行任务。
4. 外部 Codex 自行配置稳定的 bin\EngravingMCP.exe；无需改系统 PATH 或自动配置 Codex，未安装 Codex 不影响手工工作。可通过其显式 --print-config --workspace 入口读取该安装的配置示例（输出重定向到本机即可，不包含凭据，也不修改配置），下方仅占位示例：

    [mcp_servers.engraving]
    command = 'D:\YourInstall\bin\EngravingMCP.exe'
    args = ["--workspace", 'D:\YourDrawingWorkspace']

   使用同一明确工作区并打开本机桌面。get_bridge_status 确认实际一轮回应及 workspace key；持久客户端身份依然未知，并无授权。安装启动器绑定活动版本准确源码与运行环境摘要，实际安装模式的 IPC 给每次请求附加构建身份；开发版或旧安装构建不同直接拒绝（旧版拒绝额外字段），普通开发入口无该字段仍保留旧协议。此摘要不是凭据或认证权限，不改变 A112/A113 审阅/明确本机确认，不扩大 MCP 工具，不返回身份摘要给探针。MCP stdout 专用于协议，错误走 stderr；配置示例入口是显式例外。升级后须退出同安装仍在运行的工作台和外部 MCP 再核对真实源码、版本、同工作区读回。
5. 安装器使用一个真实活动版本指针，每一版本绑定源提交/源码清单、包和运行清单及锁；已知同版本不同内容拒绝，旧程序与运行时不被覆盖。整个真实桌面/MCP 子进程寿命持共享安装租约；激活新版本、回滚、卸载需独占无运行租约，不自动关闭窗口、强杀进程或重放任务。旧版本在初装升级失败前保留。明确使用本机 bin\EngravingWorkbench.exe --rollback 旧已登记版本进行回退（弹确认）；独立核对旧源码和自己的运行环境，程序回退不等于工程格式回退；先另存工程副本。管理引擎及原生稳定入口本身的字节不同，拒绝猜测迁移，由本地负责人按明确拥有记录处置旧安装。详见 [A509 分发加固](a509-distribution.md)；该项不擅自改变用户设置或迁移恢复数据。
6. 正常卸载从 Windows「设置 → 应用 → 已安装的应用」本应用唯一当前用户卸载入口，或明确运行 bin\Uninstall.exe 后确认。该入口将经过核验的管理文件拷到独立临时位置，实际 worker 等待原管理进程及 launcher 的真实句柄退出，持独占安装租约，再按登记清单对文件逐项按实际 identity/长度/SHA 核对。只删除实际拥有且不变的程序/运行时/版本、可选桌面快捷方式和唯一 HKCU 卸载记录，不追随链接、不递归通配删除；未识别内容保留。完成时由真正 worker 报结果，入口进程仅安排工作，不冒称删除已完成。若有已知文件占用、缺失或改动则拒绝/保留状态；部分清理失败如实报错，本地负责人需在留存的临时管理副本和原登记基础继续核对；临时副本不处于已安装根内，不是可启动应用，正常 Windows 临时文件后续清理，不自动删除未知项。用户工程、历史格式、用户布局、A116 恢复、其他应用及 Codex 配置不删除。未知文件留空根失败不自动接管，正常彻底卸载后方可重装。本项不是旧 S33 Uninstall 仅撤 active。

## 升级与迁移条件

应用包最多 512 个文件，含三份项目文件及运行模块。每文件上限 2 MiB、总载荷 16 MiB、归档 17 MiB、清单 128 KiB。制作前运行 `python -m unittest discover -s tests -p test_s33_install_candidate.py`，其中包含当前实际源码的完整打包和逐文件读回。

同目录升级要求安装管理入口及其文件摘要相同。旧版 256 文件管理器与新版不同，直接覆盖会被拒绝。请保留旧安装材料、独立工程和恢复记录备份，在旧版中另存并核对工程。经本地迁移评审后，用原卸载入口移除旧程序，再安装新版并用副本复验。跨管理器迁移需保留旧安装包供重新安装，不能依赖同目录回退。不要手工替换管理脚本或删除安装登记。

## 本地制作源输入（仅 AGY 操作）

先在实际已本地验收 A118 互动版本、合入 A119 候选且源码冻结的独立干净 checkout 中，核对 AGENTS 与真实提交、原件来源/许可、已批准工具及版本。按 [S33 固定来源](s33-pinned-windows-sources.md) 取得本版准确候选的 40 份官方档案、独立核对输入清单 hash；**不可混用 1.1.1 历史冻结候选与此次源码候选**，依锁使用实际新候选从官方原件制作并独立校验 runtime。S33 原 Windows 管理入口仍可用于开发者本地准备；最终用户不需要此操作。以下示例是制作者侧现有的受信 CPython、Git、Windows SDK/MSVC x64 工具链及本地评审的 Unicode Inno Setup 编译器；不代装、不提供签名证书。确认 compiler 路径/版本/来源及原生架构，按工具真实版本核语法；云端未执行这些命令。

    # 从实际冻结源码制作 S33 候选供运行环境制作（路径都由 AGY 明确选择）
    & $TrustedPython -I -S -B -X utf8 scripts/install_candidate.py build --source $Checkout --output $CandidateZip
    & $TrustedPython -I -S -B -X utf8 scripts/build_windows_runtime.py build --package $CandidateZip --sha256 $CandidateSHA --inputs $SourceIndex --inputs-sha256 $SourceSHA --output $RuntimeBundle

    # A119 重新从明确同一 clean Git 提交构建 candidate，并绑定已独立核验 runtime
    & $TrustedPython -I -S -B -X utf8 scripts/build_a119_installer.py prepare --source $Checkout --commit $FrozenCommit --runtime $RuntimeFolder --runtime-manifest $RuntimeManifest --runtime-sha $RuntimeSHA --inputs $SourceIndex --inputs-sha $SourceSHA --output $NewStage

prepare 输出真实 candidate.zip、逐文件读回运行时代码 archive、运行清单、独立官方管理 embed、固定脚本、生成原生 host_seal.h、原创图标 app.ico 与 .rc、本机 native launcher 代码和 Setup 模板。工具只读官方原件、检查可追溯资源，不导入目标包。它不编译或发布。

在可信的 x64 Native Tools 环境中切到明确的 NewStage（生成资源目录），按本地工具链实际路径执行：

    rc /nologo /fo app.res app.rc
    cl /nologo /std:c++17 /EHsc /O2 /MT /utf-8 /DUNICODE /D_UNICODE native_launcher.cpp app.res /link /SUBSYSTEM:WINDOWS /OUT:launcher.exe

管理入口的 native binary 本地独立核 x64 PE、实际源码/生成 header、资源、版本与 SHA。本机留存完全相同的管理器/入口字节用于 app 版本升级测试。随后从同一冻结 checkout 用已批准的 build 工具封存；PrepareSHA 来自第一次实际 prepare 输出，LauncherSHA 是该次独立实际编译的 EXE 摘要。seal 只写资源清单及真实 Inno Setup 输入，不实际编译：

    & $TrustedPython -I -S -B -X utf8 scripts/build_a119_installer.py seal --output $NewStage --prepare-sha $PrepareSHA --launcher $NativeLauncher --launcher-sha $LauncherSHA
    & $VerifiedISCC (Join-Path $NewStage 'setup.iss')

最终文件位于选定 stage/output。独立核 Setup.exe 全包摘要、编译器版本、输入文件、S33 依赖/原始记录、许可、签名（若确有经批准本地签名方案）及实际真实 Windows 安装。未签名与未通过防护策略时必须如实标注，不能绕过 Windows 安全提示，不自动发布。禁止将构建成品、客户工作区、私库内容、凭据、签名材料放进公共提交；本轮不调整 .github workflow，不发布正式版。

## 本地验收与失败矩阵

    python -m unittest discover -s tests -p test_a1_candidate.py
    python -m unittest discover -s tests -p test_s33_install_candidate.py
    python -m unittest discover -s tests -p test_s33_windows_candidate.py
    python -m unittest discover -s tests -p test_s33_offline_runtime.py
    python -m unittest discover -s tests -p test_s33_qt_shared.py
    python -m unittest discover -s tests -p test_s33_pinned_sources.py
    python -m unittest discover -s tests -p test_a1_workflow.py
    python -m unittest discover -s tests -p test_a1_privacy.py
    python -m unittest discover -s tests -p test_a1_confirm.py
    python -m unittest discover -s tests -p test_a1_recovery.py

合成代码只用临时普通图/包、假 OS 适配器、被验证的伪 PE 不执行、进程执行替身；不等于实际安装、真实 GUI 或 Codex 通过。AGY 真实普通 Windows 11 x64 干净机务必另做：

| 任务 | 原生正负例及证据 |
|---|---|
| 119.01 | 官方 40 份原材料、许可/源提交/目标平台和编译器核对、两级资源清单及 PE 真实读回，缺文件、错摘要、伪架构应拒绝 |
| 119.02 | 非管理员、无 Python/Qt/Codex、断网首装；明确新根、非系统固定 NTFS 盘、中文空格路径、只读处、非普通目录、空间不足、取消前后真实文件及登记；不自行改盘 |
| 119.03 | 直接独立 EXE/快捷方式实际开窗，标题/源码/安装版本一致，绘制、保存、重开、异常恢复；启动故障不能当成功 |
| 119.04 | 真 Codex 采用安装 stable EXE 和明确 workspace；探针/真实图元回读，跨开发版或不同安装构建拒绝，已知断线/超时先读回；升级后保持同一 stable 命令并实际重新连接 |
| 119.05 | 两个不同本地批准候选完整升级/回退，同版本异包拒绝，运行租约、磁盘满/文件占用/迟到资源变化、临时失败原版可启动；旧工程副本与 A118 联验 |
| 119.06 | 从系统卸载入口实际确认/取消、占用及未知/被替换文件留存情况；正常实际移除受管程序/旧运行时/快捷方式/HKCU 项，保留用户工程/恢复/其他配置和新装复验；不能仅停用指针充作完整卸载 |

本轮只完成云端源交接。A118 实际联验、Win11 原生构建/编译/试装、签名/许可、完整资源与本地升级卸载验收均待 AGY；不跨 A120 本地门槛。真实 SDK/原版/加工设备与最终发布证据另列，不在此宣告。
