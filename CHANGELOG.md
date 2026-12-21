# 更新记录

## 1.7.0

- 新增可选逐图事件、独立清单及只读报告。分开统计图组与子图，标明漏项、回退、复用及失败处理建议。
- 支持按任务导入宿主回执，合并重复请求，区分本地时间、宿主等待与实测总时间。保留旧统计入口和默认交付行为。
- 增加[两卷样本回放和合成基准](docs/Scan-assistant-P21.md)。

## 1.6.2

- 照片 PDF 支持同页多框共用一次渲染，提示可确定的原图有效分辨率，处理右、下边缘舍入。
- 增加非均匀数据刻度、跨象限曲线、数值网格、分类柱状图和一动一定滑轮组。实物电路可在器件上下两侧分配线路。箭头遇到分离的多个轮廓时拒绝自动吸附。可声明不得补画的作答空白。
- Word 与 HTML 支持按比例设置表格列宽。Word 的 PNG 与 SVG 均遵从明确指定的图片宽度。统计可纳入只有耗时而无 Token 回执的请求。
- [真卷复测记录与限制](docs/Scan-assistant-P1-exams.md)

## 1.6.1

- 增加并联和串并联布局、实物接线、实测曲线与三次以内多项式绘制。新增透镜、杠杆、电解槽和浸没状态校验。
- 宿主插画支持限定范围内的箭头定位和文字避让，留存最终位置。定位失败只重试当前图。减少一次已校验缓存图片的重复扫描。
- LibreOffice 预览检测正文公式中的比较符号并提示复核。原始 Word 公式保持不变。详见 [P1 深化验收](docs/Scan-assistant-P1-refinement.md)。

## 1.6.0

- 宿主底图和程序标注按锚点合成，混合卷逐图选择格式。支持串联电路简写、同组器材模板和新增物理、化学、数学组件。
- 减少重复展开与渲染，新增分组复核、依赖诊断、否定表达识别、分阶段统计和增量页面复核。
- 更新后使用新运行，旧台账仍保留原有证据和格式。详见 [P1 说明](docs/Scan-assistant-P1.md)。

## 1.5.2

- 重绘先按题意选择宿主生图或结构化场景，默认 auto；纯照片图组遵循 D/A，保留手写限制及原位置检查。
- 单图及子图预检复用生成校验，独立入口默认严格校验；复用记录绑定打印用途、有效宽度与校验策略。
- 旧任务保留已选格式。代码更新导致渲染指纹变化时，用新运行重新验证。详见 [P0 修复与开发规划](docs/Scan-assistant-P0-roadmap.md)。


## 1.5.1

- 化学实验装置组件库、`glass_tube` 双壁导管、`allow_generative` 受控生图与 `--clean-fallback` / `clean-image` 灰底清洗（含 PR #22 能力）。
- 修复图组合成 `compose_group_tiles` 的两处排版缺陷：同行不同高度子图的顶部/底部图注统一对齐至行基线；混合图组（含原图回退或生成位图子图）在 `horizontal`/`grid` 行中按同行矢量子图高度等比适配（超宽全景图限制最大宽为 `2.5 × target_h`），避免低 DPI 原图缩水。
- 完善 `references/figure-redraw.md` 混合插画图组的 `--image-format both` 路由与图组/Word 排版复核规范；新增 `tests/test_group_layout_v1_5_1.py` 回归测试。

## 1.5.0

- 统一开始确认和漏检补问的四选项，保留旧编号与回答。新增按题意生成、保真重绘和省略插图等表达。
- 新重绘默认 semantic，旧任务按 faithful 恢复。任务、重试、局部修复与复核表沿用选择。跨策略不复用。
- plan 按宿主标注输出各图及子图的绘制建议与检查重点。保留原有图件格式、科学事实和人工视觉核验要求。

## 1.4.1

对照 1.4.0 开发说明书复核后的规范符合性修正（详见 `docs/REQUIREMENTS.md` “1.4.1 规范符合性修正”与 `docs/ACCEPTANCE-1.4.1.md`）：

