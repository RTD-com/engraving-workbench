# 110 双真弧线稿：JDP 与 R12 DXF 原图对照

`compare_jdp_dxf_two_arc_open_chain` 分别读 JDP 5.21 已覆盖的 `0x5021` 原生复合记录与 R12 DXF，一次比较两个明确选定图层中的单条开放真弧—直线—真弧。每份文件须位于工作区内，提供独立可信的 `expected_jdp_sha256` / `expected_dxf_sha256`，并明确声明 `dxf_source_unit="mm"`。文件最大 4 MiB，拒绝链接、越界和冲突的单位；对实际解析的同一批字节核对摘要，结束前确认原文件没变。

JDP 保存 Float32 原始弧度、弧端点和接缝，不吸附或折线化。两边都要求两个支持圆盘能在 X 或 Y 轴上证明分离，中间直段背离两圆。比较时整条试验正向和反向，**只有一个方向全部通过**才说匹配。两向不通过、端点也不足以区分方向时，返回 `direction_ambiguous`，不猜第几段错。端点可以帮助解释不匹配，但不能代替逐段圆心、半径、长度、有符号扫角和顺序的核对。XY 及接缝差限 0.00001 mm、扫角差限 0.00002°；是合成几何比较阈值，不是木件或机床公差。原有 088、106 对照范围不变。

## 最小复现

1. 使用 `tests/test_jdp_dxf_two_arc_chain.py` 生成两份独立合成来源。同为 `(-5,0),(5,0),(15,0),(25,0)` mm，R5 圆心为 `(0,0)/(20,0)`，真半弧中点为 `(0,-5)/(20,-5)`。JDP 以 Float32 弧度保留两弧的正扫角；DXF 用两个 +1 凸度编写。总长 `10+10π` mm。
2. 对照 `JDP_ARCS/R12_ARCS` 应成功，并报告小量 Float32 接缝。把 R12 换成 `BACK` 后仍匹配，原始段号从 3 对回 1。人工可对照两处圆心、半径及中点，确认比较的不是弦。
3. 在 `UPPER_SECOND` 中只把第二弧翻到圆的另一侧，两个端点不变，结果应定位到 JDP 第 3 段；反向文件中则对应 DXF 第 1 段。 `GAP` 层保留约 0.00025 mm 的原接缝且拒绝匹配； `AMBIGUOUS` 层整图旋转后两向端点等距，不报告错误段号。
4. 平移、局部反向、支持圆盘接触、中间直段朝内、隐藏、非平面和摘要不一致都不能通过。核对工程、选区、CAM 和输入文件未发生变化。

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_jdp_dxf_two_arc_chain.JdpDxfTwoArcTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_jdp_dxf_two_arc_through_desktop_stdio
```

第二项使用真实 Windows 桌面和 MCP stdio。结果只说明合成来源的离线几何吻合，不能认证文件来源身份、原版的全量兼容或上机验收。
