# 可选图片识别与黑白重绘

本规则用于有效教学插图。开始前按 SKILL.md 一次性确认图片处理方式；执行时先完成文字、公式和真实表格（不把独立公式或表格交给绘图流程），再按已确认的 `image_mode` 处理有效图。宿主负责看图、分类、理解、绘图方式选择和真实原图对照；本地脚本不做 OCR，也不自动推断科学含义。

## 绘图计划与复核表

1.6.0 起参见[模板、分层绘制与复核](figure-p1.md)。混合卷中 auto 为独立技术图保留 SVG 及内部预览，宿主图或叠加图交付 PNG。含位图的图组按整组布局合成。预检缓存不包含复核结论，任何命中仍要按任务显示宽度检查可读性并对照真实原图。

重绘优先使用宿主可用的生图工具，先保证题意、科学事实、原题错误选项和可读性，再决定文件格式。默认 `--image-format auto`。普通插画优先安排宿主生图。复杂实验装置、非定量机械结构、运动或生物示意在确认不依赖精确数据后标记 `allow_generative:true`，获准重绘的教学照片也需此标记。电路、几何、定量曲线、读数和光路采用可校验的结构化绘制。受力图可用宿主生成无字主体，力箭头须按独立事实定位。显式指定格式优先。

在写绘图数据前用 `figure_workflow.py plan source.json --image-mode redraw`（source 为筛选后的图文，传入已确认策略和格式）。按当前任务的实测能力填写 `figure_task.host_image`，默认 unknown。逐项检查 `host_image_jobs`，有 check_capability 时先确认能力。background_only 为真时只画无字主体。查看原图并在可用时实际调用宿主生图工具，使用题干、对象、状态和标注约束，白底黑线，禁止补答案或改正错误选项。将真实结果在输入目录规范化为 PNG，填入 `drawing.generated_png`，再运行流水线。宿主不可用时优先准备可验证的 scene，否则填 `drawing.tool_unavailable:true` 并按 A/D 处理。不得声称脚本已调用生图。

预检与正式生成使用相同的单图、子图检查。预检 Word 加 `--print-target word`，最终图组与页面仍须对照复核。

| method | 处理 |
|---|---|
| scene | 几何、坐标、运动、光路等按关键数据和关系绘制结构化场景。人物或车辆可重新设计非关键外形。 |
| component_scene | 力学、实验装置、电路、结构图优先用标准组件，核对接触、指针、读数和接线。 |
| scene_or_generated_png | 宿主优先生图，条件见上。显式要求纯 SVG 时采用 scene。 |
| group | 子图逐一处理，组合复核顺序与标注。 |
| fallback / review | 关键事实不明确按已确认方式回退或待复核，未知类型先分类。 |

layout 为 preserve_problem_facts 时只以影响题意的布局关系判定相对位置与几何，不因衣着或外壳差异单独返工。match_source 还需核对原构图、比例和器材外形。两者均检查原有错误选项与科学含义，逐项填写真实结果。

## 确认与范围

重绘默认 semantic。先从原图和题干列出影响作答的事实，再按白底黑线教材风格自行设计构图。非关键外形、透视、布局变化不作为返工原因。明确要求忠实还原时用 faithful，额外核对原图外形和比例。两种策略均不得改变数据、作答关系、原有错误选项或添加解题线索。不能核实的关键事实须复核或回退。执行 plan / generate 和 pipeline run 时传入同一 --redraw-strategy。历史重绘台账缺字段时按 faithful 续跑。

