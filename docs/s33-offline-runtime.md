# S33 · 离线制作并读回 Windows 便携环境

这个工具为 [Windows 普通用户入口](s33-windows-user.md)制作候选运行环境。给定已经独立核对来源的 CPython 和 wheel，它验证并复制数据，不联网、不安装 pip、不执行或导入任何输入代码，不运行目标 Windows，也不制作发布安装包。保留之前的程序版本、项目和缓存。

固定版本的[逐件下载来源及可复验的清单摘要](s33-pinned-windows-sources.md)已用全部 40 份原件通过静态制作与独立读回，不等于 Windows 已安装或能启动。

## 准备可信输入

1. 准备与候选程序一起交付的 [S33 源码包](s33-install-candidate.md)和独立取得的整包 SHA-256。程序包里的实际 `requirements.lock` 决定所需发行包和版本。
2. 用发布方的官方原文件和独立可信校验资料，取得 Windows x64 CPython 3.12 的 **embeddable** ZIP；只认官方 `python-3.12.x-embed-amd64.zip` 或 `python-3.12.x-embeddable-amd64.zip` 文件名形态。参见 [CPython Windows 手册](https://docs.python.org/3.12/using/windows.html#the-embeddable-package)、[Python.org 发布页](https://www.python.org/downloads/release/python-31210/)（仅示范文件命名，不据此推荐某补丁版本）。只接受稳定 3.12 的标准库字节码、已知嵌入目录及 x64 本机组件；具体补丁的原件由独立的官方材料和外部哈希识别，工具不从名称猜来源真实性。
3. 为锁文件的**每一个**发行包准备一个准确版本、可用于相同 Windows 目标的 wheel，以及各自的已知外部 SHA-256。输入全部同置于一个普通目录。另写 UTF-8 JSON 来源清单，字段是 `schema: 1`、`python`（一项）与 `wheels`（列表），每项仅 `{"path":"实际档案文件名","sha256":"该档案的独立可信小写 SHA-256"}`。只写同目录单级文件名，无路径、链接或别名。再单独核对该**清单本身**的 SHA-256。不能以未知档案随附的哈希替代独立可信来源。

## 离线制作与结果

从受信的程序源码副本，以 [已核对的管理 Python](s33-windows-user.md#开始前准备)运行脚本。这里的目标是一个尚不存在的独立普通目录，不放进工作区。Windows 用普通用户的 `LOCALAPPDATA` 子目录，另一边是只供开发验证的 Linux 临时空间。

```powershell
$tool = Join-Path (Get-Location).Path 'scripts\build_windows_runtime.py'
& $trustedPythonExe -I -S -B -X utf8 $tool build --package $candidateZip --sha256 $candidateSha --inputs $sourceIndex --inputs-sha256 $sourceIndexSha --output $newRuntimeBundle
```

- `runtime_built` 表示成功：输出容器内只有 `runtime/` 和外置 `runtime-manifest.json`。工具在新目录暂存，用上一个阶段的真实运行环境校验器完整读回，再原子不覆盖移到目标；随后在**最终路径**重新核对真实文件及清单。JSON 返回 `runtime_sha256`、实际路径与锁摘要，另分列 `omitted_pywin32_files`、`omitted_fonttools_files` 和 `omitted_pyside6_essentials_caches`。将运行环境、清单和这个摘要单独通过可信渠道交付，另用 [CheckRuntime](s33-windows-user.md#正常安装和启动)复核。生成的摘要是这个产物的证明，不是上游签名或 Windows 启动结果。
- `refused` 表示无法确认发布（比如同名目标或输入错误），不覆盖现有内容。失败只清理由本次创建且身份仍相同的暂存项。不跟随链接，不递归清未知文件。
- `runtime_placed_unverified` 表示目录已真正放置，但最终核对不通过。命令退出非零、不返回可信摘要、不删除或回滚已放置路径。保留现场另行核查或另选新目录重做，绝不要把这个目录直接交给启动入口。

## 支持范围

- Wheel 按 [PyPA 二进制发行规范](https://packaging.python.org/en/latest/specifications/binary-distribution-format/)和 [兼容标签](https://packaging.python.org/en/latest/specifications/platform-compatibility-tags/)核对实际 `WHEEL`、`METADATA` 与覆盖全部普通文件的 `RECORD`。只接受适用 CPython 3.12 的 Win x64 CPython ABI、可兼容 abi3 或明确兼容的纯 Python；核对 PE 架构，检查归档长度、文件数、压缩比、重名、目录边界、大小写/设备名和每成员内容。只在明确受支持的范围展开 `purelib` 与 `platlib` 到程序的同一私有依赖目录，按实际安装相对路径重写 RECORD。不会生成脚本包装器、写脚本/头文件/系统目录或执行 post-install。其它布局、签名旁文件、入口注入或不明 .pth 拒绝。
- [固定 PySide6 Windows wheel 的共享成员表](../scripts/runtime_qt_shared.py)只登记 62 个类型存根、3 个 Python 源文件和 1 个类型标记。原 wheel 名称、整包摘要、成员字面路径、完整所有者组、长度和成员摘要须准确匹配。每个原件分别按其原 RECORD 读完，再和本次写入的同一个普通目标逐字节对照；该目标只写一次，每个有效所有者的重建 RECORD 仍保留此条目。新来源、未证实成员、别名、不同字节和原生二进制重名依旧拒绝；不按先后取舍内容，不解释或执行 Python 源。
- 只在固定 Windows x64 PySide6 Essentials 6.12.0 的整包摘要核对后，允许读取随包附带的两个准确 CPython 3.14 缓存成员。字面路径、成员长度和独立摘要、原 wheel 的标签及完整 RECORD 均须匹配；只验字节后丢弃，不反序列化、部署或写入目标 RECORD 和运行环境清单。其它输入缓存和所有运行时缓存仍按原规则拒绝。
- 用已知固定 Windows 目标检查受支持的数字版本范围、`Requires-Python`、依赖闭包、平台条件和实际请求的 extras；不会安装仅在其它平台或未请求 extras 生效的依赖。无条件依赖缺项、有效范围不符、直接 URL 或确实影响选择但无法证明的条件会拒绝。不是通用 pip 或完整的所有 PEP 表达式求值器；不会自动切换版本或用网上文件填补缺口。
- 仅按 PyWin32 **b312** 上游的 [固定路径声明](https://github.com/mhammond/pywin32/blob/b312/pywin32.pth)、[便携 DLL 查找](https://github.com/mhammond/pywin32/blob/b312/win32/Lib/pywin32_bootstrap.py)和[声明的数据/脚本布局](https://github.com/mhammond/pywin32/blob/b312/setup.py)做受限适配。两份独立 post-install/test 脚本和外置 CHM 如出现，先验证 RECORD，再不部署；只放行指定的数据子树进入私有 site-packages。真正启动时由既有隔离入口固定追加已核验的 Win32 子目录，并保持包内 DLL 目录句柄，不执行 `.pth` 或归档的 bootstrap，也不注册系统组件。其它 PyWin32 形态拒绝。
- 只对[已登记原版 fonttools 4.68.0 的 CPython 3.12 Windows x64 wheel](s33-pinned-windows-sources.md#准确的-windows-wheel-下载与元数据)验证并略过单个 Unix `ttx.1` 手册：原文件名与整包摘要、字面路径、原 RECORD、5,601 字节和成员独立 SHA-256 均须一致。该手册不输出到任何目录、目标 RECORD 或运行环境清单，不修改 wheel，不放行其它数据或同名冲突。
- 开发回归用不可运行的合成字节模拟完整锁、工作台候选、标签、运行环境读回、晚期冲突和失败。固定来源另在 Linux 用真实 CLI 完成静态构建和同锁读回，既没有执行目标程序，也不声称已适配到实际 Windows 启动。原生 Qt 平台插件、Windows IPC/PyWin32、目标机器 UCRT、升级/恢复/撤用和设备验证全部留本地。先让两版普通用户实测成功，再谈正式发布。
