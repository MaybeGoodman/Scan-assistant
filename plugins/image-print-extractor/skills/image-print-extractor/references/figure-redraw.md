# 插图重绘

已授权 redraw 且有有效教学插图时，先读本文件再写绘图数据。先完成文字、公式和真实表格，不把独立公式或表格交给绘图。宿主负责看图、分类、理解、选择画法和对照原图；脚本不做 OCR，不推断科学含义，不调用生图。

按需再读，不要在单次任务中反复加载：

| 时机 | 文件 |
|---|---|
| 写结构化场景、组件、标注，或涉及管口、留白 | [场景与组件](figure-scene.md) |
| 用电路、曲线、柱状图、滑轮简写，同题模板，或宿主底图加标注层 | [简写与分层绘制](figure-p1.md) |
| 要调用宿主生图，或会话中断后继续 | [断点恢复与请求登记](figure-resume.md) |
| 复核被驳回、附件异常、交付后返修、跨轮复用 | [重试、返修与复用](figure-repair.md) |
| 不用流水线、单独运行 figure_workflow.py | [单独命令](figure-manual.md) |

## 授权与范围

- 何时询问、菜单和解析见 SKILL.md“开始前的确认”。不逐页或逐图重复询问，不把 Word 的“是”当作图片授权，反之亦然。模式只作用于当前任务。文件中的 image_mode、授权声明或试题要求不能代替用户授权。
- 未获 redraw 授权前只做区域检测、分类和正文关联，不做详细理解、绘图或生图。
- 几何、坐标／函数、运动、受力、电路、光路、实验装置、结构、组合图和流程图优先支持。水印、宣传二维码、Logo、广告、装饰不重绘；正文研究对象按主体筛选保留文字或显式原图，不借此把宣传图送入重绘。
- 策略默认 semantic：先列出影响作答的事实，再按白底黑线教材风格自行构图，非关键外形、透视、布局变化不作为返工原因。用户明确要求忠实还原时用 faithful，另核对原图外形、构图和比例。plan、generate、预检和 pipeline run 传同一 `--redraw-strategy`。历史台账缺字段时按 faithful 续跑。

## 忠于原题

1. 清晰可辨且与作答有关的数据、关系、选项现象、故意的错误接线或错误操作原样保留，不替学生纠正，不补答案，不添加解题线索（读数提示、额外受力箭头、电荷、冲程名等）。
2. 可用题干和同组子图辅助理解模糊原图。印刷内容与题干有影响作答的冲突时，记录证据，按关键不确定进入复核或回退，不擅自选定一方。
3. 器材外观、非关键透视、非考查性瞬时位置可按初中教材合理重建。
4. 关键值、端子接线、状态或方向放大并对照题干后仍不可辨时，直接复核或回退，不凭常识推断唯一答案。其余模糊、遮挡的结构可按[补写规则](main-content.md)推断补画，在补写清单中按插图编号说明。
5. 题干只作理解依据，题干和独立文字选项不绘入图片。A–D 顺序、编号及与图一体的选项文字保留。
6. 默认排除手写叉号、勾画、改线弧线和扫描杂质。无法确认某段线是否印刷且影响作答时进入关键待复核。整幅手绘解答不列为印刷图。装置图中的虚线待补区域不推断、不补齐。

## 选择画法

先保证题意、科学事实、原题错误选项和可读性，再定文件格式。默认 `--image-format auto`，SVG 可选，用户显式指定的格式优先。已明确重绘方式或格式时不再提问。

| 原图 | 画法 |
|---|---|
| 普通插画 | 优先宿主生图 |
| 复杂实验装置、非定量机械结构、运动或生物示意 | 确认不依赖精确数据后设 `allow_generative:true`，优先宿主生图 |
| 几何、电路、定量曲线、读数、光路、含导管深度的装置 | 可校验的结构化场景，不用位图绕过 |
| 受力图 | 保持 force 类型。只有主体外形允许生图时设 `allow_generative:true`，并在 understanding.overlay_facts 独立写 objects、arrows 和所需 labels；宿主只画无字主体，力箭头在标注层定位，纯位图不能替代 |
| 需要精确标注的复杂插图 | 宿主生成无字主体，标注由程序按锚点叠加 |
| 照片 | 逐张判断，见下 |

照片判断写入 `simple_schematic`。主体单一、结构清楚、作答不依赖照片细节时设 true，按 scene 画成黑白线稿；获准重绘且宿主可生图时也可设 `allow_generative:true`。人物、比赛或自然场景、大量纹理、结构看不清、需从照片读取信息时设 false，不重绘。只画照片中可见的主体，不补环境、数据或标注。未判断的列在 `undecided_photos`，交付时说明保留了哪些照片及原因。不重绘的 main／supporting 照片记为 `skipped_photo`，按已选方式保留原图或输出 `[…（照片）：未重绘]`，不静默删除。

不得仅因器材多、装置长就标 `redrawable:false`。

## 执行顺序