- **Word 真矢量改为标准 `svgBlip` 结构**（`export_docx.py`、`docx_audit.py`）：主 `<a:blip>` 指向包内内存生成的 PNG 回退，SVG 经 `a:extLst/a:ext{96DAC541-…}/asvg:svgBlip` 挂载；审计拒绝裸 SVG 主 blip，宽高比容差收紧到 0.5%，`--against` 学生版同步审计 SVG 标注泄漏。
- **图组 PNG 与 SVG 同源**（新增 `svg_raster.py`；`figure_drawing.compose_group_tiles`、`figure_workflow.py`、`pipeline.py export-format`）：所有光栅由同一矢量合成树栅格化；组合 PNG ≥ 1772 px、单幅 PNG ≥ 945 px；补导前核对已验收哈希，防止几何漂移。
- **印刷净空与阈值**（`check_print_readability`、`check_label_element_collisions`）：主标注 1.8 mm / 小字 1.3 mm / 线宽 0.12 mm；标注与线条净空 ≥ 0.25 × 字号，组件文字对指针不再豁免；工作流按子图实际分摊宽度检查。
- **器材与拓扑**（`figure_components.py` 模板 `1.4.1`）：同轴铁架台与器材防穿插校验、气泡须在液面下、多孔烧杯盖、竖置串联干电池、表盘单位与量程排布、灯座底座/电表视窗禁区、共端 12° 出线夹角、误触端子 2.5、导线加密采样。
- **样例与测试**：重建 S01–S05 样卷（修正铁架台穿模、表针压字、S05 甲图测试点与节点、S01 电池串联画法）；新增 `tests/test_redraw_v1_4_1.py`，并让 S01–S05 夹具清单真正参与回归；`replay_1_3.py --source-pdf` 恢复必填。

## 1.4.0

- **纯矢量 SVG 默认链路与 `fonttools` 字形轮廓化（`figure_drawing.py`、`figure_workflow.py`、`pipeline.py`）**：
  - 结构化教学重绘图默认 `--image-format svg`：交付目录（`<run>-images/`、HTML `figures/`、`--format images`）仅产出通过安全/结构校验的自包含 `.svg`，宿主看图所需的 PNG 统一放入内部非交付缓存 `<run>-work/review-previews/`；仅用户明确请求位图或双格式时输出 3x 超采样（边缘支持纯中性灰平滑抗锯齿）PNG 或双格式，并新增 `pipeline.py export-format --to-format {svg|png|both}` 确定性补充导出；`confirmation.py` 新增 `image_format_value()` 解析。
  - 引入 `fonttools>=4.40,<5` 将交付 SVG 的所有可见文字按中英文混排分段定体规则转为精确 `<path>` 矢量轮廓（`outline_text=True` 默认；内部 `verified_labels` 语义同步入台账），彻底摆脱外部阅读器/Word 的缺字与字体回退，且支持纯 SVG 局部返修不变性校验 `verify_unchanged_svg_regions()`。
- **Word 真矢量嵌入与升级审计（`export_docx.py`、`docx_audit.py`）**：
  - `export_docx.py` 采用已验证的纯矢量 `.svg` OOXML 嵌入（`word/media/*.svg` + `<a:blip>` + `image/svg+xml` `[Content_Types].xml`），保持 `100 scene units = 1 inch` 等比例缩放，同时通过 `image_format` 分流守卫确保无 `image_format` 标记的历史 `1.3.0` 台账维持原有 PNG 嵌入零回归。
  - `docx_audit.py` 扩展支持 `.svg` `<a:blip>` 与 `<asvg:svgBlip>` 安全校验、`viewBox` 宽高比核对及 `--against` SVG 哈希校验；学生版同步审计 `verified_labels` 防答案泄漏。
- **物理高频组件与拓扑/读数/碰撞校验（`figure_components.py` `1.4.0`）**：
  - 升级 `meter_dial`、`phys_meter`、`phys_battery`（双节竖置串联与三节蓄电池）、`phys_knife_switch`（断开间隙 `gap_box`）、`phys_lamp_holder`（气泡 `keepout_circles`）、`beaker`（尖嘴、`water_ticks`、双孔防蒸盖与水蒸气）、`alcohol_lamp`、`iron_stand`，新增 `templates`+`instance` 装置模板克隆与 `route="curve"` 实物平滑贝塞尔导线。
  - 增强 `validate_terminal_connections()`、`validate_data_space()`（`< 0.5 * min_division` 读数容差与 wired terminal 量程核对）、`check_label_element_collisions()` 与关键事实门禁，并加入 `variants.py` 纯矢量变式冻结交付与 S01–S05 回归样卷（`samples/v1_4_redraw/`）。

