# PDF 提取与 Word 输出

## 先明确输出方式

- 何时询问、如何与图片问题合并为一次询问，统一见 SKILL.md 的“开始前的确认”。
- “把 PDF 转为 Word”“整理成 docx”以及本任务已明确的 Word 要求，均是确认，不再询问。
- 只单独询问 Word 时，“可以”“是”作为该问题的直接回答视为确认；与图片问题同时询问时，不分项的回答需追问。不清楚的答复继续澄清。不要根据文件长短或内容自行代替用户决定。
- 明确不要 Word 时继续 PDF 识别及去干扰，按普通 Markdown/富内容方式输出。混合附件只确认一次适用于本次 PDF 的格式；不擅自把多个独立文件合并到一个 Word。

## 逐页读取

优先用宿主现有 PDF 阅读工具。无专用工具时，用随附脚本生成页面 PNG 和文本层候选；只处理用户指定的页时加 `--pages`（从 1 开始，如 `3-5,8`）：

```text
python <skill-dir>/scripts/prepare_pdf.py input.pdf --output-dir work/pdf-pages --pages 3-10
```

默认 200 DPI（范围 72–400）。文件名和 `pages.json` 中的 `page` 均为原 PDF 页码。小字号公式或上下标看不清时，先用局部重渲染放大查看后再判断，放大后仍看不清才按补写规则推断；该图只供识别，不作为交付插图：

```text
python <skill-dir>/scripts/render_pdf_region.py input.pdf --page 3 --box 100 200 600 500 --base-dpi 200 --dpi 400 --output work/zoom-p3-1.png
```

`--box` 为 `--base-dpi` 渲染图（即 pages.json 中对应 PNG）上的像素坐标。

同页多个疑点在同一次命令中重复 `--box ... --output ...`，按出现顺序配对，输出路径不能重复。每页只渲染一次。单张铺满整页的照片可有 scan_dpi 和 upsampled。后者为 true 时，放大只能辅助观察，不能据此确认原图没有的细节。没有该字段时按未知处理。

对原图中明显不等宽的表格，按原列从左到右记录 column_weights 正整数数组，每列 1–10000，例如 [9,66,25]。Word 和 HTML 共用此比例，合并前的列数须与数组长度一致。原字段省略时沿用默认排版。插图 target_width_mm 必须为正数，Word 仍按可用版心限制尺寸。

依赖 `pypdfium2`、Pillow；所有脚本依赖列于技能内 `requirements.txt`，只按当前模式需要安装。脚本不是 OCR，不判断手写或水印。`pages.json` 的 `text_candidate` 只能辅助定位，不能直接作为最终正文：扫描 PDF 可能没有文本层，有文本层也可能错误、含手写识别或水印。

用户已确认插图方式时，在正式逐页查看时同时记录 `figure_id`、原 PDF 页码和页面像素框 `source_bbox`，用 `crop_png.py` 从当前完整页面 PNG 一次裁出原尺寸图件。确认方式尚未明确时，轻量预扫描只记有无插图及大致组数，正式读取仍用默认 200 DPI 整页及按需局部放大。保存的原图裁片和后续初审候选均以原尺寸对照。

逐页查看 PNG，先执行 [主体内容筛选](main-content.md)，再依原有印刷体规则提取。按页序处理，页内双栏先左后右。临时记录已处理页、被过滤元素和不确定片段，供复核，不塞入最终 Word。加密或损坏 PDF 无法读取时说明具体障碍，不跳过页面假装完成。

### 长 PDF 分批与续做

本次需处理的页超过 5 页时，必须分批处理并登记进度：

```text
python <skill-dir>/scripts/pdf_batches.py init work/pdf-pages/pages.json --progress work/progress.json --batch-size 5
python <skill-dir>/scripts/pdf_batches.py status work/progress.json
python <skill-dir>/scripts/pdf_batches.py commit work/progress.json --batch 1 --blocks work/batch-01.json
python <skill-dir>/scripts/pdf_batches.py merge work/progress.json --output work/candidates.json
```

