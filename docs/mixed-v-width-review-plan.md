# 103 多线稿槽宽验收：另存方案，重开再核

同一组线稿需要反复复核时，用 `save_mixed_trace_v_groove_width_plan` 显式另存目标和允差。重开项目后用 `inspect_saved_mixed_trace_v_groove_width_plan` 读回。方案是**验收标准，不是合格证**：理论结果超差也允许保存，读取时会重新计算结果。适用范围与 [102](mixed-v-groove-width-batch.md) 相同，只查 1 至 8 条独立的直线—真圆弧—直线。

## 最小复现

1. 用 `tests/test_mixed_v_groove_width_batch.py` 的 `write_fixture` 生成合成 R12 DXF，按毫米导入。只用 `TRACE_0` 和 `TRACE_1` 两条分开的 R5。保存工作台工程，并用 `get_document` 和 `list_entities` 取得当前版本及稳定 ID。
2. 共用工件原点 `[-8,-16]`、理想锥体 `{"tip_flat_diameter_mm":0.4,"included_angle_deg":60,"max_effective_diameter_mm":6}`。以弧长比例 0–1 做全段检查，目标 `0.4 + 2/√3` mm，允差 0.1 mm。两端深度都是 1 mm；第一条恒深，第二条在真半弧加一个 1.25 mm 锚点。该锚点按第二条反向走向取 `(8+5π/4)/(18+5π/2)`。
3. 带当前 `document_id`、`expected_revision`、`work_origin_mm`、`cone`、`cases` 调用保存，并且给 `output_path` 一个新的工作区根文件名，例如 `wood-review.v-width-review-plan.json`。回执中的 `plan_sha256` 可保留供下一次锁定文件。
4. 重开工作台项目，再取当前文档版本。给读命令 `path`、当前 `document_id` / `expected_revision` 和可选的 `expected_sha256`。线稿 ID 要与保存时相同，内存文档 ID 则允许改变。对照 `batch` 和另一次独立调用 102：第一条符合、第二条真半弧偏宽约 0.289 mm，整批超差，逐条证据与单独重算一致。

## 文件边界

- 方案是 UTF-8 的版本 1 JSON，最大 32 KiB；仅保存毫米单位、共同原点和锥体、按序稳定 ID、原始四顶点 XY 和全部凸度的几何摘要、深度锚点和每条检查区间。不保存内存文档 ID、加工字段、路径指令、文件引用或通过/超差结果。
- 读取必须用当前版本；每条几何摘要匹配后才重算。相同外框但任一原始弧凸度改变、替换或缺失对象，整批拒绝并报线稿序号。不按外框或近似外形找替代对象。只编辑不相关对象后，可用更新后的工程版本重查。
- 拒绝越界文件名、目录和链接；不覆盖旧方案。拒绝重复键、未知字段、非有限数字、不可无歧义读回的数字及无效单位。输入内容与锁定摘要不同，或文件在计算期间被替换/修改，都不返回结果。
- 只写显式新建的方案；不改图纸、选区或 CAM 工序，不验多线稿之间的干涉，不输出控制器文件，也不验收实切或 JDPaint 兼容性。

## 自动与人工复测

在已安装开发依赖的仓库根目录执行：

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_mixed_v_width_review_plan.MixedVWidthReviewPlanTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_mixed_v_width_review_plan_through_desktop_stdio
```

第二项用于真实桌面与 MCP stdio 联测。人工复测可重开同一项目，再仅替换第二条弧的凸度，保留外框和 ID；前者能复核，后者报第 2 条来源不匹配。原 DXF、项目、选区和 CAM 应保持不变。
