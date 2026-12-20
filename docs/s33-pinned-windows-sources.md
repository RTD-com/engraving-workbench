# S33 · 为固定锁准备 Windows x64 离线来源

**状态：固定原件的离线制作和独立静态读回已通过；Windows 普通用户安装、启动和关窗仍需本地验证。** 这份索引用来复现制作阶段，不是安装包或机器放行。针对公开源码 `9f2f267d36c0e850c08cfe9bff339cb464698e24` 的既有源码候选；不要把当前文档所在的提交重打包后当作原候选。

| 对象 | 准确 SHA-256 |
|---|---|
| 该次 1.1.1 源码候选 ZIP | `cfd1bb022a767ed45a597a41a263c3bb9e45afbfa6f791e3ebf1fc30454930a2` |
| 候选内 `requirements.lock`（原始 LF 字节） | `107206e067d229184f240cb37ce037c059d65f10034fef2f702b543297f99ef4` |
| [制作输入 JSON（schema 1）](s33-inputs-win-amd64-py312.json) | `589de190d22b93c5e74d3dcb34e33d096683c0ddf1ed8b41f635eae89e655f9a` |
| **输出** `runtime-manifest.json`（1,199,237 字节） | `4653591a2ac0a32fea56439ead24ab967f1ea160ae8a77241fdad62091ef480e` |

索引内有一个 CPython ZIP 和锁中全部 39 份 wheel 的准确文件名及预期 SHA-256。40 个原档案合计 304,203,687 字节。把清单与**未改动**的档案置于同一独立输入目录；它不是输出目录中的逐文件 `runtime-manifest.json`。预期值应从独立可信发布信息或已核对的固定提交取得，不以待验文件随附的文本自证；锁文件、源档案、候选、输入索引、最终清单及管理 EXE 的摘要不可互换。锁有变化时不要沿用本表。

## 两种 Python 不要混用

