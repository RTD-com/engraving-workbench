# A-509 · Windows 安装器分发加固（独立源码交接）

**本项交付代码、公开合成用例代码和复核模板，尚未执行任何测试、原生安装、编译、签名或发布。** A119 的标准安装器源码是前置；A118 真实桌面/Codex 联验、A120 本地首版验收及 A5 的后续正式发版条件没有被替代。本项只面向普通二维木工设计、已有外部 MCP 和安装管理；不涉及未交付的内置助手、实际机床或加工文件。实际产品版本仍由冻结 pyproject 决定，不擅自提升版本。

## 1　系统及依赖兼容表

| 系统/架构 | 本包地位 | 真实本地记录要求 |
|---|---|---|
| 原生 Windows 11 x64 工作站（build 22000 或以后） | 唯一目标；待本地原生验收，不能列为已通过 | 普通账号、固定本地 NTFS 卷、独立非系统盘和中文路径首装、多屏显示、手工保存重开、真实 MCP、恢复、两版升级/回退、实际卸载/重装、独立下载件试装 |
| Windows 10 | 当前安装器拒绝，待单独评估 | 明确 Windows 的发行版、构建号、架构，查核冻结 CPython、各 wheel、Qt、图形/IPC 依赖的真实适配、有无维护条件；先在隔离源/机器评估，再全套原生复测。不是安装成功即支持 |
| Windows 7 | 当前安装器拒绝，待独立可行性评审 | 首先核实际运行环境、图形和 IPC 库、维护与安全条件；不具备完整条件时仅记录可实现的文件交换范围，不宣称桌面兼容 |

Win10/7 实验不得替换、降级或共用未验证主平台的依赖。不得用 Windows 模拟层、Linux 运行、离屏测试、安装窗口能打开或标签推断系统支持。未来增加平台须独立编号、各自冻结的目标依赖、Windows 架构及原生测试证据；这一版支持清单不能被一个自填 JSON 自动改为支持。

使用 [现有 S33 来源索引](s33-inputs-win-amd64-py312.json)、实际 requirements.lock 与 S33 的文件名/ABI/锁规则生成**完整**兼容表，不人为维护另一套版本号。AGY 在可信管理 Python 中执行（此处仅提供命令，不代运行）：

    & $TrustedPython -I -S -B -X utf8 scripts/a509_distribution.py platforms
    & $TrustedPython -I -S -B -X utf8 scripts/a509_distribution.py matrix --lock $FrozenLock --inputs $InputIndex --inputs-sha $ApprovedInputSHA

矩阵逐条输出确切 CPython 3.12.x embed、每个 wheel 的锁版本、声明 tag、档案名、独立预期摘要。当前固定索引为 CPython 3.12.10 + 39 wheels；其旧静态制作成功不是本版原生通过。纯 Python tag/abi3/win_amd64 和哈希说明的是所声明的构建目标及字节，不证明在特定 Windows build 上实际运行、安全维护、真实签名或具备再分发权。A512 专门评审依赖和许可，未知来源或分发权不得进入正式成品。

## 2　冻结输入、构建与独立下载复核

沿用 [A119](a1-candidate.md) 和 [S33](s33-pinned-windows-sources.md) 原有独立管理机制，安装向导、原生入口、两个工作入口、版本/卸载不另造一套。a509_source.py 通过冻结 Git commit/tree 及普通 tracked blob 的原始字节核对运行源码、固定 metadata、实际管理脚本、模板及公开 S33 索引。A119 prepare 已调用同一校验。**git status 干净不等于构建白名单安全**：ignored 或额外 .py、未登记/缺失、过滤变更、脏文件、链接及 Git 原始字节不匹配均停止，不静默打包。AGY 使用独立可信的冻结普通 Git 副本，保持该提交实际的 LF/原始文件字节；不要为了通过检查覆盖现有用户工作树或修改私有原件。真实 Git 和 lib/工具本身的来源需本地负责人先审核。

