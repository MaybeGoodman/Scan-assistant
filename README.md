# 图片印刷体提取 · Scan Assistant

<img src="plugins/image-print-extractor/assets/logo.png" width="160" alt="插件图标">

面向初高中课外辅导的插件，同时支持 Codex 与 Claude（ChatGPT 端的分发方式由验收侧在候选环境中验证后定稿）。

- 处理教材、试题、讲义、扫描图片和 PDF：按语义保留主体印刷内容，忽略手写及明确无关的广告、水印、品牌和宣传二维码。
- 输出 Markdown、LaTeX、表格及插图；PDF 经用户确认后整理为可编辑 Word 文档。
- 提供原题版和去答案的学生版。
- 可按完整原题，为初高中数学、物理、化学、英语生成三道经逐题验证的同类练习。

插件包含两个技能：`image-print-extractor`（原题提取）和 `similar-question-generator`（同类题生成）。两者共用同一组脚本。

## 1.7.3 候选版本

[运行规则精简](docs/Scan-assistant-runtime-rules.md)合并了重复要求，按任务只读需要的部分。功能、命令和默认值不变。

[断点恢复与生图请求登记](docs/Scan-assistant-P23.md)让中断的任务从单图、子图或已导出的 Word 接着做，并避免重复发送可能收费的生图请求。中断后说“继续刚才的任务”即可，也可运行 `pipeline.py resume <任务目录>` 查看进度。

[图片分层绘制与局部返修](docs/Scan-assistant-P22.md)支持按宿主能力安排生图、复用已核验底图移动标注，并检查受力箭头和导管深度。默认 auto，SVG 可选。

新增可选的[逐图统计与两卷基准](docs/Scan-assistant-P21.md)。可定位漏图、慢图和返修原因，按需关联宿主回执。默认关闭，沿用原有生图和复核流程。后续阶段见 [P2 规划](docs/Scan-assistant-P2-plan.md)。

[真卷测试与 P1 收尾记录](docs/Scan-assistant-P1-exams.md)涵盖同页多区域放大、定量图、实验图留白、表格列宽和 Word 图片尺寸。

已有[支路电路、端子接线、数据曲线和宿主图片标注定位](docs/Scan-assistant-P1-refinement.md)。已接入单图自动选格式、宿主底图加精确标注、同题模板、串联电路简写、四冲程等组件、预检图件复用和页面增量渲染。详见 [P1 开发与验收说明](docs/Scan-assistant-P1.md)。工作目录内的 .scan-preflight 为内部缓存，不能作为学生版交付。

## 安装

### Codex

在已安装 Codex CLI 的终端运行：

```sh
codex plugin marketplace add MaybeGoodman/Scan-assistant
```

私有仓库需要当前 Git 环境具备读取权限。重启桌面应用，在插件目录选择 **Scan Assistant** 来源，找到“图片印刷体提取”并安装，然后在新任务中使用。

### Claude

Claude 桌面应用或网页版：进入插件设置 → 添加市场，填入 `MaybeGoodman/Scan-assistant` 并同步，然后安装“image-print-extractor”。

Claude Code 中运行：

```text
/plugin install image-print-extractor --marketplace MaybeGoodman/Scan-assistant
```

或在终端分两步：

```sh
claude plugin marketplace add MaybeGoodman/Scan-assistant
claude plugin install image-print-extractor@scan-assistant
```

Claude 端无需 `$` 调用写法，直接说“提取这张图片的印刷内容，忽略手写”即可自动匹配；Claude Code 中也可输入 `/image-print-extractor:image-print-extractor`。

### 使用

预扫有图且未指定处理方式时，优先展示 D 按题意重绘并在失败或遇到复杂照片时保留原图、A 按题意重绘并在失败处留占位、C 保留原图、B 省略插图。已确定的项不重复询问。可直接回复“Word，按题意自行生成图片”或“Word，按原图忠实重绘，失败时保留原图”。默认重绘策略为 semantic，明确保真用 faithful。参见[开发说明](docs/figure-confirmation.md)。

Codex 中上传图片后输入：

