# S05/S29 · 审阅和确认一批新图元

这个入口可以从空白工程绘制一组直线、轮廓边和圆孔。它也可给既有图纸增加图元，无需选中旧物件；不自动分配外框、孔或加工角色。使用 Commands 或登记 MCP，只在内存改二维图纸。没有新增桌面、中文解析、文件导出、刀路或设备接口。

## 1. 审阅试算

调用 `preview_drawing_batch(items, document_id, expected_revision)`。一次给 1–12 项，按绘制顺序明确填写已有图层与图纸毫米参数：

```json
[
  {"kind":"line","layer":"0","start_mm":[0,0],"end_mm":[40,0]},
  {"kind":"circle","layer":"0","center_mm":[12.5,8],"radius_mm":2}
]
```

每项仅接受对应的完整字段。图层名按工作台既有规则查找，禁止缺省、新建、锁定、关闭或冻结的图层。不能用太短或重合的直线，也不能用半径缩失、实际边界失精或越过 ±10¹² mm 的圆。重复外形不会被自动合并，开放边不会自动闭合。任一后项失败不返回有效前缀。试算展示稳定的待建 ID、实际类型、图层、毫米几何以及外框；它们只有确认成功才成为实际对象。试算不占撤销点或改变选区。

## 2. 单独确认

审阅后才调用 `confirm_drawing_batch(preview_id, plan_hash, document_id, expected_revision, expected_selection_epoch, confirmed=true)`。ID、摘要和版本来自同次试算。确认字段是调用者传入的明确授权，不是身份认证。传 `false` 取消匹配的票据，不改图。票据五分钟过期，替换预览、改图、撤销重做、换工程或换过选区都不能重用。只有全部复核通过才写一笔；可整批撤销、重做，已有对象、图层和原生选区保持原样。没有自动保存、刀路重算或加工授权。

## 3. 复核实际结果

只有 `applied:true` 且 `readback_status:"current"` 才返回按原顺序读取的真实原生 ID、几何与当前定稿摘要。也可用 `read_drawing_batch_result(result_id, result_hash, document_id, expected_revision, expected_selection_epoch)` 在提交后的同一版本再次核查。该调用不重放绘制。若已应用但随后有窗口或其它调用改变图纸，明确返回 `applied:true, readback_status:"unavailable"`，不给另一版本的对象充当本次结果；不要把它当作未提交而重试。

回归与本地验证分开记录，见[测试台账](jdpaint-test-ledger.md)。
