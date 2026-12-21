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
- 超时或结果未知先查原请求。失败回执可用 reason 标注 source_unclear、host_unavailable、request_unknown、attachment_missing、data_conflict、collision、blank_ink、review_rejected、export_error。报告给出建议，不能替代原图复核。
- figure-events.json 保存在任务工作目录。用图号关联计划、候选、合成和台账变化。报告仅展示请求编号摘要。局部修订看 parent_run_id 与 reused。统计异常时先查日志完整性，不要为补日志重新生图。旧任务仅展示已有 metrics.json，旧宿主日志沿用 usage_metrics.py。