1. `init` 按页序切分批次（默认每批 5 页，最多 20）。
2. 每批：查看该批页面 → 主体筛选和识别 → 写 `batch-NN.json`（`{"batch":N,"pages":[...],"blocks":[...],"figures":[...]}`）→ `commit`。`blocks` 与候选 JSON 结构相同，可带 selection；`figures` 与 `figure_task.figures` 单项结构相同，`source_page` 为原页码，本批无插图时省略。需要题目索引时，批次文件可带 `questions`、`materials`（结构见题目结构规则）；跨批未闭合的题目、材料、图组放入 `handoff.open`，每项写 `kind`（`question`、`material` 或 `figure_group`）、`id`、`block_ids`、最多 500 字的 `tail_context`。题目或材料完整闭合后只在该批写入 `questions` 或 `materials`，引用此前和当批全部相关块。图组在拥有完整合成图记录的批次用 `handoff.closed_figure_groups` 登记。用 `handoff.pending_reviews` 更新待复核编号。旧批次允许原来格式，重复声明须一致。
3. 每次 commit 后看输出的 `complete`；只要为 false 就继续 `next_batch`，不得只处理前几页就输出结果。
4. 全部完成后 `merge` 得到 candidates.json；有插图时自动生成 `scan_complete:true` 的 `figure_task`。批次带题目索引时，`questions`、`materials` 按稳定 ID 合并保留，未声明 `source_spans` 的题目自动补记各块所在批次和原页；声明不一致时 merge 报错并指出批次；引用的块不在任何批次中（缺页或被页范围切断）时写入 `index_check`，该题在复核前只能交付草稿，也不能用于生成同类题。再进入 SKILL.md 中的导出流程。

block id 使用 `p<页码>-<序号>`，如 `p3-1`，合并时 id 冲突会报错。一段文字跨批次时，仅在视觉和结构能确认是同一句时，在后一批首个 text block 上加 `"join_previous": true`。批次文件和合并输出放在 progress.json 同一目录内；提交后不得再改批次文件，合并会校验哈希。

`merge` 会在 candidates.json 中写入 `provenance`（进度文件哈希、源 PDF 哈希、所选页）；`pipeline.py run --source <原 PDF>` 据此核对：超过 5 页的 PDF 没有完整分批来源时拒绝运行，进度文件被改动、批次未完成或源文件不符也会拒绝。provenance 只用于核对，不进入导出正文。

会话中断后继续时，先运行 `status`（或 `pipeline.py resume <工作目录>` 一次列出全部流水线运行、PDF 批次和同类题生成台账），从 `handoff_summary.next_pages` 继续。看 `committed_questions`、`open` 和 `pending_reviews`，复用已提交的内容及裁片。工作目录在本次会话不可访问时，说明需要重新处理，不假装续做。

## 去干扰并恢复语句

过滤类别、用户覆盖、保守保留及水印覆盖规则统一见 [主体内容筛选](main-content.md)，不得将文本层当作已筛选正文。

只根据可见笔画及结构接回可确认同一句的断行或跨页续文，修复经原图确认的 OCR 重复及断词。保留真实段落、选项、题目、列表及公式边界。英文行末连字符只有确定为排版断词时才移除；原本的连字符词保留。被遮挡内容按 [主体内容筛选](main-content.md) 的补写规则处理。

## 生成实际 Word

先把已复核、已去干扰的结果整理为 [富内容输出](rich-output.md) 中的 `blocks` JSON；含表达式时同时按 [表达式接口](formulas.md) 分类为数学或化学，使用 `runs` 或独立表达式块。合并跨页续句在此阶段完成，导出器不自动猜测或删字。每个 `text` 块对应一个段落；其内换行保留为段内换行。表格用完整单元格及合并跨度。图片按开始前确认的 `image_mode` 依 [图片重绘](figure-redraw.md) 处理（仅当预扫描未发现而正式处理中发现有效图时补问一次），并在对应原位置以 `asvg:svgBlip` 标准结构嵌入已验收的纯矢量 SVG（主 `<a:blip>` 为仅存在于包内的回退位图，磁盘不产生重绘 PNG；仅历史 1.3.0 台账或显式 `png` 模式嵌入位图 PNG）、明确保留的原图或失败占位；`image_mode=ignore` 时不插图。完成图片任务后再生成最终 Word。

