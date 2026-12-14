# S30 · 中文编辑任务、人工确认与实际读回

本阶段的本地编辑工作流由桌面、Commands 和 MCP 共用，不调用模型，也不解释任意指令。仅支持明确图纸对象的毫米平移或轮廓角色。查找、试算、确认和读回分离；上下文过期不写图。编辑本身不读写文件、不连接机器、不重算已有路径；下方另有明确确认的二维 DXF 交接，不生成 ENG/NC。实际工序影响只依据工程中的依赖状态。

## 1. 用明确的语句查找对象

调用 `resolve_chinese_edit_task(task, document_id, expected_revision)`。`task` 是一行，最多 12 个步骤，用 `；` 分隔，最后可加一个 `。`。以下示例中的 `实际对象ID` 要换成该图纸的稳定 ID：

```text
把对象「实际对象ID」平移 X+0.125毫米，Y-0.375毫米
把图层「内框」的圆弧平移 X0毫米，Y2毫米
把对象「实际对象ID」的轮廓角色设为沿线
把图层「标记」的直线的轮廓角色清除
```

- 对象指定方式二选一：`对象「完整ID」` 或 `图层「确切层名」的类型`。类型可用 `直线`、`圆`、`圆弧`、`多段线`、`贝塞尔曲线`。图层名沿用 [S28](s28-selection-candidates.md) 的精确匹配规则；ID 区分大小写。不会从“附近”“那个”“刚选的”推断对象，也不会替操作者更改当前选区。
- 平移必须写明 `X`、`Y` 和各自的 `毫米`；不移动的一轴也要写 `0`。可写正负、整数或最多 12 位小数，不接收科学计数法或省略单位。输入值及实际控制点须通过 [S29](s29-edit-transaction.md) 的几何与精度限制；不能把非零的位移默默当成零。角色写 `沿线`、`区域`、`外框`、`忽略`，或明确写 `清除`。
- 只读报告给每一步的 `clause_index`（从 0 开始）、真实 `candidates` 和逐步状态。`unique` 是唯一精确命中；`ambiguous` 时列出独立稳定 ID，即使它们的几何重合也不合并。`missing`、`missing_layer`、`hidden`、`locked` 等明确区分。每步最多展示 24 项；较大的匹配报告标为 `too_many`，须缩小范围或改用完整 ID，并非可确认的前缀。

## 2. 有歧义时明确取舍，再试算一次

展示候选报告。用相同原句、同一工程/修订/选区代数和 `resolution_hash` 调用：

`preview_chinese_edit_task(task, resolution_hash, document_id, expected_revision, expected_selection_epoch, choices)`。

`choices` 在没有歧义时为 `[]`；否则每个歧义步骤恰给一项 `{"clause_index":0,"entity_id":"操作者明确选的稳定ID"}`，不能替换唯一命中。任何缺失、不可编辑、太多或逾期的目标都会阻止整批试算。新发布的有效解析报告（即使同一句、或有未能解决的目标）会使同一工作台旧的中文任务试算失效。语法错误不撤回已审阅的试算。其他 S29 调用者的新票据不会被撤回。候选报告 5 分钟内有效。

试算用原 [S29](s29-edit-transaction.md) 实际编辑命令，报告 `resolved_targets` 及 `edit_preview` 中的全部前后几何、毫米外框、角色、实际将过期的已存工序。试算时不修改工程、选区或文件，不暴露可脱离中文任务使用的底层确认票据。

## 3. 获得明确同意后确认并核对结果

操作者逐步审阅后，只有明确同意才调用 `confirm_chinese_edit_task(task_preview_id, task_hash, document_id, expected_revision, expected_selection_epoch, confirmed=true)`，使用同一次试算返回的参数。`true` 是调用者提交的明确确认，不是身份认证。工程版本或原生选区改变（即使后来选回）、底层试算过期/被替换或任何后续步骤失败，旧票据不能提交；试算不能重放。通过才一次改图、可整批撤销。没有净变化不新增历史。

返回值使用**提交后**的 `revision` 和 `selection_epoch`。`readback_status: "current"` 时含 `result_id`、`result_hash`、真实 `entities` 几何/图层/角色及新过期工序的真实依赖状态。可用 `read_chinese_edit_result(result_id, result_hash, document_id, expected_revision, expected_selection_epoch)` 在同一工程、定稿修订和选区下复核这份结果，不能用它重放编辑。撤销、打开别的工程或随后编辑后不能把旧结果当作当前结果。若已执行，但刷新过程中版本又变了，明确返回 `applied` 和 `readback_status: "unavailable"`，不把另一版本的图形或工序当成这次结果。