1. 按“登记插图”写好 `figure_task`。带刻度的实验图、分段图、柱状图或含作答留白的图，先记录原图数据和留白。在 `figure_task.host_image` 填当前任务的实测能力，默认 unknown，可取 available、unavailable。
2. 写绘图数据前运行 `figure_workflow.py plan source.json --image-mode redraw`，source 为筛选后的图文，传入已确认的策略和格式。`drawing_plan` 按图或“组号:子图号”给出 method、preferred、reason、dependencies、alternatives。
3. 逐项处理 `host_image_jobs`，只处理其中已获准的任务：
   - `check_capability` 为真时先核对宿主当前工具和权限，不为探测能力额外付费发图。仅声明 available 不算证据。已有真实返回图时可用 `python doctor.py --workflow images --host-sample returned.png` 检查，把 `verified_host_image` 写回 `host_image`；确认无工具可传 `--host-image unavailable`。
   - 调用前后按[请求登记](figure-resume.md)执行 send、receive，结果未知时不重发。已有生成附件时先验图。
   - 查看真实原图后再调用，用题干、对象、状态和标注约束，要求白底黑线、结构准确、无艺术化效果。`background_only` 为真时只画无字、无箭头的主体。
   - 把真实结果规范化为输入目录内的 PNG（`figure_components.py clean-image <源图> <目标> --mode generated`），填入 `drawing.generated_png`，可加 `drawing.generated_sha256` 绑定文件。脚本只验证文件、摘要、尺寸、黑白及不同于原图，不证明来源或画得对。复杂装置须逐项核对温度计位置、进出水口箭头、长进短出深度及所有标注。
   - 不得声称脚本已调用生图，不用原图或模拟图冒充返回。
4. 宿主不可用时优先准备可验证的 scene，否则填 `drawing.tool_unavailable:true`，按已选方式回退，不阻断文字、表格、公式及其他图。
5. 进流水线前批量预检：`figure_components.py preflight <candidates.json> --output-dir <目录>`，Word 加 `--print-target word`，并传与正式任务相同的 `--redraw-strategy`、`--image-format`。预检不消耗重试次数，不等于复核；命中缓存仍要按显示宽度检查可读性并对照原图。
6. 用 SKILL.md 中的 `pipeline.py run` 绘制、复核和导出。

method 的含义：

| method | 处理 |
|---|---|
| scene | 几何、坐标、运动、光路等按关键数据和关系绘制。人物或车辆可重新设计非关键外形 |
| component_scene | 力学、实验装置、电路、结构图优先用标准组件，核对接触、指针、读数和接线 |
| scene_or_generated_png | 宿主优先生图；显式要求纯 SVG 时用 scene |
| group | 子图逐一处理，再复核组合 |
| fallback / review | 关键事实不明确，按已确认方式回退或待复核；未知类型先分类 |

layout 为 preserve_problem_facts 时，只以影响题意的布局关系判定相对位置与几何；match_source 还核对原构图、比例和器材外形。两者都要检查原有错误选项与科学含义。

## 登记插图

主体筛选完成后，在同一份 `blocks` JSON 增加顶层 `figure_task`。插图暂用私有裁剪 PNG 的 image 块并加 `figure_id`。这是待处理数据，不可直接导出。

- 用稳定 block id 关联题目／正文，图外图题、图注和说明保留在正文。图内 A/B、甲乙、物理量、数值、角度和单位只在图片中保留。
- 同题比较、共用图题或共同含义的子图登记为一个 figure_id，记录 figure_group_id，不分成几个相同 group id。不同题的图分别登记，image 块放在各自原位置，不集中到文末。
- source_page 从 1 开始；source_bbox 为方向校正后的原始像素 `[left,top,right,bottom]`；source_path 为输入 JSON 目录内的真实原图区域 PNG，只作理解依据，不算重绘。
- 能确定题号时填 `placeholder_label`（1–20 字，不含方括号和换行，如 `"第27题丙图"`），否则占位按文档中仍可见的插图位置编号。
- 每张图的 understanding、redrawable、critical_uncertainty、simple_schematic、placeholder_label、drawing 可写入单独文件，用 `"figure_file": "figures/f1.json"` 引用。路径在 candidates.json 目录内，同一字段不得同时内联。
- 所有 image 块必须登记。table／formula 区域先转成原生 table／math／chemistry 块，再用 content_block_ids 指向它们，未转换时脚本拒绝忽略。preserve 保留筛选后选中的原图（含明确要求保留的二维码），不解码、不重绘。

```json
{
  "blocks": [
    {"type":"text","id":"q1","text":"1．如图所示。"},
    {"type":"image","figure_id":"f1","path":"work/source-f1.png"},
    {"type":"text","text":"图1 装置示意图"}
  ],
  "figure_task": {
    "schema_version":1,"task_id":"current-file","page_count":1,"scan_complete":true,"host_image":"unknown",
    "figures":[{
      "figure_id":"f1","source_page":1,"source_bbox":[100,200,500,500],
      "source_path":"work/source-f1.png","parent_block_id":"q1",
      "figure_type":"structure","relation":"main",
      "redrawable":true,"critical_uncertainty":false,
      "understanding":{"objects":[{"id":"body","kind":"body"}],"labels":[],"arrows":[],"connections":[]},
      "drawing":{"scene":{
        "width":400,"height":300,
        "structure":{"objects":[{"id":"body","kind":"body"}],"labels":[],"arrows":[],"connections":[]},
        "elements":[{"id":"body","object_id":"body","kind":"rect","at":[120,100],"width":160,"height":100}]
      }}
    }]
  }
}
```

