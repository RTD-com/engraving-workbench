# A-512 · 依赖许可、通知完整性与数据隐私

**状态：云端源码和合成用例交接，所有测试未执行。** 在 A115、A119、A509 的真实现有实现基础上增量开发。主线 88c8864f479236c9e1de760065b1875310fc8e32 (#173 A103)，开发父 d2e9131a4e14ed6e5aade360345e2b5b79e23da8。A118/A119 的真实原生验收和 A120 本地门槛仍待 AGY。这里仅评审普通二维木工图纸工作台的安装材料和数据流；不生成成品、签名、安装、发布或改变任何外部模型操作权限。

## 1. 重用事实，而不是从文件名推断许可

目前冻结的 requirements.lock 与 docs/s33-inputs-win-amd64-py312.json 包含 CPython 3.12.10 embeddable 与 39 个固定 wheel。A509 校验冻结源码、管理脚本、输入索引、独立批准的 Setup、独立下载件及运行 ZIP。A512 在这些已有保护上重新利用现有 S33 wheel 成员映射、原 RECORD、依赖条件、固定 PyWin32 非运行成员排除与 Qt 逐所有者共享字节规则，**用只读 sink 逐件将源档案映射到实际运行 ZIP 文件清单**。生成的安装后 RECORD 也按同一算法重算和比较，不展开或导入档案，不写任何成品。CPython 原件中的每个成员同时与独立管理 runtime 清单核对。即使额外文件或替换通知与一份新制清单自洽，不能从冻结来源重建准确字节时仍拒绝。

每个组件记录公开锁定标识、版本、原档案摘要、实际 METADATA 摘要、许可声明类别（缺失、旧式、存在表达式、相互冲突/旧字段，或 CPython 附带许可）、声明通知数及候选通知成员的路径摘要、长度和真实内容摘要。存在表达式不意味着表达式完整合规，更不意味着已获权利。按照 [Python Core Metadata](https://packaging.python.org/en/latest/specifications/core-metadata/) 与 [wheel 格式](https://packaging.python.org/en/latest/specifications/binary-distribution-format/)，PEP639 声明的 License-File 应能在对应安装元数据目录中找到准确的实际普通文件，旧式声明仅接受可明确定位的通知；缺失、逃逸路径、重复或歧义拒绝核对。原始许可证和通知文件仍作为已登记依赖的原始字节保留，不在可复制 JSON 中回显内容、任意路径或 metadata 自由文本。候选通知不是所有三方义务的穷尽清单。

## 2. 本地只读目录与分发复核

使用 AGY 已选择的可信制作环境、冻结 checkout、独立批准的资源和源档案。以下仅为命令模板。绝不在客户工程目录、安装目录或私有资料库运行构建，不下载第三方包；没有实际原件就停止核对并记缺项。

    & $TrustedPython -I -S -B -X utf8 scripts/a512_distribution.py inventory --source $FrozenCheckout --commit $Commit --tree $Tree --bundle $SealedBundleManifest --bundle-sha $ApprovedBundleSHA --inputs $InputIndex --inputs-sha $ApprovedInputSHA

inventory 的零退出码只说明已列来源/候选通知目录，不允许分发。其 identity 不含 Setup 摘要；先核目录，再按 A509 准备同一冻结候选的实际独立本地批准及下载件（如仍未批准，可由 AGY 在独立本地验收文件间进行演练）。实际分发前运行：

    & $TrustedPython -I -S -B -X utf8 scripts/a512_distribution.py review --source $FrozenCheckout --commit $Commit --tree $Tree --bundle $SealedBundleManifest --bundle-sha $ApprovedBundleSHA --inputs $InputIndex --inputs-sha $ApprovedInputSHA --approved-setup $ApprovedSetup --setup-sha $ApprovedSetupSHA --downloaded-setup $DownloadedSetup --a509-record $A509LocalRecord --a509-record-sha $IndependentA509SHA --record $A512LocalRecord --record-sha $IndependentA512SHA

未提供记录时可先去掉对应 record/record-sha 参数对。review 会从真实 A509 结果重新核对精确身份及本项来源，未完成项返回 blocked_pending_review 和非零退出码；错字节、错记录或格式错误返回 refused 和固定错误分类，不反射原始错误文本、请求、证据位置。即使所有记录结构均完整也只返回 records_complete_only、release_authorized:false；不是许可证、签名、本机验收的独立法律/实地结论，更没有自动发布。A120、A514、A515 独立门槛保留；A509 当前复核脚本依旧标明 A512 为后续本地关口。未经 AGY 核实不能将内部构建定义、候选包或试装包向普通用户分发。云端不调用任何制作/发布流程。

### A512 人工核对记录

本地用实际 review 首次返回的完整 identity（含 Setup sha256）、inventory_sha256 及每个 components 行真实 component、archive_sha256、evidence_sha256。保存严格 JSON，必须覆盖全部 40 个实际组件（固定基线；以后按实际锁）以及下列七项整体复核。示例以占位文字说明字段，不是可提交的通过记录，不能复制固定摘要冒充证据。

    {
      "schema": 1,
      "identity": "<实际 review 输出 identity 对象，原样>",
      "inventory_sha256": "<实际输出摘要>",
      "components": [
        {
          "component": "<实际组件键>",
          "archive_sha256": "<真实原档案摘要>",
          "evidence_sha256": "<真实许可目录行绑定摘要>",
          "distribution_right": {"state":"pending","record_sha256":null},
          "bundled_components": {"state":"pending","record_sha256":null},
          "notice_delivery": {"state":"pending","record_sha256":null}
        }
      ],
      "reviews": {
        "project_and_public_assets": {"state":"pending","record_sha256":null},
        "build_tools_and_runtime_rights": {"state":"pending","record_sha256":null},
        "qt_license_route": {"state":"pending","record_sha256":null},
        "qt_library_replacement_and_seal": {"state":"pending","record_sha256":null},
        "third_party_obligations_and_notice_access": {"state":"pending","record_sha256":null},
        "package_exclusions": {"state":"pending","record_sha256":null},
        "model_and_diagnostic_privacy": {"state":"pending","record_sha256":null}
      }
    }

状态 missing、pending、failed、verified；verified 仅在 AGY 实际取得、核验独立原记录后填写真实原记录 SHA-256。不得把本工具自身的 evidence_sha256 当法律批准，也不得因许可字段缺失而猜通过。机器仅校验当前候选与记录摘要/完整性绑定；原始审核记录、合同、账户、签名私钥、审阅人资料与现场路径必须留在本地受限位置、不放安装包、公库或 CI。未核实的再分发权不得进入成品；若没有有效来源或通知，先停分发并由本地取得许可或调整合法输入，不能删除通知或降低字节保护以通过检查。

## 3. 许可与通知的实际复核范围

下列是原厂公开核查入口，不是本候选实际授权结论。

- [Python 许可](https://docs.python.org/3.12/license.html)：以实际 CPython embeddable 版本和 LICENSE.txt 为准。
- [ezdxf 文档](https://ezdxf.readthedocs.io/en/stable/introduction.html)、[MCP SDK](https://github.com/modelcontextprotocol/python-sdk)、[Pydantic core](https://github.com/pydantic/pydantic/blob/main/pydantic-core/LICENSE)、[NumPy 许可说明](https://github.com/numpy/numpy/blob/main/doc/source/license.rst)提供初步来源线索。各平台及版本的 wheel、内置编译库、字体、加密依赖和 Rust/C/C++ 三方组成应实际逐份核验，不能以库名或 PyPI 上传元数据替代实际档案许可。
- [Qt for Python 许可](https://doc.qt.io/qtforpython-6/licenses.html)及 [Qt LGPL 义务](https://www.qt.io/development/open-source-lgpl-obligations)：区分实际社区或商业授权，各 PySide6、Shiboken、Qt Addons/Pdf/WebEngine 内含第三方软件的通知和义务须独立确认。尤其严格运行时字节绑定与适用许可下用户修改/替换库、再链接的义务需要本地合法兼容方案或适用商业授权，不能擅自降低已存在的完整性保护，也不能据此宣布满足 LGPL/GPL 或确已购买许可证。
- [Microsoft VC++ 文件分发](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files)、[Inno Setup 实际许可](https://github.com/jrsoftware/issrc/blob/main/license.txt) 与 [商业许可说明](https://jrsoftware.org/inno-setup/purchase)：由本地负责人核实际工具版本、使用/再分发权限、需附带的通知、签名和原始证据。工具不购置许可、不签名。不自行设置项目代码或图标的许可证；源码公开可见不能替代产品所有者的分发授权。
- 用户必须能够取得适用的许可证、版权通知和履行适用义务的信息。已有运行时内的原始 license / notice 文件不裁剪；若实际材料需要补充源代码提供、第三方通知或其它履约文件，请本地负责人先批准其**准确内容和公开范围**，再决定安装定义和清单如何登记。未落实前 notice_delivery 或整体 third_party_obligations_and_notice_access 不得填 verified。不可复制未经准许的授权证明、厂商原件或私有图纸冒充通知。

## 4. 数据分区与隐私

A509 的冻结源码名单与 A119 固定安装资源、所有权登记保持；本项额外把完整运行环境映射回实际固定来源，不接纳未知运行成员。客户工程、导出件、缓存、恢复、个人偏好、外部客户端配置、模型账号、签名和日志等不作为安装输入，不读其他工作区；合法公开依赖自身的资源另由本地核真实来源及分发权限。单靠扩展名、哈希或冻结代码不能证明不存在嵌入的秘密，须对实际批准包做本地范围审阅，不添加真实秘密扫描样本或输出。

- 保持 [A115](a1-privacy.md) 的最少只读 MCP 状态与 [A117](a1-feedback.md) 的固定分类诊断。主动业务查询可在授权本机得到图纸/路径；不要把该查询结果或 A119 主动打印的本机配置示例作为对外诊断。拒绝不会回显自由文本、未知元数据字段的值、私有路径/账号、令牌及异常栈，工具不上传任何审阅记录。
- 保持 [可选模型建议](model-suggestion.md)：用户本机手填 HTTPS 目的、模型、提示词和本次密码框凭据，逐次实际外发审阅、明确同意才发送一次，认证头独立，退出/改参/取消/过期丢弃许可；没有自动读取环境变量模型 key、自动发送图纸、自动模型替换或重放。SDK/外部服务自身日志须本地复验，已发送字节不能撤回。无 Codex 或 API key 仍能手工画图。现阶段不存在最终版的内置 AI 助手通道，A219 实际实现后再验证。
- 本轮不修改普通图纸数据、编辑/确认/历史、防误恢复及旧版卸载，未改变任何桥接权限。只读审核不能被解释成许可证授权、签名或发布操作。

## 5. 本地测试代码与复核

tests/test_a512_distribution.py 是公开合成源码，含实际 S33/A119 源→合成资源→只读复核链（全部不可运行的假二进制，不调用原生编译器、无真实第三方样件或账号），明确对错记录、重封存但额外或被替换的 runtime 成员、PEP639/旧式许可通知、固定诊断、现有模型一次性审阅和无历史改动的正反例。全部待 AGY 执行：

    python -m unittest discover -s tests -p test_a512_distribution.py
    python -m unittest discover -s tests -p test_a509_distribution.py
    python -m unittest discover -s tests -p test_a1_candidate.py
    python -m unittest discover -s tests -p test_s33_offline_runtime.py
    python -m unittest discover -s tests -p test_s33_qt_shared.py
    python -m unittest discover -s tests -p test_a1_privacy.py
    python -m unittest discover -s tests -p test_a1_feedback.py
    python -m unittest discover -s tests -p 'test_model_suggestion*.py'

逐编号静态移植至最新已验收主线，保留本地修复，不整体合并旧历史开发分支。A512 仅交付源码、合成用例代码与文档；实际原件、许可证、Windows/真实 Codex、安装/签名、正式发布与最终 Codex 独立复验均待本地，不得宣称已通过。
