# S33 · Windows 普通用户安装、启动和恢复

这是开发草稿的普通用户入口。它不需要管理员，不写系统设置，不联网，也不改变现有 Wheel 发布或 `start.ps1`。本阶段已在 Linux 用合成文件和执行替身验证隔离边界；原生 PowerShell、Windows/Qt 启动和实机验收仍须本地执行。不要把这些开发检查当作正式安装器或设备放行。

## 开始前准备

| 资料 | 要求 |
|---|---|
| 受信的管理 Python | 你已从可信渠道安装、信任整个安装目录的 Windows **CPython 3.12 x64**。指定它的普通绝对 `python.exe` 路径和独立核对的 SHA-256，不用 PATH、快捷方式、工作区、待验证的运行环境或旧虚拟环境中的解释器。单个 EXE 的哈希只验证该文件，不认证同目录的 DLL/标准库；管理解释器和此脚本所在的源码副本必须先受信。 |
| 工作台候选包 | [S33 源码候选 ZIP](s33-install-candidate.md)，另从可信交付信息取得整个 ZIP 的 SHA-256。相同版本号不同字节不会覆盖。 |
| 便携运行环境 | 另外准备并核对过的 Windows x64 CPython 3.12 便携目录，包括相同锁文件的 Qt 和全部依赖、逐文件 SHA-256 清单及独立取得的清单 SHA-256。可以通过 [离线制作工具](s33-offline-runtime.md)从已独立核过哈希的原档案建立。不会下载、执行 pip、接管原来的虚拟环境，或从项目目录找依赖；不保证尚未本地启动过的环境可用。 |
| 三个独立位置 | 在本用户 `LOCALAPPDATA` 下事先建一个空的安装根，再明确指定独立的已准备便携环境；工作区是另外已存在的项目目录。安装根、运行环境、工作区三者不能重叠或经由链接/重解析点。清单应位于上述目录以外。不要把管理脚本或管理 Python 放进安装根或工作区。 |

已有 Windows CPython 3.12.0 x64？先用[不重新下载、只读核对现有管理安装](s33-existing-manager.md)确认 EXE 和整套目录。管理工具与目标便携包不必是同一补丁号。

受信的便携环境应由本地制作者从另行核对过的 Python 和离线依赖材料准备，核对所有具体文件后通过独立渠道交付完整清单摘要。不能用未知运行环境自己随附的摘要代替来源核对。清单为 UTF-8 JSON，字段为 `schema: 1`、`platform: {"os":"windows","architecture":"x64","python":"3.12"}`、`lock_sha256`（准确 `requirements.lock` 原字节 SHA-256）及按路径排序的 `files`（每项有小写 SHA-256、字节数和相对路径：`{"path":"…","bytes":…,"sha256":"…"}`）。目录包括根部便携 `python.exe`、`python312.dll`、`python312.zip`、`python312._pth` 和 `Lib/site-packages` 中的依赖。隔离 `._pth` 只启用 `python312.zip` 和 `.`，不能启用 `import site`；第三方包由入口用已核验的固定路径显式提供。包名与版本以实际 `.dist-info/METADATA` 逐项匹配锁文件；任何多余文件、链接、别名、被改动的字节、错误架构、旧虚拟环境或同名应用都拒绝。

固定输入版本的[来源清单、管理解释器独立摘要及当前阻碍](s33-pinned-windows-sources.md)另见制作记录。若没有成功读回的运行环境和最终清单，不要继续到 `CheckRuntime` 或安装。

## 正常安装和启动

在受信源码副本打开 PowerShell。下列变量由你填成真实普通绝对路径与对应的独立摘要；不要照抄变量名当文件名。先核对候选和运行环境，再建立管理状态、安装和启动：

```powershell
$manager = @{ Python = $trustedPythonExe; PythonSha256 = $trustedPythonSha }
$place   = @{ Root = $installRoot; Workspace = $projectFolder }
$bundle  = @{ Package = $candidateZip; Sha256 = $candidateSha }
$runtime = @{ Runtime = $runtimeFolder; RuntimeManifest = $runtimeManifestFile; RuntimeSha256 = $runtimeManifestSha }

.\workbench-user.ps1 -Action VerifyPackage @manager @bundle
.\workbench-user.ps1 -Action CheckRuntime @manager @bundle @runtime
.\workbench-user.ps1 -Action Init @manager @place
.\workbench-user.ps1 -Action Install @manager @place @bundle @runtime
.\workbench-user.ps1 -Action Status @manager @place
.\workbench-user.ps1 -Action Launch @manager @place @runtime
```