- **目标原件**：[3.12.10 Windows x64 embeddable ZIP](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip)，11,133,606 字节，对应 [SPDX](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip.spdx.json) 的 `SPDXRef-PACKAGE-cpython` SHA-256 为 `4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3`。校验下载字节，再按照 [Python.org 对 Windows 发布签名的说明](https://www.python.org/downloads/metadata/pgp/)独立核对发布者和[分离签名](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip.asc)。这是可重现的旧版本离线组合；[3.12.10 之后还有安全修复](https://www.python.org/downloads/release/python-31210/)，不代表它是联网、处理不可信内容或生产部署的推荐版本。
- **管理解释器**：使用已独立确认来源及完整安装目录的 Windows CPython 3.12 x64。不能使用待制作的便携 ZIP、候选安装目录、工作区或其中抽出的 EXE 来核验自身。对于**正好**是 3.12.10 官方 x64 正式构建的完整安装，安装程序 `python-3.12.10-amd64.exe` 的 SHA-256 是 `67b5635e80ea51072b87941312d00ec8927c4db9ba18938f7ad2d27b328b95fb`（[发行页](https://www.python.org/downloads/release/python-31210/)、[独立取用的官方 SPDX](https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe.spdx.json)）；须另核发布者签名。该构建的 **python.exe 本身** 应是 104,952 字节，SHA-256 `4d6f5f81a4bca11191c4c7c6b43632694d0a4ce74e068619d8fdc161d469859a`：来自另行下载的 [官方同版 exe.msi](https://www.python.org/ftp/python/3.12.10/amd64/exe.msi)（SHA-256 `64bef9bfc893cce8c697020fd4564a4e62c7f06e8f4b8ac3c5dfec37bdc56458`）中同名文件的静态读回。该 [MSI 的签名](https://www.python.org/ftp/python/3.12.10/amd64/exe.msi.asc)与上面的嵌入包签名分别用 Python.org 指定的 Windows 签发者公钥核对过。此 EXE 摘要**不认证其相邻 DLL/标准库**，也不适用于其他补丁/发行版。若已有可信、受维护的 3.12 x64 管理安装，请用该安装对应的独立证据，不要为匹配本表而覆盖或降级；不能取得可信来源时停在管理入口之前。

对于已有的正式 **3.12.0 x64** 管理安装，请使用[自己的同版参考值和整目录核对步骤](s33-existing-manager.md)，不需要按 3.12.10 重新下载。

## 准备与复核

1. 先从上表匹配版本和锁，取得固定的输入 JSON（原始 UTF-8、LF、不带 BOM）。下表每行列出准确的官方文件以及独立查询的 PyPI 发布元数据。核对元数据对应文件的 `filename`、非撤回状态、`size` 及 `digests.sha256`，再校验实际下载。仅下载原档案，不运行 pip、包内脚本、目标解释器或 Qt，不从别的平台补文件。这里比对了实际字节，并不表示 wheel 已获发布者签名或可运行。
2. 候选 ZIP 用交接时收到并校验通过的 1.1.1 原包；没有原包时，从[固定公开源码提交](https://github.com/RTD-com/engraving-workbench/tree/9f2f267d36c0e850c08cfe9bff339cb464698e24)取得独立干净的 LF 源码副本，依[候选构建步骤](s33-install-candidate.md#候选包与可信摘要)新建 ZIP 并核对上表。不要把当前修复后的提交重新打包成同名替代品，也不覆盖旧安装。之后在可信制作环境，用**当前修复后的工具**对这一原候选运行[离线制作命令](s33-offline-runtime.md#离线制作与结果)。Windows 先按[管理入口条件](s33-windows-user.md#开始前准备)核对管理程序。把候选、输入索引和新的独立输出目录用准确普通绝对路径分别传给 `--package`、`--inputs`、`--output`；不跳过 ZIP、wheel、架构、元数据或最终读回校验。
3. **当前实际结果**：Linux 上确定使用全部未改动的上游档案，静态运行制作 CLI，未执行 Windows 代码。冻结工具首先报 `INVALID_EMBED_LAYOUT`，因为官方 ZIP 包含 `python.cat`；修复只在已登记的原 ZIP 上原样保留此文件，不解释其内容、不取代外部签名验证。随后实际报 `UNSUPPORTED_WHEEL_LAYOUT`，对应 `fonttools-4.68.0.data/data/share/man/man1/ttx.1`。此成员是外置 Unix 手册；只在已登记的原 wheel 上读完它并核对长度、SHA-256 和原 RECORD，随后不部署，也不写入重建的 RECORD。它不代表放行其它 `.data` 布局。
   处理这两处后，同一组原档案曾报 `OUTPUT_COLLISION`：`runtime/Lib/site-packages/PySide6/Qt3DAnimation.pyi`。静态逐包核对五个 Qt 包和 Shiboken 的整包摘要、各自 RECORD 及 4,021 个实际成员（不计 RECORD 自身）。确认 66 处重名都是同一字面路径和相同字节：62 个类型存根、3 个 Python 源文件、1 个类型标记；没有重名的 DLL、PYD 或 EXE。现只对[这 66 个固定成员](../scripts/runtime_qt_shared.py)逐份读回并验证原档案、完整所有者组、成员长度和摘要、各自 RECORD 以及一次写入的实际字节。不会采纳其它重名，也不执行包内 Python。

   随后 Essentials 的两个缓存曾触发 `INVALID_ARCHIVE_MEMBER`：`PySide6/support/__pycache__/__init__.cpython-314.pyc` 和 `PySide6/support/__pycache__/deprecated.cpython-314.pyc`。只对固定 `pyside6_essentials-6.12.0-cp310-abi3-win_amd64.whl` 的这两个准确文件，核对原档案、长度、独立 SHA-256 和原 RECORD 后不部署，不写入重建 RECORD 或运行环境清单。其余缓存、任意重打包、别名和运行时缓存仍拒绝。

   **复验结果**：同一组 40 份未改动的原件，在两个独立新目录均真实返回 `runtime_built`，再经独立 CLI `check-runtime` 确认为 `runtime_verified`。两份输出清单逐字节一致，为上表所列摘要；准确锁定 39 个发行包，清单覆盖 7,287 个普通文件、共 815,147,952 字节（不含清单）。各原件和候选的摘要未变。全程仅做静态检查，不执行 Windows 程序、Qt 或 wheel 内的代码。
4. 本地按同样步骤制作并核对该清单摘要，才把得到的 `runtime/`、外置 `runtime-manifest.json` 和**输出**摘要交给[普通用户入口](s33-windows-user.md#正常安装和启动)做 `CheckRuntime`。使用一个独立的新安装根、独立运行环境和独立练习工作区；不要覆盖旧 1.1.1 或已有项目。摘要或任何一步不一致，停止安装，保留原文件。真正的 PowerShell 操作、Windows 可见启动、关窗和升级/恢复仍需本地验证，不能从源码测试、Qt 离屏测试或上述静态通过推定。

### 准确的 Windows wheel 下载与元数据

下载使用 PyPI 文件托管；[JSON API](https://docs.pypi.org/api/json/) 是另行查询预期文件摘要的入口。不要将同版本的 Linux、ARM64、源码归档或不同 ABI 的文件混入清单。

| 准确档案（直接下载） | 字节数 | 发布元数据 |
|---|---:|---|
| [`annotated_types-0.8.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/99/91/8acff4f5e50511b911bbccb72b8628a49c68ce14148cd9f6431094859a90/annotated_types-0.8.0-py3-none-any.whl) | 13,427 | [PyPI JSON](https://pypi.org/pypi/annotated-types/0.8.0/json) |
| [`anyio-4.16.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/a9/16/7757fb84c819accc7d7e9af5291b261e4abb8627ee040f99e7d35ef2457a/anyio-4.16.0-py3-none-any.whl) | 134,521 | [PyPI JSON](https://pypi.org/pypi/anyio/4.16.0/json) |
| [`attrs-26.1.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/64/b4/17d4b0b2a2dc85a6df63d1157e028ed19f90d4cd97c36717afef2bc2f395/attrs-26.1.0-py3-none-any.whl) | 67,548 | [PyPI JSON](https://pypi.org/pypi/attrs/26.1.0/json) |
| [`cffi-2.1.1-cp312-cp312-win_amd64.whl`](https://files.pythonhosted.org/packages/d9/79/615cc094e2fb508cade7de88d3b4f6c4ec2bab695c97bce9153dc65aadf5/cffi-2.1.1-cp312-cp312-win_amd64.whl) | 185,919 | [PyPI JSON](https://pypi.org/pypi/cffi/2.1.1/json) |
| [`click-8.5.1-py3-none-any.whl`](https://files.pythonhosted.org/packages/31/7d/164b7ffc8624fe9efb4221bf9af485d5c1e41b9ae118045d2b6dc5457d8b/click-8.5.1-py3-none-any.whl) | 126,163 | [PyPI JSON](https://pypi.org/pypi/click/8.5.1/json) |
| [`cryptography-50.0.2-cp311-abi3-win_amd64.whl`](https://files.pythonhosted.org/packages/9a/4f/adfc442765721292fff86d314ce385d3249d22db42295c0dd057727b60f3/cryptography-50.0.2-cp311-abi3-win_amd64.whl) | 3,824,692 | [PyPI JSON](https://pypi.org/pypi/cryptography/50.0.2/json) |
| [`ezdxf-1.4.5-cp312-cp312-win_amd64.whl`](https://files.pythonhosted.org/packages/15/70/20c5e40264bf395a0f605dc97c4971339d711867aee383f49f9d9da10e27/ezdxf-1.4.5-cp312-cp312-win_amd64.whl) | 3,053,582 | [PyPI JSON](https://pypi.org/pypi/ezdxf/1.4.5/json) |
| [`fonttools-4.68.0-cp312-cp312-win_amd64.whl`](https://files.pythonhosted.org/packages/1c/3e/ef786310a3774ae7aacaa288ca6d1e1dfd03c24214137478e4b630b76af0/fonttools-4.68.0-cp312-cp312-win_amd64.whl) | 2,533,508 | [PyPI JSON](https://pypi.org/pypi/fonttools/4.68.0/json) |
| [`h11-0.16.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/04/4b/29cac41a4d98d144bf5f6d33995617b185d14b22401f75ca86f384e87ff1/h11-0.16.0-py3-none-any.whl) | 37,515 | [PyPI JSON](https://pypi.org/pypi/h11/0.16.0/json) |
| [`httpcore2-2.16.2-py3-none-any.whl`](https://files.pythonhosted.org/packages/2a/e8/009c347feac27f8960605aa98d55ed263b5870dd4fd80b82fd1d00d5716c/httpcore2-2.16.2-py3-none-any.whl) | 85,551 | [PyPI JSON](https://pypi.org/pypi/httpcore2/2.16.2/json) |
| [`httpx2-2.16.2-py3-none-any.whl`](https://files.pythonhosted.org/packages/77/de/8c4306a3d6aa2495111986addf33a9e561eff4c47552e4c4b9251160d0ad/httpx2-2.16.2-py3-none-any.whl) | 97,893 | [PyPI JSON](https://pypi.org/pypi/httpx2/2.16.2/json) |
| [`idna-3.20-py3-none-any.whl`](https://files.pythonhosted.org/packages/58/a2/bb081bab032533a855d44de1d56f8e8426114ff1ba5d1f07a438a0a654f8/idna-3.20-py3-none-any.whl) | 69,583 | [PyPI JSON](https://pypi.org/pypi/idna/3.20/json) |
| [`jsonschema-4.26.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/69/90/f63fb5873511e014207a475e2bb4e8b2e570d655b00ac19a9a0ca0a385ee/jsonschema-4.26.0-py3-none-any.whl) | 90,630 | [PyPI JSON](https://pypi.org/pypi/jsonschema/4.26.0/json) |
| [`jsonschema_specifications-2025.9.1-py3-none-any.whl`](https://files.pythonhosted.org/packages/41/45/1a4ed80516f02155c51f51e8cedb3c1902296743db0bbc66608a0db2814f/jsonschema_specifications-2025.9.1-py3-none-any.whl) | 18,437 | [PyPI JSON](https://pypi.org/pypi/jsonschema-specifications/2025.9.1/json) |
| [`mcp-2.3.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/20/d7/4a2878f128df729db3ca04e71bfce26405cc2e0c9ebe19c592feeb4c61b9/mcp-2.3.0-py3-none-any.whl) | 368,664 | [PyPI JSON](https://pypi.org/pypi/mcp/2.3.0/json) |
| [`mcp_types-2.3.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/ce/48/32583066b155bb5d4507e7887dc88ee23118cc4de8e2a12870c49719e2a8/mcp_types-2.3.0-py3-none-any.whl) | 69,108 | [PyPI JSON](https://pypi.org/pypi/mcp-types/2.3.0/json) |
| [`numpy-2.5.5-cp312-cp312-win_amd64.whl`](https://files.pythonhosted.org/packages/d1/71/b1ce51834c21020d189332979d38ba7350eb6cd7ca8c8ec424a663b0ca6f/numpy-2.5.5-cp312-cp312-win_amd64.whl) | 12,580,189 | [PyPI JSON](https://pypi.org/pypi/numpy/2.5.5/json) |
| [`opentelemetry_api-1.45.2-py3-none-any.whl`](https://files.pythonhosted.org/packages/a9/2d/610db864d7513158cebb8f36cc88e67e73bd6c7aa1905ef18d89e1281c81/opentelemetry_api-1.45.2-py3-none-any.whl) | 60,335 | [PyPI JSON](https://pypi.org/pypi/opentelemetry-api/1.45.2/json) |
| [`pycparser-3.12-py3-none-any.whl`](https://files.pythonhosted.org/packages/b6/ae/315bbeee126a769cbde43cf4908acb4b40408d8bf8bbf334dd7368d8dadf/pycparser-3.12-py3-none-any.whl) | 62,600 | [PyPI JSON](https://pypi.org/pypi/pycparser/3.12/json) |
| [`pydantic-2.14.4-py3-none-any.whl`](https://files.pythonhosted.org/packages/8a/8c/824a686c4ba815ddb0722f9e66272088bccd4e1ae1d2f7015375e4a4fc7f/pydantic-2.14.4-py3-none-any.whl) | 494,865 | [PyPI JSON](https://pypi.org/pypi/pydantic/2.14.4/json) |
| [`pydantic_core-2.50.5-cp312-cp312-win_amd64.whl`](https://files.pythonhosted.org/packages/65/9d/666343e8bf3c1540f82e3a7bd1d3a844746e6827889c9b0a68561795e933/pydantic_core-2.50.5-cp312-cp312-win_amd64.whl) | 2,269,672 | [PyPI JSON](https://pypi.org/pypi/pydantic_core/2.50.5/json) |
| [`pyjwt-2.15.1-py3-none-any.whl`](https://files.pythonhosted.org/packages/50/ca/44de4e75f8aadc457f0634be3b542815078ded46dca30efb960edeecad6e/pyjwt-2.15.1-py3-none-any.whl) | 33,860 | [PyPI JSON](https://pypi.org/pypi/PyJWT/2.15.1/json) |
| [`pyparsing-3.3.3-py3-none-any.whl`](https://files.pythonhosted.org/packages/38/bb/d215ee7c73b61497b28a5503f9f53523f294fcc936762b7caf90e0c1c2b5/pyparsing-3.3.3-py3-none-any.whl) | 126,420 | [PyPI JSON](https://pypi.org/pypi/pyparsing/3.3.3/json) |
| [`pyside6-6.12.0-cp310-abi3-win_amd64.whl`](https://files.pythonhosted.org/packages/a1/da/8e8514fc29ea916c3cd71a524480b77409e19ed12d709e8a5d73be089b81/pyside6-6.12.0-cp310-abi3-win_amd64.whl) | 578,958 | [PyPI JSON](https://pypi.org/pypi/PySide6/6.12.0/json) |
| [`pyside6_addons-6.12.0-cp310-abi3-win_amd64.whl`](https://files.pythonhosted.org/packages/02/41/ba3d52fe2acd942ebf71eb02b3bdf0897f7f6f4ce8f52289cb50228e48d3/pyside6_addons-6.12.0-cp310-abi3-win_amd64.whl) | 40,522,402 | [PyPI JSON](https://pypi.org/pypi/PySide6_Addons/6.12.0/json) |
| [`pyside6_essentials-6.12.0-cp310-abi3-win_amd64.whl`](https://files.pythonhosted.org/packages/03/61/9a7e32a37b224f68506785bfb0f288d516098ec71681782d72b695a6c95d/pyside6_essentials-6.12.0-cp310-abi3-win_amd64.whl) | 82,153,795 | [PyPI JSON](https://pypi.org/pypi/PySide6_Essentials/6.12.0/json) |
| [`pyside6_pdf-6.12.0.140-cp310-abi3-win_amd64.whl`](https://files.pythonhosted.org/packages/0e/8a/3f5eab9eb9e6486f0334b100322bbd0aff432dd90ad7977a3910979a163f/pyside6_pdf-6.12.0.140-cp310-abi3-win_amd64.whl) | 2,983,516 | [PyPI JSON](https://pypi.org/pypi/PySide6_Pdf/6.12.0.140/json) |
| [`pyside6_webengine-6.12.0.140-cp310-abi3-win_amd64.whl`](https://files.pythonhosted.org/packages/21/0d/260c7c286f2d4e8a49c099152a385414a872f022117f937824ca0a3f38e5/pyside6_webengine-6.12.0.140-cp310-abi3-win_amd64.whl) | 131,697,708 | [PyPI JSON](https://pypi.org/pypi/PySide6_WebEngine/6.12.0.140/json) |
| [`python_multipart-0.0.34-py3-none-any.whl`](https://files.pythonhosted.org/packages/f5/0e/090c52b122d8ec5fa37942c1410fea9cf04ce98bca0c84dde7f0aa11594d/python_multipart-0.0.34-py3-none-any.whl) | 32,585 | [PyPI JSON](https://pypi.org/pypi/python-multipart/0.0.34/json) |
| [`pywin32-312-cp312-cp312-win_amd64.whl`](https://files.pythonhosted.org/packages/03/d9/77040d3b43df3f3be32ea289433d660d2727f5ba327bc73be835127d9d60/pywin32-312-cp312-cp312-win_amd64.whl) | 6,914,841 | [PyPI JSON](https://pypi.org/pypi/pywin32/312/json) |
| [`referencing-0.37.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/2c/58/ca301544e1fa93ed4f80d724bf5b194f6e4b945841c5bfd555878eea9fcb/referencing-0.37.0-py3-none-any.whl) | 26,766 | [PyPI JSON](https://pypi.org/pypi/referencing/0.37.0/json) |
| [`rpds_py-2026.9.1-cp312-cp312-win_amd64.whl`](https://files.pythonhosted.org/packages/1c/84/1700cc748d0eaa747486e4e82882d2575224e6e9a3148df583058850c629/rpds_py-2026.9.1-cp312-cp312-win_amd64.whl) | 222,923 | [PyPI JSON](https://pypi.org/pypi/rpds-py/2026.9.1/json) |
| [`shiboken6-6.12.0-cp310-abi3-win_amd64.whl`](https://files.pythonhosted.org/packages/2a/b6/bee97e7a2edeab72aafabb46ee5adc939790a638d107860b4cad7a20e407/shiboken6-6.12.0-cp310-abi3-win_amd64.whl) | 1,265,476 | [PyPI JSON](https://pypi.org/pypi/shiboken6/6.12.0/json) |
| [`sse_starlette-3.7.1-py3-none-any.whl`](https://files.pythonhosted.org/packages/78/4d/6b0380b7dbb965b84c3368c0bfd85aa6ba1b9b825e9b8f42b8643efbab11/sse_starlette-3.7.1-py3-none-any.whl) | 18,969 | [PyPI JSON](https://pypi.org/pypi/sse-starlette/3.7.1/json) |
| [`starlette-1.10.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/88/2e/947cfe02def9371c07cd5bf5b6b61c829e9aecb9904db02a66cfafbc1eec/starlette-1.10.0-py3-none-any.whl) | 80,571 | [PyPI JSON](https://pypi.org/pypi/starlette/1.10.0/json) |
| [`truststore-0.10.5-py3-none-any.whl`](https://files.pythonhosted.org/packages/51/e9/3a7820be2bb0fe53b6bc9c3be26d3d1158004e4c3ab953aa6840b955b1e9/truststore-0.10.5-py3-none-any.whl) | 19,017 | [PyPI JSON](https://pypi.org/pypi/truststore/0.10.5/json) |
| [`typing_inspection-0.4.5-py3-none-any.whl`](https://files.pythonhosted.org/packages/de/0c/ea2544850a7c135e15033a5c7a8e7211136184b7ae63e2239d557c2b3019/typing_inspection-0.4.5-py3-none-any.whl) | 14,874 | [PyPI JSON](https://pypi.org/pypi/typing-inspection/0.4.5/json) |
| [`typing_extensions-4.16.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/49/d3/b8441a820a491ddfc024b0b0cf0393375b75ea13866d9c66727e54c2fc80/typing_extensions-4.16.0-py3-none-any.whl) | 45,571 | [PyPI JSON](https://pypi.org/pypi/typing_extensions/4.16.0/json) |
| [`uvicorn-0.54.0-py3-none-any.whl`](https://files.pythonhosted.org/packages/38/0c/b54a4fdd7f90a3af8b02ebc9ce6712c2c208b7926a2f7bad95c33ebbe943/uvicorn-0.54.0-py3-none-any.whl) | 87,427 | [PyPI JSON](https://pypi.org/pypi/uvicorn/0.54.0/json) |
