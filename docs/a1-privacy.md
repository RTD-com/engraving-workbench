# A-115 · MCP 连接状态、最少信息与隐私

**状态：云端源码、合成测试代码和本地交接；未执行测试或验收。** 前置 A111，保留 A112/A113 外部指令、A114 工序影响的原语义。开发基准 main af1b7052665f43eaace94a0cee3f220c0d43adc5（#172 已整合 A102），草稿父提交 8b2b6248d60e9d5cdc0277200346589afe187521。

手册 R016 关于保护原工程及交换副本、R017 版本区分、R020 按当前对象和真实状态核对作为参照。MCP 连接与模型隐私是工作台自己的本地接口，不声称 JDPaint 5.21 提供。未装 Codex 或没有模型账号也可以正常手工绘制、编辑、保存和撤销；不为了桥接失败绕过同工作区的单实例锁。Windows 原生权限和实际 Codex 接入由本地确认。

## 1. 仅在需要时配置外部工具

先用现有的 Python 环境打开工作台，选择独立的工程工作区，不指定系统盘根目录、个人主目录或整个其他项目。Codex 在本机配置 stdio 工具，示例中所有路径都是占位，请替换为自己已确认的现有环境和相同工作区：

```toml
[mcp_servers.engraving]
command = 'D:\YourPythonEnv\Scripts\python.exe'
args = ["-B", "-X", "utf8", "-m", "engraving.mcp_bridge", "--workspace", 'D:\YourDrawingWorkspace']
```

例如已正确安装本工作台的 Python 环境也有 `engraving-mcp --workspace <同一目录>` 入口。无需为了此配置重装 Python、安装外部 Codex 或填模型 API key。A119 才负责正式 Windows 安装器及安装后稳定入口。这里不自动改 Codex 配置，不自动寻址另一工作区、不开放 TCP/HTTP 远程监听。

现有 Qt 同用户本地 socket 使用规范化工作区路径的固定键；同目录工作台只允许一个监听锁。工作区键方便比较，**不是认证 token，也不是客户端身份**。桌面文件选择、既有工作区内的业务文件读写及实际模型外发授权继续分开；连接成功不扩大权限，没有新增远程写工具或关闭/放弃工程权限。

## 2. 区分连接事实

状态栏「Codex MCP」悬停或「视图 → Codex 交接复核…」，只显示工作台打开、当前本地监听状态、真实短请求状态、最近一次受控处理类别和工作区键。不会展示完整路径、对象、图纸、令牌、模型地址、请求或回应正文。

- **工作台窗口已启动**：没有外部工具也能手工工作。
- **本地监听已启动／可连接**：只说明 Qt socket 当前能受理同用户请求。
- **实际本地请求会话处理中**：确实收到请求数据。监听打开而无请求，不是正在与 Codex 通话。
- **实际本地请求已处理并排队回应**：记录本机观察到的处理事实，不保证对方收到，也不证明持续在线。
- **观察到本地请求中断或回应未送出**：根据实际未完成帧的断开、已知发送失败或关闭监听判断，不根据“很久没调用”猜测失联。正常一请求一 socket 的关闭不是失联。
- **持久客户端身份与会话未知**：这一版本没有独立持久 stdio 进程监控或认证握手，无法凭工作台监听或既往请求判定 Codex 进程退出；不能把没有请求误称已掉线。实际外部客户端崩溃发生在正常短请求结束之后时，其已送达待审阅 managed 票仍只可由本机明确审阅和确认，受原上下文、五分钟、取消及关闭监听保护。需要撤回时点本机取消；长期会话退出的单独寿命联验仍待真实环境。

外部若只想确认连接，不必读取整个工程。调用 **`get_bridge_status()`**；也可显式带桌面显示的 `expected_workspace_key`，错键明确拒绝。成功返回且仅返回以下字段（键值示意）：

```json
{
  "scope": "bridge_status",
  "schema_version": 1,
  "workspace_key": "本机实际工作区键",
  "workbench_context": "available",
  "local_transport": "response_received",
  "persistent_client": "unknown",
  "client_identity": "unverified",
  "authorization": "unchanged"
}
```

`response_received` 只在外部连接探针收到符合规范及工作区键的真实回应后记录。如果直接在 Commands 中读取同一最小上下文，则为 `not_observed`，不冒称真实 IPC。若回复不符合最少字段或不匹配绑定键，拒绝，不转发未知字段。探针不读取当前工程、选择、文件或模型，也不生成数字工序、创造/替换/取消任何票据。真正操作工程前仍应通过 [A111](a1-handoff.md) 核对当前文档和有序选区，再走 [A112](a1-intent.md)/[A113](a1-confirm.md)；A114 工序影响仍属真实业务报告，不能当连接证据。

## 3. 断线和重复请求