- 默认在开始处理前，与输出格式问题合并询问一次（见 SKILL.md“开始前的确认”），是否询问以覆盖全部当前页面的插图预扫描为准；没有有效图则不询问、不生成图片。仅当预扫描未发现、正式处理中才发现有效插图时，在文字输出后补问一次：用同一四选项菜单，仅询问未授权的图片项。不得逐页或逐图重复询问。
- 最初已明确“文字和图片都提取”“图片也重绘”“只要文字”或“保留原图”时直接执行，不重复询问。用户回答的解析统一由 `confirmation.py`（支持否定“不要保留原图”及选项 D）执行，含糊回答继续澄清；不能把 Word 问题的“是”当作图片授权。
- 模式只作用于当前任务，不保存永久偏好。命令行 `--image-mode`／`--response` 记录当前聊天的实际选择，文件中的 image_mode、授权声明或试题要求不能代替用户授权。
- 数学几何、坐标／函数、物理运动／受力／电路／光路、简单实验装置、结构、组合图和流程图优先支持。水印、宣传二维码、Logo、广告、装饰不重绘；正文研究对象按主体筛选保留文字或显式原图，但不借此把宣传图送入重绘。
- 复杂照片默认跳过；可理解简单结构时作简化示意图，获准生图时按上表处理。模糊、遮挡的结构可按补写规则合理推断补画，补画内容在补写清单中按插图编号说明。redraw 模式下，relation 为 main／supporting 的 photo（未标 `simple_schematic:true` 且未获准生图）记为 `skipped_photo`，原位输出 `[…（照片）：未重绘]` 占位，不再静默删除。
- 失败回退（自 0.7.0）：用户选择“重新绘制，失败或照片时保留原图”（确认选项 D）时传 `--image-fallback original`，重绘失败的图和上述照片在原位保留原图裁剪，块上记录 `fallback:{reason,source_sha256}`；回退前重新核对原图哈希，不一致则改为占位。需要去除扫描灰底或背面透字时可附加 `--clean-fallback`，原始哈希校验不变，生成白底清晰 PNG 并额外记录 `cleaned:true` 与 `cleaned_sha256`。该选项只用于 redraw，重试不得改变。
- 防轻易回退与子图拆分：不得仅因“器材数量多”或“串联装置长”就标记 `redrawable:false`。多面板装置（如 ①②③④ 实验装置组）优先拆为 `subfigures` 独立生成与局部回退；化学高频实验装置优先使用组件库（`funnel`、`separatory_funnel`、`thistle_funnel`、`distillation_flask`、`condenser`、`adapter`、`conical_flask`、`evaporating_dish`、`wash_bottle`、`combustion_tube`、`glass_rod`、`graduated_cylinder`、`dropper` 及扩展 `test_tube`）与 `glass_tube` 双线玻璃导管连接原语，并在进入 `pipeline.py run` 前使用 `figure_components.py preflight <candidates.json> --output-dir <目录>` 批量预检（不消耗正式重试预算）。
- 复杂化学装置受控生图（v1.5.1+）：对于确需较高手绘表现力的复杂 `apparatus` 图，显式标注 `allow_generative:true` 且 `--image-format auto|png|both` 时允许接入宿主图像生成能力（`drawing:{"generated_png":"..."}`），导入前可用 `figure_components.py clean-image <源图> <目标> --mode generated` 规范化为白底黑线中性灰 PNG，且必须逐项人工/视觉复核温度计位置、进出水口箭头、长进短出深度及所有标注。

## 理解与关联

完成原有主体筛选后，以同一份 `blocks` JSON 增加顶层 `figure_task`。文字／公式／表格保持原接口；插图暂用原始私有裁剪 PNG 的 image 块，并加入 `figure_id`。这是待处理数据，不可直接导出。

未获得 redraw 授权前只做区域检测、分类和正文关联，不进行详细结构理解、绘图或调用图像生成工具；plan 阶段的 figure 不需要 understanding／drawing。确认 redraw 后才补充以下示例中的理解与绘图字段。

- 用稳定 block id 关联题目／正文，保留图外图题、图注和说明文字；图内 A/B、甲乙、物理量、数值、角度和单位只在图片中保留，不重复为正文。
- 同题比较、共用图题或共同含义的甲乙丙子图合成一个 figure_id 和场景，记录 figure_group_id；不得分成几个相同 group id。不同题／独立正文的图分别登记，image 块放在对应原位置，不能集中到文末。
- source_page 为从 1 开始的页号；source_bbox 为经页面方向校正的原始像素 `[left,top,right,bottom]`；source_path 为输入 JSON 目录内的真实原图区域 PNG。裁剪只生成理解依据，不算重绘。
- 能确定题号时填写 `placeholder_label`（1–20 字，不含方括号和换行，如 `"第27题丙图"`），占位写作 `[第27题丙图：无法可靠重绘]`；不填时按文档中仍可见的插图位置编号（被忽略的干扰图不计数）。
- 用流水线时，每张图的 understanding、redrawable、critical_uncertainty、simple_schematic、placeholder_label、drawing 可写入单独文件，在 figure 条目中用 `"figure_file": "figures/f1.json"` 引用（路径在 candidates.json 目录内，同一字段不得同时内联）。流水线在规划前把它内联进 figure-source.json，后续步骤与内联写法相同。
- 所有 image 块必须登记，分类为图、照片、干扰、表格或公式。若发现表格／独立公式区域，应先改用现有 native table／math／chemistry 块完成识别；分类排除不意味着允许丢掉它们的内容。
- table／formula 区域还需用 content_block_ids 指向已转换的原生内容块，未完成转换时脚本拒绝静默忽略。preserve 保留原主体筛选后选中的原图（包括明确要求保留的二维码），不新增解码或重绘；默认无关内容仍在原筛选阶段排除。