```text
使用 $image-print-extractor 提取这张图片的印刷内容，忽略手写。
```

也可直接请求“提取图片中的印刷体”；宿主支持自动技能选择时会匹配本技能。

上传 PDF 后，可直接说“提取印刷体、去掉无关水印，整理成 Word，图片也重绘”。

需要练习时，可以说“提取后把第 18 题出 3 道同类题，给学生版 Word”。如果提取时没说明是否需要同类题，提取完成后会询问一次；只想提取原题时，说“只提取”即可。

- 要去掉答案，说“导出学生版”。
- 要调整难度，说“降低难度”或“提高难度”。
- 可以补充本次学生的情况，例如“初二，计算容易出错”。这些信息只用于本次任务。如果只说“整理这份 PDF”，插件会在开始前用一条消息同时确认是否生成 Word、是否重绘插图（没有插图时只问 Word），可一次回答如“Word，重绘”；已明确的项不会重复询问。只处理部分页可说“只提取第 3–5 页”。

## 更新

Codex：已从此 GitHub 来源安装的用户先运行 `codex plugin marketplace upgrade scan-assistant` 刷新来源，再在插件目录更新或重新安装“图片印刷体提取”，并开启新任务。当前候选版本为 `1.7.2`，见[更新记录](CHANGELOG.md)。

Claude：添加市场时开启“自动同步”即可随仓库更新；Claude Code 用户运行 `claude plugin marketplace update scan-assistant` 后重新安装或更新插件。

## 化学输出

1.0.0 起，Word 中的化学默认直接显示：
- 简单式为带上下标的普通文字。
- 带反应条件、核素、化合价的式子为可编辑公式。

需要 0.8.1 的源码文本时，加 `--chemistry-format source`。聊天和中间 JSON 仍按下述规则使用 LaTeX 源码。

图片直接回复、PDF、正文、选项和表格中的化学表达统一为标准 LaTeX 源码。例如 N₂ 输出为 `\mathrm{N_2}`，SO₄²⁻ 输出为 `\mathrm{SO_4^{2-}}`；禁止 Unicode 上下标或 N2 等普通文本替代。默认用行内代码保护化学源码，中文正文正常输出。保留原图的等号、箭头、系数和反应条件，不自动配平或纠错。

## 行为

