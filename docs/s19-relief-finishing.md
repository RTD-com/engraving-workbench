# S19 · 原生浮雕的平行精加工预览（阶段交付）

从当前工程内一个已声明设计基准的原生矩形高度网格，按一个明确的加工矩形计算三维平行线段。只接受平底刀；不读入原版刀路。当前入口是 Commands / MCP，不新增桌面工序、控制器后处理或仿真。

## 明确输入

先用 `list_height_grids` 和 `get_document` 确认网格、工程和当前版本。调用 `preview_relief_finishing(grid_id, spec, document_id, expected_revision, offset=0, limit=50, plan_hash=null)`。以下均为毫米：

| `spec` 字段 | 声明 |
|---|---|
| `units`、`bounds_work_mm` | `"mm"`，及工件坐标中的 `[左, 下, 右, 上]` 加工矩形。工件矩形和完整刀具扫掠范围必须在网格内。 |
| `tool` | `tool_id`、`kind: "flat_end"`、`diameter_mm`，不猜刀具默认值。 |
| `frame` | `frame_id`、`origin_drawing_xy_mm`、`xy_axes: "drawing_xy_aligned"`、`z_zero: "stock_top"`、`design_height_at_stock_top_mm`。工件 XY 是图纸坐标减声明原点，工件 Z 是原样本高度减声明的料顶设计高度。网格自己的 `z_datum_mm` 不参与该减法，也不是机床零点。 |
| `stock_thickness_mm`、`safety_z_mm` | 明确毛坯厚度，以及高于料顶的虚拟安全 Z。所扫设计高度须落在声明的料底到料顶之间。 |
| `stepover_mm`、`max_span_mm` | 最大行距和最大水平切削分段长度；行距不能超过刀具直径。 |

不对未声明设计基准的网格猜测 Z。精加工域须能容纳完整刀具，不能裁成越界刀路。网格至少两行两列。最多 200 个扫描行、4000 个切段和 120000 个局部插值核对点；任何必需条件失配、间距不可表示或超过上限时拒绝整次预览。

## 连续包络和结果

每段的圆刀连续扫掠投影，被一个沿段两端和左右各扩刀半径的矩形包住；同时覆盖所存工件坐标及实际映回图纸的值。用原样点的双线性曲面，在与之相交的每个网格小矩形的各角点做精确有理数极值检查。不是只量两端或几处采样。连接两段的同一 XY 点采用两侧包络高点中较大者，所以沿每个分段线性变化的 Z 都不低于完整段内可能遇到的设计高度。行内保持水平 XY 方向，行间只在虚拟安全 Z 连线。

每步返回 `type: "line"`、`motion`、`start_mm`、`end_mm` 及 `grid_id`、`boundary_id`、零基 `row_index`；切削段另带 `span_index`、`surface_z_bounds_mm` 和 `residual_upper_mm`。后者是本段投影包围框内的最大刀面离开目标面的**保守间隙上界**，便于定位会留下高余量的区域；不是实物残料厚度、未扫描区的覆盖证明，也不模拟材料去除。工具可能比真实圆刀所需抬得更高。

首屏返回 `plan_hash`；续页需同一网格、参数、工程版本及摘要，带上上一页的 `next_offset`。每页最多 100 步，先校验整次而非只检当前页。预览不更新网格、图纸或工序，不把虚拟连接或声明坐标变成机床指令。从[台账](jdpaint-test-ledger.md)查按序回归；原版、Windows、JDSimu 和加工验收仍由本地负责。
