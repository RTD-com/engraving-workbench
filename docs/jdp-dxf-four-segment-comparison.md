# 106 四段开放线稿：JDP 与 R12 DXF 只读对照

`compare_jdp_dxf_extended_open_chain` 分别读取 JDP 5.21 的受限 `0x5021` 复合记录和毫米 R12 DXF，比较所选图层中各自唯一的四段轮廓：直线—真圆弧—直线—直线，或整链倒序。以 JDP 原始记录顺序为基准，据圆弧所在段判断 DXF 是否需整链反向。不会分段挑方向、接合或补线。三段工具 088 的范围不变。

给出工作区相对的 `jdp_path`、`dxf_path`，两边各自的确切图层名，独立可信的 `expected_jdp_sha256`、`expected_dxf_sha256`，并明确 `dxf_source_unit="mm"`。每个文件最多 4 MiB，校验的是实际参与解析的同一份字节，计算完再检查文件未变动。链接、越界、隐藏或非平面对象、未知记录、额外所选对象、尾凸度和实际近闭合拒绝。不把毫米声明覆盖到冲突文件。

回复分开给出 `sha256_matches`、`geometry_matches`、`source_identity="not_verified"`。逐段核对原端点、圆心、半径、同向扫角、长度和原接缝。固定几何差限 0.00001 mm、扫角差限 0.00002°；它们并非实物公差。接缝超过 0.001 mm 则已超出该形状的读入范围；能读入的较小接缝不被抹去，也必须小到满足对照差限，才可能报告匹配。

## 最小复现

1. 用 `tests/test_jdp_dxf_extended_chain.py` 的 `fixture` 生成两份独立合成来源，五点为 `(-5,0), (5,0), (10,-5), (10,-13), (18,-20)` mm。弧中心是 `(10,0)`、半径 5 mm；JDP 原生角按 180°→270° 写为 Float32 弧度，R12 单独用凸度 `tan(π/8)`。
2. 对照 `WOOD_JDP`、`WOOD_R12`，应四段匹配，保留 JDP 微小的接缝数值。再换 `BACK_R12`，应仍匹配并标记整链反向，下标从 4 映射到 1。
3. `TAIL` 仅将尾点 X 移动 0.25 mm，应报 JDP 第 4、DXF 第 4 段不吻合；将该变体整链倒序，DXF 定位第 1 段。 `OPPOSITE` 的弧拥有同样端点，却是 −270°，第 2 段应超差。 `GAP_JDP` 的第一处接缝约 0.00025 mm，应记录并不通过，不吸附。
4. 人工核查两份来源与当前工程、选择和 CAM 项目未改。此功能仅证实合成图纸的离线几何；不支持据此认定原版全量兼容、识别机器程序或进行实切验收。

```powershell
$env:PYTHONPATH = 'src;tests'
python -B -X utf8 -m unittest -v test_jdp_dxf_extended_chain.JdpDxfExtendedChainTests
python -B -X utf8 -m unittest -v test_bridge.BridgeTests.test_jdp_dxf_extended_chain_through_desktop_stdio
```

第二项使用真实 Windows 桌面与 MCP stdio。原文件和工程保持只读，不生成设备文件。
