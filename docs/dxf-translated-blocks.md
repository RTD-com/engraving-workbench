# 内部二维 DXF 图块：平移、可选直角与等比缩放

在 MCP `preflight_dxf` 上显式给 `{"path":"part.dxf","flatten_translated_blocks":true}`，预检通过再用相同参数调用 `import_dxf`，同时附当前工程 ID 和版本。默认仍拒绝 `INSERT`；桌面直接导入的默认不变。

- 输入仅限模型空间中的具名、内部、单层静态块，+Z、零 Z、默认三轴缩放均为 1、默认角度为 0，且无阵列、属性、裁剪或外部参照。块内先支持 `LINE`、`CIRCLE`、`ARC` 和无宽度的二维 `LWPOLYLINE`。发现嵌套、缺失块定义、特殊标记或任一不支持对象，拒绝整图，不跳过对象。
- 按原定义顺序展开为独立图形。位置 =（块内图形坐标 + 插入点 − 块基点）× 来源单位到毫米的倍率；先平移再转换及舍入。如果块有明确单位，须与 DXF 来源单位一致。预检的 `modelspace_count` 和 `accepted_count` 仍按源模型空间对象计；`output_entity_count` 是已核验对象的展开输出总数，若整图被拒绝并不表示会部分写入。另有 `translated_blocks` 记录展开引用数、生成实体数和前 20 个例子的块名、源对象序号、图层与毫米插入点。
- 图层 0 继承插入图层；明确的非零图层保留。明确 ACI 与 BYLAYER 保留；子项的 BYBLOCK 解析为插入引用当时的有效 ACI（不保留随块变化的绑定）。顶层 BYBLOCK、真彩色或受隐藏、冻结、锁定影响的图块均拒绝，不能借展开显示原本隐藏的图形。预检和失败不会写源图或替换现有工程。
- 每个块最多 256 个实体，整图最多 4096 个展开实体；单条轻量多段线最多 4096 点，所有展开几何最多 65536 个计数点（线两点，圆/弧一点）。开启选项时源模型空间最多 100000 个对象。图块只用于二维绘图互通，没有设备输出。

## 可选直角旋转（048）

预检和导入给同一组选项：`{"path":"part.dxf","flatten_translated_blocks":true,"allow_quarter_turn_blocks":true}`（导入另附当前工程 ID 和版本）。只有两个选项都明确启用才接受正角度 **90°、180°、270°**，0° 仍可用。不会归一化其他旋转值，例如 −90°、360° 和 89.999999° 都拒绝。只设旋转开关会报告参数错误。

位置 = 插入点 + R × (块内位置 − 块基点)，在来源单位中精确交换坐标轴、改变符号，然后换算为毫米。圆及真圆弧不折线化；弧端点一同旋转并保留逆时针扫掠，若舍入会使非零弧塌缩或变为整圆则拒绝。多段线凸度符号和闭合不变。只有开启第二个选项时，原 `translated_blocks.examples` 才多出 `rotation_deg`，其余图层、色号、对象上限与失败原子性同上。

## 可选正等比缩放（051，仅 MCP）

回归方法见[等比缩放测试](../tests/test_dxf_uniform_scale_blocks.py)。

用 `{"path":"part.dxf","flatten_translated_blocks":true,"allow_uniform_scale_blocks":true}` 预检，通过后以相同选项和工程 ID/版本导入。这个选项允许使用 **DXF 已写入的倍率**，不由 AI 或界面猜测倍率。XY 值必须严格相等、为有限的正数，Z 值须为 1 或与 XY 一致；所有图形仍须位于 Z=0。要同时接受直角旋转，还应显式开启 `allow_quarter_turn_blocks`。默认拒绝任何缩放，桌面 050 的入口不变。

先在来源单位按「插入点 + 直角旋转 × 倍率 × (点 − 块基点)」计算，再换算毫米；半径按同倍率变换，圆弧扫掠方向、多段线凸度、闭合和层色不变。只有启用时，`translated_blocks.examples` 才增加 `scale_factor`。镜像、零、负值、非等比、错误的块单位，或者缩放后因数值精度无法可靠表示的几何，均拒绝整图。原有展开上限不变，不写源文件，不生成上机输出。

## 桌面确认导入（050）

回归方法见[桌面图块测试](../tests/test_desktop_dxf_blocks.py)。

从「文件 → 预检 DXF」选择图纸。「展开内部二维图块」和「允许图块旋转」都默认关闭；关闭展开也会清空旋转。更改选项后点「重新预检」。源模型空间的对象数和展开后的图形数分别显示，例子列出插入点；启用直角旋转时也列出角度。

只有最近一次通过预检后，才能主动点「按本次预检设置导入」。它会复核文件内容与工程版本，沿用相同的来源单位、图层与图块设置。源文件变化需重新预检；当前工程若有未保存的编辑，先按提示保存或取消。预检与关闭窗口都不导入或写源文件；直接「导入 DXF」的默认行为不变。

格式与属性依据 Autodesk 的 [DXF INSERT](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-28FA4CFB-9D5E-4880-9F11-36C97578252F.htm)、[DXF BLOCK](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-66D32572-005A-4E23-8B8B-8726E8C14302.htm) 和 [块对象属性](https://help.autodesk.com/cloudhelp/2026/ENU/AutoCAD-Core/files/GUID-25E9F20C-D146-426C-8815-37DF48D2D33F.htm)。可复现步骤在[平移图块测试](../tests/test_dxf_translated_blocks.py)。

[图块四孔板离线案例](block-plate-acceptance.md)验证图块导入后孔位、补偿、报表，以及重复孔的拒绝。

[旋转图块四孔板示例](rotated-block-plate-acceptance.md)核对四种朝向的偏置孔位与离线刀补。
