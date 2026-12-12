# 圆角样件双源证据预检（086）

使用 085 的 100×60 mm、四角 R5 样件。此工具只回答三件分开的事：读取的 JDP 和 R12 文本 DXF 是否分别匹配清单中的 SHA-256；两份图纸在同一坐标系下的轮廓是否在公差内；提供者声明了什么来源。**匹配清单不证明清单可信；两份图相符不证明原版来源、刀路或机器验收。** 输入清单不能提供签名或验收结论，输出的 `source_identity` 固定是 `not_verified`，`machine_acceptance` 固定是 `not_assessed`。

## 清单与调用

在待检工作区中放置两份文件及 `rounded-reference.json`。显式用毫米，公差为 0.000000001–0.1 mm。下例两个 SHA 是占位，需换成从可信来源独立取得的 64 位小写十六进制摘要。路径相对于工作区根而不是清单位置，使用 `/`，不得越出工作区。清单最大 8 KiB，每份图最大 4 MiB。只接受有一条目标闭环的确切图层；按 084 严格解析四直四弧。相同宽高但整体移位不能通过。它不拟合、不修正图纸，也不写当前工程。

```json
{
  "format": "engraving-workbench-rounded-reference",
  "schema_version": 1,
  "units": "mm",
  "tolerance_mm": 0.00001,
  "source": {"type": "synthetic"},
  "jdp": {"path": "rounded.jdp", "sha256": "<JDP SHA-256>", "layer": "OUTLINE"},
  "r12_dxf": {"path": "rounded.dxf", "sha256": "<DXF SHA-256>", "layer": "OUTLINE"}
}
```

软件打开相同工作区后，从 MCP 调 `inspect_rounded_reference_evidence({"path":"rounded-reference.json"})`。来源如由提供者声明为原版，`source` 写 `{"type":"declared_jdpaint","build":"5.21.3.1029"}`（示例号，不替代实际记录）；该文字不会提升验证状态。每份文件的摘要和几何都使用同一次读入的字节；发现文件或路径变化、坏版本、单位/图层不符、未知或重复键则不返回通过结果。哈希均对上但几何超差时，返回 `geometry_comparison.within_tolerance=false` 并标出偏差；切勿仅检查 MCP 外层的 `ok`。

### Windows 文件变化判断（086.1）

路径与文件句柄之间使用相同语义的时间字段匹配；各自前后仍核对元数据。Windows 下两种接口给出的 ctime 不同不再误报文件改动，文件句柄或路径真的发生变化仍拒绝。SHA-256 和几何分析仍绑定同一次读取的字节。

## 复测与后续验收

1. 按[顺序清单](jdpaint-test-ledger.md)准备环境。在仓库根设置 `$env:PYTHONPATH = "src;tests"`，运行 `& $py -m unittest -v test_jdp_rounded_evidence.JdpRoundedEvidenceTests`；Windows 再运行 `& $py -m unittest -v test_bridge.BridgeTests.test_jdp_rounded_reference_evidence_through_desktop_stdio`。测试会自建图纸、清单和工作区。
2. 检查合成的 100×60 R5 双文件：两枚摘要相符，四直四弧、几何在公差内、来源未验证。DXF 加一个换行，应先报摘要不符；为新字节更新测试摘要后仍是同一几何。换成正确摘要的 0.25 mm 移位样件，两枚摘要都对但几何超差。R6、错误图层、无单位、越目录与特别声明放行均不能通过。
3. 以后有授权原版对照时，另存原版实际构建号、导出设置、坐标原点及单位、各层名称和独立保留的原始 JDP 与文本 R12 文件；把可信摘要与来源记录分开保存，不用工作台导出的副本反证自己。只有证据明确，才将原版比较记录为已做。
4. 机器验收另开记录：目标控制器实际型号及版本、桌面软件离线回读证据（不以模拟结果替代），最后由操作员确认试件和实物量测。086 未读真实生产资料，不输出上机程序、不连接机器。
