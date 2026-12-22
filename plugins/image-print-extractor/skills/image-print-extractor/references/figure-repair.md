# 重试、返修与复用

复核被驳回、附件异常、交付后返修或跨轮复用时读取。返修后的图仍按[复核](figure-redraw.md)要求对照原图。

## 首次未通过：retry

`pipeline.py retry --state <state> --drawing <figure_id[:subfigure_id]>=<文件>`，每个待重试目标一个 `--drawing`。文件内容按需要选一种：

| 要改什么 | 补丁 |
|---|---|
| 重画一张图或子图 | `{"drawing": {...}}` |
| 只移动标注层文字 | `{"label_moves": {"force": [300,120]}}`，键为原叠加层 label 图元的 id，坐标用该层画布单位，旧备选位置会清除 |
| 替换整个标注层 | `{"overlay": {...}}`，提供完整 scene 和锚点 |
| 调整图组布局 | `{"layout": {...}}`，目标写图组编号；也可改为指定导致问题的子图 |

- label_moves 与 overlay 二选一，底图从原台账绑定，不重发生图，也不得同时换图。换层后重新定位、检查留白并复核。底图改变须用完整 `drawing`，并重新确认锚点。
- 完全相同的绘制错误输入会被拒绝，先改参数。只复核重新生成的子图和变化的父图。同一轮用完机会的图列在 `failed_figures`。
- auto 任务首轮用场景绘制的插画，重试或返修时可改用宿主位图，同组其他图保留 SVG。明确指定 svg 时仍拒绝位图。

## 提交被退回

- `invalid_review`：填报错误。按 `issues` 的图号、字段和 `allowed_statuses` 修正，候选图和绘图次数不变。
- `evidence_changed`：证据文件缺失或异动。恢复原登记字节后重新核验，或新开运行并用 `--reuse-from` 复用无关的通过项。受影响的图、依赖它的合成图及 Word 须重新核验。

## 附件异常

- 附件缺失、截断、未规范化或与 `generated_sha256` 不符时进入 needs_retry，不计绘图次数。先找回原文件或规范化，再提交一次 `{"drawing":{...}}`，第二次仍无效即回退。确认拿不到时写 `{"drawing":{"tool_unavailable":true}}`。
- 已通过的图以自身摘要为准，底图之后丢失不影响复核结论，但再次移动标注前须恢复底图。

## 交付后返修：repair

```text
pipeline.py repair --state <已完成state> --run-id <新run-id> --target <figure_id[:subfigure_id]> --drawing <target>=<文件> [--fact-correction <文件>] --output <新输出>
```

- 补丁格式与 retry 相同。未修改的图和子图直接复用，合成时自动核对其像素和矢量几何不变。被修改的部分在新任务版本中重新获得最多两次机会。管路修改只提交受影响子图，联动项按原依赖组处理。
- 外观返修锁定 understanding。原事实有错时传 `--fact-correction`，文件含 `reason`、`evidence` 和 `updates`（目标到新 understanding），`fact_version` 自动递增，按新事实重新理解和复核。

## 跨轮复用

`pipeline.py run --reuse-from <state 或 ledger>` 按实际字节复用通过的单图、子图、合成图和允许保留的原图。台账分列 `reused_figures` 和 `redrawn_figures`。源图、事实、绘图数据、策略、打印宽度或绘图脚本变化时不复用。
