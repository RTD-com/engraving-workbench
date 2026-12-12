# 曲边工件：从 DXF 到离线刀路的验收

这是自制二维样件，不使用原版精雕工程或设备数据。上边是一条四跨度开放三次样条，另三边是直线；外框包围尺寸 80×40 mm。圆孔位于图纸坐标 (30,15)，直径 10 mm。样件把既有功能串起来，不新增加工算法。

## 复跑

在独立工作区安装本仓库和锁定依赖后，于仓库根目录运行：

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'tests')
$env:QT_QPA_PLATFORM = 'offscreen'
$py = '.\.venv\Scripts\python.exe'
& $py -m unittest -v test_curved_part_roundtrip.CurvedPartRoundTripTests
& $py -m unittest -v test_bridge.BridgeTests.test_curved_panel_through_desktop_stdio
```

第一项通过 typed MCP 工具直接调用本地命令，覆盖成功和拒绝；第二项启动独立的桌面与 MCP stdio 进程，重跑同一成功流程。两项都不要求真人鼠标或真实设备。测试自行生成样件。若想逐条操作，在一个独立空目录的**绝对路径**下生成样件再让 MCP 使用该目录：

```powershell
& $py -c "from pathlib import Path; from test_curved_part_roundtrip import write_curved_panel; write_curved_panel(Path(r'C:\work\acceptance\curved-panel.dxf'))"
```

将示例路径替换为实际存在且不含同名文件的验收目录。

## 人工核对

1. 用 `preflight_dxf` 检查 `curved-panel.dxf`。不传容差时应拒绝样条；传 `spline_tolerance_mm: 0.035` 时应有 5 个实体可导入，其中 1 个曲线近似为折线。按同样参数导入后，用 `list_entities` 分别按 `OUTLINE`、`HOLES` 取 ID，不需要鼠标选区。
2. 对 OUTLINE 的四个实体运行 `join_contours`，指定 `tolerance_mm: 0`，先预览再确认。外框为一条闭合曲边折线，量测 80×40 mm；圆孔仍是圆，不改变直径。将其中一条直边缩短 0.25 mm 的反例不应被自动封口；申请闭合刀路应返回 `OPEN_CONTOUR`。
3. 用 `cam_preview` 对外框和孔预览 `closed_profile`，选 `compensation: "auto"`，刀径 4 mm、深度 2.5 mm、单层最大深度 1 mm、安全平面 5 mm、工件原点 [10,5]、工件坐标的毛坯检查范围 [−15,−10,75,40]。每层先孔再外框，深度依次为 −1、−2、−2.5 mm。工件坐标的孔刀心为 (20,10)、直径 6 mm；外侧刀心左、下、右分别为 −12、−7、72 mm。用 `cam_audit` 按层、路径及 `next_offset` 翻页，核对各段首尾连接和深度。
4. 确认离线工序，另存工作台工程并重开，核对预览一致。导出新的 R12 DXF，按毫米另行打开，应只得到原图坐标的外框和 Ø10 圆孔，不是工件坐标下的刀心轨迹。输入文件不能被覆盖。

上述数值只验收软件对这件合成样件的二维图形、补偿与显示数据，不代表原版文件覆盖、控制器兼容性或实际切削精度。
