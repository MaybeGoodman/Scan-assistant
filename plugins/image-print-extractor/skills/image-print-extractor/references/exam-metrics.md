# 可选逐图统计

常规提取无需增加步骤。按需在原有 `pipeline.py run` 命令后加 `--trace-figures`。如需测漏图和首次通过率，在运行前另行逐页核对原件，改加 `--inventory inventory.json`，自动启用记录。禁止从运行输出反推分母。后续 review、retry 和 repair 继承设置。

## 清单示例

用原始附件的 SHA-256 十六进制值替换示例值。同一附件内编号唯一，题号和小问可写成 12_b，编号不含学生信息。源文件不匹配时先纠正清单。

```json
{
  "scope": "sample",
  "source_sha256": "REPLACE_WITH_SOURCE_HASH",
  "items": [
    {"figure_id":"f1","page":1,"question":"12_b","parent_block_id":"q12","kind":"force","expected":"redraw","subfigures":["a","b"]},
    {"figure_id":"t1","page":1,"question":"13","kind":"table","expected":"table"}
  ]
}
```

完整独立清点用 full，局部样本用 sample。expected 可选 redraw、photo、table、handwriting、blank、ignore、review。仅应重绘项用 redraw。每组一行，单图省略 subfigures。建议提供 parent_block_id，脚本通过摘要核对归属。使用英文标识符和数字，kind 用小写英文及下划线。任务编号与图号仅用脱敏代号。

## 报告

从脚本目录运行，路径按实际任务替换。宿主没有回执或没有独立实测总耗时就省略对应参数。

```sh
python exam_report.py /work/exam-work --host-log /work/receipts.jsonl --wall-seconds 52.6
```

仅导入当前任务独立整理的 JSONL，每行一个对象。不得传整段会话。示例均为虚构数据。

```jsonl
{"run_id":"exam","request_id":"r1","stage":"read","seconds":4,"usage":{"input_tokens":120,"cached_input_tokens":20,"output_tokens":12}}
{"run_id":"exam","request_id":"r2","stage":"host_image","attempt":1,"figures":["f1:a","f1:b"],"status":"timeout"}
{"run_id":"exam","request_id":"r2","stage":"host_image","attempt":1,"status":"ok","seconds":18}
{"run_id":"exam","request_id":"w1","stage":"human_wait","seconds":10}
```

- 请求按时间顺序提供，同一 request_id 的累计回执更新已有字段。另一次实发请求须另用编号。stage 可为 read、model、host_image、review。human_wait、image_wait 是独立等待区间，各用唯一编号，不算调用。关联图用 figures，留空表示未分配。确有金额才填 cost 和 currency（USD、CNY、JPY、EUR）。
- 使用过[请求登记](figure-resume.md)时，可用 `host_requests.py receipts` 直接生成生图回执行。
- 超时或结果未知先查原请求。失败回执可用 reason 标注 source_unclear、host_unavailable、request_unknown、attachment_missing、data_conflict、collision、blank_ink、review_rejected、export_error。报告给出建议，不能替代原图复核。
- figure-events.json 保存在任务工作目录。用图号关联计划、候选、合成和台账变化。报告仅展示请求编号摘要。局部修订看 parent_run_id 与 reused。本地阶段计时有嵌套，不可直接累加；宿主调用累计时间不等于墙钟时间；缺少用量时不从本地耗时推算 Token。`preview_hits` 为预检图件命中数，不代表已复核。统计异常时先查日志完整性，不要为补日志重新生图。旧任务仅展示已有 metrics.json，旧宿主日志沿用 usage_metrics.py。

## 首次通过率口径（修正）

- `local_first_pass`：本地首次候选通过（含 minor_issue），无本地返修、失败、复用、漏项或原图回退。独立于宿主调用。汇总的 `local_first_pass_rate` 以冻结清单中全部应重绘项为分母。
- `first_pass`：在本地首次通过基础上核验宿主生图请求。结构化图不要求生图回执；有生图计划、实际生图或混合绘制（含旧记录）的单图/子图须有明确关联、唯一请求编号、attempt=1 及成功终态的回执。同一请求超时后补报成功仍只算一次。已知重复请求、第二次尝试、明确失败或本地未首次通过为 false；缺失关联、次数、终态或存在未分配生图调用且无确证失败时为 UNAVAILABLE。图组按各必需子图及本地合成判断，父级回执不能替代子图关联；父子共享同一请求不重复判定。
- 汇总 `first_pass` 是已核实通过数量，`first_pass_unknown` 是证据不足数量；`first_pass_rate` 仅在没有未知项且分母非空时给出，否则为 UNAVAILABLE。`first_pass_lower_bound` 是已核实通过数量除全部应重绘项，仅为保守下限，不是实际通过率，不能用于宣称达成 90% 目标。已知失败仍保留在分母。
- 旧事件及 JSONL 格式、CLI 参数不变。逐图 `first_pass` 从布尔值扩展为布尔值或 UNAVAILABLE，使用该字段的程序必须显式比较 true，不得按非空字符串转换为真。统计仅能核对提供的完整日志，不能证明未记录的宿主调用不存在；日志不完整时不可用于端到端验收。