## 1.3.0

- 支持局部返修（`pipeline.py repair`）、跨轮等价键复用（`--reuse-from`）、图组/子图两级流转、实物器材组件（`1.3.0`）及 Word 整页视觉渲染复核（`docx_render_review.py`）与 `replay_1_3.py` 固定基准回归。

## 1.2.0（候选）

聊天／Markdown 输出的方程式默认可直接整段粘贴到 Word 并由 AxMath 转为公式，不改变 JSON 结构、HTML 输出与 Word 排版。

- **化学 LaTeX 校验与 Word 原生下划线**：`latex_validation.py` 的 `CHEM_COMMANDS` 加入 `underline`；`chemistry_word.py` 支持 `\underline{...}`（纯空白统一渲染为 4 个全角空格加下划线，非空白保留原内容加下划线，OMML 路径输出 `m:bar` 且 `m:pos="bot"`，`plain_text()` 纯空白输出 `____`）；`docx_audit.py` 的 `paragraph_tokens()` 记录下划线与下划线空白，确保“有空白”与“无空白”段落签名不同。
- **整式合并与兼容开关（行为变更）**：`content_blocks.py` 新增 `merge_equation(item, *, blank='underline')`，`plain_source(..., markdown=True)` 默认 `paste_target='axmath'`，将仅由公式与空白／运算符组成的段落合并为单个 ```` ```latex ```` 代码块；合并后经 `validate_latex()` 校验，失败时退回拆分输出并记录 `paste_merge_failed` 复核项（交付状态为 `draft`）。含中文的混排段落保持不变。
- **新增参数**：`export_page.py`、`pipeline.py run`（写入状态文件供 `resume`/`finalize` 沿用）与 `variants.py deliver` 均新增 `--paste-target {axmath,markdown}`（默认 `axmath`，传 `markdown` 保持 1.1.0 逐字节一致的输出）和 `--blank-latex {underline,escaped}`（默认 `underline` 输出 `\underline{\qquad}\,`，传 `escaped` 输出 `\_\_\_\_\_\_`）。`variants.py deliver` 的答案泄漏检查照常在合并后的 `student-chat.md` 上执行。
- **生成侧约束**：`variants.py submit` 拦截同一块中含 3 个及以上连续 `_`／`＿` 且与 `chemistry`／`math` run 相邻的 `text` run，提示将填空横线写进表达式 `\underline{\qquad}`；纯中文句子里的 `______` 不受影响。
- 新增 `tests/test_axmath_paste.py`（覆盖 T1–T9 及边界场景）；三份插件清单升至 1.2.0；技能说明与参考文档同步。

## 1.1.0（候选）

实现需求第 19.1、25.1 节（样式基准 `docs/style-reference/`），开发记录见 `docs/circuit-style-development.md`。

- **电路元件教材画法（`figure_components.py`）**：电池每节为短粗负极线＋长细正极线、等距排列、不画节间连线；滑动变阻器电阻体 48×12，滑片竖线高 24 并以实心三角箭头触及电阻体；电表与电动机圆半径 15.5（约灯泡直径 1.3 倍）、字母正体；开关改为空心转轴圆＋从圆边出发的刀片（断开约 28°，闭合水平），右端不再画实心触点；定值电阻高度改为 12。电路元件、两端均为电路元件或节点的导线统一线宽 1.0，节点默认半径 2；实验器材及其连接线保持 1.5。
  - **行为变更**：开关 `a` 端子移到空心圆外侧（-19），滑动变阻器 `p` 端子由 -20 移到 -30，手写 via 坐标的旧场景可能出现斜线或越界，需调整 via；旧已复核 JSON 不受影响。
- **标注字体（`figure_drawing.py`）**：随包 STIX Two Text Regular／Italic（OFL，`assets/fonts/`）；按教材惯例自动定体（字母符号斜体，数字、单位、化学式正体），图元或 run 可用 `style` 显式指定；下标下沉由 0.22 调为 0.25；SVG `font-family` 改为衬线链并给斜体 run 加 `font-style`。随包字体缺失时依次查找 Times New Roman、Latin Modern、Liberation Serif，再回退无衬线字体并在 attempt、复核模板和 block.redraw 中标记 `font_fallback`；带该标记的复核不能填 pass。`--font` 行为不变。
- 画布自适配的标签外框改用与渲染相同的排版函数，避免两处计算不一致。
- 新增 `tests/test_circuit_style.py`（11 项）；三份插件清单升至 1.1.0；技能参考、README、验收清单同步。

## 1.0.1（候选，待复验）

修复 1.0.0 独立验收（2026-11-03，提交 `722ccbd`）复现的 F01–F07。验收原始失败输入均保留为回归测试（`tests/test_acceptance_fixes.py`，36 项）。

- **F01（P1）小问块复用**：变式中同一个块不能同时属于题干、共享材料或多个小问；每个小问至少有一个文字题面块。源题 `questions` 索引同样禁止同题内共用块。
- **F02（P1）配图验证后被改动**：
  - **行为变更**：同类题的每张配图必须在 `review.figures` 中有与 PNG（及 SVG）哈希绑定的宿主视觉复核，四项检查逐项为 true，否则候选不通过。
  - `submit` 冻结配图副本并登记哈希；`deliver` 只用冻结副本，交付前核对冻结副本与原文件，任一被改动或删除即拒绝交付，不生成任何学生文件。
  - 1.0.0 台账中未冻结配图的已通过候选不能交付，需用新 run-id 重新生成。
- **F03（P1）缺共享材料仍可生成**：`variants.py init` 的门槛覆盖题目直接引用及经 `materials` 间接引用的全部块，缺块或材料为空时拒绝并指出材料、小问和块 id。
- **F04（P2）候选含推断标记计为通过**：候选题面含 `〔〕`、`XXX`、未决表达式、未判清角色或插图占位时判为失败，不计入合格数。交付结果为草稿时，提示不再写“全部达到目标数量”。
- **F05（P2）Word 一致性未覆盖公式**：`docx_audit.consistency()` 用同一导出器重新生成期望文档，逐段比较文字、上下标格式与 OMML 结构，并在给出 `source` 时比较图片字节。分子、分母、指数、根式、离子电荷、反应条件、段落顺序和替换图片均能检出。新增可选参数 `source`、`chemistry_format`，旧调用仍可用（不给 `source` 时图片按数量比较）；命令行 `--against` 自动传入。
- **F06（P2）漏偶重根仍报“无遗漏”**：`roots` 检查对多项式用精确有理系数与 Sturm 序列判定闭区间内全部不同实根，偶重根、端点根均计入。**行为变更**：非多项式表达式只核对所列根，返回“不确定”（候选进入 `needs_review`），不再声称区间内无遗漏。
- **F07（P2）跨批合并丢失题目索引**：批次文件可携带 `questions`、`materials`，`commit` 校验其结构；`merge` 按稳定 ID 合并，同 ID 声明不一致时报错并指出批次，未声明 `source_spans` 的题目补记各块所在批次与原页，缺块写入 `index_check`。合并结果可直接进入 `variants.py init`。
- 样本：`out/` 为 1.0.0 构建存档，未重新生成；新增 6 张变式图的实际看图复核记录与所复核的原始字节（`samples/v1/reviews/`），构建器按像素一致性附上复核。详见 `samples/v1/README.md`。
- 技能参考（候选格式、题目结构、PDF 分批）、需求交付报告状态行与 README 同步；三份插件清单升至 1.0.1。

## 1.0.0（已合并 `722ccbd`；独立验收未通过，由 1.0.1 修复）

- **新增同类题生成**：新技能 `similar-question-generator` 与提取技能在同一插件内。
  - 以完整原题为单位，默认每题生成 3 道同难度的同类题，可降低或提高难度，学生情况只作用于本次任务。
  - 每道题逐题验证：结构与依赖、同类性与相似度、答案隔离，独立求解比对，各学科至少一项确定性检查，八个模块的复核清单逐项确认。
  - 失败只重做该题，重试次数有上限。数量不足时按原题报告，例如“第18题目标 3 道，验证通过 2 道，缺 1 道”。
  - 学生版的聊天文本和 Word 从同一份已验证题面生成，答案另存为内部材料。
- **新增题目结构层与原题版／学生版**：块可带 `id`、`role`，文档可带 `questions` 与 `materials` 索引（`questions.py`）。
  - `--output-mode student` 移除答案角色内容，导出后自动审计 Word 包，审计范围见 `docx_audit.py`。
  - 默认 `original` 与 0.8.1 一致。
- **行为变更**：Word 中化学默认直接显示。
  - 简单式为带上下标的普通文字；带反应条件、核素、化合价的用专用 OMML（`chemistry_word.py`）。
  - 无法显示时保留源码并标记待复核。
  - 0.8.1 的源码文本行为可用 `--chemistry-format source` 继续使用。聊天和 JSON 中的化学仍为 LaTeX 源码。
- **行为变更**：交付状态。导出报告和流水线摘要新增 `delivery`（`final`、`draft`），`status`、`next_action` 的含义不变。
  - 含推断补写、`XXX`、失败插图、未确认题目等待复核项时，交付为“待复核草稿”：Word 每页页眉、HTML/Markdown 首行带标记，正文不变。
  - 新增 `pipeline.py finalize`：按位置与内容哈希接收复核结论，过期结论被拒绝。
- `confirmation.py` 新增 `generate` 一项，用于提取后的同类题邀请；未询问该项时，输出字段与 0.8.1 相同。
- 图片流程生成的占位文本块保留原块 `id`、`role`，并带 `figure_placeholder`，供题目索引和复核门槛定位。
- 需求文档新增第 71–78 节，验收清单新增第 39–56 项；新增 `samples/v1/` 八模块原创样本与可复现构建脚本；三份插件清单升至 1.0.0。

## 0.8.1

- 逗号按语义而非字形判定：中文句中分隔两个独立完整表达式的逗号输出为中文逗号，并把原来的一个公式拆为两个（如“且 $f(2)=-1$，$f(4)=3$，则”）；Word 中逗号位于两个 OMML 公式之间。
- 坐标、向量、多元参数、区间、集合、列举及分段函数等环境内部保留英文逗号；原图为中文逗号但位于这些结构内部时改为英文逗号；无法判断时保留原图字形。
- 逗号规范化不加 `〔〕`、不进补写说明、不另行提示；重绘插图内标注不处理；不做逗号与顿号转换。
- 需求文档新增第 70 节，验收清单新增第 37、38 项；新增 1 项 Word 导出回归测试，导出器逻辑不变。

## 0.8.0

- **行为变更**：被遮挡、裁切或看不清的内容，可依据残留笔画、上下文、语法、常识、印刷答案或题型合理推断补写，适用于文字、数值、选项、公式、化学式、表格和插图重绘。此前这类内容一律标 `XXX`。
- 补写内容在正文用 `〔〕` 标出（公式内为 `\text{〔}…\text{〕}`），全部内容后附“补写说明：”逐条列出位置、内容和依据；插图补画按插图编号说明，图内不加标记。没有补写时不出现该段。
- 无法作出合理推断时仍用 `XXX`；清晰原文错误照录，真实空白和答题空白不依据答案填入。0.7.1 的答题括号例外保留，不加 `〔〕`。
- 需求文档新增第 69 节并同步修订第 51、68 节，验收清单修订第 25、30 项、新增第 35、36 项。仅修改运行时规则文本，脚本与接口不变；已验证 Word 公式转换和化学源码校验接受 `\text{〔}…\text{〕}`。

## 0.7.1

- 选择题答题括号被手写答案、圈画等部分遮挡时，只要仍可见括号的任一部分且括号内无印刷内容，直接还原为 `（　　）`，不再标 `XXX`，也不附遮挡说明。括号内有被遮挡的印刷内容、括号完全不可见，或公式／区间等其他括号仍按局部 `XXX` 处理。
- 明确单个字符或标点的局部 `XXX` 不附遮挡说明，只有严重遮挡等实际缺项才说明。
- 需求文档新增第 68 节，验收清单新增第 34 项；仅修改运行时规则文本，脚本与接口不变。

## 0.7.0

- 组件库：新增 `figure_components.py`，提供灯泡、电阻、滑动变阻器、电池（组）、开关、单刀双掷开关、电流表、电压表、电动机、指针式表盘、烧杯、试管、烧瓶、酒精灯、铁架台、温度计、石棉网、坐标轴 18 种组件，以及按端子连线的导线和节点；展开为原有黑白图元后仍执行全部结构校验。组件类型和声明的参数（开关状态、极性、读数等）须与原图理解一致；表盘、坐标轴不可旋转或镜像，实验器材不可横放。
- 画布自适配：scene 支持 `fit` 和 `"auto"` 宽高，按内容外框统一留边；超限时报出外框尺寸。新增 `figure_components.py preview／list`。
- 报错定位：越界、对象、标注、连接、箭头不一致等错误指明元素 id、外框或缺失／多出项；判定条件不变。
- 原图回退：新增 `--image-fallback original`（确认选项 D），重绘失败的图和主体照片在原位保留原图裁剪，回退及导出前核对原图哈希。**行为变更**：重绘模式下主体照片不再被静默删除，默认输出“（照片）：未重绘”占位。新增 `placeholder_label`，占位编号只计仍可见的插图。
- 强制分批：`pdf_batches.py merge` 写入 provenance；**接口变更**：`pipeline.py run` 必须传 `--source <原始附件>`，超过 5 页的 PDF 没有完整分批来源时拒绝运行。
- 断点续做：figure 条目可用 `figure_file` 引用单独的插图数据文件；`pipeline.py retry --drawing <figure_id>=<文件>` 只替换待重试图的 drawing（`--source` 仍可用）；新增只读的 `pipeline.py resume <目录>`。
- `confirmation.py` 返回值新增 `image_fallback` 字段；A／B／C 含义不变。
- 新增 39 项测试，共 204 项。

## 0.6.0

- 新增 Claude 市场清单 `.claude-plugin/marketplace.json` 及插件清单 `plugins/image-print-extractor/.claude-plugin/plugin.json`，可在 Claude 中添加市场并安装；Codex 端文件与行为不变。
- `scripts/validate.py` 增加 Claude 清单与通用清单、Codex 市场目录的一致性检查。
- 长 PDF：`prepare_pdf.py` 新增 `--pages`（原页码），默认 DPI 由 150 提高到 200（范围 72–400），`pages.json` 增加总页数、所选页、DPI、源文件哈希和每页尺寸；新增 `render_pdf_region.py` 局部高清重渲染；新增 `pdf_batches.py` 分批登记、续做和按页序合并，超过 5 页必须分批。
- 流水线：新增 `pipeline.py`（run／review／retry／status），一条命令完成筛选、图片处理和导出，只在需要看图复核时停下；`figure_workflow.py generate` 新增 `--review-template`，仅预填哈希、判断项为 null；原有脚本接口和全部安全检查不变。
- 合并确认：开始前预扫描插图，在一条消息中一次询问 Word 与图片处理缺项，两项分别记录，不分项回答需追问；新增 `confirmation.py` 解析回答。
- 新增 46 项测试，共 165 项。

## 0.5.1

- 图片重绘确认支持“好的”“是的”“不要”“不用了”等常见回答；无法判断或前后矛盾的回答仍要求澄清。
- Markdown 导出转义行首 `#`、`-`、`1.` 及 `*`、`_`、`<`、`[`、`$` 等字符，原文不再被渲染成标题、列表、HTML 或公式；段内换行保留为硬换行。HTML 与 Word 输出不变。
- Word 导出不再把“单价$5，总价$20”等货币文本误判为未分类 LaTeX；`$x+1$`、`\frac` 等未迁移公式仍被拒绝。
- 过小的合法画布自动提高 PNG 放大倍数（最多 4 倍），不再在渲染后因尺寸不足失败；物理尺寸保持不变。
- Word 按 PNG 自带分辨率计算插图宽度，300 dpi 重绘图不再被放大到整页宽；无分辨率信息的图片仍按 96 dpi。
- 重绘失败占位改为“[第N张插图：无法可靠重绘]”，不再暴露内部 figure_id；内部 ID 仍记录在 figure_processing.failed_figures。
- 新增 17 项回归测试。