全卷仅对缺项调用一次选项组件，按 SKILL.md 使用固定字母。预扫漏检仅在图片未授权时补问同一四项。每批开工前及中断恢复时读取已确认的 image_mode、image_fallback 和 redraw_strategy，合并后将同一组参数传给 pipeline run。Word 格式、原图回退、保真重绘分别记录，无须分批重复询问。

图片授权与 Word 授权独立：已明确 Word 的任务不重复确认格式，图片回答是不能自动视为需要 Word；图片处理失败也不撤销已完成文字及 Word 输出选择。

优先使用流水线。可先用 `pipeline.py preflight candidates.json --source input.pdf --format docx` 核对本地依赖、源文件页数和批次来源，再用 SKILL.md 的 `pipeline.py run` 一次串起导出、结构审计和页级渲染停靠。手动执行时按以下顺序：

```text
python <skill-dir>/scripts/export_docx.py reviewed.json --output result.docx --report work/result.review.json --word-confirmed
python <skill-dir>/scripts/docx_audit.py result.docx --against reviewed.json --original
python <skill-dir>/scripts/docx_render_review.py result.docx --ledger work/result.render-review.json --template work/pages.template.json
```

`--word-confirmed` 只用于记录已得到的用户选择，不得替代真实确认。导出器需要 `python-docx`、Pillow、`lxml`、`fonttools`；数学转换另需 `latex2mathml`。保留可编辑文字、原生 Word 表格及嵌入矢量/位图，不用整页扫描图代替正文。数学公式经 LaTeX 转换为原生可编辑 OMML；化学表达式默认直接显示，规则见表达式规则中的化学一节；用户明确要求时可传 `--chemistry-format source` 保留源码。二者均不能用图片替代。原题版与学生版用 `--output-mode original|student` 区分（学生版同步审计矢量重绘图的 `verified_labels` 与全部 XML 文本），交付状态（正式或草稿）见 [题目结构与输出模式](questions.md)。

导出后读取复核 JSON；语法/转换失败、识别不确定或有补充记录的项目必须回看原图。转换失败位置为 `XXX`，原始源码只留在内部记录。依赖缺失或输入结构错误会阻止导出，应解决具体问题，不能声称已完成。`--report` 未指定时报告与 Word 同名，扩展名为 `.review.json`；两个文件均禁止覆盖已有文件。

默认单栏、清楚的中文字体与适当页边距，不逐页强制复制原 PDF 分页，不添加封面、目录、总结或源文件不存在的标题。必要的分页按阅读与表格完整性调整。用户要求具体模板时优先遵循。

原题版审计用 `--original`，学生版省略。固定回归可用 `--baseline-docx` 或 `--baseline-signature`；`--dump-signature` 写出基准签名。审计逐块核对空白、可编辑公式、表格网格、图件尺寸、裁剪、旋转和定位。

默认在 Windows 用 Word，在其他平台用可用的 LibreOffice。复核者查看全部首次生成的 200 DPI 整页 PNG，核对题序、公式、表格、图片、遮挡和断页，按页填模板后提交。修订时给 `--previous` 前次页级台账，只有同环境下 RGB 像素、分页衔接均一致及此前宿主已通过的页才可免看。 LibreOffice 须装有公式组件（libreoffice-math），缺少时台账会告警，公式空白的页面不得判通过。`--renderer pdf` 可检查已有 PDF 的页面像素和视觉复核记录。Microsoft Word 缺失或不可调用时，Word 渲染报告 `BLOCKED`，保留单独的结构审计结果。

交付最终 `.docx` 下载链接，不附整份 JSON、OCR 日志或页面 PNG，除非用户要求。交付状态为 `draft` 时，链接旁用一句话说明这是待复核草稿及待复核的位置。没有文件生成能力时说明限制，不改成交付 HTML 冒充 Word。
