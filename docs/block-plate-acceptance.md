# 图块四孔板：离线验收

测试生成普通毫米 DXF：100×60 mm 闭合外框在 `OUTLINE`；同一个 `DRILL` 块基点 (5,7)，块内 Ø10 圆位于 (6,9)，使用图层 0 和 BYBLOCK。四次引用在 `HOLES`：插入点 (14,13)、(84,13)、(14,43)、(84,43)。不使用实物图纸。

1. 用 `flatten_translated_blocks: true` 预检然后导入。预检只读：5 个源对象、4 个图块引用、5 个展开结果。无鼠标选择时，仍能按图层取四个独立的圆，圆心为 (15,15)、(85,15)、(15,45)、(85,45)，均 Ø10。
2. 调用离线轮廓预览：Ø4、工件原点 (10,5) mm、深度 2.5 mm、每层最多 1 mm、安全平面 5 mm。三层为 −1、−2、−2.5 mm，均先四孔再外框。孔刀心分别为 (5,10)、(75,10)、(5,40)、(75,40)，均 Ø6；外刀心框 [−12,−7,92,57] mm，含四个 R2 真圆角，总长 320+4π mm。
3. 单独导出并核查审核 JSON，按实际行序检查相邻动作首尾相接、孔内两段半圆、外框四直段与四真圆弧。保存工程工序再重开，预览不变。R12 DXF 用独立库回读：仍是原图坐标、原图层和 Ø10 圆，不写入刀补结果。
4. 将第一个块原位置再插一次。CAD 导入应保留两个实体和各自 ID，不能偷偷去重；离线轮廓刀补应以 `DUPLICATE_EDGE` 拒绝，钻孔预检以 `DRILL_DUPLICATE_CENTER` 拒绝，不保存新工序或文件。

将 tests 加入 PYTHONPATH 后运行 `python -m unittest -v test_block_plate_roundtrip.BlockPlateRoundTripTests test_bridge.BridgeTests.test_block_plate_through_desktop_stdio`。这里仅核对软件离线的数据和几何，不是机床程序或实切验证。