## 0.5.0

- 新增可选教学插图识别与黑白重绘，先输出文字／公式／表格，按整份当前文档只确认一次；提前授权不重复询问，图片选择和 Word 选择独立。
- 新任务支持 ignore／preserve／redraw；拒绝重绘默认忽略图片，明确原图要求才保留；旧已复核 JSON 接口继续兼容。
- 技术图基于宿主结构理解程序化绘制 SVG 和高分辨率黑白 PNG，支持线、曲线、几何形状、虚线、箭头、中文及上下标；一般示意插画可接入宿主实际生成 PNG。
- 新增来源／正文关联、组合图与独立图记录、状态和哈希绑定视觉复核门槛；首次关键校验失败自动修正一次，最终失败原位占位且保留可靠文字。
- 导出器拒绝未完成图片任务和复核后被更改的图片，HTML／Word 使用兼容 PNG，Markdown 优先 SVG，配套文件随 figures/ 保存。
- 不新增 OCR 主流程、外部 API 或插件依赖；差异、回归及实际验收边界见 docs/figure-redraw-development.md。

## 0.4.0

- 新增主体内容筛选的单一规则来源，按语义处理广告、水印、二维码、页眉页脚及图内标记。
- 明确全部印刷文字、包含手写、只提取正文及指定保留的范围覆盖；不确定时保留。
- 收窄模糊内容恢复，只依据可见信息和二维结构，禁止上下文猜补。
- 增加宿主分类候选筛选脚本及复核报告，保护嵌套主体内容和表格结构；导出器拒绝未筛选候选。
- 新增18个已标注场景及范围、保守保留、图表、公式和导出回归测试；测试边界见 docs/main-content-test-report.md。
- Word 导出关联相邻题干、插图及连续选项，支持显式分页设置，避免将无关题目串联。
- 修复摄氏度空基底上标的异常间距，短行内数量与单位保持同一行；复杂和独立公式保留换行能力。
- 明确用户要求保留宣传二维码时的独立 preserve 参数及导出前核对；清理公式参考文件的重复段落和旧猜补规则。
- 自动化回归扩展至62项，并补充安装版真实图片、PDF、受控图像及本机 Word 页面验收。

