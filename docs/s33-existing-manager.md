# S33 · 复用已经安装的 Windows 管理 Python

管理工具要求 **Windows CPython 3.12 x64 的完整、受信安装**，没有要求补丁号等于目标便携环境。已经装好 Python 的电脑不必重新下载、安装或换版本。先做以下只读核对；不启动待核解释器、不动现有工程。

## 1. 先认准现有文件，不执行它

以下参考值**只适用于 python.org 正式发行的 3.12.0 x64 完整安装**，不适用于 3.12.10、其他发行商、32 位、虚拟环境、应用别名或 embeddable ZIP。其他版本用该发行方对应的独立证据，不能借用此表。版本和架构不能只从目录名判断。

在普通用户 PowerShell 里输入现有完整安装的绝对目录，不用 PATH 或 `py` 猜。目录和文件须为普通本机路径，不能是链接、工作区、虚拟环境或待验证的便携目录。以下只读检查把三个文件的字节数、SHA-256 与**独立的准确参考值**逐个比较，不依赖控制台能显示完整摘要：

```powershell
$pythonDir = Read-Host '现有完整 Python 安装目录的绝对路径'
if ($pythonDir -notmatch '^[A-Za-z]:\\[^\\]') { throw '请输入普通本机绝对路径。' }
$expected = [ordered]@{
    'python.exe'    = @(103192,  '42ac541168e97dedb9aabd8be335539fc41c682e414b9e8d137b164fb68683b0')
    'python312.dll' = @(6972184, 'e7890e38256f04ee0b55ac5276bbf3ac61392c3a3ce150bb5497b709803e17ce')
    'python3.dll'   = @(68376,   '1e9224ba7190b6301ef47befa8e383d0c55700255d04a36f7dac88ea9573f2fb')
}
foreach ($name in $expected.Keys) {
    $path = Join-Path $pythonDir $name
    $file = Get-Item -LiteralPath $path -ErrorAction Stop
    if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "不是普通文件：$name"
    }
    $actual = (Get-FileHash -LiteralPath $path -Algorithm SHA256 -ErrorAction Stop).Hash
    if ($file.Length -ne $expected[$name][0] -or $actual -ne $expected[$name][1]) {
        throw "与 python.org 3.12.0 x64 原件不匹配：$name"
    }
}
'三个文件匹配；整套安装尚未由这段检查验证。'
```

某项不符：记下首个文件名与差异，先核对实际发行版和路径，**不要替换文件**。三项都符也还不能据此运行安装管理工具。

## 2. 核对整套安装的可信来源，再分流

- **可以复用**：有独立可核实的完整安装来源和当前目录完整性记录，例如同版本同选项受信部署的完整文件基线或安装时留存的受信备份清单。按相对路径和内容核对当前树，覆盖 DLL、标准库和后来增加的组件；额外、改动、缺失或未覆盖项须有独立来源解释。不能从当前待验目录现算一份“预期清单”。核对期间不要安装扩展、升级或改目录。确认这套安装受信以后，普通用户入口的 `Python` 取实际普通绝对路径，`PythonSha256` 取**上面 python.exe 的独立 SHA-256**（只有准确匹配时才用）。
- **仅有部分依据**：可查已有软件部署记录或原安装包的本地留存副本。原安装包匹配能确认来源，**不能证明目前磁盘上的整套安装**；有效签名、版本号和单个 EXE 的哈希也不能替相邻 DLL、标准库或新增文件作证。没有独立整目录依据，写“管理安装待核，尚未运行制作命令”，原样保留；这不是工作台运行失败，也不必因此下载或重装 Python。
- **不重复准备目标依赖**：已有原候选和已核清的 40 份目标原件可继续使用，完整管理安装受信后才从[离线制作命令](s33-offline-runtime.md#离线制作与结果)开始，在全新的独立输出目录生成清单。对照[规定的输出摘要](s33-pinned-windows-sources.md)，然后走[普通用户入口](s33-windows-user.md#正常安装和启动)。上面的管理 EXE、官方安装程序、目标嵌入 ZIP、输出清单是四种不同摘要。云端静态制作或文件匹配均不代表本地安装成功、窗口已显示或正常关窗。

### 参考值从哪里来

从 [Python 3.12.0 官方发行页](https://www.python.org/downloads/release/python-3120/)及其[同版 x64 组件目录](https://www.python.org/ftp/python/3.12.0/amd64/)独立取得原档案和分离签名；按 [Python.org 的 Windows 发布签发者](https://www.python.org/downloads/metadata/pgp/)核对签名公钥指纹 `7ED10B6531D7C8E1BC296021FC624643487034E5`，验证后静态读出 MSI 中的实际字节，未安装或执行。在 [该版的安装组件定义](https://github.com/python/cpython/blob/v3.12.0/Tools/msi/core/core_files.wxs)中，两个 CAB 成员 `python.dll`、`python_stable.dll` 分别装为 `python312.dll`、`python3.dll`。

| 官方原档案（仅作来源追溯，不要求本地重新下载） | 字节数 | 整个档案的 SHA-256 |
|---|---:|---|
| [完整安装程序](https://www.python.org/ftp/python/3.12.0/python-3.12.0-amd64.exe)（[签名](https://www.python.org/ftp/python/3.12.0/python-3.12.0-amd64.exe.asc)） | 26,507,904 | `c6bdf93f4b2de6dfa1a3a847e7c24ae10edf7f6318653d452cd4381415700ada` |
| [exe.msi](https://www.python.org/ftp/python/3.12.0/amd64/exe.msi)（[签名](https://www.python.org/ftp/python/3.12.0/amd64/exe.msi.asc)） | 716,800 | `6183d45baa56a53ae9c7950bd3e7aaabf416ac3117ec04968bb3e62f713fc527` |
| [core.msi](https://www.python.org/ftp/python/3.12.0/amd64/core.msi)（[签名](https://www.python.org/ftp/python/3.12.0/amd64/core.msi.asc)） | 2,056,192 | `84aefb87ea51a65a6c593294964ef6fe1e74f531f914695ee2f795bc05732fb1` |

这是对已有安装的离线识别记录，不是对旧补丁版本的安全推荐，也不是为安装树生成签名。