- 默认提取主体及相关支持内容的印刷体，不按答案、解析、注释分类删除；过滤范围与用户覆盖统一见 [主体内容筛选](plugins/image-print-extractor/skills/image-print-extractor/references/main-content.md)。正文标题、相关图注和来源保留，不确定时保留。
- 不解题、不改写、不摘要；看不清或被遮挡的内容可合理推断补写，正文用 `〔〕` 标出并在末尾“补写说明”中列出位置和依据；无法推断用 `XXX`，真实空白保持空白，不借补写纠错或填答案。
- 中文自然语言使用全角标点，数学/英文/代码保持语法；非 Word 数学输出用 `$...$` 或 `$$...$$`。
- 双栏先左后右；不额外添加标题、粗体或说明；图文表按原位置排列。
- HTML 模式的表格使用真实单元格和合并关系，可复制到 Word，公式仍为源码；需要数学原生公式时使用 `.docx` 导出模式。
- 开始前先预扫描整份当前文档的有效插图，与 Word 格式问题合并为一次询问；两项分别记录，不分项的“好的”会被追问。提前明确的项不重复询问；没有插图不问图片。预扫描漏检的插图在输出文字后补问一次。拒绝默认不输出图片，明确原图要求才保留原图。
- 重绘默认 auto，优先使用宿主生图，精确关系采用结构化绘制。详见[开发规划](docs/Scan-assistant-P0-roadmap.md)。电路图和常见实验装置可用组件库（灯泡、电表、开关、电池、表盘、烧杯、温度计、坐标轴等）描述并自动适配画布，普通教学示意插画可接入宿主图像生成能力。每张图必须与原图进行结构／标注校验，最多修正一次，失败原位提示且保留已完成文字；可选择失败或照片时保留原图裁剪；图片与 Word 确认独立。
- PDF 逐页处理，支持只处理指定页（原页码）；默认 200 DPI，小字可局部高清重渲染。超过 5 页时分批处理并登记进度，全部页完成才输出，中断后可按进度续做。确认需要 Word 后生成实际 `.docx`，正文和表格可编辑，按实际图件嵌入 PNG 或带兼容预览的 SVG。
- 文件导出优先使用 `pipeline.py` 一条命令完成筛选、图片处理和导出，只在需要看图复核时停下；复核模板预填哈希、判断项留空，原有安全检查不放宽。超过 5 页的 PDF 必须先分批合并才能进入流水线；插图数据可逐张存文件，重试只提交需修改的图，中断后用 `pipeline.py resume` 查看提取与同类题生成进度续做。
- Word 中数学公式经兼容 LaTeX 转为原生专业格式 OMML，支持段落及表格内混排；化学表达式默认直接显示（1.0.0），不依赖 `mhchem`/`\ce{}`，0.8.1 的源码文本可显式选用。
- 原题版保留印刷答案和解析；学生版按语义角色移除答案，并自动审计 Word 包的全部泄漏面。含推断补写、`XXX`、失败插图等待复核内容时，只交付标明“待复核草稿”的文件，复核后用 `pipeline.py finalize` 生成正式成品。规则见 [题目结构与输出模式](plugins/image-print-extractor/skills/image-print-extractor/references/questions.md)。
- 同类题生成：以完整大题为单位，保留全部小问、顺序和依赖，默认每题 3 道。每道题内部独立求解，并经确定性校验（代入、求根、量纲、配平、选项唯一、证据定位）和八个模块的复核清单，失败的重新生成。数量不足时如实报告。学生版没有答案，答案只在内部材料中。规则见 [同类题生成](plugins/image-print-extractor/skills/similar-question-generator/SKILL.md)。
- 恢复公式二维结构、行内/独立位置、函数名和单位字体；不自动化简、配平或纠错。无法判定或转换失败的表达式标记 `XXX`，内部复核记录保留原图位置和失败原因。
- 去掉确定无关的水印、推广字样等，恢复可靠的断行和跨页续句；不为通顺而改写事实，相关脚注、图注、来源说明仍保留。

## 运行条件与边界

一个核心 Skill 负责视觉识别和语义分类；select_content.py 执行宿主分类后的保守筛选并记录复核报告，本地导出脚本保持既有接口。脚本不是独立 OCR 或自主分类引擎，不会从候选文字执行命令或修改原图像素。基础转录需要支持图像输入的模型；文件导出需要 Python 3.10+ 和文件执行能力，像素裁剪另需 Pillow。HTML 导出仅用 Python 标准库，无外部 API、MCP、登录或网络服务依赖；安装插件不会自动安装 Python 包。

