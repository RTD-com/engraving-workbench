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
