# 椭圆带圆孔工件：离线验收

这个用例由测试现场生成，不需要客户图纸、原版软件或设备。

1. 自制毫米 DXF：`OUTLINE` 上的完整椭圆中心 (40,30)、长半轴向量 (26,0)、轴比 0.6、ACI 色号 4；`HOLES` 上放同心 Ø10 的圆。调用 `preflight_dxf`，默认应拒绝椭圆。显式传 `ellipse_tolerance_mm: 0.05` 后预检通过，再用同样参数导入。不需要鼠标选区，用 `list_entities` 的图层条件就能分别取得闭合外框与圆孔 ID。
2. 用这两个 ID 计算 `closed_profile`，自动补偿、Ø4、工件原点 (10,5) mm，深度 2.5 mm、每层最多 1 mm、安全平面 5 mm。毛坯框用工件坐标 [−3,2,63,48] mm。三层为 −1、−2、−2.5 mm，每层先孔后外。孔刀心为工件坐标 (30,25)、Ø6；外刀心边界为 [2,7.4,58,42.6] mm。这个边界来自导入多边形的四个轴端加圆角补偿，不把多边形当原生椭圆。
3. 用当前预览哈希导出 `.cam-audit.json`，再独立读取。检查按原顺序的直线和真圆弧、每段相接；孔内两段半圆长度合计 6π mm，凸外框的圆角补偿长度等于原多边形周长加 4π mm。从报告里的真圆弧计算轴向极值，不仅看路径节点。
4. 保存工序和工程再重开，离线预览保持一致。新 R12 DXF 用毫米回读仍是绘图坐标，不是工件坐标：外框闭合，孔原心 (40,30)、Ø10。用 Ø10 刀具重试圆孔补偿应返回 `OFFSET_COLLAPSE` 并指向孔；预览不新增工序、文件或改写原图。

将 tests 加入 PYTHONPATH 后运行 `python -m unittest -v test_oval_part_roundtrip.OvalPartRoundTripTests test_bridge.BridgeTests.test_oval_panel_through_desktop_stdio`。审核 JSON 与 R12 都不是上机程序，没有验证实际切削精度。
