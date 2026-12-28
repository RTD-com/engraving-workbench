# A-117 · 操作帮助、错误指引与最少诊断

**状态：云端实现、合成测试代码和本地交接，未执行任何测试或验收。** 前置 A104、A108、A113；依据 R002 命令状态/提示、R019 版本和未知边界、R020 真实目标/输入/失败分支的复核。历史手册的菜单、键位和参数不能直接视为 JDPaint 5.21 实测。本帮助只描述本工作台现已登记的入口。开发基准 main 88c8864f479236c9e1de760065b1875310fc8e32（#173 已合 A103），草稿父提交 d60619fae20342330364c1e80c6d7c8e62507b93。

## 1. 实际入口与下一步

在「帮助 → 操作与故障帮助…」可选择当前命令、选择/图层、捕捉与点输入、数值、中文任务、AI 交接、工序影响、连接/隐私以及文件恢复。每个主题说明现有前提、输入单位、纠正方式与安全边界。下方入口、菜单和可用快捷键来自原 A101 真实命令清单，不维护一份虚构的原版菜单，也不会注册 MCP 工具。刷新或定位只读当前目录、打开真实菜单或聚焦入口，不点击执行、改变选区、取消现有拾取或应用票据。不存在、禁用或活动模态窗口阻挡时不执行定位。底栏原拾取/精确坐标与工具状态不改变。

## 2. 错误指引与修正

- 基础操作错误显示已知错误码、固定中文原因和具体安全下一步。精确点输入失败时重新手动点输入，使用 X,Y、@dX,dY 或 ~长度,角度（mm/度）；没有上一点不可用相对及极坐标。帮助本身不提交点。
- 通用数值表单及精确多段线的具体输入字段、S29 整批编辑可确定的步骤/毫米字段，使用「定位错误位置」实际聚焦对应控件（可确定步骤但无法确定字段时只定位步骤）。不会填值、重发或确认。用户自行纠正后重新发起原操作。中文编辑和空白绘制的基础任务错误可定位原句或候选；原语法、候选规则和预览确认状态不变。过期或被替换后原票据不能确认。
- 对无法判断具体原因或字段的错误，只给通用安全指引，不回显未知符号或原始异常内容。已存在的专属文件、CAD/CAM、模型及诊断报告继续保留原业务明细和既有界面；帮助主题提供相邻入口说明，不声称每一个旧专用表单都已改为同一控件。
- A111–A115 中，监听不等于外部客户端已连接；工作区错、原修订或选区改变、超时及回读失败须先观察当前工程。A113 managed 外部试算只能由实际本机界面审阅及确认。纠正入口不打开编辑副本、不消费原票据、不改变选择。交接复核与工序影响的只读读取错误也提供安全诊断；S29/S30 相同的业务异常与原 MCP 响应结构不作改写。
- A114 图形编辑不等于重算或释放刀路；读当前工序影响，按旧独立入口另行复算。A116 恢复须明确预览并另存为不同的新文件，由用户另行打开。已提交却未能读回时检查当前工程、历史或新文件，不能自动重复或覆盖。

## 3. 复制诊断

只在操作者实际点击「复制诊断」时产生剪贴板纯文本。内容是固定 A117 本机诊断格式版本、受控阶段/主题/错误码、中文原因/纠正、已知字段类别或有界步骤/行号。未知错误码归入固定 UNKNOWN。不会复制原异常字符串、报文、堆栈、路径、客户/图层名、对象 ID、图纸坐标、任务原句、工作区键、令牌、预览票据或参数值；不会读取模型凭据、保存文件、外发数据或构造命令。专用原业务报告可含正常的本地业务明细，不能代替本入口的安全诊断。旧字段改动、上下文失效或旧表单退役后，原错误位置不再有权操作新控件；实际已提交而读回未知的反馈仍只描述本次读回问题。

## 4. 本地验收顺序

从实际最新主线的已合编号之后逐项移植到 A117，当前应从 A104 开始。保留主线 #171、#172、#173 的原有定位、生命周期和取消失效保护，不整体合入草稿。以下测试未在云端运行：

    python -m unittest discover -s tests -p test_a1_feedback.py
    python -m unittest discover -s tests -p test_a1_catalog.py
    python -m unittest discover -s tests -p test_a1_actions.py
    python -m unittest discover -s tests -p test_a1_state.py
    python -m unittest discover -s tests -p test_a1_snap.py
    python -m unittest discover -s tests -p test_a1_handoff.py
    python -m unittest discover -s tests -p test_a1_intent.py
    python -m unittest discover -s tests -p test_a1_confirm.py
    python -m unittest discover -s tests -p test_a1_impact.py
    python -m unittest discover -s tests -p test_a1_privacy.py
    python -m unittest discover -s tests -p test_a1_recovery.py
    python -m unittest discover -s tests -p test_desktop.py
    python -m unittest discover -s tests -p test_s29_edit_transaction_desktop.py
    python -m unittest discover -s tests -p test_s30_chinese_edit_desktop.py
    python -m unittest discover -s tests -p test_s30_chinese_drawing_desktop.py

本地真实 Windows 窗口检查鼠标拾取期间打开并关闭帮助、当前字段聚焦、中文输入法、精确坐标纠正、键位冲突、低分辨率窗口、复制文本没有私人信息；然后使用真实同工作区 Codex 检查错误后的本机审阅与修正、不重放及只独立核对工序和恢复。对于原版 5.21 的提示栏及操作语义，另行记录实测差异，不以草稿代码当验收。没有设备输出或安装器发布。
