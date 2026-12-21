# S01：开发样件适配

本项分离设计输入、只读对照和开发输出，为后续读图和独立算路径提供入口。正式工作台、MCP 和安装程序不读取 `ENGRAVING_FIXTURES`；不改正式文件格式，也不生成 ENG。

## 本地使用

把获授权的资料库检出在源码目录之外。资料库、源码和输出目录必须彼此独立，不能互相包含。样件如果使用 Git LFS，由本地准备完整文件。使用已安装工作台依赖的 Python，在本地 PowerShell 执行：

```powershell
$env:ENGRAVING_FIXTURES = 'D:\private-fixtures'
python -m engraving.dev_fixtures inspect --output-dir 'D:\local-runs\s01'
python -m engraving.dev_fixtures synthesize --output-dir 'D:\local-runs\s01'
```

`inspect` 只读 UTF-8 `SHA256SUMS` 清单并输出角色数量，不输出私有路径、摘要或内容，也不创建输出。读取的是清单声明的摘要；本命令不跑验收或声称核对了文件字节。没有私库时可不设环境变量，仍能生成自建样件。合成目录的父目录须存在，目标目录须不存在；不会覆盖旧结果。

`FixtureWorkspace.open_design()` 只以二进制只读模式打开已登记的 JDP/DXF 设计容器；JDP 内嵌加工记录仍要由后续解码器排除。ENG、对照图和混有参考刀路的 NPZ/JSON 只经 `open_reference()` 交给独立对照，不能输入生成器。未登记的文件、跨角色请求、绝对或越出目录路径、重复条目、链接均拒绝。其他清单条目仅作为支持材料登记，不会执行。

## 三个自建样件

- `grouped-curves.json`：两组小型独立曲线，包含三次 Bézier、线段和有方向的弧。
- `asymmetric-heightfield.json`：以 `[y][x]` 排列的不对称高度场，有非零原点和不同的 X、Y 采样间距。
- `two-panel-lines.dxf`：带正负原图坐标的双幅 R12 线图，在不同图层保留开放刻线、真实弧和闭合轮廓。读取时明确选择毫米，不自动居中或闭合。

样件由代码独立构造，不读取参考刀路或对照坐标。

## 交给本地验收

执行 `python -m unittest discover -s tests -p test_dev_fixtures.py -v`，核对已登记角色只读、混合参考文件不进入设计入口、不能越界读写、无私库也能生成、既有输出不覆盖。再使用本地授权资料执行 `inspect`，核对类别和私库外输出。云端只编写测试代码；实样身份、原版软件、仿真和设备检查留给本地。

## 完整替代图

运行 `python -m engraving.dev_fixtures acceptance --output-dir D:\local-runs\s01-full`，沿用全新输出目录限制。
甲 relief.json 以毫米记录分组曲线和 33×33 高度场。按 [行][列] 读取，双峰 [8][7] 为 4、[23][24] 为 2，首行全零。
乙 base.dxf 以毫米读入，单层 DRAW，两个闭合外框、两圆、带负凸度的开放笔画、端点重合但未标闭合的折线、自交折线和重复直线，断口 0.002 mm。plus 和 minus 先绕原点逆时针旋转 17° 再平移 (-60, -40) mm，换层 SHIFT，分别三孔和一孔。测试从磁盘重读并核对几何。R12 输入须显式选毫米。
配置私库后，可选本地测试逐个校验设计与参考文件的 SHA-256。未配置时只跳过该项。