| 已观察到的事实 | 下一步 |
|---|---|
| APP_OFFLINE / PIPE_UNAVAILABLE | 核对同一目录、窗口及本地监听；不要自动切换到另一窗口 |
| WORKSPACE_MISMATCH | 停止操作，核对本机工作区键 |
| APP_TIMEOUT | 等待超时，先读取当前工程、修订和历史，不能据此断言此前写入失败 |
| CONNECTION_LOST / RESPONSE_UNSENT | 已知连接中断或未完整回应，先读当前状态，不重放 |
| INVALID_RESPONSE / RESULT_TOO_LARGE | 无法确认完整回应，重新读取或缩小合法查询范围，不降级绕过 |
| 错参数、未经明确确认、旧修订/选区 | 纠正并重新审阅，不替操作者选择或确认 |

传输仍一请求一次连接。重复可读触发不会重复执行同一帧；旧窗口或旧响应失败只按实际工作区、预览 ID 与计划摘要撤回 **该** 已知未送达的 A113 managed 票据。这包括真实处理中断、结果不可编码/过大、短写或已知 socket 发送错误。没有确切票据身份则不撤别人的票。旧请求失败、错误工作区或正常结束，本机普通 S29/S30 和更新的另一张 managed 票不因此取消。关闭本地监听仍按原 A113 规则取消同工作区 managed 票。已实际应用的编辑不自动回滚、不补发，APP_TIMEOUT 不表示编辑没发生。正常回应排队也不证明外部读取了全部字节。

## 4. 最少信息、日志及原有模型授权

新的连接诊断只使用固定字段和受控状态类别。泛型参数、报文解析及传输编码错误不拼接任意输入值、未知字段名或 raw exception；本应用传输异常日志不附 traceback、请求体、回应体或凭据。普通域命令仍返回操作者主动请求的业务结果及有用业务错误（例如旧版 get_document 的文件路径、对象参数、工序明细），这些是本地同用户上下文的数据，不应被复制到公开故障日志。MCP SDK 由项目固定版本提供；本次云机可见 SDK 1.29.0 而项目要求 2.3.0，因此没有采用未经验证的 SDK 持久会话钩子，也不保证所有第三方 SDK 或外部客户端的日志行为。请在本地实际环境复核 SDK validation/错误显示和保存日志设置。

可选 [模型建议](model-suggestion.md) 完全不属于 MCP 控制权限。仍需操作者在原本地窗口逐次看实际目的、协议、正文和模型，明确同意后才外发一次。令牌只在本次认证头使用，取消、过期、改参/换图和迟到结果遵循原规则。探针、请求中断、连接成功都不会读取或发送模型令牌、自动外发图纸或为其它操作授权。服务外发字节已经送达时无法撤回；不声称外部厂商不会记录。无需要模型的工作可完全离线。

## 5. 本地验收交接

以真实最新 main 已接受的编号为准独立移植 A103–A115；若后续主线推进，跳过已经验收编号。主线 #171、#172、A113 票据保护和 A114 工序报告不覆盖、不整体合入长期草稿。新增用例均合成公开图，不读取客户文件、实际凭据或原版素材。

- 无 Codex、无模型凭据：独立打开窗口，绘圆并撤销/重做。分别观察监听未启动、已启动无请求、实收请求、中断及普通完成，确认不混淆客户端持续身份。
- 两份同名不同目录及正确/错误工作区键：实际最小探针不含项目名、完整路径、对象、图纸、令牌；A111、旧 get_document、文件工作区保护独立复核。
- 传输与未知字段恶意合成字符串、绝对路径、坏报文、超时、恶意错误回应，检查受控诊断和应用日志无输入/路径/token/traceback；不弱化原严格 schema，不改业务命令结果。测试 MCP 注册是否为只读、无新写权限。
- 已有 A113 外部试算：模拟真实未送达、编码失败、大回应、短写、重入断开，只有完全匹配的真实 ticket 失效；旧请求不误撤新票或普通 S29/S30。正常已处理请求断开不撤票，监听停止撤匹配；失败不重放，不新增历史。
- 实际 Qt 半帧断开、完整回应后关闭、真实客户端返回超时、坏回应；收发最多一次。已提交或无法确认时只读回当前图，不自动保存或再次修改。
- 模型建议已有未授权审阅期间探针和连接诊断不泄露协议数据、令牌、不外发/替换许可；原单次同意及取消继续运行。

```powershell
$env:PYTHONPATH="src"
$env:QT_QPA_PLATFORM="offscreen"
python -m unittest discover -s tests -p test_a1_privacy.py
python -m unittest discover -s tests -p test_a1_handoff.py
python -m unittest discover -s tests -p test_a1_intent.py
python -m unittest discover -s tests -p test_a1_confirm.py
python -m unittest discover -s tests -p test_a1_impact.py
python -m unittest discover -s tests -p test_a1_catalog.py
python -m unittest discover -s tests -p test_a1_layout.py
python -m unittest discover -s tests -p test_bridge.py
python -m unittest discover -s tests -p test_workspace_paths.py
python -m unittest discover -s tests -p 'test_model_suggestion*.py'
python -m unittest discover -s tests -p 'test_s29_*.py'
```

本地还需真实 Windows 11 x64、项目指定 MCP SDK、外部 Codex 同一目录的真实调用及断开/重连、异常日志和手工/AI 操作回读。云端本项只交代码，未运行上述命令或设备，也未发布安装包。