下面的命令仅核对本地已准备的文件，不构建、签名、安装、联网下载、上传、发版或修改用户数据。ApprovedSetup 与 DownloadedSetup 是两个不同普通文件（实际下载副本，发版前为本地批准分发渠道的独立下载演练，不是假复制后宣布正式下载成功）。二者文件名均须为同版 EngravingWorkbench-Setup-<version>-win-x64.exe；独立取得批准摘要，不接受 ZIP/Wheel/脚本替代。PE 仅核查基本容器结构，Inno 安装器自身可能是 x86 的引导程序，不能由此推断应用的运行架构。原生 x64 管理、桌面、MCP 文件及固定运行时仍由 A119 和 S33 清单校验。

    & $TrustedPython -I -S -B -X utf8 scripts/a509_distribution.py review --source $FrozenCheckout --commit $Commit --tree $Tree --bundle $SealedBundleManifest --bundle-sha $ApprovedBundleSHA --inputs $InputIndex --inputs-sha $ApprovedInputSHA --approved-setup $ApprovedSetup --setup-sha $ApprovedSetupSHA --downloaded-setup $DownloadedSetup

读取 A119 bundle.json 对应的完整管理资源、候选包、运行环境清单和 ZIP；用 A119 相同的运行环境成员校验逐项比对实际成员、字节及清单，不展开或执行任何档案。核对实际 S33 原档案（索引与冻结 Git 字节匹配，逐档案摘要匹配），冻结源码和候选包字节、管理脚本身份、批准及下载的 Setup 完整摘要和独立文件身份。缺失材料、版本相同但内容不同、候选混用、修改过的档案、不同下载字节均停止。文件晚变再次核对。此检查不能证明 Setup.exe 真的包含同一封存 bundle，也不能自行认证发布者、证书链、时间戳、来源、许可或用户验收，须独立本地证据。

### 附加本地复核记录

如已有真正 AGY 记录，追加 --record $ReviewRecord --record-sha $ApprovedReviewSHA。记录保存在本地，不放公共仓库、CI、用户安装包或诊断。第一次仅核对字节会返回 blocked_pending_review，同时给出 identity（实际 version、commit、tree、bundle/Setup/lock/输入索引/runtime manifest 准确摘要）。仅将这个真实 identity 填入以下模板，状态有 verified（相应原记录真实通过）、failed、pending、missing；原记录摘要应从独立受信的本地留档取得。示例初始状态全为缺失，不是通过记录：

    {
      "schema": 1,
      "identity": {},
      "source": {"state": "missing", "record_sha256": null},
      "setup_payload": {"state": "missing", "record_sha256": null},
      "signature": {
        "state": "missing", "record_sha256": null,
        "publisher_cert_sha256": null, "timestamp_state": "missing"
      },
      "a118": {"state": "missing", "record_sha256": null},
      "windows11": {
        "state": "missing", "record_sha256": null, "build": null, "architecture": "unknown",
        "checks": {
          "clean_install": "pending", "non_system_path": "pending", "unicode_path": "pending",
          "multi_display": "pending", "manual_save_reopen": "pending", "real_mcp": "pending",
          "recovery": "pending", "upgrade": "pending", "rollback": "pending",
          "uninstall": "pending", "download_trial": "pending"
        }
      }
    }

- source：本地负责人核实实际编译环境、独立原件来源、构建输入与制作记录。源码/来源哈希不等于依赖许可。
- setup_payload：实际独立审查签名前后最终 Setup 与封存资源的绑定（例如在新的隔离本地环境核对真实提取/安装结果及所有资源，不执行未经信任的包），保留可回读记录。
- signature：本地使用已核查来源的 Windows 签名验证工具对**最终批准包和下载件**验证 Authenticode、受信证书链、实际批准发布者及可信时间戳；填写实际证书 DER 的 SHA-256 与复核记录摘要。仅有 .pfx、编译退出码或哈希不算签名证据，不复制私钥，不通过本代码签名或联网核验。
- a118：同一冻结代码及对应安装候选依赖链的真实桌面+外部 Codex 联验，不能借历史空白离屏或 stdio 测试补。
- windows11：具体 build、原生 x64 和上列实际用例的逐项记录。每一项必须真实 passed 才允许标记此记录 verified；skipped 或未知不算通过。

