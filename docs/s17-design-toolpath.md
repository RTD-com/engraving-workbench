# S17 · 从设计直接生成统一离线刀路

从当前工作台的明确设计选区计算刀心，不必先保存工序。不读取 JDP/ENG 的参考动作，不从参考路径回填。桌面继续使用「加工 → 二维刀路预览」操作既有几何；此处的统一动作分页可通过 MCP 或内部 Commands 使用，不新增桌面表单和 CLI。

## 请求和边界

调用 `preview_design_toolpath(entity_ids, spec, setup, intent, document_id, expected_revision, offset=0, limit=50, model_hash=null)`。

- `get_document` 获取工程标识和版本。明确列出当前图纸的非空、无重复设计对象 ID；不会从图层名、选择顺序猜测刀具或使用参考 ENG。
- `spec` 采用 `cam_preview` 参数。先调用 `cam_preview` 取得规范化的 `parameters`（包含默认补偿、原点等），随后按 [S13](s13-machining-setup.md) 填写本次 `setup`：`units: "mm"`、`stock`、`tool`、`frame`、`sources`。来源字典必须显式包含 `stock`、`tool`、`frame` 和每个规范化参数键。兼容时可以把原始 `spec` 继续传给 S17；不会自行保存设置。
- 本入口仅接受已声明的平底刀，使用已有通用几何和严格校验；开放线、圆弧、多段线，闭环及其内外补偿沿用 CAM 的计算。补偿、闭环方向和起点用同一组 CAM 选项，保留真实线弧及原顺序（自动补偿时内轮廓优先），不假设顺逆铣。原生 Bézier、口袋、钻孔、浮雕不在本入口范围。

| `spec.mode` | `intent` | 深度（正的毫米数值） |
|---|---|---|
| `on_line` | `trace` | 严格小于声明的毛坯厚度。沿图纸路径，不做刀径补偿，也不视为切穿。 |
| `closed_profile` | `profile` | 严格小于声明的毛坯厚度。指定内、外、自动或无补偿。 |
| `closed_profile` | `through_cut` | 须正好等于声明的毛坯厚度。仅代表几何刀心路径到料底，不增加过切、板垫余量或安全保证。 |

## 读取动作

首屏返回暂态工序 ID、参数、毛坯、刀具、坐标系及来源，另有 `step_count`、`model_hash`、`next_offset` 和本页 `steps`。每页最多 100 步；续页传相同选区、参数、设置、意图和版本，带回上一页的 `next_offset` 和 `model_hash`。偏移恰等于动作总数时返回空页，超过总数则拒绝。不接受其他工程或版本的标识，错误时重新读首屏，不混读。即使只读一页，仍先完整校验选区和生成模型。

动作沿用 [S14](s14-toolpath-model.md) 结构，补上每条在模型中的 `index`。切削、进退与虚拟连接按各自含义报告；没有停顿、换刀或不明的设备指令。每一段圆弧保留圆心、半径和带符号扫角，不通过折线猜测。操作前后工程、现有工序和文件不变。结果不能作为控制器文件或实机安全依据。整体验收见[测试台账](jdpaint-test-ledger.md)。