见[顺序测试台账](jdpaint-test-ledger.md)。Windows 原生传输和实际加工验收不在本阶段范围。

## 桌面中文编辑

1. 打开「编辑 → 中文任务向导…」。输入一行上面的固定句式，再点「查找任务对象」。表格显示稳定 ID、图层、类型、图纸毫米外框和阻塞原因；一个步骤若有多项，仅可手动单选其中一个实际可编辑对象。重叠对象仍是不同 ID，既不会自动选中，也不会改工作台原生选区。若有缺失、锁定、隐藏或候选过多，改原句后重新查找。
2. 点「预览中文任务」，核对每个目标真实的前后几何、角色、外框及会新过期的工序。确认目标和参数正确后，单独点「明确确认并执行编辑」。用原 S29 事务写一次当前图纸，可整批撤销；不保存工程、导出文件或重算路径。
3. 向导会显示实际提交状态和定稿修订，可点「复核已提交结果」复核真实几何和工序。若真实提交后又出现外部改动，历史提交提示仍保留，但不拿旧图当当前结果。替换预检、改文字或候选、改变项目或选区、隐藏/最小化/关闭及切换命令会撤回本窗口尚未应用的预览，不撤回另一个调用者的票据。改回参数或选区也不能复用旧预览。

这一桌面入口只做查找、编辑和编辑结果复核；另行确认的文件交接目前使用下方 Commands/MCP 入口。

## 4. 另行确认二维 DXF 交接

编辑确认**不授权保存或导出文件**。需要交接二维 CAD 时，从步骤 3 的当前已核实结果另做一次预检。手工选定其中一个或多个稳定对象 ID（不自动取全图、选区或完整图层），并指定当前工作区根目录下一个从未使用的文件名，例如 `木牌 轮廓.dxf`。调用：

`preview_chinese_edit_dxf(result_id, result_hash, filename, entity_ids, format="dxf-r12", document_id, expected_revision, expected_selection_epoch)`。

- 仅支持原生二维直线、圆和真正的非零、非整周圆弧，实体按图纸绘制顺序而非输入 ID 次序。圆弧保留半径、起终点及 R12 模型空间 +Z 平面内的逆时针扫角（可跨过 0°）。图层及 ACI 色号也核对；不把多段线、原生 Bézier、隐藏/锁定几何或其它不支持内容换成替代图。稳定 ID 仅记录本次读回里与模型空间顺序的对应，**不写入 DXF**，也不写轮廓角色、已存工序、刀具或路径。
- 预检在内存用实际 R12 写法，并用独立读取检查计划字节。读取真实版本 `AC1009` 和模型空间，文件没有内嵌毫米单位，交接明确约定原数值是毫米（`unit_basis: "explicit"`）。在其它 CAD 打开或导入时，请明确选择毫米。
- 文件名可含常见中文和内部空格，不能含目录、驱动器、路径分隔、保留设备名、链接、重解析点或虚拟文件别名；同名普通文件、目录、链接一律拒绝。只接受已连接的普通本地工作区。检查不能证明安全便不输出。

审阅对象、方向、图层、实际文件名和 `planned_file_sha256` 后，只有取得**另一次明确同意**，才用同一次已核实的原结果、版本、选区和预检调用：

`confirm_chinese_edit_dxf(result_id, result_hash, filename, export_preview_id, export_hash, document_id, expected_revision, expected_selection_epoch, confirmed=true)`。

预检一次可用，5 分钟过期。在原子提交前或同一瞬间出现同名文件时，操作失败且**不覆盖**该文件；不会撤回刚才已完成的图纸编辑。已成功发布后还会独立读回刚写出的真实文件。若文件随后被替换、读回失败或原工程不再当前，返回 `status: "written"`、`readback_status: "unavailable"`，不返回已验证的交接标识，不自动撤回编辑或删除路径上他人的文件。文件交接不修改 CAD 工程或撤销历史。

验证通过会返回 `export_id`、真实 `file_sha256` 和独立模型空间读回。使用 `read_chinese_edit_dxf(result_id, result_hash, filename, export_id, file_sha256, document_id, expected_revision, expected_selection_epoch)` 复核这次交接。校验同一当前工程结果、普通文件身份和完整字节；同字节替换、截断、修改、换成链接或已过期一律拒绝。这次复核不写文件。Linux 开发回归已覆盖实际写入和解析；Windows 原生行为仍需本地验证，设备与原版验收不属本功能。
