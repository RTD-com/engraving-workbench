# 115 改图后复核长圆木牌的孔壁厚

`check_capsule_mounting_clearance` 是内部只读 MCP 命令。它读当前工程明确指定的一个长圆外轮廓和两个圆孔。手动移孔、保存重开或从毫米 R12 DXF 导入后，都可重新核对；不要求孔心还在端弧圆心，也不会替你移孔、缩孔或重画外框。

输入当前 `document_id`、`expected_revision`、一个 `outline_entity_id`、两个不同的 `hole_entity_ids` 和独立的正数 `minimum_wall_mm`。外轮廓须是 113/114 同类的四接点轴向长圆，两真半圆相对且向外，两条相切直边连接；容许更换第一接点或全链反向。不猜测近似圆弧、交换错位接头或斜向外框。两个孔须是完整圆，坐标/大小沿用 1,000,000 mm 可核对范围；半径和外框有效轴段须大于 0.000001 mm。

分别返回两个孔的 `edge_meets_minimum_wall`、孔间的 `meets_minimum_wall`，以及总判定 `fits`。几何合规但壁厚不足时正常返回 `fits: false`，指出是哪个孔至外边，还是孔间不足；无效图形、图元 ID 或过期版本不返回部分结果。用原坐标的精确平方比较，不拿小误差补齐净距。圆心最近点落在轴段外时，按半圆的**端点**圆心检查，不把这段轴线无限延长。`*_lower_bound_mm` 是保守下界（平方根显示步距 0.000000001 mm），下界可能为负；它只用于解释，不替代精确判定。这仅复核二维设计，不代表材料强度、刀具/夹具或设备安全。

## 最小复现（合成样件）

1. 用 [114](capsule-mounting-plate.md) 画 60×20 mm 木牌（外框左下 `[10,-5]`、两个 Ø8 孔），取外框和孔的 ID。要求保留 5 mm，预期都通过：孔到外边各 6 mm，孔间 32 mm。
2. 把左孔从 `(20,5)` 移到 `(20,6)`，最薄恰为 5 mm 仍通过；再向上 0.25 mm，只该孔外壁失败，读数 4.75 mm。恢复 Y 再把左孔外移到 `(18.75,5)`，端弧处同样只有 4.75 mm，即使孔仍在轴线方向上也不通过。
3. 把孔心移至 `(35,5)` 和 `(45,5)`，到外边仍够，但孔间只剩 2 mm，要求 5 mm 则仅孔间失败。
4. 可从原工程重开，用新文档 ID 和原图元 ID 复验；或在导入毫米 DXF 后按图层取得新 ID。检查前后工程、选区、CAM 和文件不变；不用机器、不出设备文件。

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_capsule_clearance.CapsuleClearanceTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_capsule_clearance_through_desktop_stdio
```