- `Init` 只做一次，接管已有内容不属于初始化。`Status` 只检查候选版本和活动指针，不声明已备齐运行环境；`CheckRuntime` 不安装或启动。`Install` 同时核对新候选和对应的运行环境才切换活动版本，失败保留旧版本。
- `CheckRuntime` 和 `Install` 均核对 `Lib/site-packages/PySide6/` 的 `QtCore.pyd`、`QtGui.pyd`、`QtWidgets.pyd`，三项必须在清单中且为 Windows x64。若缺失或架构不符，使用原锁文件重新准备完整的便携环境，不要跳过核对。静态核对通过不等于原生 Qt 成功启动。
- `Launch` 每次重新核对活动候选和指定的运行环境，用该运行环境的绝对 Python 路径和活动版本的固定模块源启动，禁止从工作区或环境变量加载其他 Python 代码。用 `-I -S -B` 禁用环境注入、隐式站点执行和程序目录的字节码缓存。显式传递独立工作区，真正从桌面打开图纸；不自动改图或操作设备。进程结束传回其真实退出码；退出非零不是已经成功完成原生验证。

## 启动后可选练习

交付者把**候选 ZIP 的完整 SHA-256**与构建该候选所用的**公开源码完整 Git 提交 SHA**一并通过可信渠道交付。前者用于 `VerifyPackage`，后者用于找到同一次构建的手册和图纸，仅凭相同的 `X.Y.Z` 版本号不能配对。候选 ZIP 不包含练习材料。

桌面打开后，在核对过的同一提交源码中打开[卷草弧纹练习指南](first-r12-scroll-study.md)。只把[公开自制的原始 DXF](../examples/r12-scroll-study.dxf)复制到 `$projectFolder`（传入的 `Workspace`）内的新位置，不覆盖原有文件，不放入安装根或便携运行环境。按指南核对工作区中实际要导入的 DXF 的 SHA-256，并把结果另存为工作区中一个新的练习工程。没有同源材料可以跳过；本练习不需要参考文件，也不属于本地验收。

## 升级前保留可回退的工程

- 升级前单独留存一份 `.cad.json` 工程，用旧版确认能打开。升级后在新版用「文件 → 另存为」保存到新文件名，不覆盖这份副本。
- 程序回滚不会转换工程格式。含 [R12 原序索引](s10-r12-import.md#按原模型空间序号核对)的工程保存为 v22；若还含 [具名原序沿线声明](s21-project-r12-trace-plan.md)，则为 v23。不支持相应格式的旧版会拒绝打开，可能提示「未知工程版本或单位」。回滚后打开已经核过的旧副本，保留新版工程，等切回支持它的版本再继续。不要手改 JSON 里的版本号，也不要把 DXF 当作完整工程备份。

## 升级、回滚、撤用和故障

升级时重新准备新版本和与其锁文件一致的已核对运行环境，重新执行 `CheckRuntime`、`Install`、`Status` 和按需 `Launch`，不重做 `Init`。如要恢复以前的应用，明确填写 `$oldVersion`，并把下面的 `@oldRuntime` 填为与旧锁文件匹配的三个运行环境参数：

```powershell
.\workbench-user.ps1 -Action Rollback -Version $oldVersion @manager @place @oldRuntime
.\workbench-user.ps1 -Action Launch @manager @place @oldRuntime
.\workbench-user.ps1 -Action Uninstall @manager @place
```

`Rollback` 核对旧版真实程序字节及指定运行环境，只切换活动程序版本，不改工作区里的工程。`Uninstall` 在本阶段是**撤用**：移除活动指针，保留安装根里的旧候选、独立运行环境、配置和用户工作区；不会终止仍在运行的窗口，也不清理未知文件。需要恢复时可明确回滚后重新启动。

- 摘要、清单、架构、包版本或路径不符：停下来找原交付者核对资料，不关闭校验，不删旧活动版本。
- 有锁、未知目录或上次中断留下的文件：先确认其它安装进程与状态，不覆盖已有安装，不让工具自动删除不认得的内容。
- 版本有效但启动失败：记录 `Status`、`CheckRuntime` 结果及实际退出码；核对同一版本的本地 Qt 依赖与操作系统，再按上述方式回滚。不要通过调整系统 PATH、扩大权限或改用工作区解释器绕过。

后续本地验证应以普通用户执行两版启动、关窗、升级失败保旧、回滚及撤用，复核用户图纸和配置原字节保持。实际离线材料、签名、原生安装器和完整 Windows smoke 不由云端冒充完成。
