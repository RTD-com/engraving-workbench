# 078：二维木件尺寸与手填实测值复核

`check_part_measurements` 读取当前图纸里的标称尺寸，把**人工提供**的毫米值逐项与公差比较。它不使用刀心、刀具扫掠框、加工原点或当前画布选区，也不读取仪器或自动生成实测值。适用的是图纸对照，不是机床验证，也不能把通过结果当成对实物或加工安全的认证。

## 复现样件

使用 028 的自建四孔板（`tests/test_ai_2d_roundtrip.py` 中的 `write_plate`）。也可用内部命令绘制一条闭合直边矩形，顶点依次 (0,0)、(100,0)、(100,60)、(0,60)，再在 (15,15)、(85,15)、(15,45)、(85,45) 各建一个半径 5 mm 的圆。DXF 导入时显式选择毫米。用 `get_document` 取得当前 `document_id` 与 `revision`；用 `list_entities`、`get_entity` 找到外框和底边两孔的 ID，不靠名称或图层位置猜测。以下占位符均须替换为实际对应值（`expected_revision` 必须是整数）。

```json
{
  "document_id": "<当前工程 ID>",
  "expected_revision": 0,
  "units": "mm",
  "checks": [
    {"check_id": "width", "kind": "rectangle_width", "entity_ids": ["<外框 ID>"], "tolerance_mm": 0.1, "observed_mm": 100.1},
    {"check_id": "height", "kind": "rectangle_height", "entity_ids": ["<外框 ID>"], "tolerance_mm": 0.1, "observed_mm": 59.9},
    {"check_id": "hole", "kind": "circle_diameter", "entity_ids": ["<左下孔 ID>"], "tolerance_mm": 0.1},
    {"check_id": "spacing", "kind": "circle_center_distance", "entity_ids": ["<左下孔 ID>", "<右下孔 ID>"], "tolerance_mm": 0.1, "observed_mm": 69.8}
  ]
}
```

| 项目 | 图纸标称 mm | 示例填入 mm | 实测减标称 mm | 结果 |
|---|---:|---:|---:|---|
| 宽 | 100 | 100.1 | +0.1 | `pass` |
| 高 | 60 | 59.9 | −0.1 | `pass` |
| 孔径 | 10 | 未输入 | 无 | `unmeasured` |
| 孔距 | 70 | 69.8 | −0.2 | `out_of_tolerance` |

顺序与请求一致，`all_passed=false`。再填孔径 10、孔距 70，汇总应变为通过。把右下孔向右移 2 mm，旧版本参数返回 `STALE_DOCUMENT`，在新版本中孔距标称变为 72 mm。把宽的实测值改为 100.10000000000001 mm，即使显示界面看起来仍是 100.1，也必须判超差。不要把以上自造数字记录成实物测量。

## 输入与判定

- 一次 0 至 100 项。每项 `check_id` 唯一、区分大小写，采用 1 至 64 个 ASCII 字符：开头须为字母或数字，其余可用字母、数字、`_`、`.`、`:`、`-`。对象 ID 按当前图纸原样传入，每个最长 128 字符。矩形必须轴对齐、闭合、四条直边且不交叉；圆径只接受一个圆、圆心距只接受两个不同 ID 的圆，禁止圆弧、拟合和零孔距。
- 输入为 JSON 数字而不是字符串或布尔值，不转换单位。标称和实测正长度限 `1e-9` 至 `1e9` mm；公差限 `1e-9` 至 `1000` mm、并须小于该项标称。数值精度限制不是工艺或量具承诺。单位、项目 ID、版本或任一项参照无效则整次拒绝。
- 使用图纸坐标的最短往返十进制计算宽、高、圆径和两圆心欧氏距离；标称以报表中的同一 JSON 数值为准。输入按工作台的双精度数值读取，再用其最短往返十进制表示与标称算差，`abs(实测−标称) ≤ 公差` 含边界，不按显示位数取整，不加放宽量。机器读取状态用 `status`；人工核对极限差值用 `deviation_exact_mm`，它保留十进制差的完整位数，`deviation_mm` 作为便于图表的数值表示。
- 缺省或显式 `null` 都是未量测，差值也为 `null`；空列表或任一项未量测、超差都不是全部通过。命令不保存结果、不改图、不动文件、选区、CAM 工序及撤销历史。
- 手工复核时先选定同一个板边方向和孔位；只有能可靠确定所指孔的中心时才填写圆心距，别用孔边距代替。拿不准基准、公差或量具精度时留空，等确认后再填。此步骤不包含设备操作、NC/ENG 输出或实际切削。

执行 `tests/test_part_measurements.py` 与 `tests/test_bridge.py` 的内核与 Windows 桌面进程 MCP 用例。二者落在同一个只读命令上；原版 JDPaint 和实物结果不是本条通过证明。

## 量测记录文件（079）

在同一个当前工程使用 `save_part_measurement_report`，把上面调用的四个字段原样传入，并添加 `"output_path": "board.part-measurements.json"`。这一次会写文件，但不会保存或改动工程。先确定文件名和所填读数，再调用；需改记录时另用新文件名。写入目录须已存在且位于当前项目内。同名不会覆盖；错误单位、旧工程版本、错误对象或空检查列表都不会留下新文件。单文件上限 256 KiB。扩展名须为小写，Git 默认忽略此扩展名，避免误提交车间记录。

版本 1 的 UTF-8 JSON 包含：

- `format`: `engraving-workbench-part-measurements`，`schema_version`: `1`，`measurement_source`: `manual_input_only`。手填数值只是提交声明，不代表量具、测量过程或合格证明。
- 当前工程 ID、版本、毫米单位和 `geometry_sha256`。几何指纹只用检查项实际引用的对象（按 ID 排序、去重）的 ID、类型、图形参数，不包含外观样式、整张图、输入文件路径或加工数据。移孔即使不改变孔距，也能改变指纹；移动未引用对象只改变版本。指纹不是签名。
- 与 078 同一份逐项数据：检查顺序、标称和实测、公差、精确带符号差、状态、计数。未量测仍为空，不自动填值。允许把未量测记录当作检查模板保存，`all_passed` 仍为假。

对同一工程会话、版本与同顺序的检查项，换个文件名再次保存应得到相同字节和文件 SHA-256。记录不含时间、输出路径或绝对路径。重新打开项目会分配新的工程 ID，不要求整份文件字节相同。响应中的 `sha256` 是最终文件字节的校验值；只有和单独保存、可信的校验值相符时才能检测文件改动，不能用它证明实物尺寸。Windows 可用 `Get-FileHash -Algorithm SHA256 -LiteralPath .\board.part-measurements.json` 对照；本批不提供独立读回或上机验证。

验收仍用上面的自建四孔板。验证高度填入稍大于 60.1 mm 的值仍记为超差，孔径留空仍为未量测；同名、越项目目录、坏 ID、旧版本、写入失败均不得改图或覆盖记录。测试入口见 `tests/test_part_measurement_report.py` 与 `tests/test_bridge.py`。
