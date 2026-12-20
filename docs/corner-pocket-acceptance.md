# L 形角缺口交换与审核验收（065）

自造 R12 图纸，验证现有离线功能的组合，不扩充口袋形状或文件兼容范围。DXF 是原图，审核 JSON 是离线记录，两者都不是机床程序。

## 样件与预期

- 图层 `CUTOUT` 一条顺时针闭合六点多段线：`(100,10) → (125,10) → (125,−10) → (160,−10) → (160,−30) → (100,−30)`。图幅 60×40 mm，顶点 Z=0。
- 图层 `NOTE` 一条开放线 `(104,−24) → (108,−21)`，不参与加工。R12 不声明单位；预检和导入显式传 `source_unit: "mm"`。
- `corner_pocket`，Ø4，最大步距 3 mm，总深 2.5 mm，每层最多 1 mm，虚拟安全 Z=6 mm。工件原点 (110,−25)，矩形界限 [−10,−5,50,35]。三层 −1、−2、−2.5 mm。
- 工件坐标的每行左刀心约为 X=−8 mm。Y≤13 时右刀心约为 X=48；Y≥15 时约为 X=13；两者之间按半径 2 mm 圆角过渡。逐段独立量测到六条原边至少 2 mm；跨行只在 Z=6 空移。

## 验收顺序

1. 预检并导入 DXF。用 `list_entities(layer="CUTOUT")` 找图元，不依赖画布选区；从 `cam_preview` 取得哈希。
2. 以同一哈希对 `cam_audit` 分页，并用 `cam_export_audit_json` 保存离线记录。核对页与文件动作一致、每层 XY 顺序相同，再用可信文件 SHA-256 调用 `cam_verify_audit_json`；错 SHA 标为不匹配。导出报告不写工程。
3. 确认报告后用 `cam_commit` 保存工序，另存工程并重开。既有工序 ID、几何和预览动作不变，创建哈希仍保存在工序记录里。实时审核绑定当前工程，重开后需要新的预览哈希；旧请求 ID 的原样重试只返回同一工序。
4. 用 `export_dxf` 导出到新文件，独立回读仅有原闭合多段线和开放标记，顺序、图层、坐标未改。再用开放边界、仅 4 mm 的窄臂及错误预览哈希验证拒绝，无部分审核文件或工序，源图和已有文件不被覆盖。

安装项目后在 Windows 项目根目录运行：

```powershell
$py = ".\.venv\Scripts\python.exe"
$env:PYTHONPATH = "tests"
$env:QT_QPA_PLATFORM = "offscreen"
& $py -m unittest -v test_corner_pocket_roundtrip.CornerPocketRoundtripTests
& $py -m unittest -v test_bridge.BridgeTests.test_corner_pocket_roundtrip_through_desktop_stdio
```

第一项使用实际 MCP 工具参数入口但不启动套接字，第二项让单独的桌面程序和 MCP stdio 进程运行相同验收。两项都不代替原版 JDPaint 对照或真实实物验收。