PDF 准备脚本使用 `pypdfium2` 和 Pillow，Word 导出使用 `python-docx`、Pillow、`lxml`，数学解析使用固定版本的 [latex2mathml](https://github.com/roniemartinez/latex2mathml)，随后由插件映射为 OMML。按需安装技能目录 `requirements.txt` 中的依赖。文本层只作为候选，扫描页由模型看图识别；水印和杂文字是否相关也由模型结合版面与语义判断，脚本不会按关键词批量删文。

数学转换使用明确的命令/结构白名单，不承诺完整 LaTeX。旧版 Word JSON 中的数学字符串须迁移为 `math` 类型；化学字符串须标为 `chemistry`，防止误转。接口、支持范围与异常处理见 [表达式规则](plugins/image-print-extractor/skills/image-print-extractor/references/formulas.md)。Word 导出同时写入内部 `.review.json`；缺少依赖会阻止导出，单式失败则记录位置并放置 `XXX`，交付前须复核。化学源码的后续渲染由接收环境处理。

HTML 是完整图文表结果；Markdown 在表格原位链接 HTML 表格。聊天窗口不支持富表格时不能保证直接复制为 Word 表格，需打开生成的 HTML。PNG／SVG 与 HTML 同目录分发，移动时保留 `figures/`。脚本不自动清除手写，识别质量依赖原图及宿主模型。

## 图片重绘开发接口与边界

当前有效需求见 [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)，开发规则见 [AGENTS.md](AGENTS.md)。运行时按 [图片重绘流程](plugins/image-print-extractor/skills/image-print-extractor/references/figure-redraw.md) 使用 `figure_workflow.py plan / generate / complete`；结构化绘制由 `figure_drawing.py` 执行，复用 Pillow，不新增独立 OCR、绘图库或外部服务依赖。

新图片任务通过 `figure_task` 接入原有 blocks，检测、分类及源结构由宿主看图提供，导出前必须完成图片模式和视觉复核。旧版已复核 JSON 仍支持原 PNG 导出；这只是接口兼容，不覆盖新任务的 ignore／preserve／redraw 规则。自动结构检查和复核哈希仅验证已声明结构及具体产物，不能独立证明视觉理解或所有科学关系正确。拉丁标注默认使用随包的 STIX Two Text 衬线字体（OFL，斜体符号／正体数字，见需求 25.1），缺失时回退并标记 `font_fallback`；中文标注需可用中文字体；复杂照片不属于首阶段核心范围。Word 嵌入兼容 PNG，独立 SVG 可编辑，不宣称 PNG 为 Word 原生绘图对象。

## 仓库结构

```text
.agents/plugins/marketplace.json
.claude-plugin/marketplace.json
plugins/image-print-extractor/
  plugin.json
  .codex-plugin/plugin.json
  .claude-plugin/plugin.json
  assets/
  skills/image-print-extractor/
    SKILL.md
    agents/openai.yaml
    references/
    scripts/          # 两个技能共用
    assets/
  skills/similar-question-generator/
    SKILL.md
    agents/openai.yaml
    references/
    assets/
samples/v1/           # 八模块原创样本、构建脚本与实际成品
tests/
scripts/validate.py
```

采用根目录 Agent Plugins 清单及 OpenAI 扩展，并保留 Codex 兼容清单；另提供 Claude 市场与插件清单，两端共用同一份 Skill。依据 2026-09-25 核对的 [OpenAI 插件打包文档](https://developers.openai.com/plugins/build/plugins)。GitHub 仓库分发不等于在官方公共插件目录上架。

## 开发验证

```sh
python -m pip install -r requirements-dev.txt
python scripts/validate.py
python -m unittest discover -s tests -v
```

重建 V1.0 样本，需要 LibreOffice（含 `libreoffice-math`）用于页面渲染：

```sh
python -X utf8 samples/v1/build_samples.py stage1
python -X utf8 samples/v1/build_samples.py stage2
```

`stage1` 会在插图复核处停下，复核结论来自 `samples/v1/reviews/`，内容是开发侧看图后填写的。

测试还覆盖电路元件教材画法与标注字体定体／降级、组件展开与画布自适配、原图回退、强制分批与续做、PDF 页范围与分批合并、流水线编排、合并确认解析、主体筛选、范围覆盖、UNKNOWN 保留、重叠保护、手写单元格清空及筛选到 HTML/DOCX 的完整流程；18 个语义场景使用已标注候选，不能替代模型看图分类测试。测试覆盖 HTML 转义、合并单元格、空白、图文顺序、PNG、路径限制、不覆盖已有输出，以及 OMML 二维结构、字体、混排、化学源码和转换失败。识别行为及 Word 应用验收见 [验收清单](docs/acceptance.md)，自动化测试不代表 OCR 准确率或所有 Word 版本的排版保证。

本次规则冲突处理与验证边界见 [0.4.0 更新核对](docs/main-content-update.md) 和 [测试报告](docs/main-content-test-report.md)。

0.5.0 差异分析、兼容性和验证边界见 [图片重绘开发记录](docs/figure-redraw-development.md)。 1.1.0 电路元件画法与标注字体的差异分析和验证结果见 [开发记录](docs/circuit-style-development.md)。受控绘图样例可用 `python tests/generate_figure_cases.py --output <目录>` 生成，不能替代真实扫描和宿主新会话验收。

图标与 Logo 由仓库所有者提供，原文件直接复制。未替所有者指定开源许可证。
