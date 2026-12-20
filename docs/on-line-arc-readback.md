# 090 · 离线沿线审核的真圆弧复核

继续使用 `cam_verify_audit_json`，不需要打开原工程，也不新增文件格式或工具。对 v1 `on_line` 报告，每条圆弧的两个端点到记录圆心必须同为所写半径，并且从首端的径向量按**带正负号**的扫角旋转后，必须抵达所写末端。第二层之后同一条弧的 XY、半径、扫角及切段顺序也必须与第一层一致。若无效，会在 `INVALID_AUDIT_REPORT` 中标明所在层、路径和相关行；缺段报所在路径。

浮点容差取 10⁻⁹ mm 与相关绝对坐标/半径的最大浮点刻度乘 16 中较大者。需要超过 10⁻⁵ mm 才能核验时直接拒绝，未满整周却分辨不出两端位移的记录也拒绝。不使用报告自己声称的加工公差，不修改文件。

## 复测顺序

1. 使用 [089 合成文件](jdp-open-cam-roundtrip.md)的 R10、+20° 跨零圆弧，独立导入后保存审核文件。用真正反向的 JDP 做 −20° 版本，再造一个由两段 180° 组成的圆路径。用三份文件各自的可信 SHA 回读，均通过。
2. 只移动一条弧的圆心 0.25 mm、只反转扫角的正负号，或让半径翻倍而扫角减半以保留显示切削长度。即使以改动后文件的正确 SHA 发起核验，也拒绝。把第二层换成同端点的 −340° 并重算该层切削长度，也会因与第一层不一致而拒绝。
3. 过粗坐标、不可分辨的扫角、非有限值都不通过。真实结构有效、但与给定可信 SHA 不一致的 v1 文件继续明确返回 `sha256_matches: false`，行为不变。
4. 配置 `PYTHONPATH=src;tests`（Windows PowerShell：`$env:PYTHONPATH = "src;tests"`）。运行 `python -m unittest -v test_on_line_arc_readback.OnLineArcReadbackTests test_cam_audit_verify.CamAuditVerifyTests`。Windows 真进程联测运行 `python -m unittest -v test_bridge.BridgeTests.test_on_line_arc_readback_through_desktop_stdio`。

它能判定一份报告是否自洽，不能从报告本身知道原图应选哪侧弧。一条真实互补弧在**所有深度层**都一致时仍是合法几何，需要另有来源证据才能比对。不验证原始设计、实物、夹具、控制器或设备安全，不输出上机程序。闭环、口袋和钻孔读法与归档写法不变。
