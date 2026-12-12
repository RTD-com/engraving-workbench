# 096 · 直弧混合深度离线审图

从同一个工程、同一条图形生成一张 SVG：上半张看平面线形、接头和走向，下半张看沿线累计距离与深度。它不是 CAM 工序、机床程序，也不能替代原版或实物验收。

## 使用

调用严格 MCP / 桌面内部命令 `render_mixed_trace_engraving_depth_review`，参数与 [095 数值剖面](mixed-trace-engraving-depth-profile.md)一致：当前工程的 `document_id`、`expected_revision`、稳定的 `entity_id`、`work_origin_mm`、`anchors`，以及可选的 `sample_fractions`。抽查比例仍会验证，但不改变图面，图中的折点只来自真实接头和深度锚点。

响应含 `svg`（`svg_media_type: image/svg+xml`）、身份、毫米单位、总长和深度范围。应用不写任何磁盘文件；若需肉眼查看，把响应的 `svg` 字符串本身另存成 UTF-8 的 `.svg` 后打开，不要存 JSON 的外层引号或转义。图中橘色菱形是原始接头，紫色空心圈是深度锚点，平面图内点／方块分别指起／终点。深度向下增加，零深保持在上表面基线。

平面等比显示，基于所选弧实际扫过的极值拟合，不根据端点猜包络；SVG `A` 保留圆半径和长、短弧及方向，锚点可把一段弧拆成多个同圆真弧。图面的深度比例与平面图无关，不可拿屏幕像素量工件。固定审图分辨率下，无法清楚区分的极浅弧、过密边界或无法稳定恢复的弧返回 `UNRENDERABLE_DEPTH_REVIEW`；用 095 数值剖面查看，不替换成弦线。文档身份只在 JSON 中，不进入 SVG；不接收上传 SVG、输出路径、脚本、字体文件或样式数据。

## 验收

- 复用 095 R5 +90°、非零原点样件。平面必须是 `M L A L`、各边同尺度，真弧色线接到两个橘标。在半弧点插锚点后出现两个 `A`，深度图在该累计距离处拐折；接头上的锚点保留两种标记。
- 反转图形、反转凸度符号：起终点对换，SVG 的 sweep 位随之反转，不改变平面线形。用 `(4,2) → (5,0) → (10,-5) → (12,-6)` 的 R5 +270° 另验长弧；端点之外的 `x=0, y=-10` 极值也必须框住。
- 取全零深度核对水平线。对比凸度 `0.002` 的可辨浅弧与凸度 `0.000003` 的不可辨浅弧（测试物）：前者仍有 `A`，后者 SVG 拒绝、095 数值仍可查。交叉、旧版本、输出路径及任意 SVG 参数均拒绝。重复查询的 SVG 完全相同；原文件、项目、选区及工序不变。

从仓库根、沿用[测试清单](jdpaint-test-ledger.md)的 PowerShell 环境：

```powershell
& $py -m unittest -v test_mixed_depth_review.MixedDepthReviewTests test_mixed_trace_depth_profile.MixedTraceDepthProfileTests
& $py -m unittest -v test_bridge.BridgeTests.test_mixed_depth_review_through_desktop_stdio
```

第一项在 XML 独立复核坐标、圆心、尺度、标志位与剖面；第二项经独立 Windows 桌面进程验证真实 MCP stdio。都只验证合成件。
