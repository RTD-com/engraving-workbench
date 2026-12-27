# A-113 · 外部试算与本机确认

**状态：云端源码和合成测试代码交接，均未执行测试或验收。** 前置 A-110、A-112。开发基准：main af1b7052665f43eaace94a0cee3f220c0d43adc5（本地 #172 已合 A102），草稿父提交 7d534b535969db69aef33e0dcf665d7fabc727bc。

## 范围

历史手册 R016/R020、已有 V1 和 S29 的操作状态、人工审阅、确认及撤销原则作为参照；并非声称 JDPaint 5.21 自带 MCP。外部 Codex 提议、工作台当前工程、真实 S29 试算和实际桌面确认对应同一不可复制使用的内存票据。不增加提交引擎，不改变普通 S29、S30 与 R12 路径，A114 才补工序影响后续操作，A115 才补连接与隐私诊断。本批没有云端远程控制、自动保存、刀路重算、实机协议或正式发布。

## 操作

1. 在桌面明确选择对象，打开「视图 → Codex 交接复核…」。与外部 MCP 的 get_document(review_selection=true) 核对同一工作区、工程 ID、修订、选区代数和确切对象 ID。以明确选择中的单孔右移 2 mm 为公用例，不推断其他同形对象。
2. 外部通过 [A112](a1-intent.md) 的 validate_edit_intent 核对明确参数。它仍然只读，不生成或改变任何票据。核对完全成功后，用其规范 steps、document_id、revision，以及四个 handoff 字段调用原 preview_edit_transaction。以下为字段示意，全部上下文及实际 ID/摘要必须替换成同一次核对的真实结果：

    {
      "steps": [{"operation":"move_entities","entity_ids":["实际ID"],"delta_mm":[2,0]}],
      "document_id":"实际工程ID",
      "expected_revision":0,
      "handoff":{
        "expected_workspace_key":"实际工作区键",
        "expected_selection_epoch":0,
        "units":"mm",
        "intent_hash":"A112 返回的真实指令摘要"
      }
    }

3. 本机重新核对 A112 同一输入，再走现有 S29 隔离试算，真实报告含 preview_id、plan_hash、改动、逐步原值与拟改值、关联工序状态／实际新增过期及具名方案影响。新增 workspace_key、intent_hash、local_confirmation_required:true、applied:false、writes_files:false；这些是交接封套，plan_hash 仍为原真实 S29 报告摘要。原报告完整有界，并冻结于同一个内存票据；外部返回对象的修改不会篡改本机审阅。旧工作台不认识 handoff 必须明确失败，不能去掉字段重试来替代本机确认。无 handoff 的旧 S29 调用与响应保持原样。
4. 桌面选择「接回当前外部试算…」，不是收到请求即弹窗。核对同工作区、工程版本、选区代数、对象及试算摘要；打开现有 S29 的只读审阅，显示原票据、完整原值、拟改值及整批末值。不是把 AI 返回的文本粘贴成第二份可修改计划，也没有在本地重新发另一张预览票据。可随时点取消。要改参数，取消并回到外部重新核对、试算；一次有效上下文内新发的明确 managed 试算会替换旧票据，即使其重新核对的参数不通过。A112 单独只读核对仍不撤票；若请求未通过 MCP 参数格式检查根本未送达，先取消本机旧票据再重提。
5. 只有本机打开该表单，用户实际点击「明确确认并执行整批编辑」才会调用私有本机入口；公共 confirm_edit_transaction 即使传 confirmed:true 对这个 managed 票据也拒绝 LOCAL_CONFIRMATION_REQUIRED，不消耗待审阅票据。共享 S29 确认重核同一计划，消费同一 ticket 后一次内存修改、一次普通撤销/重做；净零不增加历史、不抹去原 redo。取消、过期或中途状态改变不应用任何前缀。原无 handoff 的 S29 明确 confirmed 规则不变，不应混用来跳过本次本机审阅。
6. 确认后工作台的原有刷新显示真实图纸和历史。外部重新读取 get_document(review_selection=true) 核对新修订、相同选择 ID 和真实毫米外框；独立核对图纸实际位置及历史。并不是由外部网络等待确认后自动重放或替用户调用另一种写入接口。不会自动保存、重算，未认证实际机床可执行性。

## 失效处理

| 情况 | 处理 |
|---|---|
| 错工作区／工程／修订／选区代数，包括选回相同对象 | 拒绝试算或接回；重新读取，不能改旧报文的数字冒充重新复核 |
| 同一工作区新试算、改参摘要不符，或同报告重新申请 | 前一张 managed 票据失效；同 hash 的新 ID 也必须重新在本机审阅 |
| 工程改变、另存或保存状态变化、撤销/重做、换图、旧窗口取消、隐藏／最小化、切换表单 | 不允许旧显示确认；只取消本窗实际拥有的票据，不取消后来申请的另一张 |
| 五分钟有效期届满、重核过程超期、重复确认 | 旧票据不可使用；没有循环重试。重新读取和明确新试算 |
| 单请求 IPC 正常关闭 | 正常协议行为，不是失联；已送达的票据仍由本机决定 |
| 本地监听实际停止、服务端已知回应未送达或过大 | 所属 managed 票据或对应确切试算撤回；不得进行编辑。另一工作区、普通旧 S29 或新 ID 不被误撤 |
| APP_TIMEOUT/连接错误 | 没有自动重放。若服务端已处理但客户端不确定是否收到了响应，仍只能由本机人工审阅确认，查当前工程状态；不假设超时等于写入失败，也不将每请求 socket 当成持久会话 |

仅冻结公开的业务报告内容在进程内，不落盘、不新设外发权限、不识别外部真实客户端身份，不提供新外部提交工具。

## 本地交接

从真实最新 main 按已验收编号之后独立移植（当前从 A103 至 A113），保留 #171 隐藏/空图定位可用性、#172 生命周期、主线已验收普通预览撤票和上下文关闭逻辑。本地运行并分别记录定向及相邻回归：

    python -m unittest discover -s tests -p test_a1_confirm.py
    python -m unittest discover -s tests -p test_a1_intent.py
    python -m unittest discover -s tests -p test_a1_handoff.py
    python -m unittest discover -s tests -p test_a1_history.py
    python -m unittest discover -s tests -p "test_s29_*.py"
    python -m unittest discover -s tests -p "test_s30_chinese_edit*.py"
    python -m unittest discover -s tests -p test_bridge.py
    python -m unittest discover -s tests -p test_a1_catalog.py
    python -m unittest discover -s tests -p test_a1_state.py

自建测试须覆盖同形两对象、修改指定单孔和一次撤销、响应改动不能改本机内容、公共确认与隐私字段拒绝、原 S29 和抵消计划、选区 ABA、保存换工程、实际 IPC 正常断开、关闭监听重连、回应撤票精确 ID、超时和重入、参数与返回摘要校验。真实 Windows 原生操作、不同图形及图层、原版流程对照和真实 Codex 往返另行验证；原版/JDSimu/设备、验收和合并发布全部留本地。本批不声称通过。
