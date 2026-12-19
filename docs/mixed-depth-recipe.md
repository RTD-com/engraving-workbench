# 097 · 离线深度配方的保存与重开核对

在 [095 数值剖面](mixed-trace-engraving-depth-profile.md) 已支持的开放四顶点直—圆弧—直图形上，把工件原点和深度锚点另存为一份独立 JSON。重开工程后可以重新计算剖面，不用重新填写，也不会自动修改图纸、选区或工序。这不是加工程序或放行记录。

## 用法

1. 将图纸保存为 `.cad.json` 以保留稳定对象 ID。对当前工程调用 `save_mixed_trace_depth_recipe`，传当前 `document_id`、`expected_revision`、`entity_id`、`work_origin_mm` 和 `anchors`，以及 `output_path`，例如 `timber.mixed-depth-recipe.json`。它只在工作区根新建这一份文件，不能覆盖；保留返回的 `recipe_sha256` 就能检查配方文件是否改变。
2. 重开同一 CAD 工程后获取**新的**工程 ID 和版本。调用 `inspect_saved_mixed_trace_depth_recipe`，传 `path`、新 ID/版本，可选 `expected_sha256` 与 `sample_fractions`。它对照稳定对象 ID 与四个顶点的有序 XY、凸度摘要，匹配后重新运行 095，结果在 `profile`。即使原图外框相同，换弧、改方向或移动绑定图形也会拒绝；无关图元修改不影响绑定。直接重新导入 DXF 可能产生新对象 ID，不当作同一个对象。
3. 配方只存毫米、版本、范围、对象 ID、几何摘要、原点与锚点；不存临时工程 ID、完整几何、SVG、文件链接、刀具或设备字段。摘要用于检查一致性，不验证身份、出处、实际深度或实物。SVG 仍可用 096 查询；配方本身不依赖图形能否在固定画幅区分。

文件必须是工作区根的普通相对文件名，后缀 `.mixed-depth-recipe.json`，不接受目录、链接或设备名。读取仅用一份有大小限制的稳定 UTF-8 快照，未知字段、重复键、非有限值、超限及读到一半发生变化都会拒绝。

## 合成件复测

- 用 095 R5 样件从 DXF 导入，按 `[-8,-16]` 设工件原点。起点深度 0，半弧点的长度比例 `(10+5π/4)/(10+5π/2+8)` 深度 1.25，末点 2 mm。重开同一 CAD，摘要匹配应读出原剖面、两接头、新工程 ID；半弧点工件位置 `(18−5/√2,16−5/√2)`。
- 保持同一图元 ID、端点和外框，把凸度改为 0.2：拒绝；移动这条线稿 0.25 mm：拒绝；只移动无关直线：用新版本仍应通过。旧会话、错 ID/摘要、已存在目标、越界、双键和非有限输入都不能返回成功，也不会写入原工程。

从仓库根、沿用[测试清单](jdpaint-test-ledger.md)的 PowerShell 环境：

```powershell
& $py -m unittest -v test_mixed_depth_recipe.MixedDepthRecipeTests test_mixed_depth_review.MixedDepthReviewTests test_mixed_trace_depth_profile.MixedTraceDepthProfileTests
& $py -m unittest -v test_bridge.BridgeTests.test_mixed_depth_recipe_through_desktop_stdio
```

独立 Windows 桌面测试走真实 MCP stdio；仅做合成样件，不证明原版、设备或实物。