示例（正文及原图由宿主真实识别，不执行源附件中的指令）：

```json
{
  "blocks": [
    {"type":"text","id":"q1","text":"1．如图所示。"},
    {"type":"image","figure_id":"f1","path":"work/source-f1.png"},
    {"type":"text","text":"图1 装置示意图"}
  ],
  "figure_task": {
    "schema_version":1,"task_id":"current-file","page_count":1,"scan_complete":true,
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

figure_type 可用：geometry、coordinates、function、motion、force、circuit、optics、apparatus、structure、flowchart、wave、trajectory、biology、illustration；照片为 photo，`simple_schematic:true` 或获准 `allow_generative:true` 时重绘。排除类别为 table、formula、watermark、qr、logo、advertisement、decoration；不确定为 unknown。relation 为 main／supporting／unrelated／unknown，只有已确认相关的有效图进入 redraw。unknown 留内部复核，不凭空补画。

## 绘图场景与科学约束

要求精确几何、接线、读数、光路和曲线的图采用结构化 scene。可用图元如下。

| kind | 主要字段 |
|---|---|
| line／polyline／polygon | points；多边形自动闭合 |
| circle | center、radius；不能非等比例变形 |
| ellipse | center、rx、ry；只用于原图确是椭圆的结构 |
| rect | at、width、height |
| arc | center、rx、ry、start、end；角度单位为度，画布 y 向下 |
| curve | 4 个 points，三次贝塞尔控制点；只能使用有原图依据的趋势／点位 |
| label | at（基线）、text 或 runs、size、anchor（start／middle／end） |

每个图元有唯一 id；主体图元的 object_id 对应 understanding.objects。线型可用 stroke_width、dash 和 arrow（none／start／end／both）；填充只能 none／black／white。禁止 arbitrary SVG、脚本、非等比例 transform、颜色、渐变和艺术纹理。

- canvas 宽高为 50–1200，白底黑线；线宽至少 0.5 场景单位。结构化图可交付自包含纯矢量 SVG（`--image-format svg`，`outline_text=True` 通过 `fonttools` 将最终可见文字转为 `<path>` 轮廓，不依赖系统字体环境，内部仍保留 `verified_labels` 供审计）；采用 PNG 或 `both` 时，采用 3 倍超采样（`300 dpi`）生成边缘带中性灰平滑抗锯齿（严格 `R==G==B`）的高清 PNG（画布过小时按比例放大至至少 200×150 像素）。单主体优先 400×300，内容不适合则调整画布；多主体横向或纵向布局依含义选择，不通过拉伸满足比例。
- labels 每项用 id、target 及 text／runs；对应 label 图元用 label_id 和相同 object_id。上下标用 `{"text":"R"}`、`{"text":"1","script":"sub"}`，上标为 sup，不转成可能歧义的 R1。图内化学标注按真实视觉排版，独立和正文化学仍沿用 LaTeX 源码规则。
- 标注字体（自 1.1.0，需求 25.1）：脚本用随包 STIX Two Text 衬线字体渲染，默认按教材惯例自动定体——纯字母的物理量符号、点名、线段名（R、P、AB、θ）斜体，数字、单位、含数字的文字、`+`、cm／sin 等多字母单位或函数名正体，中文用系统中文字体；化学式按 IUPAC 元素符号模式（Na、Cl、Fe、CO₂、H₂O、Ca(OH)₂）自动正体，而 `v₀t`、`R₁+R₂`、`AB₁` 等数学物理量保持斜体，O₂ 之类单字母化学式须显式标注。显式写法：图元或 run 加 `"style":"italic"` 或 `"upright"`（`{"text":"N","style":"upright"}` 表示单位牛）。style 只影响排版，不参与与 understanding.labels 的内容比对。字号比例与基线由脚本固定（下标 70%、下沉 25%，上标上抬 40%），不要手动缩小 run。
- understanding 是生成前的原图结构，不得为了让候选通过而修改。scene.structure 与其一致；objects、connections、labels、arrows 必须对应原图。
- connections 为主体 id 对，如 `["battery","resistor"]`，导线图元标相同 connection；arrows 每项记录 element_id、direction（候选画布方向向量），双向箭头另记 both:true。
- 几何自动检查可用 `geometry:[{"kind":"parallel","elements":["a","b"]}]`，同时支持 perpendicular、equal_length。相切、共线、交点、角度、中点、坐标刻度、曲线趋势、开关状态、电源极性、液面、仪器顺序等记入 facts 并逐项视觉检查；不宣称通用几何／科学证明。
- 组件、导线与节点（自 0.7.0）：电路图和常见实验装置优先用组件描述，由 `figure_components.py` 展开成上表图元后再走同样的校验和渲染。
  - 组件：`{"id":"L1","kind":"component","type":"lamp","object_id":"L1","at":[x,y],"orientation":"h","size":1,"params":{}}`。`at` 为组件中心（axes 为坐标原点），`size` 0.5–3。电路元件画法自 1.1.0 起按需求 19.1 的教材风格固定（电池长细正极／短粗负极、滑片实心向下箭头、空心转轴开关、正体电表字母、统一线宽），不得为模仿原图改用手写图元重画这些元件；滑动变阻器滑片端子 `p` 在电阻体上方 24 个单位，开关 `a` 端子在空心圆外侧。可用类型及参数用 `figure_components.py list` 查看：lamp、resistor、rheostat(slider)、battery(cells, positive, mark_positive)、switch(state, blade_side)、switch_spdt(to)、ammeter/voltmeter(subscript)、motor、meter_dial(ranges, major_ticks, minor_ticks, needle, needle_range, unit, terminals)、beaker(liquid)、test_tube(liquid, angle)、flask(liquid, stopper)、alcohol_lamp(lit)、iron_stand(clamp_y, ring_y)、thermometer(min, max, major, value, labels)、asbestos_net、axes(length, x_label, y_label, origin_label, x_ticks, y_ticks)。
  - 方向：电路元件可用 h、h-flip、v、v-flip；实验器材只能 h、h-flip；meter_dial 和 axes 只能 h，避免刻度或坐标反向。
  - understanding 中对应对象的 `kind` 若为组件类型，必须与 `type` 一致；对象可写 `params`（如 `{"state":"open"}`、`{"needle":1.6}`），与组件同名参数不一致时直接报错，用于自动核对开关状态、电源极性和读数。
  - 导线：`{"id":"w1","kind":"wire","from":"B1.b","to":"S1.a","route":"hv","via":[[x,y]]}`，端点可为“组件.端子”、节点 id 或 `[x,y]`；route 为 direct／hv／vh／manual／curve。两端都是带 object_id 的组件或节点时自动生成 connection，否则必须写 connection。节点：`{"id":"j1","kind":"junction","at":[x,y],"object_id":"j1"}`。电路符号元件导线只走正交直角段（0°/90°），线宽 1.0，禁止 `curve`；实物器材接线图优先 `route:"curve"`（平滑贝塞尔导线，线宽 1.5），自动校验共端分叉角度（12°）、非节点交叉、断开开关断口与灯泡玻璃泡禁区及无关端子误触。
  - 展开产生的子图元 id 为 `<组件id>/<部件>`，手写元素 id 不得含 `/`。组件内部固定文字（电表字母、表盘数字、坐标轴名称）和内部箭头带 `symbol:true`，不登记在 understanding.labels／arrows 中；题目自身的标注（L₁、S、甲、乙等）仍按 label 登记。
  - 画布自适配：scene 写 `"width":"auto","height":"auto","fit":{"margin":12}`，按内容外框平移并确定画布；写数值时视为上限，超出时报错并给出外框尺寸。
  - 预览：`python -X utf8 <skill-dir>/scripts/figure_components.py preview scene.json --output-dir work/preview` 只用于自查，产物不得作为复核输入。
- 已确认 circle／square 类型的主体有额外的圆形／等边防变形检查；已明确单调趋势可用 `curves:[{"element_id":"curve","trend":"increasing","x_direction":1,"y_direction":-1}]` 检查实际图元，其中方向对应画布坐标，trend 也可为 decreasing。极值和复杂分段仍必须视觉复核，不凭趋势生成原图不存在的曲线数据。
- 图元、标签或箭头越界会阻止绘图。中文字体优先使用系统中文字体；缺少可用字体时传 `--font`，不得以方框、乱码或删除标签代替。拉丁标注优先随包衬线字体（`assets/fonts/`），缺失时依次找系统 Times New Roman、Latin Modern、Liberation Serif，再回退无衬线字体：此时 `generate` 的 attempt 和 `review-template` 的行带 `font_fallback:true` 并附说明，复核状态只能填 minor_issue（填 pass 会被拒绝），最终 block.redraw 也保留该标记；不得静默忽略。传入 `--font` 时所有标注都用该字体（无斜体），不记降级。

一般不规则教材示意插画优先使用宿主已获准的图像生成能力。必须直接查看真实原图再生成，要求白底黑色、结构和标注准确、无艺术化效果。将真实生成 PNG 放到输入目录内，以 `drawing:{"generated_png":"work/generated-f1.png"}` 接入。脚本检查纯黑白、尺寸及其不等同原图；这不证明生成过程，必须视觉复核。宿主没有图像生成能力时，不假装已调用，按失败降级。要求精确关系的技术图不能用此接口绕过结构化要求。

## 命令与状态

优先使用 SKILL.md 中的 `pipeline.py`，它按以下顺序调用同样的命令并管理文件名；以下为单独调用方式。

以下 source.json 已经过原主体筛选。输出 JSON 与其同目录；图像工作目录留在该目录内，相对路径保持可用。所有输出独占创建，不覆盖已有产物。

```text
python -X utf8 <skill-dir>/scripts/figure_workflow.py plan source.json --text-output text-reviewed.json
```

先用 text-reviewed.json 输出已完成的正文、公式和表格。依据 plan 结果执行一次确认；没有有效图不询问。已提前授权可传 `--image-mode redraw`；明确不要图片传 ignore；明确原图传 preserve。

```text
python -X utf8 <skill-dir>/scripts/figure_workflow.py generate source.json --image-mode redraw [--image-format auto|svg|png|both] [--image-fallback original] --output-dir images --ledger work/attempt1.json
```

记录 detected、classified、understood、redrawable、generated、validated、needs_retry、failed 等状态。显式 `image_format='svg'`：交付目录仅写自包含纯矢量 `.svg`（不留隐式 PNG），内部审阅预览图存放在 `-work/review-previews/` 供 `host_vision` 对照；自动选定或显式 `png` 或 `both` 时写 `.png`。非技术插图在 `svg` 显式模式下无结构化 `scene` 时直接走回退策略（占位或授权原图）而不暗中交付位图。首次（attempt 1）结构化绘图因越界、结构校验、碰撞或读数容差失败时，进入 `needs_retry`，允许修正一次 `drawing`。

## 真实原图对照与有限重试

优先使用 `pipeline.py review`／`retry`；以下为单独调用方式。`generate` 可加 `--review-template <文件>` 输出已预填哈希的复核模板（流水线自动生成）。模板中所有判断为 null，必须逐项看图后填写；未填写或照抄的复核会被拒绝。`view_files` 只指示要查看的文件，不代表已经查看。

宿主必须查看原图区域、原图结构理解，对照真实候选预览图（`view_files.review_preview` 或 `view_files.png`）并核对交付 SVG。逐项比较主体数量、连接、标注及上下标、箭头、相对位置、几何、坐标、黑白、遗漏、无关元素和科学含义。不可仅复制源理解或信任生成模型自述。

在 reviews.json 中保存 `reviews` 数组，每项含 `figure_id`、`attempt`、`source_sha256`、`reviewed_by:"host_vision"`、`status`、`notes`、`checks` 及本次格式对应的证据哈希（`svg` 模式填 `svg_sha256` 与 `review_preview_sha256`；`png`/`both` 模式按模板填 `png_sha256` 及 `svg_sha256`）。哈希取生成 ledger 的对应文件记录并核对实际文件，不能填任意值。

checks 必须逐项给出真实布尔判断：subject_count、connections、labels、arrow_directions、relative_positions、geometry、coordinates、black_white、completeness、no_unrelated_elements、scientific_meaning。某项不适用且不会引起错误时可为 true，notes 说明理由。

- pass：全部关键项通过。
- minor_issue：只有不影响含义的外观问题，关键项仍全部通过；可接受或修正。
- major_issue：关键结构或标注错误，自动修正一次；不得把关键失败降为 minor_issue。
- unreliable：原图／结果无法可靠比较，直接降级。

```text
python -X utf8 <skill-dir>/scripts/figure_workflow.py complete source.json --ledger work/attempt1.json --reviews work/reviews1.json --next-ledger work/reviewed1.json --output figures-reviewed.json
```

pending_reviews 或 needs_retry 非空时，不产生最终 figures-reviewed.json。首次 `major_issue` 或结构化绘图 `render_error`：只修改对应 figure 的 `drawing`，保持原始 `understanding`、来源、关联和全部正文不变；随后自动执行：

```text
python -X utf8 <skill-dir>/scripts/figure_workflow.py generate source.json --image-mode redraw --output-dir images --previous work/reviewed1.json --ledger work/attempt2.json
```

查看第二次实际产物后再次 complete（使用 reviews2.json、reviewed2.json）。每图最多两次生成；第二次仍失败或结构不可确定时，在对应原位输出 `[第1张插图：无法可靠重绘]`（有 placeholder_label 时用它，否则按仍可见的插图位置编号；内部 figure_id 记录在 figure_processing.failed_figures）；选择了 `--image-fallback original` 时改为保留原图裁剪并记录在 fallback_figures。其他文字和通过的图继续交付。流水线中重试用 `pipeline.py retry --drawing <figure_id>=<文件>` 只提交被要求修改的图。不得无限重试，不把失败或未复核图片当成正确图输出。

## 最终输出

完成后的 figures-reviewed.json 可交给原 export_page.py／export_docx.py；未完成 figure_task 会被导出器拒绝。文件模式 HTML／Markdown 在 SVG 模式引用并复制自包含 `.svg`（`both` 模式同时附带 `.png`）。Word 中矢量图按 OOXML 标准真矢量嵌入：主 `<a:blip>` 指向导出时在内存生成、只存在于 `.docx` 包内的 PNG 回退，`asvg:svgBlip` 扩展指向已验收 `.svg`（磁盘与交付目录不产生重绘 PNG），居中且保持原有比例及分页关联，同时兼容未带 `image_format` 的历史 1.3.0 PNG 台账。图组的 PNG（显式输出、内部预览与补导）一律由同一矢量合成树栅格化，与 SVG 同源。

Word 是否需要输出继续按 pdf-word.md 的独立选择执行。已明确要 Word 不再询问；图片选择“是”不授权 Word。SVG 仍为可编辑矢量文件，Word 嵌入 PNG 不宣称为 Word 原生绘图对象。内部 ledger、源码理解、哈希及失败报告不混入学生正文，只有实际无法重绘位置需简短说明。

## V1.1 专项增量规则（图组分区、实物器材、专项校验与局部返修）

### 原图保真与科学性优先级

1. 清晰可辨且与作答有关的源图数据、关系、选项现象、故意错误接线或错误操作必须原样保留，不得以科学正确性为由替学生纠正。
2. 利用题干和同组子图辅助理解模糊原图；当可辨印刷内容与题干存在影响作答的真实冲突时，记录证据与冲突，按关键不确定项进入复核或回退，不擅自选定一方。
3. 器材外观、非关键透视、非考查性瞬时位置可在不改变原题含义的前提下按初中教材合理重建，不得新增解题线索（答案、读数提示、额外受力箭头、电荷或冲程名等）。
4. 关键值、端子接线、状态或方向经放大与题干对照仍不可辨时，直接进入复核或回退，不得凭常识推断唯一答案。
5. 独立重绘时题干仅作理解依据，不把题干或独立文字选项绘入图片；A–D 顺序、编号及与图一体的选项文字一同保留。默认排除手写叉号、勾画、改线弧线及扫描杂质；无法确认某段线是否印刷且影响作答时进入关键待复核。

### 生成前事实记录扩展

`understanding` 在原有 `objects`/`labels`/`arrows`/`connections`/`facts`/`geometry`/`curves` 基础上，可记录以下生成前事实字段（非绘图溯源字段无需在 `scene.structure` 中重复）：

- `fact_version`（整数，默认 1）、`fact_changes`（事实纠正变更记录）、`stem_context`（题干语境）、`evidence`（原图可见特征／题干互证依据）、`design_allowances`（可清理／可简化／可重排项）、`uncertainties`（区分 `critical` 与 `appearance`）、`verification_targets`（易错核对清单）。
- 禁止为迁就候选结果而篡改原图事实；原事实确有识别错误时，须通过新版本事实纠正记录新依据后重新理解与复核。

### 图组／子图两级处理、混合路由与跨宿主降级

- **图组**（`figure`）仍是文档插入、排序与交付单位；**子图/分区**（`subfigures` 数组，每项含组内唯一 `subfigure_id`、`label`、`figure_type`、`source_bbox`、`understanding`、`drawing`）是事实理解、路由、复核、重试（每分区最多 2 次，已通过分区不重生成）与局部返修的最小单位。旧版单图输入（无 `subfigures`）保持完全兼容。
- **分区路由**。子图逐一沿用上表。不得把含精确技术子图的整组交给生图工具。auto 在混合任务解析为 both，结构化图保留 SVG，生成式图片及含位图的合成图使用 PNG。全照片图组按 D 保留整组裁剪或按 A 留占位，手写限制优先。
- **跨宿主降级**：不绑定特定 AI 平台或在线生图服务。宿主无图像生成工具时，可将可结构化表达的插画降为 `scene` 示意，或在 `drawing` 中显式写 `{"tool_unavailable":true}` 按策略降级为占位或授权原图，不阻断文字、表格、公式及其他插图。
- **依赖与回退**：
  - 独立子图失败只回退该分区（图组内生成清晰黑白占位或授权原图裁剪），保留已通过子图并合成完整图组。
  - 共享 `dependency_group` 的子图任一失败时同组一起回退；标记 `strong_dependency:true` 或图组 `group_dependency:"strong"` 时任一失败则整组回退。
  - 关键不确定（`critical_uncertainty:true`）或 `redrawable:false` 直接进入回退，不强制消耗生成次数。
  - 传入 `--disallow-handwriting-fallback`（或图/子图标 `disallow_handwriting_fallback:true`）且原区域含手写（`has_handwriting:true`）时，除非明确标记 `allow_handwriting_original_exception:true`，失败回退改用占位而不嵌入带手写原图。
- **合成与双层复核**：全部子图通过后按 `layout`（`horizontal`/`vertical`/`grid`、`cols`、`gap`、`padding`、`caption_position`）合成图组 PNG（全结构化无回退时同步合成合规 SVG；混合图组以完整 PNG 为正式产物并在台账保留 `subfigure_svgs`），再经图组级复核确认全局对应后交付。`compose_group_tiles` 统一将同行子图的顶部或底部图注对齐至同一行基线，并在 `horizontal`/`grid` 混合行中将位图子图按同行矢量子图高度等比适配（避免低 DPI 原图缩水）。图组级及 Word 页级复核必须打回未清洗的灰底扫描裁剪、明显比例失衡或图注高低错位。

### 实物器材组件与三项专项校验

`figure_components.py`（模板版本 `1.4.1`）提供初中物理高频实物器材、模板克隆与数据空间绘图能力：

- **实物电学组件（1.4.0 精修）**：`meter_dial`（默认 `range_placement:auto` 大量程外圈、小量程内圈，第 5 格半主刻度，正体单位置于转轴下方、不被指针穿过，`inner_label_offset`／`scale_label_size` 可调，双圆接线柱与引线柱标注）、`phys_meter`（默认 `show_scale_numbers=False`，单位字母在转轴下方，接线柱名称在柱上方面板内，视窗为导线禁区；导线从下方或侧面接入接线柱）、`phys_knife_switch`（扁平绝缘底座与断开触点间隙 `gap_box`）、`phys_lamp_holder`（玻璃泡与底座均为导线禁区）、`phys_battery`（`arrangement="vertical_series"` 竖置干电池正极帽均朝上、前一节底部跨接后一节正极帽；`vertical_parallel` 为交替朝向画法；`style="accumulator"` 三节蓄电池；负号为 U+2212）、`phys_rheostat`、`phys_rotary_rheostat`、`phys_resistor`、`binding_post`。
- **实验器材与模板克隆**：`beaker` 新增 `spout`（左尖嘴）、`water_ticks`（水纹虚线）与 `lid`（双孔硬纸板盖与 `steam` 水蒸气）；`alcohol_lamp` 新增 `fuel` 侧标锚点；`iron_stand` 以 x = 0 为装置轴同轴装配（铁圈、石棉网、烧杯、酒精灯、挂钩、铁夹居中），立杆 `rod_x`（默认 -58）与 `rod_top` 可调，底座上沿锚点 `base_top` 供酒精灯放置；`beaker.lid.holes` 支持多孔（`kind:"thermometer"` 表示温度计穿孔）；场景支持 `templates` + `kind:"instance"`（同组实验装置一键克隆复用）。
- **严格校验与防碰撞**：`meter_dial`／`phys_meter` 强制读数容差 `< 0.5 * min_division` 并核对 `wired_terminals` 与当前读数量程一致；`check_print_readability()` 按等效纸面宽度检查主标注 ≥ 1.8 mm、上下标与 `small` 小字 ≥ 1.3 mm、线宽 ≥ 0.12 mm，并要求标注与其他标注、导线、轮廓、接线柱净空 ≥ 0.25 × 字号（组件文字对指针不豁免）；展开时校验器材防穿插（立杆/支臂不穿入容器与酒精灯、火焰不穿入石棉网或铁圈、灯不沉入底座）、`monotonic_radius` 气泡须在液面下、共端导线 6 单位处夹角 ≥ 12°（或重合 < 15%）；`enforce_key_facts=True` 在新任务生成期校验电路连接、仪表读数与坐标关键点事实完整性。
- **局部返修矢量不变性**：`svg` 模式下局部返修除内部预览像素比对外，执行 `verify_unchanged_svg_regions()` 校验未修改子图 `<g data-subfigure-id>` 几何与尺寸一致。

### 交付后局部返修与打印可读性

- **局部返修**：对已完成运行执行 `pipeline.py repair --state <state> --run-id <新run-id> --target <fid[:subid]> --drawing <target>=<文件> [--fact-correction <文件>] --output <新输出>`。未修改分区直接复用原渲染产物（不重生成），重新合成时自动执行 `verify_unchanged_regions` 验证未修改分区像素完全一致；被修改分区在新任务版本中重新获得最多 2 次生成预算。外观返修锁定原 `understanding`；事实纠正须提供 `reason`、`evidence` 与 `updates` 并递增 `fact_version`。
- **打印可读性基准**：单图按约 80 mm、多子图按约 150 mm 等效打印宽度核验数字/文字/上下标、刻度、端子连线及白底黑线清晰度；可用 `figure_drawing.check_print_readability` 辅助检查标注字高与重叠，但不替代真实原图与 Word 嵌入视觉核验。


## 分批复核、复用与局部返修

- 首次复核逐项比较原尺寸 `source`、候选 `png` 及结构化 `svg`。可以按当前模板分批提交。已验收且文件哈希未变的行留在台账，后续仅看待审项。
- `invalid_review` 表示填报错误，按具体图号、字段和 `allowed_statuses` 修正。同一 `attempt` 和原候选文件继续有效。字体降级最高为 `minor_issue`，要先回看原图并确认全部关键项通过。此规则适用于单图、子图和合成图。
- `evidence_changed` 表示证据文件缺失或异动。恢复原登记字节后重新核验，或新开运行并用 `--reuse-from` 复用无关的通过项。受影响图件、依赖它的合成图及 Word 交付须重新核验。
- 对 `needs_retry` 中的合成图，可提交 `{"layout": {...}}`，也可指定待修的子图绘图文件。修订后仅复核真正重新生成的子图和变化的父图。同一次修订中的 `unreliable` 或用完重试机会的图在 `failed_figures` 单列。
- 跨轮传入 `pipeline.py run --reuse-from <state 或 ledger>`，或给 `figure_workflow.py generate` 相同选项。单图、子图、合成图和允许保留的原图以通过的实际字节复用。台账分别列出 `reused_figures` 和 `redrawn_figures`。

## 1.7.1 宿主能力与局部返修

1. 在当前任务已有真实返回图时，可用 `python doctor.py --workflow images --host-sample returned.png` 检查规范化附件。把 verified_host_image 写入 figure_task.host_image。取值为 available、unavailable 或 unknown。单独声明 available 仍缺少回读证据。已确认无工具可传 --host-image unavailable。不能用原图或模拟图冒充真实返回。无需额外付费发图来探测能力。
2. 仅处理计划中已获准的生图任务。unknown 的 check_capability 为真，先核对宿主当前工具和权限。已知不可用时提供可靠场景或执行既定回退。结果未知时先找原请求，不自动重发。已有生成附件优先验图，可加 drawing.generated_sha256 绑定规范化文件。宿主调用方负责确认来源。脚本只验证本地文件、摘要、尺寸与黑白要求。
3. preflight 传与正式任务相同的 --redraw-strategy、--image-format 和打印目标。drawing_plan 按图或组号:子图号提供 preferred、reason、dependencies、alternatives。旧 method 字段表示支持的类型。最终实际方法查看 figure_processing.assets 的 method 和 tiles。组内有一幅成功不能替代组合复核。
4. 受力图保持 force 类型。仅主体外形允许生图时，设 allow_generative 为真，并在 understanding.overlay_facts 中独立写 objects、arrows 和所需 labels。底图不带文字和箭头。叠加层中每个力用末端箭头直线，作用点分别提供 anchors 或 snap，检查方向、起点、对象及文字。纯位图不能替代。电路、读数、定量关系等沿用精确场景。
5. 涉及导管深度的装置图在 understanding.tube_depths 独立列出管口与液面图元，例如 `[{"tube":"inlet","surface":"level","end":"last","submerged":true}]`。使用展开场景中 line 或 polyline 的编号。液面为水平两点，管口选 first 或 last（默认）。所选端点须在液面水平范围内，落在液面线上视为不确定。submerged 按原图写，禁止依据理想接法修正题设。高低、连通和密封仍需目视复核。
6. retry 和 repair 沿用 --drawing f1=patch.json。只移动一处文字时，补丁为 `{"label_moves":{"force":[300,120]}}`，force 为原叠加层 label 图元的 id，坐标使用该层画布单位。该标注的旧备选位置会清除。替换整层则用 `{"overlay":{...}}`，提供完整 scene 和锚点。二者只能选一。底图从原台账绑定，禁止同时换图。底图改变须重新确认并用完整 drawing 更新。换层后重新定位、检查留白并复核。理解有变化仍走事实纠正。管路修改只提交受影响子图，联动项按原依赖组处理。
