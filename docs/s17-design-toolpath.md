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


## 四个原件的轴向长圆，不先编辑拼接

既有 `preview_design_toolpath` 仍直接接受原生闭合长圆多段线。若设计是两个独立的 `LINE` 和两个独立的真半圆 `ARC`，可以另用 Commands／MCP 的 `preview_capsule_contour_toolpath(edges, spec, setup, intent, document_id, expected_revision, offset=0, limit=50, model_hash=null)`，不先改 CAD 图：

1. `edges` 必须恰好四个不同的 `{"entity_id": "...", "reverse": false}` 对象，按操作者要求的闭环顺序逐个声明 ID 和是否反向。首件的定向起端即刀心同对应接点；不从选区、图层、最近端点或文件原序自动猜测。只接受显式同轴向的两条止于切点的直线和相对、同径、朝外的两条真半圆，横纵均可、顺逆均可。圆弧原始圆心、半径、端角、直线端点须严格相符。开口（包括只差一个浮点间隔）、缺边、曲边、多余接头、隐藏、锁定或不同的已存工艺角色拒绝，不做贴合或补边。
2. `spec` 明确 `mode:"closed_profile"`、`compensation:"inside"` 或 `"outside"`、`work_origin_mm`、刀径、总深、分层上限、虚拟安全 Z 及工件矩形。使用同一 S13 毫米平底刀与参数来源；`intent` 须明确 `profile` 或 `through_cut`，到料底/普通轮廓深度规则沿用本页上表。顺/逆由指定四件决定；可用 `direction` 核对，冲突拒绝而不悄悄重排。不接受 `start_near_mm`、自动补偿或沿线意图。
3. 保持两个原端圆心，按明确侧用原半径加或减刀具半径，重新精确求两条切线及真半圆。要求原图、实际工件和回映中的端点、圆心、极值及半径均可保持，坐标绝对值不超过一百万毫米。内缩半径不正、正但低于此范围的精度下限、无法精确表示或补偿刀心越所声明边界，均不返回任何页。该边界只核刀心，不验证完整刀具占料、夹具、切削方向、进给或现场。
4. 同一冻结 S14 模型记录完整的 `source.entity_ids`，按 S14 约定同一闭环的 `entity_id` 是首件 ID。另有明确的 `source_edges`，以及当前页 `cut_sources`（`action_index`、零起 `edge_index`、对应原 `entity_id` 和 `reverse`）；只在真实切段有该定位，不伪造其他动作来源。每层是一进、两真圆弧和两直线、再退出，不给任何额外跨工序联系。续页沿用相同工程、四件顺序/反向、刀具和配置及同一 `model_hash`；任何变化不能混读。

本入口是临时计算，不改原线/弧、选区、工序或文件，不自动进入已存刀路、ENG/NC 输出或设备。真实 Windows、原版和实物仍须本地独立验收。
