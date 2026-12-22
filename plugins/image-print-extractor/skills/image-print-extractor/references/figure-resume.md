# 断点恢复与生图请求登记

会话中断后先运行 `pipeline.py resume <任务目录>`，只读，不改任何文件。按各行 `next_action` 继续，不重跑整卷。

| 概览显示 | 处理 |
|---|---|
| `active` | 另一进程仍在处理，等它结束 |
| `interrupted` | `pipeline.py continue --state <state>`。本地步骤从台账续做，半成品移到 `<run>-work/interrupted/`，不删除 |
| `awaiting_review`、`needs_retry` | 只处理列出的图。已通过的图和子图不重做 |
| `awaiting_visual_review` | 已导出的 Word 保留，只看 `pending_page_files`。未逐页通过不得报已验收 |
| `host_requests` 中 `request_unknown` | 请求可能已执行。先查宿主或等结果，不重发 |
| `host_requests` 中 `attachment_missing` | 请求已返回但文件不在，取回原文件再登记 |

## 宿主生图请求

有 `host_image_jobs` 且确实要调用宿主生图时使用。没有生图任务、只用结构化场景或沿用旧流程时跳过，流水线不依赖它。候选 JSON 所在目录为任务目录。

```text
python -X utf8 <skill-dir>/scripts/host_requests.py plan candidates.json --source <原件>
python -X utf8 <skill-dir>/scripts/host_requests.py send candidates.json --source <原件> --target f1[:子图]
python -X utf8 <skill-dir>/scripts/host_requests.py receive <任务目录> --operation <编号> [--request-id <宿主编号>] [--normalize]
python -X utf8 <skill-dir>/scripts/host_requests.py bind candidates.json --source <原件> --output candidates-bound.json
```

1. `plan` 只为 `to_send` 中的目标发请求。`reuse` 直接用已有图，`hold` 先查清。非默认策略或格式时，四条命令中的 plan、send、bind 传同一 `--redraw-strategy`、`--image-format`。
2. `send` 先落盘再返回 `action: send`。得到它后只调用一次宿主。一次调用返回多图时重复 `--target`，只算一次请求。返回 `blocked` 时不得调用。
3. 把返回文件存到 `save_as`，运行 `receive`。脚本核对任务归属、路径、完整解码、尺寸、黑白和摘要，拒绝原图裁片、已绑给其他图的文件及越界路径。不能判断画得对不对，仍须看图复核。需要规范化时加 `--normalize`。
4. `bind` 把已核验的图写入新的候选文件，再交给 `pipeline.py run`。受力图等叠加层随后照常补写。

中断后先运行 `host_requests.py reconcile <任务目录> [--normalize]`，把已落盘未登记的文件绑定一次，再看 `plan`。

- 宿主查明结果后用 `settle --operation <编号> --outcome <failed|not_sent|no_attachment> --by host --note <依据>` 登记。结果查不到时，只有用户明确接受可能重复计费，才能用 `--outcome abandoned --by user` 放弃原请求。迟到的结果仍可 `receive`，不会覆盖较新的图。
- 同一输入最多两次请求。复核驳回后用 `send ... --rejected-by <state>` 申请第二次，脚本核对台账确实驳回了这张图。用户要求返修已完成的图时另加 `--repair`。
- 改变源文件、裁片、图种、主体事实或策略会使旧图失效。只改标注、箭头层、排版或宽度时继续复用底图。
- `receipts <任务目录> --run-id <run>` 输出[逐图统计](exam-metrics.md)用的回执。宿主没有给编号时状态为 unknown，不能当作已核实。
- 台账 `figure-requests.json` 只存编号、摘要和状态，不存提示词或题干。它防止本端重复发送，不能保证外部服务恰好执行一次。