## 0.3.1

- 将化学 LaTeX 规范化明确为所有输出模式的必需规则，覆盖图片直接回复、正文、选项和表格。
- 增加 Unicode 上下标、普通数字模拟组成下标和缺失正体标记的导出校验；不猜测或自动修正原始化学内容。
- 补充混排、离子、同位素、反应条件和保留原图等号的示例及验收项。

## 0.3.0

- 数学表达式使用经校验的 LaTeX 中间表示，导出为 Word 原生可编辑 OMML；覆盖行内、独立公式和表格内公式。
- 恢复分式、根式、上下标、向量、矩阵、分段函数、多行对齐及函数/单位正斜体。
- 化学表达式单独保留 LaTeX 源码，不转 OMML、不依赖 mhchem，不自动配平或纠错。
- 增加有类型的混排 runs 与数学/化学块；旧版 Word JSON 中含数学源码的 text 必须先分类迁移。
- 增加逐式校验、XXX 失败占位及带来源位置的复核 JSON；缺少依赖或输入结构错误不伪装成识别失败。
- HTML 导出兼容新结构；增加结构、字体、保存往返、异常和源码保留测试。

## 0.2.0

- 支持 PDF，输出格式不明确时先询问是否生成 Word；用户已明确时不重复询问。
- 增加逐页 PDF 渲染及文本层候选提取，覆盖无文本层页面。
- 增加真实 DOCX 导出，保留可编辑正文、合并表格及嵌入插图；公式继续使用 LaTeX 字符串。
- 排除确定无关的水印和杂文字，恢复可靠的断行、跨页续句，保留相关注释、来源和原文事实。
- 新增格式确认、DOCX 结构、合并单元格及多页 PDF 测试。

## 0.1.0

- 图片印刷体提取规则、Markdown/HTML 导出及 PNG 裁剪。