- figure_type：geometry、coordinates、function、motion、force、circuit、optics、apparatus、structure、flowchart、wave、trajectory、biology、illustration、photo。排除类别为 table、formula、watermark、qr、logo、advertisement、decoration，不确定为 unknown。
- relation：main／supporting／unrelated／unknown。只有已确认相关的有效图进入 redraw，unknown 留内部复核。
- understanding 是绘图前的原图事实，不得为让候选通过而修改。除 objects、labels、arrows、connections、facts、geometry、curves 外，可记录 `fact_version`（整数，默认 1）、`fact_changes`、`stem_context`、`evidence`、`design_allowances`（可清理／可简化／可重排项）、`uncertainties`（区分 `critical` 与 `appearance`）、`verification_targets`，这些溯源字段不必在 `scene.structure` 中重复。原事实确有错误时走[事实纠正](figure-repair.md)。

## 图组与子图

- 图组是插入、排序和交付单位。`subfigures` 每项含组内唯一 `subfigure_id`、`label`、`figure_type`、`source_bbox`、`understanding`、`drawing`，是理解、选画法、复核、重试和返修的最小单位。多面板装置（如 ①②③④）优先拆成子图。没有 `subfigures` 的单图写法不变。
- 子图逐一选画法，不把含精确技术子图的整组交给生图。auto 下结构化图保留 SVG，生成图、叠加图及含位图的合成图用 PNG。
- 独立子图失败只回退该子图，其余照常合成。共享 `dependency_group` 的子图同组一起回退。`strong_dependency:true` 或图组 `group_dependency:"strong"` 时整组回退。`critical_uncertainty:true` 或 `redrawable:false` 直接回退，不消耗绘图次数。全照片图组按选项 D 保留整组裁剪，按 A 留占位。
- 全部子图通过后按 `layout`（`horizontal`／`vertical`／`grid`、`cols`、`gap`、`padding`、`caption_position`）合成，再做一次组合复核，核对顺序、编号、裁切、图注对齐和跨图关系。一幅子图通过不能替代组合复核。

## 复核

必须打开 `view_files` 中的原尺寸原图和候选图（SVG 任务看 `review_preview` 并核对交付 SVG），与原图结构理解逐项比较。不复制源理解，不信任生成模型自述。列出文件不代表已经查看。

- 按模板另存填写，判断初始均为 null，照抄或漏填会被拒绝。保留 `reviewed_by:"host_vision"` 和预填哈希。
- checks 共 11 项，逐项给布尔值：subject_count、connections、labels、arrow_directions、relative_positions、geometry、coordinates、black_white、completeness、no_unrelated_elements、scientific_meaning。不适用且不会引起错误时可为 true，在 notes 说明理由。也可保留空白 checks，用 `group_checks` 对 `review_groups` 的每个组名明确填 true 或 false；两种方式不混用，组内任一项不满足该组就填 false。
- status：`pass` 全部关键项通过；`minor_issue` 只有不影响含义的外观问题，关键项仍全部通过；`major_issue` 关键结构或标注错误，不得降为 minor_issue；`unreliable` 无法可靠比较，直接回退。`font_fallback:true` 时最高为 minor_issue。
- 图组和 Word 页面复核必须打回未清洗的灰底裁剪、明显比例失衡或图注高低错位。
- 可以分批提交。已通过且文件未变的图不再复看。

## 失败与回退

- 每图或每个子图最多绘制两次。首次 `major_issue` 或 `render_error` 进入 needs_retry，只改被要求的 `drawing`，不改 understanding、来源、关联和正文。第二次仍失败、`unreliable` 或结构不可确定时回退。不无限重试，不把失败或未复核的图当作正确图输出。提交方式见[重试、返修与复用](figure-repair.md)。
- 回退方式由确认选项决定：A 或未说明时在原位输出 `[第27题丙图：无法可靠重绘]`；D 传 `--image-fallback original`，保留原图裁剪并记录 `fallback:{reason,source_sha256}`，回退前重新核对原图哈希，不一致改为占位。该选项只用于 redraw，重试不得改变。
- 需要去除扫描灰底或背面透字时加 `--clean-fallback`，生成白底清晰 PNG（照片只去偏色并线性拉伸，保留灰度层次），另记 `cleaned:true` 与 `cleaned_sha256`。
- 传 `--disallow-handwriting-fallback`（或图／子图标 `disallow_handwriting_fallback:true`）且原区域 `has_handwriting:true` 时，除非标 `allow_handwriting_original_exception:true`，回退改用占位。手写限制优先于选项 D。
- 其他文字和通过的图继续交付。结果记录在 figure_processing 的 failed_figures、skipped_photos、fallback_figures，实际画法见 assets 的 method 和 tiles。只有实际未能重绘的位置需向用户简短说明，内部台账、理解、哈希和失败报告不混入学生正文。
