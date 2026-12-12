# 单矩形凹口整流程验收（062）

这是自造图纸的离线验收。Windows 回归使用单独运行的离屏桌面进程和 MCP stdio；它不等于真实屏幕测试、JDPaint 原版对照或机床验证。DXF 导出的是原图，不是加工文件。

## 样件和独立预期

- 规格 60×40 mm，原图框 [100, −30, 160, 10]。`POCKET` 图层的八个顶点按顺序是 (100,−30)、(160,−30)、(160,10)、(140,10)、(140,−18)、(120,−18)、(120,10)、(100,10)，闭合。凹口宽 20 mm，底部连接处厚 12 mm。
- `NOTE` 图层只放一条标记线 (103,−25)→(106,−21)，不能参加加工选区。
- 用 R12 交换图纸，预检及导入均传 `source_unit: "mm"`。该格式不声明单位，缺少来源单位要拒绝，不能猜。
- 沿用 [060 的预览参数](ai-cam-preview.md#单矩形凹口的正交口袋060)，仅将工件原点改为 (110,−25)。Ø4、步距 3、深度 2.5、每层最多 1、安全平面 Z=6，工件毛坯 [−10,−5,50,35]。
- 预期三层为 −1、−2、−2.5 mm。底部整行的左右刀心约为 −8、48 mm。工件 Y≥7 的行应断为两段：左侧至多走到 X=8，右侧从 X≥32 开始，跨口空移只能发生在 Z=6。用独立的轴对齐线段最短距离公式检查每一条切削段到原边界至少 2 mm。

## 跑一遍

安装项目后，从项目根目录执行：

```powershell
$py = ".\.venv\Scripts\python.exe"
$env:PYTHONPATH = "tests"
$env:QT_QPA_PLATFORM = "offscreen"
& $py -m unittest -v test_notched_pocket_roundtrip.NotchedPocketRoundtripTests
& $py -m unittest -v test_bridge.BridgeTests.test_notched_pocket_roundtrip_through_desktop_stdio
```

第一项通过 MCP 工具输入运行同一套命令，不开桌面套接字；第二项在单独的桌面与 MCP 进程中运行。用例各自在临时工作区生成三份图，不下载样件。

人工核对时可按上述坐标自画一份 R12，在 MCP 做 `preflight_dxf`、`import_dxf`，用 `list_entities(layer="POCKET")` 取得闭环 ID，不依赖鼠标选区。用 `cam_inspect` 与 `cam_preview` 得到预览，使用同一版本、参数和预览哈希调用 `cam_commit`，再另存工程并重开。保存工序不应改变原几何；用 `export_dxf` 后独立回读只剩原来的闭合八顶点和标记线两项，层名、零高度和毫米坐标不变，不包含刀路。当原图混选标记线、传错哈希、切为开放轮廓或把桥厚改为 4 mm 时，相关预览或保存必须拒绝；源图和前一次已保存工程字节不变。