记录完整、同一身份及独立下载件吻合会返回 review_records_complete。这**只是**表格和签名/原生复核记录的绑定完整；工具不验证记录内的实地结论或代为执行 Authenticode，也不授予发布权限。所有返回都含 release_authorized: false；A120、A512、A514、A515 等本地门槛和正式发布负责人依旧独立。下载回读失败须停止分发并保留批准旧包；不要自动改标签、覆盖资产或重新执行用户任务。

## 3　安装路径、管理登记与脱敏故障

A509 修补 A119 三个真实代码边界：

1. 初装默认改为 %LOCALAPPDATA%\Engraving Workbench Program，与 Qt 实际 AppLocalDataLocation 下 Engraving Workbench 的现有布局配置和 A116 recovery/ 数据分离。工程也单独。已知本地/漫游同名用户数据保留；从 Windows 已知文件夹与普通路径身份检查拒绝重叠/别名，Qt 原生启动再独立核对实际选定目录。实际 Windows 位置由本机验证，不能猜环境变量值或迁移数据。未知旧根、版本、管理入口与登记冲突拒绝接管；管理引擎、launcher 自身若有变化，不降级校验或假装兼容升级。由 AGY 按原安装所有权安全卸载/恢复并检查用户数据，再独立制作新候选；无确认不自动移除旧版。
2. 真实 S33 离线运行时清单有 7,287 个文件，旧候选小元数据的 128 KiB 不是整个 A119 所拥有文件登记的安全上限。新设独立有界 32 MiB，保留文件/目录数与版本数限额、路径类型和每项内容/身份约束、原子再检查、进程租约及原卸载保护。它只扩大合法登记容量，不放松完整性，不证明真实安装已通过；超限或损坏继续拒绝，不覆盖旧版。
3. installed-status 是本地负责人有意指定安装根和（可选）工程目录时的只读诊断：

       & $TrustedPython -I -S -B -X utf8 scripts/a509_distribution.py installed-status --root $ProgramRoot --workspace $Workspace

   只核活动登记、所有权、已登记文件/运行时和实际系统卸载登记（非 Windows 不冒称系统登记）。不会启动程序、选择/打开图纸、读取凭据、写配置、迁移、卸载或重试任务。成功是 registered_files_match，仍为 launch_ready: false，因为不是冷启动试验。中断卸载、版本冲突、异常路径或文件变化明确拒绝并返回固定中文纠正建议。日志不打印输入路径、原始异常、工作区名、令牌、环境变量内容、登记标识或原复核记录。请保留现场及用户数据给 AGY，不能为消除错误提示强删目录。

## 4　AGY 本地验收

- 新增 tests/test_a509_distribution.py，合成 Git 忽略项/脏源、实际锁来源变动、两份 Setup 合成容器和记录绑定、下载错版或同一文件、签名和 Win11 检查缺失、额外运行成员不落盘、程序/恢复目录冲突、超 128 KiB 所有权登记、已安装只读诊断及脱敏；含公开合成档案，不需真实私样。AGY 在实际已合前置的独立候选运行定向及全量回归，**云端未执行**。
- 用真实 Win11 x64 普通账号验证新默认程序根与实际 Qt AppLocalDataLocation/恢复记录不重叠；非系统 NTFS 盘、中文空格路径、程序/配置/恢复重叠及陌生目录均检查。用完整 S33 7,287 文件运行环境实际安装/升级/回退/占用/卸载，检查大登记；不以小合成代替。
- 冻结干净 Git tree 与资源，实际使用同版 A119 编译器/签名策略，独立通过 A118/A120；批准包、独立试下载包、安装实际资产、签名和准确版本分别留证。Win10/7 后续独立评估；任何旧系统都不借用当前通过证据。
- 不执行真实设备操作，本项不改变发布 workflow、签名证书、真实安装产物或用户工程。所有证据与 A512/正式版后续门槛由 AGY 管理。
