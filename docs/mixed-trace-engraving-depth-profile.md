# 095 · 直弧混合变深剖面（离线）

`inspect_mixed_trace_engraving_depth_profile` 只读查询当前工程里一个开放多段线。不生成 CAM 工序、机床 Z、速度、空移或设备程序，也不验证原版“平行截线（精）”。调用不修改源图、选区、工程及工序。

## 输入、结果与边界

传当前 `document_id` / `expected_revision`、稳定 `entity_id`、`work_origin_mm`、`anchors` 与可选 `sample_fractions`。沿用 [092](line-engraving-depth-profile.md) 的毫米和深度锚点规范；深度是材料表面以下的非负数，不是机床 Z。仅接受恰四个顶点，只有索引 1 可带非零凸度，供中间段取原生带符号真圆弧；不把长弧换短、不替你反向。

全程比例基于两条直线与真实弧长。拿不准接头比例时先用仅首尾锚点查询，然后复用 `source_vertices` 返回的完整小数。两处接头即使没有锚点，也在确切源坐标切段；锚点恰好同值时同时保留两种索引，过近但不相等则拒绝。每段给 `source_segment_index`、`geometry_kind`、端点与深度，弧段另给工件坐标圆心、半径和不回绕的起终角以及带符号扫角。

闭合、重复/过近点、错凸度顺序、自交及重合都拒绝。拓扑基于表示后的精确二进制输入：两条直段用精确方向判定；直线与圆利用已知的共同根解析求另一根，再用弦侧判所选长/短弧。仅与未选的补弧相交时不误判；相切、另一根离接头过近，以及另一根太靠近所选弧边界时保守拒绝（几何间隔 0.000001 mm）。不是任意多段线、相切拼接或实切合格声明。

## 合成样件和逐项复测

1. 导入 R12 的开放 `POLYLINE`：`(-5,0) → (5,0) → (10,-5) → (10,-13)`，只有第二点凸度 `tan(π/8)`。原点 `[-8,-16]`。
2. 仅给 `(fraction, depth_mm)=(0,0),(1,2)`，应得三段、源索引 0、1、2。累计长度 `L=10+5π/2+8`；两个接头在第 10 和第 `10+5π/2` mm，工件坐标分别 `(13,16)`、`(18,11)`；深度各为 `2s/L`。
3. 抽查 `(10+5π/4)/L`，返回的工件坐标应为 `(18−5/√2,16−5/√2)`（不是弦的中点）。工件圆心 `(18,16)`，半径 5，扫角 +90°。在该点插锚点应得到两段 +45°；在精确接头上加锚点应保留两个身份。反转顶点并使中段凸度取负，扫角 −90°，反向抽查应落在同一 XY。
4. 首点改为 `(7,-4)`：额外真弧交点，拒绝；精确接头比例上加 `1e-9` 的锚点：拒绝；同时复查负扫角、270° 长弧、直段交叉、相切、错类型及旧工程版本。文件、选区、版本与工序应不变。

从仓库根、沿用[测试清单](jdpaint-test-ledger.md)的 PowerShell 环境：

```powershell
& $py -m unittest -v test_mixed_trace_depth_profile.MixedTraceDepthProfileTests test_arc_depth_profile.ArcDepthProfileTests test_polyline_depth_profile.PolylineDepthProfileTests test_line_depth_profile.LineDepthProfileTests
& $py -m unittest -v test_bridge.BridgeTests.test_mixed_trace_depth_profile_through_desktop_stdio
```

第一个命令验证几何、输入约束与只读行为；第二个通过独立 Windows 桌面进程验证真实 MCP stdio。二者皆只用合成件，不代表原版、控制器或实物验收。
