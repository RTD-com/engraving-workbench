# S33 · 候选包检验与每用户版本保护

这是本地开发候选的包与版本管理核心，不是已经过 Windows 验收的正式安装程序。它用 Python 标准库制作和检查源码候选，不联网、不执行包内代码、不需要管理员权限，不改系统 PATH、注册表或现有发布流程。需要按普通用户安装候选或启动桌面时，请使用带便携环境检查的 [Windows 手册](s33-windows-user.md)，而不是把下面的开发 CLI 当作启动入口。

## 候选包与可信摘要

1. 从公开且干净的源码副本构建。包内只收录固定白名单：`pyproject.toml`、`requirements.lock`、`README.md` 和 `src/engraving` 一级的 Python 运行时模块。不打包工程、样件、用户配置、证书、原版程序、运行环境或机器文件。只在源码树外新建 ZIP，不替换已有文件。
2. 清单记录项目中的确切 `X.Y.Z`、目标 Windows x64 / Python 3.12、逐文件字节数与 SHA-256。检查桌面和 MCP 入口、Qt 等包的确切锁定版本及锁文件一致性；不自动补装任何依赖。相同输入生成相同 ZIP。解包只接受清单列明的普通文件和有界字节，不接收链接、特殊设备名、重复/额外成员、绝对/向上路径、压缩或加密成员。
3. 安装前另从可信来源取得完整 ZIP 的 SHA-256，不能只相信 ZIP 内自带的清单或来源不明的哈希。验证器先比完整包，再用独立读回核对清单与实际文件数据。它不是数字签名、发布信任的替代或对代码行为的审计。

下列示例用 Python 3.12。路径用普通本地绝对路径，`$source` 为干净公开副本、`$zip` 是源码树外待新建的 ZIP、`$sha` 是独立核对的包 SHA-256：

```powershell
py -3.12 scripts/install_candidate.py build --source $source --output $zip
py -3.12 scripts/install_candidate.py verify --package $zip --sha256 $sha
```

## 管理版本，不接管用户工作区

`$installRoot` 是事先新建的空目录，应位于本用户的 `LOCALAPPDATA` 下（Linux 仅作开发验证）；`$workspace` 是另一个已有的普通项目目录，二者不能重叠、包含对方或经由链接/重解析点。这个阶段没有默认路径。请不要把源码树或现有用户目录当作安装根。

```powershell
py -3.12 scripts/install_candidate.py init --root $installRoot --workspace $workspace
py -3.12 scripts/install_candidate.py install --root $installRoot --workspace $workspace --package $zip --sha256 $sha
py -3.12 scripts/install_candidate.py status --root $installRoot --workspace $workspace
py -3.12 scripts/install_candidate.py rollback --root $installRoot --workspace $workspace --version $knownVersion
py -3.12 scripts/install_candidate.py uninstall --root $installRoot --workspace $workspace
```

- `install` 独占创建版本目录，写出并读回，核对清单和真实字节后才原子更新受管活动版本。早期失败或活动指针更新失败保留旧版本；只清理由该次操作创建、身份仍相同的暂存项，陌生文件或目录不删除。如果同名目录存在但不受管，不接管；同版本不同包必须用新版本，不覆盖。自动安装不会降级。
- `status` 只读，区分登记的活动版本和其真实数据当前是否可复核；不会把已篡改的活动版本报告为可用。核对已知版本并列出安装根中未登记的版本项。`rollback` 只按操作者明确选择的已登记版本回滚，先独立核对其清单和文件；不会自动猜一个旧版本或暗中跳过坏文件。
- 当前 `uninstall` 只**撤用活动版本**。保留所有候选缓存、未知项、工作区、用户数据和配置；不会终止外部进程。可明确回滚到仍完整的版本恢复活动指针。Windows 入口另做便携环境核对；原生快捷方式、离线依赖制作及真实 Windows 启动须另行确认。
- 工具不移动用户项目、不接管未经初始化的目录，也不接管其他安装进程的锁。意外断电或强制终止可能留下一项未登记目录或锁；先保护活动版本、核对状态及现场，确认无操作进行后由本地人决定如何处置，不让工具自动删除。操作期间应让受管安装根只由此工具写入；不把这些检查当作对已控制同一用户账号或磁盘的防护。后续启动已核验版本须禁用字节码写入（`-B`），不要让 `__pycache__` 或运行时文件改变候选目录。

[顺序开发回归](jdpaint-test-ledger.md)使用两个独立公开合成包，并在 Linux 验证实际 CLI、ZIP 和版本目录操作。Windows 原生文件语义、离线 Qt 依赖及普通用户启动/升级/卸载须后续本地验证；既有 Wheel 发布与 `start.ps1` 入口未变。
