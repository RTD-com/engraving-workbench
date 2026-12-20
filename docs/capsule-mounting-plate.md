# 114 长圆安装木牌

内部 MCP `create_capsule_mounting_plate` 在 [113 的轴向真半圆长圆](capsule-outline.md)两端各画一个圆孔，孔心就是端弧圆心，水平时从左到右、垂直时从下到上。没有屏幕鼠标动作，也没有新增按钮。原长圆命令仍可单独使用。

给出外框 `lower_left_mm`、总 `width_mm` / `height_mm`、两孔相同的 `hole_diameter_mm`，以及**独立指定**的 `minimum_wall_mm`，都以毫米计。外轮廓和孔可放入现有 `outline_layer` 与 `hole_layer`，两者默认均为 `"0"`；图层须可编辑。用当前 `document_id` 和 `expected_revision`。先 `preview: true` 可读到三个图元和 `wall_check`，不改变工程、选区或文件。确认后用 `preview: false`（或省略）一次写入三个图元，返回 `outline_id`、按长轴排序的 `hole_ids` 和可直接用于工作台预览的 `entity_ids`。撤销/重做是一笔（三个一起）；另存重开保留三个普通图元的 ID 和各自图层。

净壁厚是**二维图纸**上的两项距离：孔到外边、孔到孔。先取实际存储的端弧和孔心坐标，用保守下界检查。不把相邻误差加作允差，不自动缩孔；刚好达到要求可通过，相切、重叠、无效层、旧版本或不足的壁厚均整笔拒绝。半径和可验证净距都须大于 0.000001 mm，外形数值范围同 113。这不是材料强度、夹具或实切安全验收；只检查这三个新图元之间的关系。

## 最小复现（合成样件）

1. 在工作区准备 `BODY` 和 `MOUNTS` 两个可编辑图层，预览左下角 `[10,-5]`、60×20 mm、孔径 8 mm、最小壁厚 5 mm 的长圆木牌。返回外轮廓两端为 R10，孔心为 `(20,5)` 与 `(60,5)`；孔到外边 6 mm，孔间 32 mm。等于下界的 6 mm 要求可通过，改 6.1 mm 须因外边壁厚被拒。将宽度改到 32 mm 时孔间只余 4 mm，改到 24 mm 时两孔重叠，都拒绝。
2. 用相同参数提交，再撤销/重做。保存工程后重开，三个 ID 及各自图层不变。用毫米 R12 DXF 另存并回读，仍只有一个闭合真弧外轮廓和两个原尺寸真圆孔，不含补偿刀路。纵向 20×60 的孔 ID 按 Y 坐标排序。
3. 可在既有离线预览选择自动内/外补偿、Ø4 刀、虚拟安全面 5 mm、工件原点 `[10,-5]`、检查框 `[-5,-5,65,25]`；终深 2.5 mm、单层上限 1.0 mm。各层先两个孔（内补偿刀心圆 Ø4），再外轮廓（64×24 mm 刀心外框）。原图仍是 60×20 mm 和两个 Ø8 孔。
4. 锁定或关闭孔图层，或使用已过期的工程版本，确认不会留下半套零件。命令本身不写文件、不重排现有加工工序或生成控制设备的文件。

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_capsule_mounting_plate.CapsuleMountingPlateTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_capsule_mounting_plate_through_desktop_stdio
```
