# 104 四段真弧线稿：离线核对长度、接头和深度

`inspect_extended_mixed_trace_depth_profile` 只读查询恰五个顶点的开放多段线：直线—真圆弧—直线—直线，或整链反向。先读当前 `document_id`、`expected_revision` 和稳定 `entity_id`。传入两个毫米数的 `work_origin_mm`、2–32 个随真实累计长度递增的锚点 `{fraction, depth_mm}`，可再传最多 64 个递增的 `sample_fractions`。深度以表面向下的非负毫米数表示，在相邻锚点之间线性插值。必须包含比例 0 和 1 两端的锚点。

回复按源顶点顺序返回全部三个接头和采样值。圆弧保持圆心、半径和有符号扫角，不用弦长或折线替代。源弧在正常方向索引为 1，反向为 2；在弧上的深度锚点会分段，但保留同一支持圆。第 095 批原来的三段工具和配方、V 槽验收、CAM 入口均未扩大范围。

四段线稿与相应离线报告均在图纸和实际工件坐标中检查接头、非相邻段和支持圆间隙。平移舍入导致末段折回时，即使报告摘要、分层深度都相符也拒绝。

## 最小复现（毫米）

1. 在测试文件 `tests/test_extended_mixed_trace_depth.py` 运行 `write_traces` 生成合成 R12 DXF，按毫米导入。选 `FORWARD` 层的 R5。五点是 `(-5,0), (5,0), (10,-5), (10,-13), (18,-20)`，第二段的凸度为 `tan(π/8)`。
2. 原点 `[-8,-16]`，总长 `L = 10 + 5π/2 + 8 + √113 ≈ 36.48412745 mm`。锚点取 `(0,0), (m,1.25), (1,2)`，其中 `m=(10+5π/4)/L`。在 `m` 抽样，工作坐标应为 `(18−5/√2,16−5/√2)`，不是弦中点；在最后一段中点，工作坐标应为 `(22,-0.5)`。第三接头 `(18,3)` 即使没设锚点仍出现。
3. 在 `REVERSE` 层以反序锚点（`1−fraction`）复核同一点，半弧的两个分段扫角从各 +45° 变各 −45°，对应位置和深度不变。用 `ARC_CROSS` 层把尾点换成 `(6,1)`，会穿过支持圆，必须拒绝，不返回部分结果。

新增直段以精确有理计算核对至整个圆盘的距离，不采样猜交点；距离不超过半径加 0.000001 mm 就拒绝，即使只靠近未被选中的那半段圆。与非相邻首直段相交、接触或过近也拒绝。额外直段接头的折回、重叠或近乎共线，重复/过近点、闭合、多弧和旧工程版本均不接受。这里只验证离线几何；不改图纸、选区、CAM，不导出设备程序，也不代表实切验收。

## 复测

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_extended_mixed_trace_depth.ExtendedMixedTraceDepthTests
python -B -X utf8 -m unittest -v test_mixed_trace_depth_profile.MixedTraceDepthProfileTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_extended_mixed_trace_depth_through_desktop_stdio
```

第三条走真实 Windows 桌面和 MCP stdio。人工可对照正向/反向半弧无换位、第三接头仍可查，以及替换尾点后整条拒绝。
